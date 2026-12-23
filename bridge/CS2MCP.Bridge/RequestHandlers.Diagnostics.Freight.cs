using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Game.Buildings;
using Game.Common;
using Game.Prefabs;
using Game.Routes;
using Game.Simulation;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Transform = Game.Objects.Transform;
using Building = Game.Buildings.Building;

namespace CS2MCP
{
    /// <summary>
    /// Read-only static freight preflight (t11 freight scope):
    ///   GET /city/freight-diagnostics[?type=train|ship|airplane&cargo=true|false&stops=index:version;...]
    /// Answers: which cargo stops / train outside connections exist, which are inactive or
    /// unused, which cargo lines and cargo statistics exist, what the physical rail graph
    /// looks like (full ECS edge scan, shared net nodes), issue + repair suggestion lists,
    /// and - when type&amp;stops are given - a STATIC validation of a proposed route using
    /// the same stop/prefab/spacing rules as /transit/routes/create.
    /// It never activates a tool, never calls ApplyMode.Apply/Clear and never creates a line.
    /// Native pathfinding preview (POST /transit/routes/preflight with ApplyMode.Clear) is
    /// intentionally NOT implemented here: it cannot be proven residue-free without live
    /// validation, so pathDistance/pathFound stay null and the proposal marks
    /// nativePathfind=false. No game state is modified.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private sealed class DiagFreightStop
        {
            public string Input;
            public Entity Entity;
            public string Type;
            public bool Cargo;
            public bool Passenger;
            public bool Active;
            public bool OutsideConnection;
            public string StationPrefab;
            public Entity Station;
            public int LineCount;
            public float3 Position;
            public string Prefab;
            public string Name;
        }

        private static bool DiagTryGetBool(JToken token, string key)
        {
            if (token == null || token[key] == null) return false;
            try { return token[key].Value<bool>(); } catch { return false; }
        }

        private static string DiagRefText(Entity e)
        {
            return e.Index.ToString(CultureInfo.InvariantCulture) + ":" + e.Version.ToString(CultureInfo.InvariantCulture);
        }

