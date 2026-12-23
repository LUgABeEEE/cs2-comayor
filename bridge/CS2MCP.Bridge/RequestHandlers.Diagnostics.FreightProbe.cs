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
using Game.Routes;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Transform = Game.Objects.Transform;

namespace CS2MCP
{
    /// <summary>
    /// Read-only rail reason probe for /city/freight-diagnostics?probe=1 (t17/t18).
    /// Purely enumerates existing ECS data: net edges / SubLane buffers, TrackLane.m_Flags
    /// (Invert/Twoway/Switch/Station/StartingLane/EndingLane/Turn*), ConnectionLane.m_Flags +
    /// m_TrackTypes, TransportStop.m_Flags (Active/AllowEnter), Owner/Attached chains,
    /// RouteConnectionData and RouteData on prefabs, and builds a directed-lane reachability
    /// heuristic over shared net nodes (Twoway = both, Invert = reverse relative to the edge
    /// curve, default = forward; unknown direction is never guessed).
    /// It NEVER activates RouteToolSystem/BridgeTransitToolSystem, never calls
    /// PathfindSetupSystem/ApplyMode/Queue*/CreateEntity. Reachability is a graph heuristic,
    /// not the native pathfinder; reachable:null means "cannot tell from static ECS".
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private sealed class DiagRailLaneInfo
        {
            public Entity Lane;
            public Entity Edge;
            public string Prefab;
            public bool IsConnection;
            public TrackLaneFlags TrackFlags;
            public ConnectionLaneFlags ConnFlags;
            public TrackTypes TrackTypes;
            public RoadTypes RoadTypes;
            public float SpeedLimit;
            public float Curviness;
            public float? MaxCurviness;
            public bool HasTrackLaneData;
            public bool TrainCompatible;
            public bool Forward;
            public bool Backward;
        }

        private sealed class DiagRailEdgeInfo
        {
            public Entity Edge;
            public string Prefab;
            public float Length;
            public Entity StartNode;
            public Entity EndNode;
            public float3 Start;
            public float3 End;
            public bool PartOfBuilding;
            public Entity OwnerBuilding;
            public string OwnerPrefab;
            public bool Forward;
            public bool Backward;
            public bool DirectionUnknown;
            public List<DiagRailLaneInfo> TrackLanes = new List<DiagRailLaneInfo>();
            public List<DiagRailLaneInfo> ConnectionLanes = new List<DiagRailLaneInfo>();
            public int OtherLanes;
        }

        private static readonly TrackLaneFlags[] kDiagTrackFlagValues =
        {
            TrackLaneFlags.Invert, TrackLaneFlags.Twoway, TrackLaneFlags.Switch, TrackLaneFlags.DiamondCrossing,
            TrackLaneFlags.Exclusive, TrackLaneFlags.LevelCrossing, TrackLaneFlags.AllowMiddle, TrackLaneFlags.CrossingTraffic,
            TrackLaneFlags.MergingTraffic, TrackLaneFlags.StartingLane, TrackLaneFlags.EndingLane, TrackLaneFlags.Station,
            TrackLaneFlags.TurnLeft, TrackLaneFlags.TurnRight, TrackLaneFlags.DoubleSwitch,
        };

        private static readonly ConnectionLaneFlags[] kDiagConnFlagValues =
        {
            ConnectionLaneFlags.Start, ConnectionLaneFlags.Distance, ConnectionLaneFlags.Outside, ConnectionLaneFlags.SecondaryStart,
            ConnectionLaneFlags.SecondaryEnd, ConnectionLaneFlags.Road, ConnectionLaneFlags.Track, ConnectionLaneFlags.Pedestrian,
            ConnectionLaneFlags.Parking, ConnectionLaneFlags.AllowMiddle, ConnectionLaneFlags.AllowCargo, ConnectionLaneFlags.Airway,
            ConnectionLaneFlags.Inside, ConnectionLaneFlags.Area, ConnectionLaneFlags.Disabled, ConnectionLaneFlags.AllowEnter,
            ConnectionLaneFlags.AllowExit, ConnectionLaneFlags.NoRestriction,
        };

        private static List<string> DiagTrackFlagNames(TrackLaneFlags flags)
        {
            var names = new List<string>();
            foreach (TrackLaneFlags f in kDiagTrackFlagValues)
            {
                if ((flags & f) != 0) names.Add(f.ToString());
            }
            return names;
        }

        private static List<string> DiagConnFlagNames(ConnectionLaneFlags flags)
        {
            var names = new List<string>();
            foreach (ConnectionLaneFlags f in kDiagConnFlagValues)
            {
                if ((flags & f) != 0) names.Add(f.ToString());
            }
            return names;
        }

        private static bool DiagProbeRequested(BridgeRequest request)
        {
            if (!request.Query.TryGetValue("probe", out string raw)) return false;
            string v = (raw ?? string.Empty).Trim().ToLowerInvariant();
            return v == "" || v == "1" || v == "true" || v == "yes" || v == "reason" || v == "rail";
        }

        private object DiagStopRuntimeFlags(Entity stop)
        {
            if (!EntityManager.HasComponent<Game.Routes.TransportStop>(stop))
            {
                return new { known = false, reason = "no TransportStop component" };
            }
            Game.Routes.TransportStop ts = EntityManager.GetComponentData<Game.Routes.TransportStop>(stop);
            bool active = (ts.m_Flags & Game.Routes.StopFlags.Active) != 0;
            bool allowEnter = (ts.m_Flags & Game.Routes.StopFlags.AllowEnter) != 0;
            return new
            {
                known = true,
                flags = (int)ts.m_Flags,
                flagNames = ts.m_Flags.ToString(),
                active,
                allowEnter,
                accessRestriction = ts.m_AccessRestriction != Entity.Null && EntityManager.Exists(ts.m_AccessRestriction) ? (object)DiagEntityJson(ts.m_AccessRestriction) : null,
                comfortFactor = DiagRound(ts.m_ComfortFactor, 3),
                loadingFactor = DiagRound(ts.m_LoadingFactor, 3),
                source = "runtime Game.Routes.TransportStop.m_Flags (Active/AllowEnter)",
            };
        }

