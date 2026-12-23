using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using Game;
using Game.City;
using Game.Common;
using Game.Notifications;
using Game.Prefabs;
using Game.Simulation;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using UnityEngine;

namespace CS2MCP
{
    /// <summary>
    /// Read-only diagnostics layer (t11): shared snapshot/name helpers, the composite
    /// GET /city/diagnostics/snapshot endpoint and icon/notification scanning used by
    /// the utility, service, industry, freight and toggle-impact diagnostics.
    /// Every handler here only READS ECS data and existing handler output; none of them
    /// creates entities, queues tool requests, touches policies or changes simulation
    /// state. All routes are GET-only and return {"error": ...} with 405 for other methods.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private const string kDiagSnapshotSchema = "cs2-diag/snapshot-v1";
        private const string kDiagSnapshotBundleSchema = "cs2-diag/diagnostics-snapshot-v1";

        private sealed class DiagFrame
        {
            public string CityName;
            public uint FrameIndex;
            public string GameDateTime;
            public bool Paused;
            public float SelectedSpeed;
            public float EffectiveSpeed;
            public string ForcedPause;
            public string TakenAt;
        }

        private DiagFrame ReadDiagFrame()
        {
            SimulationSystem sim = World.GetOrCreateSystemManaged<SimulationSystem>();
            TimeSystem time = World.GetOrCreateSystemManaged<TimeSystem>();
            return new DiagFrame
            {
                CityName = World.GetOrCreateSystemManaged<CityConfigurationSystem>().cityName,
                FrameIndex = sim.frameIndex,
                GameDateTime = SafeGameDateTime(time),
                Paused = sim.selectedSpeed <= 0f,
                SelectedSpeed = sim.selectedSpeed,
                EffectiveSpeed = sim.smoothSpeed,
                ForcedPause = ForcedPauseReason(),
                TakenAt = DateTimeOffset.Now.ToString("yyyy-MM-dd'T'HH:mm:sszzz", CultureInfo.InvariantCulture),
            };
        }

        private object BuildDiagSnapshot(DiagFrame start, DiagFrame end)
        {
            long elapsed = (long)end.FrameIndex - (long)start.FrameIndex;
            bool speedChanged = Math.Abs(start.SelectedSpeed - end.SelectedSpeed) > 0.0001f;
            bool pauseChanged = start.Paused != end.Paused;
            bool stable = elapsed == 0 && !speedChanged && !pauseChanged;
            return new
            {
                schema = kDiagSnapshotSchema,
                cityName = start.CityName,
                frameIndex = start.FrameIndex,
                frameIndexEnd = end.FrameIndex,
                gameDateTime = start.GameDateTime,
                paused = start.Paused,
                selectedSpeed = start.SelectedSpeed,
                effectiveSpeed = start.EffectiveSpeed,
                forcedPause = start.ForcedPause,
                takenAt = start.TakenAt,
                bridgeVersion = Mod.Version,
                stable,
                drift = new
                {
                    framesElapsed = elapsed,
                    speedChanged,
                    pauseChanged,
                },
            };
        }

        /// <summary>Diagnostics endpoints are strictly read-only GET routes.</summary>
        private static bool DiagGetOnly(BridgeRequest request, out BridgeResponse error)
        {
            error = null;
            if (!string.Equals(request.Method, "GET", StringComparison.OrdinalIgnoreCase))
            {
                error = BridgeResponse.Error(405, request.Path + " is a read-only diagnostics endpoint; use GET");
                return false;
            }
            return true;
        }

        private static BridgeRequest DiagSubRequest(string path, params string[] keyValues)
        {
            var r = new BridgeRequest { Method = "GET", Path = path };
            for (int i = 0; i + 1 < keyValues.Length; i += 2)
            {
                if (keyValues[i + 1] != null)
                {
                    r.Query[keyValues[i]] = keyValues[i + 1];
                }
            }
            return r;
        }

