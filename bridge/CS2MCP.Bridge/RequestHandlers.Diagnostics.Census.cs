using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Colossal.Mathematics;
using Game.City;
using Game.Net;
using Game.Prefabs;
using Game.Simulation;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Transform = Game.Objects.Transform;

namespace CS2MCP
{
    /// <summary>
    /// P0-1 read-only census diagnostics (task t8) for four domains:
    ///   GET /power/grid        — electricity census: explicit HV/LV line edges read from ECS,
    ///                            producer/consumer facilities, static islands and unassigned
    ///                            buildings from the existing UtilityLane + frontage model
    ///                            (confidence "unverified-model", nativeFlow=false), and nodes
    ///                            flagged when the static model attaches a producer through its
    ///                            frontage carrier. NOT a power-flow / voltage / stability model.
    ///   GET /tram/census       — independent tram tracks, roads whose Composition/NetCompositionData
    ///                            carries embedded tram track/stop flags, tram stops, lines, depots,
    ///                            live locked status of tram prefabs, heuristic straight-road list.
    ///   GET /bus/census        — bus stops (local / outside connections), bus lines, placed bus
    ///                            depots, bus depot/station/stop prefab locked status, city statistic.
    ///   GET /seaport/census    — ship stops (cargo / passenger / outside), ship lines with vehicles
    ///                            and cargo-on-board from the game UI helper, harbor buildings,
    ///                            harbor/ferry/seaway/line prefab locked status.
    ///
    /// All four routes are GET-only (DiagGetOnly), explicitly allow-listed as non-mutating in
    /// HttpBridgeServer.IsMutatingPath, and perform only read calls: existing private read-only
    /// handlers (GetServices / GetStatistics / GetNotifications / ListTransitStops /
    /// ListTransitLines), BuildUtilityModel (the same static model behind /city/utility-topology),
    /// PrefabSystem.GetPrefab, EntityManager.GetComponentData / HasComponent / HasBuffer /
    /// GetBuffer(..., isReadOnly: true) and read-only EntityQuery.ToEntityArray(Allocator.Temp).
    /// No component, entity, tool, file, save or game state is written by this file.
    ///
    /// Every response carries a "provenance" block separating:
    ///   realRead  — values read directly from ECS components / game systems / existing handlers;
    ///   derived   — arithmetic or classifications computed from those reads (not new game facts);
    ///   models    — static/heuristic models with explicit confidence and nativeFlow flags.
    ///
    /// Difference from existing routes: /city/utility-topology remains the general water/sewage/
    /// electricity graph model; /power/grid is an electricity-focused view that also lists real
    /// power-line entities and source-adjacent nodes, and never turns island arithmetic into a
    /// power-flow conclusion. /transit/stops and /transit/lines remain the raw transit lists
    /// (and reject type=ship); /tram/census, /bus/census and /seaport/census add domain rollups,
    /// prefab lock tables and ECS fields (e.g. embedded tram Composition flags) without changing
    /// those existing routes.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private static readonly HashSet<string> kCensusPowerLinePrefabs = new HashSet<string>(StringComparer.Ordinal)
        {
            "High-voltage Line",
            "High-voltage Ground Cable",
            "Low-voltage Line",
            "Low-voltage Ground Cable",
        };

        private static readonly string[] kCensusPowerNoticeTypes = { "Powerline Not Connected", "Electricity Notification" };

        // ---------------------------------------------------------------------------------------
        // Small data holders
        // ---------------------------------------------------------------------------------------
        private sealed class CensusPowerLineInfo
        {
            public Entity Entity;
            public string Prefab;
            public string CarrierLayer;
            public string CarrierClass;
            public Entity StartNode;
            public Entity EndNode;
            public bool StartExists;
            public bool EndExists;
            public float3 StartPosition;
            public float3 EndPosition;
            public float StoredLength;
            public float RecomputedLength;
            public bool HasElevation;
            public float2 Elevation;
            public int SameLayerEdgesAtStart;
            public int SameLayerEdgesAtEnd;
        }

        private sealed class CensusPowerSourceRef
        {
            public Entity Facility;
            public string Prefab;
            public bool Enabled;
            public long? Capacity;
            public long? Output;
            public Entity FrontageEdge;
            public string FrontagePrefab;
            public string CarrierTypes;
            public string IslandId;
        }

        private sealed class CensusPowerNodeInfo
        {
            public Entity Entity;
            public bool HasPosition;
            public float3 Position;
            public readonly List<CensusPowerLineInfo> IncidentLines = new List<CensusPowerLineInfo>();
            public readonly List<CensusPowerSourceRef> Sources = new List<CensusPowerSourceRef>();
            public readonly HashSet<string> IslandIds = new HashSet<string>(StringComparer.Ordinal);
        }

        // ---------------------------------------------------------------------------------------
        // Shared read-only helpers
        // ---------------------------------------------------------------------------------------
        private object CensusGameInfo(SimulationSystem sim, CityConfigurationSystem cityConfig)
        {
            return new
            {
                frameIndex = Convert.ToInt64(sim.frameIndex),
                paused = sim.selectedSpeed <= 0f,
                cityName = cityConfig.cityName,
            };
        }

        private JObject CensusTransitStopsJson(out int totalMatches)
        {
            totalMatches = 0;
            BridgeResponse response = ListTransitStops(DiagSubRequest("/transit/stops", "limit", "500"));
            JObject json = DiagParse(response);
            if (json != null && json["totalMatches"] != null)
            {
                try { totalMatches = json["totalMatches"].Value<int>(); } catch { totalMatches = 0; }
            }
            return json;
        }

        private JObject CensusTransitLinesJson(out int totalMatches)
        {
            totalMatches = 0;
            BridgeResponse response = ListTransitLines(DiagSubRequest("/transit/lines", "limit", "200", "includeStops", "true"));
            JObject json = DiagParse(response);
            if (json != null && json["totalMatches"] != null)
            {
                try { totalMatches = json["totalMatches"].Value<int>(); } catch { totalMatches = 0; }
            }
            return json;
        }

        private static List<JObject> CensusRows(JObject parent, string arrayKey)
        {
            var list = new List<JObject>();
            if (parent == null)
            {
                return list;
            }
            JArray array = parent[arrayKey] as JArray;
            if (array == null)
            {
                return list;
            }
            foreach (JToken token in array)
            {
                JObject obj = token as JObject;
                if (obj != null)
                {
                    list.Add(obj);
                }
            }
            return list;
        }

        private static string CensusString(JObject obj, string key)
        {
            if (obj == null)
            {
                return null;
            }
            JToken token = obj[key];
            if (token == null || token.Type == JTokenType.Null)
            {
                return null;
            }
            return token.Type == JTokenType.String ? (string)token : token.ToString();
        }

        private static long? CensusLong(JObject obj, string key)
        {
            if (obj == null)
            {
                return null;
            }
            JToken token = obj[key];
            if (token == null || token.Type == JTokenType.Null)
            {
                return null;
            }
            try
            {
                if (token.Type == JTokenType.Integer) return token.Value<long>();
                if (token.Type == JTokenType.Float) return (long)token.Value<double>();
                long parsed;
                if (long.TryParse(token.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed)) return parsed;
            }
            catch
            {
                return null;
            }
            return null;
        }

        private static bool CensusBool(JObject obj, string key)
        {
            if (obj == null)
            {
                return false;
            }
            JToken token = obj[key];
            if (token == null || token.Type == JTokenType.Null)
            {
                return false;
            }
            try
            {
                if (token.Type == JTokenType.Boolean) return token.Value<bool>();
            }
            catch
            {
                return false;
            }
            return false;
        }

        /// <summary>Reads PassengerCount* current value through the existing /city/statistics handler.</summary>
        private long? CensusStatisticCurrent(string statisticType, out string error)
        {
            error = null;
            BridgeResponse response = GetStatistics(DiagSubRequest("/city/statistics", "type", statisticType, "samples", "1"));
            JObject json = DiagParse(response);
            if (json == null)
            {
                error = "statistics handler returned no JSON for " + statisticType;
                return null;
            }
            long? current = CensusLong(json, "current");
            if (!current.HasValue)
            {
                error = "statistics handler returned no current value for " + statisticType + ": " + CensusString(json, "error");
            }
            return current;
        }

