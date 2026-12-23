using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Colossal.Mathematics;
using Game.City;
using Game.Prefabs;
using Game.Simulation;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;

namespace CS2MCP
{
    /// <summary>
    /// Rail Surgeon v1 (task t3 read-only diagnostics + task t6 guarded node move).
    ///
    /// Read-only routes in THIS file (registered in RequestHandlers.Handle):
    ///   GET /rail/graph           — snapshot of placed railway net edges (Train Track prefabs),
    ///                               their real ECS nodes, Bezier4x3 curves, ConnectedEdge buffers,
    ///                               NodeGeometry / Elevation / Aggregated / Composition / EdgeGeometry
    ///                               and connected components derived from real entity relations.
    ///   GET /rail/snap/candidates — pairs of rail nodes that belong to DIFFERENT connected
    ///                               components but lie within maxDistance (default 10 m), sorted by
    ///                               distance. A candidate is a geometric hint only: moving a node
    ///                               onto it does NOT merge or weld ECS entities.
    ///
    /// State-changing routes live in the sibling partial file RequestHandlers.RailSurgeon.Move.cs
    /// and are POST-only via HttpBridgeServer.IsMutatingPath (dryRun defaults to true):
    ///   POST /rail/node/move        — preflight/preview, or confirmed single-node move
    ///   POST /rail/node/move/undo   — restore the most recent (or named) applied move from the
    ///                                 in-memory journal. Move never welds, merges or deletes.
    ///
    /// Read-only contract of THIS file: it uses only EntityManager.Exists / HasComponent / HasBuffer /
    /// GetComponentData / GetBuffer(..., isReadOnly: true), the cached read-only entity queries
    /// declared elsewhere in this partial class, and PrefabSystem.GetPrefab. It never requests a
    /// writable buffer or component reference and never mutates ECS state, rail data, lanes,
    /// aggregates or energy data. All work runs synchronously on the simulation main thread
    /// (the handler is invoked from BridgeSystem.OnUpdate); nothing here waits for frames.
    ///
    /// Rail prefab predicate (fixed, see RAIL-SURGEON-IMPLEMENTATION-SPEC.md §4.2):
    ///   runtime prefab type name == "TrackPrefab" AND prefab name contains "Train Track"
    ///   (ordinal, case-sensitive). Tram / Subway track prefabs are deliberately excluded.
    ///
    /// Component ids ("c0", "c1", ...) come from a union-find over the real Edge.m_Start /
    /// Edge.m_End entity references (and shared node entities). Coordinates are NEVER used to
    /// decide connectivity; they are only measured afterwards for /rail/snap/candidates.
    ///
    /// The "summary" block always describes the whole snapshot; "returned" describes the
    /// filtered / paged view in "nodes" and "edges". Unknown component filters yield an empty
    /// view plus a warning (never an error).
    /// </summary>
    public sealed partial class RequestHandlers
    {
        // ---------------------------------------------------------------------------------------
        // Policy constants
        // ---------------------------------------------------------------------------------------
        private const string RailTrackPrefabTypeName = "TrackPrefab";
        private const string RailTrackPrefabNameToken = "Train Track";
        private const string RailSnapNote =
            "candidates are geometric proximity between distinct ECS components; moving a node onto a candidate does NOT merge/weld entities";

        private const int RailGraphDefaultLimit = 2000;
        private const int RailGraphMaxLimit = 5000;
        private const int RailSnapDefaultLimit = 200;
        private const int RailSnapMaxLimit = 1000;
        private const float RailSnapDefaultMaxDistance = 10f;
        private const float RailSnapMinMaxDistance = 0.1f;
        private const float RailSnapMaxMaxDistance = 50f;
        private const int RailWarningCap = 200;

        // ---------------------------------------------------------------------------------------
        // Read-only snapshot model
        // ---------------------------------------------------------------------------------------
        private sealed class RailEdgeInfo
        {
            public Entity Entity;
            public string ComponentId;
            public string PrefabName;
            public string PrefabTypeName;
            public Game.Net.Edge EdgeValue;
            public Game.Net.Curve CurveValue;
            public Entity Start;
            public Entity End;
            public bool StartNodeExists;
            public bool EndNodeExists;
            public float RecomputedLength;
            public float LengthDelta;
            public bool HasEdge;
            public bool HasCurve;
            public bool HasEdgeGeometry;
            public bool HasComposition;
            public bool HasAggregated;
            public bool HasElevation;
            public bool HasSubLane;
            public bool HasTemp;
            public bool HasDeleted;
            public bool HasUpdated;
            public bool HasBatchesUpdated;
            public bool HasOwner;
            public Game.Net.Aggregated AggregatedValue;
            public Game.Net.Composition CompositionValue;
            public Game.Net.EdgeGeometry EdgeGeometryValue;
            public float EdgeStartLength;
            public float EdgeEndLength;
            public float2 ElevationValue;
            public int SublaneCount;
            public List<RailSubLaneInfo> Sublanes;
        }

        private sealed class RailSubLaneInfo
        {
            public Entity Entity;
            public bool Exists;
            public string PrefabName;
            public bool TrackLane;
            public bool TrainTrack;
            public bool EdgeLane;
            public int PathMethods;
        }

        private sealed class RailConnectedEdgeInfo
        {
            public Entity Edge;
            public bool Rail;
            public bool EdgeExists;
            public string Role;
            public Entity? OtherNode;
        }

        private sealed class RailNodeInfo
        {
            public Entity Entity;
            public string ComponentId;
            public float3 Position;
            public quaternion Rotation;
            public int RailDegree;
            public bool IsDangling;
            public bool HasNodeGeometry;
            public bool HasElevation;
            public bool HasAggregated;
            public bool HasTemp;
            public bool HasDeleted;
            public bool HasUpdated;
            public bool HasBatchesUpdated;
            public bool HasHidden;
            public bool AttachedHasParent;
            public bool HasOutsideConnection;
            public Game.Net.NodeGeometry NodeGeometryValue;
            public float2 ElevationValue;
            public List<RailConnectedEdgeInfo> ConnectedEdges = new List<RailConnectedEdgeInfo>();
            public List<Entity> IncidentRailEdges = new List<Entity>();
            public bool ConnectedNodeMatch;
            public string PrefabHint;
        }

        private sealed class RailComponentInfo
        {
            public string Id;
            public int EdgeCount;
            public int NodeCount;
            public int MinEdgeIndex = int.MaxValue;
            public int MinNodeIndex = int.MaxValue;
            public Dictionary<string, int> PrefabCounts = new Dictionary<string, int>(StringComparer.Ordinal);
        }

