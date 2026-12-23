using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using Game;
using Game.Net;
using Game.SceneFlow;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;

namespace CS2MCP
{
    /// <summary>
    /// Traffic Tool Essentials (TTE) 4.2.0 integration for CS2MCP.
    ///
    /// The bridge deliberately does NOT reference C2VM.TrafficToolEssentials.dll at
    /// compile time. TTE is discovered in the loaded AppDomain at request time and
    /// driven through reflection against the verified 4.2.0 surface:
    ///
    ///   C2VM.TrafficToolEssentials.Mod                         (public static m_World / m_InformationalVersion,
    ///                                                           TrafficLightHookFailed, m_Settings, ...)
    ///   C2VM.TrafficToolEssentials.Components.CustomTrafficLights   (IComponentData on the signal node entity;
    ///                                                           m_Pattern, m_DynamicPhaseMode, m_SyncGroupId, ...)
    ///   C2VM.TrafficToolEssentials.Components.CustomPhaseData       (IBufferElementData on the same node;
    ///                                                           m_MinimumDuration / m_MaximumDuration in seconds)
    ///   ...TrafficLightSystems.Initialisation.PatchedTrafficLightInitializationSystem (runs on nodes tagged
    ///                                                           TrafficLights + Updated; rebuilds lane group masks)
    ///   ...TrafficLightSystems.Simulation.SyncGroupSystem       (public UpdateGroupBaseCycle etc.)
    ///
    /// Read endpoints never mutate ECS. Write endpoints only touch an intersection that
    /// is already customised by the user (CustomTrafficLights present), refuse Green Wave
    /// members, adaptive-phase nodes and Green Wave pattern-bound nodes, and mirror the
    /// two edits Traffic Tool Essentials' own UISystem performs:
    ///   - CallUpdateCustomPhaseData : writes CustomPhaseData[index] and lets the patched
    ///     simulation system read it on its next tick (it does NOT add Updated).
    ///   - CallMainPanelUpdatePattern: writes CustomTrafficLights and adds the Updated tag so
    ///     PatchedTrafficLightInitializationSystem re-runs for that node.
    /// Every write takes an in-memory snapshot first and returns a one-shot rollback token.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private const string TteAssemblyName = "C2VM.TrafficToolEssentials";
        private const string TteNs = "C2VM.TrafficToolEssentials";
        private const string TteComponentsNs = TteNs + ".Components";
        private const string TteExpectedVersion = "4.2.0";
        private const ushort TtePhaseSecondsLimit = 9999;
        private const int TteRollbackCapacity = 32;

        private static readonly object s_TteRollbackLock = new object();
        private static readonly Dictionary<string, TteSnapshot> s_TteRollbacks = new Dictionary<string, TteSnapshot>(StringComparer.Ordinal);
        private static long s_TteRollbackSeq;

        private sealed class TteRuntime
        {
            public bool Loaded;
            public string LoadError;
            public Assembly Assembly;
            public Type ModType;
            public Type CompType;
            public Type PhaseType;
            public Type EdgeMaskType;
            public Type SubLaneMaskType;
            public Type InitSystemType;
            public Type SimSystemType;
            public Type SyncSystemType;
            public Type UiSystemType;
            public string Version = "";
            public string AssemblyVersion = "";
            public bool Compatible;
            public bool WorldMatches;
            public bool HookFailed;
            public string HookError = "";
            public bool LegacyForkDetected;
            public string LegacyForkName = "";
            public bool InitSystemEnabled;
            public bool SimSystemEnabled;
            public bool DebugLogging;
            public int ExtraClearTicks;
            public object Settings;
            public World ModWorld;
        }

        private sealed class TteSnapshot
        {
            public string Token;
            public string Action;
            public DateTime CreatedUtc;
            public Entity Entity;
            public int EntityIndex;
            public int EntityVersion;
            public bool HasComp;
            public object Comp;
            public bool HasPhases;
            public object[] Phases;
            public bool RestoreNeedsUpdated;
        }

        // ------------------------------------------------------------------ dispatch

