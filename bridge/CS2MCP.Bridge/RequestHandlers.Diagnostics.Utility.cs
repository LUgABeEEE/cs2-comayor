using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Game.Buildings;
using Game.Common;
using Game.Companies;
using Game.Net;
using Game.Objects;
using Game.Prefabs;
using Game.Simulation;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Transform = Game.Objects.Transform;
using Building = Game.Buildings.Building;
using UtilityLaneRuntime = Game.Net.UtilityLane;
using UtilityLanePrefab = Game.Prefabs.UtilityLane;

namespace CS2MCP
{
    /// <summary>
    /// Read-only utility diagnostics (t11 / P0-B1, P0-B5):
    ///   GET /city/utility-topology?domain=all|electricity|water|sewage&mode=summary|full&experimental=true
    ///   GET /city/toggle-impact?index=&version=&enabled=true|false
    /// Sources: city aggregate systems (same as /city/services), placed buildings' real
    /// utility components (ElectricityProducer/ElectricityConsumer/WaterConsumer/
    /// WaterPumpingStation/SewageOutlet, WorkProvider, Employee), runtime UtilityLane
    /// components on net sub-lanes (prefab UtilityLane.m_UtilityType) and each building's
    /// frontage road (Building.m_RoadEdge). The full-mode graph is an explicitly UNVERIFIED
    /// static model: it never returns a green/low risk and never calls native flow systems.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private static readonly string[] kDiagUtilityDomains = { "electricity", "water", "sewage" };
        private const string kDiagUtilityConfidence = "unverified-model";

        private sealed class DiagUtilityFacility
        {
            public Entity Entity;
            public string Prefab;
            public string Domain;
            public string Kind;
            public bool Producer;
            public bool Enabled;
            public bool Inactive;
            public uint OptionMask;
            public bool ToggleSupported;
            public float3 Position;
            public long? Capacity;
            public long? Output;
            public long? LastPurified;
            public float? Pollution;
            public long? WantedConsumption;
            public long? FulfilledConsumption;
            public int? Employees;
            public int? MaxWorkers;
            public List<string> Components = new List<string>();
        }

        private sealed class DiagUnrecognizedFacility
        {
            public Entity Entity;
            public string Prefab;
            public float3 Position;
            public List<string> Components = new List<string>();
            public string Reason;
        }

        private sealed class DiagUtilityCarrier
        {
            public Entity Edge;
            public string Prefab;
            public bool ExplicitCarrier;
            public bool PartOfBuilding;
            public UtilityTypes Types;
            public UtilityLaneFlags Flags;
            public float3 Start;
            public float3 End;
            public float Length;
            public Entity StartNode;
            public Entity EndNode;
            public int UtilityLaneCount;
            public List<string> LanePrefabs = new List<string>();
        }

        private sealed class DiagIsland
        {
            public string Id;
            public string Domain;
            public HashSet<Entity> NetNodes = new HashSet<Entity>();
            public List<DiagUtilityCarrier> Edges = new List<DiagUtilityCarrier>();
            public List<DiagUtilityFacility> Sources = new List<DiagUtilityFacility>();
            public HashSet<Entity> AssignedBuildings = new HashSet<Entity>();
            public Dictionary<string, int> CarrierTypeCounts = new Dictionary<string, int>(StringComparer.Ordinal);
            public bool CapacityKnown;
            public long SourceCapacity;
            public long SourceOutput;
            public bool LoadKnown;
            public long LoadWanted;
            public long LoadFulfilled;
            public int EnabledSources;
        }

        private sealed class DiagUnassignedBuilding
        {
            public Entity Entity;
            public string Prefab;
            public string Domain;
            public string Role;
            public string Reason;
            public float3 Position;
        }

        private sealed class DiagUtilityModel
        {
            public List<DiagUtilityFacility> Facilities = new List<DiagUtilityFacility>();
            public List<DiagUnrecognizedFacility> Unrecognized = new List<DiagUnrecognizedFacility>();
            public List<DiagUtilityCarrier> CarrierEdges = new List<DiagUtilityCarrier>();
            public Dictionary<Entity, DiagUtilityCarrier> CarrierByEdge = new Dictionary<Entity, DiagUtilityCarrier>();
            public int ScannedEdges;
            public int EdgesWithoutLaneBuffer;
            public int EdgesWithoutUtilityLane;
            public int UnclassifiedUtilityLanes;
            public Dictionary<string, List<DiagIsland>> IslandsByDomain = new Dictionary<string, List<DiagIsland>>(StringComparer.Ordinal);
            public Dictionary<string, Dictionary<Entity, DiagIsland>> IslandOfEdge = new Dictionary<string, Dictionary<Entity, DiagIsland>>(StringComparer.Ordinal);
            public Dictionary<Entity, Dictionary<string, DiagIsland>> Assignments = new Dictionary<Entity, Dictionary<string, DiagIsland>>();
            public List<DiagUnassignedBuilding> Unassigned = new List<DiagUnassignedBuilding>();
            public int GraphEdges;
            public bool GraphBuilt;
        }

        private static bool DiagLooksLikeUtilityName(string name)
        {
            if (string.IsNullOrEmpty(name))
            {
                return false;
            }
            string n = name.ToLowerInvariant();
            return n.Contains("powerplant") || n.Contains("power plant") || n.Contains("transformer") || n.Contains("battery")
                || n.Contains("pumpingstation") || n.Contains("pumping station") || n.Contains("wastewater") || n.Contains("sewage")
                || n.Contains("incineration") || n.Contains("turbine") || n.Contains("geothermal") || n.Contains("power");
        }

        private static UtilityTypes DiagDomainMask(string domain)
        {
            switch (domain)
            {
                case "electricity": return UtilityTypes.LowVoltageLine | UtilityTypes.HighVoltageLine;
                case "water": return UtilityTypes.WaterPipe;
                case "sewage": return UtilityTypes.SewagePipe;
                default: return UtilityTypes.None;
            }
        }

        private static string DiagUtilityTypeName(UtilityTypes type)
        {
            switch (type)
            {
                case UtilityTypes.WaterPipe: return "WaterPipe";
                case UtilityTypes.SewagePipe: return "SewagePipe";
                case UtilityTypes.StormwaterPipe: return "StormwaterPipe";
                case UtilityTypes.LowVoltageLine: return "LowVoltageLine";
                case UtilityTypes.HighVoltageLine: return "HighVoltageLine";
                case UtilityTypes.Fence: return "Fence";
                case UtilityTypes.Catenary: return "Catenary";
                case UtilityTypes.Resource: return "Resource";
                default: return type.ToString();
            }
        }

        private static List<string> DiagUtilityTypeNames(UtilityTypes types)
        {
            var names = new List<string>();
            foreach (UtilityTypes flag in new[]
            {
                UtilityTypes.WaterPipe, UtilityTypes.SewagePipe, UtilityTypes.StormwaterPipe, UtilityTypes.LowVoltageLine,
                UtilityTypes.HighVoltageLine, UtilityTypes.Fence, UtilityTypes.Catenary, UtilityTypes.Resource,
            })
            {
                if ((types & flag) != UtilityTypes.None)
                {
                    names.Add(DiagUtilityTypeName(flag));
                }
            }
            return names;
        }