        private static JObject DiagParse(BridgeResponse response)
        {
            if (response == null)
            {
                return null;
            }
            try
            {
                return JObject.Parse(Encoding.UTF8.GetString(response.Body));
            }
            catch
            {
                return null;
            }
        }

        private static double? DiagRound(double? value, int digits)
        {
            if (!value.HasValue || double.IsNaN(value.Value) || double.IsInfinity(value.Value))
            {
                return null;
            }
            return Math.Round(value.Value, digits, MidpointRounding.AwayFromZero);
        }

        private static double? DiagPercent(long used, long capacity)
        {
            if (capacity <= 0)
            {
                return null;
            }
            return Math.Round(100.0 * used / capacity, 1, MidpointRounding.AwayFromZero);
        }

        private static bool DiagTruthy(string raw)
        {
            if (string.IsNullOrEmpty(raw))
            {
                return false;
            }
            string t = raw.Trim().ToLowerInvariant();
            return t == "true" || t == "1" || t == "yes" || t == "on";
        }

        private static Entity DiagEntityRef(int index, int version)
        {
            return new Entity { Index = index, Version = version };
        }

        private static object DiagEntityJson(Entity entity)
        {
            return new { index = entity.Index, version = entity.Version };
        }

        // ---- shared icon / notification scan (read-only) -----------------------------------

        private sealed class DiagIcon
        {
            public Entity Icon;
            public string Type;
            public Entity Owner;
            public string OwnerPrefab;
            public float3 Location;
            public int Priority;
        }

