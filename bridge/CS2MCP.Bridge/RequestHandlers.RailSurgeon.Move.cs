using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Colossal.Mathematics;
using Game.City;
using Game.Prefabs;
using Game.Simulation;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Mathematics;

namespace CS2MCP
{
    /// <summary>
    /// Rail Surgeon v1 — guarded single rail-node move and undo (task t6; hardened by task t11).
    ///
    /// Routes (POST-only via HttpBridgeServer.IsMutatingPath; registered in RequestHandlers.Handle):
    ///   POST /rail/node/move        — preflight + preview when dryRun=true (DEFAULT: no ECS write at all),
    ///                                 or a confirmed move when dryRun=false AND confirm=true.
    ///   POST /rail/node/move/undo   — snapshot/restore the most recent applied entry (or ?journalId=...)
    ///                                 from the in-memory journal. dryRun DEFAULTS TO TRUE: calling this
    ///                                 route with no parameters only checks staleness and previews the
    ///                                 restore (zero writes, journal state unchanged). A real restore
    ///                                 requires explicit dryRun=false AND confirm=true; otherwise the
    ///                                 handler returns 400 CONFIRM_REQUIRED before touching the journal.
    ///
    /// Safety policy (fixed constants, not overridable by request):
    ///   - only pure, placed, non-building-owned rail nodes whose incident edges are ALL exact
    ///     "Double Train Track" or "Twoway Train Track" prefabs (runtime type TrackPrefab);
    ///   - rail degree must be 1 or 2 (junctions with degree >= 3 are rejected);
    ///   - |delta| <= 5 m, |dy| <= 0.5 m, |delta| >= 1e-4 m;
    ///   - no Temp / Deleted / Hidden / Attached(parent) / OutsideConnection node or edge, no self loops,
    ///     no duplicate ConnectedEdge entries, no missing Curve, no topology mismatch;
    ///   - geometry is shifted exactly like Move It (t1 spec §3/§4.3): for each incident edge the node-side
    ///     Bezier endpoint (a for Edge.m_Start==node, d for Edge.m_End==node) AND its adjacent handle
    ///     (b or c) are translated by the same delta; the far endpoint and far handle are untouched.
    ///     Curve.m_Length is NOT modified, Node.m_Rotation is NOT written, ConnectedEdge / Edge.m_Start /
    ///     Edge.m_End / lanes / aggregates are NOT edited.
    ///   - t4 O2 guard: Node.m_Position is not assumed to equal incident Bezier endpoints. dryRun reports
    ///     per-edge endpoint deviation before/after and the NodeAlignSystem pull estimate. If any edge
    ///     endpoint is farther than RAIL_MOVE_ALIGN_TOLERANCE_METERS from the node position (or the
    ///     average endpoint drifts from the node position), dryRun returns wouldApply=false plus
    ///     blockingReasons and apply refuses with 422 without writing anything.
    ///
    /// Write order on apply (all synchronous on the simulation main thread, no frame waits):
    ///   1. every incident Curve.m_Bezier (near endpoint + adjacent handle += delta; stored m_Length value kept)
    ///   2. Node.m_Position = target (rotation untouched)
    ///   3. NodeGeometry, only if present: m_Bounds.min/max += delta, m_Offset += delta.y
    ///   4. Elevation, only if present: m_Elevation.x/y += delta.y
    ///   5. add Updated + BatchesUpdated where missing on: node, each incident edge, each far node,
    ///      each Aggregated.m_Aggregate referenced by an incident edge. Flags are only ever added.
    ///   Any exception rolls the touched values back to the recorded old values, re-dirties the same set
    ///   and returns 500 APPLY_FAILED_ROLLED_BACK / APPLY_FAILED_ROLLBACK_FAILED. The journal entry is
    ///   only committed after all writes succeed.
    ///
    /// Undo restores old Bezier values, old Node.m_Position (current rotation left untouched), old
    /// NodeGeometry bounds/offset, old Elevation, then re-dirties the same entity set. Before a real
    /// restore it verifies: city name; node/edge/other-node/aggregate Entities including Version; node
    /// flags; NodeGeometry and Elevation component presence AND that their current values still equal
    /// the recorded post-apply values (NodeGeometry ±1e-3 per field, Elevation ±1e-4 per component);
    /// exact ConnectedEdge buffer (entities + versions + order); rail edge set; Edge endpoints/prefab/
    /// flags; each current Curve == recorded post-apply Bezier (±1e-3 m per component); and for every
    /// incident edge that Game.Net.Aggregated presence is unchanged and its m_Aggregate Entity
    /// (index+version) is unchanged. Any mismatch or non-finite value marks the entry stale (for a
    /// confirmed real undo attempt) and writes nothing, with explicit reasons. The value checks are
    /// deliberately conservative: if native or external edits changed NodeGeometry/Elevation away
    /// from the recorded post-apply values, undo refuses and the backup save must be used instead.
    ///
    /// The journal is process-memory only (FIFO, capacity 8). It is explicitly cleared by BridgeSystem
    /// on bridge create, OnGamePreload, OnGameLoadingComplete and bridge destroy, so an old entry can
    /// never be undone across a city change or save reload (the bridge restart case is also empty).
    /// There is no automatic weld, merge, delete, lane edit or aggregate edit anywhere in this file.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        // ---------------------------------------------------------------------------------------
        // Policy constants
        // ---------------------------------------------------------------------------------------
        private const string RailMoveDoublePrefabName = "Double Train Track";
        private const string RailMoveTwowayPrefabName = "Twoway Train Track";
        private static readonly string[] RailMoveAllowedPrefabs = { RailMoveDoublePrefabName, RailMoveTwowayPrefabName };

        private const float RailMoveMaxMeters = 5.0f;
        private const float RailMoveMaxVerticalDelta = 0.5f;
        private const int RailMoveMaxRailDegree = 2;
        private const int RailMoveRequiredSettleFrames = 3;
        private const int RailMoveMaxJournalEntries = 8;
        private const float RailMoveAlignToleranceMeters = 1e-3f;
        private const float RailMoveExpectToleranceMeters = 1e-3f;
        private const float RailMoveMinDistanceMeters = 1e-4f;
        private const float RailMoveUndoPositionToleranceMeters = 0.05f;
        private const float RailMoveUndoBezierToleranceMeters = 1e-3f;
        private const float RailMoveUndoGeometryToleranceMeters = 1e-3f;
        private const float RailMoveUndoElevationToleranceMeters = 1e-4f;
        private const float RailMoveSteepLengthRatio = 0.25f;
        private const bool RailMoveUndoDefaultDryRun = true;
        private const bool RailMoveUndoDefaultConfirm = false;
        private const string RailMoveJournalLifecycleNote =
            "in-memory FIFO capacity 8; explicitly cleared on game preload, game loading complete, and bridge create/destroy; a journal entry can never be undone across a city change or save reload";

        private static readonly List<RailMoveJournalEntry> RailMoveJournal = new List<RailMoveJournalEntry>();
        private static int RailMoveJournalSequence;
        private static long RailMoveJournalEpoch;
        private static int RailMoveJournalClearCount;
        private static string RailMoveJournalLastClearReason = "never_cleared";

        /// <summary>
        /// t11 lifecycle hook called by BridgeSystem on bridge create, OnGamePreload,
        /// OnGameLoadingComplete and bridge destroy. Clears every journal entry so an old
        /// journal can never be undone across a city change or save reload. Keeps the
        /// sequence counter monotonic (IDs are never reused within the process) and updates
        /// diagnostics returned with JOURNAL_NOT_FOUND. Returns the number of entries removed.
        /// </summary>
        internal static int ClearRailMoveJournalOnGameChange(string reason)
        {
            int removed = RailMoveJournal.Count;
            RailMoveJournal.Clear();
            RailMoveJournalEpoch++;
            RailMoveJournalClearCount++;
            RailMoveJournalLastClearReason = string.IsNullOrEmpty(reason) ? "unspecified" : reason;
            return removed;
        }

        // ---------------------------------------------------------------------------------------
        // Plan / journal model
        // ---------------------------------------------------------------------------------------
        private sealed class RailMoveBlockingReason
        {
            public string Code;
            public string Message;
            public object Detail;
        }

        private sealed class RailMoveDirtyInfo
        {
            public Entity Entity;
            public string Kind;
            public bool AddUpdated;
            public bool AddBatchesUpdated;
        }

        private sealed class RailMoveEdgeRecord
        {
            public Entity Edge;
            public string PrefabName;
            public string Role;
            public Game.Net.Edge EdgeValue;
            public Bezier4x3 OldBezier;
            public Bezier4x3 NewBezier;
            public float OldCurveLength;
            public float BeforeRecomputedLength;
            public float NewRecomputedLength;
            public float LengthDelta;
            public string NearEndpointRole;
            public string NearHandleRole;
            public string FarEndpointRole;
            public string FarHandleRole;
            public float3 NearEndpointBefore;
            public float3 NearEndpointAfter;
            public float3 NearHandleBefore;
            public float3 NearHandleAfter;
            public float3 FarEndpointPosition;
            public float3 FarHandlePosition;
            public bool FarEndpointUnchanged;
            public bool FarHandleUnchanged;
            public float EndpointDeviationBefore;
            public float EndpointDeviationAfter;
            public int SublaneCount;
            public bool HasSubLane;
            public bool HasAggregated;
            public Entity Aggregate;
            public Entity OtherNode;
        }

        private sealed class RailMoveAlignment
        {
            public float ToleranceMeters;
            public float MaxEndpointDeviationBefore;
            public float MaxEndpointDeviationAfter;
            public float3 AverageEndpointBefore;
            public float3 AverageEndpointAfter;
            public float3 NodeAlignPredictedPosition;
            public float3 PredictedPull;
            public float PredictedPullDistance;
            public bool Aligned;
            public bool PredictedStable;
            public string Note;
        }

        private sealed class RailMovePlan
        {
            public RailSnapshot Snapshot;
            public RailNodeInfo NodeInfo;
            public Entity Node;
            public Game.Net.Node OldNode;
            public float3 OldPosition;
            public float3 Target;
            public float3 Delta;
            public double MoveDistance;
            public float VerticalDelta;
            public bool NodeGeometryPresent;
            public Game.Net.NodeGeometry OldNodeGeometry;
            public Game.Net.NodeGeometry NewNodeGeometry;
            public bool ElevationPresent;
            public float2 OldElevation;
            public float2 NewElevation;
            public List<RailMoveEdgeRecord> Edges;
            public List<Entity> OtherNodes;
            public List<Entity> Aggregates;
            public List<Entity> ConnectedEdgeBuffer;
            public List<RailMoveDirtyInfo> Dirty;
            public List<string> Warnings;
            public List<RailMoveBlockingReason> BlockingReasons;
            public RailMoveAlignment Alignment;
            public RailNodeInfo NearestOtherNode;
            public float NearestOtherNodeDistance;
            public int RailDegree;
        }

        private sealed class RailMoveJournalEntry
        {
            public string Id;
            public long CreatedFrameIndex;
            public long? UndoneFrameIndex;
            public string State;
            public List<string> StaleReasons;
            public string CityName;
            public Entity Node;
            public Game.Net.Node OldNode;
            public float3 OldPosition;
            public float3 NewPosition;
            public quaternion OldRotation;
            public bool NodeGeometryPresent;
            public Game.Net.NodeGeometry OldNodeGeometry;
            public Game.Net.NodeGeometry NewNodeGeometry;
            public bool ElevationPresent;
            public float2 OldElevation;
            public float2 NewElevation;
            public List<RailMoveEdgeRecord> Edges;
            public List<Entity> OtherNodes;
            public List<Entity> Aggregates;
            public List<Entity> ConnectedEdgeBuffer;
            public int RailDegree;
        }

        // ---------------------------------------------------------------------------------------
        // Request parsing helpers (JSON body takes precedence over query string)
        // ---------------------------------------------------------------------------------------
        private static JToken RailMoveBodyToken(JObject body, string key)
        {
            if (body == null)
            {
                return null;
            }
            JToken token = body.GetValue(key, StringComparison.OrdinalIgnoreCase);
            return token != null && token.Type != JTokenType.Null ? token : null;
        }

        private static bool RailMoveIsNonFiniteLiteral(string text, out double value)
        {
            string t = text.Trim();
            if (t.Equals("NaN", StringComparison.OrdinalIgnoreCase) || t.Equals("+NaN", StringComparison.OrdinalIgnoreCase) || t.Equals("-NaN", StringComparison.OrdinalIgnoreCase))
            {
                value = double.NaN;
                return true;
            }
            if (t.Equals("Infinity", StringComparison.OrdinalIgnoreCase) || t.Equals("+Infinity", StringComparison.OrdinalIgnoreCase)
                || t.Equals("Inf", StringComparison.OrdinalIgnoreCase) || t.Equals("+Inf", StringComparison.OrdinalIgnoreCase))
            {
                value = double.PositiveInfinity;
                return true;
            }
            if (t.Equals("-Infinity", StringComparison.OrdinalIgnoreCase) || t.Equals("-Inf", StringComparison.OrdinalIgnoreCase))
            {
                value = double.NegativeInfinity;
                return true;
            }
            value = 0;
            return false;
        }