        private BridgeResponse GetFreightDiagnostics(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            string proposalTypeRaw = request.Query.TryGetValue("type", out string rawType) ? rawType.Trim().ToLowerInvariant() : null;
            string proposalStopsRaw = request.Query.TryGetValue("stops", out string rawStops) ? rawStops : null;
            bool hasProposal = !string.IsNullOrEmpty(proposalTypeRaw) || !string.IsNullOrEmpty(proposalStopsRaw);
            bool probe = DiagProbeRequested(request);
            TransportType proposalType = TransportType.Train;
            bool proposalCargo = false;
            if (hasProposal)
            {
                if (string.IsNullOrEmpty(proposalTypeRaw) || !kRouteTypes.TryGetValue(proposalTypeRaw, out proposalType))
                {
                    return BridgeResponse.Error(400, "proposal needs ?type=train|ship|airplane (with ?cargo=true|false and ?stops=index:version;...)");
                }
                if (string.IsNullOrEmpty(proposalStopsRaw))
                {
                    return BridgeResponse.Error(400, "proposal needs ?stops=<ordered list separated by ';'>");
                }
                proposalCargo = request.TryGetBool("cargo", out bool rawCargo) && rawCargo;
            }

            DiagFrame start = ReadDiagFrame();
            var warnings = new List<string>
            {
                "static preflight only: native pathfinding preview (POST /transit/routes/preflight with ApplyMode.Clear) is not implemented in this read-only build; pathDistance/pathFound are null and cannot prove a route is operable",
            };
            BridgeResponse stopsResp = ListTransitStops(DiagSubRequest("/transit/stops", "limit", "500"));
            JObject stopsJson = stopsResp != null && stopsResp.Status == 200 ? DiagParse(stopsResp) : null;
            BridgeResponse linesResp = ListTransitLines(DiagSubRequest("/transit/lines", "limit", "200"));
            JObject linesJson = linesResp != null && linesResp.Status == 200 ? DiagParse(linesResp) : null;
            if (stopsJson == null || linesJson == null)
            {
                return BridgeResponse.Error(503, "GET /transit/stops or /transit/lines did not return a JSON payload");
            }

            // ---- parse stops
            var stops = new List<DiagFreightStop>();
            var stopsRaw = new List<JToken>();
            if (stopsJson["stops"] is JArray stopArray)
            {
                foreach (JToken token in stopArray)
                {
                    if (!(token is JObject so)) continue;
                    stopsRaw.Add(so);
                    JToken ent = so["entity"];
                    var fs = new DiagFreightStop
                    {
                        Input = null,
                        Entity = ent != null ? DiagEntityRef(ent["index"].Value<int>(), ent["version"].Value<int>()) : Entity.Null,
                        Type = so["type"]?.ToString(),
                        Cargo = DiagTryGetBool(so, "cargo"),
                        Passenger = DiagTryGetBool(so, "passenger"),
                        Active = DiagTryGetBool(so, "active"),
                        OutsideConnection = DiagTryGetBool(so, "outsideConnection"),
                        Prefab = so["prefab"]?.ToString(),
                        Name = so["name"]?.ToString(),
                        LineCount = so["lines"] is JArray la ? la.Count : 0,
                    };
                    if (so["station"] is JObject st && st["index"] != null)
                    {
                        fs.Station = DiagEntityRef(st["index"].Value<int>(), st["version"] != null ? st["version"].Value<int>() : 0);
                        fs.StationPrefab = st["prefab"]?.ToString();
                    }
                    if (so["position"] is JObject pos)
                    {
                        fs.Position = new float3(pos["x"] != null ? pos["x"].Value<float>() : 0f, pos["y"] != null ? pos["y"].Value<float>() : 0f, pos["z"] != null ? pos["z"].Value<float>() : 0f);
                    }
                    stops.Add(fs);
                }
            }
            var cargoStops = stops.Where(s => s.Cargo).OrderBy(s => s.Entity.Index).ToList();
            var outsideConnections = cargoStops.Where(s => s.OutsideConnection).OrderBy(s => s.Entity.Index).ToList();

            // ---- lines
            var linesRaw = new List<JToken>();
            var cargoLines = new List<JToken>();
            bool linesArrayPresent = linesJson["lines"] is JArray;
            if (linesJson["lines"] is JArray lineArray)
            {
                foreach (JToken token in lineArray)
                {
                    if (!(token is JObject lo)) continue;
                    linesRaw.Add(lo);
                    if (DiagTryGetBool(lo, "isCargo")) cargoLines.Add(lo);
                }
            }
            var cargoRouteCounts = new Dictionary<string, int>(StringComparer.Ordinal) { ["train"] = 0, ["ship"] = 0, ["airplane"] = 0 };
            foreach (JToken lo in cargoLines)
            {
                string lt = lo["type"]?.ToString() ?? "";
                cargoRouteCounts[lt] = cargoRouteCounts.TryGetValue(lt, out int c) ? c + 1 : 1;
            }
            // Real cargo-train line count for railProbe (V1-F2): only known when /transit/lines actually
            // returned a "lines" array; otherwise null so the probe reports "unknown" instead of a fake 0.
            int? existingCargoTrainLines = linesArrayPresent && cargoRouteCounts.TryGetValue("train", out int knownTrainCargoLines)
                ? (int?)knownTrainCargoLines
                : null;

            // ---- statistics via the existing handler
            var cargoCount = new Dictionary<string, object>(StringComparer.Ordinal);
            var cargoCountValues = new Dictionary<string, long?>(StringComparer.Ordinal);
            var statTypes = new[] { "CargoCountTrain", "CargoCountShip", "CargoCountAirplane", "CargoCountTruck" };
            var statNames = new[] { "train", "ship", "airplane", "truck" };
            for (int i = 0; i < statTypes.Length; i++)
            {
                long? value = null;
                try
                {
                    JObject stat = DiagParse(GetStatistics(DiagSubRequest("/city/statistics", "type", statTypes[i], "samples", "4")));
                    if (stat != null && stat["current"] != null) value = stat["current"].Value<long>();
                }
                catch (Exception)
                {
                    value = null;
                }
                cargoCount[statNames[i]] = value;
                cargoCountValues[statNames[i]] = value;
            }

            // ---- notifications relevant to freight
            JObject notifJson = DiagParse(GetNotifications(DiagSubRequest("/city/notifications", "limit", "500")));
            var freightNotifs = new Dictionary<string, int>(StringComparer.Ordinal);
            if (notifJson != null && notifJson["countsByType"] is JObject ncounts)
            {
                foreach (JProperty prop in ncounts.Properties())
                {
                    string lower = prop.Name.ToLowerInvariant();
                    if (lower.Contains("access") || lower.Contains("no vehicles") || lower.Contains("cargo") || lower.Contains("pathfind") || lower.Contains("no route"))
                    {
                        freightNotifs[prop.Name] = prop.Value.Value<int>();
                    }
                }
            }

            // ---- stations referenced by cargo stops
            var stationRows = new List<object>();
            foreach (IGrouping<string, DiagFreightStop> group in cargoStops.Where(s => s.Station != Entity.Null).GroupBy(s => DiagRefText(s.Station)))
            {
                DiagFreightStop first = group.First();
                stationRows.Add(new
                {
                    entity = DiagEntityJson(first.Station),
                    prefab = first.StationPrefab,
                    stops = group.Select(s => new { entity = DiagEntityJson(s.Entity), type = s.Type, name = s.Name, active = s.Active, outsideConnection = s.OutsideConnection, lines = s.LineCount }).ToList(),
                    activeStops = group.Count(s => s.Active),
                    inactiveStops = group.Count(s => !s.Active),
                });
            }

            // ---- issues + repair suggestions (city-wide)
            var issues = new List<object>();
            var suggestions = new List<object>();
            bool anyInactiveCargoStop = false;
            foreach (DiagFreightStop s in cargoStops.Where(s => !s.Active))
            {
                anyInactiveCargoStop = true;
                issues.Add(new { code = "cargo_stop_inactive", severity = "warning", domain = s.Type, entity = DiagEntityJson(s.Entity), prefab = s.Prefab, name = s.Name, station = s.StationPrefab, message = $"cargo {s.Type} stop {DiagRefText(s.Entity)} is inactive" });
            }
            foreach (DiagFreightStop s in cargoStops.Where(s => s.Active && s.LineCount == 0))
            {
                issues.Add(new { code = "cargo_stop_unused", severity = "info", domain = s.Type, entity = DiagEntityJson(s.Entity), prefab = s.Prefab, name = s.Name, station = s.StationPrefab, message = $"active cargo {s.Type} stop {DiagRefText(s.Entity)} is not referenced by any line" });
            }
            foreach (string mode in new[] { "train", "airplane", "ship" })
            {
                List<DiagFreightStop> activeStops = cargoStops.Where(s => s.Type == mode && s.Active && !s.OutsideConnection).ToList();
                List<DiagFreightStop> activeOutside = cargoStops.Where(s => s.Type == mode && s.Active && s.OutsideConnection).ToList();
                int routeCount = cargoRouteCounts.TryGetValue(mode, out int rc) ? rc : 0;
                long? flow = cargoCountValues.TryGetValue(mode, out long? fv) ? fv : null;
                if (activeStops.Count > 0 && activeOutside.Count > 0 && routeCount == 0 && (flow ?? 0) == 0)
                {
                    issues.Add(new
                    {
                        code = "no_cargo_route_for_type",
                        severity = "info",
                        domain = mode,
                        activeCargoStops = activeStops.Select(s => DiagRefText(s.Entity)).ToList(),
                        activeOutsideConnections = activeOutside.Select(s => DiagRefText(s.Entity)).ToList(),
                        message = $"active cargo {mode} stops and outside connections exist, but no cargo {mode} route is in service and {mode} cargo flow is 0",
                    });
                    suggestions.Add(new
                    {
                        code = "review_cargo_" + mode + "_route",
                        priority = "manual-review",
                        requiresHumanApproval = true,
                        autoExecute = false,
                        text = $"If {mode} cargo is intended: save a checkpoint, re-read stop versions, create one cargo {mode} route between an active cargo stop and an active outside connection with explicit human approval and short observation; native pathfinding preview is not available in this read-only build, so operability cannot be pre-verified here.",
                    });
                }
            }
            if (anyInactiveCargoStop)
            {
                suggestions.Add(new
                {
                    code = "check_inactive_legacy_cargo_stops",
                    priority = "manual-review",
                    requiresHumanApproval = true,
                    autoExecute = false,
                    text = "Inactive cargo stops (often old airport cargo terminals after a rebuild) stay in /transit/stops forever; ignore them for new routes and use the active stations instead. Do not demolish or rebuild anything automatically.",
                });
            }
            foreach (KeyValuePair<string, int> pair in freightNotifs)
            {
                if (pair.Key.IndexOf("access", StringComparison.OrdinalIgnoreCase) < 0) continue;
                issues.Add(new { code = "access_notification", severity = "warning", domain = "freight", notification = pair.Key, count = pair.Value, message = $"in-world notification '{pair.Key}' x{pair.Value} relates to cargo/passenger access" });
                suggestions.Add(new
                {
                    code = "investigate_access_icon",
                    priority = "manual-review",
                    requiresHumanApproval = true,
                    autoExecute = false,
                    text = $"Notification '{pair.Key}' x{pair.Value}: check /city/notifications targets with /entity/inspect; verify station/cargo terminal connectivity manually before changing anything.",
                });
            }

            // ---- rail graph (full ECS edge scan; physical hint only)
            var rail = DiagBuildRailHint(cargoStops, ref suggestions, issues);

            // ---- optional static proposal validation
            object proposal = null;
            if (hasProposal)
            {
                proposal = DiagBuildStaticProposal(proposalType, proposalCargo, proposalStopsRaw, stops, cargoStops);
            }
            object railProbe = null;
            if (probe)
            {
                railProbe = DiagBuildRailProbe(hasProposal ? proposalType : TransportType.Train, hasProposal ? proposalCargo : true, hasProposal, proposalStopsRaw, stops, cargoStops, existingCargoTrainLines);
            }

            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = "cs2-diag/freight-v1",
                snapshot = BuildDiagSnapshot(start, end),
                stops = stopsRaw,
                stopCount = stops.Count,
                cargoStops = cargoStops.Select(s => new
                {
                    entity = DiagEntityJson(s.Entity),
                    type = s.Type,
                    prefab = s.Prefab,
                    name = s.Name,
                    position = new { x = DiagRound(s.Position.x, 1), y = DiagRound(s.Position.y, 1), z = DiagRound(s.Position.z, 1) },
                    active = s.Active,
                    cargo = s.Cargo,
                    passenger = s.Passenger,
                    outsideConnection = s.OutsideConnection,
                    station = s.Station != Entity.Null ? DiagEntityJson(s.Station) : null,
                    stationPrefab = s.StationPrefab,
                    lines = s.LineCount,
                    runtimeStopFlags = DiagStopRuntimeFlags(s.Entity),
                }).ToList(),
                cargoStopCount = cargoStops.Count,
                outsideConnections = outsideConnections.Select(s => new { entity = DiagEntityJson(s.Entity), type = s.Type, prefab = s.Prefab, name = s.Name, active = s.Active, lines = s.LineCount, station = s.Station != Entity.Null ? DiagEntityJson(s.Station) : null, stationPrefab = s.StationPrefab }).ToList(),
                lines = linesRaw,
                existingCargoRoutes = new { total = cargoLines.Count, counts = cargoRouteCounts, lines = cargoLines },
                statistics = new { cargoCount, notifications = freightNotifs, note = "cargoCount values come from GET /city/statistics current values in the same call; notifications are in-world icon counts" },
                stations = stationRows,
                rail,
                issues,
                repairSuggestions = suggestions,
                proposal,
                railProbe,
                coverage = new
                {
                    stops = true,
                    lines = true,
                    statistics = true,
                    railGraph = true,
                    nativePathfind = false,
                    applied = false,
                    staticProposalValidation = hasProposal,
                    probe,
                    railProbeNativePathfind = false,
                    limitations = new[]
                    {
                        "rail component is a physical connectivity hint from shared net nodes; physical connectivity does not prove a cargo route can pathfind (direction, switches, waypoint constraints are not modelled)",
                        "native pathfinding preview (ApplyMode.Clear) is deferred: it activates tool frames and cannot be proven residue-free without live validation",
                        "no line, stop or building is created, changed or removed by this endpoint",
                    },
                },
                warnings,
            });
        }

        /// <summary>Union-find over Train* net edges by shared net nodes; maps cargo train stops and outside connections to components.</summary>
        private object DiagBuildRailHint(List<DiagFreightStop> cargoStops, ref List<object> suggestions, List<object> issues)
        {
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            var edgeIds = new List<Entity>();
            var edgeNodes = new List<KeyValuePair<Entity, Entity>>();
            var edgePoints = new List<float3>();
            EntityQuery edgeQuery = EntityManager.CreateEntityQuery(new EntityQueryDesc
            {
                All = new[] { ComponentType.ReadOnly<Game.Net.Edge>(), ComponentType.ReadOnly<Game.Net.Curve>(), ComponentType.ReadOnly<PrefabRef>() },
                None = new[] { ComponentType.ReadOnly<Game.Tools.Temp>(), ComponentType.ReadOnly<Deleted>() },
            });
            using (NativeArray<Entity> edges = edgeQuery.ToEntityArray(Allocator.Temp))
            using (NativeArray<Game.Net.Edge> edgeData = edgeQuery.ToComponentDataArray<Game.Net.Edge>(Allocator.Temp))
            using (NativeArray<Game.Net.Curve> curves = edgeQuery.ToComponentDataArray<Game.Net.Curve>(Allocator.Temp))
            using (NativeArray<PrefabRef> refs = edgeQuery.ToComponentDataArray<PrefabRef>(Allocator.Temp))
            {
                for (int i = 0; i < edges.Length; i++)
                {
                    PrefabBase pb = prefabSystem.GetPrefab<PrefabBase>(refs[i].m_Prefab);
                    string name = pb != null ? pb.name : "";
                    if (name.IndexOf("train", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    if (pb is RoadPrefab || pb is PathwayPrefab) continue;
                    string lower = name.ToLowerInvariant();
                    if (lower.Contains("station") || lower.Contains("stop") || lower.Contains("depot")) continue;
                    edgeIds.Add(edges[i]);
                    edgeNodes.Add(new KeyValuePair<Entity, Entity>(edgeData[i].m_Start, edgeData[i].m_End));
                    edgePoints.Add((curves[i].m_Bezier.a + curves[i].m_Bezier.d) * 0.5f);
                }
            }
            edgeQuery.Dispose();
            var parent = new Dictionary<Entity, Entity>();
            for (int i = 0; i < edgeIds.Count; i++) parent[edgeIds[i]] = edgeIds[i];
            var nodeOwner = new Dictionary<Entity, Entity>();
            for (int i = 0; i < edgeIds.Count; i++)
            {
                foreach (Entity node in new[] { edgeNodes[i].Key, edgeNodes[i].Value })
                {
                    if (node == Entity.Null) continue;
                    if (nodeOwner.TryGetValue(node, out Entity first)) DiagUnion(parent, first, edgeIds[i]);
                    else nodeOwner[node] = edgeIds[i];
                }
            }
            var rootToComponent = new Dictionary<Entity, int>();
            var compCounts = new List<int>();
            var edgeComp = new List<int>(edgeIds.Count);
            for (int i = 0; i < edgeIds.Count; i++)
            {
                Entity root = DiagFind(parent, edgeIds[i]);
                if (!rootToComponent.TryGetValue(root, out int cid))
                {
                    cid = compCounts.Count;
                    rootToComponent[root] = cid;
                    compCounts.Add(0);
                }
                compCounts[cid]++;
                edgeComp.Add(cid);
            }
            int largest = compCounts.Count > 0 ? compCounts.Max() : 0;

            var stopComponents = new List<object>();
            var trainStops = cargoStops.Where(s => s.Type == "train").ToList();
            var resolved = new Dictionary<Entity, int>();
            foreach (DiagFreightStop s in trainStops)
            {
                float best = float.MaxValue;
                int bestComp = -1;
                for (int i = 0; i < edgeIds.Count; i++)
                {
                    float d = math.distance(new float2(edgePoints[i].x, edgePoints[i].z), new float2(s.Position.x, s.Position.z));
                    if (d < best) { best = d; bestComp = edgeComp[i]; }
                }
                if (bestComp >= 0 && best <= 250f) resolved[s.Entity] = bestComp;
                stopComponents.Add(new
                {
                    entity = DiagEntityJson(s.Entity),
                    name = s.Name,
                    outsideConnection = s.OutsideConnection,
                    active = s.Active,
                    nearestRailComponent = bestComp >= 0 && best <= 250f ? (int?)bestComp : null,
                    nearestRailDistanceMeters = bestComp >= 0 ? DiagRound(best, 1) : null,
                    componentEdgeCount = bestComp >= 0 && best <= 250f ? (int?)compCounts[bestComp] : null,
                });
            }
            var pairs = new List<object>();
            DiagFreightStop[] inside = trainStops.Where(s => !s.OutsideConnection && s.Active).ToArray();
            DiagFreightStop[] outside = trainStops.Where(s => s.OutsideConnection && s.Active).ToArray();
            bool anyConnected = false;
            foreach (DiagFreightStop a in inside)
            {
                foreach (DiagFreightStop b in outside)
                {
                    bool same = resolved.TryGetValue(a.Entity, out int ca) && resolved.TryGetValue(b.Entity, out int cb) && ca == cb;
                    if (same) anyConnected = true;
                    pairs.Add(new { stop = DiagRefText(a.Entity), stopName = a.Name, outsideConnection = DiagRefText(b.Entity), outsideName = b.Name, sameComponent = same, stopComponent = resolved.TryGetValue(a.Entity, out int x1) ? (int?)x1 : null, outsideComponent = resolved.TryGetValue(b.Entity, out int x2) ? (int?)x2 : null });
                }
            }
            if (anyConnected && inside.Length > 0 && outside.Length > 0)
            {
                issues.Add(new
                {
                    code = "rail_physically_connected_without_cargo_train_route",
                    severity = "info",
                    domain = "train",
                    message = "at least one active cargo train stop and one active train outside connection lie on the same physical rail component, yet no cargo train flow is reported; physical continuity does not prove pathfinding",
                });
                suggestions.Add(new
                {
                    code = "investigate_rail_pathfinding",
                    priority = "manual-review",
                    requiresHumanApproval = true,
                    autoExecute = false,
                    text = "Rail tracks are physically continuous between the cargo stop and an outside connection. Do not rebuild track blindly: a native pathfinding preview (not available in this read-only build) or a human-supervised single-route attempt is needed to find direction/waypoint constraints.",
                });
            }
            return new
            {
                method = "full ECS scan of net edges whose prefab name contains 'Train' (road/pathway/station/stop/depot prefabs excluded), union-find over shared net nodes",
                railEdgeCount = edgeIds.Count,
                componentCount = compCounts.Count,
                largestComponentEdges = largest,
                componentEdgeCounts = compCounts,
                stops = stopComponents,
                connectedPairs = pairs,
                physicalHintOnly = true,
                truncated = false,
                note = "physical graph continuity hint only; never proves a route can pathfind or that cargo will move",
            };
        }

        private object DiagBuildStaticProposal(TransportType type, bool cargo, string rawStops, List<DiagFreightStop> allStops, List<DiagFreightStop> cargoStops)
        {
            string typeName = (cargo ? "cargo " : "passenger ") + TransitTypeName(type);
            var proposalErrors = new List<string>();
            bool prefabResolved = TryResolveRoutePrefab(type, cargo, typeName, false, out Entity prefabEntity, out PrefabBase prefab, out BridgeResponse prefabError);
            double? snapDistanceMeters = null;
            if (prefabResolved && prefabEntity != Entity.Null && EntityManager.HasComponent<RouteData>(prefabEntity))
            {
                snapDistanceMeters = Math.Round(EntityManager.GetComponentData<RouteData>(prefabEntity).m_SnapDistance, 2);
            }
            else if (!prefabResolved)
            {
                proposalErrors.Add(prefabError != null && prefabError.Status == 409 ? "route_prefab_locked" : "route_prefab_not_found");
            }
            object prefabJson = new
            {
                name = prefabResolved && prefab != null ? prefab.name : null,
                locked = !prefabResolved && prefabError != null && prefabError.Status == 409,
                snapDistanceMeters,
                error = prefabResolved ? null : (prefabError != null ? EncodingMessage(prefabError) : null),
            };

            var stopRows = new List<object>();
            var resolvedStops = new List<Entity>();
            var resolvedPositions = new List<float3>();
            var labels = new List<string>();
            string[] items = rawStops.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
            if (items.Length > 100)
            {
                return new { request = new { type = TransitTypeName(type), cargo, stops = items }, prefab = prefabJson, stops = stopRows, legs = new List<object>(), toolErrors = new[] { "too_many_stops" }, wouldCreate = false, noChanges = true, valid = false, errors = new[] { "too many stops (max 100)" }, nativePathfind = false, applied = false };
            }
            for (int i = 0; i < items.Length; i++)
            {
                string item = items[i].Trim();
                var errs = new List<string>();
                var stopWarnings = new List<string>();
                Entity input = Entity.Null;
                Entity stop = Entity.Null;
                bool buildingForm = false;
                if (!TryParseEntityRef(item, out input) || !EntityManager.Exists(input))
                {
                    errs.Add("entity_not_found_or_stale_version");
                }
                else if (IsValidRouteStop(input, type, cargo))
                {
                    stop = input;
                }
                else if (TryFindRouteStopInBuilding(input, type, cargo, out Entity found))
                {
                    stop = found;
                    buildingForm = true;
                }
                else
                {
                    errs.Add("not_a_" + typeName.Replace(' ', '_') + "_stop_or_building_containing_one");
                }
                object info = null;
                if (stop != Entity.Null)
                {
                    Entity stopPrefab = EntityManager.HasComponent<PrefabRef>(stop) ? EntityManager.GetComponentData<PrefabRef>(stop).m_Prefab : Entity.Null;
                    bool stopCargo = false;
                    string stopType = null;
                    if (stopPrefab != Entity.Null && EntityManager.HasComponent<TransportStopData>(stopPrefab))
                    {
                        TransportStopData sd = EntityManager.GetComponentData<TransportStopData>(stopPrefab);
                        stopCargo = sd.m_CargoTransport;
                        stopType = TransitTypeName(sd.m_TransportType);
                    }
                    bool active = EntityManager.HasComponent<Game.Routes.TransportStop>(stop) && (EntityManager.GetComponentData<Game.Routes.TransportStop>(stop).m_Flags & StopFlags.Active) != 0;
                    if (!active) stopWarnings.Add("stop_inactive");
                    object station = null;
                    if (EntityManager.HasComponent<Game.Common.Owner>(stop))
                    {
                        Entity owner = EntityManager.GetComponentData<Game.Common.Owner>(stop).m_Owner;
                        station = new { index = owner.Index, version = owner.Version, prefab = PrefabNameOf(owner) };
                    }
                    float3 pos = EntityManager.GetComponentData<Transform>(stop).m_Position;
                    info = new
                    {
                        input = item,
                        entity = DiagEntityJson(stop),
                        inputEntity = DiagEntityJson(input),
                        resolvedThroughBuilding = buildingForm,
                        type = stopType,
                        cargo = stopCargo,
                        active,
                        outsideConnection = EntityManager.HasComponent<Game.Objects.OutsideConnection>(stop),
                        station,
                        position = new { x = DiagRound(pos.x, 1), y = DiagRound(pos.y, 1), z = DiagRound(pos.z, 1) },
                        lines = EntityManager.HasBuffer<Game.Routes.ConnectedRoute>(stop) ? EntityManager.GetBuffer<Game.Routes.ConnectedRoute>(stop, isReadOnly: true).Length : 0,
                    };
                    if (!resolvedStops.Contains(stop))
                    {
                        resolvedStops.Add(stop);
                        resolvedPositions.Add(pos);
                        labels.Add(item);
                    }
                    else
                    {
                        resolvedStops.Add(stop);
                        resolvedPositions.Add(pos);
                        labels.Add(item);
                    }
                }
                stopRows.Add(new { input = item, entity = stop != Entity.Null ? (object)DiagEntityJson(stop) : null, valid = errs.Count == 0, errors = errs, warnings = stopWarnings, detail = info });
            }
            if (resolvedStops.Count > 2 && resolvedStops[resolvedStops.Count - 1] == resolvedStops[0])
            {
                resolvedStops.RemoveAt(resolvedStops.Count - 1);
                resolvedPositions.RemoveAt(resolvedPositions.Count - 1);
                labels.RemoveAt(labels.Count - 1);
            }
            int distinct = resolvedStops.Distinct().Count();
            if (distinct < 2)
            {
                proposalErrors.Add("route_needs_at_least_2_different_stops");
            }
            double minSpacing = snapDistanceMeters.HasValue ? snapDistanceMeters.Value * 0.5 : 0.0;
            if (resolvedStops.Count >= 2 && prefabResolved && snapDistanceMeters.HasValue)
            {
                for (int i = 0; i < resolvedStops.Count; i++)
                {
                    int next = (i + 1) % resolvedStops.Count;
                    if (resolvedStops[i] == resolvedStops[next])
                    {
                        proposalErrors.Add($"stops #{i + 1} and #{next + 1} resolve to the same stop");
                    }
                    else if (math.distance(resolvedPositions[i], resolvedPositions[next]) < minSpacing)
                    {
                        proposalErrors.Add($"stops #{i + 1} and #{next + 1} are closer than {minSpacing.ToString("F1", CultureInfo.InvariantCulture)}m; the game would merge them");
                    }
                }
            }
            var legs = new List<object>();
            for (int i = 0; i + 1 < resolvedStops.Count; i++)
            {
                legs.Add(new
                {
                    fromIndex = i,
                    toIndex = i + 1,
                    fromStop = labels[i],
                    toStop = labels[i + 1],
                    pathDistance = (double?)null,
                    pathFound = (bool?)null,
                    error = "native_pathfind_not_available",
                    toolErrors = new[] { "native_preview_not_implemented" },
                });
            }
            bool valid = proposalErrors.Count == 0;
            return new
            {
                request = new { type = TransitTypeName(type), cargo, stops = items },
                prefab = prefabJson,
                stops = stopRows,
                legs,
                toolErrors = new[] { "native_preview_not_implemented" },
                wouldCreate = false,
                noChanges = true,
                valid,
                errors = proposalErrors,
                nativePathfind = false,
                applied = false,
                coverage = new
                {
                    nativePathfind = false,
                    applied = false,
                    staticValidation = true,
                    limitations = new[]
                    {
                        "static validation mirrors the create-route parameter checks (stop type/cargo, >=2 distinct stops, spacing >= RouteData.m_SnapDistance*0.5, prefab unlocked); it cannot know whether the game can pathfind between the stops",
                        "this call never activates a tool, never changes /transit/lines or /transit/stops, never creates or deletes anything",
                    },
                },
            };
        }

        private static string EncodingMessage(BridgeResponse response)
        {
            JObject obj = DiagParse(response);
            if (obj != null && obj["error"] != null) return obj["error"].ToString();
            return "HTTP " + response.Status;
        }
    }
}