        private List<DiagIcon> ScanDiagIcons(out Dictionary<string, int> counts)
        {
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            var icons = new List<DiagIcon>();
            counts = new Dictionary<string, int>(StringComparer.Ordinal);
            using (NativeArray<Entity> entities = IconQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity iconEntity in entities)
                {
                    Icon icon = EntityManager.GetComponentData<Icon>(iconEntity);
                    PrefabBase prefab = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(iconEntity).m_Prefab);
                    string type = prefab != null ? prefab.name : "<unknown>";
                    counts[type] = counts.TryGetValue(type, out int c) ? c + 1 : 1;
                    var info = new DiagIcon
                    {
                        Icon = iconEntity,
                        Type = type,
                        Location = icon.m_Location,
                        Priority = (int)icon.m_Priority,
                        Owner = Entity.Null,
                        OwnerPrefab = null,
                    };
                    if (EntityManager.HasComponent<Game.Common.Owner>(iconEntity))
                    {
                        Entity owner = EntityManager.GetComponentData<Game.Common.Owner>(iconEntity).m_Owner;
                        info.Owner = owner;
                        if (owner != Entity.Null && EntityManager.Exists(owner) && EntityManager.HasComponent<PrefabRef>(owner))
                        {
                            PrefabBase op = prefabSystem.GetPrefab<PrefabBase>(EntityManager.GetComponentData<PrefabRef>(owner).m_Prefab);
                            info.OwnerPrefab = op != null ? op.name : null;
                        }
                    }
                    icons.Add(info);
                }
            }
            return icons;
        }

        // ---- GET /city/diagnostics/snapshot -------------------------------------------------

        private static readonly string[] kDiagSnapshotDefaultDomains =
        {
            "overview", "services", "demand", "labor", "budget", "service-budgets", "notifications", "zoning", "production",
        };

        private static readonly string[] kDiagSnapshotAllDomains =
        {
            "overview", "services", "demand", "labor", "budget", "service-budgets", "notifications", "zoning", "production",
            "traffic", "transit-lines", "transit-stops", "tiles",
        };

        /// <summary>
        /// P0-B0: one read-only request that combines the existing read handlers in a single
        /// main-thread call. Each domain payload is byte-for-byte the JSON the individual
        /// GET endpoint returns for the same query parameters. A domain that fails lands in
        /// missing[] with its HTTP status + error instead of failing the whole response.
        /// </summary>
        private BridgeResponse GetDiagnosticsSnapshot(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            var requested = new List<string>();
            if (request.Query.TryGetValue("domains", out string rawDomains) && !string.IsNullOrWhiteSpace(rawDomains))
            {
                foreach (string part in rawDomains.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string name = part.Trim().ToLowerInvariant();
                    if (Array.IndexOf(kDiagSnapshotAllDomains, name) < 0)
                    {
                        return BridgeResponse.Error(400,
                            $"unknown domain '{part.Trim()}'; valid: {string.Join(", ", kDiagSnapshotAllDomains)} " +
                            "(or omit domains for the default set)");
                    }
                    if (!requested.Contains(name))
                    {
                        requested.Add(name);
                    }
                }
            }
            else
            {
                requested.AddRange(kDiagSnapshotDefaultDomains);
            }
            if (requested.Count == 0)
            {
                return BridgeResponse.Error(400, "domains must name at least one domain");
            }
            string notifyLimit = "500";
            if (request.Query.TryGetValue("notificationsLimit", out string rawLimit) && int.TryParse(rawLimit, out int parsedLimit))
            {
                notifyLimit = Math.Max(1, Math.Min(500, parsedLimit)).ToString(CultureInfo.InvariantCulture);
            }
            string linesLimit = "200";
            if (request.Query.TryGetValue("linesLimit", out string rawLinesLimit) && int.TryParse(rawLinesLimit, out int parsedLinesLimit))
            {
                linesLimit = Math.Max(1, Math.Min(200, parsedLinesLimit)).ToString(CultureInfo.InvariantCulture);
            }

            DiagFrame start = ReadDiagFrame();
            var domains = new Dictionary<string, object>();
            var missing = new List<object>();
            var warnings = new List<string>();
            foreach (string domain in requested)
            {
                BridgeResponse response;
                try
                {
                    switch (domain)
                    {
                        case "overview": response = GetCityOverview(); break;
                        case "services": response = GetServices(); break;
                        case "demand": response = GetDemand(); break;
                        case "labor": response = GetLabor(); break;
                        case "budget": response = GetBudget(); break;
                        case "service-budgets": response = GetServiceBudgets(); break;
                        case "notifications": response = GetNotifications(DiagSubRequest("/city/notifications", "limit", notifyLimit)); break;
                        case "zoning": response = GetZoning(request); break;
                        case "production": response = GetProduction(request); break;
                        case "traffic": response = CityTraffic(request); break;
                        case "transit-lines": response = ListTransitLines(DiagSubRequest("/transit/lines", "limit", linesLimit)); break;
                        case "transit-stops": response = ListTransitStops(DiagSubRequest("/transit/stops", "limit", "500")); break;
                        case "tiles": response = GetTilesInfo(); break;
                        default: response = null; break;
                    }
                }
                catch (Exception ex)
                {
                    missing.Add(new { domain, status = (int?)null, error = "exception: " + ex.GetType().Name + ": " + ex.Message });
                    continue;
                }
                if (response == null)
                {
                    missing.Add(new { domain, status = (int?)null, error = "handler returned no response" });
                    continue;
                }
                if (response.Status != 200)
                {
                    JObject errorBody = DiagParse(response);
                    string message = errorBody != null && errorBody["error"] != null ? errorBody["error"].ToString() : "HTTP " + response.Status;
                    missing.Add(new { domain, status = (int?)response.Status, error = message });
                    continue;
                }
                JObject json = DiagParse(response);
                if (json == null)
                {
                    missing.Add(new { domain, status = (int?)response.Status, error = "response body was not a JSON object" });
                    continue;
                }
                domains[domain] = json;
            }
            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = kDiagSnapshotBundleSchema,
                snapshot = BuildDiagSnapshot(start, end),
                requestedDomains = requested,
                domains,
                missing,
                coverage = new
                {
                    sameFrameComposite = true,
                    readOnly = true,
                    note = "each domain is produced by the existing read handler in this single main-thread call; a domain " +
                           "that failed is listed in missing[] and is absent from domains. Per-domain payloads carry no own " +
                           "snapshot/timestamp - the single snapshot above covers the whole bundle.",
                },
                warnings,
            });
        }
    }
}