        private BridgeResponse HandleTte(BridgeRequest request)
        {
            string path = request.Path ?? "";
            while (path.Length > 1 && path.EndsWith("/", StringComparison.Ordinal))
            {
                path = path.Substring(0, path.Length - 1);
            }
            try
            {
                switch (path)
                {
                    case "/tte/status":
                    case "/tte/diagnostics":
                        return TteGetStatus();
                    case "/tte/intersections":
                        return TteListIntersections(request);
                    case "/tte/intersection":
                    case "/tte/inspect":
                        return TteGetIntersection(request);
                    case "/tte/phases/set":
                        return TteSetPhase(request);
                    case "/tte/pattern/set":
                        return TteSetPattern(request);
                    case "/tte/customize":
                        return TteCustomize(request);
                    case "/tte/rollback":
                        return TteRollback(request);
                    default:
                        return TteError(404, "TTE_UNKNOWN_ENDPOINT",
                            "unknown TTE endpoint: " + path +
                            "; available: /tte/status /tte/intersections /tte/intersection (alias /tte/inspect) " +
                            "/tte/phases/set (POST) /tte/pattern/set (POST) /tte/customize (POST, experimental) /tte/rollback (POST)");
                }
            }
            catch (Exception e)
            {
                Mod.Log.Warn("[CS2MCP.TTE] " + request.Method + " " + request.Path + " failed: " + e);
                return TteError(500, "TTE_INTERNAL_ERROR", "TTE bridge handler failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        private static BridgeResponse TteError(int status, string code, string message, object detail = null)
        {
            var payload = new Dictionary<string, object>
            {
                ["ok"] = false,
                ["error"] = message,
                ["code"] = code,
            };
            if (detail != null)
            {
                payload["detail"] = detail;
            }
            return BridgeResponse.Json(payload, status);
        }

        // ------------------------------------------------------------------ runtime discovery

        private TteRuntime TteLoadRuntime()
        {
            var rt = new TteRuntime();
            Assembly asm = null;
            Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
            for (int i = 0; i < assemblies.Length; i++)
            {
                if (string.Equals(assemblies[i].GetName().Name, TteAssemblyName, StringComparison.Ordinal))
                {
                    asm = assemblies[i];
                    break;
                }
            }
            if (asm == null)
            {
                rt.LoadError = "TTE_NOT_LOADED";
                return rt;
            }

            rt.Assembly = asm;
            rt.Loaded = true;
            rt.ModType = asm.GetType(TteNs + ".Mod", false);
            rt.CompType = asm.GetType(TteComponentsNs + ".CustomTrafficLights", false);
            rt.PhaseType = asm.GetType(TteComponentsNs + ".CustomPhaseData", false);
            rt.EdgeMaskType = asm.GetType(TteComponentsNs + ".EdgeGroupMask", false);
            rt.SubLaneMaskType = asm.GetType(TteComponentsNs + ".SubLaneGroupMask", false);
            rt.InitSystemType = asm.GetType(TteNs + ".Systems.TrafficLightSystems.Initialisation.PatchedTrafficLightInitializationSystem", false);
            rt.SimSystemType = asm.GetType(TteNs + ".Systems.TrafficLightSystems.Simulation.PatchedTrafficLightSystem", false);
            rt.SyncSystemType = asm.GetType(TteNs + ".Systems.TrafficLightSystems.Simulation.SyncGroupSystem", false);
            rt.UiSystemType = asm.GetType(TteNs + ".Systems.UI.UISystem", false);

            if (rt.ModType == null || rt.CompType == null || rt.PhaseType == null)
            {
                rt.LoadError = "TTE_SURFACE_MISSING";
                return rt;
            }

            rt.AssemblyVersion = asm.GetName().Version != null ? asm.GetName().Version.ToString() : "";
            try
            {
                rt.Version = Convert.ToString(TteStaticMember(rt.ModType, "m_InformationalVersion"), CultureInfo.InvariantCulture) ?? "";
            }
            catch
            {
                rt.Version = "";
            }
            rt.Compatible = TteVersionIsSupported(rt.Version, rt.AssemblyVersion);

            try
            {
                object hookFailed = TteStaticMember(rt.ModType, "TrafficLightHookFailed");
                rt.HookFailed = hookFailed != null && Convert.ToBoolean(hookFailed, CultureInfo.InvariantCulture);
            }
            catch
            {
                rt.HookFailed = true;
                rt.HookError = "could not read Mod.TrafficLightHookFailed";
            }
            try
            {
                rt.HookError = Convert.ToString(TteStaticMember(rt.ModType, "TrafficLightHookError"), CultureInfo.InvariantCulture) ?? "";
            }
            catch
            {
                rt.HookError = "";
            }
            try
            {
                object legacy = TteStaticMember(rt.ModType, "LegacyForkDetected");
                rt.LegacyForkDetected = legacy != null && Convert.ToBoolean(legacy, CultureInfo.InvariantCulture);
                rt.LegacyForkName = Convert.ToString(TteStaticMember(rt.ModType, "LegacyForkName"), CultureInfo.InvariantCulture) ?? "";
            }
            catch
            {
                rt.LegacyForkDetected = false;
                rt.LegacyForkName = "";
            }

            try
            {
                rt.Settings = TteStaticMember(rt.ModType, "m_Settings");
                if (rt.Settings != null)
                {
                    object dbg = TteRefl.MemberGet(rt.Settings, "m_DebugLogging", true);
                    rt.DebugLogging = dbg != null && Convert.ToBoolean(dbg, CultureInfo.InvariantCulture);
                    int extra = 0;
                    object enabled = TteRefl.MemberGet(rt.Settings, "m_ExtraClearTimeEnabled", true);
                    object ticks = TteRefl.MemberGet(rt.Settings, "m_ExtraClearTimeTicks", true);
                    if (ticks != null)
                    {
                        extra = Convert.ToInt32(ticks, CultureInfo.InvariantCulture);
                    }
                    if (enabled != null && Convert.ToBoolean(enabled, CultureInfo.InvariantCulture) && extra > 0)
                    {
                        rt.ExtraClearTicks = extra;
                    }
                }
            }
            catch
            {
                // settings are optional for read diagnostics
            }

            try
            {
                object world = TteStaticMember(rt.ModType, "m_World");
                rt.ModWorld = world as World;
                rt.WorldMatches = rt.ModWorld != null && ReferenceEquals(rt.ModWorld, World);
            }
            catch
            {
                rt.WorldMatches = false;
            }

            try
            {
                if (rt.InitSystemType != null)
                {
                    ComponentSystemBase sys = World.GetExistingSystemManaged(rt.InitSystemType);
                    rt.InitSystemEnabled = sys != null && sys.Enabled;
                }
                if (rt.SimSystemType != null)
                {
                    ComponentSystemBase sys = World.GetExistingSystemManaged(rt.SimSystemType);
                    rt.SimSystemEnabled = sys != null && sys.Enabled;
                }
            }
            catch
            {
                rt.InitSystemEnabled = false;
                rt.SimSystemEnabled = false;
            }
            return rt;
        }

        private static object TteStaticMember(Type type, string name)
        {
            PropertyInfo p = type.GetProperty(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
            if (p != null && p.CanRead)
            {
                return p.GetValue(null);
            }
            FieldInfo f = type.GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
            return f != null ? f.GetValue(null) : null;
        }

        private static bool TteVersionIsSupported(string informationalVersion, string assemblyVersion)
        {
            if (!string.IsNullOrEmpty(informationalVersion))
            {
                return informationalVersion.StartsWith(TteExpectedVersion, StringComparison.Ordinal);
            }
            return !string.IsNullOrEmpty(assemblyVersion) && assemblyVersion.StartsWith(TteExpectedVersion, StringComparison.Ordinal);
        }

        /// <summary>Returns a structured 503/409 error when TTE cannot be read, or null when usable.</summary>
        private BridgeResponse TteRequireUsable(TteRuntime rt, bool forWrite)
        {
            if (!rt.Loaded)
            {
                return TteError(503, "TTE_NOT_LOADED",
                    "Traffic Tool Essentials assembly '" + TteAssemblyName + "' is not loaded in this game process; the base bridge keeps working. " +
                    "Start the game with TTE 4.2.0 enabled and retry.",
                    new Dictionary<string, object> { ["tteLoaded"] = false, ["expectedVersion"] = TteExpectedVersion });
            }
            if (rt.LoadError != null)
            {
                return TteError(503, rt.LoadError,
                    "TTE assembly is loaded but a required 4.2.0 type could not be resolved; refusing to guess.",
                    new Dictionary<string, object> { ["tteLoaded"] = true, ["version"] = rt.Version });
            }
            if (!rt.Compatible)
            {
                return TteError(503, "TTE_VERSION_UNSUPPORTED",
                    "TTE version '" + rt.Version + "' (assembly " + rt.AssemblyVersion + ") is not the verified " + TteExpectedVersion + "; refusing to use reflected internals.",
                    new Dictionary<string, object> { ["tteLoaded"] = true, ["version"] = rt.Version, ["expectedVersion"] = TteExpectedVersion });
            }
            if (!rt.WorldMatches)
            {
                return TteError(409, "TTE_WORLD_MISMATCH",
                    "TTE is loaded in a different World than this bridge system; no ECS access is attempted.",
                    new Dictionary<string, object> { ["tteLoaded"] = true, ["version"] = rt.Version });
            }
            if (forWrite)
            {
                if (rt.HookFailed)
                {
                    return TteError(409, "TTE_TRAFFIC_LIGHT_HOOK_FAILED",
                        "TTE reports TrafficLightHookFailed; its patched traffic-light systems are idle, so the write would have no effect. " + rt.HookError,
                        new Dictionary<string, object> { ["tteLoaded"] = true, ["hookFailed"] = true, ["hookError"] = rt.HookError });
                }
                if (!rt.InitSystemEnabled || !rt.SimSystemEnabled)
                {
                    return TteError(409, "TTE_TRAFFIC_LIGHT_SYSTEMS_INACTIVE",
                        "TTE's patched traffic-light systems are not both enabled in this World (compatibility mode or hook not installed); refusing to write.",
                        new Dictionary<string, object>
                        {
                            ["initializationSystemEnabled"] = rt.InitSystemEnabled,
                            ["simulationSystemEnabled"] = rt.SimSystemEnabled,
                        });
                }
            }
            return null;
        }

        private void TteAddUpdated(Entity node)
        {
            if (!EntityManager.HasComponent<Game.Common.Updated>(node))
            {
                EntityManager.AddComponent<Game.Common.Updated>(node);
            }
        }

        // ------------------------------------------------------------------ GET /tte/status

        private BridgeResponse TteGetStatus()
        {
            TteRuntime rt = TteLoadRuntime();
            var tte = new Dictionary<string, object>
            {
                ["loaded"] = rt.Loaded,
                ["assembly"] = TteAssemblyName,
                ["expectedVersion"] = TteExpectedVersion,
                ["version"] = rt.Version,
                ["assemblyVersion"] = rt.AssemblyVersion,
                ["compatible"] = rt.Compatible,
                ["worldMatches"] = rt.WorldMatches,
                ["hookFailed"] = rt.HookFailed,
                ["hookError"] = rt.HookError ?? "",
                ["legacyForkDetected"] = rt.LegacyForkDetected,
                ["legacyForkName"] = rt.LegacyForkName ?? "",
                ["initializationSystemEnabled"] = rt.InitSystemEnabled,
                ["simulationSystemEnabled"] = rt.SimSystemEnabled,
                ["settingsLoaded"] = rt.Settings != null,
                ["debugLogging"] = rt.DebugLogging,
                ["extraClearTicks"] = rt.ExtraClearTicks,
            };
            if (rt.LoadError != null)
            {
                tte["loadError"] = rt.LoadError;
            }

            bool cityLoaded = false;
            try
            {
                GameManager manager = GameManager.instance;
                cityLoaded = manager != null && manager.gameMode == GameMode.Game;
            }
            catch
            {
                cityLoaded = false;
            }

            Dictionary<string, object> counts = null;
            if (cityLoaded && rt.Loaded && rt.WorldMatches && rt.CompType != null && rt.PhaseType != null)
            {
                try
                {
                    counts = TteCounts(rt);
                }
                catch (Exception e)
                {
                    counts = new Dictionary<string, object> { ["error"] = e.GetType().Name + ": " + e.Message };
                }
            }

            string blocked = null;
            if (!rt.Loaded) blocked = "TTE_NOT_LOADED";
            else if (rt.LoadError != null) blocked = rt.LoadError;
            else if (!rt.Compatible) blocked = "TTE_VERSION_UNSUPPORTED";
            else if (!rt.WorldMatches) blocked = "TTE_WORLD_MISMATCH";
            else if (rt.HookFailed) blocked = "TTE_TRAFFIC_LIGHT_HOOK_FAILED";
            else if (!rt.InitSystemEnabled || !rt.SimSystemEnabled) blocked = "TTE_TRAFFIC_LIGHT_SYSTEMS_INACTIVE";

            var payload = new Dictionary<string, object>
            {
                ["ok"] = blocked == null,
                ["tte"] = tte,
                ["cityLoaded"] = cityLoaded,
                ["counts"] = counts,
                ["writeReady"] = blocked == null,
                ["writeBlockedReason"] = blocked,
                ["endpoints"] = new Dictionary<string, object>
                {
                    ["readOnly"] = new[] { "/tte/status", "/tte/intersections", "/tte/intersection?index=&version=", "/tte/inspect?index=&version=" },
                    ["writePost"] = new[] { "/tte/phases/set", "/tte/pattern/set", "/tte/rollback" },
                    ["experimentalWritePost"] = new[] { "/tte/customize (requires experimental=true; dryRun defaults to true; real write requires dryRun=false&confirm=true)" },
                },
            };
            if (!rt.Loaded || rt.LoadError != null || !rt.Compatible)
            {
                payload["hint"] = "TTE 4.2.0 is required for /tte/intersections and writes; /tte/status always answers even when TTE is absent or different.";
            }
            return BridgeResponse.Json(payload);
        }

        private Dictionary<string, object> TteCounts(TteRuntime rt)
        {
            int signalNodes = 0, customized = 0, customPhasePattern = 0, withPhases = 0, dynamic = 0, greenWave = 0;
            EntityQuery q = TteSignalQuery();
            try
            {
                NativeArray<Entity> nodes = q.ToEntityArray(Allocator.Temp);
                try
                {
                    for (int i = 0; i < nodes.Length; i++)
                    {
                        Entity node = nodes[i];
                        signalNodes++;
                        if (!TteRefl.HasComponent(EntityManager, rt.CompType, node))
                        {
                            continue;
                        }
                        customized++;
                        object comp = TteRefl.GetComponent(EntityManager, rt.CompType, node);
                        object patternOnly = TteRefl.Call(comp, "GetPatternOnly");
                        long p = Convert.ToInt64(patternOnly, CultureInfo.InvariantCulture);
                        if (p == 5) customPhasePattern++;
                        object dyn = TteRefl.MemberGet(comp, "m_DynamicPhaseMode", false);
                        if (dyn != null && Convert.ToInt32(dyn, CultureInfo.InvariantCulture) > 0) dynamic++;
                        object gw = TteRefl.Call(comp, "IsGreenWaveMember");
                        if (gw != null && Convert.ToBoolean(gw, CultureInfo.InvariantCulture)) greenWave++;
                        if (rt.PhaseType != null && TteRefl.HasBuffer(EntityManager, rt.PhaseType, node)) withPhases++;
                    }
                }
                finally
                {
                    nodes.Dispose();
                }
            }
            finally
            {
                q.Dispose();
            }
            return new Dictionary<string, object>
            {
                ["signalizedNodes"] = signalNodes,
                ["customizedNodes"] = customized,
                ["customPhasePatternNodes"] = customPhasePattern,
                ["nodesWithPhaseBuffer"] = withPhases,
                ["dynamicPhaseNodes"] = dynamic,
                ["greenWaveMemberNodes"] = greenWave,
            };
        }

        private EntityQuery TteSignalQuery()
        {
            return EntityManager.CreateEntityQuery(new EntityQueryDesc
            {
                All = new[]
                {
                    ComponentType.ReadOnly<TrafficLights>(),
                    ComponentType.ReadOnly<Node>(),
                },
            });
        }

        // ------------------------------------------------------------------ GET /tte/intersections

        private BridgeResponse TteListIntersections(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, false);
            if (unusable != null)
            {
                return unusable;
            }

            JObject body = null;
            long offset = 0, limit = 200;
            TteTryGetInt(request, body, "offset", out offset);
            TteTryGetInt(request, body, "limit", out limit);
            if (offset < 0) offset = 0;
            if (limit <= 0) limit = 200;
            if (limit > 2000) limit = 2000;
            bool includePhases = true;
            if (TteTryGetBool(request, body, "summary", out bool summary) && summary)
            {
                includePhases = false;
            }
            if (TteTryGetBool(request, body, "includePhases", out bool inc))
            {
                includePhases = inc;
            }

            var list = new List<object>();
            int total = 0;
            EntityQuery q = TteSignalQuery();
            try
            {
                NativeArray<Entity> nodes = q.ToEntityArray(Allocator.Temp);
                try
                {
                    var sorted = new List<Entity>(nodes.Length);
                    for (int i = 0; i < nodes.Length; i++)
                    {
                        sorted.Add(nodes[i]);
                    }
                    sorted.Sort((a, b) =>
                    {
                        int c = a.Index.CompareTo(b.Index);
                        return c != 0 ? c : a.Version.CompareTo(b.Version);
                    });
                    total = sorted.Count;
                    for (int i = (int)Math.Min(offset, total); i < total && list.Count < limit; i++)
                    {
                        list.Add(TteDescribeIntersection(sorted[i], rt, includePhases));
                    }
                }
                finally
                {
                    nodes.Dispose();
                }
            }
            finally
            {
                q.Dispose();
            }

            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["tteVersion"] = rt.Version,
                ["total"] = total,
                ["offset"] = offset,
                ["limit"] = limit,
                ["count"] = list.Count,
                ["note"] = "Only nodes that currently carry Game.Net.TrafficLights are listed. 'tte' is null for untouched vanilla signals. " +
                           "Phase min/max durations are seconds; timing.nominalCycle*Ticks is a sum of (min+1+transitionTicks) per phase and is not a live countdown.",
                ["intersections"] = list,
            });
        }

        // ------------------------------------------------------------------ GET /tte/intersection

        private BridgeResponse TteGetIntersection(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }
            JObject body = null;
            if (!TteTryGetInt(request, body, "index", out long index) || !TteTryGetInt(request, body, "version", out long version))
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide ?index=<entity index>&version=<entity version> (entity ids come from /tte/intersections or /city/road-graph)");
            }
            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, false);
            if (unusable != null)
            {
                return unusable;
            }
            var node = new Entity { Index = (int)index, Version = (int)version };
            if (!EntityManager.Exists(node) || !EntityManager.HasComponent<Node>(node) || !EntityManager.HasComponent<TrafficLights>(node))
            {
                return TteError(404, "TTE_NODE_NOT_SIGNALIZED", index + ":" + version + " is not an existing node with a TrafficLights component");
            }
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["tteVersion"] = rt.Version,
                ["intersection"] = TteDescribeIntersection(node, rt, true),
            });
        }

        private Dictionary<string, object> TteDescribeIntersection(Entity node, TteRuntime rt, bool includePhases)
        {
            EntityManager em = EntityManager;
            TrafficLights tl = em.GetComponentData<TrafficLights>(node);
            Node nodeData = em.GetComponentData<Node>(node);

            var edges = new List<object>();
            if (em.HasBuffer<ConnectedEdge>(node))
            {
                DynamicBuffer<ConnectedEdge> connected = em.GetBuffer<ConnectedEdge>(node, true);
                for (int i = 0; i < connected.Length; i++)
                {
                    Entity e = connected[i].m_Edge;
                    edges.Add(new Dictionary<string, object> { ["index"] = e.Index, ["version"] = e.Version });
                }
            }

            var result = new Dictionary<string, object>
            {
                ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                ["position"] = new Dictionary<string, object> { ["x"] = nodeData.m_Position.x, ["y"] = nodeData.m_Position.y, ["z"] = nodeData.m_Position.z },
                ["edges"] = edges,
                ["trafficLights"] = new Dictionary<string, object>
                {
                    ["state"] = tl.m_State.ToString(),
                    ["stateValue"] = (int)tl.m_State,
                    ["flags"] = (int)tl.m_Flags,
                    ["signalGroupCount"] = (int)tl.m_SignalGroupCount,
                    ["currentSignalGroup"] = (int)tl.m_CurrentSignalGroup,
                    ["nextSignalGroup"] = (int)tl.m_NextSignalGroup,
                    ["timer"] = (int)tl.m_Timer,
                },
                ["tte"] = null,
            };

            if (rt == null || rt.CompType == null || !TteRefl.HasComponent(em, rt.CompType, node))
            {
                return result;
            }

            object comp = TteRefl.GetComponent(em, rt.CompType, node);
            long pattern = Convert.ToInt64(TteRefl.Call(comp, "GetPattern"), CultureInfo.InvariantCulture);
            long patternOnly = Convert.ToInt64(TteRefl.Call(comp, "GetPatternOnly"), CultureInfo.InvariantCulture);
            bool isGreenWave = Convert.ToBoolean(TteRefl.Call(comp, "IsGreenWaveMember"), CultureInfo.InvariantCulture);

            var sync = new Dictionary<string, object>
            {
                ["isGreenWaveMember"] = isGreenWave,
                ["useSyncedCycle"] = TteToBool(TteRefl.MemberGet(comp, "m_UseSyncedCycle", false)),
                ["groupId"] = TteToInt(TteRefl.MemberGet(comp, "m_SyncGroupId", false)),
                ["groupName"] = TteToString(TteRefl.MemberGet(comp, "m_SyncGroupName", false)),
                ["groupBaseCycleSeconds"] = TteToInt(TteRefl.MemberGet(comp, "m_SyncGroupBaseCycle", false)),
                ["offsetSeconds"] = TteToInt(TteRefl.MemberGet(comp, "m_CycleOffsetSeconds", false)),
                ["syncPhaseIndex"] = TteToInt(TteRefl.MemberGet(comp, "m_SyncPhaseIndex", false)),
            };

            var tte = new Dictionary<string, object>
            {
                ["customized"] = true,
                ["patternValue"] = pattern,
                ["pattern"] = TtePatternName((int)patternOnly),
                ["patternOnlyValue"] = patternOnly,
                ["optionFlags"] = (uint)(pattern >> 16 & 0xFFFF),
                ["useSequentialPhases"] = TteToBool(TteRefl.MemberGet(comp, "m_UseSequentialPhases", false)),
                ["dynamicPhaseMode"] = TteToInt(TteRefl.MemberGet(comp, "m_DynamicPhaseMode", false)),
                ["manualSignalGroup"] = TteToInt(TteRefl.MemberGet(comp, "m_ManualSignalGroup", false)),
                ["avoidSignalGroup"] = TteToInt(TteRefl.MemberGet(comp, "m_AvoidSignalGroup", false)),
                ["timer"] = TteToInt(TteRefl.MemberGet(comp, "m_Timer", false)),
                ["dynPhaseRound"] = TteToInt(TteRefl.MemberGet(comp, "m_DynPhaseRound", false)),
                ["dynPhaseLearnedPhaseCount"] = TteToInt(TteRefl.MemberGet(comp, "m_DynPhaseLearnedPhaseCount", false)),
                ["sync"] = sync,
            };

            if (includePhases)
            {
                var phases = new List<object>();
                var saved = new List<object>();
                long sumMinTicks = 0, sumMaxTicks = 0;
                uint transitionTicks = (uint)(2 + rt.ExtraClearTicks + 2);
                bool hasPhases = rt.PhaseType != null && TteRefl.HasBuffer(em, rt.PhaseType, node);
                if (hasPhases)
                {
                    object buffer = TteRefl.GetBuffer(em, rt.PhaseType, node, true);
                    int len = TteRefl.BufferLength(buffer);
                    for (int i = 0; i < len; i++)
                    {
                        object p = TteRefl.BufferGet(buffer, i);
                        ushort min = TteToUShort(TteRefl.FieldGet(p, "m_MinimumDuration"));
                        ushort max = TteToUShort(TteRefl.FieldGet(p, "m_MaximumDuration"));
                        uint options = TteToUInt(TteRefl.FieldGet(p, "m_Options"));
                        sumMinTicks += (min + 1) + transitionTicks;
                        sumMaxTicks += (max + 1) + transitionTicks;
                        if (phases.Count < 64)
                        {
                            phases.Add(new Dictionary<string, object>
                            {
                                ["phase"] = i,
                                ["minSeconds"] = (int)min,
                                ["maxSeconds"] = (int)max,
                                ["options"] = options,
                                ["optionsText"] = string.Join(",", TtePhaseOptionNames(options)),
                                ["savedMinSeconds"] = (int)TteToUShort(TteRefl.FieldGet(p, "m_SavedMinimumDuration")),
                                ["savedMaxSeconds"] = (int)TteToUShort(TteRefl.FieldGet(p, "m_SavedMaximumDuration")),
                                ["targetDuration"] = TteToFloat(TteRefl.FieldGet(p, "m_TargetDuration")),
                                ["learnedTargetDuration"] = TteToFloat(TteRefl.FieldGet(p, "m_LearnedTargetDuration")),
                                ["targetDurationMultiplier"] = TteToFloat(TteRefl.FieldGet(p, "m_TargetDurationMultiplier")),
                                ["laneOccupiedMultiplier"] = TteToFloat(TteRefl.FieldGet(p, "m_LaneOccupiedMultiplier")),
                                ["intervalExponent"] = TteToFloat(TteRefl.FieldGet(p, "m_IntervalExponent")),
                                ["greenTicks"] = (int)TteToUShort(TteRefl.FieldGet(p, "m_GreenTicks")),
                                ["queueVehicles"] = (int)TteToUShort(TteRefl.FieldGet(p, "m_QueueVehicles")),
                                ["turnsSinceLastRun"] = (int)TteToUShort(TteRefl.FieldGet(p, "m_TurnsSinceLastRun")),
                            });
                        }
                    }
                }
                tte["phases"] = phases;
                tte["timing"] = new Dictionary<string, object>
                {
                    ["unit"] = "seconds",
                    ["phaseCount"] = phases.Count,
                    ["extraClearTicks"] = rt.ExtraClearTicks,
                    ["transitionTicksPerPhase"] = transitionTicks,
                    ["nominalCycleMinTicks"] = sumMinTicks,
                    ["nominalCycleMaxTicks"] = sumMaxTicks,
                    ["note"] = "Nominal sum of (min+1+transitionTicks) per phase from TTE's GroupPatternCore.PhaseTicks/TransitionTicks; " +
                               "green-wave members follow the group base cycle and adaptive phases (dynamicPhaseMode>0) vary at runtime.",
                };
            }
            result["tte"] = tte;
            return result;
        }

        // ------------------------------------------------------------------ POST /tte/phases/set

        private BridgeResponse TteSetPhase(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.OrdinalIgnoreCase))
            {
                return TteError(405, "TTE_POST_REQUIRED", "/tte/phases/set changes ECS state and requires POST");
            }
            JObject body = TteParseBody(request, out BridgeResponse parseError);
            if (parseError != null)
            {
                return parseError;
            }
            if (!TteTryGetInt(request, body, "index", out long index) || !TteTryGetInt(request, body, "version", out long version))
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide index and version of a signalized node");
            }
            if (!TteTryGetInt(request, body, "phase", out long phaseIndex) || phaseIndex < 0)
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide phase (0-based phase index from /tte/intersection)");
            }
            bool hasMin = TteTryGetInt(request, body, "min", out long minValue);
            bool hasMax = TteTryGetInt(request, body, "max", out long maxValue);
            if (!hasMin && !hasMax)
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide min and/or max (whole seconds, 0..9999)");
            }
            if (hasMin && (minValue < 0 || minValue > TtePhaseSecondsLimit))
            {
                return TteError(400, "TTE_BAD_REQUEST", "min must be within 0..9999 seconds");
            }
            if (hasMax && (maxValue < 0 || maxValue > TtePhaseSecondsLimit))
            {
                return TteError(400, "TTE_BAD_REQUEST", "max must be within 0..9999 seconds");
            }
            TteTryGetBool(request, body, "dryRun", out bool dryRun);

            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, !dryRun);
            if (unusable != null)
            {
                return unusable;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }

            var node = new Entity { Index = (int)index, Version = (int)version };
            EntityManager em = EntityManager;
            if (!em.Exists(node) || !em.HasComponent<TrafficLights>(node) || !em.HasComponent<Node>(node))
            {
                return TteError(404, "TTE_NODE_NOT_SIGNALIZED", index + ":" + version + " is not an existing node with a TrafficLights component");
            }
            if (!TteRefl.HasComponent(em, rt.CompType, node))
            {
                return TteError(409, "TTE_NOT_CUSTOMIZED",
                    "node has no CustomTrafficLights component; automatic phase-duration editing is only offered for intersections already customised by TTE. " +
                    "Configure it once in the TTE in-game panel first.");
            }
            object comp = TteRefl.GetComponent(em, rt.CompType, node);
            long currentPatternOnly = Convert.ToInt64(TteRefl.Call(comp, "GetPatternOnly"), CultureInfo.InvariantCulture);
            if (currentPatternOnly != 5)
            {
                return TteError(409, "TTE_NOT_CUSTOM_PHASE",
                    "node pattern is '" + TtePatternName((int)currentPatternOnly) + "', not CustomPhase; switch pattern to CustomPhase first (with CustomPhaseData already configured).");
            }
            if (Convert.ToBoolean(TteRefl.Call(comp, "IsGreenWaveMember"), CultureInfo.InvariantCulture))
            {
                return TteError(409, "TTE_GREEN_WAVE_MEMBER",
                    "node is a Green Wave member; its timings follow the sync group base cycle. Editing it through this endpoint is intentionally not supported.");
            }
            int dynMode = TteToInt(TteRefl.MemberGet(comp, "m_DynamicPhaseMode", false));
            if (dynMode > 0)
            {
                return TteError(409, "TTE_DYNAMIC_PHASE_ACTIVE",
                    "adaptive / self-adjusting phase mode " + dynMode + " is active; TTE's own UI rejects manual min/max edits while adaptive learning owns the durations. Set dynamicPhaseMode to 0 in-game first.");
            }
            string role = TteGwRole(rt, node);
            if (role != null && !string.Equals(role, "Free", StringComparison.Ordinal))
            {
                return TteError(409, "TTE_GREEN_WAVE_PATTERN_ROLE",
                    "node's Green Wave pattern role is '" + role + "' (it follows or supplies a group reference pattern); editing its phases through this endpoint is not supported.");
            }
            if (!TteRefl.HasBuffer(em, rt.PhaseType, node))
            {
                return TteError(409, "TTE_NO_PHASE_BUFFER", "node has no CustomPhaseData buffer");
            }

            object buffer = TteRefl.GetBuffer(em, rt.PhaseType, node, false);
            int len = TteRefl.BufferLength(buffer);
            if (phaseIndex >= len)
            {
                return TteError(404, "TTE_PHASE_OUT_OF_RANGE", "phase " + phaseIndex + " does not exist (phase count " + len + ")");
            }

            object phaseObj = TteRefl.BufferGet(buffer, (int)phaseIndex);
            ushort oldMin = TteToUShort(TteRefl.FieldGet(phaseObj, "m_MinimumDuration"));
            ushort oldMax = TteToUShort(TteRefl.FieldGet(phaseObj, "m_MaximumDuration"));
            ushort newMin = oldMin;
            ushort newMax = oldMax;

            // Mirrors UISystem.CallUpdateCustomPhaseData + PatternParkOps.ClampPhaseSeconds.
            if (hasMin)
            {
                newMin = TteClampPhaseSeconds(minValue, newMin);
                if (newMin > newMax)
                {
                    newMax = newMin;
                }
            }
            if (hasMax)
            {
                newMax = TteClampPhaseSeconds(maxValue, newMax);
                if (newMin > newMax)
                {
                    newMin = newMax;
                }
            }
            bool changed = newMin != oldMin || newMax != oldMax;
            var before = new Dictionary<string, object> { ["minSeconds"] = (int)oldMin, ["maxSeconds"] = (int)oldMax };
            var after = new Dictionary<string, object> { ["minSeconds"] = (int)newMin, ["maxSeconds"] = (int)newMax };

            if (dryRun || !changed)
            {
                return BridgeResponse.Json(new Dictionary<string, object>
                {
                    ["ok"] = true,
                    ["dryRun"] = dryRun,
                    ["action"] = "phases/set",
                    ["code"] = dryRun ? "TTE_DRY_RUN" : "TTE_NO_CHANGE",
                    ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                    ["phase"] = (int)phaseIndex,
                    ["phaseCount"] = len,
                    ["before"] = before,
                    ["after"] = after,
                    ["changed"] = changed,
                    ["wouldWrite"] = dryRun && changed,
                });
            }

            TteSnapshot snapshot = TteCaptureSnapshot(rt, node, "phases/set", false);
            TteRefl.FieldSet(phaseObj, "m_MinimumDuration", newMin);
            TteRefl.FieldSet(phaseObj, "m_MaximumDuration", newMax);
            TteRefl.BufferSet(buffer, (int)phaseIndex, phaseObj);

            object verifyObj = TteRefl.BufferGet(TteRefl.GetBuffer(em, rt.PhaseType, node, true), (int)phaseIndex);
            ushort finalMin = TteToUShort(TteRefl.FieldGet(verifyObj, "m_MinimumDuration"));
            ushort finalMax = TteToUShort(TteRefl.FieldGet(verifyObj, "m_MaximumDuration"));
            if (finalMin != newMin || finalMax != newMax)
            {
                TteRestoreSnapshot(rt, snapshot);
                return TteError(500, "TTE_WRITE_VERIFY_FAILED",
                    "CustomPhaseData write did not read back as expected; the in-memory snapshot was restored.",
                    new Dictionary<string, object> { ["expectedMin"] = (int)newMin, ["expectedMax"] = (int)newMax, ["actualMin"] = (int)finalMin, ["actualMax"] = (int)finalMax });
            }

            string token = TteStoreSnapshot(snapshot);
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["dryRun"] = false,
                ["action"] = "phases/set",
                ["code"] = "TTE_PHASE_UPDATED",
                ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                ["phase"] = (int)phaseIndex,
                ["phaseCount"] = len,
                ["before"] = before,
                ["after"] = after,
                ["changed"] = true,
                ["rollbackToken"] = token,
                ["note"] = "CustomPhaseData was changed in place, matching UISystem.CallUpdateCustomPhaseData. No Updated tag was added, so the " +
                           "current phase is not restarted; TTE's patched simulation system reads the new min/max on its next tick. " +
                           "In-memory rollback restores this snapshot only; a save made after the edit persists it.",
            });
        }

        /// <summary>Mirrors PatternParkOps.ClampPhaseSeconds for integral input: 0 stays 0, values cap at 9999.</summary>
        private static ushort TteClampPhaseSeconds(long value, ushort current)
        {
            if (value <= 0)
            {
                return 0;
            }
            if (value >= TtePhaseSecondsLimit)
            {
                return TtePhaseSecondsLimit;
            }
            return (ushort)value;
        }

        // ------------------------------------------------------------------ POST /tte/pattern/set

        private BridgeResponse TteSetPattern(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.OrdinalIgnoreCase))
            {
                return TteError(405, "TTE_POST_REQUIRED", "/tte/pattern/set changes ECS state and requires POST");
            }
            JObject body = TteParseBody(request, out BridgeResponse parseError);
            if (parseError != null)
            {
                return parseError;
            }
            if (!TteTryGetInt(request, body, "index", out long index) || !TteTryGetInt(request, body, "version", out long version))
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide index and version of a signalized node");
            }
            string rawPattern = TteGetString(request, body, "pattern");
            if (!TteTryParsePattern(rawPattern, out int newPattern))
            {
                return TteError(400, "TTE_BAD_REQUEST",
                    "provide pattern=vanilla|splitPhasing|protectedCentreTurn|modDefault|customPhase (or numeric 0,1,2,4,5); got '" + (rawPattern ?? "") + "'");
            }
            TteTryGetBool(request, body, "dryRun", out bool dryRun);

            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, !dryRun);
            if (unusable != null)
            {
                return unusable;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }

            var node = new Entity { Index = (int)index, Version = (int)version };
            EntityManager em = EntityManager;
            if (!em.Exists(node) || !em.HasComponent<TrafficLights>(node) || !em.HasComponent<Node>(node))
            {
                return TteError(404, "TTE_NODE_NOT_SIGNALIZED", index + ":" + version + " is not an existing node with a TrafficLights component");
            }
            if (!TteRefl.HasComponent(em, rt.CompType, node))
            {
                return TteError(409, "TTE_NOT_CUSTOMIZED",
                    "node has no CustomTrafficLights component; it is already running untouched vanilla/TTE-default behaviour. " +
                    "Configure a pattern in the TTE panel first if you want to switch between TTE patterns.");
            }

            object comp = TteRefl.GetComponent(em, rt.CompType, node);
            long currentFull = Convert.ToInt64(TteRefl.Call(comp, "GetPattern"), CultureInfo.InvariantCulture);
            long currentPatternOnly = Convert.ToInt64(TteRefl.Call(comp, "GetPatternOnly"), CultureInfo.InvariantCulture);
            if (Convert.ToBoolean(TteRefl.Call(comp, "IsGreenWaveMember"), CultureInfo.InvariantCulture))
            {
                return TteError(409, "TTE_GREEN_WAVE_MEMBER",
                    "node is a Green Wave member; changing its pattern would invalidate sync-group membership. Remove it from the sync group in TTE first.");
            }
            int dynMode = TteToInt(TteRefl.MemberGet(comp, "m_DynamicPhaseMode", false));
            if (dynMode > 0)
            {
                return TteError(409, "TTE_DYNAMIC_PHASE_ACTIVE",
                    "adaptive phase mode " + dynMode + " is active; TTE's UI forces sequential phases and restores learned values before leaving custom phases. Disable dynamic mode in-game first.");
            }
            string role = TteGwRole(rt, node);
            if (role != null && !string.Equals(role, "Free", StringComparison.Ordinal))
            {
                return TteError(409, "TTE_GREEN_WAVE_PATTERN_ROLE",
                    "node's Green Wave pattern role is '" + role + "'; changing its pattern through this endpoint is not supported.");
            }
            if (currentPatternOnly == newPattern)
            {
                return BridgeResponse.Json(new Dictionary<string, object>
                {
                    ["ok"] = true,
                    ["dryRun"] = dryRun,
                    ["action"] = "pattern/set",
                    ["code"] = "TTE_NO_CHANGE",
                    ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                    ["before"] = new Dictionary<string, object> { ["pattern"] = TtePatternName((int)currentPatternOnly), ["patternValue"] = currentPatternOnly, ["fullPatternValue"] = currentFull },
                    ["after"] = new Dictionary<string, object> { ["pattern"] = TtePatternName(newPattern), ["patternValue"] = newPattern },
                    ["changed"] = false,
                    ["wouldWrite"] = false,
                });
            }

            // Pre-conditions for entering CustomPhase (mirrors CallMainPanelUpdatePattern's buffer checks;
            // this bridge never creates phase/mask buffers implicitly).
            if (newPattern == 5)
            {
                if (!TteRefl.HasBuffer(em, rt.PhaseType, node))
                {
                    return TteError(409, "TTE_NO_PHASE_BUFFER",
                        "cannot switch to customPhase: node has no CustomPhaseData buffer yet; configure a custom phase in-game once so TTE creates its buffers.");
                }
                int phaseLen = TteRefl.BufferLength(TteRefl.GetBuffer(em, rt.PhaseType, node, true));
                if (phaseLen < 2 || phaseLen > 16)
                {
                    return TteError(409, "TTE_PHASE_TOPOLOGY_INVALID", "cannot switch to customPhase: CustomPhaseData has " + phaseLen + " phases (TTE requires 2..16)");
                }
                if (rt.EdgeMaskType != null && !TteRefl.HasBuffer(em, rt.EdgeMaskType, node))
                {
                    return TteError(409, "TTE_NO_MASK_BUFFERS", "cannot switch to customPhase: EdgeGroupMask buffer is missing");
                }
                if (rt.EdgeMaskType != null && TteRefl.BufferLength(TteRefl.GetBuffer(em, rt.EdgeMaskType, node, true)) == 0)
                {
                    return TteError(409, "TTE_NO_MASK_BUFFERS",
                        "cannot switch to customPhase: EdgeGroupMask buffer is empty, so TTE would give no vehicle lane a green. " +
                        "Author at least one lane assignment per approach in the TTE in-game panel first.");
                }
                if (rt.SubLaneMaskType != null && !TteRefl.HasBuffer(em, rt.SubLaneMaskType, node))
                {
                    return TteError(409, "TTE_NO_MASK_BUFFERS", "cannot switch to customPhase: SubLaneGroupMask buffer is missing");
                }
            }

            // Mirrors CallMainPanelUpdatePattern: preserve option bits in the high 16 bits, replace the low 16 bits,
            // and clear bit 0x00040000 (CentreTurnGiveWay) for every non-Vanilla pattern.
            uint newFull = (uint)(((ulong)currentFull & 0xFFFF0000UL) | (uint)newPattern);
            if (newPattern != 0)
            {
                newFull &= 0xFFFBFFFFu;
            }
            bool removeComponent = newPattern == 4; // ModDefault: UISystem.UpdateEntity removes CustomTrafficLights
            bool changed = newFull != (uint)currentFull || removeComponent;

            var beforeInfo = new Dictionary<string, object>
            {
                ["pattern"] = TtePatternName((int)currentPatternOnly),
                ["patternValue"] = (long)currentPatternOnly,
                ["fullPatternValue"] = currentFull,
                ["componentPresent"] = true,
            };
            var afterInfo = new Dictionary<string, object>
            {
                ["pattern"] = TtePatternName(newPattern),
                ["patternValue"] = (long)newPattern,
                ["fullPatternValue"] = (long)newFull,
                ["componentPresent"] = !removeComponent,
            };

            if (dryRun || !changed)
            {
                return BridgeResponse.Json(new Dictionary<string, object>
                {
                    ["ok"] = true,
                    ["dryRun"] = dryRun,
                    ["action"] = "pattern/set",
                    ["code"] = dryRun ? "TTE_DRY_RUN" : "TTE_NO_CHANGE",
                    ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                    ["before"] = beforeInfo,
                    ["after"] = afterInfo,
                    ["changed"] = changed,
                    ["wouldWrite"] = dryRun && changed,
                    ["wouldAddUpdatedTag"] = dryRun && changed,
                    ["wouldRemoveCustomTrafficLights"] = removeComponent,
                });
            }

            TteSnapshot snapshot = TteCaptureSnapshot(rt, node, "pattern/set", true);
            if (removeComponent)
            {
                // UISystem.UpdateEntity: write then remove the component (after restoring any dyn-phase user values,
                // which is a no-op here because dynamic mode was rejected above).
                TteRefl.RemoveComponent(em, rt.CompType, node);
            }
            else
            {
                TteRefl.Call(comp, "SetPattern", newFull);
                TteRefl.SetComponent(em, rt.CompType, node, comp);
            }
            TteAddUpdated(node);

            string token = TteStoreSnapshot(snapshot);
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["dryRun"] = false,
                ["action"] = "pattern/set",
                ["code"] = "TTE_PATTERN_UPDATED",
                ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                ["before"] = beforeInfo,
                ["after"] = afterInfo,
                ["changed"] = true,
                ["updatedTagAdded"] = true,
                ["rollbackToken"] = token,
                ["note"] = "CustomTrafficLights was written like UISystem.CallMainPanelUpdatePattern and the node was tagged Updated so TTE's " +
                           "PatchedTrafficLightInitializationSystem rebuilds lane masks/signal groups on a later frame. Wait a few frames and re-read " +
                           "/tte/intersection. In-memory rollback restores the previous component and re-tags the node; a save made after the edit persists it.",
            });
        }

        private static bool TteTryParsePattern(string raw, out int pattern)
        {
            pattern = 0;
            if (string.IsNullOrWhiteSpace(raw))
            {
                return false;
            }
            string s = raw.Trim();
            switch (s.ToLowerInvariant())
            {
                case "vanilla":
                case "0":
                    pattern = 0;
                    return true;
                case "splitphasing":
                case "split_phasing":
                case "split-phasing":
                case "1":
                    pattern = 1;
                    return true;
                case "protectedcentreturn":
                case "protected_centre_turn":
                case "protected-centre-turn":
                case "protectedcenterturn":
                case "2":
                    pattern = 2;
                    return true;
                case "moddefault":
                case "mod_default":
                case "mod-default":
                case "default":
                case "4":
                    pattern = 4;
                    return true;
                case "customphase":
                case "custom_phase":
                case "custom-phase":
                case "custom":
                case "5":
                    pattern = 5;
                    return true;
                default:
                    return false;
            }
        }

        private static string TtePatternName(int patternOnly)
        {
            switch (patternOnly & 0xFFFF)
            {
                case 0: return "Vanilla";
                case 1: return "SplitPhasing";
                case 2: return "ProtectedCentreTurn";
                case 3: return "SplitPhasingAdvancedObsolete";
                case 4: return "ModDefault";
                case 5: return "CustomPhase";
                default: return "Unknown(" + patternOnly + ")";
            }
        }

        private static List<string> TtePhaseOptionNames(uint options)
        {
            var names = new List<string>();
            if ((options & 1) != 0) names.Add("PrioritiseTrack");
            if ((options & 2) != 0) names.Add("PrioritisePublicCar");
            if ((options & 4) != 0) names.Add("PrioritisePedestrian");
            if ((options & 8) != 0) names.Add("LinkedWithNextPhase");
            if ((options & 16) != 0) names.Add("EndPhasePrematurely");
            if ((options & 32) != 0) names.Add("PrioritiseBicycle");
            if ((options & 64) != 0) names.Add("HasDynPhaseSnapshot");
            if ((options & 128) != 0) names.Add("ExcludeFromDynPhase");
            return names;
        }

        private string TteGwRole(TteRuntime rt, Entity node)
        {
            if (rt.Assembly == null)
            {
                return null;
            }
            try
            {
                Type adapter = rt.Assembly.GetType(TteNs + ".Systems.UI.GwPatternAdapter", false);
                if (adapter == null)
                {
                    return null;
                }
                MethodInfo roleOf = adapter.GetMethod("RoleOf", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static, null,
                    new[] { typeof(EntityManager), typeof(Entity) }, null);
                if (roleOf == null)
                {
                    return null;
                }
                object role = roleOf.Invoke(null, new object[] { EntityManager, node });
                return role != null ? role.ToString() : null;
            }
            catch
            {
                return null;
            }
        }

        // ------------------------------------------------------------------ POST /tte/customize (experimental bootstrap)

        /// <summary>
        /// Experimental, opt-in bootstrap for a node that has NO CustomTrafficLights yet.
        ///
        /// Evidence (TTE 4.2.0 UISystem / PatchedTrafficLightInitializationSystem):
        ///  - ChangeSelectedEntity (UISystem.cs:1726-1799): selecting a native signal creates the UI working copy as
        ///    `new CustomTrafficLights(Patterns.Vanilla)`, i.e. every field at its Initialisation() default.
        ///  - CallMainPanelUpdatePattern (UISystem.cs:10490-10645) + UpdateEntity (UISystem.cs:1586-1713): for a node
        ///    without the component, picking Vanilla / SplitPhasing / ProtectedCentreTurn only does
        ///    AddComponentData&lt;CustomTrafficLights&gt;(node, workingCopy) and tags the node Updated. No phase or
        ///    mask buffer is created for predefined patterns; the patched initialization job derives the lane
        ///    groups from the node geometry and silently falls back to Vanilla when the pattern is unsuitable
        ///    (PredefinedPatternsProcessor.IsValidPattern).
        ///  - CustomPhase is different: it needs a non-empty CustomPhaseData buffer AND EdgeGroupMask /
        ///    SubLaneGroupMask buffers whose per-arm lane assignments are authored in TTE's UI gizmo
        ///    (UISystem.CallUpdateEdgeGroupMask / CallUpdateSubLaneGroupMask, computed by the .mjs script). With
        ///    empty masks CustomPhaseProcessor.ProcessLanes leaves vehicle lanes at GroupMask 0 (never green), so
        ///    this bridge never synthesizes them. customPhase is accepted here only when those buffers already
        ///    exist from earlier in-game authoring (e.g. the component was removed by switching to modDefault).
        ///  - ModDefault is only TTE's sentinel for "node has no CustomTrafficLights" (the init job substitutes
        ///    settings defaults for it, UISystem.UpdateEntity removes the component for it); it is not a
        ///    persisted bootstrap target and is rejected here.
        ///
        /// This endpoint is OFF by default: experimental=true is required even for dryRun, dryRun itself
        /// defaults to true, and a real write needs dryRun=false plus confirm=true.
        /// </summary>
        private BridgeResponse TteCustomize(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.OrdinalIgnoreCase))
            {
                return TteError(405, "TTE_POST_REQUIRED", "/tte/customize changes ECS state and requires POST");
            }
            JObject body = TteParseBody(request, out BridgeResponse parseError);
            if (parseError != null)
            {
                return parseError;
            }

            // Default-closed experimental gate, evaluated before any other parameter is looked at.
            if (!(TteTryGetBool(request, body, "experimental", out bool experimental) && experimental))
            {
                return TteError(403, "TTE_EXPERIMENTAL_REQUIRED",
                    "/tte/customize is an experimental bootstrap and is disabled by default; send experimental=true explicitly");
            }
            if (!TteTryGetInt(request, body, "index", out long index) || !TteTryGetInt(request, body, "version", out long version))
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide index and version of a signalized node");
            }
            string rawPattern = TteGetString(request, body, "pattern");
            string normalizedPattern = (rawPattern ?? "").Trim().ToLowerInvariant();
            if (normalizedPattern == "moddefault" || normalizedPattern == "mod_default" || normalizedPattern == "mod-default" || normalizedPattern == "default" || normalizedPattern == "4")
            {
                return TteError(400, "TTE_BAD_REQUEST",
                    "pattern=modDefault is not a bootstrap target: it is TTE's internal sentinel for nodes without CustomTrafficLights " +
                    "(the init job substitutes TTE setting defaults for it and TTE's own UI removes the component for it). " +
                    "Use vanilla, splitPhasing or protectedCentreTurn instead.");
            }
            if (!TteTryParseBootstrapPattern(rawPattern, out int newPattern))
            {
                return TteError(400, "TTE_BAD_REQUEST",
                    "provide pattern=vanilla|splitPhasing|protectedCentreTurn|customPhase; got '" + (rawPattern ?? "") + "'. " +
                    "customPhase is only accepted on a node whose phases and lane masks were already authored in TTE's in-game panel.");
            }

            // dryRun defaults to TRUE for this experimental endpoint (unlike the other write routes).
            bool dryRun = true;
            if (TteTryGetBool(request, body, "dryRun", out bool dry))
            {
                dryRun = dry;
            }
            bool confirm = TteTryGetBool(request, body, "confirm", out bool conf) && conf;
            if (!dryRun && !confirm)
            {
                return TteError(400, "TTE_CONFIRM_REQUIRED",
                    "a real experimental bootstrap requires dryRun=false AND confirm=true; preview first with experimental=true&dryRun=true");
            }

            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, !dryRun);
            if (unusable != null)
            {
                return unusable;
            }
            if (!TryGetCity(out _, out BridgeResponse cityError))
            {
                return cityError;
            }

            var node = new Entity { Index = (int)index, Version = (int)version };
            EntityManager em = EntityManager;
            if (!em.Exists(node) || !em.HasComponent<TrafficLights>(node) || !em.HasComponent<Node>(node))
            {
                return TteError(404, "TTE_NODE_NOT_SIGNALIZED", index + ":" + version + " is not an existing node with a TrafficLights component");
            }
            TrafficLights tl = em.GetComponentData<TrafficLights>(node);
            int specialFlags = ((int)tl.m_Flags) & 7; // LevelCrossing=1, MoveableBridge=2, IsSubNode=4
            if (specialFlags != 0)
            {
                return TteError(409, "TTE_NODE_SPECIAL_SIGNAL_FLAGS",
                    "node has TrafficLightFlags=" + ((int)tl.m_Flags) + " (LevelCrossing/MoveableBridge/IsSubNode); TTE forces Vanilla on moveable-bridge signals and handles level crossings/sub-nodes specially, " +
                    "so experimental bootstrap is limited to plain at-grade signal nodes.",
                    new Dictionary<string, object> { ["trafficLightFlags"] = (int)tl.m_Flags, ["specialFlags"] = specialFlags });
            }
            if (TteRefl.HasComponent(em, rt.CompType, node))
            {
                object existing = TteRefl.GetComponent(em, rt.CompType, node);
                long existingPattern = Convert.ToInt64(TteRefl.Call(existing, "GetPatternOnly"), CultureInfo.InvariantCulture);
                return TteError(409, "TTE_ALREADY_CUSTOMIZED",
                    "node already has CustomTrafficLights (pattern " + TtePatternName((int)existingPattern) + "); use POST /tte/pattern/set or /tte/phases/set on the existing TTE-managed intersection",
                    new Dictionary<string, object> { ["currentPattern"] = TtePatternName((int)existingPattern), ["currentPatternValue"] = existingPattern });
            }

            bool hasPhases = rt.PhaseType != null && TteRefl.HasBuffer(em, rt.PhaseType, node);
            int phaseCount = hasPhases ? TteRefl.BufferLength(TteRefl.GetBuffer(em, rt.PhaseType, node, true)) : 0;
            bool hasEdgeMasks = rt.EdgeMaskType != null && TteRefl.HasBuffer(em, rt.EdgeMaskType, node);
            int edgeMaskCount = hasEdgeMasks ? TteRefl.BufferLength(TteRefl.GetBuffer(em, rt.EdgeMaskType, node, true)) : 0;
            bool hasSubLaneMasks = rt.SubLaneMaskType != null && TteRefl.HasBuffer(em, rt.SubLaneMaskType, node);

            string initNote;
            if (newPattern == 5)
            {
                // CustomPhase is only safe to (re)activate when phases AND masks were already authored by TTE's UI
                // (for example after the component was removed by switching the node to modDefault).
                if (!hasPhases || !hasEdgeMasks || !hasSubLaneMasks)
                {
                    return TteError(409, "TTE_CUSTOM_PHASE_NEEDS_UI_CONFIG",
                        "customPhase needs a phase topology and per-arm lane masks authored in TTE's in-game panel; this node has " +
                        "CustomPhaseData=" + (hasPhases ? phaseCount + " phases" : "missing") + ", EdgeGroupMask=" + (hasEdgeMasks ? edgeMaskCount + " rows" : "missing") + ", SubLaneGroupMask=" + (hasSubLaneMasks ? "present" : "missing") + ". " +
                        "The bridge does not synthesize masks: empty masks make every vehicle lane GroupMask 0 (never green). " +
                        "Either bootstrap to splitPhasing/protectedCentreTurn (ready-made TTE patterns), or open this intersection once in TTE's UI, author phases/lanes and save, then use /tte/pattern/set and /tte/phases/set.",
                        new Dictionary<string, object>
                        {
                            ["hasCustomPhaseData"] = hasPhases, ["phaseCount"] = phaseCount,
                            ["hasEdgeGroupMask"] = hasEdgeMasks, ["edgeGroupMaskCount"] = edgeMaskCount,
                            ["hasSubLaneGroupMask"] = hasSubLaneMasks,
                        });
                }
                if (phaseCount < 2 || phaseCount > 16)
                {
                    return TteError(409, "TTE_PHASE_TOPOLOGY_INVALID", "customPhase requires 2..16 phases in CustomPhaseData; found " + phaseCount);
                }
                if (edgeMaskCount == 0)
                {
                    return TteError(409, "TTE_CUSTOM_PHASE_NEEDS_UI_CONFIG",
                        "customPhase requires a non-empty EdgeGroupMask buffer (lane assignments per approach); the existing buffer is empty, so TTE would give no vehicle lane a green. " +
                        "Author lane assignments in TTE's in-game panel first.",
                        new Dictionary<string, object> { ["edgeGroupMaskCount"] = edgeMaskCount, ["phaseCount"] = phaseCount });
                }
                initNote = "Reuses the CustomPhaseData/EdgeGroupMask/SubLaneGroupMask buffers already present on this node (authored earlier in TTE's UI); buffers are not modified. " +
                           "A fresh default CustomTrafficLights component is created with pattern CustomPhase; previously saved component-only options (e.g. pedestrian multiplier) reset to TTE defaults.";
            }
            else
            {
                initNote = "Creates a fresh default CustomTrafficLights (same as new CustomTrafficLights(Patterns." + TtePatternName(newPattern) + ")) and tags the node Updated. " +
                           "No phase/mask buffers are created for predefined patterns. TTE's PatchedTrafficLightInitializationSystem validates the geometry on its next update: " +
                           "SplitPhasing requires no train track and at most 7 edges; ProtectedCentreTurn requires exactly 4 edges with straight lanes and no track lanes; otherwise TTE itself falls back to Vanilla. " +
                           "Wait a few frames, then GET /tte/intersection to confirm the pattern actually applied.";
            }

            var beforeInfo = new Dictionary<string, object>
            {
                ["customized"] = false,
                ["pattern"] = null,
                ["hasCustomPhaseData"] = hasPhases,
                ["phaseCount"] = phaseCount,
                ["hasEdgeGroupMask"] = hasEdgeMasks,
                ["edgeGroupMaskCount"] = edgeMaskCount,
                ["hasSubLaneGroupMask"] = hasSubLaneMasks,
                ["updatedTagPresent"] = em.HasComponent<Game.Common.Updated>(node),
                ["trafficLightFlags"] = (int)tl.m_Flags,
                ["trafficLightState"] = tl.m_State.ToString(),
                ["signalGroupCount"] = (int)tl.m_SignalGroupCount,
            };
            var afterInfo = new Dictionary<string, object>
            {
                ["customized"] = true,
                ["pattern"] = TtePatternName(newPattern),
                ["patternValue"] = (long)newPattern,
                ["fullPatternValue"] = (long)(uint)newPattern,
                ["freshDefaultComponent"] = true,
                ["createsBuffers"] = false,
                ["addsUpdatedTag"] = true,
                ["reusesExistingPhaseBuffers"] = newPattern == 5,
            };
            var note = initNote + " Rollback removes CustomTrafficLights again (and re-tags Updated) so a native node returns to no component and no TTE buffers.";

            if (dryRun)
            {
                return BridgeResponse.Json(new Dictionary<string, object>
                {
                    ["ok"] = true,
                    ["dryRun"] = true,
                    ["experimental"] = true,
                    ["action"] = "customize",
                    ["code"] = "TTE_DRY_RUN",
                    ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                    ["before"] = beforeInfo,
                    ["after"] = afterInfo,
                    ["changed"] = true,
                    ["wouldWrite"] = true,
                    ["note"] = note,
                });
            }

            TteSnapshot snapshot = TteCaptureSnapshot(rt, node, "customize", true);
            object fresh;
            try
            {
                fresh = Activator.CreateInstance(rt.CompType);
            }
            catch (Exception e)
            {
                return TteError(500, "TTE_CUSTOMIZE_FAILED", "could not construct a default CustomTrafficLights: " + e.GetType().Name + ": " + e.Message);
            }
            if (fresh == null)
            {
                return TteError(500, "TTE_CUSTOMIZE_FAILED", "Activator.CreateInstance(CustomTrafficLights) returned null");
            }
            TteRefl.Call(fresh, "SetPattern", (uint)newPattern);
            TteRefl.AddComponentData(em, rt.CompType, node, fresh);
            TteAddUpdated(node);

            // Read back synchronously; TTE's initialization job runs later on its own update phase.
            object verify = TteRefl.HasComponent(em, rt.CompType, node) ? TteRefl.GetComponent(em, rt.CompType, node) : null;
            long verifyPattern = verify != null ? Convert.ToInt64(TteRefl.Call(verify, "GetPatternOnly"), CultureInfo.InvariantCulture) : -1;
            if (verify == null || verifyPattern != newPattern)
            {
                TteRestoreSnapshot(rt, snapshot);
                return TteError(500, "TTE_WRITE_VERIFY_FAILED",
                    "CustomTrafficLights bootstrap did not read back as expected; the node was restored to its pre-call state.",
                    new Dictionary<string, object> { ["expectedPatternValue"] = newPattern, ["actualPatternValue"] = verifyPattern, ["componentPresentAfter"] = verify != null });
            }
            long verifyDynamic = TteToInt(TteRefl.MemberGet(verify, "m_DynamicPhaseMode", false));
            bool verifyGreenWave = Convert.ToBoolean(TteRefl.Call(verify, "IsGreenWaveMember"), CultureInfo.InvariantCulture);
            if (verifyDynamic != 0 || verifyGreenWave)
            {
                TteRestoreSnapshot(rt, snapshot);
                return TteError(500, "TTE_WRITE_VERIFY_FAILED",
                    "fresh CustomTrafficLights did not have clean runtime defaults (expected dynamicPhaseMode 0 and not a Green Wave member); the node was restored.",
                    new Dictionary<string, object> { ["dynamicPhaseMode"] = verifyDynamic, ["isGreenWaveMember"] = verifyGreenWave });
            }

            string token = TteStoreSnapshot(snapshot);
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["dryRun"] = false,
                ["experimental"] = true,
                ["action"] = "customize",
                ["code"] = "TTE_CUSTOMIZED",
                ["entity"] = new Dictionary<string, object> { ["index"] = node.Index, ["version"] = node.Version },
                ["before"] = beforeInfo,
                ["after"] = afterInfo,
                ["changed"] = true,
                ["updatedTagAdded"] = true,
                ["rollbackToken"] = token,
                ["note"] = note,
            });
        }

        private static bool TteTryParseBootstrapPattern(string raw, out int pattern)
        {
            pattern = 0;
            if (string.IsNullOrWhiteSpace(raw))
            {
                return false;
            }
            switch (raw.Trim().ToLowerInvariant())
            {
                case "vanilla":
                case "0":
                    pattern = 0;
                    return true;
                case "splitphasing":
                case "split_phasing":
                case "split-phasing":
                case "1":
                    pattern = 1;
                    return true;
                case "protectedcentreturn":
                case "protected_centre_turn":
                case "protected-centre-turn":
                case "protectedcenterturn":
                case "2":
                    pattern = 2;
                    return true;
                case "customphase":
                case "custom_phase":
                case "custom-phase":
                case "custom":
                case "5":
                    pattern = 5;
                    return true;
                default:
                    return false;
            }
        }

        // ------------------------------------------------------------------ POST /tte/rollback

        private BridgeResponse TteRollback(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "POST", StringComparison.OrdinalIgnoreCase))
            {
                return TteError(405, "TTE_POST_REQUIRED", "/tte/rollback changes ECS state and requires POST");
            }
            JObject body = TteParseBody(request, out BridgeResponse parseError);
            if (parseError != null)
            {
                return parseError;
            }
            string token = TteGetString(request, body, "token");
            if (string.IsNullOrEmpty(token) || !token.StartsWith("tte-", StringComparison.Ordinal))
            {
                return TteError(400, "TTE_BAD_REQUEST", "provide token (returned as rollbackToken by a write endpoint)");
            }
            TteSnapshot snapshot;
            lock (s_TteRollbackLock)
            {
                if (!s_TteRollbacks.TryGetValue(token, out snapshot))
                {
                    return TteError(404, "TTE_ROLLBACK_TOKEN_UNKNOWN",
                        "rollback token is unknown, already used, or evicted (the bridge keeps the most recent " + TteRollbackCapacity + " snapshots in memory only)");
                }
                s_TteRollbacks.Remove(token);
            }

            TteRuntime rt = TteLoadRuntime();
            BridgeResponse unusable = TteRequireUsable(rt, true);
            if (unusable != null)
            {
                return unusable;
            }
            if (!EntityManager.Exists(snapshot.Entity) || !EntityManager.HasComponent<TrafficLights>(snapshot.Entity))
            {
                return TteError(409, "TTE_ENTITY_GONE", "the intersection entity no longer exists or is no longer signalized; cannot roll back in place");
            }

            try
            {
                TteRestoreSnapshot(rt, snapshot);
            }
            catch (Exception e)
            {
                return TteError(500, "TTE_ROLLBACK_FAILED", "rollback failed while restoring the snapshot: " + e.GetType().Name + ": " + e.Message);
            }
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                ["ok"] = true,
                ["action"] = "rollback",
                ["code"] = "TTE_ROLLED_BACK",
                ["rollback"] = new Dictionary<string, object>
                {
                    ["token"] = token,
                    ["actionRolledBack"] = snapshot.Action,
                    ["capturedUtc"] = snapshot.CreatedUtc.ToString("o", CultureInfo.InvariantCulture),
                    ["entity"] = new Dictionary<string, object> { ["index"] = snapshot.EntityIndex, ["version"] = snapshot.EntityVersion },
                    ["restored"] = true,
                },
            });
        }

        private TteSnapshot TteCaptureSnapshot(TteRuntime rt, Entity node, string action, bool restoreNeedsUpdated)
        {
            var snap = new TteSnapshot
            {
                Action = action,
                CreatedUtc = DateTime.UtcNow,
                Entity = node,
                EntityIndex = node.Index,
                EntityVersion = node.Version,
                HasComp = false,
                HasPhases = false,
                Phases = new object[0],
                RestoreNeedsUpdated = restoreNeedsUpdated,
            };
            if (TteRefl.HasComponent(EntityManager, rt.CompType, node))
            {
                snap.HasComp = true;
                snap.Comp = TteRefl.GetComponent(EntityManager, rt.CompType, node);
            }
            if (rt.PhaseType != null && TteRefl.HasBuffer(EntityManager, rt.PhaseType, node))
            {
                object buffer = TteRefl.GetBuffer(EntityManager, rt.PhaseType, node, true);
                int len = TteRefl.BufferLength(buffer);
                snap.HasPhases = len > 0;
                snap.Phases = new object[len];
                for (int i = 0; i < len; i++)
                {
                    snap.Phases[i] = TteRefl.BufferGet(buffer, i);
                }
            }
            return snap;
        }

        private string TteStoreSnapshot(TteSnapshot snapshot)
        {
            string token = "tte-" + System.Threading.Interlocked.Increment(ref s_TteRollbackSeq).ToString(CultureInfo.InvariantCulture);
            snapshot.Token = token;
            lock (s_TteRollbackLock)
            {
                while (s_TteRollbacks.Count >= TteRollbackCapacity)
                {
                    string oldest = null;
                    DateTime oldestTime = DateTime.MaxValue;
                    foreach (KeyValuePair<string, TteSnapshot> kv in s_TteRollbacks)
                    {
                        if (kv.Value.CreatedUtc < oldestTime)
                        {
                            oldestTime = kv.Value.CreatedUtc;
                            oldest = kv.Key;
                        }
                    }
                    if (oldest == null)
                    {
                        break;
                    }
                    s_TteRollbacks.Remove(oldest);
                }
                s_TteRollbacks[token] = snapshot;
            }
            return token;
        }

        private void TteRestoreSnapshot(TteRuntime rt, TteSnapshot snapshot)
        {
            Entity node = snapshot.Entity;
            EntityManager em = EntityManager;
            if (snapshot.HasComp)
            {
                if (TteRefl.HasComponent(em, rt.CompType, node))
                {
                    TteRefl.SetComponent(em, rt.CompType, node, snapshot.Comp);
                }
                else
                {
                    TteRefl.AddComponentData(em, rt.CompType, node, snapshot.Comp);
                }
            }
            else if (TteRefl.HasComponent(em, rt.CompType, node))
            {
                TteRefl.RemoveComponent(em, rt.CompType, node);
            }

            if (snapshot.HasPhases && rt.PhaseType != null)
            {
                object buffer = TteRefl.HasBuffer(em, rt.PhaseType, node)
                    ? TteRefl.GetBuffer(em, rt.PhaseType, node, false)
                    : TteRefl.AddBuffer(em, rt.PhaseType, node);
                TteRefl.BufferClear(buffer);
                for (int i = 0; i < snapshot.Phases.Length; i++)
                {
                    TteRefl.BufferAdd(buffer, snapshot.Phases[i]);
                }
            }
            if (snapshot.RestoreNeedsUpdated)
            {
                TteAddUpdated(node);
            }
        }

        // ------------------------------------------------------------------ request helpers

        private static JObject TteParseBody(BridgeRequest request, out BridgeResponse error)
        {
            error = null;
            string body = request.Body;
            if (string.IsNullOrWhiteSpace(body))
            {
                return null;
            }
            try
            {
                JToken token = JToken.Parse(body);
                JObject obj = token as JObject;
                if (obj == null)
                {
                    error = TteError(400, "TTE_BAD_REQUEST", "request body must be a JSON object");
                    return null;
                }
                return obj;
            }
            catch (Exception e)
            {
                error = TteError(400, "TTE_BAD_REQUEST", "invalid JSON body: " + e.Message);
                return null;
            }
        }

        private static JToken TteParamToken(BridgeRequest request, JObject body, string key)
        {
            if (body != null)
            {
                JToken token = body.GetValue(key, StringComparison.OrdinalIgnoreCase);
                if (token != null && token.Type != JTokenType.Null)
                {
                    return token;
                }
            }
            return null;
        }

        private static bool TteTryGetInt(BridgeRequest request, JObject body, string key, out long value)
        {
            value = 0;
            JToken token = TteParamToken(request, body, key);
            if (token != null)
            {
                switch (token.Type)
                {
                    case JTokenType.Integer:
                        value = token.Value<long>();
                        return true;
                    case JTokenType.Float:
                        double d = token.Value<double>();
                        if (double.IsNaN(d) || double.IsInfinity(d) || Math.Floor(d) != d)
                        {
                            return false;
                        }
                        value = (long)d;
                        return true;
                    case JTokenType.String:
                        return long.TryParse((string)token, NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
                    case JTokenType.Boolean:
                        value = token.Value<bool>() ? 1 : 0;
                        return true;
                    default:
                        return false;
                }
            }
            if (request.Query.TryGetValue(key, out string raw) && raw != null)
            {
                return long.TryParse(raw.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
            }
            return false;
        }

        private static bool TteTryGetBool(BridgeRequest request, JObject body, string key, out bool value)
        {
            value = false;
            JToken token = TteParamToken(request, body, key);
            if (token != null)
            {
                switch (token.Type)
                {
                    case JTokenType.Boolean:
                        value = token.Value<bool>();
                        return true;
                    case JTokenType.Integer:
                        value = token.Value<long>() != 0;
                        return true;
                    case JTokenType.String:
                        string s = ((string)token).Trim();
                        if (bool.TryParse(s, out value)) return true;
                        if (s == "1") { value = true; return true; }
                        if (s == "0") { value = false; return true; }
                        return false;
                    default:
                        return false;
                }
            }
            if (request.Query.TryGetValue(key, out string raw) && raw != null)
            {
                raw = raw.Trim();
                if (bool.TryParse(raw, out value)) return true;
                if (raw == "1") { value = true; return true; }
                if (raw == "0") { value = false; return true; }
            }
            return false;
        }

        private static string TteGetString(BridgeRequest request, JObject body, string key)
        {
            JToken token = TteParamToken(request, body, key);
            if (token != null)
            {
                return token.Type == JTokenType.String ? (string)token : token.ToString();
            }
            return request.Query.TryGetValue(key, out string raw) ? raw : null;
        }

        private static bool TteToBool(object value)
        {
            return value != null && Convert.ToBoolean(value, CultureInfo.InvariantCulture);
        }

        private static int TteToInt(object value)
        {
            return value == null ? 0 : Convert.ToInt32(value, CultureInfo.InvariantCulture);
        }

        private static uint TteToUInt(object value)
        {
            return value == null ? 0u : Convert.ToUInt32(value, CultureInfo.InvariantCulture);
        }

        private static ushort TteToUShort(object value)
        {
            return value == null ? (ushort)0 : Convert.ToUInt16(value, CultureInfo.InvariantCulture);
        }

        private static float TteToFloat(object value)
        {
            return value == null ? 0f : Convert.ToSingle(value, CultureInfo.InvariantCulture);
        }

        private static string TteToString(object value)
        {
            if (value == null)
            {
                return "";
            }
            string s = value.ToString();
            return s == null ? "" : s.TrimEnd('\0');
        }
    }

    /// <summary>
    /// Reflection shims over UnityEngine's EntityManager and TTE's data structs. Only the
    /// Unity.Entities generic API is cached here; nothing from the TTE assembly is cached
    /// statically, so an unloaded/changed TTE never breaks the base bridge or this handler.
    /// </summary>
    internal static class TteRefl
    {
        private const BindingFlags InstanceAny = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;

        // Entity overloads only: EntityManager also has HasComponent<T>(SystemHandle), so pin parameter 0 to Entity.
        private static readonly MethodInfo s_HasComponent = TteFindGeneric("HasComponent", 1, 0);
        private static readonly MethodInfo s_HasBuffer = TteFindGeneric("HasBuffer", 1, 0);
        private static readonly MethodInfo s_GetComponent = TteFindGeneric("GetComponentData", 1, 0);
        private static readonly MethodInfo s_SetComponent = TteFindGeneric("SetComponentData", 2, 0);
        private static readonly MethodInfo s_AddComponentData = TteFindGeneric("AddComponentData", 2, 0);
        private static readonly MethodInfo s_RemoveComponent = TteFindGeneric("RemoveComponent", 1, 0);
        private static readonly MethodInfo s_AddComponent = TteFindGeneric("AddComponent", 1, 0);
        private static readonly MethodInfo s_GetBuffer = TteFindGeneric("GetBuffer", 2, 0);
        private static readonly MethodInfo s_AddBuffer = TteFindGeneric("AddBuffer", 1, 0);

        private static MethodInfo TteFindGeneric(string name, int paramCount, int entityParamIndex)
        {
            MethodInfo[] methods = typeof(EntityManager).GetMethods(BindingFlags.Public | BindingFlags.Instance);
            for (int i = 0; i < methods.Length; i++)
            {
                MethodInfo m = methods[i];
                if (m.Name != name || !m.IsGenericMethodDefinition)
                {
                    continue;
                }
                ParameterInfo[] ps = m.GetParameters();
                if (ps.Length != paramCount)
                {
                    continue;
                }
                if (entityParamIndex >= 0 && ps[entityParamIndex].ParameterType != typeof(Entity))
                {
                    continue;
                }
                if (name == "GetBuffer" && paramCount == 2 && ps[0].ParameterType != typeof(Entity))
                {
                    continue;
                }
                return m;
            }
            throw new MissingMethodException("Unity.Entities.EntityManager." + name + " (generic, " + paramCount + " params) was not found; Unity.Entities API mismatch");
        }

        private static object Invoke(MethodInfo method, Type typeArgument, EntityManager em, object[] args)
        {
            return method.MakeGenericMethod(typeArgument).Invoke(em, args);
        }

        public static bool HasComponent(EntityManager em, Type type, Entity entity)
        {
            return (bool)Invoke(s_HasComponent, type, em, new object[] { entity });
        }

        public static bool HasBuffer(EntityManager em, Type type, Entity entity)
        {
            return (bool)Invoke(s_HasBuffer, type, em, new object[] { entity });
        }

        public static object GetComponent(EntityManager em, Type type, Entity entity)
        {
            return Invoke(s_GetComponent, type, em, new object[] { entity });
        }

        public static void SetComponent(EntityManager em, Type type, Entity entity, object value)
        {
            Invoke(s_SetComponent, type, em, new object[] { entity, value });
        }

        public static void AddComponentData(EntityManager em, Type type, Entity entity, object value)
        {
            Invoke(s_AddComponentData, type, em, new object[] { entity, value });
        }

        public static void AddComponent(EntityManager em, Type type, Entity entity)
        {
            Invoke(s_AddComponent, type, em, new object[] { entity });
        }

        public static void RemoveComponent(EntityManager em, Type type, Entity entity)
        {
            Invoke(s_RemoveComponent, type, em, new object[] { entity });
        }

        public static object GetBuffer(EntityManager em, Type type, Entity entity, bool readOnly)
        {
            return Invoke(s_GetBuffer, type, em, new object[] { entity, readOnly });
        }

        public static object AddBuffer(EntityManager em, Type type, Entity entity)
        {
            return Invoke(s_AddBuffer, type, em, new object[] { entity });
        }

        // ---- DynamicBuffer<T> accessors ----

        public static int BufferLength(object buffer)
        {
            return (int)buffer.GetType().GetProperty("Length", InstanceAny).GetValue(buffer);
        }

        public static object BufferGet(object buffer, int index)
        {
            return buffer.GetType().GetProperty("Item", InstanceAny).GetValue(buffer, new object[] { index });
        }

        public static void BufferSet(object buffer, int index, object value)
        {
            buffer.GetType().GetProperty("Item", InstanceAny).SetValue(buffer, value, new object[] { index });
        }

        public static void BufferClear(object buffer)
        {
            MethodInfo clear = buffer.GetType().GetMethod("Clear", BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
            if (clear == null)
            {
                throw new MissingMethodException(buffer.GetType().FullName + ".Clear()");
            }
            clear.Invoke(buffer, null);
        }

        public static void BufferAdd(object buffer, object value)
        {
            MethodInfo[] methods = buffer.GetType().GetMethods(BindingFlags.Public | BindingFlags.Instance);
            for (int i = 0; i < methods.Length; i++)
            {
                MethodInfo m = methods[i];
                if (m.Name == "Add" && !m.IsGenericMethodDefinition && m.GetParameters().Length == 1)
                {
                    m.Invoke(buffer, new object[] { value });
                    return;
                }
            }
            throw new MissingMethodException(buffer.GetType().FullName + ".Add(T)");
        }

        // ---- TTE struct member access ----

        public static object MemberGet(object obj, string name, bool allowProperty)
        {
            Type t = obj.GetType();
            if (allowProperty)
            {
                PropertyInfo p = t.GetProperty(name, InstanceAny);
                if (p != null && p.CanRead)
                {
                    return p.GetValue(obj);
                }
            }
            FieldInfo f = t.GetField(name, InstanceAny);
            if (f != null)
            {
                return f.GetValue(obj);
            }
            PropertyInfo prop = t.GetProperty(name, InstanceAny);
            if (prop != null && prop.CanRead)
            {
                return prop.GetValue(obj);
            }
            return null;
        }

        public static object FieldGet(object obj, string name)
        {
            FieldInfo f = obj.GetType().GetField(name, InstanceAny);
            if (f == null)
            {
                throw new MissingFieldException(obj.GetType().FullName, name);
            }
            return f.GetValue(obj);
        }

        public static void FieldSet(object obj, string name, object value)
        {
            FieldInfo f = obj.GetType().GetField(name, InstanceAny);
            if (f == null)
            {
                throw new MissingFieldException(obj.GetType().FullName, name);
            }
            f.SetValue(obj, value);
        }

        /// <summary>Invokes an instance method on a boxed TTE struct/object, matching overloads by argument count and assignability.</summary>
        public static object Call(object obj, string name, params object[] args)
        {
            Type t = obj.GetType();
            MethodInfo[] methods = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            for (int i = 0; i < methods.Length; i++)
            {
                MethodInfo m = methods[i];
                if (m.Name != name || m.IsGenericMethodDefinition)
                {
                    continue;
                }
                ParameterInfo[] ps = m.GetParameters();
                if (ps.Length != args.Length)
                {
                    continue;
                }
                bool match = true;
                for (int a = 0; a < args.Length; a++)
                {
                    if (args[a] != null && !ps[a].ParameterType.IsInstanceOfType(args[a]))
                    {
                        match = false;
                        break;
                    }
                }
                if (match)
                {
                    return m.Invoke(obj, args);
                }
            }
            throw new MissingMethodException(t.FullName + "." + name);
        }
    }
}