        private sealed class RailCandidate
        {
            public RailNodeInfo A;
            public RailNodeInfo B;
            public float Distance;
            public float HorizontalDistance;
            public float VerticalDelta;
            public float3 Gap;
            public bool BothDangling;
        }

        private sealed class RailSnapshot
        {
            public long FrameIndex;
            public bool Paused;
            public string CityName;
            public readonly List<RailEdgeInfo> Edges = new List<RailEdgeInfo>();
            public readonly Dictionary<Entity, RailEdgeInfo> EdgeByEntity = new Dictionary<Entity, RailEdgeInfo>();
            public readonly List<RailNodeInfo> Nodes = new List<RailNodeInfo>();
            public readonly Dictionary<Entity, RailNodeInfo> NodeByEntity = new Dictionary<Entity, RailNodeInfo>();
            public readonly List<RailComponentInfo> Components = new List<RailComponentInfo>();
            public readonly Dictionary<Entity, string> ComponentOf = new Dictionary<Entity, string>();
            public readonly Dictionary<string, int> PrefabHistogram = new Dictionary<string, int>(StringComparer.Ordinal);
            public readonly SortedDictionary<string, int> DegreeHistogram = new SortedDictionary<string, int>(StringComparer.Ordinal);
            public readonly List<string> RailPrefabNames = new List<string>();
            public readonly List<string> Warnings = new List<string>();
            public int DanglingNodes;
            public bool TopologyConsistent = true;
            public int SuppressedWarnings;

            public void Warn(string message)
            {
                if (Warnings.Count < RailWarningCap)
                {
                    Warnings.Add(message);
                }
                else
                {
                    SuppressedWarnings++;
                }
            }

            /// <summary>JSON-safe float: NaN/Inf become null and are reported in warnings.</summary>
            public float? F(float value, string label)
            {
                if (float.IsNaN(value) || float.IsInfinity(value))
                {
                    Warn("non-finite float at " + label + " (serialized as null)");
                    return null;
                }
                return value;
            }

            public object V(float3 value, string label)
            {
                return new
                {
                    x = F(value.x, label + ".x"),
                    y = F(value.y, label + ".y"),
                    z = F(value.z, label + ".z"),
                };
            }

            public object B(Bounds3 value, string label)
            {
                return new
                {
                    min = V(value.min, label + ".min"),
                    max = V(value.max, label + ".max"),
                };
            }
        }

        // ---------------------------------------------------------------------------------------
        // Small helpers
        // ---------------------------------------------------------------------------------------
        private static bool RailIsTrackPrefab(PrefabBase prefab)
        {
            return prefab != null
                && prefab.name != null
                && string.Equals(prefab.GetType().Name, RailTrackPrefabTypeName, StringComparison.Ordinal)
                && prefab.name.IndexOf(RailTrackPrefabNameToken, StringComparison.Ordinal) >= 0;
        }

        private static object RailEntityJson(Entity entity)
        {
            return new { index = entity.Index, version = entity.Version };
        }

        private static string RailEntityText(Entity entity)
        {
            return entity.Index.ToString(CultureInfo.InvariantCulture) + ":" + entity.Version.ToString(CultureInfo.InvariantCulture);
        }

        private static int RailEntityCompare(Entity a, Entity b)
        {
            int c = a.Index.CompareTo(b.Index);
            return c != 0 ? c : a.Version.CompareTo(b.Version);
        }

        private static void RailUfAdd(Dictionary<Entity, Entity> parent, Entity entity)
        {
            if (!parent.ContainsKey(entity))
            {
                parent[entity] = entity;
            }
        }

        private static Entity RailUfFind(Dictionary<Entity, Entity> parent, Entity entity)
        {
            Entity root = entity;
            while (!parent[root].Equals(root))
            {
                root = parent[root];
            }
            Entity cursor = entity;
            while (!parent[cursor].Equals(root))
            {
                Entity next = parent[cursor];
                parent[cursor] = root;
                cursor = next;
            }
            return root;
        }

        private static void RailUfUnion(Dictionary<Entity, Entity> parent, Entity a, Entity b)
        {
            Entity ra = RailUfFind(parent, a);
            Entity rb = RailUfFind(parent, b);
            if (!ra.Equals(rb))
            {
                parent[rb] = ra;
            }
        }

        private static BridgeResponse RailError(int status, string code, string message, object detail = null, object frameIndex = null)
        {
            return BridgeResponse.Json(new
            {
                ok = false,
                code,
                error = message,
                detail,
                frameIndex,
            }, status);
        }

        private object RailFrameIndexOrNull()
        {
            try
            {
                SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
                return Convert.ToInt64(sim.frameIndex);
            }
            catch
            {
                return null;
            }
        }

        private BridgeResponse RailCityError()
        {
            return RailError(409, "CITY_NOT_LOADED",
                "no city loaded (in main menu or editor) or city entity not initialized yet; load a save first",
                null, RailFrameIndexOrNull());
        }

        private BridgeResponse RailBadRequest(string message, object frameIndex = null)
        {
            return RailError(400, "BAD_REQUEST", message, null, frameIndex);
        }

        // ---------------------------------------------------------------------------------------
        // Snapshot construction (read-only)
        // ---------------------------------------------------------------------------------------
        private RailSnapshot BuildRailSnapshot(bool includeLanes)
        {
            var snapshot = new RailSnapshot();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            snapshot.FrameIndex = Convert.ToInt64(sim.frameIndex);
            snapshot.Paused = sim.selectedSpeed <= 0f;
            snapshot.CityName = World.GetOrCreateSystemManaged<CityConfigurationSystem>().cityName;
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();

            // (a) Every network prefab that satisfies the railway predicate — echoed for auditing.
            var matchedPrefabNames = new SortedSet<string>(StringComparer.Ordinal);
            using (NativeArray<Entity> prefabEntities = NetPrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity prefabEntity in prefabEntities)
                {
                    PrefabBase candidate;
                    try
                    {
                        candidate = prefabSystem.GetPrefab<PrefabBase>(prefabEntity);
                    }
                    catch
                    {
                        continue;
                    }
                    if (RailIsTrackPrefab(candidate))
                    {
                        matchedPrefabNames.Add(candidate.name);
                    }
                }
            }
            snapshot.RailPrefabNames.AddRange(matchedPrefabNames);