        private static Entity DiagFind(Dictionary<Entity, Entity> parent, Entity x)
        {
            Entity root = x;
            while (parent[root] != root)
            {
                root = parent[root];
            }
            while (parent[x] != root)
            {
                Entity next = parent[x];
                parent[x] = root;
                x = next;
            }
            return root;
        }

        private static void DiagUnion(Dictionary<Entity, Entity> parent, Entity a, Entity b)
        {
            Entity ra = DiagFind(parent, a);
            Entity rb = DiagFind(parent, b);
            if (ra != rb)
            {
                parent[rb] = ra;
            }
        }

        private void DiagAddFacility(DiagUtilityModel model, DiagUtilityFacility f)
        {
            model.Facilities.Add(f);
        }

        private DiagUtilityFacility DiagFacilityBase(Entity building, string prefabName, string domain, string kind)
        {
            Transform t = EntityManager.GetComponentData<Transform>(building);
            Building b = EntityManager.GetComponentData<Building>(building);
            bool inactive = (b.m_OptionMask & (1u << (int)BuildingOption.Inactive)) != 0u;
            int employees = EntityManager.HasBuffer<Game.Companies.Employee>(building)
                ? EntityManager.GetBuffer<Game.Companies.Employee>(building, isReadOnly: true).Length
                : 0;
            int? maxWorkers = null;
            if (EntityManager.HasComponent<Game.Companies.WorkProvider>(building))
            {
                maxWorkers = EntityManager.GetComponentData<Game.Companies.WorkProvider>(building).m_MaxWorkers;
            }
            var f = new DiagUtilityFacility
            {
                Entity = building,
                Prefab = prefabName,
                Domain = domain,
                Kind = kind,
                Enabled = !inactive,
                Inactive = inactive,
                OptionMask = b.m_OptionMask,
                Position = t.m_Position,
                Employees = employees,
                MaxWorkers = maxWorkers,
                ToggleSupported = EntityManager.HasComponent<Game.Policies.Policy>(building) && EntityManager.HasComponent<Game.Buildings.Efficiency>(building),
            };
            if (EntityManager.HasComponent<Game.Buildings.ElectricityProducer>(building)) f.Components.Add("ElectricityProducer");
            if (EntityManager.HasComponent<Game.Buildings.ElectricityConsumer>(building)) f.Components.Add("ElectricityConsumer");
            if (EntityManager.HasComponent<Game.Buildings.WaterPumpingStation>(building)) f.Components.Add("WaterPumpingStation");
            if (EntityManager.HasComponent<Game.Buildings.SewageOutlet>(building)) f.Components.Add("SewageOutlet");
            if (EntityManager.HasComponent<Game.Buildings.WaterConsumer>(building)) f.Components.Add("WaterConsumer");
            if (EntityManager.HasComponent<Game.Companies.WorkProvider>(building)) f.Components.Add("WorkProvider");
            return f;
        }