        /// <summary>All placed building prefabs whose name matches, with live lock/cost/lot/flags.</summary>
        private List<Dictionary<string, object>> CensusBuildingPrefabs(PrefabSystem prefabSystem, Func<string, bool> nameFilter)
        {
            var rows = new List<Dictionary<string, object>>();
            using (NativeArray<Entity> entities = BuildingPrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(entity);
                    if (prefab == null || prefab.name == null || !nameFilter(prefab.name))
                    {
                        continue;
                    }
                    var row = new Dictionary<string, object>
                    {
                        ["name"] = prefab.name,
                        ["type"] = prefab.GetType().Name,
                        ["locked"] = IsLocked(entity),
                    };
                    if (EntityManager.HasComponent<BuildingData>(entity))
                    {
                        BuildingData data = EntityManager.GetComponentData<BuildingData>(entity);
                        row["lotCells"] = new { width = data.m_LotSize.x, depth = data.m_LotSize.y };
                        row["lotMeters"] = new { width = data.m_LotSize.x * 8, depth = data.m_LotSize.y * 8 };
                    }
                    if (EntityManager.HasComponent<PlaceableObjectData>(entity))
                    {
                        PlaceableObjectData placeable = EntityManager.GetComponentData<PlaceableObjectData>(entity);
                        row["cost"] = placeable.m_ConstructionCost;
                        row["placementFlags"] = placeable.m_Flags.ToString();
                    }
                    if (EntityManager.HasComponent<TransportDepotData>(entity))
                    {
                        TransportDepotData depot = EntityManager.GetComponentData<TransportDepotData>(entity);
                        row["depotTransportType"] = TransitTypeName(depot.m_TransportType);
                        row["vehicleCapacity"] = depot.m_VehicleCapacity;
                    }
                    if (EntityManager.HasComponent<TransportStopData>(entity))
                    {
                        TransportStopData stop = EntityManager.GetComponentData<TransportStopData>(entity);
                        row["stopTransportType"] = TransitTypeName(stop.m_TransportType);
                        row["passenger"] = stop.m_PassengerTransport;
                        row["cargo"] = stop.m_CargoTransport;
                    }
                    rows.Add(row);
                }
            }
            rows.Sort((a, b) => string.CompareOrdinal((string)a["name"], (string)b["name"]));
            return rows;
        }

        /// <summary>Roadside stop prefabs (TransitStopPrefabQuery) for one transport type, live lock state.</summary>
        private List<Dictionary<string, object>> CensusRoadsideStopPrefabs(PrefabSystem prefabSystem, TransportType type)
        {
            var rows = new List<Dictionary<string, object>>();
            using (NativeArray<Entity> entities = TransitStopPrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    TransportStopData data = EntityManager.GetComponentData<TransportStopData>(entity);
                    if (data.m_TransportType != type)
                    {
                        continue;
                    }
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(entity);
                    if (prefab == null)
                    {
                        continue;
                    }
                    rows.Add(new Dictionary<string, object>
                    {
                        ["name"] = prefab.name,
                        ["type"] = prefab.GetType().Name,
                        ["transportType"] = TransitTypeName(data.m_TransportType),
                        ["passenger"] = data.m_PassengerTransport,
                        ["cargo"] = data.m_CargoTransport,
                        ["locked"] = IsLocked(entity),
                    });
                }
            }
            rows.Sort((a, b) => string.CompareOrdinal((string)a["name"], (string)b["name"]));
            return rows;
        }

        /// <summary>Transit line prefabs (TransitLinePrefabQuery) for one transport type, live lock state.</summary>
        private List<Dictionary<string, object>> CensusLinePrefabs(PrefabSystem prefabSystem, TransportType type)
        {
            var rows = new List<Dictionary<string, object>>();
            using (NativeArray<Entity> entities = TransitLinePrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    TransportLineData data = EntityManager.GetComponentData<TransportLineData>(entity);
                    if (data.m_TransportType != type)
                    {
                        continue;
                    }
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(entity);
                    if (prefab == null)
                    {
                        continue;
                    }
                    rows.Add(new Dictionary<string, object>
                    {
                        ["name"] = prefab.name,
                        ["type"] = prefab.GetType().Name,
                        ["transportType"] = TransitTypeName(data.m_TransportType),
                        ["passenger"] = data.m_PassengerTransport,
                        ["cargo"] = data.m_CargoTransport,
                        ["locked"] = IsLocked(entity),
                    });
                }
            }
            rows.Sort((a, b) => string.CompareOrdinal((string)a["name"], (string)b["name"]));
            return rows;
        }

        /// <summary>Placed transit depots (TransitDepotQuery) of one transport type, with position.</summary>
        private List<object> CensusPlacedDepots(PrefabSystem prefabSystem, TransportType type)
        {
            var rows = new List<KeyValuePair<Entity, object>>();
            using (NativeArray<Entity> depots = TransitDepotQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity depot in depots)
                {
                    Entity prefabEntity = EntityManager.GetComponentData<PrefabRef>(depot).m_Prefab;
                    if (!EntityManager.HasComponent<TransportDepotData>(prefabEntity))
                    {
                        continue;
                    }
                    TransportDepotData data = EntityManager.GetComponentData<TransportDepotData>(prefabEntity);
                    if (data.m_TransportType != type)
                    {
                        continue;
                    }
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(prefabEntity);
                    Transform transform = EntityManager.GetComponentData<Transform>(depot);
                    object flags = null;
                    int? available = null;
                    if (EntityManager.HasComponent<Game.Buildings.TransportDepot>(depot))
                    {
                        Game.Buildings.TransportDepot buildingDepot = EntityManager.GetComponentData<Game.Buildings.TransportDepot>(depot);
                        flags = buildingDepot.m_Flags.ToString();
                        available = buildingDepot.m_AvailableVehicles;
                    }
                    rows.Add(new KeyValuePair<Entity, object>(depot, new
                    {
                        entity = new { index = depot.Index, version = depot.Version },
                        prefab = prefab != null ? prefab.name : null,
                        transportType = TransitTypeName(data.m_TransportType),
                        position = new { x = transform.m_Position.x, y = transform.m_Position.y, z = transform.m_Position.z },
                        availableVehicles = available,
                        depotFlags = flags,
                        vehicleCapacity = data.m_VehicleCapacity,
                    }));
                }
            }
            rows.Sort((a, b) => a.Key.Index.CompareTo(b.Key.Index));
            return rows.Select(pair => pair.Value).ToList();
        }

        /// <summary>Placed buildings whose prefab name matches, ordered by entity index.</summary>
        private List<object> CensusPlacedBuildings(PrefabSystem prefabSystem, Func<string, bool> nameFilter)
        {
            var rows = new List<KeyValuePair<Entity, object>>();
            using (NativeArray<Entity> entities = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(entity).m_Prefab);
                    string name = prefab != null ? prefab.name : null;
                    if (name == null || !nameFilter(name))
                    {
                        continue;
                    }
                    Transform transform = EntityManager.GetComponentData<Transform>(entity);
                    rows.Add(new KeyValuePair<Entity, object>(entity, new
                    {
                        entity = new { index = entity.Index, version = entity.Version },
                        prefab = name,
                        position = new { x = transform.m_Position.x, y = transform.m_Position.y, z = transform.m_Position.z },
                        isSubBuilding = EntityManager.HasComponent<Game.Common.Owner>(entity),
                    }));
                }
            }
            rows.Sort((a, b) => a.Key.Index.CompareTo(b.Key.Index));
            return rows.Select(pair => pair.Value).ToList();
        }

        private static void CensusAddLocked(List<object> locked, IEnumerable<Dictionary<string, object>> rows, string category)
        {
            foreach (Dictionary<string, object> row in rows)
            {
                object lockedValue;
                if (row.TryGetValue("locked", out lockedValue) && lockedValue is bool && (bool)lockedValue)
                {
                    locked.Add(new { name = row["name"], category });
                }
            }
        }

        // ---------------------------------------------------------------------------------------
        // GET /power/grid
        // ---------------------------------------------------------------------------------------
        private int CensusCountSameLayerIncident(Entity node, Game.Net.Layer layer)
        {
            int count = 0;
            if (node.Equals(Entity.Null) || !EntityManager.Exists(node) || !EntityManager.HasComponent<Game.Net.Node>(node)
                || !EntityManager.HasBuffer<Game.Net.ConnectedEdge>(node))
            {
                return 0;
            }
            DynamicBuffer<Game.Net.ConnectedEdge> buffer = EntityManager.GetBuffer<Game.Net.ConnectedEdge>(node, isReadOnly: true);
            for (int i = 0; i < buffer.Length; i++)
            {
                Entity edge = buffer[i].m_Edge;
                if (!EntityManager.Exists(edge) || !EntityManager.HasComponent<PrefabRef>(edge))
                {
                    continue;
                }
                Entity prefabEntity = EntityManager.GetComponentData<PrefabRef>(edge).m_Prefab;
                if (!EntityManager.HasComponent<NetData>(prefabEntity))
                {
                    continue;
                }
                NetData data = EntityManager.GetComponentData<NetData>(prefabEntity);
                if ((data.m_RequiredLayers & layer) != 0)
                {
                    count++;
                }
            }
            return count;
        }

        private List<CensusPowerLineInfo> CensusScanPowerLines(PrefabSystem prefabSystem, out int excludedMarkers, out int excludedOtherPowerPrefabs, out int scannedEdges)
        {
            excludedMarkers = 0;
            excludedOtherPowerPrefabs = 0;
            scannedEdges = 0;
            var lines = new List<CensusPowerLineInfo>();
            using (NativeArray<Entity> entities = PlacedRoadQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    scannedEdges++;
                    PrefabRef prefabRef = EntityManager.GetComponentData<PrefabRef>(entity);
                    PrefabBase prefab;
                    try
                    {
                        prefab = prefabSystem.GetPrefab<PrefabBase>(prefabRef.m_Prefab);
                    }
                    catch
                    {
                        continue;
                    }
                    if (prefab == null || prefab.name == null || !string.Equals(prefab.GetType().Name, "PowerLinePrefab", StringComparison.Ordinal))
                    {
                        continue;
                    }
                    if (!kCensusPowerLinePrefabs.Contains(prefab.name))
                    {
                        if (prefab.name.IndexOf("Marker", StringComparison.OrdinalIgnoreCase) >= 0) excludedMarkers++;
                        else excludedOtherPowerPrefabs++;
                        continue;
                    }
                    NetData netData = EntityManager.HasComponent<NetData>(prefabRef.m_Prefab)
                        ? EntityManager.GetComponentData<NetData>(prefabRef.m_Prefab)
                        : default;
                    Game.Net.Layer layer = netData.m_RequiredLayers;
                    Game.Net.Edge edgeValue = EntityManager.GetComponentData<Game.Net.Edge>(entity);
                    Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(entity);
                    var info = new CensusPowerLineInfo
                    {
                        Entity = entity,
                        Prefab = prefab.name,
                        CarrierLayer = layer.ToString(),
                        CarrierClass = (layer & Game.Net.Layer.PowerlineHigh) != 0 ? "high-voltage"
                            : ((layer & Game.Net.Layer.PowerlineLow) != 0 ? "low-voltage" : "unknown"),
                        StartNode = edgeValue.m_Start,
                        EndNode = edgeValue.m_End,
                        StoredLength = curve.m_Length,
                        RecomputedLength = MathUtils.Length(curve.m_Bezier),
                        HasElevation = EntityManager.HasComponent<Game.Net.Elevation>(entity),
                    };
                    if (info.HasElevation)
                    {
                        info.Elevation = EntityManager.GetComponentData<Game.Net.Elevation>(entity).m_Elevation;
                    }
                    info.StartExists = EntityManager.Exists(info.StartNode) && EntityManager.HasComponent<Game.Net.Node>(info.StartNode);
                    info.EndExists = EntityManager.Exists(info.EndNode) && EntityManager.HasComponent<Game.Net.Node>(info.EndNode);
                    if (info.StartExists)
                    {
                        info.StartPosition = EntityManager.GetComponentData<Game.Net.Node>(info.StartNode).m_Position;
                        info.SameLayerEdgesAtStart = CensusCountSameLayerIncident(info.StartNode, layer);
                    }
                    if (info.EndExists)
                    {
                        info.EndPosition = EntityManager.GetComponentData<Game.Net.Node>(info.EndNode).m_Position;
                        info.SameLayerEdgesAtEnd = CensusCountSameLayerIncident(info.EndNode, layer);
                    }
                    lines.Add(info);
                }
            }
            lines.Sort((a, b) => RailEntityCompare(a.Entity, b.Entity));
            return lines;
        }

        private BridgeResponse GetPowerGrid(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }

            string topology = "full";
            if (request.Query.TryGetValue("topology", out string rawTopology) && !string.IsNullOrWhiteSpace(rawTopology))
            {
                topology = rawTopology.Trim().ToLowerInvariant();
                if (topology != "full" && topology != "summary")
                {
                    return BridgeResponse.Error(400, "topology must be full or summary");
                }
            }
            if (request.Query.TryGetValue("domain", out string rawDomain) && !string.IsNullOrWhiteSpace(rawDomain)
                && !string.Equals(rawDomain.Trim(), "electricity", StringComparison.OrdinalIgnoreCase))
            {
                return BridgeResponse.Error(400, "GET /power/grid supports only domain=electricity; use /city/utility-topology for water/sewage/all");
            }
            var include = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "lines", "islands", "facilities", "notifications" };
            if (request.Query.TryGetValue("include", out string rawInclude) && !string.IsNullOrWhiteSpace(rawInclude))
            {
                include.Clear();
                foreach (string part in rawInclude.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string key = part.Trim().ToLowerInvariant();
                    if (key != "lines" && key != "islands" && key != "facilities" && key != "notifications")
                    {
                        return BridgeResponse.Error(400, "include accepts a comma list of lines,islands,facilities,notifications");
                    }
                    include.Add(key);
                }
            }
            bool includeLines = include.Contains("lines");
            bool includeIslands = include.Contains("islands");
            bool includeFacilities = include.Contains("facilities");
            bool includeNotifications = include.Contains("notifications");
            int limit = request.TryGetInt("limit", out int rawLimit) ? math.clamp(rawLimit, 1, 5000) : 2000;

            bool hasBbox = false;
            float minX = 0f, minZ = 0f, maxX = 0f, maxZ = 0f;
            if (request.Query.TryGetValue("bbox", out string rawBbox) && !string.IsNullOrWhiteSpace(rawBbox))
            {
                string[] parts = rawBbox.Split(',');
                if (parts.Length != 4
                    || !float.TryParse(parts[0].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out minX)
                    || !float.TryParse(parts[1].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out minZ)
                    || !float.TryParse(parts[2].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out maxX)
                    || !float.TryParse(parts[3].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out maxZ)
                    || !RailMoveFinite(minX) || !RailMoveFinite(minZ) || !RailMoveFinite(maxX) || !RailMoveFinite(maxZ)
                    || minX > maxX || minZ > maxZ)
                {
                    return BridgeResponse.Error(400, "bbox must be minx,minz,maxx,maxz with finite numbers and min <= max");
                }
                hasBbox = true;
            }
            Func<float3, bool> inBbox = p => !hasBbox || (p.x >= minX && p.x <= maxX && p.z >= minZ && p.z <= maxZ);

            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            CityConfigurationSystem cityConfig = World.GetOrCreateSystemManaged<CityConfigurationSystem>();
            var warnings = new List<string>();
            var notes = new List<string>();
            bool runGraph = topology == "full";

            // Same static model object as /city/utility-topology?domain=electricity&mode=full&experimental=true.
            DiagUtilityModel model = BuildUtilityModel(runGraph);
            if (runGraph)
            {
                warnings.Add("islands/buildings/sourceAdjacentNodes come from the existing unverified static UtilityLane + frontage-road model; they are NOT native power flow, voltage, capacity-flow or stability results");
            }
            else
            {
                warnings.Add("topology=summary: static islands/unassigned assignments were not computed; pass topology=full for the unverified static island model");
            }
            if (includeIslands && !runGraph)
            {
                warnings.Add("include contains islands but topology=summary; islands[] is empty");
            }

            // ---- real ECS read: explicit power line edges ----
            int excludedMarkers, excludedOtherPowerPrefabs, scannedEdges;
            List<CensusPowerLineInfo> allLines = CensusScanPowerLines(prefabSystem, out excludedMarkers, out excludedOtherPowerPrefabs, out scannedEdges);
            List<CensusPowerLineInfo> linesInScope = allLines.Where(l => inBbox(l.StartExists ? l.StartPosition : l.EndPosition) || inBbox(l.EndExists ? l.EndPosition : l.StartPosition)).ToList();
            var linePrefabHistogram = new Dictionary<string, int>(StringComparer.Ordinal);
            var lineClassHistogram = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (CensusPowerLineInfo line in linesInScope)
            {
                linePrefabHistogram[line.Prefab] = linePrefabHistogram.TryGetValue(line.Prefab, out int c) ? c + 1 : 1;
                lineClassHistogram[line.CarrierClass] = lineClassHistogram.TryGetValue(line.CarrierClass, out int c2) ? c2 + 1 : 1;
            }

            // ---- model facilities (electricity only) ----
            List<DiagUtilityFacility> elecFacilities = model.Facilities
                .Where(f => f.Domain == "electricity")
                .OrderBy(f => f.Entity.Index).ToList();
            List<DiagUtilityFacility> facilitiesInScope = elecFacilities.Where(f => inBbox(f.Position)).ToList();
            int producerCount = elecFacilities.Count(f => f.Producer);
            int consumerCount = elecFacilities.Count - producerCount;
            int enabledProducerCount = elecFacilities.Count(f => f.Producer && f.Enabled);

            // ---- nodes: real endpoints of explicit lines + static source-attachment nodes ----
            var nodeMap = new Dictionary<Entity, CensusPowerNodeInfo>();
            Func<Entity, CensusPowerNodeInfo> nodeFor = entity =>
            {
                CensusPowerNodeInfo node;
                if (!nodeMap.TryGetValue(entity, out node))
                {
                    node = new CensusPowerNodeInfo { Entity = entity };
                    if (EntityManager.Exists(entity) && EntityManager.HasComponent<Game.Net.Node>(entity))
                    {
                        node.HasPosition = true;
                        node.Position = EntityManager.GetComponentData<Game.Net.Node>(entity).m_Position;
                    }
                    nodeMap[entity] = node;
                }
                return node;
            };
            Dictionary<Entity, DiagIsland> islandOfEdge = null;
            if (runGraph)
            {
                model.IslandOfEdge.TryGetValue("electricity", out islandOfEdge);
            }
            if (includeLines)
            {
                foreach (CensusPowerLineInfo line in linesInScope)
                {
                    DiagIsland lineIsland = null;
                    if (islandOfEdge != null && islandOfEdge.TryGetValue(line.Entity, out DiagIsland found)) lineIsland = found;
                    foreach (Entity nodeEntity in new[] { line.StartNode, line.EndNode })
                    {
                        if (nodeEntity.Equals(Entity.Null) || !EntityManager.Exists(nodeEntity) || !EntityManager.HasComponent<Game.Net.Node>(nodeEntity)) continue;
                        CensusPowerNodeInfo node = nodeFor(nodeEntity);
                        if (!node.IncidentLines.Contains(line)) node.IncidentLines.Add(line);
                        if (lineIsland != null) node.IslandIds.Add(lineIsland.Id);
                    }
                }
            }
            // Static model: a producer attaches to the electricity graph through its frontage road carrier.
            var sourceAdjacentNodes = new HashSet<Entity>();
            foreach (DiagUtilityFacility facility in facilitiesInScope)
            {
                if (!facility.Producer) continue;
                if (!EntityManager.Exists(facility.Entity) || !EntityManager.HasComponent<Game.Buildings.Building>(facility.Entity)) continue;
                Entity frontage = EntityManager.GetComponentData<Game.Buildings.Building>(facility.Entity).m_RoadEdge;
                DiagUtilityCarrier carrier;
                if (frontage.Equals(Entity.Null) || !model.CarrierByEdge.TryGetValue(frontage, out carrier)) continue;
                if ((carrier.Types & DiagDomainMask("electricity")) == UtilityTypes.None) continue;
                string islandId = null;
                if (islandOfEdge != null && islandOfEdge.TryGetValue(frontage, out DiagIsland island)) islandId = island.Id;
                foreach (Entity nodeEntity in new[] { carrier.StartNode, carrier.EndNode })
                {
                    if (nodeEntity.Equals(Entity.Null) || !EntityManager.Exists(nodeEntity) || !EntityManager.HasComponent<Game.Net.Node>(nodeEntity)) continue;
                    CensusPowerNodeInfo node = nodeFor(nodeEntity);
                    sourceAdjacentNodes.Add(nodeEntity);
                    node.Sources.Add(new CensusPowerSourceRef
                    {
                        Facility = facility.Entity,
                        Prefab = facility.Prefab,
                        Enabled = facility.Enabled,
                        Capacity = facility.Capacity,
                        Output = facility.Output,
                        FrontageEdge = frontage,
                        FrontagePrefab = carrier.Prefab,
                        CarrierTypes = string.Join(",", DiagUtilityTypeNames(carrier.Types & DiagDomainMask("electricity"))),
                        IslandId = islandId,
                    });
                    if (islandId != null) node.IslandIds.Add(islandId);
                }
            }

            // ---- JSON: lines ----
            var linesJson = new List<object>(linesInScope.Count);
            foreach (CensusPowerLineInfo line in linesInScope.Take(limit))
            {
                linesJson.Add(new
                {
                    entity = DiagEntityJson(line.Entity),
                    prefab = line.Prefab,
                    carrierLayer = line.CarrierLayer,
                    carrierClass = line.CarrierClass,
                    from = new
                    {
                        node = DiagEntityJson(line.StartNode),
                        exists = line.StartExists,
                        position = line.StartExists ? (object)new { x = line.StartPosition.x, y = line.StartPosition.y, z = line.StartPosition.z } : null,
                    },
                    to = new
                    {
                        node = DiagEntityJson(line.EndNode),
                        exists = line.EndExists,
                        position = line.EndExists ? (object)new { x = line.EndPosition.x, y = line.EndPosition.y, z = line.EndPosition.z } : null,
                    },
                    lengthMeters = line.StoredLength,
                    lengthRecomputed = line.RecomputedLength,
                    lengthDelta = line.RecomputedLength - line.StoredLength,
                    elevationRange = line.HasElevation ? (object)new { x = line.Elevation.x, y = line.Elevation.y } : null,
                    hasOwner = false,
                    partOfBuilding = false,
                    sameLayerEdgesAtStart = line.SameLayerEdgesAtStart,
                    sameLayerEdgesAtEnd = line.SameLayerEdgesAtEnd,
                    otherSameLayerEdgesAtStart = Math.Max(0, line.SameLayerEdgesAtStart - 1),
                    otherSameLayerEdgesAtEnd = Math.Max(0, line.SameLayerEdgesAtEnd - 1),
                    deadEndAtStart = line.SameLayerEdgesAtStart <= 1,
                    deadEndAtEnd = line.SameLayerEdgesAtEnd <= 1,
                    source = "real-read: placed Edge+Curve+PrefabRef (no Temp/Deleted/Owner) where prefab type=PowerLinePrefab and name in the 4-line allowlist",
                });
            }

            // ---- JSON: nodes ----
            var orderedNodes = nodeMap.Values.OrderBy(n => n.Entity.Index).ThenBy(n => n.Entity.Version).ToList();
            var nodesJson = new List<object>(orderedNodes.Count);
            foreach (CensusPowerNodeInfo node in orderedNodes)
            {
                nodesJson.Add(new
                {
                    entity = DiagEntityJson(node.Entity),
                    position = node.HasPosition ? (object)new { x = node.Position.x, y = node.Position.y, z = node.Position.z } : null,
                    sourceAdjacent = node.Sources.Count > 0,
                    sources = node.Sources.Select(s => new
                    {
                        facility = DiagEntityJson(s.Facility),
                        prefab = s.Prefab,
                        enabled = s.Enabled,
                        capacity = s.Capacity,
                        output = s.Output,
                        viaFrontageEdge = DiagEntityJson(s.FrontageEdge),
                        frontagePrefab = s.FrontagePrefab,
                        carrierTypes = s.CarrierTypes,
                        islandId = s.IslandId,
                    }).ToList(),
                    incidentExplicitPowerLineEdges = node.IncidentLines.Select(l => DiagEntityJson(l.Entity)).ToList(),
                    incidentExplicitPowerLinePrefabs = node.IncidentLines.Select(l => l.Prefab).Distinct().OrderBy(x => x, StringComparer.Ordinal).ToList(),
                    islandIds = node.IslandIds.OrderBy(x => x, StringComparer.Ordinal).ToList(),
                    confidence = "node/edge ids are real ECS reads; sourceAdjacent/islandIds are unverified static-model associations, not native flow",
                });
            }
            var nodesSummary = new
            {
                total = nodesJson.Count,
                sourceAdjacent = orderedNodes.Count(n => n.Sources.Count > 0),
                withExplicitPowerLine = orderedNodes.Count(n => n.IncidentLines.Count > 0),
                sourceAdjacentWithExplicitPowerLine = orderedNodes.Count(n => n.Sources.Count > 0 && n.IncidentLines.Count > 0),
                sourceAdjacentWithoutExplicitPowerLine = orderedNodes.Count(n => n.Sources.Count > 0 && n.IncidentLines.Count == 0),
            };

            // ---- JSON: facilities ----
            var facilitiesJson = new List<object>();
            if (includeFacilities)
            {
                foreach (DiagUtilityFacility f in facilitiesInScope.Take(limit))
                {
                    facilitiesJson.Add(new
                    {
                        entity = DiagEntityJson(f.Entity),
                        prefab = f.Prefab,
                        domain = f.Domain,
                        kind = f.Kind,
                        producer = f.Producer,
                        position = new { x = DiagRound(f.Position.x, 1), y = DiagRound(f.Position.y, 2), z = DiagRound(f.Position.z, 1) },
                        enabled = f.Enabled,
                        inactive = f.Inactive,
                        optionMask = f.OptionMask,
                        toggleSupported = f.ToggleSupported,
                        employees = f.Employees,
                        maxWorkers = f.MaxWorkers,
                        capacity = f.Capacity,
                        output = f.Output,
                        wantedConsumption = f.WantedConsumption,
                        fulfilledConsumption = f.FulfilledConsumption,
                        components = f.Components,
                        source = "ecs-read via existing Utility facility inventory (DiagUtilityFacility)",
                    });
                }
            }

            // ---- JSON: islands (unverified static model) ----
            var islandsJson = new List<object>();
            List<DiagIsland> elecIslands = null;
            if (runGraph && includeIslands)
            {
                if (model.IslandsByDomain.TryGetValue("electricity", out elecIslands))
                {
                    foreach (DiagIsland island in elecIslands)
                    {
                        var sourcesJson = new List<object>();
                        foreach (DiagUtilityFacility source in island.Sources.OrderBy(x => x.Entity.Index))
                        {
                            sourcesJson.Add(new { entity = DiagEntityJson(source.Entity), prefab = source.Prefab, enabled = source.Enabled, capacity = source.Capacity, output = source.Output });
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
                            nativeFlow = false,
                            warnings = new[] { "static topology/capacity arithmetic only; no native flow, voltage, frequency, current or stability data is read" },
                        });
                    }
                }
            }
            var unassignedJson = new List<object>();
            if (runGraph)
            {
                foreach (DiagUnassignedBuilding u in model.Unassigned.Where(u => u.Domain == "electricity").Where(u => inBbox(u.Position)).OrderBy(u => u.Entity.Index))
                {
                    unassignedJson.Add(new
                    {
                        entity = DiagEntityJson(u.Entity),
                        prefab = u.Prefab,
                        domain = u.Domain,
                        role = u.Role,
                        reason = u.Reason,
                        position = new { x = DiagRound(u.Position.x, 1), z = DiagRound(u.Position.z, 1) },
                        confidence = kDiagUtilityConfidence,
                    });
                }
            }
            var islandSummary = new
            {
                computed = runGraph && includeIslands,
                count = islandsJson.Count,
                withSources = islandsJson.Count > 0 ? (runGraph && includeIslands ? elecIslands.Count(i => i.Sources.Count > 0) : 0) : 0,
                withoutSources = islandsJson.Count > 0 ? (runGraph && includeIslands ? elecIslands.Count(i => i.Sources.Count == 0) : 0) : 0,
                unassignedBuildingsInScope = unassignedJson.Count,
                totalBuildingsAssignedAcrossIslands = runGraph && includeIslands && elecIslands != null ? elecIslands.Sum(i => i.AssignedBuildings.Count) : 0,
            };

            // ---- real-read stats from existing /city/services ----
            JObject services = DiagParse(GetServices());
            JObject elec = services != null ? services["electricity"] as JObject : null;
            object stats = elec != null
                ? (object)new
                {
                    production = CensusLong(elec, "production"),
                    consumption = CensusLong(elec, "consumption"),
                    fulfilledConsumption = CensusLong(elec, "fulfilledConsumption"),
                    batteryCharge = CensusLong(elec, "batteryCharge"),
                    batteryCapacity = CensusLong(elec, "batteryCapacity"),
                    import = CensusLong(elec, "import"),
                    export = CensusLong(elec, "export"),
                    source = "real-read: /city/services ElectricityStatisticsSystem + ElectricityTradeSystem (same frame)",
                    unitsNote = "game statistic units, not MW/MWh; batteryCharge=batteryCapacity is a city statistic only",
                }
                : null;
            if (stats == null)
            {
                warnings.Add("GET /city/services did not return electricity statistics in this call; stats is null");
            }

            // ---- real-read notifications filtered to electricity types ----
            object notificationsJson = null;
            if (includeNotifications)
            {
                JObject notif = DiagParse(GetNotifications(DiagSubRequest("/city/notifications", "limit", "500")));
                var counts = new Dictionary<string, long>(StringComparer.Ordinal);
                long total = 0;
                var items = new List<JObject>();
                if (notif != null)
                {
                    JObject countsByType = notif["countsByType"] as JObject;
                    if (countsByType != null)
                    {
                        foreach (string type in kCensusPowerNoticeTypes)
                        {
                            long? c = CensusLong(countsByType, type);
                            if (c.HasValue) { counts[type] = c.Value; total += c.Value; }
                        }
                    }
                    foreach (JObject item in CensusRows(notif, "notifications"))
                    {
                        string type = CensusString(item, "type");
                        if (type == null || Array.IndexOf(kCensusPowerNoticeTypes, type) < 0) continue;
                        if (hasBbox)
                        {
                            JObject loc = item["location"] as JObject;
                            long? x = CensusLong(loc, "x");
                            long? z = CensusLong(loc, "z");
                            if (x.HasValue && z.HasValue && !(x.Value >= minX && x.Value <= maxX && z.Value >= minZ && z.Value <= maxZ)) continue;
                        }
                        items.Add(item);
                    }
                }
                else
                {
                    warnings.Add("GET /city/notifications did not return JSON; notifications unavailable");
                }
                notificationsJson = new
                {
                    source = "real-read: /city/notifications in-world warning icons filtered to electricity types",
                    totalPowerIcons = total,
                    countsByType = counts,
                    returned = items.Count,
                    items,
                    note = "observed warning icons, not a causal diagnosis; countsByType is complete, items are limited to the handler's 500-icon response",
                };
            }

            var includeEcho = include.OrderBy(x => x, StringComparer.Ordinal).ToList();
            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                schema = "cs2mcp/power-grid-v1",
                game = CensusGameInfo(sim, cityConfig),
                filters = new
                {
                    domain = "electricity",
                    topology,
                    include = includeEcho,
                    bbox = hasBbox ? new[] { minX, minZ, maxX, maxZ } : null,
                    limit,
                    bboxAppliedTo = new[] { "lines", "facilities", "notifications", "unassigned", "nodes(source facilities in scope)" },
                },
                provenance = new
                {
                    realRead = new[]
                    {
                        "lines[]: ECS placed Edge+Curve+PrefabRef (no Temp/Deleted/Owner), prefab type PowerLinePrefab and exact 4-name allowlist; nodes/positions/Elevation/NetData layers/ConnectedEdge counts",
                        "nodes[].entity/position/incident edges: ECS Node + Edge endpoints",
                        "facilities[]: existing Utility facility inventory read from ECS building components",
                        "stats: /city/services electricity system values",
                        "notifications: /city/notifications warning icons filtered to Powerline Not Connected / Electricity Notification",
                    },
                    derived = new[]
                    {
                        "lineSummary prefab/class histograms and dead-end flags (same-layer incident count <= 1)",
                        "facilitySummary producer/consumer/enabled counts",
                        "nodesSummary counts and sourceAdjacent boolean",
                        "islandSummary counts and load/deficit arithmetic (inside unverified static model)",
                    },
                    models = new object[]
                    {
                        new
                        {
                            name = "utility-topology-static-model",
                            usedFor = new[] { "islands[]", "islandSummary", "unassigned[]", "nodes[].sourceAdjacent", "nodes[].sources", "nodes[].islandIds", "nodes[].confidence" },
                            confidence = kDiagUtilityConfidence,
                            nativeFlow = false,
                            graphBuilt = runGraph,
                            note = "UtilityLane sub-lanes + frontage-road static connectivity/capacity arithmetic; sourceAdjacent means the producer's frontage carrier edge has this real Node as an endpoint in that static model. Not native power flow, voltage, current, stability or a guarantee that a building is powered.",
                        },
                    },
                },
                stats,
                lines = includeLines ? linesJson : new List<object>(),
                lineSummary = new
                {
                    included = includeLines,
                    scannedPlacedEdges = scannedEdges,
                    matchedInModel = allLines.Count,
                    inScope = linesInScope.Count,
                    returned = linesJson.Count,
                    truncated = includeLines && linesInScope.Count > limit,
                    prefabHistogram = linePrefabHistogram,
                    carrierClassHistogram = lineClassHistogram,
                    excludedMarkers,
                    excludedOtherPowerPrefabs,
                    scopeNote = "explicit placed power-line prefabs only (4-name allowlist); low-voltage carriers embedded in roads as implicit UtilityLane are counted by /city/utility-topology carriers/domainCounts, not here",
                },
                nodes = nodesJson,
                nodesSummary,
                facilities = includeFacilities ? facilitiesJson : new List<object>(),
                facilitySummary = new
                {
                    included = includeFacilities,
                    totalInModel = elecFacilities.Count,
                    inScope = facilitiesInScope.Count,
                    returned = facilitiesJson.Count,
                    producers = producerCount,
                    consumers = consumerCount,
                    enabledProducers = enabledProducerCount,
                    note = "facilities detail count is the facility inventory (producer + consumer); it is a different unit from /city/utility-topology summary.electricity.facilities which counts producers only",
                },
                islands = islandsJson,
                islandSummary,
                unassigned = unassignedJson,
                notifications = notificationsJson,
                model = new
                {
                    name = "utility-topology-static-model",
                    confidence = kDiagUtilityConfidence,
                    nativeFlow = false,
                    graphBuilt = runGraph,
                    caveat = "Static islands, capacity arithmetic and sourceAdjacent flags are NOT power-flow conclusions. Zero output or an isolated island in this model does not prove a real outage, and a balanced island does not prove stability. No native flow/voltage/frequency/current data exists in this bridge.",
                },
                warnings,
                notes = new[]
                {
                    "This endpoint is a census + existing static model view; it does not build, toggle, dispatch, limit or edit anything.",
                    "Explicit line counts are for placed non-owned PowerLinePrefab edges in the 4-name allowlist; road-embedded low-voltage carriers are only visible through the utility model carriers.",
                },
            });
        }

        // ---------------------------------------------------------------------------------------
        // GET /tram/census
        // ---------------------------------------------------------------------------------------
        private void CensusScanTramRoads(PrefabSystem prefabSystem, int candidateLimit, out List<object> embeddedRows, out List<object> candidateRows, out int scannedRoadEdges, out int roadsWithEmbeddedFlags)
        {
            embeddedRows = new List<object>();
            var candidates = new List<KeyValuePair<Entity, TramCandidate>>();
            scannedRoadEdges = 0;
            roadsWithEmbeddedFlags = 0;
            var embedded = new List<KeyValuePair<Entity, object>>();
            using (NativeArray<Entity> edges = PlacedRoadQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity edge in edges)
                {
                    PrefabRef prefabRef = EntityManager.GetComponentData<PrefabRef>(edge);
                    if (!EntityManager.HasComponent<Game.Prefabs.RoadData>(prefabRef.m_Prefab))
                    {
                        continue;
                    }
                    scannedRoadEdges++;
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(prefabRef.m_Prefab);
                    string prefabName = prefab != null ? prefab.name : null;
                    Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(edge);
                    float length = MathUtils.Length(curve.m_Bezier);
                    float chord = math.distance(curve.m_Bezier.a, curve.m_Bezier.d);
                    float straightness = length > 1e-4f ? chord / length : 0f;
                    bool hasTramFlags = false;

                    if (EntityManager.HasComponent<Game.Net.Composition>(edge))
                    {
                        Game.Net.Composition composition = EntityManager.GetComponentData<Game.Net.Composition>(edge);
                        if (EntityManager.HasComponent<NetCompositionData>(composition.m_Edge))
                        {
                            NetCompositionData data = EntityManager.GetComponentData<NetCompositionData>(composition.m_Edge);
                            CompositionFlags flags = data.m_Flags;
                            CompositionFlags.Side trackMask = CompositionFlags.Side.PrimaryTrack | CompositionFlags.Side.SecondaryTrack
                                | CompositionFlags.Side.TertiaryTrack | CompositionFlags.Side.QuaternaryTrack;
                            CompositionFlags.Side stopMask = CompositionFlags.Side.PrimaryStop | CompositionFlags.Side.SecondaryStop | CompositionFlags.Side.TertiaryStop;
                            bool leftTrack = (flags.m_Left & trackMask) != 0;
                            bool rightTrack = (flags.m_Right & trackMask) != 0;
                            bool leftStop = (flags.m_Left & stopMask) != 0;
                            bool rightStop = (flags.m_Right & stopMask) != 0;
                            if (leftTrack || rightTrack || leftStop || rightStop)
                            {
                                hasTramFlags = true;
                                roadsWithEmbeddedFlags++;
                                string sides = leftTrack && rightTrack ? "both" : leftTrack ? "left" : rightTrack ? "right" : "none";
                                embedded.Add(new KeyValuePair<Entity, object>(edge, new
                                {
                                    entity = DiagEntityJson(edge),
                                    prefab = prefabName,
                                    compositionEdge = DiagEntityJson(composition.m_Edge),
                                    compositionFlags = new
                                    {
                                        general = flags.m_General.ToString(),
                                        left = flags.m_Left.ToString(),
                                        right = flags.m_Right.ToString(),
                                    },
                                    tramTrackSides = sides,
                                    hasTramTrack = leftTrack || rightTrack,
                                    hasTramStopFlag = leftStop || rightStop,
                                    leftStopFlag = leftStop,
                                    rightStopFlag = rightStop,
                                    source = "real-read: Edge+Composition -> NetCompositionData.m_Flags (Side.Primary/Secondary/Tertiary/Quaternary Track and Stop bits) on a RoadData prefab edge",
                                }));
                            }
                        }
                    }

                    if (!hasTramFlags && straightness >= 0.98f && length >= 24f)
                    {
                        candidates.Add(new KeyValuePair<Entity, TramCandidate>(edge, new TramCandidate
                        {
                            Entity = edge,
                            Prefab = prefabName,
                            Length = length,
                            Straightness = straightness,
                            Start = curve.m_Bezier.a,
                            End = curve.m_Bezier.d,
                        }));
                    }
                }
            }
            embedded.Sort((a, b) => RailEntityCompare(a.Key, b.Key));
            embeddedRows = embedded.Select(pair => pair.Value).ToList();
            candidates.Sort((a, b) =>
            {
                int c = b.Value.Straightness.CompareTo(a.Value.Straightness);
                if (c != 0) return c;
                c = b.Value.Length.CompareTo(a.Value.Length);
                return c != 0 ? c : RailEntityCompare(a.Key, b.Key);
            });
            candidateRows = new List<object>();
            foreach (KeyValuePair<Entity, TramCandidate> pair in candidates.Take(candidateLimit))
            {
                TramCandidate candidate = pair.Value;
                candidateRows.Add(new
                {
                    entity = DiagEntityJson(candidate.Entity),
                    prefab = candidate.Prefab,
                    lengthMeters = candidate.Length,
                    straightness = candidate.Straightness,
                    from = new { x = candidate.Start.x, z = candidate.Start.z },
                    to = new { x = candidate.End.x, z = candidate.End.z },
                    confidence = "heuristic-derived (straightness=chord/length >= 0.98, length >= 24m); NOT a road-suitability, traffic, width, slope or native-validation result",
                });
            }
        }

        private sealed class TramCandidate
        {
            public Entity Entity;
            public string Prefab;
            public float Length;
            public float Straightness;
            public float3 Start;
            public float3 End;
        }

        private BridgeResponse GetTramCensus(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            int candidateLimit = request.TryGetInt("limit", out int rawLimit) ? math.clamp(rawLimit, 1, 200) : 20;
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            CityConfigurationSystem cityConfig = World.GetOrCreateSystemManaged<CityConfigurationSystem>();
            var warnings = new List<string>();

            // Independent tram track edges (TrackPrefab, name contains Tram).
            var trackHistogram = new Dictionary<string, int>(StringComparer.Ordinal);
            var trackEdges = new List<object>();
            using (NativeArray<Entity> edges = PlacedRoadQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity edge in edges)
                {
                    PrefabRef prefabRef = EntityManager.GetComponentData<PrefabRef>(edge);
                    PrefabBase prefab;
                    try { prefab = prefabSystem.GetPrefab<PrefabBase>(prefabRef.m_Prefab); } catch { prefab = null; }
                    if (prefab == null || prefab.name == null) continue;
                    if (!string.Equals(prefab.GetType().Name, "TrackPrefab", StringComparison.Ordinal)) continue;
                    if (prefab.name.IndexOf("Tram", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    trackHistogram[prefab.name] = trackHistogram.TryGetValue(prefab.name, out int c) ? c + 1 : 1;
                    trackEdges.Add(new { entity = DiagEntityJson(edge), prefab = prefab.name });
                }
            }
            List<object> embeddedRows;
            List<object> candidateRows;
            int scannedRoadEdges, roadsWithEmbeddedFlags;
            CensusScanTramRoads(prefabSystem, candidateLimit, out embeddedRows, out candidateRows, out scannedRoadEdges, out roadsWithEmbeddedFlags);

            // Existing transit handlers (read-only) filtered to tram.
            int stopsTotal, linesTotal;
            JObject stopsJson = CensusTransitStopsJson(out stopsTotal);
            JObject linesJson = CensusTransitLinesJson(out linesTotal);
            List<JObject> tramStops = CensusRows(stopsJson, "stops").Where(s => string.Equals(CensusString(s, "type"), "tram", StringComparison.OrdinalIgnoreCase)).ToList();
            List<JObject> tramLines = CensusRows(linesJson, "lines").Where(l => string.Equals(CensusString(l, "type"), "tram", StringComparison.OrdinalIgnoreCase)).ToList();
            if (stopsJson == null) warnings.Add("ListTransitStops returned no JSON; stops[] may be incomplete");
            if (linesJson == null) warnings.Add("ListTransitLines returned no JSON; lines[] may be incomplete");

            List<Dictionary<string, object>> stopPrefabs = CensusRoadsideStopPrefabs(prefabSystem, TransportType.Tram);
            List<Dictionary<string, object>> linePrefabs = CensusLinePrefabs(prefabSystem, TransportType.Tram);
            List<Dictionary<string, object>> tramBuildings = CensusBuildingPrefabs(prefabSystem, name => name.IndexOf("Tram", StringComparison.OrdinalIgnoreCase) >= 0);
            List<Dictionary<string, object>> depotPrefabs = tramBuildings.Where(r => ((string)r["name"]).IndexOf("Depot", StringComparison.OrdinalIgnoreCase) >= 0).ToList();
            List<Dictionary<string, object>> stationPrefabs = tramBuildings.Where(r => ((string)r["name"]).IndexOf("Depot", StringComparison.OrdinalIgnoreCase) < 0).ToList();
            List<object> placedDepots = CensusPlacedDepots(prefabSystem, TransportType.Tram);
            List<object> placedBuildings = CensusPlacedBuildings(prefabSystem, name => name.IndexOf("Tram", StringComparison.OrdinalIgnoreCase) >= 0);
            long? passengerCountTram = CensusStatisticCurrent("PassengerCountTram", out string statError);
            if (statError != null) warnings.Add(statError);

            var locked = new List<object>();
            CensusAddLocked(locked, stopPrefabs, "roadsideStopPrefab");
            CensusAddLocked(locked, depotPrefabs, "depotPrefab");
            CensusAddLocked(locked, stationPrefabs, "stationPrefab");
            CensusAddLocked(locked, linePrefabs, "linePrefab");

            if (trackHistogram.Count == 0 && roadsWithEmbeddedFlags == 0)
            {
                warnings.Add("NO_TRAM_TRACKS_IN_THIS_SNAPSHOT: zero independent Tram Track prefab edges and zero road edges with embedded tram track/stop Composition flags");
            }
            if (tramStops.Count == 0) warnings.Add("NO_TRAM_STOPS_IN_THIS_SNAPSHOT");
            if (tramLines.Count == 0) warnings.Add("NO_TRAM_LINES_IN_THIS_SNAPSHOT");
            if (placedDepots.Count == 0) warnings.Add("NO_PLACED_TRAM_DEPOT_IN_THIS_SNAPSHOT: tram lines would get no vehicles until a TramDepot is built");
            warnings.Add("tram upgrade flags and /transit/lines/create?type=tram are source-present but not exercised here; census only, no native pathfinding or placement preview was run");
            warnings.Add("candidateRoads is a heuristic straight-road list for planning, not native validation or a guarantee that a road supports tram upgrade");

            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                schema = "cs2mcp/tram-census-v1",
                game = CensusGameInfo(sim, cityConfig),
                provenance = new
                {
                    realRead = new[]
                    {
                        "tracks.prefabCounts / independentTrackEdges: ECS placed Edge+Curve+PrefabRef with TrackPrefab and name containing Tram",
                        "embeddedTrackRoads: ECS Edge+Composition -> NetCompositionData.m_Flags on placed RoadData prefab edges (track/stop side bits)",
                        "stops/lines: existing /transit/stops and /transit/lines handlers (game TransportUIUtils helper) filtered to type=tram",
                        "placeableStopPrefabs/depotPrefabs/stationPrefabs/linePrefabs: prefab entities + live IsLocked / BuildingData / PlaceableObjectData",
                        "placedDepots/placedBuildings: ECS placed buildings/depots",
                        "statistics.PassengerCountTram: existing /city/statistics handler",
                    },
                    derived = new[]
                    {
                        "summary counts, tramTrackSides string, lockedPrefabs list, candidateRoads straightness/length heuristic",
                    },
                    models = new object[]
                    {
                        new { name = "candidateRoadsHeuristic", confidence = "heuristic-derived-not-native", nativeFlow = false, note = "straightness = chord/length >= 0.98 and length >= 24m; planning hint only" },
                    },
                },
                summary = new
                {
                    independentTramTrackEdges = trackEdges.Count,
                    embeddedRoadsWithTramFlags = roadsWithEmbeddedFlags,
                    stops = tramStops.Count,
                    lines = tramLines.Count,
                    placedDepots = placedDepots.Count,
                    placedTramBuildings = placedBuildings.Count,
                    placeableStopPrefabs = stopPrefabs.Count,
                    unlockedPlaceableStopPrefabs = stopPrefabs.Count(r => !(bool)r["locked"]),
                    lockedPrefabs = locked.Count,
                },
                tracks = new
                {
                    prefabCounts = trackHistogram,
                    total = trackEdges.Count,
                    embeddedTrackRoadCount = roadsWithEmbeddedFlags,
                    source = "real-read ECS",
                },
                independentTrackEdges = trackEdges,
                embeddedTrackRoads = embeddedRows,
                stops = tramStops,
                lines = tramLines,
                placeableStopPrefabs = stopPrefabs,
                depotPrefabs,
                stationPrefabs,
                linePrefabs,
                placedDepots,
                placedBuildings,
                candidateRoads = candidateRows,
                statistics = new Dictionary<string, object> { ["PassengerCountTram"] = passengerCountTram },
                lockedPrefabs = locked,
                transitTotals = new { stopsTotal, linesTotal },
                candidateRoadsMeta = new
                {
                    returned = candidateRows.Count,
                    limit = candidateLimit,
                    scannedRoadEdges,
                    rule = "RoadData prefab, placed non-owned, no existing tram track/stop Composition flags, straightness=chord/length >= 0.98, length >= 24m; sorted straightness desc, length desc; heuristic only",
                },
                warnings,
                notes = new[]
                {
                    "Tram census is observational only: zero tram facilities in a snapshot is a real count, not a claim that tram upgrade/placement/line creation works or fails.",
                    "Locked flags are live IsLocked values at this frame; milestones can change them. Never force locked prefabs.",
                    "Difference from /transit/stops|lines: those list raw transit entities for supported type filters; this route adds tram-only rollup, embedded Composition flags, prefab lock/cost/lot table and heuristic candidate roads.",
                },
            });
        }

        // ---------------------------------------------------------------------------------------
        // GET /bus/census
        // ---------------------------------------------------------------------------------------
        private BridgeResponse GetBusCensus(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            CityConfigurationSystem cityConfig = World.GetOrCreateSystemManaged<CityConfigurationSystem>();
            var warnings = new List<string>();

            int stopsTotal, linesTotal;
            JObject stopsJson = CensusTransitStopsJson(out stopsTotal);
            JObject linesJson = CensusTransitLinesJson(out linesTotal);
            if (stopsJson == null) warnings.Add("ListTransitStops returned no JSON; stops[] may be incomplete");
            if (linesJson == null) warnings.Add("ListTransitLines returned no JSON; lines[] may be incomplete");
            List<JObject> busStops = CensusRows(stopsJson, "stops").Where(s => string.Equals(CensusString(s, "type"), "bus", StringComparison.OrdinalIgnoreCase)).ToList();
            List<JObject> busLines = CensusRows(linesJson, "lines").Where(l => string.Equals(CensusString(l, "type"), "bus", StringComparison.OrdinalIgnoreCase)).ToList();
            int localStops = busStops.Count(s => !CensusBool(s, "outsideConnection"));
            int outsideStops = busStops.Count(s => CensusBool(s, "outsideConnection"));
            int activeStops = busStops.Count(s => CensusBool(s, "active"));

            List<Dictionary<string, object>> stopPrefabs = CensusRoadsideStopPrefabs(prefabSystem, TransportType.Bus);
            List<Dictionary<string, object>> linePrefabs = CensusLinePrefabs(prefabSystem, TransportType.Bus);
            List<Dictionary<string, object>> busBuildings = CensusBuildingPrefabs(prefabSystem, name => name.IndexOf("Bus", StringComparison.OrdinalIgnoreCase) >= 0);
            List<Dictionary<string, object>> depotPrefabs = busBuildings.Where(r => ((string)r["name"]).IndexOf("Depot", StringComparison.OrdinalIgnoreCase) >= 0).ToList();
            List<Dictionary<string, object>> stationPrefabs = busBuildings.Where(r => ((string)r["name"]).IndexOf("Station", StringComparison.OrdinalIgnoreCase) >= 0).ToList();
            List<object> placedDepots = CensusPlacedDepots(prefabSystem, TransportType.Bus);
            List<object> placedBusBuildings = CensusPlacedBuildings(prefabSystem, name => name.IndexOf("Bus", StringComparison.OrdinalIgnoreCase) >= 0);
            long? passengerCountBus = CensusStatisticCurrent("PassengerCountBus", out string statError);
            if (statError != null) warnings.Add(statError);

            var locked = new List<object>();
            CensusAddLocked(locked, stopPrefabs, "roadsideStopPrefab");
            CensusAddLocked(locked, depotPrefabs, "depotPrefab");
            CensusAddLocked(locked, stationPrefabs, "stationPrefab");
            CensusAddLocked(locked, linePrefabs, "linePrefab");

            if (busLines.Count == 0) warnings.Add("NO_BUS_LINES_IN_THIS_SNAPSHOT: census only; no native pathfinding preview was run and existing stops do not prove a line can be created");
            if (placedDepots.Count == 0) warnings.Add("NO_BUS_DEPOT_IN_THIS_SNAPSHOT: bus lines would get no vehicles until a depot is built");
            if (locked.Count > 0) warnings.Add("LOCKED_PREFABS_PRESENT: see lockedPrefabs[]; locked entries are not eligible until the game milestone unlocks them (never force)");
            warnings.Add("PassengerCountBus is a city-wide game statistic, not per-line ridership; zero does not prove there is no bus service and non-zero does not prove any particular line works");
            warnings.Add("Bus stop placement and line creation are existing write routes but were not exercised by this census; Auto Bus Lines is not integrated into this bridge");

            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                schema = "cs2mcp/bus-census-v1",
                game = CensusGameInfo(sim, cityConfig),
                provenance = new
                {
                    realRead = new[]
                    {
                        "stops[]: existing /transit/stops handler (TransportStopQuery + TransportStopData + ConnectedRoute) filtered to type=bus",
                        "lines[]: existing /transit/lines handler (game TransportUIUtils.BuildTransportLine) filtered to type=bus",
                        "placeableStopPrefabs/depotPrefabs/stationPrefabs/linePrefabs: prefab entities + live IsLocked / BuildingData / PlaceableObjectData",
                        "depotCandidates: ECS TransitDepotQuery entities whose prefab TransportDepotData.m_TransportType==Bus",
                        "placedBusBuildings: ECS PlacedBuildingQuery prefabs whose name contains Bus",
                        "statistics.PassengerCountBus: existing /city/statistics handler",
                    },
                    derived = new[]
                    {
                        "summary local/outside/active stop counts, unlocked prefab counts, lockedPrefabs list, line vehicle/passenger sums",
                    },
                    models = new object[0],
                },
                summary = new
                {
                    stops = busStops.Count,
                    localStops,
                    outsideConnectionStops = outsideStops,
                    activeStops,
                    lines = busLines.Count,
                    placedDepots = placedDepots.Count,
                    placedBusBuildings = placedBusBuildings.Count,
                    depotPrefabCandidates = depotPrefabs.Count,
                    stationPrefabCandidates = stationPrefabs.Count,
                    placeableStopPrefabs = stopPrefabs.Count,
                    unlockedPlaceableStopPrefabs = stopPrefabs.Count(r => !(bool)r["locked"]),
                    lockedPrefabs = locked.Count,
                    passengerCountBus = passengerCountBus,
                },
                stops = busStops,
                lines = busLines,
                placeableStopPrefabs = stopPrefabs,
                depotCandidates = placedDepots,
                placedBusBuildings,
                depotPrefabs,
                stationPrefabs,
                linePrefabs,
                statistics = new Dictionary<string, object> { ["PassengerCountBus"] = passengerCountBus },
                lockedPrefabs = locked,
                transitTotals = new { stopsTotal, linesTotal },
                warnings,
                notes = new[]
                {
                    "Census is read-only observation: stops/lines are reported exactly as the existing transit handlers see them; no stop/line/depot/vehicle/policy write is performed.",
                    "Locked flags are live IsLocked values at this frame; milestones can change them. Locked candidates are listed for visibility only and must not be forced.",
                    "Difference from /transit/stops|lines: those are the raw transit lists; this route adds bus-only rollup, placed depot/station inventory, prefab lock/cost/lot table and PassengerCountBus.",
                },
            });
        }

        // ---------------------------------------------------------------------------------------
        // GET /seaport/census
        // ---------------------------------------------------------------------------------------
        private BridgeResponse GetSeaportCensus(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            CityConfigurationSystem cityConfig = World.GetOrCreateSystemManaged<CityConfigurationSystem>();
            var warnings = new List<string>();

            int stopsTotal, linesTotal;
            JObject stopsJson = CensusTransitStopsJson(out stopsTotal);
            JObject linesJson = CensusTransitLinesJson(out linesTotal);
            if (stopsJson == null) warnings.Add("ListTransitStops returned no JSON; ship stops[] may be incomplete");
            if (linesJson == null) warnings.Add("ListTransitLines returned no JSON; ship lines[] may be incomplete");
            List<JObject> shipStops = CensusRows(stopsJson, "stops").Where(s => string.Equals(CensusString(s, "type"), "ship", StringComparison.OrdinalIgnoreCase)).ToList();
            List<JObject> shipLines = CensusRows(linesJson, "lines").Where(l => string.Equals(CensusString(l, "type"), "ship", StringComparison.OrdinalIgnoreCase)).ToList();

            var cargoStops = new List<JObject>();
            var passengerStops = new List<JObject>();
            var outsideConnections = new List<JObject>();
            var otherStops = new List<JObject>();
            foreach (JObject stop in shipStops)
            {
                string prefab = CensusString(stop, "prefab") ?? "";
                bool outside = CensusBool(stop, "outsideConnection");
                bool cargo = CensusBool(stop, "cargo");
                bool passenger = CensusBool(stop, "passenger");
                if (outside)
                {
                    outsideConnections.Add(stop);
                }
                else if (prefab.IndexOf("Cargo", StringComparison.OrdinalIgnoreCase) >= 0 || (cargo && !passenger))
                {
                    cargoStops.Add(stop);
                }
                else if (prefab.IndexOf("Passenger", StringComparison.OrdinalIgnoreCase) >= 0 || (passenger && !cargo))
                {
                    passengerStops.Add(stop);
                }
                else
                {
                    otherStops.Add(stop);
                }
            }
            var cargoLines = shipLines.Where(l => CensusBool(l, "isCargo")).ToList();
            var passengerLines = shipLines.Where(l => !CensusBool(l, "isCargo")).ToList();
            long totalVehicles = 0;
            long totalOnBoard = 0;
            foreach (JObject line in shipLines)
            {
                long? v = CensusLong(line, "vehicles");
                long? onBoard = CensusLong(line, "passengersOnBoard");
                if (v.HasValue) totalVehicles += v.Value;
                if (onBoard.HasValue) totalOnBoard += onBoard.Value;
            }
            long cargoOnBoard = 0;
            foreach (JObject line in cargoLines)
            {
                long? onBoard = CensusLong(line, "passengersOnBoard");
                if (onBoard.HasValue) cargoOnBoard += onBoard.Value;
            }

            List<object> ports = CensusPlacedBuildings(prefabSystem, name => name.IndexOf("Harbor", StringComparison.OrdinalIgnoreCase) >= 0 || name.IndexOf("Ferry", StringComparison.OrdinalIgnoreCase) >= 0);
            List<Dictionary<string, object>> harborPrefabs = CensusBuildingPrefabs(prefabSystem, name => name.IndexOf("Harbor", StringComparison.OrdinalIgnoreCase) >= 0);
            List<Dictionary<string, object>> ferryPrefabs = CensusBuildingPrefabs(prefabSystem, name => name.IndexOf("Ferry", StringComparison.OrdinalIgnoreCase) >= 0);
            List<Dictionary<string, object>> shipLinePrefabs = CensusLinePrefabs(prefabSystem, TransportType.Ship);
            List<Dictionary<string, object>> shipStopPrefabs = CensusRoadsideStopPrefabs(prefabSystem, TransportType.Ship);

            // Waterway / seaway net prefabs (availability + live lock only; never a navigability claim).
            var seawayPrefabs = new List<Dictionary<string, object>>();
            using (NativeArray<Entity> prefabEntities = NetPrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in prefabEntities)
                {
                    PrefabBase prefab;
                    try { prefab = prefabSystem.GetPrefab<PrefabBase>(entity); } catch { prefab = null; }
                    if (prefab == null || prefab.name == null) continue;
                    bool isWaterway = prefab.GetType().Name.IndexOf("Waterway", StringComparison.OrdinalIgnoreCase) >= 0
                        || prefab.name.IndexOf("Seaway", StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!isWaterway) continue;
                    var row = new Dictionary<string, object>
                    {
                        ["name"] = prefab.name,
                        ["type"] = prefab.GetType().Name,
                        ["locked"] = IsLocked(entity),
                    };
                    if (EntityManager.HasComponent<NetData>(entity))
                    {
                        row["layers"] = EntityManager.GetComponentData<NetData>(entity).m_RequiredLayers.ToString();
                    }
                    seawayPrefabs.Add(row);
                }
            }
            seawayPrefabs.Sort((a, b) => string.CompareOrdinal((string)a["name"], (string)b["name"]));

            long? passengerCountShip = CensusStatisticCurrent("PassengerCountShip", out string statError);
            if (statError != null) warnings.Add(statError);

            var locked = new List<object>();
            CensusAddLocked(locked, harborPrefabs, "harborBuildingPrefab");
            CensusAddLocked(locked, ferryPrefabs, "ferryBuildingPrefab");
            CensusAddLocked(locked, shipLinePrefabs, "shipLinePrefab");
            CensusAddLocked(locked, shipStopPrefabs, "shipRoadsideStopPrefab");
            CensusAddLocked(locked, seawayPrefabs, "seawayNetPrefab");

            if (shipStops.Count == 0) warnings.Add("NO_SHIP_STOPS_IN_THIS_SNAPSHOT");
            if (shipLines.Count == 0) warnings.Add("NO_SHIP_LINES_IN_THIS_SNAPSHOT");
            warnings.Add("nativePathfind=false: this census never runs native route pathfinding; line vehicles/usage/cargo come from the game transportation UI helper and are observations, not an operability guarantee");
            warnings.Add("Passenger ship/ferry line creation is not supported by the current bridge (CreateRoute accepts cargo ship only; /transit/lines/create has no ship/ferry type); ferry/terminal prefabs may be locked and must not be forced");
            warnings.Add("Seaway prefabs are listed for availability/lock state only; the bridge cannot edit or validate navigable channels, and the Python seaway A* prototype is not part of this endpoint");
            warnings.Add("Cargo line passengersOnBoard is the game's cargo-on-board figure for cargo lines (not human passengers); totals below are derived sums of the per-line UI helper values");
            if (locked.Count > 0) warnings.Add("LOCKED_PREFABS_PRESENT: see lockedPrefabs[]; locked entries are not eligible until unlocked by game progress");

            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                schema = "cs2mcp/seaport-census-v1",
                game = CensusGameInfo(sim, cityConfig),
                provenance = new
                {
                    realRead = new[]
                    {
                        "lines[]: existing /transit/lines handler (game TransportUIUtils.BuildTransportLine) filtered to type=ship; includes vehicles/usage/passengersOnBoard/lengthMeters/stops",
                        "stops: existing /transit/stops handler filtered to type=ship; classified into cargo/passenger/outsideConnections by prefab name and TransportStopData passenger/cargo flags",
                        "ports: ECS PlacedBuildingQuery buildings whose prefab name contains Harbor or Ferry",
                        "prefabs.harbors/ferry/linePrefabs/seaway: prefab entities + live IsLocked / BuildingData / PlaceableObjectData / NetData",
                        "statistics.PassengerCountShip: existing /city/statistics handler",
                    },
                    derived = new[]
                    {
                        "stop category arrays and counts, cargo/passenger line split, fleet totals (sum of per-line vehicles and on-board figures), lockedPrefabs list",
                    },
                    models = new object[0],
                },
                summary = new
                {
                    shipStops = shipStops.Count,
                    cargoStops = cargoStops.Count,
                    cargoStopsActive = cargoStops.Count(s => CensusBool(s, "active")),
                    passengerStops = passengerStops.Count,
                    passengerStopsActive = passengerStops.Count(s => CensusBool(s, "active")),
                    outsideConnections = outsideConnections.Count,
                    otherStops = otherStops.Count,
                    shipLines = shipLines.Count,
                    cargoLines = cargoLines.Count,
                    passengerLines = passengerLines.Count,
                    ports = ports.Count,
                    harborPrefabs = harborPrefabs.Count,
                    ferryPrefabs = ferryPrefabs.Count,
                    seawayPrefabs = seawayPrefabs.Count,
                    shipLinePrefabs = shipLinePrefabs.Count,
                    lockedPrefabs = locked.Count,
                    vehiclesOnShipLines = totalVehicles,
                    cargoOnBoardOnCargoLines = cargoOnBoard,
                    onBoardSumAllShipLines = totalOnBoard,
                    passengerCountShip = passengerCountShip,
                },
                lines = shipLines,
                stops = new
                {
                    cargo = cargoStops,
                    passenger = passengerStops,
                    outsideConnections,
                    other = otherStops,
                },
                ports,
                prefabs = new
                {
                    harbors = harborPrefabs,
                    ferry = ferryPrefabs,
                    seaway = seawayPrefabs,
                    linePrefabs = shipLinePrefabs,
                    roadsideStopPrefabs = shipStopPrefabs,
                },
                fleet = new
                {
                    vehiclesOnShipLines = totalVehicles,
                    cargoOnBoardOnCargoLines = cargoOnBoard,
                    onBoardSumAllShipLines = totalOnBoard,
                    source = "derived sum over lines[] from game transportation UI helper; not a live vessel-position list and not native pathfinding",
                },
                statistics = new Dictionary<string, object> { ["PassengerCountShip"] = passengerCountShip },
                lockedPrefabs = locked,
                transitTotals = new { stopsTotal, linesTotal },
                coverage = new
                {
                    nativePathfind = false,
                    passengerShipLineApiSupported = false,
                    cargoShipLineCreateRoute = "source-present (POST /transit/routes/create?type=ship&cargo=true), not exercised by this census",
                    channelEditing = false,
                    note = "census is observational; freight-diagnostics also states nativePathfind=false. Do not treat static counts as proof a route is operable.",
                },
                warnings,
                notes = new[]
                {
                    "Difference from /transit/stops|lines: those reject type=ship; this route reads the unfiltered transit handlers and classifies ship entities itself, and adds port buildings/prefab lock tables/fleet totals.",
                    "Difference from /city/freight-diagnostics: that is a static freight preflight/proposal view; this is a seaport census of observed stops, lines, vessels/cargo figures, buildings and prefabs.",
                    "Locked flags are live IsLocked values at this frame; never force locked prefabs.",
                },
            });
        }
    }
}