            // (b) Placed rail edges: same population as the existing placed-road query
            // (Edge + Curve + PrefabRef, without Temp / Deleted / Owner), then filtered by prefab.
            var edges = new List<RailEdgeInfo>();
            using (NativeArray<Entity> entities = PlacedRoadQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    if (EntityManager.HasComponent<Game.Tools.Temp>(entity)
                        || EntityManager.HasComponent<Game.Common.Deleted>(entity)
                        || EntityManager.HasComponent<Game.Common.Owner>(entity))
                    {
                        continue;
                    }
                    if (!EntityManager.HasComponent<PrefabRef>(entity)
                        || !EntityManager.HasComponent<Game.Net.Edge>(entity)
                        || !EntityManager.HasComponent<Game.Net.Curve>(entity))
                    {
                        continue;
                    }
                    PrefabRef prefabRef = EntityManager.GetComponentData<PrefabRef>(entity);
                    PrefabBase prefab;
                    try
                    {
                        prefab = prefabSystem.GetPrefab<PrefabBase>(prefabRef.m_Prefab);
                    }
                    catch
                    {
                        prefab = null;
                    }
                    if (!RailIsTrackPrefab(prefab))
                    {
                        continue;
                    }

                    var info = new RailEdgeInfo
                    {
                        Entity = entity,
                        PrefabName = prefab.name,
                        PrefabTypeName = prefab.GetType().Name,
                        EdgeValue = EntityManager.GetComponentData<Game.Net.Edge>(entity),
                        CurveValue = EntityManager.GetComponentData<Game.Net.Curve>(entity),
                        HasEdge = true,
                        HasCurve = true,
                        HasTemp = false,
                        HasDeleted = false,
                        HasOwner = false,
                    };
                    info.Start = info.EdgeValue.m_Start;
                    info.End = info.EdgeValue.m_End;
                    info.StartNodeExists = EntityManager.Exists(info.Start) && EntityManager.HasComponent<Game.Net.Node>(info.Start);
                    info.EndNodeExists = EntityManager.Exists(info.End) && EntityManager.HasComponent<Game.Net.Node>(info.End);
                    info.RecomputedLength = MathUtils.Length(info.CurveValue.m_Bezier);
                    info.LengthDelta = info.RecomputedLength - info.CurveValue.m_Length;

                    info.HasEdgeGeometry = EntityManager.HasComponent<Game.Net.EdgeGeometry>(entity);
                    if (info.HasEdgeGeometry)
                    {
                        info.EdgeGeometryValue = EntityManager.GetComponentData<Game.Net.EdgeGeometry>(entity);
                        // Game.Net.Segment = { Bezier4x3 m_Left; Bezier4x3 m_Right; float2 m_Length; }.
                        info.EdgeStartLength = info.EdgeGeometryValue.m_Start.middleLength;
                        info.EdgeEndLength = info.EdgeGeometryValue.m_End.middleLength;
                    }
                    info.HasComposition = EntityManager.HasComponent<Game.Net.Composition>(entity);
                    if (info.HasComposition)
                    {
                        info.CompositionValue = EntityManager.GetComponentData<Game.Net.Composition>(entity);
                    }
                    info.HasAggregated = EntityManager.HasComponent<Game.Net.Aggregated>(entity);
                    if (info.HasAggregated)
                    {
                        info.AggregatedValue = EntityManager.GetComponentData<Game.Net.Aggregated>(entity);
                    }
                    info.HasElevation = EntityManager.HasComponent<Game.Net.Elevation>(entity);
                    if (info.HasElevation)
                    {
                        info.ElevationValue = EntityManager.GetComponentData<Game.Net.Elevation>(entity).m_Elevation;
                    }
                    info.HasUpdated = EntityManager.HasComponent<Game.Common.Updated>(entity);
                    info.HasBatchesUpdated = EntityManager.HasComponent<Game.Common.BatchesUpdated>(entity);
                    info.HasSubLane = EntityManager.HasBuffer<Game.Net.SubLane>(entity);
                    if (info.HasSubLane)
                    {
                        DynamicBuffer<Game.Net.SubLane> subLanes = EntityManager.GetBuffer<Game.Net.SubLane>(entity, isReadOnly: true);
                        info.SublaneCount = subLanes.Length;
                        if (includeLanes)
                        {
                            info.Sublanes = new List<RailSubLaneInfo>(subLanes.Length);
                            for (int i = 0; i < subLanes.Length; i++)
                            {
                                Game.Net.SubLane entry = subLanes[i];
                                Entity laneEntity = entry.m_SubLane;
                                bool laneExists = EntityManager.Exists(laneEntity);
                                var laneInfo = new RailSubLaneInfo
                                {
                                    Entity = laneEntity,
                                    Exists = laneExists,
                                    PathMethods = (int)entry.m_PathMethods,
                                };
                                if (laneExists)
                                {
                                    if (EntityManager.HasComponent<PrefabRef>(laneEntity))
                                    {
                                        PrefabBase lanePrefab = null;
                                        try
                                        {
                                            lanePrefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(laneEntity).m_Prefab);
                                        }
                                        catch
                                        {
                                            lanePrefab = null;
                                        }
                                        laneInfo.PrefabName = lanePrefab != null ? lanePrefab.name : null;
                                    }
                                    laneInfo.TrackLane = EntityManager.HasComponent<Game.Net.TrackLane>(laneEntity);
                                    laneInfo.TrainTrack = EntityManager.HasComponent<Game.Net.TrainTrack>(laneEntity);
                                    laneInfo.EdgeLane = EntityManager.HasComponent<Game.Net.EdgeLane>(laneEntity);
                                }
                                info.Sublanes.Add(laneInfo);
                            }
                        }
                    }
                    edges.Add(info);
                }
            }

            edges.Sort((a, b) => RailEntityCompare(a.Entity, b.Entity));
            snapshot.Edges.AddRange(edges);
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                snapshot.EdgeByEntity[edge.Entity] = edge;
                int count;
                snapshot.PrefabHistogram.TryGetValue(edge.PrefabName, out count);
                snapshot.PrefabHistogram[edge.PrefabName] = count + 1;
            }

            // (c) Union-find over real entity references. Endpoints without a Node component still
            // take part (conservatively), so a broken endpoint never silently splits a component.
            var parent = new Dictionary<Entity, Entity>();
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                RailUfAdd(parent, edge.Start);
                RailUfAdd(parent, edge.End);
                RailUfUnion(parent, edge.Start, edge.End);
            }

            var groups = new Dictionary<Entity, RailComponentInfo>();
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                Entity root = RailUfFind(parent, edge.Start);
                RailComponentInfo group;
                if (!groups.TryGetValue(root, out group))
                {
                    group = new RailComponentInfo();
                    groups[root] = group;
                }
                group.EdgeCount++;
                group.MinEdgeIndex = Math.Min(group.MinEdgeIndex, edge.Entity.Index);
                int count;
                group.PrefabCounts.TryGetValue(edge.PrefabName, out count);
                group.PrefabCounts[edge.PrefabName] = count + 1;
            }

            // (d) Nodes: only real entities that have a Node component and are referenced by at
            // least one placed rail edge. Never fabricate a node for a dangling reference.
            var nodeEntities = new HashSet<Entity>();
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                if (edge.StartNodeExists)
                {
                    nodeEntities.Add(edge.Start);
                }
                else
                {
                    snapshot.Warn("edge " + RailEntityText(edge.Entity) + " (" + edge.PrefabName + "): start node "
                        + RailEntityText(edge.Start) + " does not exist or has no Node component");
                    snapshot.TopologyConsistent = false;
                }
                if (edge.EndNodeExists)
                {
                    nodeEntities.Add(edge.End);
                }
                else
                {
                    snapshot.Warn("edge " + RailEntityText(edge.Entity) + " (" + edge.PrefabName + "): end node "
                        + RailEntityText(edge.End) + " does not exist or has no Node component");
                    snapshot.TopologyConsistent = false;
                }
            }
            var orderedNodes = nodeEntities.ToList();
            orderedNodes.Sort(RailEntityCompare);

            foreach (Entity nodeEntity in orderedNodes)
            {
                Game.Net.Node nodeData = EntityManager.GetComponentData<Game.Net.Node>(nodeEntity);
                var info = new RailNodeInfo
                {
                    Entity = nodeEntity,
                    Position = nodeData.m_Position,
                    Rotation = nodeData.m_Rotation,
                    HasNodeGeometry = EntityManager.HasComponent<Game.Net.NodeGeometry>(nodeEntity),
                    HasElevation = EntityManager.HasComponent<Game.Net.Elevation>(nodeEntity),
                    HasAggregated = EntityManager.HasComponent<Game.Net.Aggregated>(nodeEntity),
                    HasTemp = EntityManager.HasComponent<Game.Tools.Temp>(nodeEntity),
                    HasDeleted = EntityManager.HasComponent<Game.Common.Deleted>(nodeEntity),
                    HasUpdated = EntityManager.HasComponent<Game.Common.Updated>(nodeEntity),
                    HasBatchesUpdated = EntityManager.HasComponent<Game.Common.BatchesUpdated>(nodeEntity),
                    HasHidden = EntityManager.HasComponent<Game.Tools.Hidden>(nodeEntity),
                    HasOutsideConnection = EntityManager.HasComponent<Game.Objects.OutsideConnection>(nodeEntity)
                        || EntityManager.HasComponent<Game.Net.OutsideConnection>(nodeEntity),
                };
                if (info.HasNodeGeometry)
                {
                    info.NodeGeometryValue = EntityManager.GetComponentData<Game.Net.NodeGeometry>(nodeEntity);
                }
                if (info.HasElevation)
                {
                    info.ElevationValue = EntityManager.GetComponentData<Game.Net.Elevation>(nodeEntity).m_Elevation;
                }
                if (EntityManager.HasComponent<Game.Objects.Attached>(nodeEntity))
                {
                    info.AttachedHasParent = !EntityManager.GetComponentData<Game.Objects.Attached>(nodeEntity).m_Parent.Equals(Entity.Null);
                }

                // Real incident rail edges from the Edge.m_Start / m_End relation.
                var incident = new List<Entity>();
                var incidentSet = new HashSet<Entity>();
                foreach (RailEdgeInfo edge in snapshot.Edges)
                {
                    if (edge.Start.Equals(nodeEntity) || edge.End.Equals(nodeEntity))
                    {
                        if (incidentSet.Add(edge.Entity))
                        {
                            incident.Add(edge.Entity);
                        }
                    }
                }
                incident.Sort(RailEntityCompare);
                info.IncidentRailEdges = incident;
                info.RailDegree = incident.Count;
                info.IsDangling = info.RailDegree == 1;

                // ConnectedEdge buffer as stored on the node (read-only). Includes non-rail entries.
                var bufferEdgeSet = new HashSet<Entity>();
                if (EntityManager.HasBuffer<Game.Net.ConnectedEdge>(nodeEntity))
                {
                    DynamicBuffer<Game.Net.ConnectedEdge> buffer = EntityManager.GetBuffer<Game.Net.ConnectedEdge>(nodeEntity, isReadOnly: true);
                    for (int i = 0; i < buffer.Length; i++)
                    {
                        Entity edgeEntity = buffer[i].m_Edge;
                        bufferEdgeSet.Add(edgeEntity);
                        RailEdgeInfo railEdge;
                        bool isRail = snapshot.EdgeByEntity.TryGetValue(edgeEntity, out railEdge);
                        bool exists = isRail || (EntityManager.Exists(edgeEntity) && EntityManager.HasComponent<Game.Net.Edge>(edgeEntity));
                        string role = "unknown";
                        Entity? other = null;
                        if (exists)
                        {
                            Game.Net.Edge edgeValue = isRail ? railEdge.EdgeValue : EntityManager.GetComponentData<Game.Net.Edge>(edgeEntity);
                            bool atStart = edgeValue.m_Start.Equals(nodeEntity);
                            bool atEnd = edgeValue.m_End.Equals(nodeEntity);
                            if (atStart && atEnd)
                            {
                                role = "both";
                                other = nodeEntity;
                            }
                            else if (atStart)
                            {
                                role = "start";
                                other = edgeValue.m_End;
                            }
                            else if (atEnd)
                            {
                                role = "end";
                                other = edgeValue.m_Start;
                            }
                            else
                            {
                                role = "none";
                            }
                        }
                        info.ConnectedEdges.Add(new RailConnectedEdgeInfo
                        {
                            Edge = edgeEntity,
                            Rail = isRail,
                            EdgeExists = exists,
                            Role = role,
                            OtherNode = other,
                        });
                    }
                }

                // Cross-check both directions of the relation.
                bool match = true;
                foreach (Entity incidentEdge in info.IncidentRailEdges)
                {
                    if (!bufferEdgeSet.Contains(incidentEdge))
                    {
                        match = false;
                        snapshot.Warn("node " + RailEntityText(nodeEntity) + ": incident rail edge "
                            + RailEntityText(incidentEdge) + " is missing from its ConnectedEdge buffer");
                    }
                }
                foreach (RailConnectedEdgeInfo connected in info.ConnectedEdges)
                {
                    if (!connected.Rail)
                    {
                        continue;
                    }
                    RailEdgeInfo railEdge = snapshot.EdgeByEntity[connected.Edge];
                    if (!railEdge.Start.Equals(nodeEntity) && !railEdge.End.Equals(nodeEntity))
                    {
                        match = false;
                        snapshot.Warn("node " + RailEntityText(nodeEntity) + ": ConnectedEdge buffer lists rail edge "
                            + RailEntityText(connected.Edge) + " which does not reference this node");
                    }
                }
                info.ConnectedNodeMatch = match;
                if (!match)
                {
                    snapshot.TopologyConsistent = false;
                }

                // prefabHint: most frequent prefab among incident rail edges (tie-break: ordinal name).
                if (info.IncidentRailEdges.Count > 0)
                {
                    var counts = new Dictionary<string, int>(StringComparer.Ordinal);
                    foreach (Entity incidentEdge in info.IncidentRailEdges)
                    {
                        string prefabName = snapshot.EdgeByEntity[incidentEdge].PrefabName;
                        int count;
                        counts.TryGetValue(prefabName, out count);
                        counts[prefabName] = count + 1;
                    }
                    info.PrefabHint = counts
                        .OrderByDescending(pair => pair.Value)
                        .ThenBy(pair => pair.Key, StringComparer.Ordinal)
                        .First().Key;
                }

                if (info.IsDangling)
                {
                    snapshot.DanglingNodes++;
                }
                string degreeKey = info.RailDegree.ToString(CultureInfo.InvariantCulture);
                int degreeCount;
                snapshot.DegreeHistogram.TryGetValue(degreeKey, out degreeCount);
                snapshot.DegreeHistogram[degreeKey] = degreeCount + 1;

                snapshot.Nodes.Add(info);
                snapshot.NodeByEntity[nodeEntity] = info;

                Entity nodeRoot = RailUfFind(parent, nodeEntity);
                RailComponentInfo nodeGroup;
                if (groups.TryGetValue(nodeRoot, out nodeGroup))
                {
                    nodeGroup.NodeCount++;
                    nodeGroup.MinNodeIndex = Math.Min(nodeGroup.MinNodeIndex, nodeEntity.Index);
                }
            }

            // (e) Number components by their smallest real entity index (edge or node).
            var orderedGroups = groups.Values.ToList();
            orderedGroups.Sort((a, b) =>
            {
                int c = Math.Min(a.MinEdgeIndex, a.MinNodeIndex).CompareTo(Math.Min(b.MinEdgeIndex, b.MinNodeIndex));
                if (c != 0) return c;
                c = a.MinEdgeIndex.CompareTo(b.MinEdgeIndex);
                return c != 0 ? c : a.MinNodeIndex.CompareTo(b.MinNodeIndex);
            });
            for (int i = 0; i < orderedGroups.Count; i++)
            {
                RailComponentInfo group = orderedGroups[i];
                group.Id = "c" + i.ToString(CultureInfo.InvariantCulture);
                snapshot.Components.Add(group);
            }
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                string componentId = groups[RailUfFind(parent, edge.Start)].Id;
                edge.ComponentId = componentId;
                snapshot.ComponentOf[edge.Entity] = componentId;
            }
            foreach (RailNodeInfo node in snapshot.Nodes)
            {
                Entity root = RailUfFind(parent, node.Entity);
                node.ComponentId = groups[root].Id;
                snapshot.ComponentOf[node.Entity] = node.ComponentId;
            }
            return snapshot;
        }

        // ---------------------------------------------------------------------------------------
        // JSON projections
        // ---------------------------------------------------------------------------------------
        private object RailNodeJson(RailNodeInfo node, RailSnapshot snapshot)
        {
            string label = "node " + RailEntityText(node.Entity);
            var connected = new List<object>(node.ConnectedEdges.Count);
            foreach (RailConnectedEdgeInfo entry in node.ConnectedEdges)
            {
                connected.Add(new
                {
                    edge = RailEntityJson(entry.Edge),
                    rail = entry.Rail,
                    edgeExists = entry.EdgeExists,
                    role = entry.Role,
                    otherNode = entry.OtherNode.HasValue ? RailEntityJson(entry.OtherNode.Value) : null,
                });
            }
            var incidentEdges = new List<object>(node.IncidentRailEdges.Count);
            foreach (Entity incident in node.IncidentRailEdges)
            {
                incidentEdges.Add(RailEntityJson(incident));
            }
            return new
            {
                entity = RailEntityJson(node.Entity),
                component = node.ComponentId,
                position = snapshot.V(node.Position, label + ".position"),
                rotation = new
                {
                    x = snapshot.F(node.Rotation.value.x, label + ".rotation.x"),
                    y = snapshot.F(node.Rotation.value.y, label + ".rotation.y"),
                    z = snapshot.F(node.Rotation.value.z, label + ".rotation.z"),
                    w = snapshot.F(node.Rotation.value.w, label + ".rotation.w"),
                },
                railDegree = node.RailDegree,
                isDangling = node.IsDangling,
                has = new
                {
                    node = true,
                    nodeGeometry = node.HasNodeGeometry,
                    elevation = node.HasElevation,
                    aggregated = node.HasAggregated,
                    temp = node.HasTemp,
                    deleted = node.HasDeleted,
                    updated = node.HasUpdated,
                    batchesUpdated = node.HasBatchesUpdated,
                    hidden = node.HasHidden,
                    attached = node.AttachedHasParent,
                    outsideConnection = node.HasOutsideConnection,
                },
                nodeGeometry = node.HasNodeGeometry
                    ? (object)new
                    {
                        bounds = snapshot.B(node.NodeGeometryValue.m_Bounds, label + ".nodeGeometry.bounds"),
                        position = snapshot.F(node.NodeGeometryValue.m_Position, label + ".nodeGeometry.position"),
                        flatness = snapshot.F(node.NodeGeometryValue.m_Flatness, label + ".nodeGeometry.flatness"),
                        offset = snapshot.F(node.NodeGeometryValue.m_Offset, label + ".nodeGeometry.offset"),
                    }
                    : null,
                elevation = node.HasElevation
                    ? (object)new
                    {
                        x = snapshot.F(node.ElevationValue.x, label + ".elevation.x"),
                        y = snapshot.F(node.ElevationValue.y, label + ".elevation.y"),
                    }
                    : null,
                connectedEdgeCount = node.ConnectedEdges.Count,
                connectedEdges = connected,
                incidentRailEdges = incidentEdges,
                connectedNodeMatch = node.ConnectedNodeMatch,
                prefabHint = node.PrefabHint,
            };
        }

        private object RailEdgeJson(RailEdgeInfo edge, RailSnapshot snapshot, bool includeLanes)
        {
            string label = "edge " + RailEntityText(edge.Entity);
            object sublanes = null;
            if (includeLanes && edge.Sublanes != null)
            {
                var list = new List<object>(edge.Sublanes.Count);
                foreach (RailSubLaneInfo lane in edge.Sublanes)
                {
                    list.Add(new
                    {
                        entity = RailEntityJson(lane.Entity),
                        exists = lane.Exists,
                        prefab = lane.PrefabName,
                        trackLane = lane.TrackLane,
                        trainTrack = lane.TrainTrack,
                        edgeLane = lane.EdgeLane,
                        pathMethods = lane.PathMethods,
                    });
                }
                sublanes = list;
            }
            return new
            {
                entity = RailEntityJson(edge.Entity),
                component = edge.ComponentId,
                prefab = edge.PrefabName,
                prefabType = edge.PrefabTypeName,
                edge = new
                {
                    m_Start = RailEntityJson(edge.EdgeValue.m_Start),
                    m_End = RailEntityJson(edge.EdgeValue.m_End),
                },
                startNodeExists = edge.StartNodeExists,
                endNodeExists = edge.EndNodeExists,
                bezier = new
                {
                    a = snapshot.V(edge.CurveValue.m_Bezier.a, label + ".bezier.a"),
                    b = snapshot.V(edge.CurveValue.m_Bezier.b, label + ".bezier.b"),
                    c = snapshot.V(edge.CurveValue.m_Bezier.c, label + ".bezier.c"),
                    d = snapshot.V(edge.CurveValue.m_Bezier.d, label + ".bezier.d"),
                },
                curveLengthStored = snapshot.F(edge.CurveValue.m_Length, label + ".curveLengthStored"),
                curveLengthRecomputed = snapshot.F(edge.RecomputedLength, label + ".curveLengthRecomputed"),
                curveLengthDelta = snapshot.F(edge.LengthDelta, label + ".curveLengthDelta"),
                has = new
                {
                    edge = edge.HasEdge,
                    curve = edge.HasCurve,
                    edgeGeometry = edge.HasEdgeGeometry,
                    composition = edge.HasComposition,
                    aggregated = edge.HasAggregated,
                    elevation = edge.HasElevation,
                    subLane = edge.HasSubLane,
                    temp = edge.HasTemp,
                    deleted = edge.HasDeleted,
                    updated = edge.HasUpdated,
                    batchesUpdated = edge.HasBatchesUpdated,
                    owner = edge.HasOwner,
                },
                aggregated = edge.HasAggregated
                    ? (object)new { aggregate = RailEntityJson(edge.AggregatedValue.m_Aggregate) }
                    : null,
                composition = edge.HasComposition
                    ? (object)new
                    {
                        edge = RailEntityJson(edge.CompositionValue.m_Edge),
                        startNode = RailEntityJson(edge.CompositionValue.m_StartNode),
                        endNode = RailEntityJson(edge.CompositionValue.m_EndNode),
                    }
                    : null,
                edgeGeometry = edge.HasEdgeGeometry
                    ? (object)new
                    {
                        bounds = snapshot.B(edge.EdgeGeometryValue.m_Bounds, label + ".edgeGeometry.bounds"),
                        startLength = snapshot.F(edge.EdgeStartLength, label + ".edgeGeometry.startLength"),
                        endLength = snapshot.F(edge.EdgeEndLength, label + ".edgeGeometry.endLength"),
                    }
                    : null,
                elevation = edge.HasElevation
                    ? (object)new
                    {
                        x = snapshot.F(edge.ElevationValue.x, label + ".elevation.x"),
                        y = snapshot.F(edge.ElevationValue.y, label + ".elevation.y"),
                    }
                    : null,
                sublaneCount = edge.SublaneCount,
                sublanes,
            };
        }

        private object RailCandidateEndpointJson(RailNodeInfo node, RailSnapshot snapshot)
        {
            var incident = new List<object>(node.IncidentRailEdges.Count);
            foreach (Entity edge in node.IncidentRailEdges)
            {
                incident.Add(RailEntityJson(edge));
            }
            return new
            {
                entity = RailEntityJson(node.Entity),
                component = node.ComponentId,
                position = snapshot.V(node.Position, "candidate node " + RailEntityText(node.Entity) + ".position"),
                railDegree = node.RailDegree,
                isDangling = node.IsDangling,
                incidentEdges = incident,
                prefabHint = node.PrefabHint,
            };
        }

        // ---------------------------------------------------------------------------------------
        // GET /rail/graph
        // ---------------------------------------------------------------------------------------
        private BridgeResponse GetRailGraph(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse _))
            {
                return RailCityError();
            }

            // ---- query parameters (all optional) ----
            string componentFilter = null;
            if (request.Query.TryGetValue("component", out string rawComponent) && !string.IsNullOrEmpty(rawComponent))
            {
                componentFilter = rawComponent.Trim();
            }

            Entity? nodeFilter = null;
            if (request.Query.TryGetValue("node", out string rawNode))
            {
                if (!TryParseEntityRef(rawNode ?? "", out Entity parsedNode))
                {
                    return RailBadRequest("node must be 'index:version' (Entity.Index:Entity.Version from a previous /rail/graph response)");
                }
                nodeFilter = parsedNode;
            }

            Entity? edgeFilter = null;
            if (request.Query.TryGetValue("edge", out string rawEdge))
            {
                if (!TryParseEntityRef(rawEdge ?? "", out Entity parsedEdge))
                {
                    return RailBadRequest("edge must be 'index:version' (Entity.Index:Entity.Version from a previous /rail/graph response)");
                }
                edgeFilter = parsedEdge;
            }

            bool includeLanes = false;
            if (request.Query.ContainsKey("includeLanes"))
            {
                if (!request.TryGetBool("includeLanes", out includeLanes))
                {
                    return RailBadRequest("includeLanes must be true or false");
                }
            }

            int limit = RailGraphDefaultLimit;
            if (request.Query.ContainsKey("limit"))
            {
                if (!request.TryGetInt("limit", out int rawLimit))
                {
                    return RailBadRequest("limit must be an integer");
                }
                limit = math.clamp(rawLimit, 1, RailGraphMaxLimit);
            }

            int offset = 0;
            if (request.Query.ContainsKey("offset"))
            {
                if (!request.TryGetInt("offset", out int rawOffset))
                {
                    return RailBadRequest("offset must be an integer");
                }
                offset = math.max(rawOffset, 0);
            }

            // ---- read-only snapshot ----
            RailSnapshot snapshot = BuildRailSnapshot(includeLanes);

            if (nodeFilter.HasValue && !snapshot.NodeByEntity.ContainsKey(nodeFilter.Value))
            {
                return RailError(404, "NODE_NOT_FOUND",
                    "node " + RailEntityText(nodeFilter.Value) + " is not a railway node in the current snapshot "
                    + "(it must exist, have a Node component and be referenced by a placed Train Track edge)",
                    new { node = RailEntityJson(nodeFilter.Value), railNodes = snapshot.Nodes.Count },
                    snapshot.FrameIndex);
            }
            if (edgeFilter.HasValue && !snapshot.EdgeByEntity.ContainsKey(edgeFilter.Value))
            {
                return RailError(404, "EDGE_NOT_FOUND",
                    "edge " + RailEntityText(edgeFilter.Value) + " is not a placed railway edge in the current snapshot "
                    + "(Train Track prefab, not Temp/Deleted/Owner)",
                    new { edge = RailEntityJson(edgeFilter.Value), railEdges = snapshot.Edges.Count },
                    snapshot.FrameIndex);
            }

            bool componentKnown = componentFilter == null || snapshot.Components.Any(c => string.Equals(c.Id, componentFilter, StringComparison.Ordinal));
            if (!componentKnown)
            {
                snapshot.Warn("component filter '" + componentFilter + "' does not match any connected component in this snapshot; the filtered view is empty");
            }

            // ---- filters over the snapshot ----
            var matchedEdges = new List<RailEdgeInfo>();
            foreach (RailEdgeInfo edge in snapshot.Edges)
            {
                if (componentFilter != null && !string.Equals(edge.ComponentId, componentFilter, StringComparison.Ordinal)) continue;
                if (edgeFilter.HasValue && !edge.Entity.Equals(edgeFilter.Value)) continue;
                if (nodeFilter.HasValue && !(edge.Start.Equals(nodeFilter.Value) || edge.End.Equals(nodeFilter.Value))) continue;
                matchedEdges.Add(edge);
            }

            var matchedNodes = new List<RailNodeInfo>();
            foreach (RailNodeInfo node in snapshot.Nodes)
            {
                if (componentFilter != null && !string.Equals(node.ComponentId, componentFilter, StringComparison.Ordinal)) continue;
                if (nodeFilter.HasValue && !node.Entity.Equals(nodeFilter.Value)) continue;
                if (edgeFilter.HasValue)
                {
                    RailEdgeInfo filteredEdge = snapshot.EdgeByEntity[edgeFilter.Value];
                    if (!(filteredEdge.Start.Equals(node.Entity) || filteredEdge.End.Equals(node.Entity))) continue;
                }
                matchedNodes.Add(node);
            }

            // ---- paging of edges (nodes are always listed in full for the filter) ----
            int available = Math.Max(0, matchedEdges.Count - offset);
            int take = Math.Min(limit, available);
            bool truncated = available > take;
            var edgeJson = new List<object>(take);
            for (int i = 0; i < take; i++)
            {
                edgeJson.Add(RailEdgeJson(matchedEdges[offset + i], snapshot, includeLanes));
            }
            var nodeJson = new List<object>(matchedNodes.Count);
            foreach (RailNodeInfo node in matchedNodes)
            {
                nodeJson.Add(RailNodeJson(node, snapshot));
            }
            var componentJson = new List<object>(snapshot.Components.Count);
            foreach (RailComponentInfo component in snapshot.Components)
            {
                componentJson.Add(new
                {
                    id = component.Id,
                    edgeCount = component.EdgeCount,
                    nodeCount = component.NodeCount,
                    prefabCounts = component.PrefabCounts,
                    minEdgeIndex = component.MinEdgeIndex == int.MaxValue ? (int?)null : component.MinEdgeIndex,
                    minNodeIndex = component.MinNodeIndex == int.MaxValue ? (int?)null : component.MinNodeIndex,
                    minEntityIndex = Math.Min(component.MinEdgeIndex, component.MinNodeIndex),
                });
            }

            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                game = new { frameIndex = snapshot.FrameIndex, paused = snapshot.Paused, cityName = snapshot.CityName },
                filters = new
                {
                    component = componentFilter,
                    node = nodeFilter.HasValue ? RailEntityText(nodeFilter.Value) : null,
                    edge = edgeFilter.HasValue ? RailEntityText(edgeFilter.Value) : null,
                    includeLanes,
                    limit,
                    offset,
                },
                railPrefabsMatched = snapshot.RailPrefabNames,
                summary = new
                {
                    railEdges = snapshot.Edges.Count,
                    railNodes = snapshot.Nodes.Count,
                    components = snapshot.Components.Count,
                    prefabHistogram = snapshot.PrefabHistogram,
                    degreeHistogram = snapshot.DegreeHistogram,
                    danglingNodes = snapshot.DanglingNodes,
                    topologyConsistent = snapshot.TopologyConsistent,
                    warnings = snapshot.Warnings,
                },
                returned = new
                {
                    nodes = nodeJson.Count,
                    edges = edgeJson.Count,
                    edgesMatched = matchedEdges.Count,
                    truncated,
                },
                components = componentJson,
                nodes = nodeJson,
                edges = edgeJson,
                truncated,
                warnings = snapshot.Warnings,
                warningsSuppressed = snapshot.SuppressedWarnings,
                note = "read-only snapshot: components are derived from real Edge.m_Start/m_End and shared node entities, not from coordinates; "
                    + "summary always covers the whole snapshot while nodes/edges reflect filters, offset and limit. "
                    + "Entity.Version is the slot version, not a content revision.",
            });
        }

        // ---------------------------------------------------------------------------------------
        // GET /rail/snap/candidates
        // ---------------------------------------------------------------------------------------
        private BridgeResponse GetRailSnapCandidates(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse _))
            {
                return RailCityError();
            }

            // ---- query parameters ----
            float maxDistance = RailSnapDefaultMaxDistance;
            if (request.Query.ContainsKey("maxDistance"))
            {
                if (!request.Query.TryGetValue("maxDistance", out string rawMax)
                    || !float.TryParse(rawMax, NumberStyles.Float, CultureInfo.InvariantCulture, out float parsedMax)
                    || float.IsNaN(parsedMax) || float.IsInfinity(parsedMax))
                {
                    return RailBadRequest("maxDistance must be a finite number (metres)");
                }
                maxDistance = math.clamp(parsedMax, RailSnapMinMaxDistance, RailSnapMaxMaxDistance);
            }

            string distanceMode = "3d";
            if (request.Query.TryGetValue("distanceMode", out string rawMode) && !string.IsNullOrEmpty(rawMode))
            {
                distanceMode = rawMode.Trim().ToLowerInvariant();
                if (distanceMode != "3d" && distanceMode != "xz")
                {
                    return RailBadRequest("distanceMode must be '3d' or 'xz'");
                }
            }

            bool onlyDangling = false;
            if (request.Query.ContainsKey("onlyDangling"))
            {
                if (!request.TryGetBool("onlyDangling", out onlyDangling))
                {
                    return RailBadRequest("onlyDangling must be true or false");
                }
            }

            int limit = RailSnapDefaultLimit;
            if (request.Query.ContainsKey("limit"))
            {
                if (!request.TryGetInt("limit", out int rawLimit))
                {
                    return RailBadRequest("limit must be an integer");
                }
                limit = math.clamp(rawLimit, 1, RailSnapMaxLimit);
            }

            // ---- read-only snapshot (same builder as /rail/graph) ----
            RailSnapshot snapshot = BuildRailSnapshot(false);

            // Vertex set: real Node entities, not Temp/Deleted, with at least one placed rail edge.
            var vertices = new List<RailNodeInfo>();
            foreach (RailNodeInfo node in snapshot.Nodes)
            {
                if (node.HasTemp || node.HasDeleted) continue;
                if (node.RailDegree < 1) continue;
                vertices.Add(node);
            }

            long pairsScanned = 0;
            int danglingPairs = 0;
            var candidates = new List<RailCandidate>();
            for (int i = 0; i < vertices.Count; i++)
            {
                RailNodeInfo first = vertices[i];
                for (int j = i + 1; j < vertices.Count; j++)
                {
                    RailNodeInfo second = vertices[j];
                    // Different real ECS connected components only.
                    if (string.Equals(first.ComponentId, second.ComponentId, StringComparison.Ordinal))
                    {
                        continue;
                    }
                    // Canonical order per pair: (Entity.Index, Entity.Version) ascending.
                    RailNodeInfo a = first;
                    RailNodeInfo b = second;
                    if (RailEntityCompare(a.Entity, b.Entity) > 0)
                    {
                        a = second;
                        b = first;
                    }
                    pairsScanned++;

                    float3 gap = b.Position - a.Position;
                    float horizontal = math.length(gap.xz);
                    float distance = distanceMode == "xz" ? horizontal : math.distance(a.Position, b.Position);
                    if (float.IsNaN(distance) || float.IsInfinity(distance) || distance > maxDistance)
                    {
                        continue;
                    }
                    bool bothDangling = a.IsDangling && b.IsDangling;
                    if (bothDangling)
                    {
                        danglingPairs++;
                    }
                    if (onlyDangling && !bothDangling)
                    {
                        continue;
                    }
                    candidates.Add(new RailCandidate
                    {
                        A = a,
                        B = b,
                        Distance = distance,
                        HorizontalDistance = horizontal,
                        VerticalDelta = gap.y,
                        Gap = gap,
                        BothDangling = bothDangling,
                    });
                }
            }

            candidates.Sort((x, y) =>
            {
                int c = x.Distance.CompareTo(y.Distance);
                if (c != 0) return c;
                c = x.A.Entity.Index.CompareTo(y.A.Entity.Index);
                if (c != 0) return c;
                c = x.A.Entity.Version.CompareTo(y.A.Entity.Version);
                if (c != 0) return c;
                c = x.B.Entity.Index.CompareTo(y.B.Entity.Index);
                return c != 0 ? c : x.B.Entity.Version.CompareTo(y.B.Entity.Version);
            });

            int returned = Math.Min(limit, candidates.Count);
            bool truncated = candidates.Count > returned;
            var candidateJson = new List<object>(returned);
            for (int i = 0; i < returned; i++)
            {
                RailCandidate candidate = candidates[i];
                candidateJson.Add(new
                {
                    rank = i + 1,
                    distance = snapshot.F(candidate.Distance, "candidate " + RailEntityText(candidate.A.Entity) + "-" + RailEntityText(candidate.B.Entity) + ".distance"),
                    horizontalDistance = snapshot.F(candidate.HorizontalDistance, "candidate.horizontalDistance"),
                    verticalDelta = snapshot.F(candidate.VerticalDelta, "candidate.verticalDelta"),
                    sameComponent = false,
                    a = RailCandidateEndpointJson(candidate.A, snapshot),
                    b = RailCandidateEndpointJson(candidate.B, snapshot),
                    gap = snapshot.V(candidate.Gap, "candidate.gap"),
                    bothDangling = candidate.BothDangling,
                });
            }
            float? nearest = candidates.Count > 0 ? snapshot.F(candidates[0].Distance, "summary.nearestDistance") : null;

            return BridgeResponse.Json(new
            {
                ok = true,
                readOnly = true,
                game = new { frameIndex = snapshot.FrameIndex, paused = snapshot.Paused, cityName = snapshot.CityName },
                parameters = new
                {
                    maxDistance,
                    distanceMode,
                    onlyDangling,
                    limit,
                },
                summary = new
                {
                    railEdges = snapshot.Edges.Count,
                    railNodes = snapshot.Nodes.Count,
                    components = snapshot.Components.Count,
                    vertices = vertices.Count,
                    pairsScanned,
                    candidates = candidates.Count,
                    returned,
                    truncated,
                    nearestDistance = nearest,
                    danglingPairs,
                },
                candidates = candidateJson,
                warnings = snapshot.Warnings,
                warningsSuppressed = snapshot.SuppressedWarnings,
                note = RailSnapNote,
            });
        }
    }
}