        private Dictionary<string, object> DiagDescribeRouteConnectionData(Entity prefabEntity, string sourceLabel)
        {
            var d = new Dictionary<string, object>(StringComparer.Ordinal);
            if (prefabEntity == Entity.Null || !EntityManager.Exists(prefabEntity) || !EntityManager.HasComponent<Game.Prefabs.RouteConnectionData>(prefabEntity))
            {
                d["found"] = false;
                d["source"] = sourceLabel;
                return d;
            }
            Game.Prefabs.RouteConnectionData r = EntityManager.GetComponentData<Game.Prefabs.RouteConnectionData>(prefabEntity);
            d["found"] = true;
            d["source"] = sourceLabel + " Game.Prefabs.RouteConnectionData";
            d["accessConnectionType"] = r.m_AccessConnectionType.ToString();
            d["routeConnectionType"] = r.m_RouteConnectionType.ToString();
            d["accessTrackType"] = r.m_AccessTrackType.ToString();
            d["routeTrackType"] = r.m_RouteTrackType.ToString();
            d["accessRoadType"] = r.m_AccessRoadType.ToString();
            d["routeRoadType"] = r.m_RouteRoadType.ToString();
            d["routeSizeClass"] = r.m_RouteSizeClass.ToString();
            d["startLaneOffset"] = DiagRound(r.m_StartLaneOffset, 3);
            d["endMargin"] = DiagRound(r.m_EndMargin, 3);
            d["requireAuthorization"] = r.m_RequireAuthorization;
            d["pathAccessRequirement"] = r.m_PathAccessRequirement.ToString();
            return d;
        }

        private ulong DiagLaneKey(Entity e)
        {
            return ((ulong)(uint)e.Index << 32) | (uint)e.Version;
        }

        private object DiagLaneJson(DiagRailLaneInfo lane)
        {
            if (lane.IsConnection)
            {
                return new
                {
                    lane = DiagEntityJson(lane.Lane),
                    laneClass = "connection",
                    prefab = lane.Prefab,
                    edge = DiagEntityJson(lane.Edge),
                    trackTypes = lane.TrackTypes.ToString(),
                    roadTypes = lane.RoadTypes.ToString(),
                    trainCompatible = lane.TrainCompatible,
                    flags = DiagConnFlagNames(lane.ConnFlags),
                    outside = (lane.ConnFlags & ConnectionLaneFlags.Outside) != 0,
                    allowCargo = (lane.ConnFlags & ConnectionLaneFlags.AllowCargo) != 0,
                    allowEnter = (lane.ConnFlags & ConnectionLaneFlags.AllowEnter) != 0,
                    allowExit = (lane.ConnFlags & ConnectionLaneFlags.AllowExit) != 0,
                    disabled = (lane.ConnFlags & ConnectionLaneFlags.Disabled) != 0,
                    track = (lane.ConnFlags & ConnectionLaneFlags.Track) != 0,
                };
            }
            return new
            {
                lane = DiagEntityJson(lane.Lane),
                laneClass = "track",
                prefab = lane.Prefab,
                edge = DiagEntityJson(lane.Edge),
                flags = DiagTrackFlagNames(lane.TrackFlags),
                invert = (lane.TrackFlags & TrackLaneFlags.Invert) != 0,
                twoway = (lane.TrackFlags & TrackLaneFlags.Twoway) != 0,
                @switch = (lane.TrackFlags & (TrackLaneFlags.Switch | TrackLaneFlags.DoubleSwitch)) != 0,
                station = (lane.TrackFlags & TrackLaneFlags.Station) != 0,
                startingLane = (lane.TrackFlags & TrackLaneFlags.StartingLane) != 0,
                endingLane = (lane.TrackFlags & TrackLaneFlags.EndingLane) != 0,
                turnLeft = (lane.TrackFlags & TrackLaneFlags.TurnLeft) != 0,
                turnRight = (lane.TrackFlags & TrackLaneFlags.TurnRight) != 0,
                trackTypes = lane.HasTrackLaneData ? lane.TrackTypes.ToString() : null,
                trackLaneDataPresent = lane.HasTrackLaneData,
                trainCompatible = lane.TrainCompatible,
                speedLimit = DiagRound(lane.SpeedLimit, 2),
                curviness = DiagRound(lane.Curviness, 3),
                maxCurviness = DiagRound(lane.MaxCurviness, 3),
                direction = (lane.Forward && lane.Backward) ? "both" : lane.Forward ? "forward" : "reverse",
            };
        }

        private object DiagEdgeJson(DiagRailEdgeInfo e)
        {
            return new
            {
                entity = DiagEntityJson(e.Edge),
                prefab = e.Prefab,
                length = DiagRound(e.Length, 2),
                startNode = e.StartNode != Entity.Null ? (object)DiagEntityJson(e.StartNode) : null,
                endNode = e.EndNode != Entity.Null ? (object)DiagEntityJson(e.EndNode) : null,
                from = new { x = DiagRound(e.Start.x, 2), z = DiagRound(e.Start.z, 2) },
                to = new { x = DiagRound(e.End.x, 2), z = DiagRound(e.End.z, 2) },
                partOfBuilding = e.PartOfBuilding,
                ownerBuilding = e.OwnerBuilding != Entity.Null ? (object)DiagEntityJson(e.OwnerBuilding) : null,
                ownerPrefab = e.OwnerPrefab,
                forwardAllowed = e.Forward,
                backwardAllowed = e.Backward,
                directionUnknown = e.DirectionUnknown,
                trackLaneCount = e.TrackLanes.Count,
                connectionLaneCount = e.ConnectionLanes.Count,
                otherLaneCount = e.OtherLanes,
                trackLanes = e.TrackLanes.Take(8).Select(l => DiagLaneJson(l)).ToList(),
                connectionLanes = e.ConnectionLanes.Take(6).Select(l => DiagLaneJson(l)).ToList(),
                lanesTruncated = e.TrackLanes.Count > 8 || e.ConnectionLanes.Count > 6,
            };
        }

