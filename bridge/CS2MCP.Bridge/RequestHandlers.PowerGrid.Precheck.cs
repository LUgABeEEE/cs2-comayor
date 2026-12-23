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
    /// t13 — read-only /power/line/precheck prototype (geometry + prefab-rule precheck only).
    ///
    /// Route: POST /power/line/precheck (JSON body or query; body wins). It is a non-mutating
    /// diagnostic like /build/road/connect?dryRun=true: HttpBridgeServer.IsMutatingPath explicitly
    /// returns false for it, and this handler never calls Apply, never queues a build tool, never
    /// activates a tool system, never creates Temp/CreationDefinition entities and never writes
    /// any ECS component. It only reads ECS/prefabs/terrain and does arithmetic.
    ///
    /// IMPORTANT — nativeValidated is ALWAYS false in this prototype:
    ///   The native ApplyMode.Clear/Temp validation path described in t12 §2.4/§2.6/§3
    ///   (BridgeRoadToolSystem Mode.Precheck + residue proof) is deliberately NOT implemented or
    ///   enabled here. nativePrecheckAvailable=false, nativePrecheckVerified=false,
    ///   nativePrecheck.ran=false, nativePrecheck.errors=[] and verdict.nativeBuildWouldPass=null.
    ///   predictedErrorTypes/conflicts/segments are EXPLAINABLE APPROXIMATIONS only. They are not
    ///   native ValidationHelpers.CheckOverlap/ValidateEdge results and must never be reported as
    ///   "the game would accept/reject". Even verdict.mayAttemptActualBuild=true only means this
    ///   geometry heuristic found no obvious blocker; the game still decides at apply time.
    ///
    /// What is real read-only data:
    ///   - prefab runtime fields (PowerLinePrefab/NetData/NetGeometryData/PlaceableNetData/
    ///     LocalConnectData) and live IsLocked;
    ///   - endpoints resolved with the exact existing bridge ResolveBuildEnd semantics for
    ///     coordinates (same NetEdgeQuery, same layer compatibility test, same snap clamp 0..50,
    ///     same terrain height sampling and e1/e2 clamp [-30,60] applied only to free ends), or
    ///     explicit existing Node entities (with version-mismatch detection via NetEdgeQuery);
    ///   - candidate Bezier built like ConnectRoad (straight, or quadratic-to-cubic through cx/cz
    ///     for non-StraightEdges prefabs, then NetUtils.AdjustPosition with the existing bridge
    ///     arguments; overhead Line prefabs with GeometryFlags.StraightEdges ignore cx/cz with a
    ///     warning because native forces straight edges);
    ///   - the existing PlacedRoadQuery / PlacedBuildingQuery for coarse, clearly-labelled
    ///     corridor proximity hints.
    ///
    /// What is approximate / not modeled (see response warnings/checks):
    ///   - equal-arc-length segmentation count mirrors the t12 CourseSplitSystem formula
    ///     N=ceil((planarLength-0.16)/spanCap) and equal slices are sampled from our candidate
    ///     Bezier; this is not native CutCourse/SampleCourseHeight/CalculateElevation output;
    ///   - main-curve slope is |d.y-a.y|/max(0.1,planarLength) versus maxSlope+0.0005; native also
    ///     checks node geometry slopes (2x threshold), terrain, water and per-section shapes;
    ///   - conflicts are planar center-distance / corridor-width hints against placed edges and
    ///     building lot centres; trees/props/water/zone/native CollisionMask/3D clearance and
    ///     exact OverlapExisting/NotEnoughClearance/InvalidShape decisions are NOT modeled;
    ///   - endpoint elevations of snapped nodes/segments and native height limits are reported as
    ///     read, not predicted final native elevations (H6 in t12 remains unverified);
    ///   - explicit startNode/endNode is a precheck convenience; existing /build/road/connect
    ///     only accepts coordinates and resolves nodes by snapping, so an explicit-node precheck
    ///     is advisory for a hypothetical snapped connection.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private const string kPowerPrecheckSchema = "cs2mcp/power-line-precheck-v1";
        private const bool kPowerPrecheckNativeAvailable = false;
        private const bool kPowerPrecheckNativeVerified = false;
        private const float kPowerPrecheckBridgeMinPlanarMeters = 4f;
        private const float kPowerPrecheckBridgeMaxPlanarMeters = 1500f;
        private const float kPowerPrecheckBridgeEClampMin = -30f;
        private const float kPowerPrecheckBridgeEClampMax = 60f;
        private const int kPowerPrecheckConflictLimit = 100;
        private const int kPowerPrecheckCurveSamples = 128;
        private const int kPowerPrecheckCorridorSamples = 24;
        private const int kPowerPrecheckOtherEdgeSamples = 8;

        private sealed class PowerPrecheckEndpoint
        {
            public string Kind;
            public Entity Entity = Entity.Null;
            public float? SplitT;
            public float3 Position;
            public float Elevation;
            public string ElevationSource;
            public bool RequestedEProvided;
            public float RequestedE;
            public float? ClampedE;
            public bool EApplied;
            public bool EClamped;
            public float? SnapDistanceUsed;
            public bool? LayerCompatible;
            public readonly List<string> Warnings = new List<string>();
        }

        private sealed class PowerPrecheckConflict
        {
            public string Kind;
            public Entity Entity;
            public string Prefab;
            public float ClearanceGapMeters;
            public float CenterlineDistanceMeters;
            public string SeverityHint;
        }

        private static bool PowerPrecheckFinite(float value)
        {
            return !float.IsNaN(value) && !float.IsInfinity(value);
        }

        private static bool PowerPrecheckFinite(float3 value)
        {
            return PowerPrecheckFinite(value.x) && PowerPrecheckFinite(value.y) && PowerPrecheckFinite(value.z);
        }

        private static bool PowerPrecheckFinite(Bezier4x3 value)
        {
            return PowerPrecheckFinite(value.a) && PowerPrecheckFinite(value.b) && PowerPrecheckFinite(value.c) && PowerPrecheckFinite(value.d);
        }

        /// <summary>
        /// t18 F1 / ConnectRoad parity: after NetUtils.AdjustPosition the bridge adds
        /// lerp(start.Elevation,end.Elevation,1/3) to b.y and lerp(...,2/3) to c.y, where
        /// Elevation for a free endpoint is clamp(e,-30,60) (the same value added to Position.y).
        /// a/d are overwritten with final start/end.Position afterwards by the caller.
        /// Pure helper so regression selftests can exercise the exact compiled formula.
        /// </summary>
        private static Bezier4x3 PowerPrecheckApplyEndpointElevation(Bezier4x3 adjusted, float startElevation, float endElevation)
        {
            Bezier4x3 result = adjusted;
            result.b.y += math.lerp(startElevation, endElevation, 1f / 3f);
            result.c.y += math.lerp(startElevation, endElevation, 2f / 3f);
            return result;
        }

        private BridgeResponse PowerPrecheckError(int status, string code, string message, object detail = null)
        {
            return RailError(status, code, message, detail, RailFrameIndexOrNull());
        }

        private bool PowerPrecheckReadFloat(BridgeRequest request, JObject body, string key, out bool present, out float value, out BridgeResponse error)
        {
            present = false;
            value = 0f;
            error = null;
            if (!RailMoveReadNumber(request, body, key, out present, out double raw, out string typeError))
            {
                error = PowerPrecheckError(400, "BAD_REQUEST", typeError);
                return false;
            }
            if (!present)
            {
                return true;
            }
            if (!RailMoveFinite(raw) || raw > float.MaxValue || raw < -float.MaxValue)
            {
                error = PowerPrecheckError(400, "BAD_REQUEST", key + " must be a finite number in float range");
                return false;
            }
            value = (float)raw;
            return true;
        }

        private object PowerPrecheckGameInfo(SimulationSystem sim, CityConfigurationSystem cityConfig)
        {
            return new
            {
                frameIndex = Convert.ToInt64(sim.frameIndex),
                paused = sim.selectedSpeed <= 0f,
                cityName = cityConfig.cityName,
            };
        }

        /// <summary>Current network node with the requested Index (any Version), or Entity.Null.</summary>
        private Entity PowerPrecheckFindNodeByIndex(int index)
        {
            using (NativeArray<Entity> edges = NetEdgeQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity edge in edges)
                {
                    if (!EntityManager.HasComponent<Edge>(edge))
                    {
                        continue;
                    }
                    Edge value = EntityManager.GetComponentData<Edge>(edge);
                    foreach (Entity candidate in new[] { value.m_Start, value.m_End })
                    {
                        if (candidate.Index == index && EntityManager.Exists(candidate) && EntityManager.HasComponent<Node>(candidate))
                        {
                            return candidate;
                        }
                    }
                }
            }
            return Entity.Null;
        }

        private PowerPrecheckEndpoint PowerPrecheckResolveExplicitNode(Entity requested, string label, float requestedE, bool eProvided, out BridgeResponse error)
        {
            error = null;
            if (!EntityManager.Exists(requested) || !EntityManager.HasComponent<Node>(requested))
            {
                Entity current = PowerPrecheckFindNodeByIndex(requested.Index);
                if (!current.Equals(Entity.Null) && current.Index == requested.Index && current.Version != requested.Version)
                {
                    error = PowerPrecheckError(409, "NODE_VERSION_MISMATCH",
                        label + " node " + RailEntityText(requested) + " no longer exists with that Entity.Version; current node at this index is " + RailEntityText(current),
                        new { endpoint = label, requested = RailEntityJson(requested), current = RailEntityJson(current), hint = "re-GET /rail/graph or /power/grid and use the current index:version" });
                    return null;
                }
                error = PowerPrecheckError(404, "NODE_NOT_FOUND",
                    label + " node " + RailEntityText(requested) + " does not exist or has no Game.Net.Node component",
                    new { endpoint = label, node = RailEntityJson(requested) });
                return null;
            }
            Node node = EntityManager.GetComponentData<Node>(requested);
            var ep = new PowerPrecheckEndpoint
            {
                Kind = "explicit-node",
                Entity = requested,
                Position = node.m_Position,
                RequestedEProvided = eProvided,
                RequestedE = eProvided ? requestedE : 0f,
                ElevationSource = "none",
            };
            if (!PowerPrecheckFinite(ep.Position))
            {
                error = PowerPrecheckError(422, "INVALID_NODE_POSITION", label + " node " + RailEntityText(requested) + " has non-finite position", new { endpoint = label, node = RailEntityJson(requested) });
                return null;
            }
            if (EntityManager.HasComponent<Elevation>(requested))
            {
                float2 e = EntityManager.GetComponentData<Elevation>(requested).m_Elevation;
                ep.Elevation = (e.x + e.y) * 0.5f;
                ep.ElevationSource = "node-Elevation";
            }
            if (eProvided)
            {
                ep.Warnings.Add("E_IGNORED_FOR_EXPLICIT_NODE_" + label.ToUpperInvariant() + ": e only applies to free coordinate endpoints (same as /build/road/connect); explicit node elevation is read from Node/Elevation");
            }
            return ep;
        }

        private PowerPrecheckEndpoint PowerPrecheckResolveCoord(float2 point, float snap, NetData netData, ref TerrainHeightData heightData, string label, float requestedE, bool eProvided, out BridgeResponse error)
        {
            error = null;
            BridgeRoadToolSystem.BuildEnd be = ResolveBuildEnd(point, snap, netData, ref heightData);
            var ep = new PowerPrecheckEndpoint
            {
                Entity = be.Entity,
                Position = be.Position,
                Elevation = be.Elevation,
                RequestedEProvided = eProvided,
                RequestedE = eProvided ? requestedE : 0f,
            };
            if (be.Entity.Equals(Entity.Null))
            {
                ep.Kind = "free";
                ep.ElevationSource = "terrain";
                float clamped = math.clamp(eProvided ? requestedE : 0f, kPowerPrecheckBridgeEClampMin, kPowerPrecheckBridgeEClampMax);
                ep.ClampedE = clamped;
                ep.EApplied = true;
                ep.EClamped = eProvided && clamped != requestedE;
                ep.Position.y += clamped;
                // t18 F1: mirror ConnectRoad exactly. For a free endpoint ConnectRoad sets
                // start/end.Elevation = clamp(e, -30, 60) AND adds that value to Position.y; the
                // same Elevation is then used for the b.y/c.y lerp after NetUtils.AdjustPosition.
                // Before this fix ep.Elevation stayed at ResolveBuildEnd's 0, so nonzero free-end
                // e raised a/d but left b/c near terrain, corrupting 3D length/rise/slope.
                ep.Elevation = clamped;
                if (ep.EClamped)
                {
                    ep.Warnings.Add("E_CLAMPED_BY_BRIDGE_" + label.ToUpperInvariant() + ": requested e=" + requestedE.ToString("0.###", CultureInfo.InvariantCulture)
                        + " clamped to " + clamped.ToString("0.###", CultureInfo.InvariantCulture) + " (bridge /build/road/connect clamps free-end e to [-30,60])");
                }
            }
            else if (EntityManager.HasComponent<Node>(be.Entity))
            {
                ep.Kind = "snap-node";
                ep.ElevationSource = EntityManager.HasComponent<Elevation>(be.Entity) ? "node-Elevation" : "none";
                ep.SnapDistanceUsed = math.distance(point, be.Position.xz);
                if (eProvided)
                {
                    ep.Warnings.Add("E_IGNORED_FOR_SNAPPED_NODE_" + label.ToUpperInvariant() + ": requested e=" + requestedE.ToString("0.###", CultureInfo.InvariantCulture) + " is ignored because the coordinate snapped to existing node " + RailEntityText(be.Entity) + " (same as /build/road/connect)");
                }
            }
            else if (EntityManager.HasComponent<Edge>(be.Entity))
            {
                ep.Kind = "snap-segment";
                ep.SplitT = be.Split;
                ep.ElevationSource = EntityManager.HasComponent<Elevation>(be.Entity) ? "curve-Elevation" : "none";
                ep.SnapDistanceUsed = math.distance(point, be.Position.xz);
                if (eProvided)
                {
                    ep.Warnings.Add("E_IGNORED_FOR_SNAPPED_SEGMENT_" + label.ToUpperInvariant() + ": requested e=" + requestedE.ToString("0.###", CultureInfo.InvariantCulture) + " is ignored because the coordinate snapped to existing segment " + RailEntityText(be.Entity) + " (same as /build/road/connect)");
                }
            }
            else
            {
                ep.Kind = "snap-unknown";
                ep.ElevationSource = "unknown";
                ep.SnapDistanceUsed = math.distance(point, be.Position.xz);
            }
            if (!PowerPrecheckFinite(ep.Position) || !PowerPrecheckFinite(ep.Elevation))
            {
                error = PowerPrecheckError(422, "ENDPOINT_NOT_FINITE", label + " resolved endpoint is non-finite (terrain/node data issue); cannot precheck", new { endpoint = label, kind = ep.Kind, entity = RailEntityJson(ep.Entity) });
                return null;
            }
            return ep;
        }

        /// <summary>Existing-layer compatibility for an explicit node (same bidirectional test as ResolveBuildEnd).</summary>
        private bool? PowerPrecheckExplicitNodeLayerCompatible(Entity node, NetData prefabNetData)
        {
            if (!EntityManager.HasBuffer<ConnectedEdge>(node))
            {
                return null;
            }
            DynamicBuffer<ConnectedEdge> buffer = EntityManager.GetBuffer<ConnectedEdge>(node, isReadOnly: true);
            bool sawEdge = false;
            bool compatible = false;
            for (int i = 0; i < buffer.Length; i++)
            {
                Entity edge = buffer[i].m_Edge;
                if (!EntityManager.Exists(edge) || !EntityManager.HasComponent<Edge>(edge) || !EntityManager.HasComponent<PrefabRef>(edge))
                {
                    continue;
                }
                if (EntityManager.HasComponent<Game.Tools.Temp>(edge) || EntityManager.HasComponent<Game.Common.Deleted>(edge) || EntityManager.HasComponent<Game.Common.Owner>(edge))
                {
                    continue;
                }
                Entity otherPrefab = EntityManager.GetComponentData<PrefabRef>(edge).m_Prefab;
                if (!EntityManager.HasComponent<NetData>(otherPrefab))
                {
                    continue;
                }
                NetData other = EntityManager.GetComponentData<NetData>(otherPrefab);
                sawEdge = true;
                if ((prefabNetData.m_ConnectLayers & other.m_RequiredLayers) != 0 || (other.m_ConnectLayers & prefabNetData.m_RequiredLayers) != 0)
                {
                    compatible = true;
                }
            }
            return sawEdge ? compatible : (bool?)null;
        }

        private List<string> PowerPrecheckUnlockedAlternatives(PrefabSystem prefabSystem)
        {
            var result = new SortedSet<string>(StringComparer.Ordinal);
            using (NativeArray<Entity> entities = NetPrefabQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity entity in entities)
                {
                    PrefabBase prefab;
                    try { prefab = prefabSystem.GetPrefab<PrefabBase>(entity); } catch { prefab = null; }
                    if (prefab == null || prefab.name == null || !kCensusPowerLinePrefabs.Contains(prefab.name) || IsLocked(entity))
                    {
                        continue;
                    }
                    result.Add(prefab.name);
                }
            }
            return result.ToList();
        }

        private static float PowerPrecheckSampleT(float[] cumulative, int samples, float target)
        {
            if (target <= 0f || cumulative[samples] <= 0f)
            {
                return 0f;
            }
            if (target >= cumulative[samples])
            {
                return 1f;
            }
            int lo = 0;
            int hi = samples;
            while (lo + 1 < hi)
            {
                int mid = (lo + hi) / 2;
                if (cumulative[mid] <= target) lo = mid;
                else hi = mid;
            }
            float span = cumulative[hi] - cumulative[lo];
            float frac = span > 1e-9f ? (target - cumulative[lo]) / span : 0f;
            return (lo + frac) / samples;
        }

        /// <summary>
        /// t12 CourseSplitSystem.TryAddCoursePhase2 span count approximation:
        /// N = ceil((planarLength - 0.16) / spanCap), clamped to at least 1. Pure helper for selftest.
        /// </summary>
        private static int PowerPrecheckSpanCount(float planarLength, float spanCap)
        {
            if (!(spanCap > 0f) || !PowerPrecheckFinite(planarLength))
            {
                return 1;
            }
            // Single-precision arithmetic like the native float formula: exact boundaries such as
            // 180.16 m with span 180 m stay at one span (float 180.16f - 0.16f == 180.0f).
            float raw = (planarLength - 0.16f) / spanCap;
            return Math.Max(1, (int)Math.Ceiling((double)raw));
        }

        private List<PowerPrecheckConflict> PowerPrecheckScanConflicts(Bezier4x3 candidate, float candidateHalfWidth, PrefabSystem prefabSystem, out int totalFound)
        {
            var conflicts = new List<PowerPrecheckConflict>();
            totalFound = 0;
            var candidatePoints = new float2[kPowerPrecheckCorridorSamples];
            float2 candMin = new float2(float.MaxValue, float.MaxValue);
            float2 candMax = new float2(float.MinValue, float.MinValue);
            for (int i = 0; i < kPowerPrecheckCorridorSamples; i++)
            {
                float t = i / (float)(kPowerPrecheckCorridorSamples - 1);
                float2 p = MathUtils.Position(candidate, t).xz;
                candidatePoints[i] = p;
                candMin = math.min(candMin, p);
                candMax = math.max(candMax, p);
            }
            Func<float2[], float2, float> minDistance = (points, b) =>
            {
                float best = float.MaxValue;
                for (int i = 0; i < points.Length; i++)
                {
                    best = math.min(best, math.distance(points[i], b));
                }
                return best;
            };

            // --- placed non-owned network edges (PlacedRoadQuery excludes Temp/Deleted/Owner) ---
            var prefabNameCache = new Dictionary<Entity, string>();
            var prefabWidthCache = new Dictionary<Entity, float>();
            using (NativeArray<Entity> edges = PlacedRoadQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity edge in edges)
                {
                    PrefabRef pr = EntityManager.GetComponentData<PrefabRef>(edge);
                    string otherName;
                    if (!prefabNameCache.TryGetValue(pr.m_Prefab, out otherName))
                    {
                        PrefabBase otherPrefab;
                        try { otherPrefab = prefabSystem.GetPrefab<PrefabBase>(pr.m_Prefab); } catch { otherPrefab = null; }
                        otherName = otherPrefab != null ? otherPrefab.name : "<unknown>";
                        prefabNameCache[pr.m_Prefab] = otherName;
                    }
                    float otherWidth;
                    if (!prefabWidthCache.TryGetValue(pr.m_Prefab, out otherWidth))
                    {
                        otherWidth = EntityManager.HasComponent<NetGeometryData>(pr.m_Prefab)
                            ? EntityManager.GetComponentData<NetGeometryData>(pr.m_Prefab).m_DefaultWidth
                            : 0f;
                        prefabWidthCache[pr.m_Prefab] = otherWidth;
                    }
                    float otherHalf = otherWidth > 0f ? otherWidth * 0.5f : 4f;
                    Bezier4x3 ob = EntityManager.GetComponentData<Curve>(edge).m_Bezier;
                    float2 omin = math.min(math.min(ob.a.xz, ob.b.xz), math.min(ob.c.xz, ob.d.xz));
                    float2 omax = math.max(math.max(ob.a.xz, ob.b.xz), math.max(ob.c.xz, ob.d.xz));
                    float pad = candidateHalfWidth + otherHalf + 2f;
                    if (omax.x < candMin.x - pad || omin.x > candMax.x + pad || omax.y < candMin.y - pad || omin.y > candMax.y + pad)
                    {
                        continue;
                    }
                    var otherPoints = new float2[kPowerPrecheckOtherEdgeSamples];
                    for (int j = 0; j < kPowerPrecheckOtherEdgeSamples; j++)
                    {
                        otherPoints[j] = MathUtils.Position(ob, j / (float)(kPowerPrecheckOtherEdgeSamples - 1)).xz;
                    }
                    float minDist = float.MaxValue;
                    for (int i = 0; i < candidatePoints.Length; i++)
                    {
                        minDist = Math.Min(minDist, minDistance(otherPoints, candidatePoints[i]));
                    }
                    float gap = minDist - candidateHalfWidth - otherHalf;
                    if (gap > 2f)
                    {
                        continue;
                    }
                    totalFound++;
                    conflicts.Add(new PowerPrecheckConflict
                    {
                        Kind = "existing-edge",
                        Entity = edge,
                        Prefab = otherName,
                        ClearanceGapMeters = gap,
                        CenterlineDistanceMeters = minDist,
                        SeverityHint = gap <= 0f ? "possible-overlap" : "near-corridor",
                    });
                }
            }

            // --- placed buildings: very coarse lot-radius vs corridor distance hint ---
            var buildingRadiusCache = new Dictionary<Entity, float>();
            using (NativeArray<Entity> buildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity building in buildings)
                {
                    PrefabRef pr = EntityManager.GetComponentData<PrefabRef>(building);
                    float radius;
                    if (!buildingRadiusCache.TryGetValue(pr.m_Prefab, out radius))
                    {
                        radius = 4f;
                        if (EntityManager.HasComponent<BuildingData>(pr.m_Prefab))
                        {
                            int2 lot = EntityManager.GetComponentData<BuildingData>(pr.m_Prefab).m_LotSize;
                            float w = lot.x * 8f;
                            float d = lot.y * 8f;
                            radius = 0.5f * math.max(w, d);
                        }
                        buildingRadiusCache[pr.m_Prefab] = radius;
                    }
                    float3 bp = EntityManager.GetComponentData<Transform>(building).m_Position;
                    float2 p2 = new float2(bp.x, bp.z);
                    float pad2 = candidateHalfWidth + radius + 2f;
                    if (p2.x < candMin.x - pad2 || p2.x > candMax.x + pad2 || p2.y < candMin.y - pad2 || p2.y > candMax.y + pad2)
                    {
                        continue;
                    }
                    float minDist = minDistance(candidatePoints, p2);
                    float gap = minDist - candidateHalfWidth - radius;
                    if (gap > 2f)
                    {
                        continue;
                    }
                    string name = prefabNameCache.ContainsKey(pr.m_Prefab) ? prefabNameCache[pr.m_Prefab] : null;
                    if (name == null)
                    {
                        PrefabBase bpPrefab;
                        try { bpPrefab = prefabSystem.GetPrefab<PrefabBase>(pr.m_Prefab); } catch { bpPrefab = null; }
                        name = bpPrefab != null ? bpPrefab.name : "<unknown>";
                        prefabNameCache[pr.m_Prefab] = name;
                    }
                    totalFound++;
                    conflicts.Add(new PowerPrecheckConflict
                    {
                        Kind = "building",
                        Entity = building,
                        Prefab = name,
                        ClearanceGapMeters = gap,
                        CenterlineDistanceMeters = minDist,
                        SeverityHint = gap <= 0f ? "possible-overlap" : "near-corridor",
                    });
                }
            }

            conflicts.Sort((a, b) =>
            {
                int sa = a.SeverityHint == "possible-overlap" ? 0 : 1;
                int sb = b.SeverityHint == "possible-overlap" ? 0 : 1;
                if (sa != sb) return sa.CompareTo(sb);
                int c = a.ClearanceGapMeters.CompareTo(b.ClearanceGapMeters);
                if (c != 0) return c;
                return RailEntityCompare(a.Entity, b.Entity);
            });
            if (conflicts.Count > kPowerPrecheckConflictLimit)
            {
                conflicts.RemoveRange(kPowerPrecheckConflictLimit, conflicts.Count - kPowerPrecheckConflictLimit);
            }
            return conflicts;
        }

        // ---------------------------------------------------------------------------------------
        // POST /power/line/precheck — geometry/rule prototype, STRICTLY read-only
        // ---------------------------------------------------------------------------------------
        private BridgeResponse PowerLinePrecheck(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.OrdinalIgnoreCase))
            {
                return PowerPrecheckError(405, "METHOD_NOT_ALLOWED", "/power/line/precheck is a read-only precheck invoked with POST (query or JSON body); use POST, e.g. POST /power/line/precheck?prefab=...&x1=..&z1=..&x2=..&z2=..");
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            JObject body = RailMoveParseJsonBody(request, out BridgeResponse bodyError);
            if (bodyError != null)
            {
                return bodyError;
            }
            var warnings = new List<string>();

            // ---- prefab name ----
            if (!RailMoveReadString(request, body, "prefab", out string rawPrefab, out string strError))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", strError);
            }
            if (string.IsNullOrWhiteSpace(rawPrefab))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", "provide ?prefab=<High-voltage Line|High-voltage Ground Cable|Low-voltage Line|Low-voltage Ground Cable>");
            }
            string prefabInput = rawPrefab.Trim();

            // ---- numeric / bool / string params (body wins over query) ----
            var keys = new[] { "x1", "z1", "x2", "z2", "e1", "e2", "cx", "cz", "snap" };
            var vals = new float[keys.Length];
            var present = new bool[keys.Length];
            for (int i = 0; i < keys.Length; i++)
            {
                if (!PowerPrecheckReadFloat(request, body, keys[i], out present[i], out vals[i], out BridgeResponse paramError))
                {
                    return paramError;
                }
            }
            float x1 = vals[0], z1 = vals[1], x2 = vals[2], z2 = vals[3];
            bool hasX1 = present[0], hasZ1 = present[1], hasX2 = present[2], hasZ2 = present[3];
            bool hasE1 = present[4], hasE2 = present[5];
            float requestedE1 = hasE1 ? vals[4] : 0f;
            float requestedE2 = hasE2 ? vals[5] : 0f;
            bool hasCx = present[6], hasCz = present[7];
            float cx = vals[6], cz = vals[7];
            float snap = present[8] ? math.clamp(vals[8], 0f, 50f) : 8f;
            if (hasCx != hasCz)
            {
                return PowerPrecheckError(400, "BAD_REQUEST", "provide cx and cz together (both are required for a curved candidate)");
            }
            if (!RailMoveReadBool(request, body, "native", true, out bool nativeRequested, out string boolError))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", boolError);
            }
            if (!RailMoveReadString(request, body, "detail", out string detailRaw, out strError))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", strError);
            }
            string detail = string.IsNullOrWhiteSpace(detailRaw) ? "full" : detailRaw.Trim().ToLowerInvariant();
            if (detail != "full" && detail != "summary")
            {
                return PowerPrecheckError(400, "BAD_REQUEST", "detail must be full or summary");
            }
            bool fullDetail = detail == "full";

            // ---- optional explicit node refs ----
            if (!RailMoveReadString(request, body, "startNode", out string startNodeRaw, out strError))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", strError);
            }
            if (!RailMoveReadString(request, body, "endNode", out string endNodeRaw, out strError))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", strError);
            }
            Entity? startNodeRequested = null;
            Entity? endNodeRequested = null;
            if (!string.IsNullOrWhiteSpace(startNodeRaw))
            {
                if (!TryParseEntityRef(startNodeRaw, out Entity parsedStart)) return PowerPrecheckError(400, "BAD_REQUEST", "startNode must be 'index:version'");
                startNodeRequested = parsedStart;
            }
            if (!string.IsNullOrWhiteSpace(endNodeRaw))
            {
                if (!TryParseEntityRef(endNodeRaw, out Entity parsedEnd)) return PowerPrecheckError(400, "BAD_REQUEST", "endNode must be 'index:version'");
                endNodeRequested = parsedEnd;
            }
            // Coordinate requirement: each end needs either an explicit node or both coords.
            if (!startNodeRequested.HasValue && !(hasX1 && hasZ1))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", "start endpoint needs startNode=index:version or both x1,z1 world coordinates");
            }
            if (!endNodeRequested.HasValue && !(hasX2 && hasZ2))
            {
                return PowerPrecheckError(400, "BAD_REQUEST", "end endpoint needs endNode=index:version or both x2,z2 world coordinates");
            }
            if (startNodeRequested.HasValue && (hasX1 || hasZ1))
            {
                warnings.Add("START_COORDS_IGNORED_EXPLICIT_NODE: x1/z1 were ignored because startNode was supplied");
            }
            if (endNodeRequested.HasValue && (hasX2 || hasZ2))
            {
                warnings.Add("END_COORDS_IGNORED_EXPLICIT_NODE: x2/z2 were ignored because endNode was supplied");
            }

            // ---- prefab lookup + allowlist + lock ----
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            Entity prefabEntity;
            PrefabBase prefab;
            bool foundPrefab = TryFindPrefabByName(NetPrefabQuery, prefabInput, out prefabEntity, out prefab);
            if (!foundPrefab || prefab == null || prefab.name == null)
            {
                return PowerPrecheckError(422, "UNSUPPORTED_PREFAB",
                    "unknown or unsupported prefab '" + prefabInput + "'; only the four buildable PowerLinePrefab names are accepted (exact, case-sensitive)",
                    new { prefab = prefabInput, reason = "unknown_prefab", allowlist = kCensusPowerLinePrefabs.OrderBy(x => x, StringComparer.Ordinal).ToList() });
            }
            string prefabReason = null;
            if (prefab.name.IndexOf("Marker", StringComparison.OrdinalIgnoreCase) >= 0) prefabReason = "marker";
            else if (!string.Equals(prefab.GetType().Name, "PowerLinePrefab", StringComparison.Ordinal)) prefabReason = "not_power_line_prefab";
            else if (!string.Equals(prefab.name, prefabInput, StringComparison.Ordinal) || !kCensusPowerLinePrefabs.Contains(prefab.name)) prefabReason = "not_in_allowlist";
            if (prefabReason != null)
            {
                return PowerPrecheckError(422, "UNSUPPORTED_PREFAB",
                    "prefab '" + prefab.name + "' (" + prefab.GetType().Name + ") is not one of the four buildable power-line prefabs (" + prefabReason + ")",
                    new
                    {
                        prefab = prefab.name,
                        typeName = prefab.GetType().Name,
                        reason = prefabReason,
                        allowlist = kCensusPowerLinePrefabs.OrderBy(x => x, StringComparer.Ordinal).ToList(),
                        note = "names are exact and case-sensitive; markers and other networks are never accepted",
                    });
            }
            if (IsLocked(prefabEntity))
            {
                return PowerPrecheckError(409, "PREFAB_LOCKED",
                    "prefab '" + prefab.name + "' is locked at this milestone; it cannot be used (do not force); nothing was written",
                    new { prefab = prefab.name, locked = true, unlockedAlternatives = PowerPrecheckUnlockedAlternatives(prefabSystem), hint = "progress milestone in game; do not force" });
            }
            if (!EntityManager.HasComponent<NetData>(prefabEntity) || !EntityManager.HasComponent<NetGeometryData>(prefabEntity))
            {
                return PowerPrecheckError(422, "UNSUPPORTED_PREFAB", "prefab '" + prefab.name + "' lacks NetData/NetGeometryData runtime components", new { prefab = prefab.name, reason = "missing_net_components" });
            }
            // Geometry-only prototype does not use tools, but mirror the spec's single-operation guard.
            var busy = new List<string>();
            if (World.GetOrCreateSystemManaged<BridgeToolSystem>().IsBusy) busy.Add("BridgeToolSystem");
            if (World.GetOrCreateSystemManaged<BridgeRoadToolSystem>().IsBusy) busy.Add("BridgeRoadToolSystem");
            if (World.GetOrCreateSystemManaged<BridgeTransitToolSystem>().IsBusy) busy.Add("BridgeTransitToolSystem");
            if (World.GetOrCreateSystemManaged<BridgeAreaToolSystem>().IsBusy) busy.Add("BridgeAreaToolSystem");
            if (busy.Count > 0)
            {
                return PowerPrecheckError(409, "TOOL_BUSY", "another bridge tool operation is in progress; precheck does not queue and nothing was written", new { busy });
            }

            NetData netData = EntityManager.GetComponentData<NetData>(prefabEntity);
            NetGeometryData geom = EntityManager.GetComponentData<NetGeometryData>(prefabEntity);
            bool hasPlaceable = EntityManager.HasComponent<PlaceableNetData>(prefabEntity);
            PlaceableNetData placeable = hasPlaceable ? EntityManager.GetComponentData<PlaceableNetData>(prefabEntity) : default;
            bool hasLocalConnect = EntityManager.HasComponent<LocalConnectData>(prefabEntity);
            LocalConnectData localConnect = hasLocalConnect ? EntityManager.GetComponentData<LocalConnectData>(prefabEntity) : default;
            PowerLinePrefab plPrefab = prefab as PowerLinePrefab;
            bool straightEdges = (geom.m_Flags & GeometryFlags.StraightEdges) != 0;
            bool underground = hasPlaceable && !placeable.m_UndergroundPrefab.Equals(Entity.Null);
            float spanCap = geom.m_EdgeLengthRange.max > 0f ? geom.m_EdgeLengthRange.max : geom.m_ElevatedLength;
            float maxSlope = geom.m_MaxSlopeSteepness;
            float mainSlopeThreshold = maxSlope + 0.0005f;

            // ---- resolve endpoints ----
            TerrainSystem terrain = World.GetOrCreateSystemManaged<TerrainSystem>();
            TerrainHeightData heightData = terrain.GetHeightData();
            PowerPrecheckEndpoint start;
            PowerPrecheckEndpoint end;
            if (startNodeRequested.HasValue)
            {
                start = PowerPrecheckResolveExplicitNode(startNodeRequested.Value, "start", requestedE1, hasE1, out BridgeResponse startNodeError);
                if (startNodeError != null) return startNodeError;
                start.LayerCompatible = PowerPrecheckExplicitNodeLayerCompatible(startNodeRequested.Value, netData);
                if (start.LayerCompatible == false)
                {
                    return PowerPrecheckError(422, "ENDPOINT_LAYER_INCOMPATIBLE",
                        "startNode " + RailEntityText(startNodeRequested.Value) + " has no incident placed edge compatible with prefab layer '" + netData.m_RequiredLayers + "' (connectLayers=" + netData.m_ConnectLayers + ")",
                        new { endpoint = "start", node = RailEntityJson(startNodeRequested.Value), prefab = prefab.name, prefabRequiredLayers = netData.m_RequiredLayers.ToString(), prefabConnectLayers = netData.m_ConnectLayers.ToString(), method = "bridge bidirectional ConnectLayers/RequiredLayers test" });
                }
                if (start.LayerCompatible == null)
                {
                    warnings.Add("EXPLICIT_NODE_LAYER_UNKNOWN_START: startNode has no placed incident edges; layer compatibility cannot be inferred (native rules not modeled)");
                }
            }
            else
            {
                start = PowerPrecheckResolveCoord(new float2(x1, z1), snap, netData, ref heightData, "start", requestedE1, hasE1, out BridgeResponse startCoordError);
                if (startCoordError != null) return startCoordError;
            }
            if (start.ElevationSource == "none" && start.Kind == "snap-node")
            {
                start.ElevationSource = "node-Elevation-missing";
            }
            if (start.ElevationSource == "none" && start.Kind == "snap-segment")
            {
                start.ElevationSource = "curve-Elevation-missing";
            }
            if (endNodeRequested.HasValue)
            {
                end = PowerPrecheckResolveExplicitNode(endNodeRequested.Value, "end", requestedE2, hasE2, out BridgeResponse endNodeError);
                if (endNodeError != null) return endNodeError;
                end.LayerCompatible = PowerPrecheckExplicitNodeLayerCompatible(endNodeRequested.Value, netData);
                if (end.LayerCompatible == false)
                {
                    return PowerPrecheckError(422, "ENDPOINT_LAYER_INCOMPATIBLE",
                        "endNode " + RailEntityText(endNodeRequested.Value) + " has no incident placed edge compatible with prefab layer '" + netData.m_RequiredLayers + "' (connectLayers=" + netData.m_ConnectLayers + ")",
                        new { endpoint = "end", node = RailEntityJson(endNodeRequested.Value), prefab = prefab.name, prefabRequiredLayers = netData.m_RequiredLayers.ToString(), prefabConnectLayers = netData.m_ConnectLayers.ToString(), method = "bridge bidirectional ConnectLayers/RequiredLayers test" });
                }
                if (end.LayerCompatible == null)
                {
                    warnings.Add("EXPLICIT_NODE_LAYER_UNKNOWN_END: endNode has no placed incident edges; layer compatibility cannot be inferred (native rules not modeled)");
                }
            }
            else
            {
                end = PowerPrecheckResolveCoord(new float2(x2, z2), snap, netData, ref heightData, "end", requestedE2, hasE2, out BridgeResponse endCoordError);
                if (endCoordError != null) return endCoordError;
            }
            foreach (string w in start.Warnings) warnings.Add(w);
            foreach (string w in end.Warnings) warnings.Add(w);

            // ---- endpoint elevation range for free endpoints (hard, deterministic bridge/prefab rule) ----
            if (hasPlaceable)
            {
                Bounds1 range = placeable.m_ElevationRange;
                foreach (var pair in new[] { new KeyValuePair<string, PowerPrecheckEndpoint>("start", start), new KeyValuePair<string, PowerPrecheckEndpoint>("end", end) })
                {
                    PowerPrecheckEndpoint ep = pair.Value;
                    if (ep.Kind == "free" && ep.EApplied && ep.ClampedE.HasValue)
                    {
                        float ce = ep.ClampedE.Value;
                        if (ce < range.min || ce > range.max)
                        {
                            return PowerPrecheckError(422, "ENDPOINT_ELEVATION_OUT_OF_PREFAB_RANGE",
                                pair.Key + " free-end elevation e=" + ce.ToString("0.###", CultureInfo.InvariantCulture) + " (after bridge clamp [-30,60]) is outside prefab '" + prefab.name + "' PlaceableNetData.m_ElevationRange [" + range.min.ToString("0.###", CultureInfo.InvariantCulture) + "," + range.max.ToString("0.###", CultureInfo.InvariantCulture) + "]; nothing was written",
                                new { endpoint = pair.Key, prefab = prefab.name, requestedE = ep.RequestedE, clampedE = ce, eProvided = ep.RequestedEProvided, elevationRange = new { min = range.min, max = range.max }, bridgeEClamp = new[] { kPowerPrecheckBridgeEClampMin, kPowerPrecheckBridgeEClampMax }, note = "free-end e defaults to 0 when omitted; Ground Cable prefabs require a negative e within their range" });
                        }
                    }
                }
            }
            else
            {
                warnings.Add("NO_PLACEABLE_NET_DATA: prefab has no PlaceableNetData.m_ElevationRange; endpoint elevation range check skipped");
            }
            if (hasPlaceable && placeable.m_ElevationRange.min < kPowerPrecheckBridgeEClampMin)
            {
                warnings.Add("BRIDGE_ELEVATION_CLAMP_LIMITS_PREFAB_RANGE: prefab elevationRange.min=" + placeable.m_ElevationRange.min.ToString("0.###", CultureInfo.InvariantCulture)
                    + " is below the bridge free-end e clamp -30; depths below -30 are unreachable via /build/road/connect e (t12 H6)");
            }

            // ---- same resolved target / bridge length limits ----
            if (!start.Entity.Equals(Entity.Null) && start.Entity.Equals(end.Entity))
            {
                return PowerPrecheckError(422, "SAME_ENDPOINT",
                    "start and end resolve to the same existing " + (EntityManager.HasComponent<Node>(start.Entity) ? "node" : "segment/entity") + " " + RailEntityText(start.Entity) + "; /build/road/connect rejects this",
                    new { entity = RailEntityJson(start.Entity), startKind = start.Kind, endKind = end.Kind, startSplitT = start.SplitT, endSplitT = end.SplitT });
            }
            float requestedPlanar = math.distance(start.Position.xz, end.Position.xz);
            if (requestedPlanar < kPowerPrecheckBridgeMinPlanarMeters)
            {
                return PowerPrecheckError(422, "LENGTH_TOO_SHORT",
                    "planar endpoint distance " + requestedPlanar.ToString("0.###", CultureInfo.InvariantCulture) + " m is below the bridge /build/road/connect minimum of 4 m",
                    new { requestedPlanarMeters = requestedPlanar, minMeters = kPowerPrecheckBridgeMinPlanarMeters });
            }
            if (requestedPlanar > kPowerPrecheckBridgeMaxPlanarMeters)
            {
                return PowerPrecheckError(422, "LENGTH_TOO_LONG",
                    "planar endpoint distance " + requestedPlanar.ToString("0.###", CultureInfo.InvariantCulture) + " m exceeds the bridge /build/road/connect one-shot maximum of 1500 m; split the route into multiple requests",
                    new { requestedPlanarMeters = requestedPlanar, maxMeters = kPowerPrecheckBridgeMaxPlanarMeters, note = "this is the bridge endpoint-distance limit, not native LongDistance; native can auto-split within 1500 m" });
            }

            // ---- candidate Bezier (mirror ConnectRoad's dry-run candidate, with StraightEdges forcing straight) ----
            Bezier4x3 bezier;
            string curveMode;
            if (straightEdges)
            {
                if (hasCx)
                {
                    warnings.Add("CURVED_REQUEST_IGNORED_FOR_STRAIGHT_EDGES: prefab '" + prefab.name + "' has GeometryFlags.StraightEdges; cx/cz were ignored and the candidate is straight (native forces straight edges for overhead Line prefabs)");
                }
                bezier = NetUtils.StraightCurve(start.Position, end.Position);
                curveMode = "native-straight-edges-forced";
            }
            else if (hasCx)
            {
                float3 a = start.Position;
                float3 d = end.Position;
                float3 m = new float3(cx, math.lerp(a.y, d.y, 0.5f), cz);
                bezier = new Bezier4x3(a, a + (m - a) * (2f / 3f), d + (m - d) * (2f / 3f), d);
                curveMode = "quadratic-to-cubic-bezier";
            }
            else
            {
                bezier = NetUtils.StraightCurve(start.Position, end.Position);
                curveMode = "straight";
            }
            Curve raw = new Curve { m_Bezier = bezier, m_Length = MathUtils.Length(bezier) };
            bezier = NetUtils.AdjustPosition(raw, start.Entity != Entity.Null, false, end.Entity != Entity.Null, ref heightData).m_Bezier;
            bezier = PowerPrecheckApplyEndpointElevation(bezier, start.Elevation, end.Elevation);
            bezier.a = start.Position;
            bezier.d = end.Position;
            if (!PowerPrecheckFinite(bezier))
            {
                return PowerPrecheckError(422, "ENDPOINT_NOT_FINITE", "candidate Bezier is non-finite after terrain adjustment; cannot precheck", new { endpointStartY = start.Position.y, endpointEndY = end.Position.y });
            }

            // ---- sampling: lengths + equal-arc-length segmentation plan ----
            int S = kPowerPrecheckCurveSamples;
            var pts = new float3[S + 1];
            var cum = new float[S + 1];
            pts[0] = MathUtils.Position(bezier, 0f);
            cum[0] = 0f;
            double total3d = 0.0;
            for (int i = 1; i <= S; i++)
            {
                pts[i] = MathUtils.Position(bezier, i / (float)S);
                cum[i] = cum[i - 1] + math.distance(pts[i - 1].xz, pts[i].xz);
                total3d += math.distance(pts[i - 1], pts[i]);
            }
            float curvePlanar = cum[S];
            float curve3d = (float)total3d;
            float rise = bezier.d.y - bezier.a.y;
            float mainSlopeRatio = Math.Abs(rise) / math.max(0.1f, curvePlanar);
            bool mainSlopeOk = mainSlopeRatio <= mainSlopeThreshold + 1e-6f;

            float rawCount = spanCap > 0f ? (curvePlanar - 0.16f) / spanCap : 1f;
            int spanCount = PowerPrecheckSpanCount(curvePlanar, spanCap);
            if (spanCap <= 0f)
            {
                warnings.Add("SPAN_CAP_UNKNOWN: NetGeometryData.m_EdgeLengthRange.max and m_ElevatedLength are not positive; segmentation assumes a single span");
            }
            float longThreshold = spanCap * 1.1f;
            var segmentsFull = new List<object>(spanCount);
            float segmentsPlanarSum = 0f;
            bool allWithinSpan = true;
            bool allWithinLongTolerance = true;
            float maxSegmentSlope = 0f;
            for (int i = 0; i < spanCount; i++)
            {
                float target0 = curvePlanar * i / spanCount;
                float target1 = curvePlanar * (i + 1) / spanCount;
                float t0 = i == 0 ? 0f : PowerPrecheckSampleT(cum, S, target0);
                float t1 = i == spanCount - 1 ? 1f : PowerPrecheckSampleT(cum, S, target1);
                float3 p0 = MathUtils.Position(bezier, t0);
                float3 p1 = MathUtils.Position(bezier, t1);
                float planarLen = target1 - target0;
                float segRise = p1.y - p0.y;
                float segSlope = Math.Abs(segRise) / math.max(0.1f, planarLen);
                maxSegmentSlope = Math.Max(maxSegmentSlope, segSlope);
                bool withinSpan = planarLen <= spanCap + 1e-3f;
                bool withinLong = planarLen <= longThreshold + 1e-3f;
                allWithinSpan &= withinSpan;
                allWithinLongTolerance &= withinLong;
                segmentsPlanarSum += planarLen;
                segmentsFull.Add(new
                {
                    index = i + 1,
                    t0,
                    t1,
                    arcLengthMeters = planarLen,
                    planarLengthMeters = planarLen,
                    chord3dMeters = math.distance(p0, p1),
                    riseMeters = segRise,
                    slopeRatio = segSlope,
                    slopePercent = segSlope * 100f,
                    startPoint = new { x = p0.x, y = p0.y, z = p0.z },
                    endPoint = new { x = p1.x, y = p1.y, z = p1.z },
                    withinSingleSpan = withinSpan,
                    withinLongDistanceTolerance = withinLong,
                    confidence = "approx-derived-from-t12-formula; NOT native CutCourse output",
                });
            }

            // ---- coarse conflict hints (planar corridor/bbox approximation only) ----
            float prefabWidth = geom.m_DefaultWidth;
            float halfWidth = prefabWidth > 0f ? prefabWidth * 0.5f : 1f;
            int conflictsTotal;
            List<PowerPrecheckConflict> conflictObjects = PowerPrecheckScanConflicts(bezier, halfWidth, prefabSystem, out conflictsTotal);
            int overlapHints = conflictObjects.Count(c => c.SeverityHint == "possible-overlap");
            int nearCorridorHints = conflictObjects.Count - overlapHints;

            // ---- predicted error enums (approximate hints only; never nativePrecheck.errors) ----
            var predicted = new List<object>();
            var blockingTypes = new List<string>();
            if (overlapHints > 0)
            {
                blockingTypes.Add("OverlapExisting");
                predicted.Add(new
                {
                    type = "OverlapExisting",
                    confidence = "approx",
                    reason = overlapHints + " near-corridor candidate(s) with non-positive planar clearance gap against placed existing edge(s)/building lot radius; native CheckOverlap/clearance may differ (not called)",
                });
            }
            if (!allWithinSpan || !allWithinLongTolerance)
            {
                if (!blockingTypes.Contains("LongDistance")) blockingTypes.Add("LongDistance");
                predicted.Add(new
                {
                    type = "LongDistance",
                    confidence = "approx",
                    reason = "at least one planned segment exceeds spanCap=" + spanCap.ToString("0.###", CultureInfo.InvariantCulture) + " m or long-distance tolerance " + longThreshold.ToString("0.###", CultureInfo.InvariantCulture) + " m; native CutCourse may split differently",
                });
            }
            if (!mainSlopeOk)
            {
                if (!blockingTypes.Contains("SteepSlope")) blockingTypes.Add("SteepSlope");
                predicted.Add(new
                {
                    type = "SteepSlope",
                    confidence = "approx",
                    reason = "main-curve slope ratio " + mainSlopeRatio.ToString("0.######", CultureInfo.InvariantCulture) + " exceeds maxSlope+0.0005=" + mainSlopeThreshold.ToString("0.######", CultureInfo.InvariantCulture) + " (approx only; native also checks node geometry slopes at 2x threshold and terrain)",
                });
            }
            if (hasPlaceable)
            {
                Bounds1 range = placeable.m_ElevationRange;
                foreach (var pair in new[] { new KeyValuePair<string, PowerPrecheckEndpoint>("start", start), new KeyValuePair<string, PowerPrecheckEndpoint>("end", end) })
                {
                    if (pair.Value.Kind != "free" && pair.Value.ElevationSource != "terrain")
                    {
                        float ev = pair.Value.Elevation;
                        if (ev < range.min || ev > range.max)
                        {
                            warnings.Add("ENDPOINT_ELEVATION_OUTSIDE_PREFAB_RANGE_APPROX_" + pair.Key.ToUpperInvariant() + ": read elevation " + ev.ToString("0.###", CultureInfo.InvariantCulture)
                                + " is outside prefab elevationRange [" + range.min.ToString("0.###", CultureInfo.InvariantCulture) + "," + range.max.ToString("0.###", CultureInfo.InvariantCulture)
                                + "]; native CalculateElevation/LimitElevation result not modeled");
                        }
                    }
                }
            }

            // ---- checks[] ----
            var checks = new List<object>();
            Action<string, string, bool, string> addCheck = (id, result, approx, evidence) => checks.Add(new { id, result, approx, evidence });
            addCheck("prefab_supported", "pass", false, "exact 4-name allowlist + runtime type PowerLinePrefab (live read)");
            addCheck("prefab_unlocked", "pass", false, "live IsLocked=false");
            addCheck("bridge_tools_idle", "pass", false, "no bridge tool busy at request start");
            addCheck("length_bridge_limits_4_1500", "pass", false, "requested planar " + requestedPlanar.ToString("0.###", CultureInfo.InvariantCulture) + " m within [4,1500] m bridge /build/road/connect limits");
            addCheck("native_span_split_plan", allWithinSpan && allWithinLongTolerance ? "pass" : "warn", true, "N=ceil((planarLength-0.16)/spanCap)=" + spanCount + " with spanCap=" + spanCap.ToString("0.###", CultureInfo.InvariantCulture) + " m; approximate formula/slices, not native CutCourse");
            addCheck("main_slope_approx", mainSlopeOk ? "pass" : "warn", true, "main slope ratio " + mainSlopeRatio.ToString("0.######", CultureInfo.InvariantCulture) + " vs maxSlope+0.0005=" + mainSlopeThreshold.ToString("0.######", CultureInfo.InvariantCulture) + "; native also checks start/end node geometry slopes (2x) and terrain");
            addCheck("endpoint_elevation_range_approx", "pass", true, hasPlaceable ? "free-end clamped e checked against prefab elevationRange; snapped/node elevations only read/reported (native CalculateElevation/LimitElevation may adjust)" : "prefab has no PlaceableNetData; elevation range check skipped");
            addCheck("collision_print_approx", overlapHints > 0 ? "possible" : (nearCorridorHints > 0 ? "near-corridor" : "none"), true, "coarse planar corridor/bbox heuristic vs placed non-owned edges and building lot centres; NOT native CheckOverlap/CollisionMask/3D clearance; trees/props/water not scanned");
            addCheck("native_validation", "not-run", true, "native ApplyMode.Clear/Temp validation not implemented/enabled; nativeValidated=false; predictedErrorTypes are approximate hints only");

            // ---- nativePrecheck block (always not run) ----
            string nativeReason = nativeRequested ? "native-geometry-gate-disabled-not-implemented" : "native-disabled-by-request";
            if (nativeRequested)
            {
                warnings.Add("NATIVE_PRECHECK_NOT_RUN: native ApplyMode.Clear/Temp validation is not implemented or enabled in this geometry-only prototype; nativeValidated=false and predictedErrorTypes/conflicts are approximate, not game validation results");
            }

            // ---- game info ----
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            CityConfigurationSystem cityConfig = World.GetOrCreateSystemManaged<CityConfigurationSystem>();

            // ---- endpoint JSON ----
            Func<string, PowerPrecheckEndpoint, object> endpointJson = (label, ep) => new
            {
                resolvedKind = ep.Kind,
                entity = ep.Entity.Equals(Entity.Null) ? null : RailEntityJson(ep.Entity),
                splitT = ep.SplitT,
                position = new { x = ep.Position.x, y = ep.Position.y, z = ep.Position.z },
                elevation = ep.Elevation,
                elevationSource = ep.ElevationSource,
                requestedE = ep.RequestedE,
                requestedEProvided = ep.RequestedEProvided,
                clampedE = ep.ClampedE,
                eApplied = ep.EApplied,
                eClamped = ep.EClamped,
                snapDistanceUsed = ep.SnapDistanceUsed,
                layerCompatible = ep.LayerCompatible,
            };

            var inputStart = new Dictionary<string, object>
            {
                ["kind"] = startNodeRequested.HasValue ? "node" : "coord",
                ["node"] = startNodeRequested.HasValue ? RailEntityJson(startNodeRequested.Value) : null,
                ["x"] = startNodeRequested.HasValue ? (object)null : x1,
                ["z"] = startNodeRequested.HasValue ? (object)null : z1,
            };
            var inputEnd = new Dictionary<string, object>
            {
                ["kind"] = endNodeRequested.HasValue ? "node" : "coord",
                ["node"] = endNodeRequested.HasValue ? RailEntityJson(endNodeRequested.Value) : null,
                ["x"] = endNodeRequested.HasValue ? (object)null : x2,
                ["z"] = endNodeRequested.HasValue ? (object)null : z2,
            };

            bool approxClear = predicted.Count == 0;
            string verdictSummary = approxClear
                ? "geometry/rule heuristic found no obvious blocker (nativeValidated=false; NOT native approval; game may still reject at apply time)"
                : "geometry/rule heuristic found possible blockers [" + string.Join(",", blockingTypes) + "] (approximate hints only; nativeValidated=false; not native error results)";
            bool allowAttempt = approxClear;

            var segmentsPayload = fullDetail ? segmentsFull : new List<object>();
            var conflictsPayload = new List<object>();
            if (fullDetail)
            {
                foreach (PowerPrecheckConflict c in conflictObjects)
                {
                    conflictsPayload.Add(new
                    {
                        kind = c.Kind,
                        entity = RailEntityJson(c.Entity),
                        prefab = c.Prefab,
                        distanceMeters = c.ClearanceGapMeters,
                        clearanceGapMeters = c.ClearanceGapMeters,
                        centerlineDistanceMeters = c.CenterlineDistanceMeters,
                        approx = true,
                        severityHint = c.SeverityHint,
                        note = "approximate planar corridor/lot-radius hint only; native OverlapExisting/NotEnoughClearance determination is not called",
                    });
                }
            }

            return BridgeResponse.Json(new
            {
                ok = true,
                schema = kPowerPrecheckSchema,
                readOnly = true,
                wrote = false,
                applyCalled = false,
                nativeValidated = false,
                game = PowerPrecheckGameInfo(sim, cityConfig),
                detail,
                input = new
                {
                    prefab = prefab.name,
                    start = inputStart,
                    end = inputEnd,
                    e1 = hasE1 ? (object)requestedE1 : null,
                    e2 = hasE2 ? (object)requestedE2 : null,
                    cx = hasCx ? (object)cx : null,
                    cz = hasCz ? (object)cz : null,
                    snap,
                    native = nativeRequested,
                },
                prefab = new
                {
                    name = prefab.name,
                    typeName = prefab.GetType().Name,
                    locked = false,
                    voltageLayer = netData.m_RequiredLayers.ToString(),
                    requiredLayers = netData.m_RequiredLayers.ToString(),
                    connectLayers = netData.m_ConnectLayers.ToString(),
                    widthMeters = geom.m_DefaultWidth,
                    maxSlopeSteepness = maxSlope,
                    elevationRange = hasPlaceable ? (object)new { min = placeable.m_ElevationRange.min, max = placeable.m_ElevationRange.max } : null,
                    singleSpanMeters = geom.m_EdgeLengthRange.max,
                    elevatedSpanMeters = geom.m_ElevatedLength,
                    nativeLongDistanceThresholdMeters = longThreshold,
                    maxPylonDistance = plPrefab != null ? (object)plPrefab.m_MaxPylonDistance : null,
                    hanging = geom.m_Hanging,
                    elevationLimit = geom.m_ElevationLimit,
                    geometryFlags = geom.m_Flags.ToString(),
                    straightEdges,
                    underground,
                    hasPlaceableNetData = hasPlaceable,
                    hasLocalConnectData = hasLocalConnect,
                    localConnectLayers = hasLocalConnect ? localConnect.m_Layers.ToString() : null,
                    bridgeEClamp = new[] { kPowerPrecheckBridgeEClampMin, kPowerPrecheckBridgeEClampMax },
                },
                endpoints = new
                {
                    snapMode = "bridge-resolvebuildend-v1",
                    start = endpointJson("start", start),
                    end = endpointJson("end", end),
                    sameResolvedTarget = !start.Entity.Equals(Entity.Null) && start.Entity.Equals(end.Entity),
                    requestedPlanarMeters = requestedPlanar,
                    layerCompatibility = new
                    {
                        start = start.LayerCompatible.HasValue ? start.LayerCompatible : (start.Kind == "free" || start.Kind == "snap-node" || start.Kind == "snap-segment" ? (bool?)true : null),
                        end = end.LayerCompatible.HasValue ? end.LayerCompatible : (end.Kind == "free" || end.Kind == "snap-node" || end.Kind == "snap-segment" ? (bool?)true : null),
                        method = "bridge bidirectional ConnectLayers/RequiredLayers test for snapped/explicit nodes; native NetUtils.CanConnect not called",
                    },
                    nativeSnapRulesNotModeled = new[]
                    {
                        "width-based native NetIterator snap radius",
                        "native height-range / LocalConnectData building connection points",
                        "native NetUtils.CanConnect exact semantics",
                        "native snap priorities / angle / guide-line rules",
                        "explicit startNode/endNode is a precheck convenience; /build/road/connect accepts coordinates and resolves by snapping",
                    },
                },
                candidate = new
                {
                    curveMode,
                    curve = new
                    {
                        a = new { x = bezier.a.x, y = bezier.a.y, z = bezier.a.z },
                        b = new { x = bezier.b.x, y = bezier.b.y, z = bezier.b.z },
                        c = new { x = bezier.c.x, y = bezier.c.y, z = bezier.c.z },
                        d = new { x = bezier.d.x, y = bezier.d.y, z = bezier.d.z },
                    },
                    totalPlanarLengthMeters = curvePlanar,
                    total3dLengthMeters = curve3d,
                    riseMeters = rise,
                    equivalentSlopeRatio = Math.Abs(rise) / math.max(0.1f, requestedPlanar),
                    equivalentSlopePercent = 100f * Math.Abs(rise) / math.max(0.1f, requestedPlanar),
                    mainCurveSlopeRatio = mainSlopeRatio,
                    mainCurveSlopeThreshold = mainSlopeThreshold,
                    mainCurveSlopeApproxOk = mainSlopeOk,
                    borderBasis = "mirrors /build/road/connect candidate: StraightCurve or quadratic-through-(cx,cz) cubic, then NetUtils.AdjustPosition and start/end elevation lerp; StraightEdges prefabs force straight",
                    note = "candidate curve is what the bridge would submit as one NetCourse; it is NOT native final geometry (native may auto-split/recalculate heights)",
                },
                segmentation = new
                {
                    rule = "N=ceil((planarLength-0.16)/spanCap) equal planar-arc slices derived from t12 CourseSplitSystem.TryAddCoursePhase2 L3528-3556; sampled approx, NOT native CutCourse",
                    source = "t12 spec / Game.Tools.CourseSplitSystem.cs [F]; approximation implemented locally without calling game code",
                    spanCapMeters = spanCap,
                    spanSource = "NetGeometryData.m_EdgeLengthRange.max (for PowerLinePrefab = m_MaxPylonDistance); native SubElevation+elevated uses m_ElevatedLength",
                    rawCount = rawCount,
                    count = spanCount,
                    segments = segmentsPayload,
                    segmentsSuppressedBySummaryDetail = !fullDetail,
                    bridgeCourseCount = 1,
                    note = "pure approximate slicing of our candidate Bezier; nativePrecheck.tempEdges is NOT available in this geometry-only prototype",
                },
                totals = new
                {
                    requestedPlanarMeters = requestedPlanar,
                    curvePlanarMeters = curvePlanar,
                    curve3dMeters = curve3d,
                    segmentsSumMeters = segmentsPlanarSum,
                    nativeTempEdgesCount = (object)null,
                    nativeTempEdgesLengthSumMeters = (object)null,
                    maxSegmentSlopeRatio = maxSegmentSlope,
                },
                checks = fullDetail ? checks : new List<object>(),
                checksSuppressedBySummaryDetail = !fullDetail,
                conflicts = conflictsPayload,
                conflictsTotalFound = conflictsTotal,
                conflictsTruncated = conflictsTotal > conflictObjects.Count,
                conflictsSuppressedBySummaryDetail = !fullDetail,
                predictedErrorTypes = predicted,
                nativePrecheckAvailable = kPowerPrecheckNativeAvailable,
                nativePrecheckVerified = kPowerPrecheckNativeVerified,
                nativePrecheck = new
                {
                    available = kPowerPrecheckNativeAvailable,
                    verified = kPowerPrecheckNativeVerified,
                    requested = nativeRequested,
                    ran = false,
                    reason = nativeReason,
                    mode = (object)null,
                    wouldAllowApply = (object)null,
                    errors = new List<object>(),
                    warnings = new List<object>(),
                    tempEdges = new List<object>(),
                    tempNodes = new List<object>(),
                    note = "native ApplyMode.Clear/Temp validation is intentionally not implemented/enabled in this t13 prototype; errors[]/tempEdges[] are empty because nothing native ran. predictedErrorTypes/conflicts/segments must not be reported as native validation.",
                },
                verdict = new
                {
                    nativeBuildWouldPass = (object)null,
                    nativeRawWouldAllowApply = (object)null,
                    approxGeometryClear = approxClear,
                    mayAttemptActualBuild = allowAttempt,
                    confidence = "approximate-geometry-only",
                    blocking = blockingTypes,
                    summary = verdictSummary,
                    note = "mayAttemptActualBuild is advisory only from this geometry heuristic; nativeValidated=false and the game's own validation at apply time is final. No Apply/build call was made by this endpoint.",
                },
                zeroResidue = new
                {
                    required = false,
                    pass = true,
                    staticAudit = new { applyCalled = false, toolSystemTouched = false, toolQueued = false, ecsWrites = 0, tempCreation = false },
                    note = "geometry-only prototype: never activates a tool, never creates Temp/CreationDefinition entities, never calls Apply/UpdateCourse; only read-only ECS/prefab/terrain access and arithmetic",
                },
                warnings,
                note = "read-only geometry/rule precheck prototype: nativeValidated=false; native ApplyMode.Clear/Temp validation is NOT implemented or enabled; predictedErrorTypes/conflicts/segments are approximate hints only and NOT native ValidationHelpers.CheckOverlap/ValidateEdge results; nothing was written, no tool was touched, no entity was created.",
            });
        }
    }
}