        private void DiagScanUtilityFacilities(DiagUtilityModel model)
        {
            using (NativeArray<Entity> buildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity building in buildings)
                {
                    string prefabName = PrefabNameOf(building);
                    bool eProd = EntityManager.HasComponent<Game.Buildings.ElectricityProducer>(building);
                    bool eCons = EntityManager.HasComponent<Game.Buildings.ElectricityConsumer>(building);
                    bool wPump = EntityManager.HasComponent<Game.Buildings.WaterPumpingStation>(building);
                    bool outlet = EntityManager.HasComponent<Game.Buildings.SewageOutlet>(building);
                    bool wCons = EntityManager.HasComponent<Game.Buildings.WaterConsumer>(building);
                    bool looks = DiagLooksLikeUtilityName(prefabName);
                    if (!eProd && !wPump && !outlet && !(eCons && looks))
                    {
                        if (looks)
                        {
                            Transform ut = EntityManager.GetComponentData<Transform>(building);
                            var un = new DiagUnrecognizedFacility { Entity = building, Prefab = prefabName, Position = ut.m_Position, Reason = "prefab name suggests a utility facility but no recognized producer/pumping/treatment component was found" };
                            if (eCons) un.Components.Add("ElectricityConsumer");
                            if (wCons) un.Components.Add("WaterConsumer");
                            model.Unrecognized.Add(un);
                        }
                        continue;
                    }
                    if (eProd)
                    {
                        Game.Buildings.ElectricityProducer p = EntityManager.GetComponentData<Game.Buildings.ElectricityProducer>(building);
                        DiagUtilityFacility f = DiagFacilityBase(building, prefabName, "electricity", "producer");
                        f.Producer = true;
                        f.Capacity = p.m_Capacity;
                        f.Output = p.m_LastProduction;
                        DiagAddFacility(model, f);
                    }
                    if (wPump)
                    {
                        Game.Buildings.WaterPumpingStation p = EntityManager.GetComponentData<Game.Buildings.WaterPumpingStation>(building);
                        DiagUtilityFacility f = DiagFacilityBase(building, prefabName, "water", "producer");
                        f.Producer = true;
                        f.Capacity = p.m_Capacity;
                        f.Output = p.m_LastProduction;
                        f.Pollution = p.m_Pollution;
                        DiagAddFacility(model, f);
                    }
                    if (outlet)
                    {
                        Game.Buildings.SewageOutlet p = EntityManager.GetComponentData<Game.Buildings.SewageOutlet>(building);
                        DiagUtilityFacility f = DiagFacilityBase(building, prefabName, "sewage", "treatment");
                        f.Producer = true;
                        f.Capacity = p.m_Capacity;
                        f.Output = p.m_LastProcessed;
                        f.LastPurified = p.m_LastPurified;
                        DiagAddFacility(model, f);
                    }
                    if (eCons && (looks || eProd || wPump || outlet))
                    {
                        Game.Buildings.ElectricityConsumer c = EntityManager.GetComponentData<Game.Buildings.ElectricityConsumer>(building);
                        DiagUtilityFacility f = DiagFacilityBase(building, prefabName, "electricity", "consumer");
                        f.WantedConsumption = c.m_WantedConsumption;
                        f.FulfilledConsumption = c.m_FulfilledConsumption;
                        DiagAddFacility(model, f);
                    }
                }
            }
        }

        private void DiagScanUtilityCarriers(DiagUtilityModel model)
        {
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            EntityQuery edgeQuery = EntityManager.CreateEntityQuery(new EntityQueryDesc
            {
                All = new[]
                {
                    ComponentType.ReadOnly<Game.Net.Edge>(),
                    ComponentType.ReadOnly<Game.Net.Curve>(),
                    ComponentType.ReadOnly<PrefabRef>(),
                },
                None = new[]
                {
                    ComponentType.ReadOnly<Game.Tools.Temp>(),
                    ComponentType.ReadOnly<Deleted>(),
                },
            });
            using (NativeArray<Entity> edges = edgeQuery.ToEntityArray(Allocator.Temp))
            using (NativeArray<Game.Net.Edge> edgeData = edgeQuery.ToComponentDataArray<Game.Net.Edge>(Allocator.Temp))
            using (NativeArray<Game.Net.Curve> curves = edgeQuery.ToComponentDataArray<Game.Net.Curve>(Allocator.Temp))
            using (NativeArray<PrefabRef> refs = edgeQuery.ToComponentDataArray<PrefabRef>(Allocator.Temp))
            {
                for (int i = 0; i < edges.Length; i++)
                {
                    Entity edge = edges[i];
                    model.ScannedEdges++;
                    if (!EntityManager.HasBuffer<Game.Net.SubLane>(edge))
                    {
                        model.EdgesWithoutLaneBuffer++;
                        continue;
                    }
                    DynamicBuffer<Game.Net.SubLane> lanes = EntityManager.GetBuffer<Game.Net.SubLane>(edge, isReadOnly: true);
                    UtilityTypes types = UtilityTypes.None;
                    UtilityLaneFlags flags = default;
                    int utilityLanes = 0;
                    var laneNames = new List<string>();
                    for (int j = 0; j < lanes.Length; j++)
                    {
                        Entity lane = lanes[j].m_SubLane;
                        if (lane == Entity.Null || !EntityManager.Exists(lane) || !EntityManager.HasComponent<UtilityLaneRuntime>(lane))
                        {
                            continue;
                        }
                        flags |= EntityManager.GetComponentData<UtilityLaneRuntime>(lane).m_Flags;
                        UtilityTypes laneType = UtilityTypes.None;
                        if (EntityManager.HasComponent<PrefabRef>(lane))
                        {
                            Entity lanePrefabEntity = EntityManager.GetComponentData<PrefabRef>(lane).m_Prefab;
                            if (lanePrefabEntity != Entity.Null)
                            {
                                PrefabBase lanePrefabBase = prefabSystem.GetPrefab<PrefabBase>(lanePrefabEntity);
                                if (lanePrefabBase != null && lanePrefabBase.TryGet(out UtilityLanePrefab lanePrefabComponent))
                                {
                                    laneType = lanePrefabComponent.m_UtilityType;
                                }
                            }
                        }
                        if (laneType == UtilityTypes.None)
                        {
                            model.UnclassifiedUtilityLanes++;
                            continue;
                        }
                        utilityLanes++;
                        types |= laneType;
                        if (laneNames.Count < 6)
                        {
                            string ln = PrefabNameOf(lane);
                            if (ln != null && !laneNames.Contains(ln))
                            {
                                laneNames.Add(ln);
                            }
                        }
                    }
                    if (utilityLanes == 0 || types == UtilityTypes.None)
                    {
                        model.EdgesWithoutUtilityLane++;
                        continue;
                    }
                    PrefabBase prefabBase = prefabSystem.GetPrefab<PrefabBase>(refs[i].m_Prefab);
                    string prefabName = prefabBase != null ? prefabBase.name : "<unknown>";
                    bool explicitCarrier = prefabBase is PowerLinePrefab || prefabBase is PipelinePrefab
                        || prefabName.IndexOf("High-voltage", StringComparison.OrdinalIgnoreCase) >= 0
                        || prefabName.IndexOf("Pipe", StringComparison.OrdinalIgnoreCase) >= 0;
                    var carrier = new DiagUtilityCarrier
                    {
                        Edge = edge,
                        Prefab = prefabName,
                        ExplicitCarrier = explicitCarrier,
                        PartOfBuilding = EntityManager.HasComponent<Game.Common.Owner>(edge),
                        Types = types,
                        Flags = flags,
                        Start = curves[i].m_Bezier.a,
                        End = curves[i].m_Bezier.d,
                        Length = curves[i].m_Length,
                        StartNode = edgeData[i].m_Start,
                        EndNode = edgeData[i].m_End,
                        UtilityLaneCount = utilityLanes,
                        LanePrefabs = laneNames,
                    };
                    model.CarrierEdges.Add(carrier);
                    model.CarrierByEdge[edge] = carrier;
                }
            }
            edgeQuery.Dispose();
        }

        /// <summary>
        /// Builds the utility inventory and (when includeGraph) the unverified static graph:
        /// carrier edges are joined when they share a net node (Edge.m_Start/m_End); a building
        /// belongs to an island of a domain when it has the matching consumer/producer component
        /// and its frontage road (Building.m_RoadEdge) carries that domain's UtilityLane.
        /// This is a topology-only approximation: it does not read native flow/pressure/voltage.
        /// </summary>
        private DiagUtilityModel BuildUtilityModel(bool includeGraph)
        {
            var model = new DiagUtilityModel();
            DiagScanUtilityFacilities(model);
            DiagScanUtilityCarriers(model);
            if (!includeGraph)
            {
                return model;
            }
            model.GraphBuilt = true;
            foreach (string domain in kDiagUtilityDomains)
            {
                UtilityTypes mask = DiagDomainMask(domain);
                List<DiagUtilityCarrier> edges = model.CarrierEdges
                    .Where(c => (c.Types & mask) != UtilityTypes.None)
                    .OrderBy(c => c.Edge.Index)
                    .ToList();
                var parent = new Dictionary<Entity, Entity>();
                foreach (DiagUtilityCarrier c in edges)
                {
                    parent[c.Edge] = c.Edge;
                }
                var nodeFirst = new Dictionary<Entity, Entity>();
                foreach (DiagUtilityCarrier c in edges)
                {
                    foreach (Entity node in new[] { c.StartNode, c.EndNode })
                    {
                        if (node == Entity.Null)
                        {
                            continue;
                        }
                        if (nodeFirst.TryGetValue(node, out Entity first))
                        {
                            DiagUnion(parent, first, c.Edge);
                        }
                        else
                        {
                            nodeFirst[node] = c.Edge;
                        }
                    }
                }
                string prefix = domain == "electricity" ? "e" : domain == "water" ? "w" : "s";
                var groups = new Dictionary<Entity, DiagIsland>();
                var islands = new List<DiagIsland>();
                var lookup = new Dictionary<Entity, DiagIsland>();
                foreach (DiagUtilityCarrier c in edges)
                {
                    Entity root = DiagFind(parent, c.Edge);
                    if (!groups.TryGetValue(root, out DiagIsland island))
                    {
                        island = new DiagIsland { Id = prefix + "-" + (islands.Count + 1).ToString(CultureInfo.InvariantCulture), Domain = domain };
                        groups[root] = island;
                        islands.Add(island);
                    }
                    island.Edges.Add(c);
                    lookup[c.Edge] = island;
                    model.GraphEdges++;
                    if (c.StartNode != Entity.Null) island.NetNodes.Add(c.StartNode);
                    if (c.EndNode != Entity.Null) island.NetNodes.Add(c.EndNode);
                    foreach (string typeName in DiagUtilityTypeNames(c.Types & mask))
                    {
                        island.CarrierTypeCounts[typeName] = island.CarrierTypeCounts.TryGetValue(typeName, out int count) ? count + 1 : 1;
                    }
                }
                model.IslandsByDomain[domain] = islands;
                model.IslandOfEdge[domain] = lookup;
            }

            // Sources (producers / treatment) attach through their own frontage road.
            foreach (DiagUtilityFacility f in model.Facilities)
            {
                if (!f.Producer)
                {
                    continue;
                }
                Entity frontage = EntityManager.GetComponentData<Building>(f.Entity).m_RoadEdge;
                DiagIsland island = DiagIslandForEdge(model, f.Domain, frontage);
                if (island != null)
                {
                    island.Sources.Add(f);
                    if (f.Enabled)
                    {
                        island.EnabledSources++;
                        if (f.Capacity.HasValue)
                        {
                            island.CapacityKnown = true;
                            island.SourceCapacity += f.Capacity.Value;
                        }
                        if (f.Output.HasValue)
                        {
                            island.SourceOutput += f.Output.Value;
                        }
                    }
                }
                else
                {
                    model.Unassigned.Add(new DiagUnassignedBuilding
                    {
                        Entity = f.Entity,
                        Prefab = f.Prefab,
                        Domain = f.Domain,
                        Role = "source",
                        Reason = DiagFrontageReason(model, f.Domain, frontage),
                        Position = f.Position,
                    });
                }
            }

            // Consumers attach through the same frontage road; load = wanted consumption.
            using (NativeArray<Entity> buildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity building in buildings)
                {
                    bool hasECons = EntityManager.HasComponent<Game.Buildings.ElectricityConsumer>(building);
                    bool hasWCons = EntityManager.HasComponent<Game.Buildings.WaterConsumer>(building);
                    if (!hasECons && !hasWCons)
                    {
                        continue;
                    }
                    Entity frontage = EntityManager.GetComponentData<Building>(building).m_RoadEdge;
                    string prefabName = PrefabNameOf(building);
                    float3 position = EntityManager.GetComponentData<Transform>(building).m_Position;
                    if (hasECons)
                    {
                        Game.Buildings.ElectricityConsumer c = EntityManager.GetComponentData<Game.Buildings.ElectricityConsumer>(building);
                        DiagAssignConsumer(model, building, prefabName, "electricity", frontage, c.m_WantedConsumption, c.m_FulfilledConsumption, position);
                    }
                    if (hasWCons)
                    {
                        Game.Buildings.WaterConsumer c = EntityManager.GetComponentData<Game.Buildings.WaterConsumer>(building);
                        DiagAssignConsumer(model, building, prefabName, "water", frontage, c.m_WantedConsumption, c.m_FulfilledFresh, position);
                        DiagAssignConsumer(model, building, prefabName, "sewage", frontage, c.m_WantedConsumption, c.m_FulfilledSewage, position);
                    }
                }
            }
            return model;
        }

        private static DiagIsland DiagIslandForEdge(DiagUtilityModel model, string domain, Entity frontageEdge)
        {
            if (frontageEdge == Entity.Null)
            {
                return null;
            }
            if (model.IslandOfEdge.TryGetValue(domain, out Dictionary<Entity, DiagIsland> lookup) && lookup.TryGetValue(frontageEdge, out DiagIsland island))
            {
                return island;
            }
            return null;
        }

        private static string DiagFrontageReason(DiagUtilityModel model, string domain, Entity frontageEdge)
        {
            if (frontageEdge == Entity.Null)
            {
                return "no_frontage_road";
            }
            if (!model.CarrierByEdge.ContainsKey(frontageEdge))
            {
                return model.EdgesWithoutLaneBuffer > 0 ? "frontage_road_carries_no_utility_lane" : "frontage_road_not_scanned";
            }
            UtilityTypes mask = DiagDomainMask(domain);
            return (model.CarrierByEdge[frontageEdge].Types & mask) == UtilityTypes.None
                ? "frontage_road_carries_no_" + domain + "_lane"
                : "frontage_road_not_in_domain_graph";
        }

        private void DiagAssignConsumer(DiagUtilityModel model, Entity building, string prefabName, string domain, Entity frontage, int wanted, int fulfilled, float3 position)
        {
            DiagIsland island = DiagIslandForEdge(model, domain, frontage);
            if (island == null)
            {
                model.Unassigned.Add(new DiagUnassignedBuilding
                {
                    Entity = building,
                    Prefab = prefabName,
                    Domain = domain,
                    Role = "consumer",
                    Reason = DiagFrontageReason(model, domain, frontage),
                    Position = position,
                });
                return;
            }
            island.LoadKnown = true;
            island.LoadWanted += wanted;
            island.LoadFulfilled += fulfilled;
            island.AssignedBuildings.Add(building);
            if (!model.Assignments.TryGetValue(building, out Dictionary<string, DiagIsland> byDomain))
            {
                byDomain = new Dictionary<string, DiagIsland>(StringComparer.Ordinal);
                model.Assignments[building] = byDomain;
            }
            byDomain[domain] = island;
        }

        private static bool DiagInRegion(float3 position, bool region, float2 center, float radius)
        {
            return !region || math.distance(position.xz, center) <= radius;
        }

        // ------------------------------------------------------------------ GET /city/utility-topology

        private BridgeResponse GetUtilityTopology(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            string domain = "all";
            if (request.Query.TryGetValue("domain", out string rawDomain) && !string.IsNullOrWhiteSpace(rawDomain))
            {
                domain = rawDomain.Trim().ToLowerInvariant();
                if (domain != "all" && Array.IndexOf(kDiagUtilityDomains, domain) < 0)
                {
                    return BridgeResponse.Error(400, "domain must be all|electricity|water|sewage");
                }
            }
            string mode = "summary";
            if (request.Query.TryGetValue("mode", out string rawMode) && !string.IsNullOrWhiteSpace(rawMode))
            {
                mode = rawMode.Trim().ToLowerInvariant();
                if (mode != "summary" && mode != "full")
                {
                    return BridgeResponse.Error(400, "mode must be summary|full");
                }
            }
            bool full = mode == "full";
            bool experimental = request.TryGetBool("experimental", out bool rawExperimental) && rawExperimental;
            bool includeCarriers = request.TryGetBool("includeCarriers", out bool rawCarriers) ? rawCarriers : full;
            bool includeBuildings = request.TryGetBool("includeBuildings", out bool rawBuildings) ? rawBuildings : full;
            int limit = request.TryGetInt("limit", out int rawLimit) ? math.clamp(rawLimit, 1, 5000) : 2000;
            bool region = request.TryGetFloat("x", out float rx) & request.TryGetFloat("z", out float rz);
            float radius = request.TryGetFloat("radius", out float rawRadius) ? math.max(1f, rawRadius) : 500f;
            float2 center = new float2(rx, rz);

            DiagFrame start = ReadDiagFrame();
            var warnings = new List<string>();
            JObject services = DiagParse(GetServices());
            if (services == null)
            {
                return BridgeResponse.Error(503, "GET /city/services did not return a JSON object");
            }
            bool runModel = full && experimental;
            if (full && !experimental)
            {
                warnings.Add("mode=full without experimental=true: the UtilityLane/frontage graph was not run (islands/buildings assignments are empty); pass experimental=true to run the unverified static model");
            }
            DiagUtilityModel model = BuildUtilityModel(runModel);
            if (runModel)
            {
                warnings.Add("islands/buildings come from the unverified static UtilityLane + frontage-road model; it is not calibrated against native electricity/water flow and must not be used for green conclusions or automatic actions");
            }
            List<DiagIcon> icons = ScanDiagIcons(out Dictionary<string, int> iconCounts);

            List<DiagUtilityFacility> facilities = model.Facilities
                .Where(f => domain == "all" || f.Domain == domain)
                .Where(f => DiagInRegion(f.Position, region, center, radius))
                .OrderBy(f => f.Domain, StringComparer.Ordinal).ThenBy(f => f.Entity.Index).ToList();
            int elecFacilityCount = model.Facilities.Count(f => f.Domain == "electricity" && f.Producer);
            int waterFacilityCount = model.Facilities.Count(f => f.Domain == "water" && f.Producer);
            int sewageFacilityCount = model.Facilities.Count(f => f.Domain == "sewage" && f.Producer);

            JToken elec = services["electricity"];
            JToken water = services["water"];
            JToken garbage = services["garbage"];
            long elecProduction = elec != null && elec["production"] != null ? elec["production"].Value<long>() : 0;
            long elecConsumption = elec != null && elec["consumption"] != null ? elec["consumption"].Value<long>() : 0;
            long elecFulfilled = elec != null && elec["fulfilledConsumption"] != null ? elec["fulfilledConsumption"].Value<long>() : 0;
            long batteryCharge = elec != null && elec["batteryCharge"] != null ? elec["batteryCharge"].Value<long>() : 0;
            long batteryCapacity = elec != null && elec["batteryCapacity"] != null ? elec["batteryCapacity"].Value<long>() : 0;
            long freshCap = water != null && water["freshCapacity"] != null ? water["freshCapacity"].Value<long>() : 0;
            long freshUse = water != null && water["freshConsumption"] != null ? water["freshConsumption"].Value<long>() : 0;
            long sewageCap = water != null && water["sewageCapacity"] != null ? water["sewageCapacity"].Value<long>() : 0;
            long sewageUse = water != null && water["sewageConsumption"] != null ? water["sewageConsumption"].Value<long>() : 0;

            var summary = new Dictionary<string, object>();
            if (domain == "all" || domain == "electricity")
            {
                summary["electricity"] = new
                {
                    production = elecProduction,
                    consumption = elecConsumption,
                    fulfilledConsumption = elecFulfilled,
                    batteryCharge,
                    batteryCapacity,
                    reservePercent = batteryCapacity > 0 ? DiagPercent(batteryCharge, batteryCapacity) : null,
                    import = elec != null && elec["import"] != null ? elec["import"].Value<long>() : 0,
                    export = elec != null && elec["export"] != null ? elec["export"].Value<long>() : 0,
                    facilities = elecFacilityCount,
                    facilitiesKnown = true,
                };
            }
            if (domain == "all" || domain == "water")
            {
                summary["water"] = new
                {
                    freshCapacity = freshCap,
                    freshConsumption = freshUse,
                    freshLoadPercent = DiagPercent(freshUse, freshCap),
                    sewageCapacity = sewageCap,
                    sewageConsumption = sewageUse,
                    sewageLoadPercent = DiagPercent(sewageUse, sewageCap),
                    facilities = waterFacilityCount,
                };
            }
            if (domain == "all" || domain == "sewage")
            {
                summary["sewage"] = new
                {
                    capacity = sewageCap,
                    consumption = sewageUse,
                    loadPercent = DiagPercent(sewageUse, sewageCap),
                    freshCapacity = freshCap,
                    freshConsumption = freshUse,
                    facilities = sewageFacilityCount,
                };
            }
            if (domain == "all")
            {
                summary["garbage"] = new { accumulationRate = garbage != null && garbage["accumulationRate"] != null ? garbage["accumulationRate"].Value<long>() : 0 };
            }

            var facilityJson = new List<object>();
            foreach (DiagUtilityFacility f in facilities.Take(limit))
            {
                facilityJson.Add(new
                {
                    entity = DiagEntityJson(f.Entity),
                    prefab = f.Prefab,
                    domain = f.Domain,
                    kind = f.Kind,
                    position = new { x = DiagRound(f.Position.x, 1), y = DiagRound(f.Position.y, 2), z = DiagRound(f.Position.z, 1) },
                    enabled = f.Enabled,
                    inactive = f.Inactive,
                    optionMask = f.OptionMask,
                    toggleSupported = f.ToggleSupported,
                    employees = f.Employees,
                    maxWorkers = f.MaxWorkers,
                    capacity = f.Capacity,
                    output = f.Output,
                    pollution = f.Pollution.HasValue ? DiagRound(f.Pollution.Value, 3) : null,
                    lastPurified = f.LastPurified,
                    wantedConsumption = f.WantedConsumption,
                    fulfilledConsumption = f.FulfilledConsumption,
                    components = f.Components,
                    source = "ecs:Building.m_OptionMask+Employee+WorkProvider+utility-components",
                });
            }
            var unrecognizedJson = new List<object>();
            foreach (DiagUnrecognizedFacility u in model.Unrecognized.Where(u => domain == "all" || domain == "electricity" || domain == "water" || domain == "sewage").Where(u => DiagInRegion(u.Position, region, center, radius)).OrderBy(u => u.Entity.Index).Take(limit))
            {
                unrecognizedJson.Add(new
                {
                    entity = DiagEntityJson(u.Entity),
                    prefab = u.Prefab,
                    position = new { x = DiagRound(u.Position.x, 1), y = DiagRound(u.Position.y, 2), z = DiagRound(u.Position.z, 1) },
                    components = u.Components,
                    reason = u.Reason,
                });
            }

            // ---- carriers
            List<DiagUtilityCarrier> carriersInScope = model.CarrierEdges
                .Where(c => domain == "all" || (c.Types & DiagDomainMask(domain)) != UtilityTypes.None)
                .Where(c => DiagInRegion(c.Start, region, center, radius) || DiagInRegion(c.End, region, center, radius))
                .OrderBy(c => c.Edge.Index).ToList();
            bool carriersTruncated = false;
            var explicitJson = new List<object>();
            if (includeCarriers)
            {
                List<DiagUtilityCarrier> explicitEdges = carriersInScope.Where(c => c.ExplicitCarrier).ToList();
                carriersTruncated = explicitEdges.Count > limit;
                foreach (DiagUtilityCarrier c in explicitEdges.Take(limit))
                {
                    explicitJson.Add(new
                    {
                        entity = DiagEntityJson(c.Edge),
                        prefab = c.Prefab,
                        kinds = DiagUtilityTypeNames(c.Types),
                        from = new { x = DiagRound(c.Start.x, 1), y = DiagRound(c.Start.y, 1), z = DiagRound(c.Start.z, 1) },
                        to = new { x = DiagRound(c.End.x, 1), y = DiagRound(c.End.y, 1), z = DiagRound(c.End.z, 1) },
                        lengthMeters = DiagRound(c.Length, 1),
                        partOfBuilding = c.PartOfBuilding,
                        utilityLanes = c.UtilityLaneCount,
                        lanePrefabs = c.LanePrefabs,
                        flags = c.Flags.ToString(),
                    });
                }
            }
            var typeCounts = new Dictionary<string, object>();
            foreach (string d in kDiagUtilityDomains)
            {
                if (domain != "all" && domain != d)
                {
                    continue;
                }
                UtilityTypes mask = DiagDomainMask(d);
                List<DiagUtilityCarrier> inDomain = carriersInScope.Where(c => (c.Types & mask) != UtilityTypes.None).ToList();
                typeCounts[d] = new
                {
                    carrierEdges = inDomain.Count,
                    implicitRoadEdges = inDomain.Count(c => !c.ExplicitCarrier),
                    explicitEdges = inDomain.Count(c => c.ExplicitCarrier),
                    partOfBuildingEdges = inDomain.Count(c => c.PartOfBuilding),
                };
            }
            var carriers = new
            {
                included = includeCarriers,
                inventoryComplete = true,
                roadsAsImplicitCarriers = true,
                scannedEdges = model.ScannedEdges,
                edgesWithoutLaneBuffer = model.EdgesWithoutLaneBuffer,
                edgesWithoutUtilityLane = model.EdgesWithoutUtilityLane,
                unclassifiedUtilityLanes = model.UnclassifiedUtilityLanes,
                domainCounts = typeCounts,
                @explicit = explicitJson,
                excluded = new[]
                {
                    new { reason = "edge_has_no_utility_lane", count = model.EdgesWithoutLaneBuffer + model.EdgesWithoutUtilityLane },
                    new { reason = "utility_lane_without_prefab_type", count = model.UnclassifiedUtilityLanes },
                },
                truncated = carriersTruncated,
                note = "implicit carriers are road/other net edges whose SubLane buffer contains runtime Game.Net.UtilityLane lanes; the utility kind comes from the lane prefab's Game.Prefabs.UtilityLane.m_UtilityType. Explicit = PowerLinePrefab/PipelinePrefab or a prefab name containing High-voltage/Pipe.",
            };

            // ---- islands + buildings (only computed for mode=full&experimental=true)
            var islandsJson = new List<object>();
            if (runModel)
            {
                foreach (string d in kDiagUtilityDomains)
                {
                    if (domain != "all" && domain != d)
                    {
                        continue;
                    }
                    if (!model.IslandsByDomain.TryGetValue(d, out List<DiagIsland> islands))
                    {
                        continue;
                    }
                    foreach (DiagIsland island in islands)
                    {
                        var sourcesJson = new List<object>();
                        foreach (DiagUtilityFacility s in island.Sources.OrderBy(x => x.Entity.Index))
                        {
                            sourcesJson.Add(new { entity = DiagEntityJson(s.Entity), prefab = s.Prefab, enabled = s.Enabled, capacity = s.Capacity, output = s.Output });
                        }
                        long? deficit = island.CapacityKnown && island.LoadKnown ? Math.Max(0L, island.LoadWanted - island.SourceCapacity) : (long?)null;
                        islandsJson.Add(new
                        {
                            id = island.Id,
                            domain = island.Domain,
                            nodeCount = island.NetNodes.Count,
                            edgeCount = island.Edges.Count,
                            carrierTypes = island.CarrierTypeCounts,
                            sources = sourcesJson,
                            sourceCount = island.Sources.Count,
                            enabledSources = island.EnabledSources,
                            sourceCapacity = island.CapacityKnown ? island.SourceCapacity : (long?)null,
                            sourceOutput = island.Sources.Count > 0 ? island.SourceOutput : (long?)null,
                            load = island.LoadKnown ? island.LoadWanted : (long?)null,
                            loadFulfilled = island.LoadKnown ? island.LoadFulfilled : (long?)null,
                            loadPercent = island.CapacityKnown && island.LoadKnown ? DiagPercent(island.LoadWanted, island.SourceCapacity) : null,
                            buildingsAssigned = island.AssignedBuildings.Count,
                            deficitEstimate = deficit,
                            confidence = kDiagUtilityConfidence,
                            warnings = new[] { "static topology model; no native flow/pressure/voltage data is read" },
                        });
                    }
                }
            }

            var buildingsJson = new List<object>();
            var unassignedJson = new List<object>();
            bool buildingsTruncated = false;
            bool unassignedTruncated = false;
            if (full && includeBuildings)
            {
                var listed = new List<KeyValuePair<Entity, object>>();
                using (NativeArray<Entity> allBuildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
                {
                    foreach (Entity b in allBuildings.OrderBy(e => e.Index))
                    {
                        float3 position = EntityManager.GetComponentData<Transform>(b).m_Position;
                        if (!DiagInRegion(position, region, center, radius))
                        {
                            continue;
                        }
                        bool eProd = EntityManager.HasComponent<Game.Buildings.ElectricityProducer>(b);
                        bool eCons = EntityManager.HasComponent<Game.Buildings.ElectricityConsumer>(b);
                        bool wPump = EntityManager.HasComponent<Game.Buildings.WaterPumpingStation>(b);
                        bool outlet = EntityManager.HasComponent<Game.Buildings.SewageOutlet>(b);
                        bool wCons = EntityManager.HasComponent<Game.Buildings.WaterConsumer>(b);
                        if (!eProd && !eCons && !wPump && !outlet && !wCons)
                        {
                            continue;
                        }
                        Entity prefabEntity = EntityManager.GetComponentData<PrefabRef>(b).m_Prefab;
                        Game.Prefabs.BuildingFlags flags = default;
                        if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.BuildingData>(prefabEntity))
                        {
                            flags = EntityManager.GetComponentData<Game.Prefabs.BuildingData>(prefabEntity).m_Flags;
                        }
                        Entity frontage = EntityManager.GetComponentData<Building>(b).m_RoadEdge;
                        UtilityTypes frontageTypes = frontage != Entity.Null && model.CarrierByEdge.TryGetValue(frontage, out DiagUtilityCarrier frontageCarrier) ? frontageCarrier.Types : UtilityTypes.None;
                        string assignmentE = null;
                        string assignmentW = null;
                        string assignmentS = null;
                        if (runModel && model.Assignments.TryGetValue(b, out Dictionary<string, DiagIsland> byDomain))
                        {
                            if (byDomain.TryGetValue("electricity", out DiagIsland ie)) assignmentE = ie.Id;
                            if (byDomain.TryGetValue("water", out DiagIsland iw)) assignmentW = iw.Id;
                            if (byDomain.TryGetValue("sewage", out DiagIsland isl)) assignmentS = isl.Id;
                        }
                        var row = new
                        {
                            entity = DiagEntityJson(b),
                            prefab = PrefabNameOf(b),
                            position = new { x = DiagRound(position.x, 1), y = DiagRound(position.y, 2), z = DiagRound(position.z, 1) },
                            frontageRoad = frontage != Entity.Null ? DiagEntityJson(frontage) : null,
                            frontageUtilityTypes = DiagUtilityTypeNames(frontageTypes),
                            buildingFlags = new
                            {
                                hasLowVoltageNode = (flags & Game.Prefabs.BuildingFlags.HasLowVoltageNode) != 0,
                                hasWaterNode = (flags & Game.Prefabs.BuildingFlags.HasWaterNode) != 0,
                                hasSewageNode = (flags & Game.Prefabs.BuildingFlags.HasSewageNode) != 0,
                                requireRoad = (flags & Game.Prefabs.BuildingFlags.RequireRoad) != 0,
                            },
                            components = new { electricityProducer = eProd, electricityConsumer = eCons, waterPumpingStation = wPump, sewageOutlet = outlet, waterConsumer = wCons },
                            assignments = new { electricity = assignmentE, water = assignmentW, sewage = assignmentS },
                        };
                        listed.Add(new KeyValuePair<Entity, object>(b, row));
                    }
                }
                buildingsTruncated = listed.Count > limit;
                foreach (KeyValuePair<Entity, object> item in listed.Take(limit))
                {
                    buildingsJson.Add(item.Value);
                }
                foreach (DiagUnassignedBuilding u in model.Unassigned.Where(u => domain == "all" || u.Domain == domain).Where(u => DiagInRegion(u.Position, region, center, radius)).OrderBy(u => u.Domain, StringComparer.Ordinal).ThenBy(u => u.Entity.Index))
                {
                    if (unassignedJson.Count >= limit * 2)
                    {
                        unassignedTruncated = true;
                        break;
                    }
                    unassignedJson.Add(new
                    {
                        entity = DiagEntityJson(u.Entity),
                        prefab = u.Prefab,
                        domain = u.Domain,
                        role = u.Role,
                        reason = u.Reason,
                        position = new { x = DiagRound(u.Position.x, 1), z = DiagRound(u.Position.z, 1) },
                    });
                }
            }

            // ---- alerts: utility-related in-world icons (observed, not causal)
            string[] alertKeys = { "powerline", "electricity", "water", "sewage", "pipeline", "dirty water", "ground pollution", "turned off", "no power", "not connected" };
            var alertGroups = new Dictionary<string, List<DiagIcon>>(StringComparer.Ordinal);
            foreach (DiagIcon icon in icons)
            {
                string lower = icon.Type.ToLowerInvariant();
                if (!alertKeys.Any(k => lower.Contains(k)))
                {
                    continue;
                }
                if (!alertGroups.TryGetValue(icon.Type, out List<DiagIcon> list))
                {
                    list = new List<DiagIcon>();
                    alertGroups[icon.Type] = list;
                }
                list.Add(icon);
            }
            var alerts = new List<object>();
            foreach (KeyValuePair<string, List<DiagIcon>> pair in alertGroups.OrderByDescending(p => p.Value.Count).ThenBy(p => p.Key, StringComparer.Ordinal))
            {
                var targets = new List<object>();
                foreach (DiagIcon icon in pair.Value.Take(25))
                {
                    if (icon.Owner != Entity.Null)
                    {
                        targets.Add(new { entity = DiagEntityJson(icon.Owner), prefab = icon.OwnerPrefab });
                    }
                }
                alerts.Add(new { type = pair.Key, count = pair.Value.Count, targets, targetsTruncated = pair.Value.Count > 25 });
            }

            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = "cs2-diag/utility-topology-v1",
                snapshot = BuildDiagSnapshot(start, end),
                domain,
                mode,
                experimental,
                confidence = runModel ? kDiagUtilityConfidence : null,
                summary = new { electricity = summary.ContainsKey("electricity") ? summary["electricity"] : null, water = summary.ContainsKey("water") ? summary["water"] : null, sewage = summary.ContainsKey("sewage") ? summary["sewage"] : null, garbage = summary.ContainsKey("garbage") ? summary["garbage"] : null },
                facilities = facilityJson,
                unrecognized = unrecognizedJson,
                carriers,
                islands = islandsJson,
                buildings = buildingsJson,
                unassigned = unassignedJson,
                buildingsTruncated = buildingsTruncated,
                unassignedTruncated = unassignedTruncated,
                alerts,
                coverage = new
                {
                    aggregate = true,
                    facilityInventory = "ecs-components",
                    explicitCarriers = includeCarriers ? "complete-scan" : "not-returned",
                    implicitCarrierModel = includeCarriers ? "utility-lane-sub-lanes" : "not-returned",
                    islandMembership = runModel,
                    nativeFlow = false,
                    confidence = runModel ? kDiagUtilityConfidence : null,
                    limitations = new[]
                    {
                        "aggregate numbers equal GET /city/services in the same frame; they are game statistics units, not MW/m3",
                        "roads carry utilities through UtilityLane sub-lanes; NetData layers alone do not show pipes/low-voltage",
                        "islands/buildings use a static UtilityLane + frontage-road (Building.m_RoadEdge) model; there is no native flow/pressure/voltage data here",
                        "the model is unverified and not calibrated against the game; never treat it as green or as a basis for automatic switching",
                    },
                },
                warnings,
            });
        }

        // ------------------------------------------------------------------ GET /city/toggle-impact

        private BridgeResponse GetToggleImpact(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            if (!request.TryGetInt("index", out int index) || !request.TryGetInt("version", out int version))
            {
                return BridgeResponse.Error(400, "provide ?index=<int>&version=<int> (from /city/buildings or a notification target) and ?enabled=true|false");
            }
            if (!request.TryGetBool("enabled", out bool proposedEnabled))
            {
                return BridgeResponse.Error(400, "provide ?enabled=true|false (the PROPOSED target state; nothing is executed)");
            }
            Entity entity = DiagEntityRef(index, version);
            if (!EntityManager.Exists(entity) || !EntityManager.HasComponent<Building>(entity))
            {
                return BridgeResponse.Error(404, $"building entity {index}:{version} was not found (stale id?)");
            }
            string checkpointName = request.Query.TryGetValue("checkpointName", out string rawCheckpoint) && !string.IsNullOrWhiteSpace(rawCheckpoint) ? rawCheckpoint.Trim() : null;
            bool experimental = request.TryGetBool("experimental", out bool rawExperimental) && rawExperimental;

            DiagFrame start = ReadDiagFrame();
            Building building = EntityManager.GetComponentData<Building>(entity);
            float3 targetPosition = EntityManager.HasComponent<Transform>(entity) ? EntityManager.GetComponentData<Transform>(entity).m_Position : float3.zero;
            string prefabName = PrefabNameOf(entity);
            bool inactive = (building.m_OptionMask & (1u << (int)BuildingOption.Inactive)) != 0u;
            bool enabled = !inactive;
            int employees = EntityManager.HasBuffer<Game.Companies.Employee>(entity) ? EntityManager.GetBuffer<Game.Companies.Employee>(entity, isReadOnly: true).Length : 0;
            bool toggleSupported = EntityManager.HasComponent<Game.Policies.Policy>(entity) && EntityManager.HasComponent<Game.Buildings.Efficiency>(entity);
            bool eProd = EntityManager.HasComponent<Game.Buildings.ElectricityProducer>(entity);
            bool eCons = EntityManager.HasComponent<Game.Buildings.ElectricityConsumer>(entity);
            bool wPump = EntityManager.HasComponent<Game.Buildings.WaterPumpingStation>(entity);
            bool outlet = EntityManager.HasComponent<Game.Buildings.SewageOutlet>(entity);
            bool wCons = EntityManager.HasComponent<Game.Buildings.WaterConsumer>(entity);
            var domains = new List<string>();
            if (eProd) domains.Add("electricity");
            if (wPump) domains.Add("water");
            if (outlet) domains.Add("sewage");
            var warnings = new List<string> { "No changes were made. This endpoint only predicts and builds a manual rollback plan; writesPerformed is always false." };

            var predicted = new Dictionary<string, object>();
            object electricity = new { remainingIslandSourceCapacity = (long?)null, islandLoad = (long?)null, marginPercent = (double?)null, affectedBuildings = (int?)null, affectedBuildingRefs = (object)new object[0], risk = "unknown", islandId = (string)null, sourceReduction = (long?)null };
            object waterPred = new { risk = "unknown" };
            object sewagePred = new { risk = "unknown" };
            object servicePred = new { domain = (string)null, affectedCapacityPercent = (double?)null, risk = "unknown" };
            string confidence = "insufficient";
            var limitations = new List<string>
            {
                "utility-topology full mode is a static unverified model; calibration against native flows and manual toggle experiments is pending",
                "no native flow/pressure/voltage data and no service capacity/efficiency prediction are read here",
                "service/coverage/alerts may lag several frames or game hours after a real toggle",
            };
            if (experimental && eProd)
            {
                DiagUtilityModel model = BuildUtilityModel(true);
                DiagIsland island = null;
                foreach (DiagIsland candidate in model.IslandsByDomain["electricity"])
                {
                    if (candidate.Sources.Any(s => s.Entity == entity))
                    {
                        island = candidate;
                        break;
                    }
                }
                if (island != null)
                {
                    Game.Buildings.ElectricityProducer producer = EntityManager.GetComponentData<Game.Buildings.ElectricityProducer>(entity);
                    long? reduction = proposedEnabled ? (long?)null : producer.m_Capacity;
                    long remaining = island.SourceCapacity - (proposedEnabled ? 0 : (enabled ? producer.m_Capacity : 0));
                    long? load = island.LoadKnown ? island.LoadWanted : (long?)null;
                    double? margin = island.CapacityKnown && island.LoadKnown && remaining > 0 ? DiagPercent(remaining - island.LoadWanted, remaining) : null;
                    string risk = margin.HasValue && margin.Value < 0 ? "high" : "unknown";
                    var refs = island.AssignedBuildings.OrderBy(e => e.Index).Take(25).Select(e => (object)new { index = e.Index, version = e.Version, prefab = PrefabNameOf(e) }).ToList();
                    electricity = new
                    {
                        remainingIslandSourceCapacity = island.CapacityKnown ? remaining : (long?)null,
                        islandLoad = load,
                        marginPercent = margin,
                        affectedBuildings = island.AssignedBuildings.Count,
                        affectedBuildingRefs = refs,
                        risk,
                        islandId = island.Id,
                        sourceReduction = reduction,
                    };
                    confidence = kDiagUtilityConfidence;
                    warnings.Add("experimental=true: predicted electricity numbers come from the unverified static utility model; risk stays unknown unless the modeled margin is negative");
                }
                else
                {
                    warnings.Add("target electricity producer is not attached to any modeled island; prediction unavailable");
                }
            }
            else if (!experimental)
            {
                warnings.Add("prediction requires experimental=true; returning confidence=insufficient with null predictions (never green)");
            }
            predicted["electricity"] = electricity;
            predicted["water"] = waterPred;
            predicted["sewage"] = sewagePred;
            predicted["service"] = servicePred;

            string preferredCheckpoint = checkpointName ?? ("before-toggle-" + index.ToString(CultureInfo.InvariantCulture));
            string rollbackPath = "/build/toggle?index=" + index.ToString(CultureInfo.InvariantCulture) + "&version=" + version.ToString(CultureInfo.InvariantCulture) + "&enabled=" + (enabled ? "true" : "false");
            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = "cs2-diag/toggle-impact-v1",
                snapshot = BuildDiagSnapshot(start, end),
                target = new
                {
                    entity = DiagEntityJson(entity),
                    prefab = prefabName,
                    position = new { x = DiagRound(targetPosition.x, 2), y = DiagRound(targetPosition.y, 2), z = DiagRound(targetPosition.z, 2) },
                    enabled,
                    inactive,
                    optionMask = building.m_OptionMask,
                    employees,
                    toggleSupported,
                    proposedEnabled,
                    domains,
                },
                readOnly = true,
                writesPerformed = false,
                confidence,
                predicted,
                expectedAlerts = new object[0],
                knownCaveats = new[]
                {
                    "toggle emits the Out-of-Service policy; service/coverage/alerts may lag several frames or game hours",
                    "no atomic undo exists; side effects can include service loss, dirty water and fire/burn-down chains in extreme cases",
                    "entity ids change when buildings are replaced; re-read /city/buildings before any experiment",
                },
                rollbackPlan = new
                {
                    previousEnabled = enabled,
                    previousInactive = inactive,
                    reversibleByToggle = toggleSupported,
                    checkpointRequired = true,
                    preferredCheckpointName = preferredCheckpoint,
                    manualRollbackRequest = new
                    {
                        method = "POST",
                        path = rollbackPath,
                        requiresExplicitHumanApproval = true,
                        executed = false,
                    },
                    verifyAfterChange = new[]
                    {
                        "GET /state", "GET /city/overview", "GET /city/services", "GET /city/notifications?limit=500", "GET /city/service-budgets", "GET /build/tools/status",
                    },
                    fallback = "if service shortage persists/worsens or new severe alerts appear: stop automation, have a human reload the pre-experiment checkpoint via the game UI (or /game/load after explicit approval); entity ids must be re-read",
                },
                coverage = new
                {
                    predictionModel = "utility-topology(experimental static model)+service-diagnostics",
                    available = confidence != "insufficient",
                    calibrated = false,
                    limitations,
                },
                warnings,
            });
        }
    }
}