        private Dictionary<string, object> DiagBuildRailProbe(TransportType routeType, bool routeCargo, bool hasProposal, string rawStops, List<DiagFreightStop> allStops, List<DiagFreightStop> cargoStops, int? existingCargoTrainLines)
        {
            PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
            var edges = new List<DiagRailEdgeInfo>();
            var edgesByEntity = new Dictionary<Entity, DiagRailEdgeInfo>();
            long trackLaneCount = 0, connectionLaneCount = 0, oneWayLanes = 0, twoWayLanes = 0, switchLanes = 0, stationLanes = 0;
            long startingLanes = 0, endingLanes = 0, invertLanes = 0;
            long outsideConnectionLanes = 0, allowCargoConnLanes = 0, trainConnLanes = 0, edgesWithTrack = 0, edgesWithConn = 0, dirUnknownEdges = 0;
            EntityQuery edgeQuery = EntityManager.CreateEntityQuery(new EntityQueryDesc
            {
                All = new[] { ComponentType.ReadOnly<Game.Net.Edge>(), ComponentType.ReadOnly<Game.Net.Curve>(), ComponentType.ReadOnly<PrefabRef>() },
                None = new[] { ComponentType.ReadOnly<Game.Tools.Temp>(), ComponentType.ReadOnly<Deleted>() },
            });
            using (NativeArray<Entity> edgeEntities = edgeQuery.ToEntityArray(Allocator.Temp))
            using (NativeArray<Game.Net.Edge> edgeData = edgeQuery.ToComponentDataArray<Game.Net.Edge>(Allocator.Temp))
            using (NativeArray<Game.Net.Curve> curves = edgeQuery.ToComponentDataArray<Game.Net.Curve>(Allocator.Temp))
            using (NativeArray<PrefabRef> refs = edgeQuery.ToComponentDataArray<PrefabRef>(Allocator.Temp))
            {
                for (int i = 0; i < edgeEntities.Length; i++)
                {
                    Entity edge = edgeEntities[i];
                    PrefabBase pb = prefabSystem.GetPrefab<PrefabBase>(refs[i].m_Prefab);
                    string name = pb != null ? pb.name : "";
                    if (name.IndexOf("train", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    if (pb is RoadPrefab || pb is PathwayPrefab) continue;
                    string lower = name.ToLowerInvariant();
                    if (lower.Contains("station") || lower.Contains("stop") || lower.Contains("depot")) continue;
                    var info = new DiagRailEdgeInfo
                    {
                        Edge = edge,
                        Prefab = name,
                        Length = curves[i].m_Length,
                        StartNode = edgeData[i].m_Start,
                        EndNode = edgeData[i].m_End,
                        Start = curves[i].m_Bezier.a,
                        End = curves[i].m_Bezier.d,
                    };
                    if (EntityManager.HasComponent<Game.Common.Owner>(edge))
                    {
                        Entity owner = EntityManager.GetComponentData<Game.Common.Owner>(edge).m_Owner;
                        if (owner != Entity.Null && EntityManager.Exists(owner))
                        {
                            info.PartOfBuilding = true;
                            info.OwnerBuilding = owner;
                            info.OwnerPrefab = PrefabNameOf(owner);
                        }
                    }
                    if (EntityManager.HasBuffer<Game.Net.SubLane>(edge))
                    {
                        DynamicBuffer<Game.Net.SubLane> lanes = EntityManager.GetBuffer<Game.Net.SubLane>(edge, isReadOnly: true);
                        for (int j = 0; j < lanes.Length; j++)
                        {
                            Entity lane = lanes[j].m_SubLane;
                            if (lane == Entity.Null || !EntityManager.Exists(lane)) continue;
                            Entity lanePrefabEntity = EntityManager.HasComponent<PrefabRef>(lane) ? EntityManager.GetComponentData<PrefabRef>(lane).m_Prefab : Entity.Null;
                            string lanePrefab = lanePrefabEntity != Entity.Null ? PrefabNameOf(lane) : null;
                            if (EntityManager.HasComponent<Game.Net.TrackLane>(lane))
                            {
                                Game.Net.TrackLane tl = EntityManager.GetComponentData<Game.Net.TrackLane>(lane);
                                var li = new DiagRailLaneInfo
                                {
                                    Lane = lane,
                                    Edge = edge,
                                    Prefab = lanePrefab,
                                    IsConnection = false,
                                    TrackFlags = tl.m_Flags,
                                    SpeedLimit = tl.m_SpeedLimit,
                                    Curviness = tl.m_Curviness,
                                };
                                if (lanePrefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.TrackLaneData>(lanePrefabEntity))
                                {
                                    Game.Prefabs.TrackLaneData tld = EntityManager.GetComponentData<Game.Prefabs.TrackLaneData>(lanePrefabEntity);
                                    li.HasTrackLaneData = true;
                                    li.TrackTypes = tld.m_TrackTypes;
                                    li.MaxCurviness = tld.m_MaxCurviness;
                                    li.TrainCompatible = (tld.m_TrackTypes & TrackTypes.Train) != 0;
                                }
                                else
                                {
                                    li.TrainCompatible = true;
                                }
                                if (!li.TrainCompatible) continue;
                                bool twoway = (tl.m_Flags & TrackLaneFlags.Twoway) != 0;
                                bool invert = (tl.m_Flags & TrackLaneFlags.Invert) != 0;
                                if (twoway) { li.Forward = true; li.Backward = true; }
                                else if (invert) { li.Backward = true; }
                                else { li.Forward = true; }
                                info.TrackLanes.Add(li);
                                trackLaneCount++;
                                if (twoway) twoWayLanes++; else oneWayLanes++;
                                if (invert) invertLanes++;
                                if ((tl.m_Flags & (TrackLaneFlags.Switch | TrackLaneFlags.DoubleSwitch)) != 0) switchLanes++;
                                if ((tl.m_Flags & TrackLaneFlags.Station) != 0) stationLanes++;
                                if ((tl.m_Flags & TrackLaneFlags.StartingLane) != 0) startingLanes++;
                                if ((tl.m_Flags & TrackLaneFlags.EndingLane) != 0) endingLanes++;
                            }
                            else if (EntityManager.HasComponent<Game.Net.ConnectionLane>(lane))
                            {
                                Game.Net.ConnectionLane cl = EntityManager.GetComponentData<Game.Net.ConnectionLane>(lane);
                                var li = new DiagRailLaneInfo
                                {
                                    Lane = lane,
                                    Edge = edge,
                                    Prefab = lanePrefab,
                                    IsConnection = true,
                                    ConnFlags = cl.m_Flags,
                                    TrackTypes = cl.m_TrackTypes,
                                    RoadTypes = cl.m_RoadTypes,
                                    TrainCompatible = (cl.m_TrackTypes & TrackTypes.Train) != 0,
                                };
                                info.ConnectionLanes.Add(li);
                                connectionLaneCount++;
                                if ((cl.m_Flags & ConnectionLaneFlags.Outside) != 0) outsideConnectionLanes++;
                                if ((cl.m_Flags & ConnectionLaneFlags.AllowCargo) != 0) allowCargoConnLanes++;
                                if (li.TrainCompatible) trainConnLanes++;
                            }
                            else
                            {
                                info.OtherLanes++;
                            }
                        }
                    }
                    foreach (DiagRailLaneInfo l in info.TrackLanes)
                    {
                        if (l.Forward) info.Forward = true;
                        if (l.Backward) info.Backward = true;
                    }
                    if (info.TrackLanes.Count == 0)
                    {
                        info.DirectionUnknown = true;
                        dirUnknownEdges++;
                    }
                    if (info.TrackLanes.Count > 0) edgesWithTrack++;
                    if (info.ConnectionLanes.Count > 0) edgesWithConn++;
                    edges.Add(info);
                    edgesByEntity[edge] = info;
                }
            }
            edgeQuery.Dispose();

            // directed + undirected graphs over shared net nodes
            var outArcs = new Dictionary<Entity, List<KeyValuePair<Entity, Entity>>>(); // fromNode -> list (toNode, edge)
            foreach (DiagRailEdgeInfo e in edges)
            {
                if (e.DirectionUnknown || e.StartNode == Entity.Null || e.EndNode == Entity.Null) continue;
                if (e.Forward)
                {
                    if (!outArcs.TryGetValue(e.StartNode, out var ol)) { ol = new List<KeyValuePair<Entity, Entity>>(); outArcs[e.StartNode] = ol; }
                    ol.Add(new KeyValuePair<Entity, Entity>(e.EndNode, e.Edge));
                }
                if (e.Backward)
                {
                    if (!outArcs.TryGetValue(e.EndNode, out var ol2)) { ol2 = new List<KeyValuePair<Entity, Entity>>(); outArcs[e.EndNode] = ol2; }
                    ol2.Add(new KeyValuePair<Entity, Entity>(e.StartNode, e.Edge));
                }
            }
            var uf = new Dictionary<Entity, Entity>();
            foreach (DiagRailEdgeInfo e in edges) uf[e.Edge] = e.Edge;
            var nodeOwner = new Dictionary<Entity, Entity>();
            foreach (DiagRailEdgeInfo e in edges)
            {
                foreach (Entity node in new[] { e.StartNode, e.EndNode })
                {
                    if (node == Entity.Null) continue;
                    if (nodeOwner.TryGetValue(node, out Entity first)) DiagUnion(uf, first, e.Edge);
                    else nodeOwner[node] = e.Edge;
                }
            }

            // ---- route prefab data
            string typeName = (routeCargo ? "cargo " : "passenger ") + TransitTypeName(routeType);
            bool resolved = TryResolveRoutePrefab(routeType, routeCargo, typeName, false, out Entity routePrefabEntity, out PrefabBase routePrefabBase, out BridgeResponse routePrefabError);
            double? snapDistance = null;
            Dictionary<string, object> routeRcd = null;
            if (resolved && routePrefabEntity != Entity.Null)
            {
                if (EntityManager.HasComponent<Game.Prefabs.RouteData>(routePrefabEntity))
                {
                    snapDistance = Math.Round(EntityManager.GetComponentData<Game.Prefabs.RouteData>(routePrefabEntity).m_SnapDistance, 3);
                }
                routeRcd = DiagDescribeRouteConnectionData(routePrefabEntity, "route prefab");
            }
            var routePrefabJson = new Dictionary<string, object>(StringComparer.Ordinal)
            {
                ["name"] = resolved && routePrefabBase != null ? routePrefabBase.name : null,
                ["resolved"] = resolved,
                ["locked"] = !resolved && routePrefabError != null && routePrefabError.Status == 409,
                ["error"] = resolved || routePrefabError == null ? null : EncodingMessage(routePrefabError),
                ["snapDistanceMeters"] = snapDistance,
                ["routeConnectionData"] = routeRcd,
            };

            // ---- per-stop probe (active cargo train stops + active cargo train outside connections)
            var blockers = new List<object>();
            var probeStops = new List<Dictionary<string, object>>();
            var probeByEntity = new Dictionary<Entity, Dictionary<string, object>>();
            List<DiagFreightStop> trainStops = cargoStops.Where(s => s.Type == "train").ToList();
            foreach (DiagFreightStop s in trainStops)
            {
                if (!s.Active) continue; // inactive legacy stops are already reported by issues[]; probe focuses on currently active cargo train stops + outside connections
                Dictionary<string, object> ps = DiagProbeOneStop(s, prefabSystem, edges, edgesByEntity, uf, routeRcd, blockers);
                probeStops.Add(ps);
                probeByEntity[s.Entity] = ps;
            }

            // ---- reachability pairs: each active local cargo train stop vs each active cargo train outside connection
            var pairs = new List<object>();
            List<DiagFreightStop> localStops = trainStops.Where(s => s.Active && !s.OutsideConnection).ToList();
            List<DiagFreightStop> outsideStops = trainStops.Where(s => s.Active && s.OutsideConnection).ToList();
            foreach (DiagFreightStop a in localStops)
            {
                foreach (DiagFreightStop b in outsideStops)
                {
                    object pair = DiagProbePair(a.Entity, b.Entity, probeByEntity, outArcs, edges, uf, blockers, true);
                    pairs.Add(pair);
                }
            }
            // ---- proposal pairs (from the ?stops list, when supplied)
            var proposalPairs = new List<object>();
            if (hasProposal && routeType == TransportType.Train && routeCargo && !string.IsNullOrEmpty(rawStops))
            {
                var resolvedStops = new List<KeyValuePair<string, Entity>>();
                foreach (string itemRaw in rawStops.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string item = itemRaw.Trim();
                    Entity resolvedStop = Entity.Null;
                    if (TryParseEntityRef(item, out Entity input) && EntityManager.Exists(input))
                    {
                        if (IsValidRouteStop(input, routeType, routeCargo)) resolvedStop = input;
                        else if (TryFindRouteStopInBuilding(input, routeType, routeCargo, out Entity found)) resolvedStop = found;
                    }
                    if (resolvedStop != Entity.Null) resolvedStops.Add(new KeyValuePair<string, Entity>(item, resolvedStop));
                }
                for (int i = 0; i + 1 < resolvedStops.Count; i++)
                {
                    Entity fromStop = resolvedStops[i].Value;
                    Entity toStop = resolvedStops[i + 1].Value;
                    foreach (Entity ent in new[] { fromStop, toStop })
                    {
                        if (!probeByEntity.ContainsKey(ent))
                        {
                            var fake = allStops.FirstOrDefault(x => x.Entity == ent);
                            if (fake == null)
                            {
                                DiagFreightStop synth = DiagMakeStopFromEntity(ent);
                                fake = synth;
                            }
                            probeByEntity[ent] = DiagProbeOneStop(fake, prefabSystem, edges, edgesByEntity, uf, routeRcd, blockers);
                        }
                    }
                    proposalPairs.Add(DiagProbePair(fromStop, toStop, probeByEntity, outArcs, edges, uf, blockers, false));
                }
            }

            // ---- sample edges: owned by station chains first, then nearest to active cargo train stops (capped)
            var priorityEdges = new List<Entity>();
            foreach (Dictionary<string, object> ps in probeStops)
            {
                if (ps.TryGetValue("resolvedRailEdges", out object re) && re is List<Entity> rel)
                {
                    foreach (Entity e in rel) if (!priorityEdges.Contains(e)) priorityEdges.Add(e);
                }
            }
            foreach (DiagFreightStop s in trainStops.Where(x => x.Active).OrderBy(x => x.Entity.Index))
            {
                foreach (DiagRailEdgeInfo e in edges.OrderBy(x => math.distance(new float2((x.Start.x + x.End.x) * 0.5f, (x.Start.z + x.End.z) * 0.5f), new float2(s.Position.x, s.Position.z))).Take(3))
                {
                    if (!priorityEdges.Contains(e.Edge)) priorityEdges.Add(e.Edge);
                }
            }
            foreach (DiagRailEdgeInfo e in edges) if (!priorityEdges.Contains(e.Edge)) priorityEdges.Add(e.Edge);
            var sampleEdges = priorityEdges.Take(30).Where(e => edgesByEntity.ContainsKey(e)).Select(e => DiagEdgeJson(edgesByEntity[e])).ToList();

            // ---- dedupe blockers by (code, scope entity)
            var seen = new HashSet<string>(StringComparer.Ordinal);
            var uniqueBlockers = new List<object>();
            foreach (object b in blockers)
            {
                string key = (b.GetType().GetProperty("code")?.GetValue(b)?.ToString() ?? "?") + "|" + (b.GetType().GetProperty("scope")?.GetValue(b)?.ToString() ?? "");
                if (seen.Add(key)) uniqueBlockers.Add(b);
            }

            var probe = new Dictionary<string, object>(StringComparer.Ordinal)
            {
                ["method"] = "directed-lane-reachability-v1",
                ["confidence"] = "graph-heuristic-not-native-pathfinder",
                ["nativePathfind"] = false,
                ["applied"] = false,
                ["performedBy"] = "read-only ECS enumeration (no PathfindSetupSystem/RouteToolSystem/ApplyMode/Queue*/CreateEntity calls)",
                ["counts"] = new
                {
                    edges = edges.Count,
                    edgesWithTrackLane = edgesWithTrack,
                    edgesWithConnectionLane = edgesWithConn,
                    edgesDirectionUnknown = dirUnknownEdges,
                    trackLanes = trackLaneCount,
                    connectionLanes = connectionLaneCount,
                    oneWayTrackLanes = oneWayLanes,
                    twoWayTrackLanes = twoWayLanes,
                    invertLanes,
                    switchLanes,
                    stationLanes,
                    startingLanes,
                    endingLanes,
                    connectionLanesOutside = outsideConnectionLanes,
                    connectionLanesAllowCargo = allowCargoConnLanes,
                    connectionLanesTrainCompatible = trainConnLanes,
                },
                ["routePrefab"] = routePrefabJson,
                ["routeConnectionDataMismatches"] = DiagRouteConnectionMismatches(routeRcd, probeByEntity),
                ["stops"] = probeStops.Select(p => p.Where(kv => kv.Key != "resolvedRailEdges" && kv.Key != "resolvedStartNodes" && kv.Key != "resolvedTargetNodes").ToDictionary(kv => kv.Key, kv => kv.Value)).ToList(),
                ["pairs"] = pairs,
                ["proposalPairs"] = proposalPairs,
                ["blockers"] = uniqueBlockers,
                ["sampleEdges"] = sampleEdges,
                ["edgesTruncated"] = priorityEdges.Count > 30,
                ["existingCargoTrainLinesInService"] = existingCargoTrainLines,
                ["existingCargoTrainLinesSource"] = existingCargoTrainLines.HasValue
                    ? "cargoRouteCounts[\"train\"] computed from GET /transit/lines (limit 200; lines with isCargo=true and type=train) in the same request; also exposed as existingCargoRoutes.counts.train"
                    : null,
                ["existingCargoTrainLinesUnavailableReason"] = existingCargoTrainLines.HasValue
                    ? null
                    : "GET /transit/lines returned no parseable \"lines\" array, so the cargo-train line count is unknown (null, never a fabricated 0)",
                ["nativePathInfo"] = new
                {
                    available = false,
                    reason = existingCargoTrainLines == 0
                        ? "no existing cargo train line/service path is read; native PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)"
                        : existingCargoTrainLines > 0
                            ? "existing cargo train line(s) are present (count read separately), but their native path information is not read by this probe; native PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)"
                            : "cargo train line count is unavailable; native path information is not read and PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)",
                },
                ["directedGraphRules"] = "nodes = shared net nodes (Edge.m_Start/m_End); arcs from TrackLane lanes: Twoway = both directions, Invert = reverse relative to edge curve, otherwise forward; edges with no train TrackLane have unknown direction and are not guessed; track types read from prefab TrackLaneData.m_TrackTypes (Train only); starting/ending/switch/turn/station flags are reported, turn permission rules are not guessed",
                ["coverage"] = new
                {
                    trackLaneFlags = trackLaneCount > 0,
                    trackLaneData = edgesWithTrack > 0,
                    connectionLaneFlags = connectionLaneCount > 0,
                    routeConnectionData = routeRcd != null && routeRcd.ContainsKey("found") && (bool)routeRcd["found"],
                    ownerChain = probeStops.Any(p => ((List<object>)p["stationChain"]).Count > 0),
                    directedReachability = edgesWithTrack > 0,
                    nativePathfind = false,
                    applied = false,
                    limitations = new[]
                    {
                        "directed reachability is a static graph heuristic; it is NOT the game's native pathfinder and cannot prove a cargo line can be created or used (no vehicles/signals/direction reservation/station scheduling)",
                        "Twoway/Invert/Station/StartingLane/EndingLane/Switch flags are observed ECS fields; their exact runtime precedence for pathfinding is not validated; unknown direction yields reachable:null, never a guess",
                        "no RouteToolSystem/BridgeTransitToolSystem/PathfindSetupSystem/ApplyMode/Queue*/CreateEntity call is made by this probe",
                    },
                },
            };
            return probe;
        }

        private DiagFreightStop DiagMakeStopFromEntity(Entity stop)
        {
            var s = new DiagFreightStop { Entity = stop };
            if (EntityManager.HasComponent<PrefabRef>(stop)) s.Prefab = PrefabNameOf(stop);
            if (EntityManager.HasComponent<Transform>(stop)) s.Position = EntityManager.GetComponentData<Transform>(stop).m_Position;
            if (EntityManager.HasComponent<PrefabRef>(stop))
            {
                Entity p = EntityManager.GetComponentData<PrefabRef>(stop).m_Prefab;
                if (p != Entity.Null && EntityManager.HasComponent<TransportStopData>(p))
                {
                    TransportStopData d = EntityManager.GetComponentData<TransportStopData>(p);
                    s.Type = TransitTypeName(d.m_TransportType);
                    s.Cargo = d.m_CargoTransport;
                    s.Passenger = d.m_PassengerTransport;
                }
            }
            s.Active = EntityManager.HasComponent<Game.Routes.TransportStop>(stop) && (EntityManager.GetComponentData<Game.Routes.TransportStop>(stop).m_Flags & StopFlags.Active) != 0;
            s.OutsideConnection = EntityManager.HasComponent<Game.Objects.OutsideConnection>(stop) || (s.Prefab ?? "").IndexOf("Outside Connection", StringComparison.OrdinalIgnoreCase) >= 0;
            if (EntityManager.HasComponent<Game.Common.Owner>(stop)) s.Station = EntityManager.GetComponentData<Game.Common.Owner>(stop).m_Owner;
            s.StationPrefab = s.Station != Entity.Null && EntityManager.Exists(s.Station) ? PrefabNameOf(s.Station) : null;
            return s;
        }

        private Dictionary<string, object> DiagProbeOneStop(DiagFreightStop s, PrefabSystem prefabSystem, List<DiagRailEdgeInfo> edges, Dictionary<Entity, DiagRailEdgeInfo> edgesByEntity, Dictionary<Entity, Entity> uf, Dictionary<string, object> routeRcd, List<object> blockers)
        {
            var d = new Dictionary<string, object>(StringComparer.Ordinal);
            string refText = s.Entity.Index.ToString(CultureInfo.InvariantCulture) + ":" + s.Entity.Version.ToString(CultureInfo.InvariantCulture);
            d["stop"] = refText;
            d["entity"] = DiagEntityJson(s.Entity);
            d["prefab"] = s.Prefab ?? PrefabNameOf(s.Entity);
            d["name"] = s.Name;
            d["position"] = new { x = DiagRound(s.Position.x, 2), y = DiagRound(s.Position.y, 2), z = DiagRound(s.Position.z, 2) };
            d["active"] = s.Active;
            d["cargo"] = s.Cargo;
            d["passenger"] = s.Passenger;
            d["outsideConnection"] = s.OutsideConnection;
            d["stopFlags"] = DiagStopRuntimeFlags(s.Entity);
            Entity prefabEntity = EntityManager.HasComponent<PrefabRef>(s.Entity) ? EntityManager.GetComponentData<PrefabRef>(s.Entity).m_Prefab : Entity.Null;
            object stopData = null;
            if (prefabEntity != Entity.Null && EntityManager.HasComponent<TransportStopData>(prefabEntity))
            {
                TransportStopData td = EntityManager.GetComponentData<TransportStopData>(prefabEntity);
                stopData = new { transportType = TransitTypeName(td.m_TransportType), passengerTransport = td.m_PassengerTransport, cargoTransport = td.m_CargoTransport, accessDistance = DiagRound(td.m_AccessDistance, 3), comfortFactor = DiagRound(td.m_ComfortFactor, 3), loadingFactor = DiagRound(td.m_LoadingFactor, 3), boardingTime = DiagRound(td.m_BoardingTime, 3) };
            }
            d["transportStopData"] = stopData;
            Dictionary<string, object> stopRcd = prefabEntity != Entity.Null ? DiagDescribeRouteConnectionData(prefabEntity, "stop prefab") : null;
            d["routeConnectionData"] = stopRcd;

            // station owner chain: stop Owner -> building Owner -> ... (also record Attached parent per node)
            var chain = new List<object>();
            var chainEntities = new HashSet<Entity>();
            Entity cursor = Entity.Null;
            if (EntityManager.HasComponent<Game.Common.Owner>(s.Entity)) cursor = EntityManager.GetComponentData<Game.Common.Owner>(s.Entity).m_Owner;
            if (cursor == Entity.Null && EntityManager.HasComponent<Game.Objects.Attached>(s.Entity)) cursor = EntityManager.GetComponentData<Game.Objects.Attached>(s.Entity).m_Parent;
            bool anyCargoStation = false;
            for (int depth = 0; depth < 4 && cursor != Entity.Null && EntityManager.Exists(cursor) && !chainEntities.Contains(cursor); depth++)
            {
                chainEntities.Add(cursor);
                Entity cp = EntityManager.HasComponent<PrefabRef>(cursor) ? EntityManager.GetComponentData<PrefabRef>(cursor).m_Prefab : Entity.Null;
                string cprefab = cp != Entity.Null ? PrefabNameOf(cursor) : null;
                bool hasCts = EntityManager.HasComponent<Game.Buildings.CargoTransportStation>(cursor);
                bool hasTs = EntityManager.HasComponent<Game.Buildings.TransportStation>(cursor);
                bool hasCtsData = cp != Entity.Null && EntityManager.HasComponent<Game.Prefabs.CargoTransportStationData>(cp);
                bool hasTsData = cp != Entity.Null && EntityManager.HasComponent<Game.Prefabs.TransportStationData>(cp);
                if (hasCts) anyCargoStation = true;
                bool? enabled = null;
                if (EntityManager.HasComponent<Building>(cursor))
                {
                    enabled = (EntityManager.GetComponentData<Building>(cursor).m_OptionMask & (1u << (int)BuildingOption.Inactive)) == 0u;
                }
                Entity nextOwner = EntityManager.HasComponent<Game.Common.Owner>(cursor) ? EntityManager.GetComponentData<Game.Common.Owner>(cursor).m_Owner : Entity.Null;
                Entity attachedParent = EntityManager.HasComponent<Game.Objects.Attached>(cursor) ? EntityManager.GetComponentData<Game.Objects.Attached>(cursor).m_Parent : Entity.Null;
                chain.Add(new
                {
                    entity = DiagEntityJson(cursor),
                    prefab = cprefab,
                    enabled,
                    hasCargoTransportStation = hasCts,
                    hasTransportStation = hasTs,
                    cargoTransportStationData = hasCtsData,
                    transportStationData = hasTsData,
                    cargoTransportStationWorkAmount = hasCts ? (object)DiagRound(EntityManager.GetComponentData<Game.Buildings.CargoTransportStation>(cursor).m_WorkAmount, 4) : null,
                    routeConnectionData = cp != Entity.Null ? DiagDescribeRouteConnectionData(cp, "station-chain prefab") : null,
                    nextOwner = nextOwner != Entity.Null ? (object)DiagEntityJson(nextOwner) : null,
                    attachedParent = attachedParent != Entity.Null ? (object)DiagEntityJson(attachedParent) : null,
                });
                cursor = nextOwner != Entity.Null && nextOwner != cursor ? nextOwner : Entity.Null;
            }
            d["stationChain"] = chain;
            d["stationChainAnyCargoTransportStation"] = anyCargoStation;

            // rail access edges: edges whose Owner is in chainEntities; fallback nearest rail edge <= 250 m
            var owned = new List<DiagRailEdgeInfo>();
            foreach (DiagRailEdgeInfo e in edges) if (e.OwnerBuilding != Entity.Null && chainEntities.Contains(e.OwnerBuilding)) owned.Add(e);
            string accessSource = owned.Count > 0 ? "owner_chain_edges" : "none";
            List<DiagRailEdgeInfo> resolvedEdges = owned;
            if (resolvedEdges.Count == 0)
            {
                List<DiagRailEdgeInfo> near = edges.OrderBy(e => math.distance(new float2((e.Start.x + e.End.x) * 0.5f, (e.Start.z + e.End.z) * 0.5f), new float2(s.Position.x, s.Position.z)))
                    .Where(e => math.distance(new float2((e.Start.x + e.End.x) * 0.5f, (e.Start.z + e.End.z) * 0.5f), new float2(s.Position.x, s.Position.z)) <= 250f).Take(6).ToList();
                if (near.Count > 0)
                {
                    resolvedEdges = near;
                    accessSource = "nearest_edges_midpoint_within_250m_heuristic";
                }
            }
            d["railAccessSource"] = accessSource;
            d["ownedRailEdgeCount"] = owned.Count;
            var resolvedEdgeEntities = resolvedEdges.Select(e => e.Edge).ToList();
            d["resolvedRailEdges"] = resolvedEdgeEntities;
            d["railEdges"] = resolvedEdges.Take(6).Select(e => (object)DiagEdgeJson(e)).ToList();

            // access lanes (track lanes on resolved edges)
            var startLanes = new List<DiagRailLaneInfo>();
            foreach (DiagRailEdgeInfo e in resolvedEdges) startLanes.AddRange(e.TrackLanes);
            d["startLanes"] = startLanes.Take(16).Select(l => (object)DiagLaneJson(l)).ToList();
            d["startLaneCount"] = startLanes.Count;
            var nodeSet = new HashSet<Entity>();
            foreach (DiagRailEdgeInfo e in resolvedEdges)
            {
                if (e.StartNode != Entity.Null) nodeSet.Add(e.StartNode);
                if (e.EndNode != Entity.Null) nodeSet.Add(e.EndNode);
            }
            d["resolvedStartNodes"] = nodeSet;

            // stop-level blockers (observed ECS fields vs hypotheses kept separate)
            object flagsObj = d["stopFlags"];
            bool allowEnter = flagsObj.GetType().GetProperty("allowEnter") != null && flagsObj.GetType().GetProperty("allowEnter").GetValue(flagsObj) is bool ae && ae;
            if (!allowEnter)
            {
                blockers.Add(new { code = "stop_missing_allow_enter", confidence = "observed-ecs", scope = refText, stop = refText, detail = "TransportStop.m_Flags has no AllowEnter bit; whether this blocks cargo boarding is not validated" });
            }
            if (!s.OutsideConnection && !anyCargoStation)
            {
                blockers.Add(new { code = "station_not_cargo_transport_station", confidence = "observed-ecs", scope = refText, stop = refText, detail = "no building in the stop's Owner chain has Game.Buildings.CargoTransportStation" });
            }
            if (owned.Count == 0)
            {
                blockers.Add(new { code = "station_no_owned_rail_edges", confidence = "observed-ecs", scope = refText, stop = refText, detail = "no Train edge has Owner in the stop's station Owner chain; access edges fall back to nearest midpoint (250 m heuristic) if any" });
            }
            if (stopRcd == null || !(bool)stopRcd["found"])
            {
                blockers.Add(new { code = "route_connection_data_missing_on_stop", confidence = "observed-ecs", scope = refText, stop = refText, detail = "stop prefab entity has no Game.Prefabs.RouteConnectionData component" });
            }
            if (startLanes.Count == 0)
            {
                blockers.Add(new { code = "stop_lane_not_found", confidence = "observed-ecs", scope = refText, stop = refText, detail = "no train-compatible TrackLane found on resolved rail edges" });
            }
            else
            {
                bool anyOutgoingForward = false;
                foreach (DiagRailEdgeInfo e in resolvedEdges)
                {
                    if (e.Forward || e.Backward) anyOutgoingForward = true;
                }
                if (!anyOutgoingForward)
                {
                    blockers.Add(new { code = "stop_no_outgoing_lane", confidence = "observed-ecs", scope = refText, stop = refText, detail = "resolved rail edges around the stop have no train-compatible TrackLane with a known direction" });
                }
            }
            return d;
        }

        private object DiagProbePair(Entity fromStop, Entity toStop, Dictionary<Entity, Dictionary<string, object>> probeByEntity, Dictionary<Entity, List<KeyValuePair<Entity, Entity>>> outArcs, List<DiagRailEdgeInfo> edges, Dictionary<Entity, Entity> uf, List<object> blockers, bool addBlockers)
        {
            string fromRef = fromStop.Index.ToString(CultureInfo.InvariantCulture) + ":" + fromStop.Version.ToString(CultureInfo.InvariantCulture);
            string toRef = toStop.Index.ToString(CultureInfo.InvariantCulture) + ":" + toStop.Version.ToString(CultureInfo.InvariantCulture);
            probeByEntity[fromStop].TryGetValue("resolvedStartNodes", out object snObj);
            probeByEntity[toStop].TryGetValue("resolvedStartNodes", out object tnObj);
            var sn = snObj as HashSet<Entity> ?? new HashSet<Entity>();
            var tn = tnObj as HashSet<Entity> ?? new HashSet<Entity>();
            var reasonCodes = new List<string>();
            bool? reachable = null;
            int hops = -1;
            string confidence = "graph-heuristic-not-native-pathfinder";
            bool startUnknown = false, targetUnknown = false;
            var startEdgeInfos = edges.Where(e => sn.Contains(e.StartNode) || sn.Contains(e.EndNode)).ToList();
            var targetEdgeInfos = edges.Where(e => tn.Contains(e.StartNode) || tn.Contains(e.EndNode)).ToList();
            if (startEdgeInfos.Any(e => e.DirectionUnknown)) startUnknown = true;
            if (targetEdgeInfos.Any(e => e.DirectionUnknown)) targetUnknown = true;
            bool undirectedConnected = false;
            if (startEdgeInfos.Count > 0 && targetEdgeInfos.Count > 0)
            {
                Entity rs = DiagFind(uf, startEdgeInfos[0].Edge);
                foreach (DiagRailEdgeInfo e in targetEdgeInfos) if (DiagFind(uf, e.Edge) == rs) undirectedConnected = true;
            }
            if (sn.Count == 0 || tn.Count == 0)
            {
                reachable = null;
                reasonCodes.Add(sn.Count == 0 ? "from_stop_no_rail_nodes" : "to_stop_no_rail_nodes");
            }
            else
            {
                // directed BFS from -> to
                var visited = new HashSet<Entity>();
                var q = new Queue<KeyValuePair<Entity, int>>();
                foreach (Entity s in sn) if (visited.Add(s)) q.Enqueue(new KeyValuePair<Entity, int>(s, 0));
                bool directedReach = false;
                while (q.Count > 0)
                {
                    var cur = q.Dequeue();
                    if (tn.Contains(cur.Key)) { directedReach = true; hops = cur.Value; break; }
                    if (!outArcs.TryGetValue(cur.Key, out var next)) continue;
                    foreach (var n in next) if (visited.Add(n.Key)) q.Enqueue(new KeyValuePair<Entity, int>(n.Key, cur.Value + 1));
                }
                if (directedReach)
                {
                    reachable = true;
                }
                else if (!undirectedConnected)
                {
                    reachable = false;
                    reasonCodes.Add("line_break_gap");
                }
                else
                {
                    // Reverse reachability: is there a directed path target -> source? BFS from the
                    // TARGET node set along OUT arcs and check whether it reaches the SOURCE set.
                    // (Walking the reverse adjacency from tn would answer "can source reach target"
                    // again, which is the forward relation we already know is false here.)
                    var rev = new HashSet<Entity>();
                    var rq = new Queue<Entity>();
                    foreach (Entity t in tn) if (rev.Add(t)) rq.Enqueue(t);
                    bool reverseReach = false;
                    while (rq.Count > 0)
                    {
                        Entity cur = rq.Dequeue();
                        if (sn.Contains(cur)) { reverseReach = true; break; }
                        if (!outArcs.TryGetValue(cur, out var nextFromTarget)) continue;
                        foreach (var n in nextFromTarget) if (rev.Add(n.Key)) rq.Enqueue(n.Key);
                    }
                    if (reverseReach)
                    {
                        reachable = false;
                        reasonCodes.Add("one_way_against_route");
                    }
                    else if (startUnknown || targetUnknown)
                    {
                        reachable = null;
                        reasonCodes.Add("direction_unknown_edges_on_path");
                    }
                    else
                    {
                        reachable = false;
                        reasonCodes.Add("switch_no_turn_or_direction_conflict");
                    }
                }
            }
            if (reachable != true) reasonCodes.Add("native_unknown");
            if (addBlockers && reachable != true)
            {
                foreach (string code in reasonCodes.Where(c => c != "native_unknown"))
                {
                    string c = code;
                    string conf = (c == "line_break_gap" || c.StartsWith("from_stop") || c.StartsWith("to_stop")) ? "observed-ecs-graph" : "hypothesis";
                    blockers.Add(new { code = c, confidence = conf, scope = fromRef + "->" + toRef, fromStop = fromRef, toStop = toRef, detail = c == "one_way_against_route" ? "undirected rail graph connects the stops but the directed lane model only reaches in the reverse direction (Invert/Twoway flags)" : c == "switch_no_turn_or_direction_conflict" ? "undirected connectivity exists but the directed lane model finds no permitted path; turn/switch rules are not guessed" : c == "line_break_gap" ? "no shared net-node component between the stops' rail edges" : "no directional rail path could be established in the static model" });
                }
            }
            return new
            {
                fromStop = fromRef,
                toStop = toRef,
                reachable,
                direction = "from_to",
                directedHops = hops >= 0 ? (int?)hops : null,
                undirectedConnected,
                startNodeCount = sn.Count,
                targetNodeCount = tn.Count,
                startEdgeCount = startEdgeInfos.Count,
                targetEdgeCount = targetEdgeInfos.Count,
                directionUnknownEdgesAtStops = startUnknown || targetUnknown,
                reasonCodes,
                confidence,
                nativePathfind = false,
                note = "static directed-lane reachability heuristic only; reachable:true does NOT prove the native pathfinder or a cargo line works",
            };
        }

        private List<object> DiagRouteConnectionMismatches(Dictionary<string, object> routeRcd, Dictionary<Entity, Dictionary<string, object>> probeByEntity)
        {
            var mismatches = new List<object>();
            if (routeRcd == null || !(bool)routeRcd["found"]) return mismatches;
            string routeTrack = routeRcd["routeTrackType"] as string ?? "";
            string routeConn = routeRcd["routeConnectionType"] as string ?? "";
            if (routeTrack.IndexOf("Train", StringComparison.OrdinalIgnoreCase) < 0)
            {
                mismatches.Add(new { code = "track_type_mismatch", confidence = "observed-ecs", scope = "routePrefab", detail = "route prefab RouteConnectionData.m_RouteTrackType=" + routeTrack + " has no Train flag" });
            }
            if (routeConn.IndexOf("Track", StringComparison.OrdinalIgnoreCase) < 0 && routeConn.IndexOf("Cargo", StringComparison.OrdinalIgnoreCase) < 0)
            {
                mismatches.Add(new { code = "route_connection_type_mismatch", confidence = "observed-ecs", scope = "routePrefab", detail = "route prefab RouteConnectionData.m_RouteConnectionType=" + routeConn + " (expected Track/Cargo for a cargo train route)" });
            }
            foreach (KeyValuePair<Entity, Dictionary<string, object>> kv in probeByEntity)
            {
                if (!kv.Value.TryGetValue("routeConnectionData", out object sObj) || !(sObj is Dictionary<string, object> sr) || !(bool)sr["found"]) continue;
                string stopRef = kv.Value.TryGetValue("stop", out object refObj) ? refObj as string : kv.Key.ToString();
                string accessTrack = sr["accessTrackType"] as string ?? "";
                string accessConn = sr["accessConnectionType"] as string ?? "";
                if (accessTrack.IndexOf("Train", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    mismatches.Add(new { code = "track_type_mismatch", confidence = "observed-ecs", scope = stopRef, detail = "stop prefab RouteConnectionData.m_AccessTrackType=" + accessTrack + " has no Train flag" });
                }
                if ((sr["requireAuthorization"] is bool ra && ra) || (sr["pathAccessRequirement"] as string ?? "None") != "None")
                {
                    mismatches.Add(new { code = "authorization_required", confidence = "observed-ecs", scope = stopRef, detail = "stop prefab requires authorization/path access (" + (sr["pathAccessRequirement"] as string) + ")" });
                }
                if (accessConn != "None" && routeConn != "None" && accessConn != routeConn)
                {
                    mismatches.Add(new { code = "access_connection_type_mismatch", confidence = "observed-ecs", scope = stopRef, detail = "stop accessConnectionType=" + accessConn + " vs route routeConnectionType=" + routeConn });
                }
            }
            return mismatches;
        }
    }
}