        private static bool RailMoveReadNumber(BridgeRequest request, JObject body, string key, out bool present, out double value, out string error)
        {
            present = false;
            value = 0;
            error = null;
            JToken token = RailMoveBodyToken(body, key);
            if (token != null)
            {
                present = true;
                if (token.Type == JTokenType.Integer || token.Type == JTokenType.Float)
                {
                    try
                    {
                        value = token.Value<double>();
                        return true;
                    }
                    catch
                    {
                        error = key + " must be a number";
                        return false;
                    }
                }
                if (token.Type == JTokenType.String)
                {
                    string s = ((string)token).Trim();
                    if (double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out value))
                    {
                        return true;
                    }
                    if (RailMoveIsNonFiniteLiteral(s, out value))
                    {
                        return true;
                    }
                    error = key + " must be a number";
                    return false;
                }
                error = key + " must be a number";
                return false;
            }
            if (request.Query.TryGetValue(key, out string raw) && raw != null)
            {
                present = true;
                string s = raw.Trim();
                if (double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out value))
                {
                    return true;
                }
                if (RailMoveIsNonFiniteLiteral(s, out value))
                {
                    return true;
                }
                error = key + " must be a number";
                return false;
            }
            return true;
        }

        private static bool RailMoveReadBool(BridgeRequest request, JObject body, string key, bool defaultValue, out bool value, out string error)
        {
            value = defaultValue;
            error = null;
            JToken token = RailMoveBodyToken(body, key);
            if (token != null)
            {
                if (token.Type == JTokenType.Boolean)
                {
                    value = token.Value<bool>();
                    return true;
                }
                if (token.Type == JTokenType.String)
                {
                    if (bool.TryParse(((string)token).Trim(), out value))
                    {
                        return true;
                    }
                    error = key + " must be true or false";
                    return false;
                }
                error = key + " must be true or false";
                return false;
            }
            if (request.Query.TryGetValue(key, out string raw) && raw != null)
            {
                if (bool.TryParse(raw.Trim(), out value))
                {
                    return true;
                }
                error = key + " must be true or false";
                return false;
            }
            return true;
        }

        private static bool RailMoveReadString(BridgeRequest request, JObject body, string key, out string value, out string error)
        {
            value = null;
            error = null;
            JToken token = RailMoveBodyToken(body, key);
            if (token != null)
            {
                if (token.Type == JTokenType.String)
                {
                    value = (string)token;
                    return true;
                }
                if (token.Type == JTokenType.Integer)
                {
                    value = token.ToString();
                    return true;
                }
                error = key + " must be a string";
                return false;
            }
            if (request.Query.TryGetValue(key, out string raw))
            {
                value = raw;
            }
            return true;
        }

        private static bool RailMoveFinite(double value)
        {
            return !double.IsNaN(value) && !double.IsInfinity(value);
        }

        private static bool RailMoveFinite(float value)
        {
            return !float.IsNaN(value) && !float.IsInfinity(value);
        }

        private static bool RailMoveFinite(float3 value)
        {
            return RailMoveFinite(value.x) && RailMoveFinite(value.y) && RailMoveFinite(value.z);
        }

        private static bool RailMoveFinite(float4 value)
        {
            return RailMoveFinite(value.x) && RailMoveFinite(value.y) && RailMoveFinite(value.z) && RailMoveFinite(value.w);
        }

        private static bool RailMoveFinite(Bezier4x3 value)
        {
            return RailMoveFinite(value.a) && RailMoveFinite(value.b) && RailMoveFinite(value.c) && RailMoveFinite(value.d);
        }

        private static bool RailMoveNearlyEqual(float a, float b, float tolerance)
        {
            return !float.IsNaN(a) && !float.IsNaN(b) && Math.Abs((double)a - b) <= tolerance;
        }

        private static bool RailMoveBezierNearlyEqual(Bezier4x3 a, Bezier4x3 b, float tolerance)
        {
            return RailMoveNearlyEqual(a.a.x, b.a.x, tolerance) && RailMoveNearlyEqual(a.a.y, b.a.y, tolerance) && RailMoveNearlyEqual(a.a.z, b.a.z, tolerance)
                && RailMoveNearlyEqual(a.b.x, b.b.x, tolerance) && RailMoveNearlyEqual(a.b.y, b.b.y, tolerance) && RailMoveNearlyEqual(a.b.z, b.b.z, tolerance)
                && RailMoveNearlyEqual(a.c.x, b.c.x, tolerance) && RailMoveNearlyEqual(a.c.y, b.c.y, tolerance) && RailMoveNearlyEqual(a.c.z, b.c.z, tolerance)
                && RailMoveNearlyEqual(a.d.x, b.d.x, tolerance) && RailMoveNearlyEqual(a.d.y, b.d.y, tolerance) && RailMoveNearlyEqual(a.d.z, b.d.z, tolerance);
        }

        private static bool RailMoveNodeGeometryFinite(Game.Net.NodeGeometry value)
        {
            return RailMoveFinite(value.m_Bounds.min) && RailMoveFinite(value.m_Bounds.max)
                && RailMoveFinite(value.m_Position) && RailMoveFinite(value.m_Flatness) && RailMoveFinite(value.m_Offset);
        }

        // ---- t11 pure stale-check helpers (also exercised by the reflection self-test) ----
        private static List<string> RailMoveNodeGeometryChangedFields(Game.Net.NodeGeometry current, Game.Net.NodeGeometry expected, float tolerance)
        {
            var changed = new List<string>();
            Action<string, float, float> check = (name, cur, exp) =>
            {
                if (!RailMoveNearlyEqual(cur, exp, tolerance))
                {
                    changed.Add(name);
                }
            };
            check("bounds.min.x", current.m_Bounds.min.x, expected.m_Bounds.min.x);
            check("bounds.min.y", current.m_Bounds.min.y, expected.m_Bounds.min.y);
            check("bounds.min.z", current.m_Bounds.min.z, expected.m_Bounds.min.z);
            check("bounds.max.x", current.m_Bounds.max.x, expected.m_Bounds.max.x);
            check("bounds.max.y", current.m_Bounds.max.y, expected.m_Bounds.max.y);
            check("bounds.max.z", current.m_Bounds.max.z, expected.m_Bounds.max.z);
            check("position", current.m_Position, expected.m_Position);
            check("flatness", current.m_Flatness, expected.m_Flatness);
            check("offset", current.m_Offset, expected.m_Offset);
            return changed;
        }

        private static bool RailMoveElevationChanged(float2 current, float2 expected, float tolerance)
        {
            return !RailMoveNearlyEqual(current.x, expected.x, tolerance) || !RailMoveNearlyEqual(current.y, expected.y, tolerance);
        }

        private static string RailMoveAggregateStaleReason(Entity edge, bool recordedHasAggregated, Entity recordedAggregate, bool currentHasAggregated, Entity currentAggregate)
        {
            if (currentHasAggregated != recordedHasAggregated)
            {
                return "edge_aggregated_presence_changed: " + RailEntityText(edge) + " recorded HasAggregated=" + recordedHasAggregated
                    + ", current=" + currentHasAggregated;
            }
            if (recordedHasAggregated && !currentAggregate.Equals(recordedAggregate))
            {
                return "edge_aggregate_entity_changed: " + RailEntityText(edge) + " recorded aggregate " + RailEntityText(recordedAggregate)
                    + ", current " + RailEntityText(currentAggregate);
            }
            return null;
        }

        private static bool RailMoveUndoNeedsConfirm(bool dryRun, bool confirm)
        {
            return !dryRun && !confirm;
        }

        private static string RailMoveNodeGeometryText(Game.Net.NodeGeometry value)
        {
            return string.Format(CultureInfo.InvariantCulture,
                "min({0:0.######},{1:0.######},{2:0.######}) max({3:0.######},{4:0.000000},{5:0.######}) position={6:0.######} flatness={7:0.######} offset={8:0.######}",
                value.m_Bounds.min.x, value.m_Bounds.min.y, value.m_Bounds.min.z,
                value.m_Bounds.max.x, value.m_Bounds.max.y, value.m_Bounds.max.z,
                value.m_Position, value.m_Flatness, value.m_Offset);
        }

        private static bool RailIsMoveAllowedPrefab(PrefabBase prefab)
        {
            if (!RailIsTrackPrefab(prefab) || prefab.name == null)
            {
                return false;
            }
            for (int i = 0; i < RailMoveAllowedPrefabs.Length; i++)
            {
                if (string.Equals(prefab.name, RailMoveAllowedPrefabs[i], StringComparison.Ordinal))
                {
                    return true;
                }
            }
            return false;
        }

        private BridgeResponse RailMoveError(int status, string code, string message, object detail = null, object frameIndex = null)
        {
            return RailError(status, code, message, detail, frameIndex ?? RailFrameIndexOrNull());
        }

        private JObject RailMoveParseJsonBody(BridgeRequest request, out BridgeResponse error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(request.Body))
            {
                return null;
            }
            try
            {
                JToken token = JToken.Parse(request.Body);
                JObject obj = token as JObject;
                if (obj == null)
                {
                    error = RailMoveError(400, "BAD_REQUEST", "request body must be a JSON object");
                    return null;
                }
                return obj;
            }
            catch (Exception e)
            {
                error = RailMoveError(400, "BAD_REQUEST", "invalid JSON body: " + e.Message);
                return null;
            }
        }

        // ---------------------------------------------------------------------------------------
        // Shared write helpers
        // ---------------------------------------------------------------------------------------
        private List<RailMoveDirtyInfo> RailMoveBuildDirtyInfo(Entity node, List<RailMoveEdgeRecord> edges, List<Entity> otherNodes, List<Entity> aggregates)
        {
            var list = new List<RailMoveDirtyInfo>();
            var seen = new HashSet<Entity>();
            Action<Entity, string> add = (entity, kind) =>
            {
                if (entity.Equals(Entity.Null) || !seen.Add(entity))
                {
                    return;
                }
                list.Add(new RailMoveDirtyInfo
                {
                    Entity = entity,
                    Kind = kind,
                    AddUpdated = !EntityManager.HasComponent<Game.Common.Updated>(entity),
                    AddBatchesUpdated = !EntityManager.HasComponent<Game.Common.BatchesUpdated>(entity),
                });
            };
            add(node, "node");
            foreach (RailMoveEdgeRecord edge in edges)
            {
                add(edge.Edge, "edge");
            }
            foreach (Entity other in otherNodes)
            {
                add(other, "otherNode");
            }
            foreach (Entity aggregate in aggregates)
            {
                add(aggregate, "aggregate");
            }
            return list;
        }

        private void RailMoveAddDirtyFlags(List<RailMoveDirtyInfo> dirty)
        {
            foreach (RailMoveDirtyInfo item in dirty)
            {
                if (!EntityManager.HasComponent<Game.Common.Updated>(item.Entity))
                {
                    EntityManager.AddComponent<Game.Common.Updated>(item.Entity);
                }
                if (!EntityManager.HasComponent<Game.Common.BatchesUpdated>(item.Entity))
                {
                    EntityManager.AddComponent<Game.Common.BatchesUpdated>(item.Entity);
                }
            }
        }

        /// <summary>Best-effort rollback of a failed apply: put the recorded OLD source values back.</summary>
        private bool RailMoveRollbackApply(RailMoveJournalEntry entry, List<RailMoveDirtyInfo> dirty)
        {
            bool ok = true;
            foreach (RailMoveEdgeRecord edge in entry.Edges)
            {
                try
                {
                    if (EntityManager.Exists(edge.Edge) && EntityManager.HasComponent<Game.Net.Curve>(edge.Edge))
                    {
                        Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(edge.Edge);
                        curve.m_Bezier = edge.OldBezier;
                        EntityManager.SetComponentData<Game.Net.Curve>(edge.Edge, curve);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            try
            {
                if (EntityManager.Exists(entry.Node) && EntityManager.HasComponent<Game.Net.Node>(entry.Node))
                {
                    Game.Net.Node node = EntityManager.GetComponentData<Game.Net.Node>(entry.Node);
                    node.m_Position = entry.OldPosition;
                    EntityManager.SetComponentData<Game.Net.Node>(entry.Node, node);
                }
                else
                {
                    ok = false;
                }
            }
            catch
            {
                ok = false;
            }
            if (entry.NodeGeometryPresent)
            {
                try
                {
                    if (EntityManager.HasComponent<Game.Net.NodeGeometry>(entry.Node))
                    {
                        Game.Net.NodeGeometry ng = EntityManager.GetComponentData<Game.Net.NodeGeometry>(entry.Node);
                        ng.m_Bounds = entry.OldNodeGeometry.m_Bounds;
                        ng.m_Offset = entry.OldNodeGeometry.m_Offset;
                        EntityManager.SetComponentData<Game.Net.NodeGeometry>(entry.Node, ng);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            if (entry.ElevationPresent)
            {
                try
                {
                    if (EntityManager.HasComponent<Game.Net.Elevation>(entry.Node))
                    {
                        Game.Net.Elevation el = EntityManager.GetComponentData<Game.Net.Elevation>(entry.Node);
                        el.m_Elevation = entry.OldElevation;
                        EntityManager.SetComponentData<Game.Net.Elevation>(entry.Node, el);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            try
            {
                RailMoveAddDirtyFlags(dirty);
            }
            catch
            {
                ok = false;
            }
            return ok;
        }

        /// <summary>Best-effort rollback of a failed undo: put the recorded NEW (applied) source values back.</summary>
        private bool RailMoveRollbackUndo(RailMoveJournalEntry entry, List<RailMoveDirtyInfo> dirty)
        {
            bool ok = true;
            foreach (RailMoveEdgeRecord edge in entry.Edges)
            {
                try
                {
                    if (EntityManager.Exists(edge.Edge) && EntityManager.HasComponent<Game.Net.Curve>(edge.Edge))
                    {
                        Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(edge.Edge);
                        curve.m_Bezier = edge.NewBezier;
                        EntityManager.SetComponentData<Game.Net.Curve>(edge.Edge, curve);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            try
            {
                if (EntityManager.Exists(entry.Node) && EntityManager.HasComponent<Game.Net.Node>(entry.Node))
                {
                    Game.Net.Node node = EntityManager.GetComponentData<Game.Net.Node>(entry.Node);
                    node.m_Position = entry.NewPosition;
                    EntityManager.SetComponentData<Game.Net.Node>(entry.Node, node);
                }
                else
                {
                    ok = false;
                }
            }
            catch
            {
                ok = false;
            }
            if (entry.NodeGeometryPresent)
            {
                try
                {
                    if (EntityManager.HasComponent<Game.Net.NodeGeometry>(entry.Node))
                    {
                        Game.Net.NodeGeometry ng = EntityManager.GetComponentData<Game.Net.NodeGeometry>(entry.Node);
                        ng.m_Bounds = entry.NewNodeGeometry.m_Bounds;
                        ng.m_Offset = entry.NewNodeGeometry.m_Offset;
                        EntityManager.SetComponentData<Game.Net.NodeGeometry>(entry.Node, ng);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            if (entry.ElevationPresent)
            {
                try
                {
                    if (EntityManager.HasComponent<Game.Net.Elevation>(entry.Node))
                    {
                        Game.Net.Elevation el = EntityManager.GetComponentData<Game.Net.Elevation>(entry.Node);
                        el.m_Elevation = entry.NewElevation;
                        EntityManager.SetComponentData<Game.Net.Elevation>(entry.Node, el);
                    }
                    else
                    {
                        ok = false;
                    }
                }
                catch
                {
                    ok = false;
                }
            }
            try
            {
                RailMoveAddDirtyFlags(dirty);
            }
            catch
            {
                ok = false;
            }
            return ok;
        }

        // ---------------------------------------------------------------------------------------
        // JSON projections
        // ---------------------------------------------------------------------------------------
        private object RailMoveBezierJson(Bezier4x3 bezier, RailSnapshot fmt, string label)
        {
            return new
            {
                a = fmt.V(bezier.a, label + ".a"),
                b = fmt.V(bezier.b, label + ".b"),
                c = fmt.V(bezier.c, label + ".c"),
                d = fmt.V(bezier.d, label + ".d"),
            };
        }

        private object RailMoveQuaternionJson(quaternion value, RailSnapshot fmt, string label)
        {
            return new
            {
                x = fmt.F(value.value.x, label + ".x"),
                y = fmt.F(value.value.y, label + ".y"),
                z = fmt.F(value.value.z, label + ".z"),
                w = fmt.F(value.value.w, label + ".w"),
            };
        }

        private object RailMoveNodeGeometryJson(Game.Net.NodeGeometry value, RailSnapshot fmt, string label)
        {
            return new
            {
                bounds = fmt.B(value.m_Bounds, label + ".bounds"),
                position = fmt.F(value.m_Position, label + ".position"),
                flatness = fmt.F(value.m_Flatness, label + ".flatness"),
                offset = fmt.F(value.m_Offset, label + ".offset"),
            };
        }

        private Dictionary<string, object> RailMovePreviewJson(RailMovePlan plan)
        {
            RailSnapshot fmt = plan.Snapshot;
            var preview = new Dictionary<string, object>();
            preview["game"] = new { frameIndex = fmt.FrameIndex, paused = fmt.Paused, cityName = fmt.CityName };
            preview["node"] = new
            {
                entity = RailEntityJson(plan.Node),
                component = plan.NodeInfo.ComponentId,
                railDegree = plan.RailDegree,
                positionBefore = fmt.V(plan.OldPosition, "node.positionBefore"),
                positionAfter = fmt.V(plan.Target, "node.positionAfter"),
                delta = fmt.V(plan.Delta, "node.delta"),
                moveDistance = fmt.F((float)plan.MoveDistance, "node.moveDistance"),
                verticalDelta = fmt.F(plan.VerticalDelta, "node.verticalDelta"),
                rotationUnchanged = RailMoveQuaternionJson(plan.OldNode.m_Rotation, fmt, "node.rotationUnchanged"),
                rotationWritten = false,
            };
            preview["nodeGeometry"] = plan.NodeGeometryPresent
                ? (object)new
                {
                    present = true,
                    before = RailMoveNodeGeometryJson(plan.OldNodeGeometry, fmt, "nodeGeometry.before"),
                    after = RailMoveNodeGeometryJson(plan.NewNodeGeometry, fmt, "nodeGeometry.after"),
                }
                : new { present = false, before = (object)null, after = (object)null };
            preview["elevation"] = plan.ElevationPresent
                ? (object)new
                {
                    present = true,
                    before = new { x = fmt.F(plan.OldElevation.x, "elevation.before.x"), y = fmt.F(plan.OldElevation.y, "elevation.before.y") },
                    after = new { x = fmt.F(plan.NewElevation.x, "elevation.after.x"), y = fmt.F(plan.NewElevation.y, "elevation.after.y") },
                }
                : new { present = false, before = (object)null, after = (object)null };

            var incidentJson = new List<object>(plan.Edges.Count);
            foreach (RailMoveEdgeRecord edge in plan.Edges)
            {
                string label = "incidentEdge[" + RailEntityText(edge.Edge) + "]";
                incidentJson.Add(new
                {
                    edge = RailEntityJson(edge.Edge),
                    prefab = edge.PrefabName,
                    role = edge.Role,
                    bezierBefore = RailMoveBezierJson(edge.OldBezier, fmt, label + ".bezierBefore"),
                    bezierAfter = RailMoveBezierJson(edge.NewBezier, fmt, label + ".bezierAfter"),
                    changedControlPoints = edge.Role == "start" ? new[] { "a", "b" } : new[] { "d", "c" },
                    nearEndpoint = new
                    {
                        role = edge.NearEndpointRole,
                        positionBefore = fmt.V(edge.NearEndpointBefore, label + ".nearEndpoint.before"),
                        positionAfter = fmt.V(edge.NearEndpointAfter, label + ".nearEndpoint.after"),
                        delta = fmt.V(edge.NearEndpointAfter - edge.NearEndpointBefore, label + ".nearEndpoint.delta"),
                    },
                    nearHandle = new
                    {
                        role = edge.NearHandleRole,
                        positionBefore = fmt.V(edge.NearHandleBefore, label + ".nearHandle.before"),
                        positionAfter = fmt.V(edge.NearHandleAfter, label + ".nearHandle.after"),
                        delta = fmt.V(edge.NearHandleAfter - edge.NearHandleBefore, label + ".nearHandle.delta"),
                    },
                    farEndpoint = new
                    {
                        role = edge.FarEndpointRole,
                        position = fmt.V(edge.FarEndpointPosition, label + ".farEndpoint.position"),
                        unchanged = edge.FarEndpointUnchanged,
                    },
                    farHandle = new
                    {
                        role = edge.FarHandleRole,
                        position = fmt.V(edge.FarHandlePosition, label + ".farHandle.position"),
                        unchanged = edge.FarHandleUnchanged,
                    },
                    endpointDeviationBefore = fmt.F(edge.EndpointDeviationBefore, label + ".endpointDeviationBefore"),
                    endpointDeviationAfter = fmt.F(edge.EndpointDeviationAfter, label + ".endpointDeviationAfter"),
                    lengthBefore = fmt.F(edge.OldCurveLength, label + ".lengthBefore"),
                    lengthBeforeRecomputed = fmt.F(edge.BeforeRecomputedLength, label + ".lengthBeforeRecomputed"),
                    lengthAfterRecomputed = fmt.F(edge.NewRecomputedLength, label + ".lengthAfterRecomputed"),
                    lengthDelta = fmt.F(edge.LengthDelta, label + ".lengthDelta"),
                    lengthStoredAfter = fmt.F(edge.OldCurveLength, label + ".lengthStoredAfter"),
                    sublaneCount = edge.SublaneCount,
                    lanesWillBeRegenerated = edge.HasSubLane,
                });
            }
            preview["incidentEdges"] = incidentJson;

            var otherJson = new List<object>(plan.OtherNodes.Count);
            foreach (Entity other in plan.OtherNodes)
            {
                Game.Net.Node otherNode = EntityManager.GetComponentData<Game.Net.Node>(other);
                otherJson.Add(new
                {
                    entity = RailEntityJson(other),
                    position = fmt.V(otherNode.m_Position, "otherNode[" + RailEntityText(other) + "].position"),
                });
            }
            preview["otherNodes"] = otherJson;

            var aggregateJson = new List<object>(plan.Aggregates.Count);
            foreach (Entity aggregate in plan.Aggregates)
            {
                aggregateJson.Add(RailEntityJson(aggregate));
            }
            preview["aggregateEntities"] = aggregateJson;

            var dirtyJson = new List<object>(plan.Dirty.Count);
            foreach (RailMoveDirtyInfo item in plan.Dirty)
            {
                dirtyJson.Add(new
                {
                    entity = RailEntityJson(item.Entity),
                    kind = item.Kind,
                    addUpdated = item.AddUpdated,
                    addBatchesUpdated = item.AddBatchesUpdated,
                });
            }
            preview["dirtyToAdd"] = dirtyJson;

            RailMoveAlignment alignment = plan.Alignment;
            preview["alignment"] = new
            {
                toleranceMeters = fmt.F(alignment.ToleranceMeters, "alignment.toleranceMeters"),
                nodeToEndpointMaxDeviationBefore = fmt.F(alignment.MaxEndpointDeviationBefore, "alignment.nodeToEndpointMaxDeviationBefore"),
                nodeToEndpointMaxDeviationAfter = fmt.F(alignment.MaxEndpointDeviationAfter, "alignment.nodeToEndpointMaxDeviationAfter"),
                averageEndpointBefore = fmt.V(alignment.AverageEndpointBefore, "alignment.averageEndpointBefore"),
                averageEndpointAfter = fmt.V(alignment.AverageEndpointAfter, "alignment.averageEndpointAfter"),
                nodeAlignPredictedPosition = fmt.V(alignment.NodeAlignPredictedPosition, "alignment.nodeAlignPredictedPosition"),
                predictedPull = fmt.V(alignment.PredictedPull, "alignment.predictedPull"),
                predictedPullDistance = fmt.F(alignment.PredictedPullDistance, "alignment.predictedPullDistance"),
                aligned = alignment.Aligned,
                predictedStable = alignment.PredictedStable,
                note = alignment.Note,
            };

            preview["policy"] = new
            {
                maxMoveMeters = RailMoveMaxMeters,
                maxVerticalDelta = RailMoveMaxVerticalDelta,
                maxRailDegree = RailMoveMaxRailDegree,
                requiredSettleFrames = RailMoveRequiredSettleFrames,
                allowedPrefabs = RailMoveAllowedPrefabs,
                requireConfirmForApply = true,
                maxJournalEntries = RailMoveMaxJournalEntries,
                alignmentToleranceMeters = RailMoveAlignToleranceMeters,
                undoPositionToleranceMeters = RailMoveUndoPositionToleranceMeters,
                undoBezierToleranceMeters = RailMoveUndoBezierToleranceMeters,
            };

            preview["warnings"] = plan.Warnings;

            var blockingJson = new List<object>(plan.BlockingReasons.Count);
            foreach (RailMoveBlockingReason reason in plan.BlockingReasons)
            {
                blockingJson.Add(new { code = reason.Code, message = reason.Message, detail = reason.Detail });
            }
            preview["blockingReasons"] = blockingJson;
            preview["targetNearestOtherNode"] = plan.NearestOtherNode != null
                ? (object)new
                {
                    entity = RailEntityJson(plan.NearestOtherNode.Entity),
                    distance = fmt.F(plan.NearestOtherNodeDistance, "targetNearestOtherNode.distance"),
                    coincides = plan.NearestOtherNodeDistance <= 1e-4f,
                    near = plan.NearestOtherNodeDistance < 0.05f,
                }
                : null;
            preview["notWritten"] = new[]
            {
                "Curve.m_Length (stored value kept unchanged)",
                "Node.m_Rotation",
                "Edge.m_Start/m_End",
                "ConnectedEdge buffer",
                "SubLane / lane entities",
                "Aggregated / aggregate entities (only dirtied)",
                "any other entity not listed in dirtyToAdd",
            };
            preview["rebuild"] = new
            {
                required = true,
                requiredFrames = RailMoveRequiredSettleFrames,
                frameIndexNow = fmt.FrameIndex,
                note = "native systems (NodeAlignSystem / GeometrySystem / LaneSystem / AggregateSystem) rebuild on subsequent unpaused frames",
            };
            preview["note"] = "dry run only: nothing was written. Moving a node does not weld or merge nodes/edges.";
            return preview;
        }

        // ---------------------------------------------------------------------------------------
        // POST /rail/node/move
        // ---------------------------------------------------------------------------------------
        private BridgeResponse RailMoveNode(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.Ordinal))
            {
                return RailMoveError(405, "METHOD_NOT_ALLOWED", "/rail/node/move requires POST");
            }
            if (!TryGetCity(out _, out BridgeResponse _))
            {
                return RailCityError();
            }
            JObject body = RailMoveParseJsonBody(request, out BridgeResponse bodyError);
            if (bodyError != null)
            {
                return bodyError;
            }

            // ---- dryRun (default true) and confirm (default false) ----
            if (!RailMoveReadBool(request, body, "dryRun", true, out bool dryRun, out string boolError))
            {
                return RailMoveError(400, "BAD_REQUEST", boolError);
            }
            if (!RailMoveReadBool(request, body, "confirm", false, out bool confirm, out boolError))
            {
                return RailMoveError(400, "BAD_REQUEST", boolError);
            }
            if (!dryRun && !confirm)
            {
                return RailMoveError(400, "CONFIRM_REQUIRED",
                    "apply requires dryRun=false AND confirm=true; nothing was written (dryRun defaults to true)");
            }

            // ---- node reference ----
            if (!RailMoveReadString(request, body, "node", out string nodeRaw, out string stringError))
            {
                return RailMoveError(400, "BAD_REQUEST", stringError);
            }
            Entity requested;
            if (!string.IsNullOrWhiteSpace(nodeRaw))
            {
                if (!TryParseEntityRef(nodeRaw, out requested))
                {
                    return RailMoveError(400, "BAD_REQUEST", "node must be 'index:version' (Entity.Index:Entity.Version from GET /rail/graph)");
                }
            }
            else
            {
                if (!RailMoveReadNumber(request, body, "index", out bool hasIndex, out double indexRaw, out string numError))
                {
                    return RailMoveError(400, "BAD_REQUEST", numError);
                }
                if (!RailMoveReadNumber(request, body, "version", out bool hasVersion, out double versionRaw, out numError))
                {
                    return RailMoveError(400, "BAD_REQUEST", numError);
                }
                if (!hasIndex && !hasVersion)
                {
                    return RailMoveError(400, "BAD_REQUEST", "node is required as 'index:version' (or index + version)");
                }
                if (!hasIndex || !hasVersion)
                {
                    return RailMoveError(400, "BAD_REQUEST", "provide both index and version when not using node=index:version");
                }
                if (!RailMoveFinite(indexRaw) || !RailMoveFinite(versionRaw) || Math.Floor(indexRaw) != indexRaw || Math.Floor(versionRaw) != versionRaw
                    || indexRaw < int.MinValue || indexRaw > int.MaxValue || versionRaw < int.MinValue || versionRaw > int.MaxValue)
                {
                    return RailMoveError(400, "BAD_REQUEST", "index and version must be integers");
                }
                requested = new Entity { Index = (int)indexRaw, Version = (int)versionRaw };
            }

            // ---- numeric parameters ----
            var numberKeys = new[] { "x", "y", "z", "dx", "dy", "dz", "expectX", "expectY", "expectZ" };
            var numberValues = new double[numberKeys.Length];
            var numberPresent = new bool[numberKeys.Length];
            for (int i = 0; i < numberKeys.Length; i++)
            {
                if (!RailMoveReadNumber(request, body, numberKeys[i], out numberPresent[i], out numberValues[i], out string numberError))
                {
                    return RailMoveError(400, "BAD_REQUEST", numberError);
                }
                if (numberPresent[i] && (!RailMoveFinite(numberValues[i]) || numberValues[i] > float.MaxValue || numberValues[i] < -float.MaxValue))
                {
                    return RailMoveError(400, "NON_FINITE_VALUE", numberKeys[i] + " must be a finite number in float range");
                }
            }
            bool hasX = numberPresent[0], hasY = numberPresent[1], hasZ = numberPresent[2];
            bool hasDx = numberPresent[3], hasDy = numberPresent[4], hasDz = numberPresent[5];
            bool hasExpectX = numberPresent[6], hasExpectY = numberPresent[7], hasExpectZ = numberPresent[8];

            if (!RailMoveReadString(request, body, "mode", out string modeRaw, out stringError))
            {
                return RailMoveError(400, "BAD_REQUEST", stringError);
            }
            bool anySet = hasX || hasY || hasZ;
            bool anyDelta = hasDx || hasDy || hasDz;
            if (anySet && anyDelta)
            {
                return RailMoveError(400, "BAD_REQUEST", "provide either x,y,z (absolute target) or dx,dy,dz (delta), not both");
            }
            if (!anySet && !anyDelta)
            {
                return RailMoveError(400, "BAD_REQUEST", "provide x,y,z (absolute target) or dx,dy,dz (delta)");
            }
            string mode = string.IsNullOrWhiteSpace(modeRaw) ? (anySet ? "set" : "translate") : modeRaw.Trim().ToLowerInvariant();
            if (mode != "set" && mode != "translate")
            {
                return RailMoveError(400, "BAD_REQUEST", "mode must be 'translate' or 'set'");
            }
            if (mode == "set" && !anySet)
            {
                return RailMoveError(400, "BAD_REQUEST", "mode=set requires x,y,z");
            }
            if (mode == "translate" && !anyDelta)
            {
                return RailMoveError(400, "BAD_REQUEST", "mode=translate requires dx,dy,dz");
            }
            if (mode == "set" && !(hasX && hasY && hasZ))
            {
                return RailMoveError(400, "BAD_REQUEST", "provide x,y,z together (absolute target)");
            }
            if (mode == "translate" && !(hasDx && hasDy && hasDz))
            {
                return RailMoveError(400, "BAD_REQUEST", "provide dx,dy,dz together (translation delta)");
            }

            // ---- entity resolution + version distinction ----
            RailSnapshot snapshot = null;
            if (!EntityManager.Exists(requested))
            {
                snapshot = BuildRailSnapshot(false);
                RailNodeInfo sameIndex = snapshot.Nodes.FirstOrDefault(n => n.Entity.Index == requested.Index);
                if (sameIndex != null)
                {
                    return RailMoveError(409, "NODE_VERSION_MISMATCH",
                        "a rail node exists at index " + requested.Index + " but with a different Entity.Version; re-GET /rail/graph and use the current index:version",
                        new { requested = RailEntityJson(requested), current = RailEntityJson(sameIndex.Entity) }, snapshot.FrameIndex);
                }
                return RailMoveError(404, "NODE_NOT_FOUND",
                    "node " + RailEntityText(requested) + " does not exist (stale or wrong index:version)",
                    new { node = RailEntityJson(requested) }, snapshot.FrameIndex);
            }
            if (!EntityManager.HasComponent<Game.Net.Node>(requested))
            {
                return RailMoveError(404, "NODE_NOT_FOUND",
                    "entity " + RailEntityText(requested) + " exists but has no Game.Net.Node component",
                    new { node = RailEntityJson(requested) });
            }

            // ---- node state flags (pure rail node only) ----
            var nodeFlagReasons = new List<string>();
            if (EntityManager.HasComponent<Game.Tools.Temp>(requested)) nodeFlagReasons.Add("temp");
            if (EntityManager.HasComponent<Game.Common.Deleted>(requested)) nodeFlagReasons.Add("deleted");
            if (EntityManager.HasComponent<Game.Tools.Hidden>(requested)) nodeFlagReasons.Add("hidden");
            if (EntityManager.HasComponent<Game.Objects.OutsideConnection>(requested) || EntityManager.HasComponent<Game.Net.OutsideConnection>(requested)) nodeFlagReasons.Add("outsideConnection");
            if (EntityManager.HasComponent<Game.Objects.Attached>(requested)
                && !EntityManager.GetComponentData<Game.Objects.Attached>(requested).m_Parent.Equals(Entity.Null)) nodeFlagReasons.Add("attachedToParent");
            Game.Net.Node oldNode = EntityManager.GetComponentData<Game.Net.Node>(requested);
            if (!RailMoveFinite(oldNode.m_Position)) nodeFlagReasons.Add("nonFinitePosition");
            if (!RailMoveFinite(oldNode.m_Rotation.value)) nodeFlagReasons.Add("nonFiniteRotation");
            if (nodeFlagReasons.Count > 0)
            {
                return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS",
                    "node " + RailEntityText(requested) + " has state not supported by v1 move: " + string.Join(", ", nodeFlagReasons),
                    new { node = RailEntityJson(requested), reasons = nodeFlagReasons });
            }

            // ---- target position ----
            float3 oldPos = oldNode.m_Position;
            float3 target;
            float3 delta;
            if (mode == "translate")
            {
                delta = new float3((float)numberValues[3], (float)numberValues[4], (float)numberValues[5]);
                target = oldPos + delta;
            }
            else
            {
                target = new float3((float)numberValues[0], (float)numberValues[1], (float)numberValues[2]);
                delta = target - oldPos;
            }
            if (!RailMoveFinite(target) || !RailMoveFinite(delta))
            {
                return RailMoveError(400, "NON_FINITE_VALUE", "target position or delta is not finite after float conversion");
            }
            double moveDistance = Math.Sqrt((double)delta.x * delta.x + (double)delta.y * delta.y + (double)delta.z * delta.z);
            float verticalDelta = delta.y;
            if (moveDistance > RailMoveMaxMeters)
            {
                return RailMoveError(422, "MOVE_TOO_LARGE",
                    "move distance " + moveDistance.ToString("0.###", CultureInfo.InvariantCulture) + " m exceeds the v1 limit of " + RailMoveMaxMeters + " m; nothing was written",
                    new { moveDistance, maxMoveMeters = RailMoveMaxMeters });
            }
            if (Math.Abs((double)delta.y) > RailMoveMaxVerticalDelta)
            {
                return RailMoveError(422, "VERTICAL_LIMIT_EXCEEDED",
                    "|dy| = " + Math.Abs((double)delta.y).ToString("0.###", CultureInfo.InvariantCulture) + " m exceeds the v1 limit of " + RailMoveMaxVerticalDelta + " m; nothing was written",
                    new { verticalDelta, maxVerticalDelta = RailMoveMaxVerticalDelta });
            }
            if (moveDistance < RailMoveMinDistanceMeters)
            {
                return RailMoveError(422, "NO_OP_MOVE",
                    "move distance " + moveDistance.ToString("0.######", CultureInfo.InvariantCulture) + " m is below " + RailMoveMinDistanceMeters + " m; nothing was written",
                    new { moveDistance, minDistanceMeters = RailMoveMinDistanceMeters });
            }

            // ---- optional concurrency preconditions on the node position ----
            var expectFailures = new List<object>();
            if (hasExpectX && Math.Abs((double)oldPos.x - numberValues[6]) > RailMoveExpectToleranceMeters)
            {
                expectFailures.Add(new { axis = "x", actual = oldPos.x, expected = numberValues[6] });
            }
            if (hasExpectY && Math.Abs((double)oldPos.y - numberValues[7]) > RailMoveExpectToleranceMeters)
            {
                expectFailures.Add(new { axis = "y", actual = oldPos.y, expected = numberValues[7] });
            }
            if (hasExpectZ && Math.Abs((double)oldPos.z - numberValues[8]) > RailMoveExpectToleranceMeters)
            {
                expectFailures.Add(new { axis = "z", actual = oldPos.z, expected = numberValues[8] });
            }
            if (expectFailures.Count > 0)
            {
                return RailMoveError(409, "PRECONDITION_FAILED",
                    "current Node.m_Position does not match expectX/expectY/expectZ (tolerance 1e-3 m); nothing was written",
                    new { failed = expectFailures, actualPosition = new { x = oldPos.x, y = oldPos.y, z = oldPos.z }, toleranceMeters = RailMoveExpectToleranceMeters });
            }

            // ---- all-or-nothing incident edge precheck (read-only) ----
            if (!EntityManager.HasBuffer<Game.Net.ConnectedEdge>(requested))
            {
                return RailMoveError(422, "NO_INCIDENT_EDGES", "node " + RailEntityText(requested) + " has no ConnectedEdge buffer; nothing was written",
                    new { node = RailEntityJson(requested) });
            }
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            var incidentRecords = new List<RailMoveEdgeRecord>();
            var seenEdges = new HashSet<Entity>();
            var bufferEntities = new List<Entity>();
            DynamicBuffer<Game.Net.ConnectedEdge> connected = EntityManager.GetBuffer<Game.Net.ConnectedEdge>(requested, isReadOnly: true);
            for (int i = 0; i < connected.Length; i++)
            {
                Entity edgeEntity = connected[i].m_Edge;
                bufferEntities.Add(edgeEntity);
                if (!seenEdges.Add(edgeEntity))
                {
                    return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS", "node ConnectedEdge buffer contains duplicate edge " + RailEntityText(edgeEntity) + "; refusing to move",
                        new { node = RailEntityJson(requested), reasons = new[] { "duplicate_connected_edge" }, edge = RailEntityJson(edgeEntity) });
                }
                if (!EntityManager.Exists(edgeEntity) || !EntityManager.HasComponent<Game.Net.Edge>(edgeEntity))
                {
                    return RailMoveError(422, "NON_RAIL_INCIDENT", "ConnectedEdge entry " + RailEntityText(edgeEntity) + " is not an existing Edge; refusing to move",
                        new { edge = RailEntityJson(edgeEntity), reason = "missing_edge" });
                }
                Game.Net.Edge edgeValue = EntityManager.GetComponentData<Game.Net.Edge>(edgeEntity);
                bool atStart = edgeValue.m_Start.Equals(requested);
                bool atEnd = edgeValue.m_End.Equals(requested);
                if (!atStart && !atEnd)
                {
                    return RailMoveError(422, "NON_RAIL_INCIDENT", "ConnectedEdge entry " + RailEntityText(edgeEntity) + " does not reference this node; refusing to move",
                        new { edge = RailEntityJson(edgeEntity), reason = "edge_not_incident" });
                }
                if (EntityManager.HasComponent<Game.Tools.Temp>(edgeEntity) || EntityManager.HasComponent<Game.Common.Deleted>(edgeEntity))
                {
                    return RailMoveError(422, "EDGE_TEMP_OR_DELETED", "incident edge " + RailEntityText(edgeEntity) + " is Temp or Deleted; nothing was written",
                        new { edge = RailEntityJson(edgeEntity) });
                }
                string prefabName = null;
                PrefabBase prefab = null;
                if (EntityManager.HasComponent<PrefabRef>(edgeEntity))
                {
                    try
                    {
                        prefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(edgeEntity).m_Prefab);
                        prefabName = prefab != null ? prefab.name : null;
                    }
                    catch
                    {
                        prefab = null;
                    }
                }
                if (EntityManager.HasComponent<Game.Common.Owner>(edgeEntity))
                {
                    return RailMoveError(422, "NON_RAIL_INCIDENT", "incident edge " + RailEntityText(edgeEntity) + " is owned by a building/asset (Owner); v1 never touches owned or station-internal tracks",
                        new { edge = RailEntityJson(edgeEntity), prefab = prefabName, reason = "owned_by_building_or_asset" });
                }
                if (prefab == null || !RailIsTrackPrefab(prefab))
                {
                    return RailMoveError(422, "NON_RAIL_INCIDENT", "incident edge " + RailEntityText(edgeEntity) + " is not a Train Track prefab (found '" + (prefabName ?? "<unknown>") + "'); nothing was written",
                        new { edge = RailEntityJson(edgeEntity), prefab = prefabName, reason = "not_rail_track" });
                }
                if (!RailIsMoveAllowedPrefab(prefab))
                {
                    return RailMoveError(422, "NON_RAIL_INCIDENT", "incident edge " + RailEntityText(edgeEntity) + " is '" + prefabName + "', which is outside the v1 move allowlist (Double Train Track, Twoway Train Track only); nothing was written",
                        new { edge = RailEntityJson(edgeEntity), prefab = prefabName, reason = "prefab_not_allowed_for_move", allowedPrefabs = RailMoveAllowedPrefabs });
                }
                if (atStart && atEnd)
                {
                    return RailMoveError(422, "LOOP_EDGE_UNSUPPORTED", "incident edge " + RailEntityText(edgeEntity) + " is a self-loop (m_Start == m_End); nothing was written",
                        new { edge = RailEntityJson(edgeEntity) });
                }
                if (!EntityManager.HasComponent<Game.Net.Curve>(edgeEntity))
                {
                    return RailMoveError(422, "EDGE_MISSING_CURVE", "incident edge " + RailEntityText(edgeEntity) + " has no Curve component; nothing was written",
                        new { edge = RailEntityJson(edgeEntity) });
                }
                Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(edgeEntity);
                Entity otherNode = atStart ? edgeValue.m_End : edgeValue.m_Start;
                if (!EntityManager.Exists(otherNode) || !EntityManager.HasComponent<Game.Net.Node>(otherNode))
                {
                    return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS", "far endpoint " + RailEntityText(otherNode) + " of incident edge " + RailEntityText(edgeEntity) + " does not exist or has no Node component; nothing was written",
                        new { node = RailEntityJson(requested), reasons = new[] { "other_node_missing" }, edge = RailEntityJson(edgeEntity), otherNode = RailEntityJson(otherNode) });
                }
                if (EntityManager.HasComponent<Game.Tools.Temp>(otherNode) || EntityManager.HasComponent<Game.Common.Deleted>(otherNode))
                {
                    return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS", "far endpoint " + RailEntityText(otherNode) + " of incident edge " + RailEntityText(edgeEntity) + " is Temp or Deleted; nothing was written",
                        new { node = RailEntityJson(requested), reasons = new[] { "other_node_temp_or_deleted" }, edge = RailEntityJson(edgeEntity), otherNode = RailEntityJson(otherNode) });
                }
                var record = new RailMoveEdgeRecord
                {
                    Edge = edgeEntity,
                    PrefabName = prefab.name,
                    Role = atStart ? "start" : "end",
                    EdgeValue = edgeValue,
                    OldBezier = curve.m_Bezier,
                    OldCurveLength = curve.m_Length,
                    OtherNode = otherNode,
                    HasSubLane = EntityManager.HasBuffer<Game.Net.SubLane>(edgeEntity),
                    HasAggregated = EntityManager.HasComponent<Game.Net.Aggregated>(edgeEntity),
                };
                if (record.HasSubLane)
                {
                    record.SublaneCount = EntityManager.GetBuffer<Game.Net.SubLane>(edgeEntity, isReadOnly: true).Length;
                }
                if (record.HasAggregated)
                {
                    record.Aggregate = EntityManager.GetComponentData<Game.Net.Aggregated>(edgeEntity).m_Aggregate;
                }
                incidentRecords.Add(record);
            }
            if (incidentRecords.Count == 0)
            {
                return RailMoveError(422, "NO_INCIDENT_EDGES", "node " + RailEntityText(requested) + " has no ConnectedEdge entries; nothing was written",
                    new { node = RailEntityJson(requested) });
            }
            if (incidentRecords.Count > RailMoveMaxRailDegree)
            {
                return RailMoveError(422, "UNSUPPORTED_JUNCTION",
                    "node " + RailEntityText(requested) + " has rail degree " + incidentRecords.Count + "; v1 only moves degree 1 or 2 nodes (max " + RailMoveMaxRailDegree + "); nothing was written",
                    new { node = RailEntityJson(requested), railDegree = incidentRecords.Count, maxRailDegree = RailMoveMaxRailDegree });
            }
            incidentRecords.Sort((a, b) => RailEntityCompare(a.Edge, b.Edge));

            if (snapshot == null)
            {
                snapshot = BuildRailSnapshot(false);
            }
            RailNodeInfo nodeInfo;
            if (!snapshot.NodeByEntity.TryGetValue(requested, out nodeInfo))
            {
                return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS",
                    "node " + RailEntityText(requested) + " is not part of the placed railway snapshot (its edges are not placed, non-owned Train Track segments); nothing was written",
                    new { node = RailEntityJson(requested), reasons = new[] { "node_not_in_placed_rail_snapshot" } });
            }
            var snapshotEdgeSet = new HashSet<Entity>(nodeInfo.IncidentRailEdges);
            var bufferEdgeSet = new HashSet<Entity>(incidentRecords.Select(r => r.Edge));
            if (!nodeInfo.ConnectedNodeMatch || !snapshotEdgeSet.SetEquals(bufferEdgeSet) || nodeInfo.RailDegree != incidentRecords.Count)
            {
                return RailMoveError(422, "UNSUPPORTED_NODE_FLAGS",
                    "node " + RailEntityText(requested) + " has inconsistent rail topology (ConnectedEdge buffer vs Edge.m_Start/m_End); nothing was written",
                    new { node = RailEntityJson(requested), reasons = new[] { "topology_inconsistent" }, connectedNodeMatch = nodeInfo.ConnectedNodeMatch, snapshotRailDegree = nodeInfo.RailDegree, bufferEdgeCount = incidentRecords.Count });
            }

            // ---- geometry plan (pure in-memory computation, still no writes) ----
            var warnings = new List<string>();
            var blocking = new List<RailMoveBlockingReason>();
            Action<string> addWarning = code =>
            {
                if (!warnings.Contains(code))
                {
                    warnings.Add(code);
                }
            };
            Action<string, string, object> addBlocking = (code, message, detail) =>
            {
                blocking.Add(new RailMoveBlockingReason { Code = code, Message = message, Detail = detail });
                addWarning(code);
            };
            if (incidentRecords.Count == 1)
            {
                addWarning("LOW_DEGREE_ONE");
            }
            float maxDeviationBefore = 0f;
            float maxDeviationAfter = 0f;
            float3 sumBefore = float3.zero;
            float3 sumAfter = float3.zero;
            foreach (RailMoveEdgeRecord record in incidentRecords)
            {
                Bezier4x3 oldBezier = record.OldBezier;
                Bezier4x3 newBezier = oldBezier;
                if (record.Role == "start")
                {
                    newBezier.a = oldBezier.a + delta;
                    newBezier.b = oldBezier.b + delta;
                    record.NearEndpointRole = "a";
                    record.NearHandleRole = "b";
                    record.FarEndpointRole = "d";
                    record.FarHandleRole = "c";
                    record.NearEndpointBefore = oldBezier.a;
                    record.NearEndpointAfter = newBezier.a;
                    record.NearHandleBefore = oldBezier.b;
                    record.NearHandleAfter = newBezier.b;
                    record.FarEndpointPosition = oldBezier.d;
                    record.FarHandlePosition = oldBezier.c;
                    record.FarEndpointUnchanged = newBezier.d.Equals(oldBezier.d);
                    record.FarHandleUnchanged = newBezier.c.Equals(oldBezier.c);
                }
                else
                {
                    newBezier.d = oldBezier.d + delta;
                    newBezier.c = oldBezier.c + delta;
                    record.NearEndpointRole = "d";
                    record.NearHandleRole = "c";
                    record.FarEndpointRole = "a";
                    record.FarHandleRole = "b";
                    record.NearEndpointBefore = oldBezier.d;
                    record.NearEndpointAfter = newBezier.d;
                    record.NearHandleBefore = oldBezier.c;
                    record.NearHandleAfter = newBezier.c;
                    record.FarEndpointPosition = oldBezier.a;
                    record.FarHandlePosition = oldBezier.b;
                    record.FarEndpointUnchanged = newBezier.a.Equals(oldBezier.a);
                    record.FarHandleUnchanged = newBezier.b.Equals(oldBezier.b);
                }
                record.NewBezier = newBezier;
                record.EndpointDeviationBefore = math.distance(oldPos, record.NearEndpointBefore);
                record.EndpointDeviationAfter = math.distance(target, record.NearEndpointAfter);
                record.BeforeRecomputedLength = MathUtils.Length(oldBezier);
                record.NewRecomputedLength = MathUtils.Length(newBezier);
                record.LengthDelta = record.NewRecomputedLength - record.BeforeRecomputedLength;
                sumBefore += record.NearEndpointBefore;
                sumAfter += record.NearEndpointAfter;
                maxDeviationBefore = Math.Max(maxDeviationBefore, record.EndpointDeviationBefore);
                maxDeviationAfter = Math.Max(maxDeviationAfter, record.EndpointDeviationAfter);

                bool finite = RailMoveFinite(oldBezier) && RailMoveFinite(newBezier)
                    && RailMoveFinite(record.EndpointDeviationBefore) && RailMoveFinite(record.EndpointDeviationAfter)
                    && RailMoveFinite(record.BeforeRecomputedLength) && RailMoveFinite(record.NewRecomputedLength) && RailMoveFinite(record.LengthDelta);
                if (!finite)
                {
                    addBlocking("NON_FINITE_GEOMETRY", "incident edge " + RailEntityText(record.Edge) + " has non-finite Bezier or length values; refusing to move",
                        new { edge = RailEntityJson(record.Edge), role = record.Role });
                }
                if (record.EndpointDeviationBefore > RailMoveAlignToleranceMeters || record.EndpointDeviationAfter > RailMoveAlignToleranceMeters)
                {
                    addBlocking("CURVE_ENDPOINT_MISALIGNED",
                        "Node.m_Position and the node-side Bezier endpoint of incident edge " + RailEntityText(record.Edge)
                        + " differ by " + record.EndpointDeviationBefore.ToString("0.####", CultureInfo.InvariantCulture)
                        + " m before / " + record.EndpointDeviationAfter.ToString("0.####", CultureInfo.InvariantCulture)
                        + " m after the rigid delta shift (tolerance " + RailMoveAlignToleranceMeters + " m); the shift preserves the mismatch and native NodeAlignSystem would pull the node away from the target, so this node is not moved (t4 O2 guard)",
                        new
                        {
                            edge = RailEntityJson(record.Edge),
                            role = record.Role,
                            nearEndpointRole = record.NearEndpointRole,
                            nodePosition = fmtV(oldPos),
                            nearEndpointBefore = fmtV(record.NearEndpointBefore),
                            nearEndpointAfter = fmtV(record.NearEndpointAfter),
                            endpointDeviationBefore = record.EndpointDeviationBefore,
                            endpointDeviationAfter = record.EndpointDeviationAfter,
                            toleranceMeters = RailMoveAlignToleranceMeters,
                        });
                }
                if (record.HasAggregated)
                {
                    addWarning("AGGREGATED_INCIDENT");
                }
                if (record.HasSubLane)
                {
                    addWarning("SUBLANES_PRESENT");
                }
                if (record.BeforeRecomputedLength > 1e-6f && Math.Abs(record.LengthDelta) / record.BeforeRecomputedLength > RailMoveSteepLengthRatio)
                {
                    addWarning("STEEP_OR_TWISTED");
                }
            }
            float countF = incidentRecords.Count;
            float3 averageBefore = sumBefore / countF;
            float3 averageAfter = sumAfter / countF;
            float3 predictedPull = averageBefore - oldPos;
            float predictedPullDistance = math.length(predictedPull);
            bool predictedStable = predictedPullDistance <= RailMoveAlignToleranceMeters;
            bool aligned = maxDeviationBefore <= RailMoveAlignToleranceMeters && maxDeviationAfter <= RailMoveAlignToleranceMeters;
            if (!predictedStable)
            {
                addBlocking("NODE_ALIGN_DRIFT",
                    "average incident Bezier endpoint differs from Node.m_Position by " + predictedPullDistance.ToString("0.####", CultureInfo.InvariantCulture)
                    + " m; NodeAlignSystem would pull the node away from the requested target on later unpaused frames (t4 O2 guard), so this node is not moved",
                    new
                    {
                        nodePositionBefore = fmtV(oldPos),
                        target = fmtV(target),
                        averageEndpointBefore = fmtV(averageBefore),
                        averageEndpointAfter = fmtV(averageAfter),
                        predictedPull = fmtV(predictedPull),
                        predictedPullDistance,
                        toleranceMeters = RailMoveAlignToleranceMeters,
                    });
            }
            var alignment = new RailMoveAlignment
            {
                ToleranceMeters = RailMoveAlignToleranceMeters,
                MaxEndpointDeviationBefore = maxDeviationBefore,
                MaxEndpointDeviationAfter = maxDeviationAfter,
                AverageEndpointBefore = averageBefore,
                AverageEndpointAfter = averageAfter,
                NodeAlignPredictedPosition = averageAfter,
                PredictedPull = predictedPull,
                PredictedPullDistance = predictedPullDistance,
                Aligned = aligned,
                PredictedStable = predictedStable,
                Note = "Node.m_Position is compared with every incident Bezier endpoint before/after the rigid delta shift; NodeAlignSystem averages incident curve endpoints on rebuild, so misaligned nodes are reported as blocked and never applied (t4 O2).",
            };

            // ---- NodeGeometry / Elevation new values (in memory) ----
            bool hasNodeGeometry = EntityManager.HasComponent<Game.Net.NodeGeometry>(requested);
            Game.Net.NodeGeometry oldNodeGeometry = default;
            Game.Net.NodeGeometry newNodeGeometry = default;
            if (hasNodeGeometry)
            {
                oldNodeGeometry = EntityManager.GetComponentData<Game.Net.NodeGeometry>(requested);
                newNodeGeometry = oldNodeGeometry;
                newNodeGeometry.m_Bounds.min = oldNodeGeometry.m_Bounds.min + delta;
                newNodeGeometry.m_Bounds.max = oldNodeGeometry.m_Bounds.max + delta;
                newNodeGeometry.m_Offset = oldNodeGeometry.m_Offset + delta.y;
                if (!RailMoveNodeGeometryFinite(oldNodeGeometry) || !RailMoveNodeGeometryFinite(newNodeGeometry))
                {
                    addBlocking("NON_FINITE_GEOMETRY", "NodeGeometry of node " + RailEntityText(requested) + " contains non-finite values; refusing to move",
                        new { node = RailEntityJson(requested) });
                }
            }
            bool hasElevation = EntityManager.HasComponent<Game.Net.Elevation>(requested);
            float2 oldElevation = default;
            float2 newElevation = default;
            if (hasElevation)
            {
                oldElevation = EntityManager.GetComponentData<Game.Net.Elevation>(requested).m_Elevation;
                newElevation = new float2(oldElevation.x + delta.y, oldElevation.y + delta.y);
                if (!RailMoveFinite(oldElevation.x) || !RailMoveFinite(oldElevation.y) || !RailMoveFinite(newElevation.x) || !RailMoveFinite(newElevation.y))
                {
                    addBlocking("NON_FINITE_GEOMETRY", "Elevation of node " + RailEntityText(requested) + " contains non-finite values; refusing to move",
                        new { node = RailEntityJson(requested) });
                }
            }

            // ---- other endpoints / aggregates / dirty set ----
            var otherNodes = new List<Entity>();
            var seenOther = new HashSet<Entity>();
            foreach (RailMoveEdgeRecord record in incidentRecords)
            {
                if (seenOther.Add(record.OtherNode))
                {
                    otherNodes.Add(record.OtherNode);
                }
            }
            otherNodes.Sort(RailEntityCompare);
            var aggregates = new List<Entity>();
            var seenAggregate = new HashSet<Entity>();
            foreach (RailMoveEdgeRecord record in incidentRecords)
            {
                if (!record.HasAggregated)
                {
                    continue;
                }
                if (record.Aggregate.Equals(Entity.Null) || !EntityManager.Exists(record.Aggregate))
                {
                    addBlocking("AGGREGATE_MISSING", "incident edge " + RailEntityText(record.Edge) + " carries Aggregated but its m_Aggregate "
                        + RailEntityText(record.Aggregate) + " is Null or does not exist; refusing to move",
                        new { edge = RailEntityJson(record.Edge), aggregate = RailEntityJson(record.Aggregate) });
                    continue;
                }
                if (EntityManager.HasComponent<Game.Tools.Temp>(record.Aggregate) || EntityManager.HasComponent<Game.Common.Deleted>(record.Aggregate))
                {
                    addBlocking("AGGREGATE_UNSUPPORTED_STATE", "aggregate " + RailEntityText(record.Aggregate) + " referenced by incident edge "
                        + RailEntityText(record.Edge) + " is Temp or Deleted; refusing to move",
                        new { edge = RailEntityJson(record.Edge), aggregate = RailEntityJson(record.Aggregate) });
                    continue;
                }
                if (seenAggregate.Add(record.Aggregate))
                {
                    aggregates.Add(record.Aggregate);
                }
            }
            aggregates.Sort(RailEntityCompare);
            List<RailMoveDirtyInfo> dirty = RailMoveBuildDirtyInfo(requested, incidentRecords, otherNodes, aggregates);

            // ---- nearest other rail node to the target (warning only, never a weld) ----
            RailNodeInfo nearestOther = null;
            float nearestDistance = float.MaxValue;
            foreach (RailNodeInfo candidate in snapshot.Nodes)
            {
                if (candidate.Entity.Equals(requested) || candidate.HasTemp || candidate.HasDeleted)
                {
                    continue;
                }
                float d = math.distance(target, candidate.Position);
                if (d < nearestDistance)
                {
                    nearestDistance = d;
                    nearestOther = candidate;
                }
            }
            if (nearestOther != null)
            {
                if (nearestDistance <= 1e-4f)
                {
                    addWarning("TARGET_COINCIDES_WITH_OTHER_NODE");
                }
                else if (nearestDistance < 0.05f)
                {
                    addWarning("TARGET_NEAR_OTHER_COMPONENT");
                }
            }

            var plan = new RailMovePlan
            {
                Snapshot = snapshot,
                NodeInfo = nodeInfo,
                Node = requested,
                OldNode = oldNode,
                OldPosition = oldPos,
                Target = target,
                Delta = delta,
                MoveDistance = moveDistance,
                VerticalDelta = verticalDelta,
                NodeGeometryPresent = hasNodeGeometry,
                OldNodeGeometry = oldNodeGeometry,
                NewNodeGeometry = newNodeGeometry,
                ElevationPresent = hasElevation,
                OldElevation = oldElevation,
                NewElevation = newElevation,
                Edges = incidentRecords,
                OtherNodes = otherNodes,
                Aggregates = aggregates,
                ConnectedEdgeBuffer = bufferEntities,
                Dirty = dirty,
                Warnings = warnings,
                BlockingReasons = blocking,
                Alignment = alignment,
                NearestOtherNode = nearestOther,
                NearestOtherNodeDistance = nearestDistance,
                RailDegree = incidentRecords.Count,
            };

            // ===================================================================================
            // dryRun: return the preview. Nothing below this point runs for dryRun.
            // ===================================================================================
            if (dryRun)
            {
                Dictionary<string, object> preview = RailMovePreviewJson(plan);
                var response = new Dictionary<string, object>();
                response["ok"] = true;
                response["dryRun"] = true;
                response["applied"] = false;
                response["wouldApply"] = blocking.Count == 0;
                response["applyBlocked"] = blocking.Count > 0;
                foreach (KeyValuePair<string, object> pair in preview)
                {
                    response[pair.Key] = pair.Value;
                }
                response["note"] = "dry run only: nothing was written. Moving a node does not weld or merge nodes/edges.";
                return BridgeResponse.Json(response);
            }

            // ===================================================================================
            // apply path: confirm already verified above. Refuse if the geometry precheck blocked.
            // ===================================================================================
            if (blocking.Count > 0)
            {
                Dictionary<string, object> preview = RailMovePreviewJson(plan);
                RailMoveBlockingReason first = blocking[0];
                return RailMoveError(422, first.Code, first.Message, new
                {
                    applied = false,
                    dryRun = false,
                    blockingReasons = preview["blockingReasons"],
                    warnings = plan.Warnings,
                    alignment = preview["alignment"],
                    node = preview["node"],
                    incidentEdges = preview["incidentEdges"],
                    note = "apply refused by precheck; nothing was written",
                });
            }

            var entry = new RailMoveJournalEntry
            {
                CreatedFrameIndex = snapshot.FrameIndex,
                State = "applied",
                CityName = snapshot.CityName,
                Node = requested,
                OldNode = oldNode,
                OldPosition = oldPos,
                NewPosition = target,
                OldRotation = oldNode.m_Rotation,
                NodeGeometryPresent = hasNodeGeometry,
                OldNodeGeometry = oldNodeGeometry,
                NewNodeGeometry = newNodeGeometry,
                ElevationPresent = hasElevation,
                OldElevation = oldElevation,
                NewElevation = newElevation,
                Edges = incidentRecords,
                OtherNodes = otherNodes,
                Aggregates = aggregates,
                ConnectedEdgeBuffer = bufferEntities,
                RailDegree = incidentRecords.Count,
            };

            try
            {
                // 1. incident curves: near endpoint + adjacent handle += delta; stored m_Length value kept as-is.
                foreach (RailMoveEdgeRecord record in entry.Edges)
                {
                    Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(record.Edge);
                    curve.m_Bezier = record.NewBezier;
                    EntityManager.SetComponentData<Game.Net.Curve>(record.Edge, curve);
                }
                // 2. node position (rotation not written).
                Game.Net.Node nodeValue = oldNode;
                nodeValue.m_Position = target;
                EntityManager.SetComponentData<Game.Net.Node>(requested, nodeValue);
                // 3. NodeGeometry, only if present.
                if (hasNodeGeometry)
                {
                    EntityManager.SetComponentData<Game.Net.NodeGeometry>(requested, newNodeGeometry);
                }
                // 4. Elevation, only if present.
                if (hasElevation)
                {
                    Game.Net.Elevation elevationValue = EntityManager.GetComponentData<Game.Net.Elevation>(requested);
                    elevationValue.m_Elevation = newElevation;
                    EntityManager.SetComponentData<Game.Net.Elevation>(requested, elevationValue);
                }
                // 5. dirty flags last, after all numeric writes.
                RailMoveAddDirtyFlags(dirty);
            }
            catch (Exception e)
            {
                bool rolledBack = RailMoveRollbackApply(entry, dirty);
                return RailMoveError(500, rolledBack ? "APPLY_FAILED_ROLLED_BACK" : "APPLY_FAILED_ROLLBACK_FAILED",
                    rolledBack
                        ? "apply failed (" + e.GetType().Name + ": " + e.Message + "); old source values were written back and re-dirtied, no journal entry was committed"
                        : "apply failed (" + e.GetType().Name + ": " + e.Message + ") AND rollback failed; stop and restore the backup save before further work",
                    new { exception = e.GetType().Name, message = e.Message, rolledBack, journalCommitted = false },
                    snapshot.FrameIndex);
            }

            // Commit the in-memory journal entry only after every write succeeded.
            int sequence = ++RailMoveJournalSequence;
            entry.Id = "railnm-" + sequence.ToString(CultureInfo.InvariantCulture) + "-" + requested.Index.ToString(CultureInfo.InvariantCulture);
            RailMoveJournal.Add(entry);
            while (RailMoveJournal.Count > RailMoveMaxJournalEntries)
            {
                RailMoveJournal.RemoveAt(0);
            }

            Dictionary<string, object> applyPreview = RailMovePreviewJson(plan);
            var applied = new Dictionary<string, object>();
            applied["ok"] = true;
            applied["dryRun"] = false;
            applied["applied"] = true;
            applied["wouldApply"] = true;
            foreach (KeyValuePair<string, object> pair in applyPreview)
            {
                applied[pair.Key] = pair.Value;
            }
            var written = new List<string>
            {
                "Curve.m_Bezier(edges=" + entry.Edges.Count.ToString(CultureInfo.InvariantCulture) + ")",
                "Node.m_Position",
            };
            if (hasNodeGeometry) written.Add("NodeGeometry");
            if (hasElevation) written.Add("Elevation");
            written.Add("flags:Updated,BatchesUpdated");
            applied["journalId"] = entry.Id;
            applied["undoAvailable"] = true;
            applied["written"] = written;
            applied["journal"] = new
            {
                id = entry.Id,
                state = entry.State,
                createdFrameIndex = entry.CreatedFrameIndex,
                capacity = RailMoveMaxJournalEntries,
                entries = RailMoveJournal.Count,
                journalEpoch = RailMoveJournalEpoch,
                clearedOnGamePreloadAndLoadingComplete = true,
                lifecyclePolicy = RailMoveJournalLifecycleNote,
            };
            applied["undoPolicy"] = new
            {
                defaultDryRun = RailMoveUndoDefaultDryRun,
                defaultConfirm = RailMoveUndoDefaultConfirm,
                realUndoRequires = new { dryRun = false, confirm = true },
                note = "POST /rail/node/move/undo without parameters only previews (dryRun defaults to true); real undo requires dryRun=false AND confirm=true.",
            };
            applied["rebuild"] = new
            {
                required = true,
                requiredFrames = RailMoveRequiredSettleFrames,
                frameIndexAtApply = snapshot.FrameIndex,
                next = "unpause >=3 sim frames (e.g. /sim/control speed>0), then GET /rail/graph and compare; POST /rail/node/move/undo previews by default (dryRun=true); real undo requires dryRun=false AND confirm=true",
            };
            applied["note"] = "moved a single rail node only; entity IDs, ConnectedEdge buffers and topology were NOT modified; no weld performed";
            return BridgeResponse.Json(applied);
        }

        // Local helper used only inside blocking detail construction above (float3 -> JSON-safe plain object).
        private static object fmtV(float3 value)
        {
            return new
            {
                x = RailMoveFinite(value.x) ? (float?)value.x : null,
                y = RailMoveFinite(value.y) ? (float?)value.y : null,
                z = RailMoveFinite(value.z) ? (float?)value.z : null,
            };
        }

        // ---------------------------------------------------------------------------------------
        // Undo staleness verification (read-only)
        // ---------------------------------------------------------------------------------------
        private List<string> RailMoveCollectStaleReasons(RailMoveJournalEntry entry)
        {
            var reasons = new List<string>();
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            string currentCity = World.GetOrCreateSystemManaged<CityConfigurationSystem>().cityName;
            if (!string.Equals(currentCity ?? "", entry.CityName ?? "", StringComparison.Ordinal))
            {
                reasons.Add("city_changed: journal city '" + (entry.CityName ?? "<null>") + "', current '" + (currentCity ?? "<null>") + "'");
            }
            if (!EntityManager.Exists(entry.Node) || !EntityManager.HasComponent<Game.Net.Node>(entry.Node))
            {
                reasons.Add("node_missing_or_version_changed: " + RailEntityText(entry.Node));
                return reasons;
            }
            if (EntityManager.HasComponent<Game.Tools.Temp>(entry.Node) || EntityManager.HasComponent<Game.Common.Deleted>(entry.Node))
            {
                reasons.Add("node_temp_or_deleted: " + RailEntityText(entry.Node));
            }
            if (EntityManager.HasComponent<Game.Tools.Hidden>(entry.Node)
                || EntityManager.HasComponent<Game.Objects.OutsideConnection>(entry.Node)
                || EntityManager.HasComponent<Game.Net.OutsideConnection>(entry.Node)
                || (EntityManager.HasComponent<Game.Objects.Attached>(entry.Node)
                    && !EntityManager.GetComponentData<Game.Objects.Attached>(entry.Node).m_Parent.Equals(Entity.Null)))
            {
                reasons.Add("node_flags_changed: " + RailEntityText(entry.Node));
            }
            bool hasNodeGeometry = EntityManager.HasComponent<Game.Net.NodeGeometry>(entry.Node);
            if (hasNodeGeometry != entry.NodeGeometryPresent)
            {
                reasons.Add("node_geometry_presence_changed: recorded " + entry.NodeGeometryPresent + ", current " + hasNodeGeometry);
            }
            bool hasElevation = EntityManager.HasComponent<Game.Net.Elevation>(entry.Node);
            if (hasElevation != entry.ElevationPresent)
            {
                reasons.Add("elevation_presence_changed: recorded " + entry.ElevationPresent + ", current " + hasElevation);
            }
            // t11: NodeGeometry / Elevation identity (presence above) AND values must still match the
            // recorded post-apply state. This is deliberately conservative: if native systems or an
            // external edit changed these values, undo cannot prove the old snapshot is still the
            // immediate predecessor, so it refuses with explicit field/value reasons.
            if (hasNodeGeometry && entry.NodeGeometryPresent)
            {
                Game.Net.NodeGeometry geometryNow = EntityManager.GetComponentData<Game.Net.NodeGeometry>(entry.Node);
                List<string> geometryChanged = RailMoveNodeGeometryChangedFields(geometryNow, entry.NewNodeGeometry, RailMoveUndoGeometryToleranceMeters);
                if (geometryChanged.Count > 0)
                {
                    reasons.Add("node_geometry_value_changed_since_apply: fields=[" + string.Join(",", geometryChanged)
                        + "] recordedNew{" + RailMoveNodeGeometryText(entry.NewNodeGeometry)
                        + "} current{" + RailMoveNodeGeometryText(geometryNow)
                        + "} tolerance=" + RailMoveUndoGeometryToleranceMeters.ToString(CultureInfo.InvariantCulture) + " m per field");
                }
            }
            if (hasElevation && entry.ElevationPresent)
            {
                float2 elevationNow = EntityManager.GetComponentData<Game.Net.Elevation>(entry.Node).m_Elevation;
                if (RailMoveElevationChanged(elevationNow, entry.NewElevation, RailMoveUndoElevationToleranceMeters))
                {
                    reasons.Add("elevation_value_changed_since_apply: recordedNew(" + entry.NewElevation.x.ToString("0.######", CultureInfo.InvariantCulture)
                        + "," + entry.NewElevation.y.ToString("0.######", CultureInfo.InvariantCulture) + ") current("
                        + elevationNow.x.ToString("0.######", CultureInfo.InvariantCulture) + "," + elevationNow.y.ToString("0.######", CultureInfo.InvariantCulture)
                        + ") tolerance=" + RailMoveUndoElevationToleranceMeters.ToString(CultureInfo.InvariantCulture) + " m per component");
                }
            }
            Game.Net.Node nodeNow = EntityManager.GetComponentData<Game.Net.Node>(entry.Node);
            float positionDelta = math.distance(nodeNow.m_Position, entry.NewPosition);
            if (!(positionDelta <= RailMoveUndoPositionToleranceMeters))
            {
                reasons.Add("node_position_changed: recorded new position " + RailEntityText(entry.Node) + " differs by "
                    + positionDelta.ToString("0.######", CultureInfo.InvariantCulture) + " m (tolerance " + RailMoveUndoPositionToleranceMeters + " m)");
            }

            // Exact ConnectedEdge buffer snapshot (order and versions) must still match what was recorded.
            var currentBuffer = new List<Entity>();
            if (EntityManager.HasBuffer<Game.Net.ConnectedEdge>(entry.Node))
            {
                DynamicBuffer<Game.Net.ConnectedEdge> buffer = EntityManager.GetBuffer<Game.Net.ConnectedEdge>(entry.Node, isReadOnly: true);
                for (int i = 0; i < buffer.Length; i++)
                {
                    currentBuffer.Add(buffer[i].m_Edge);
                }
            }
            if (currentBuffer.Count != entry.ConnectedEdgeBuffer.Count || !currentBuffer.SequenceEqual(entry.ConnectedEdgeBuffer))
            {
                reasons.Add("connected_edge_buffer_changed: recorded " + entry.ConnectedEdgeBuffer.Count + " entries, current " + currentBuffer.Count);
            }
            var currentRail = new HashSet<Entity>();
            foreach (Entity edgeEntity in currentBuffer)
            {
                if (!EntityManager.Exists(edgeEntity) || !EntityManager.HasComponent<Game.Net.Edge>(edgeEntity) || !EntityManager.HasComponent<PrefabRef>(edgeEntity))
                {
                    continue;
                }
                PrefabBase prefab = null;
                try
                {
                    prefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(edgeEntity).m_Prefab);
                }
                catch
                {
                    prefab = null;
                }
                if (RailIsTrackPrefab(prefab))
                {
                    currentRail.Add(edgeEntity);
                }
            }
            if (currentRail.Count != entry.Edges.Count || entry.Edges.Any(e => !currentRail.Contains(e.Edge)))
            {
                reasons.Add("incident_rail_edge_set_changed: recorded " + entry.Edges.Count + " rail edges, current " + currentRail.Count);
            }

            foreach (RailMoveEdgeRecord record in entry.Edges)
            {
                string tag = RailEntityText(record.Edge);
                if (!EntityManager.Exists(record.Edge) || !EntityManager.HasComponent<Game.Net.Edge>(record.Edge) || !EntityManager.HasComponent<Game.Net.Curve>(record.Edge))
                {
                    reasons.Add("edge_missing_or_version_changed: " + tag);
                    continue;
                }
                Game.Net.Edge edgeNow = EntityManager.GetComponentData<Game.Net.Edge>(record.Edge);
                if (!edgeNow.m_Start.Equals(record.EdgeValue.m_Start) || !edgeNow.m_End.Equals(record.EdgeValue.m_End))
                {
                    reasons.Add("edge_endpoints_changed: " + tag);
                }
                if (EntityManager.HasComponent<Game.Tools.Temp>(record.Edge) || EntityManager.HasComponent<Game.Common.Deleted>(record.Edge) || EntityManager.HasComponent<Game.Common.Owner>(record.Edge))
                {
                    reasons.Add("edge_flags_changed: " + tag);
                }
                if (!EntityManager.HasComponent<PrefabRef>(record.Edge))
                {
                    reasons.Add("edge_prefab_missing: " + tag);
                }
                else
                {
                    PrefabBase prefab = null;
                    try
                    {
                        prefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(record.Edge).m_Prefab);
                    }
                    catch
                    {
                        prefab = null;
                    }
                    if (prefab == null || !RailIsTrackPrefab(prefab) || !string.Equals(prefab.name, record.PrefabName, StringComparison.Ordinal))
                    {
                        reasons.Add("edge_prefab_changed: " + tag + " (recorded '" + record.PrefabName + "', current '" + (prefab != null ? prefab.name : "<unknown>") + "')");
                    }
                }
                Game.Net.Curve curveNow = EntityManager.GetComponentData<Game.Net.Curve>(record.Edge);
                if (!RailMoveBezierNearlyEqual(curveNow.m_Bezier, record.NewBezier, RailMoveUndoBezierToleranceMeters))
                {
                    reasons.Add("edge_curve_changed: " + tag + " no longer matches the recorded post-move Bezier within " + RailMoveUndoBezierToleranceMeters + " m per component");
                }
                // t11: Aggregated presence and the m_Aggregate entity identity (index+version) must
                // still match what was recorded at apply time; a replaced/removed/retargeted aggregate
                // means AggregateSystem may rebuild different topology, so refuse safely.
                bool hasAggregatedNow = EntityManager.HasComponent<Game.Net.Aggregated>(record.Edge);
                Entity aggregateNow = hasAggregatedNow
                    ? EntityManager.GetComponentData<Game.Net.Aggregated>(record.Edge).m_Aggregate
                    : Entity.Null;
                string aggregateReason = RailMoveAggregateStaleReason(record.Edge, record.HasAggregated, record.Aggregate, hasAggregatedNow, aggregateNow);
                if (aggregateReason != null)
                {
                    reasons.Add(aggregateReason);
                }
            }
            foreach (Entity other in entry.OtherNodes)
            {
                if (!EntityManager.Exists(other) || !EntityManager.HasComponent<Game.Net.Node>(other)
                    || EntityManager.HasComponent<Game.Tools.Temp>(other) || EntityManager.HasComponent<Game.Common.Deleted>(other))
                {
                    reasons.Add("other_node_changed_or_missing: " + RailEntityText(other));
                }
            }
            foreach (Entity aggregate in entry.Aggregates)
            {
                if (!EntityManager.Exists(aggregate))
                {
                    reasons.Add("aggregate_missing: " + RailEntityText(aggregate));
                }
                else if (EntityManager.HasComponent<Game.Tools.Temp>(aggregate) || EntityManager.HasComponent<Game.Common.Deleted>(aggregate))
                {
                    reasons.Add("aggregate_temp_or_deleted: " + RailEntityText(aggregate));
                }
            }
            return reasons;
        }

        private object RailMoveRestoredJson(RailMoveJournalEntry entry, RailSnapshot fmt)
        {
            var edges = new List<object>(entry.Edges.Count);
            foreach (RailMoveEdgeRecord record in entry.Edges)
            {
                edges.Add(new
                {
                    edge = RailEntityJson(record.Edge),
                    bezier = RailMoveBezierJson(record.OldBezier, fmt, "restored.edge[" + RailEntityText(record.Edge) + "].bezier"),
                });
            }
            return new
            {
                node = new
                {
                    entity = RailEntityJson(entry.Node),
                    position = fmt.V(entry.OldPosition, "restored.node.position"),
                    rotationUntouched = true,
                },
                edges,
                nodeGeometry = new { present = entry.NodeGeometryPresent, restored = entry.NodeGeometryPresent },
                elevation = new { present = entry.ElevationPresent, restored = entry.ElevationPresent },
            };
        }

        // ---------------------------------------------------------------------------------------
        // POST /rail/node/move/undo
        // ---------------------------------------------------------------------------------------
        private BridgeResponse RailMoveNodeUndo(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.Ordinal))
            {
                return RailMoveError(405, "METHOD_NOT_ALLOWED", "/rail/node/move/undo requires POST");
            }
            if (!TryGetCity(out _, out BridgeResponse _))
            {
                return RailCityError();
            }
            JObject body = RailMoveParseJsonBody(request, out BridgeResponse bodyError);
            if (bodyError != null)
            {
                return bodyError;
            }
            if (!RailMoveReadString(request, body, "journalId", out string journalIdRaw, out string stringError))
            {
                return RailMoveError(400, "BAD_REQUEST", stringError);
            }
            // t11: preview is the DEFAULT for undo. Omitting dryRun/confirm only previews.
            if (!RailMoveReadBool(request, body, "dryRun", RailMoveUndoDefaultDryRun, out bool dryRun, out string boolError))
            {
                return RailMoveError(400, "BAD_REQUEST", boolError);
            }
            if (!RailMoveReadBool(request, body, "confirm", RailMoveUndoDefaultConfirm, out bool confirm, out string confirmError))
            {
                return RailMoveError(400, "BAD_REQUEST", confirmError);
            }
            if (RailMoveUndoNeedsConfirm(dryRun, confirm))
            {
                return RailMoveError(400, "CONFIRM_REQUIRED",
                    "real undo requires dryRun=false AND confirm=true; nothing was written. dryRun defaults to true, so POST /rail/node/move/undo without parameters only previews; add confirm=true together with dryRun=false to restore.",
                    new
                    {
                        dryRun,
                        confirm,
                        defaultDryRun = RailMoveUndoDefaultDryRun,
                        defaultConfirm = RailMoveUndoDefaultConfirm,
                        realUndoRequires = new { dryRun = false, confirm = true },
                        realUndoPerformed = false,
                    });
            }
            string journalId = string.IsNullOrWhiteSpace(journalIdRaw) ? null : journalIdRaw.Trim();

            RailMoveJournalEntry entry = null;
            if (journalId != null)
            {
                entry = RailMoveJournal.FirstOrDefault(e => string.Equals(e.Id, journalId, StringComparison.Ordinal));
                if (entry == null)
                {
                    return RailMoveError(404, "JOURNAL_NOT_FOUND",
                        "no journal entry with id '" + journalId + "' (" + RailMoveJournalLifecycleNote + "). "
                        + "After a save reload or city change the journal is intentionally empty; re-GET /rail/graph and use the backup save instead of undoing an old journal.",
                        new
                        {
                            journalId,
                            entries = RailMoveJournal.Count,
                            journalEpoch = RailMoveJournalEpoch,
                            journalClearCount = RailMoveJournalClearCount,
                            lastClearedReason = RailMoveJournalLastClearReason,
                            clearedOnGameLoad = true,
                            journalPolicy = RailMoveJournalLifecycleNote,
                            dryRun,
                            realUndoPerformed = false,
                        });
                }
            }
            else
            {
                for (int i = RailMoveJournal.Count - 1; i >= 0; i--)
                {
                    if (string.Equals(RailMoveJournal[i].State, "applied", StringComparison.Ordinal))
                    {
                        entry = RailMoveJournal[i];
                        break;
                    }
                }
                if (entry == null)
                {
                    return RailMoveError(404, "JOURNAL_NOT_FOUND",
                        "no applied journal entry is available to undo (" + RailMoveJournalLifecycleNote + "). "
                        + "A save reload or city change clears the journal; use the backup save instead of an old journal.",
                        new
                        {
                            entries = RailMoveJournal.Count,
                            states = RailMoveJournal.Select(e => new { id = e.Id, state = e.State }).ToList(),
                            journalEpoch = RailMoveJournalEpoch,
                            journalClearCount = RailMoveJournalClearCount,
                            lastClearedReason = RailMoveJournalLastClearReason,
                            clearedOnGameLoad = true,
                            journalPolicy = RailMoveJournalLifecycleNote,
                            dryRun,
                            realUndoPerformed = false,
                        });
                }
            }

            RailSnapshot fmt = new RailSnapshot();
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            fmt.FrameIndex = Convert.ToInt64(sim.frameIndex);
            fmt.Paused = sim.selectedSpeed <= 0f;
            fmt.CityName = World.GetOrCreateSystemManaged<CityConfigurationSystem>().cityName;

            if (string.Equals(entry.State, "undone", StringComparison.Ordinal))
            {
                return RailMoveError(409, "JOURNAL_ALREADY_UNDONE",
                    "journal entry " + entry.Id + " was already undone; nothing was written",
                    new { journalId = entry.Id, state = entry.State, undoneFrameIndex = entry.UndoneFrameIndex }, fmt.FrameIndex);
            }
            if (string.Equals(entry.State, "stale", StringComparison.Ordinal))
            {
                return RailMoveError(409, "UNDO_STALE",
                    "journal entry " + entry.Id + " was marked stale by an earlier undo attempt; nothing was written",
                    new { journalId = entry.Id, state = entry.State, reasons = entry.StaleReasons ?? new List<string> { "marked_stale" }, dryRun }, fmt.FrameIndex);
            }

            List<string> reasons = RailMoveCollectStaleReasons(entry);
            if (reasons.Count > 0)
            {
                if (!dryRun)
                {
                    entry.State = "stale";
                    entry.StaleReasons = reasons;
                }
                return RailMoveError(409, "UNDO_STALE",
                    "journal entry " + entry.Id + " cannot be undone: recorded ECS state no longer matches the current state; nothing was written"
                    + (dryRun ? " (dry run: journal state left unchanged)" : " (journal entry marked stale)"),
                    new { journalId = entry.Id, state = entry.State, dryRun, reasons }, fmt.FrameIndex);
            }

            List<RailMoveDirtyInfo> dirty = RailMoveBuildDirtyInfo(entry.Node, entry.Edges, entry.OtherNodes, entry.Aggregates);
            var dirtyJson = new List<object>(dirty.Count);
            foreach (RailMoveDirtyInfo item in dirty)
            {
                dirtyJson.Add(new
                {
                    entity = RailEntityJson(item.Entity),
                    kind = item.Kind,
                    addUpdated = item.AddUpdated,
                    addBatchesUpdated = item.AddBatchesUpdated,
                });
            }

            if (dryRun)
            {
                return BridgeResponse.Json(new
                {
                    ok = true,
                    undone = false,
                    dryRun = true,
                    wouldUndo = true,
                    previewOnly = true,
                    realUndoPerformed = false,
                    journalId = entry.Id,
                    journalState = entry.State,
                    journalEpoch = RailMoveJournalEpoch,
                    game = new { frameIndex = fmt.FrameIndex, paused = fmt.Paused, cityName = fmt.CityName },
                    restored = RailMoveRestoredJson(entry, fmt),
                    dirtyToAdd = dirtyJson,
                    undoPolicy = new
                    {
                        defaultDryRun = RailMoveUndoDefaultDryRun,
                        defaultConfirm = RailMoveUndoDefaultConfirm,
                        realUndoRequires = new { dryRun = false, confirm = true },
                        confirmationRequiredForWrite = true,
                        journalClearedOnGamePreloadAndLoadingComplete = true,
                        note = "Undo previews by default. To actually restore values, POST /rail/node/move/undo with dryRun=false AND confirm=true; omitting parameters or sending only journalId never writes.",
                    },
                    rebuild = new
                    {
                        required = true,
                        requiredFrames = RailMoveRequiredSettleFrames,
                        frameIndexNow = fmt.FrameIndex,
                        note = "dry run only: nothing was written; native systems rebuild on later unpaused frames after a real undo",
                    },
                    note = "dry run only (DEFAULT): nothing was written; staleness checks passed. To actually restore the recorded old values, POST again with dryRun=false AND confirm=true.",
                });
            }

            try
            {
                // Restore order (t1 spec §4.5): incident Bezier values, Node.m_Position, NodeGeometry, Elevation,
                // then the same dirty-flag union as apply. Rotation is deliberately left as the current value.
                foreach (RailMoveEdgeRecord record in entry.Edges)
                {
                    Game.Net.Curve curve = EntityManager.GetComponentData<Game.Net.Curve>(record.Edge);
                    curve.m_Bezier = record.OldBezier;
                    EntityManager.SetComponentData<Game.Net.Curve>(record.Edge, curve);
                }
                Game.Net.Node nodeValue = EntityManager.GetComponentData<Game.Net.Node>(entry.Node);
                nodeValue.m_Position = entry.OldPosition;
                EntityManager.SetComponentData<Game.Net.Node>(entry.Node, nodeValue);
                if (entry.NodeGeometryPresent)
                {
                    Game.Net.NodeGeometry ng = EntityManager.GetComponentData<Game.Net.NodeGeometry>(entry.Node);
                    ng.m_Bounds = entry.OldNodeGeometry.m_Bounds;
                    ng.m_Offset = entry.OldNodeGeometry.m_Offset;
                    EntityManager.SetComponentData<Game.Net.NodeGeometry>(entry.Node, ng);
                }
                if (entry.ElevationPresent)
                {
                    Game.Net.Elevation el = EntityManager.GetComponentData<Game.Net.Elevation>(entry.Node);
                    el.m_Elevation = entry.OldElevation;
                    EntityManager.SetComponentData<Game.Net.Elevation>(entry.Node, el);
                }
                RailMoveAddDirtyFlags(dirty);
            }
            catch (Exception e)
            {
                bool rolledBack = RailMoveRollbackUndo(entry, dirty);
                if (!rolledBack)
                {
                    entry.State = "stale";
                    entry.StaleReasons = new List<string> { "undo_failed_and_rollback_failed: " + e.GetType().Name + ": " + e.Message };
                }
                return RailMoveError(500, rolledBack ? "UNDO_FAILED_ROLLED_BACK" : "UNDO_FAILED_ROLLBACK_FAILED",
                    rolledBack
                        ? "undo failed (" + e.GetType().Name + ": " + e.Message + "); the post-move values were written back and re-dirtied, journal entry remains applied"
                        : "undo failed (" + e.GetType().Name + ": " + e.Message + ") AND rollback failed; stop and restore the backup save before further work",
                    new { journalId = entry.Id, exception = e.GetType().Name, message = e.Message, rolledBack, journalState = entry.State }, fmt.FrameIndex);
            }

            entry.State = "undone";
            entry.UndoneFrameIndex = fmt.FrameIndex;
            return BridgeResponse.Json(new
            {
                ok = true,
                undone = true,
                dryRun = false,
                wouldUndo = true,
                previewOnly = false,
                realUndoPerformed = true,
                confirmed = true,
                journalId = entry.Id,
                journalState = entry.State,
                journalEpoch = RailMoveJournalEpoch,
                game = new { frameIndex = fmt.FrameIndex, paused = fmt.Paused, cityName = fmt.CityName },
                restored = RailMoveRestoredJson(entry, fmt),
                dirtyToAdd = dirtyJson,
                undoPolicy = new
                {
                    defaultDryRun = RailMoveUndoDefaultDryRun,
                    defaultConfirm = RailMoveUndoDefaultConfirm,
                    realUndoRequires = new { dryRun = false, confirm = true },
                    confirmationRequiredForWrite = true,
                    journalClearedOnGamePreloadAndLoadingComplete = true,
                    note = "Real undo was explicitly requested with dryRun=false AND confirm=true.",
                },
                rebuild = new
                {
                    required = true,
                    requiredFrames = RailMoveRequiredSettleFrames,
                    frameIndexAtUndo = fmt.FrameIndex,
                    next = "unpause >=3 sim frames (e.g. /sim/control speed>0), then GET /rail/graph and compare with the pre-apply baseline",
                },
                note = "old source values restored and re-dirtied; native systems rebuild lanes/geometry on later frames",
            });
        }
    }
}
