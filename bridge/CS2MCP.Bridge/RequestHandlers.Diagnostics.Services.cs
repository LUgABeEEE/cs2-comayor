using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Game.Buildings;
using Game.City;
using Game.Common;
using Game.Companies;
using Game.Prefabs;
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
    /// Read-only public-service diagnostics (t11 / P0-B2a):
    ///   GET /city/service-diagnostics?service=all|deathcare|healthcare|garbage|education|fire|police|parks
    ///       [&includeBuildings=true] [&x=&z=&radius=] [&limit=1..500] [&offset=0] [&includeCoverage=false]
    /// Lists service buildings from ECS (real components, WorkProvider, Employee, Efficiency, raw
    /// native fields), maps in-world warning icons to services, and reports the
    /// /city/service-budgets cross-check WITHOUT its unreliable "buildings" field.
    /// Fields that cannot be measured reliably (capacity, load, coverage score, unmet causes)
    /// stay null with coverageFlags=false; nothing is fabricated and nothing is written.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private static readonly string[] kDiagServiceKeys = { "deathcare", "healthcare", "garbage", "education", "fire", "police", "parks" };

        private sealed class DiagServiceBuilding
        {
            public Entity Entity;
            public string Prefab;
            public string Service;
            public string Kind;
            public float3 Position;
            public uint OptionMask;
            public bool Inactive;
            public bool Enabled;
            public int? Employees;
            public int? MaxWorkers;
            public float? EfficiencyRaw;
            public Dictionary<string, object> NativeRaw;
            public Dictionary<string, object> FacilityData;
            public long? Capacity;
            public string CapacityBasis;
            public string CapacityUnavailableReason;
            public long? Load;
            public string LoadBasis;
            public string LoadUnavailableReason;
            public object Hearses;
            public long? ConfiguredHearseCapacity;
            public long? ConfiguredStorageCapacity;
            public long? ConfiguredCorpseCapacity;
            public int? OwnedHearsedCount;
            public int? HearseCount;
            public int[] HearseFlagsCounts;
            public List<string> Flags = new List<string>();
        }

        private static string DiagServiceLabel(string key)
        {
            switch (key)
            {
                case "deathcare": return "Health & Deathcare";
                case "healthcare": return "Healthcare";
                case "garbage": return "Garbage";
                case "education": return "Education";
                case "fire": return "Fire & Rescue";
                case "police": return "Police";
                case "parks": return "Parks & Recreation";
                default: return key;
            }
        }

        /// <summary>Game.Buildings.Efficiency is a buffer element; first entry holds the building's efficiency.</summary>
        private float? DiagReadEfficiency(Entity building)
        {
            if (!EntityManager.HasBuffer<Game.Buildings.Efficiency>(building))
            {
                return null;
            }
            DynamicBuffer<Game.Buildings.Efficiency> buffer = EntityManager.GetBuffer<Game.Buildings.Efficiency>(building, isReadOnly: true);
            if (buffer.Length == 0)
            {
                return null;
            }
            return buffer[0].m_Efficiency;
        }

        private string DiagClassifyServiceBuilding(Entity building, string prefabName, out string kind)
        {
            kind = null;
            string n = (prefabName ?? string.Empty).ToLowerInvariant();
            if (n.Contains("crematorium") || n.Contains("cemetery") || n.Contains("mortuary") || n.Contains("ruin") || n.Contains("grave")
                || EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(building))
            {
                kind = n.Contains("ruin") ? "ruin" : n.Contains("crematorium") ? "crematorium" : (n.Contains("cemetery") || n.Contains("grave")) ? "cemetery" : "deathcare_facility";
                return "deathcare";
            }
            if (n.Contains("hospital") || n.Contains("clinic") || n.Contains("medical")
                || EntityManager.HasComponent<Game.Buildings.Hospital>(building))
            {
                kind = n.Contains("hospital") ? "hospital" : (n.Contains("clinic") || n.Contains("medical")) ? "clinic" : "hospital";
                return "healthcare";
            }
            if (n.Contains("landfill") || n.Contains("incineration") || n.Contains("recycl") || n.Contains("garbage") || n.Contains("waste")
                || EntityManager.HasComponent<Game.Buildings.GarbageFacility>(building))
            {
                kind = n.Contains("landfill") ? "landfill" : n.Contains("incineration") ? "incineration" : n.Contains("recycl") ? "recycling" : "garbage_facility";
                return "garbage";
            }
            if (n.Contains("university") || n.Contains("college") || n.Contains("school") || n.Contains("education")
                || EntityManager.HasComponent<Game.Buildings.School>(building))
            {
                kind = n.Contains("university") ? "university" : n.Contains("college") ? "college" : (n.Contains("highschool") || n.Contains("high school") || n.Contains("high_school")) ? "high_school" : n.Contains("school") ? "school" : "education_facility";
                return "education";
            }
            if (EntityManager.HasComponent<Game.Buildings.FireStation>(building) || n.Contains("firehouse") || n.Contains("firestation") || n.Contains("fire station") || n.Contains("fire house"))
            {
                kind = n.Contains("firehouse") ? "fire_house" : "fire_station";
                return "fire";
            }
            if (EntityManager.HasComponent<Game.Buildings.PoliceStation>(building) || n.Contains("policestation") || n.Contains("police station") || n.Contains("police"))
            {
                kind = "police_station";
                return "police";
            }
            if (EntityManager.HasComponent<Game.Buildings.ParkMaintenance>(building) || n.Contains("parkmaintenance") || n.Contains("park maintenance"))
            {
                kind = "park_maintenance_depot";
                return "parks";
            }
            return null;
        }

        private DiagServiceBuilding DiagDescribeServiceBuilding(Entity building, string prefabName, string service, string kind)
        {
            Transform t = EntityManager.GetComponentData<Transform>(building);
            Building b = EntityManager.GetComponentData<Building>(building);
            bool inactive = (b.m_OptionMask & (1u << (int)BuildingOption.Inactive)) != 0u;
            var record = new DiagServiceBuilding
            {
                Entity = building,
                Prefab = prefabName,
                Service = service,
                Kind = kind,
                Position = t.m_Position,
                OptionMask = b.m_OptionMask,
                Inactive = inactive,
                Enabled = !inactive,
                Employees = EntityManager.HasBuffer<Game.Companies.Employee>(building) ? EntityManager.GetBuffer<Game.Companies.Employee>(building, isReadOnly: true).Length : (int?)null,
                MaxWorkers = EntityManager.HasComponent<Game.Companies.WorkProvider>(building) ? EntityManager.GetComponentData<Game.Companies.WorkProvider>(building).m_MaxWorkers : (int?)null,
                EfficiencyRaw = DiagReadEfficiency(building),
                NativeRaw = new Dictionary<string, object>(),
                FacilityData = new Dictionary<string, object>(),
            };
            if (EntityManager.HasComponent<Game.Policies.Policy>(building)) record.Flags.Add("hasPolicy");
            if (EntityManager.HasComponent<Game.Buildings.Efficiency>(building)) record.Flags.Add("hasEfficiency");
            if (EntityManager.HasComponent<Game.Companies.WorkProvider>(building)) record.Flags.Add("hasWorkProvider");
            if (EntityManager.HasBuffer<Game.Buildings.Renter>(building)) record.Flags.Add("hasRenter");
            if (EntityManager.HasComponent<Game.Buildings.Abandoned>(building)) record.Flags.Add("abandoned");
            if (EntityManager.HasComponent<Game.Buildings.Condemned>(building)) record.Flags.Add("condemned");
            switch (service)
            {
                case "deathcare":
                    if (EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(building))
                    {
                        Game.Buildings.DeathcareFacility d = EntityManager.GetComponentData<Game.Buildings.DeathcareFacility>(building);
                        record.NativeRaw["deathcareFacility"] = new { flags = (int)d.m_Flags, processingState = DiagRound(d.m_ProcessingState, 4), longTermStoredCount = d.m_LongTermStoredCount };
                    }
                    break;
                case "healthcare":
                    if (EntityManager.HasComponent<Game.Buildings.Hospital>(building))
                    {
                        Game.Buildings.Hospital h = EntityManager.GetComponentData<Game.Buildings.Hospital>(building);
                        record.NativeRaw["hospital"] = new { flags = (int)h.m_Flags, treatmentBonus = h.m_TreatmentBonus, minHealth = h.m_MinHealth, maxHealth = h.m_MaxHealth };
                    }
                    break;
                case "garbage":
                    if (EntityManager.HasComponent<Game.Buildings.GarbageFacility>(building))
                    {
                        Game.Buildings.GarbageFacility g = EntityManager.GetComponentData<Game.Buildings.GarbageFacility>(building);
                        record.NativeRaw["garbageFacility"] = new { flags = (int)g.m_Flags, processingRate = g.m_ProcessingRate, acceptGarbagePriority = DiagRound(g.m_AcceptGarbagePriority, 3), deliverGarbagePriority = DiagRound(g.m_DeliverGarbagePriority, 3) };
                    }
                    break;
                case "education":
                    if (EntityManager.HasComponent<Game.Buildings.School>(building))
                    {
                        Game.Buildings.School s = EntityManager.GetComponentData<Game.Buildings.School>(building);
                        record.NativeRaw["school"] = new { averageGraduationTime = DiagRound(s.m_AverageGraduationTime, 3), averageFailProbability = DiagRound(s.m_AverageFailProbability, 3), studentWellbeing = s.m_StudentWellbeing, studentHealth = s.m_StudentHealth };
                    }
                    break;
                case "fire":
                    if (EntityManager.HasComponent<Game.Buildings.FireStation>(building))
                    {
                        record.NativeRaw["fireStation"] = new { flags = (int)EntityManager.GetComponentData<Game.Buildings.FireStation>(building).m_Flags };
                    }
                    break;
                case "police":
                    if (EntityManager.HasComponent<Game.Buildings.PoliceStation>(building))
                    {
                        Game.Buildings.PoliceStation p = EntityManager.GetComponentData<Game.Buildings.PoliceStation>(building);
                        record.NativeRaw["policeStation"] = new { flags = (int)p.m_Flags, purposeMask = (int)p.m_PurposeMask };
                    }
                    break;
                case "parks":
                    if (EntityManager.HasComponent<Game.Buildings.Park>(building))
                    {
                        record.NativeRaw["park"] = new { maintenance = EntityManager.GetComponentData<Game.Buildings.Park>(building).m_Maintenance };
                    }
                    break;
            }
            // ---- real prefab facility data (base prefab; upgrades are not combined here)
            Entity prefabEntity = EntityManager.HasComponent<PrefabRef>(building) ? EntityManager.GetComponentData<PrefabRef>(building).m_Prefab : Entity.Null;
            switch (service)
            {
                case "deathcare":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.DeathcareFacilityData>(prefabEntity))
                    {
                        Game.Prefabs.DeathcareFacilityData fd = EntityManager.GetComponentData<Game.Prefabs.DeathcareFacilityData>(prefabEntity);
                        record.FacilityData["DeathcareFacilityData"] = new { hearseCapacity = fd.m_HearseCapacity, storageCapacity = fd.m_StorageCapacity, processingRate = DiagRound(fd.m_ProcessingRate, 4), longTermStorage = fd.m_LongTermStorage };
                        record.Capacity = fd.m_StorageCapacity;
                        record.CapacityBasis = "prefab DeathcareFacilityData.m_StorageCapacity (base prefab; upgrades not combined)";
                        record.ConfiguredHearseCapacity = fd.m_HearseCapacity;
                        record.ConfiguredStorageCapacity = fd.m_StorageCapacity;
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no DeathcareFacilityData component";
                    }
                    if (EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(building))
                    {
                        Game.Buildings.DeathcareFacility d = EntityManager.GetComponentData<Game.Buildings.DeathcareFacility>(building);
                        record.Load = d.m_LongTermStoredCount;
                        record.LoadBasis = "runtime DeathcareFacility.m_LongTermStoredCount";
                        record.NativeRaw["deathcareFacilityDecoded"] = new
                        {
                            hasAvailableHearses = (d.m_Flags & Game.Buildings.DeathcareFacilityFlags.HasAvailableHearses) != 0,
                            hasRoomForBodies = (d.m_Flags & Game.Buildings.DeathcareFacilityFlags.HasRoomForBodies) != 0,
                            canProcessCorpses = (d.m_Flags & Game.Buildings.DeathcareFacilityFlags.CanProcessCorpses) != 0,
                            canStoreCorpses = (d.m_Flags & Game.Buildings.DeathcareFacilityFlags.CanStoreCorpses) != 0,
                            isFull = (d.m_Flags & Game.Buildings.DeathcareFacilityFlags.IsFull) != 0,
                        };
                    }
                    else
                    {
                        record.LoadUnavailableReason = "runtime DeathcareFacility component not present";
                    }
                    record.Hearses = DiagDescribeHearses(building);
                    {
                        int[] counts = DiagLastHearseCounts;
                        record.HearseFlagsCounts = counts;
                        record.OwnedHearsedCount = DiagLastOwnedVehicleCount;
                        record.HearseCount = DiagLastHearseCount;
                        record.ConfiguredCorpseCapacity = DiagLastCorpseCapacity;
                    }
                    break;
                case "healthcare":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.HospitalData>(prefabEntity))
                    {
                        Game.Prefabs.HospitalData fd = EntityManager.GetComponentData<Game.Prefabs.HospitalData>(prefabEntity);
                        record.FacilityData["HospitalData"] = new { ambulanceCapacity = fd.m_AmbulanceCapacity, medicalHelicopterCapacity = fd.m_MedicalHelicopterCapacity, patientCapacity = fd.m_PatientCapacity, treatmentBonus = fd.m_TreatmentBonus, healthRangeMin = fd.m_HealthRange.x, healthRangeMax = fd.m_HealthRange.y, treatDiseases = fd.m_TreatDiseases, treatInjuries = fd.m_TreatInjuries };
                        record.Capacity = fd.m_PatientCapacity;
                        record.CapacityBasis = "prefab HospitalData.m_PatientCapacity (base prefab; upgrades not combined)";
                        record.LoadUnavailableReason = "no runtime patient/occupancy counter read (Hospital has only request/flags/bonus fields)";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no HospitalData component";
                    }
                    break;
                case "garbage":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.GarbageFacilityData>(prefabEntity))
                    {
                        Game.Prefabs.GarbageFacilityData fd = EntityManager.GetComponentData<Game.Prefabs.GarbageFacilityData>(prefabEntity);
                        record.FacilityData["GarbageFacilityData"] = new { garbageCapacity = fd.m_GarbageCapacity, vehicleCapacity = fd.m_VehicleCapacity, transportCapacity = fd.m_TransportCapacity, processingSpeed = fd.m_ProcessingSpeed, industrialWasteOnly = fd.m_IndustrialWasteOnly, longTermStorage = fd.m_LongTermStorage };
                        record.Capacity = fd.m_GarbageCapacity;
                        record.CapacityBasis = "prefab GarbageFacilityData.m_GarbageCapacity (base prefab; upgrades not combined)";
                        record.LoadUnavailableReason = "no runtime stored-garbage/load field read on GarbageFacility (only processingRate/flags/priorities)";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no GarbageFacilityData component";
                    }
                    break;
                case "education":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.SchoolData>(prefabEntity))
                    {
                        Game.Prefabs.SchoolData fd = EntityManager.GetComponentData<Game.Prefabs.SchoolData>(prefabEntity);
                        record.FacilityData["SchoolData"] = new { studentCapacity = fd.m_StudentCapacity, graduationModifier = DiagRound(fd.m_GraduationModifier, 4), educationLevel = fd.m_EducationLevel, studentWellbeing = fd.m_StudentWellbeing, studentHealth = fd.m_StudentHealth };
                        record.Capacity = fd.m_StudentCapacity;
                        record.CapacityBasis = "prefab SchoolData.m_StudentCapacity (base prefab; upgrades not combined)";
                        record.LoadUnavailableReason = "no runtime student enrollment counter read on School";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no SchoolData component";
                    }
                    break;
                case "fire":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.FireStationData>(prefabEntity))
                    {
                        Game.Prefabs.FireStationData fd = EntityManager.GetComponentData<Game.Prefabs.FireStationData>(prefabEntity);
                        record.FacilityData["FireStationData"] = new { fireEngineCapacity = fd.m_FireEngineCapacity, fireHelicopterCapacity = fd.m_FireHelicopterCapacity, disasterResponseCapacity = fd.m_DisasterResponseCapacity, vehicleEfficiency = DiagRound(fd.m_VehicleEfficiency, 4) };
                        record.Capacity = fd.m_FireEngineCapacity;
                        record.CapacityBasis = "prefab FireStationData.m_FireEngineCapacity (base prefab; upgrades not combined)";
                        record.LoadUnavailableReason = "no runtime deployed-vehicle counter read on FireStation";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no FireStationData component";
                    }
                    break;
                case "police":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.PoliceStationData>(prefabEntity))
                    {
                        Game.Prefabs.PoliceStationData fd = EntityManager.GetComponentData<Game.Prefabs.PoliceStationData>(prefabEntity);
                        record.FacilityData["PoliceStationData"] = new { patrolCarCapacity = fd.m_PatrolCarCapacity, policeHelicopterCapacity = fd.m_PoliceHelicopterCapacity, jailCapacity = fd.m_JailCapacity, purposeMask = (int)fd.m_PurposeMask };
                        record.Capacity = fd.m_PatrolCarCapacity;
                        record.CapacityBasis = "prefab PoliceStationData.m_PatrolCarCapacity (base prefab; upgrades not combined); jailCapacity/helicopterCapacity are in facilityData";
                        record.LoadUnavailableReason = "no runtime patrol/jail occupancy counter read on PoliceStation";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no PoliceStationData component";
                    }
                    break;
                case "parks":
                    if (prefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.ParkData>(prefabEntity))
                    {
                        Game.Prefabs.ParkData fd = EntityManager.GetComponentData<Game.Prefabs.ParkData>(prefabEntity);
                        record.FacilityData["ParkData"] = new { maintenancePool = fd.m_MaintenancePool, allowHomeless = fd.m_AllowHomeless };
                        record.Capacity = fd.m_MaintenancePool;
                        record.CapacityBasis = "prefab ParkData.m_MaintenancePool (base prefab)";
                        record.LoadUnavailableReason = "no runtime maintenance-load counter read; LowMaintenance is an observed icon only";
                    }
                    else
                    {
                        record.CapacityUnavailableReason = "prefab entity has no ParkData component (e.g. depot prefab only; maintenance pool is defined on park prefabs)";
                    }
                    break;
            }
            return record;
        }

        /// <summary>
        /// Read-only hearse fleet view of a deathcare building: OwnedVehicle buffer entries with a
        /// runtime Game.Vehicles.Hearse component, state flags decoded, plus prefab HearseData.m_CorpseCapacity.
        /// </summary>
        private int? DiagLastOwnedVehicleCount;
        private int? DiagLastHearseCount;
        private int? DiagLastCorpseCapacity;
        private int[] DiagLastHearseCounts;

        private object DiagDescribeHearses(Entity facility)
        {
            DiagLastOwnedVehicleCount = null;
            DiagLastHearseCount = null;
            DiagLastCorpseCapacity = null;
            DiagLastHearseCounts = new[] { 0, 0, 0, 0, 0, 0, 0 };
            if (!EntityManager.HasBuffer<Game.Vehicles.OwnedVehicle>(facility))
            {
                return new { known = false, reason = "facility has no OwnedVehicle buffer", ownedVehicles = (int?)null, hearses = (int?)null, corpseCapacity = (int?)null, byFlag = (object)null, vehicles = new List<object>() };
            }
            DynamicBuffer<Game.Vehicles.OwnedVehicle> owned = EntityManager.GetBuffer<Game.Vehicles.OwnedVehicle>(facility, isReadOnly: true);
            int ownedCount = owned.Length;
            int hearseCount = 0;
            int? corpseCapacity = null;
            int returning = 0, dispatched = 0, transporting = 0, atTarget = 0, disembarking = 0, disabled = 0;
            var vehicles = new List<object>();
            for (int i = 0; i < owned.Length; i++)
            {
                Entity v = owned[i].m_Vehicle;
                if (v == Entity.Null || !EntityManager.Exists(v) || !EntityManager.HasComponent<Game.Vehicles.Hearse>(v))
                {
                    continue;
                }
                hearseCount++;
                Game.Vehicles.Hearse h = EntityManager.GetComponentData<Game.Vehicles.Hearse>(v);
                Game.Vehicles.HearseFlags f = h.m_State;
                if ((f & Game.Vehicles.HearseFlags.Returning) != 0) returning++;
                if ((f & Game.Vehicles.HearseFlags.Dispatched) != 0) dispatched++;
                if ((f & Game.Vehicles.HearseFlags.Transporting) != 0) transporting++;
                if ((f & Game.Vehicles.HearseFlags.AtTarget) != 0) atTarget++;
                if ((f & Game.Vehicles.HearseFlags.Disembarking) != 0) disembarking++;
                if ((f & Game.Vehicles.HearseFlags.Disabled) != 0) disabled++;
                if (EntityManager.HasComponent<PrefabRef>(v))
                {
                    Entity vp = EntityManager.GetComponentData<PrefabRef>(v).m_Prefab;
                    if (vp != Entity.Null && EntityManager.HasComponent<Game.Prefabs.HearseData>(vp))
                    {
                        int cap = EntityManager.GetComponentData<Game.Prefabs.HearseData>(vp).m_CorpseCapacity;
                        corpseCapacity = (corpseCapacity ?? 0) + cap;
                    }
                }
                if (vehicles.Count < 40)
                {
                    vehicles.Add(new { entity = DiagEntityJson(v), prefab = PrefabNameOf(v), returning = (f & Game.Vehicles.HearseFlags.Returning) != 0, dispatched = (f & Game.Vehicles.HearseFlags.Dispatched) != 0, transporting = (f & Game.Vehicles.HearseFlags.Transporting) != 0, atTarget = (f & Game.Vehicles.HearseFlags.AtTarget) != 0, disembarking = (f & Game.Vehicles.HearseFlags.Disembarking) != 0, disabled = (f & Game.Vehicles.HearseFlags.Disabled) != 0, targetCorpse = h.m_TargetCorpse != Entity.Null ? (object)DiagEntityJson(h.m_TargetCorpse) : null, targetRequest = h.m_TargetRequest != Entity.Null ? (object)DiagEntityJson(h.m_TargetRequest) : null });
                }
            }
            DiagLastOwnedVehicleCount = ownedCount;
            DiagLastHearseCount = hearseCount;
            DiagLastCorpseCapacity = corpseCapacity;
            DiagLastHearseCounts = new[] { returning, dispatched, transporting, atTarget, disembarking, disabled };
            return new
            {
                known = true,
                ownedVehicles = ownedCount,
                hearses = hearseCount,
                corpseCapacity,
                corpseCapacityBasis = "sum of prefab HearseData.m_CorpseCapacity over owned vehicles with a Hearse component",
                byFlag = new { returning, dispatched, transporting, atTarget, disembarking, disabled },
                vehicles,
                vehiclesTruncated = hearseCount > 40,
            };
        }

        private BridgeResponse GetServiceDiagnostics(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            string serviceFilter = "all";
            if (request.Query.TryGetValue("service", out string rawService) && !string.IsNullOrWhiteSpace(rawService))
            {
                serviceFilter = rawService.Trim().ToLowerInvariant();
                if (serviceFilter != "all" && Array.IndexOf(kDiagServiceKeys, serviceFilter) < 0)
                {
                    return BridgeResponse.Error(400, "service must be all|" + string.Join("|", kDiagServiceKeys));
                }
            }
            bool includeBuildings = !request.TryGetBool("includeBuildings", out bool rawIncludeBuildings) || rawIncludeBuildings;
            bool includeCoverage = request.TryGetBool("includeCoverage", out bool rawIncludeCoverage) && rawIncludeCoverage;
            int limit = request.TryGetInt("limit", out int rawLimit) ? math.clamp(rawLimit, 1, 500) : 200;
            int offset = request.TryGetInt("offset", out int rawOffset) ? System.Math.Max(0, rawOffset) : 0;
            bool region = request.TryGetFloat("x", out float rx) & request.TryGetFloat("z", out float rz);
            float radius = request.TryGetFloat("radius", out float rawRadius) ? math.max(1f, rawRadius) : 500f;
            float2 center = new float2(rx, rz);

            DiagFrame start = ReadDiagFrame();
            var warnings = new List<string>();
            List<DiagIcon> icons = ScanDiagIcons(out Dictionary<string, int> iconCounts);
            var byOwner = new Dictionary<Entity, List<string>>();
            foreach (DiagIcon icon in icons)
            {
                if (icon.Owner == Entity.Null)
                {
                    continue;
                }
                if (!byOwner.TryGetValue(icon.Owner, out List<string> list))
                {
                    list = new List<string>();
                    byOwner[icon.Owner] = list;
                }
                if (!list.Contains(icon.Type))
                {
                    list.Add(icon.Type);
                }
            }

            var grouped = new Dictionary<string, List<DiagServiceBuilding>>(StringComparer.Ordinal);
            foreach (string key in kDiagServiceKeys)
            {
                grouped[key] = new List<DiagServiceBuilding>();
            }
            int scannedBuildings = 0;
            using (NativeArray<Entity> buildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity building in buildings.OrderBy(e => e.Index))
                {
                    scannedBuildings++;
                    Transform transform = EntityManager.GetComponentData<Transform>(building);
                    if (region && math.distance(transform.m_Position.xz, center) > radius)
                    {
                        continue;
                    }
                    string prefabName = PrefabNameOf(building);
                    string service = DiagClassifyServiceBuilding(building, prefabName, out string kind);
                    if (service == null)
                    {
                        continue;
                    }
                    if (serviceFilter != "all" && service != serviceFilter)
                    {
                        continue;
                    }
                    grouped[service].Add(DiagDescribeServiceBuilding(building, prefabName, service, kind));
                }
            }

            // ---- icon mapping (observed in-world warnings; causes are NOT inferred)
            var serviceIconMap = new Dictionary<string, Dictionary<string, int>>(StringComparer.Ordinal);
            var serviceIconTypes = new Dictionary<string, List<string>>(StringComparer.Ordinal);
            foreach (string key in kDiagServiceKeys)
            {
                serviceIconMap[key] = new Dictionary<string, int>(StringComparer.Ordinal);
                serviceIconTypes[key] = new List<string>();
            }
            var mappedIconTypes = new HashSet<string>(StringComparer.Ordinal);
            foreach (KeyValuePair<string, int> pair in iconCounts)
            {
                string lower = pair.Key.ToLowerInvariant();
                string service = null;
                string metric = null;
                if (lower.Contains("hearse")) { service = "deathcare"; metric = "hearseNotifications"; }
                else if (lower.Contains("lowmaintenance") || lower.Contains("low maintenance")) { service = "parks"; metric = "lowMaintenance"; }
                else if (lower.Contains("garbage") || lower.Contains("landfill") || lower.Contains("waste")) { service = "garbage"; metric = "garbageNotifications"; }
                else if (lower.Contains("healthcare") || lower.Contains("sickness") || lower.Contains("hospital") || lower.Contains("sick")) { service = "healthcare"; metric = "healthcareNotifications"; }
                else if (lower.Contains("fire") || lower.Contains("burning")) { service = "fire"; metric = "fireNotifications"; }
                else if (lower.Contains("crime") || lower.Contains("police")) { service = "police"; metric = "crimeNotifications"; }
                else if (lower.Contains("education") || lower.Contains("school") || lower.Contains("student") || lower.Contains("literacy")) { service = "education"; metric = "educationNotifications"; }
                if (service == null)
                {
                    continue;
                }
                mappedIconTypes.Add(pair.Key);
                serviceIconMap[service][metric] = serviceIconMap[service].TryGetValue(metric, out int existing) ? existing + pair.Value : pair.Value;
                serviceIconTypes[service].Add(pair.Key + " x" + pair.Value.ToString(CultureInfo.InvariantCulture));
            }
            var unmappedIcons = new List<object>();
            foreach (KeyValuePair<string, int> pair in iconCounts.Where(p => !mappedIconTypes.Contains(p.Key)).OrderByDescending(p => p.Value).ThenBy(p => p.Key, StringComparer.Ordinal))
            {
                unmappedIcons.Add(new { type = pair.Key, count = pair.Value });
            }

            // ---- service-budgets cross-check (the buildings field is deliberately ignored)
            var warningList = new List<string> { "service-budgets.buildings is NOT used: it read 0 for all 12 services in the live V1 sample; per-building facts come from ECS directly" };
            var byServiceBudget = new List<object>();
            BridgeResponse budgetResp = GetServiceBudgets();
            JObject budgetJson = budgetResp != null && budgetResp.Status == 200 ? DiagParse(budgetResp) : null;
            if (budgetJson != null && budgetJson["services"] is JArray budgetServices)
            {
                foreach (JToken row in budgetServices)
                {
                    byServiceBudget.Add(new
                    {
                        name = row["name"]?.ToString(),
                        budgetPercent = row["budgetPercent"]?.Value<int?>(),
                        efficiencyPercent = row["efficiencyPercent"]?.Value<double?>(),
                        estimatedUpkeep = row["estimatedUpkeep"]?.Value<int?>(),
                    });
                }
            }
            else
            {
                warnings.Add("GET /city/service-budgets did not return a JSON payload; budgetCrossCheck is empty");
            }

            long? cityServiceWorkers = null;
            long? cityServiceMaxWorkers = null;
            try
            {
                CityStatisticsSystem statistics = World.GetOrCreateSystemManaged<CityStatisticsSystem>();
                cityServiceWorkers = statistics.GetStatisticValueLong(StatisticType.CityServiceWorkers, 0);
                cityServiceMaxWorkers = statistics.GetStatisticValueLong(StatisticType.CityServiceMaxWorkers, 0);
            }
            catch (Exception ex)
            {
                warnings.Add("CityServiceWorkers/CityServiceMaxWorkers statistics unavailable: " + ex.GetType().Name);
            }

            var services = new Dictionary<string, object>();
            int totalListed = 0;
            int returnedBuildings = 0;
            foreach (string key in kDiagServiceKeys)
            {
                if (serviceFilter != "all" && serviceFilter != key)
                {
                    continue;
                }
                List<DiagServiceBuilding> all = grouped[key];
                totalListed += all.Count;
                int? workers = null;
                int? maxWorkers = null;
                bool anyEmployees = false;
                bool anyMaxWorkers = false;
                int workerSum = 0;
                int maxSum = 0;
                var staffExcluded = new List<object>();
                var capacityMissing = new List<object>();
                int capacityKnownBuildings = 0;
                int loadKnownBuildings = 0;
                long capacitySum = 0;
                long loadSum = 0;
                foreach (DiagServiceBuilding b in all)
                {
                    if (b.Employees.HasValue)
                    {
                        anyEmployees = true;
                        workerSum += b.Employees.Value;
                    }
                    if (b.MaxWorkers.HasValue)
                    {
                        anyMaxWorkers = true;
                        maxSum += b.MaxWorkers.Value;
                    }
                    if (!(b.Employees.HasValue && b.MaxWorkers.HasValue))
                    {
                        // Any building outside the staffed subset is listed with the exact missing piece:
                        // - missing Employee buffer while WorkProvider.m_MaxWorkers exists (it stays in the
                        //   maxWorkers denominator but contributes no workers; never zero-filled);
                        // - missing WorkProvider.m_MaxWorkers while an Employee buffer exists;
                        // - both missing (e.g. ruins).
                        string staffReason = b.Employees.HasValue
                            ? "missing_WorkProvider_m_MaxWorkers (Employee buffer present: contributes to workers, excluded from the staffed subset)"
                            : b.MaxWorkers.HasValue
                                ? "missing_Employee_buffer (WorkProvider.m_MaxWorkers present: contributes to maxWorkers denominator, contributes NO workers, never zero-filled)"
                                : "missing_Employee_buffer_and_WorkProvider_m_MaxWorkers (no staff data on this building; excluded, never zero-filled)";
                        staffExcluded.Add(new
                        {
                            entity = DiagEntityJson(b.Entity),
                            prefab = b.Prefab,
                            kind = b.Kind,
                            hasEmployeeBuffer = b.Employees.HasValue,
                            employees = b.Employees,
                            hasMaxWorkers = b.MaxWorkers.HasValue,
                            maxWorkers = b.MaxWorkers,
                            reason = staffReason,
                        });
                    }
                    if (b.Capacity.HasValue)
                    {
                        capacityKnownBuildings++;
                        capacitySum += b.Capacity.Value;
                    }
                    else
                    {
                        capacityMissing.Add(new { entity = DiagEntityJson(b.Entity), prefab = b.Prefab, kind = b.Kind, reason = b.CapacityUnavailableReason ?? "unknown" });
                    }
                    if (b.Load.HasValue)
                    {
                        loadKnownBuildings++;
                        loadSum += b.Load.Value;
                    }
                }
                if (anyEmployees)
                {
                    workers = workerSum;
                }
                if (anyMaxWorkers)
                {
                    maxWorkers = maxSum;
                }
                int staffMatched = all.Count(b => b.MaxWorkers.HasValue && b.Employees.HasValue);
                bool staffSubsetComplete = staffMatched > 0 && staffMatched == all.Count(b => b.MaxWorkers.HasValue || b.Employees.HasValue);
                int staffEmployeesOnly = all.Count(b => b.Employees.HasValue && !b.MaxWorkers.HasValue);
                int staffMaxWorkersOnly = all.Count(b => !b.Employees.HasValue && b.MaxWorkers.HasValue);
                int staffNoData = all.Count(b => !b.Employees.HasValue && !b.MaxWorkers.HasValue);
                long? capacityAggregate = capacityKnownBuildings > 0 ? (long?)capacitySum : null;
                long? loadAggregate = loadKnownBuildings > 0 ? (long?)loadSum : null;
                var kinds = new Dictionary<string, int>(StringComparer.Ordinal);
                foreach (DiagServiceBuilding b in all)
                {
                    kinds[b.Kind] = kinds.TryGetValue(b.Kind, out int kc) ? kc + 1 : 1;
                }
                var buildingsJson = new List<object>();
                if (includeBuildings)
                {
                    foreach (DiagServiceBuilding b in all.Skip(offset).Take(limit))
                    {
                        returnedBuildings++;
                        buildingsJson.Add(new
                        {
                            entity = DiagEntityJson(b.Entity),
                            prefab = b.Prefab,
                            kind = b.Kind,
                            position = new { x = DiagRound(b.Position.x, 1), y = DiagRound(b.Position.y, 2), z = DiagRound(b.Position.z, 1) },
                            enabled = b.Enabled,
                            inactive = b.Inactive,
                            optionMask = b.OptionMask,
                            employees = b.Employees,
                            maxWorkers = b.MaxWorkers,
                            staffedPercent = b.Employees.HasValue && b.MaxWorkers.HasValue && b.MaxWorkers.Value > 0 ? DiagPercent(b.Employees.Value, b.MaxWorkers.Value) : null,
                            efficiencyRaw = b.EfficiencyRaw.HasValue ? DiagRound(b.EfficiencyRaw.Value, 4) : null,
                            efficiencyPercent = (double?)null,
                            load = (long?)null,
                            loadPercent = (double?)null,
                            capacity = (long?)null,
                            configuredCapacity = b.Capacity,
                            configuredCapacityBasis = b.CapacityBasis,
                            configuredCapacityUnavailableReason = b.Capacity.HasValue ? null : b.CapacityUnavailableReason,
                            runtimeLoad = b.Load,
                            runtimeLoadBasis = b.LoadBasis,
                            runtimeLoadUnavailableReason = b.Load.HasValue ? null : b.LoadUnavailableReason,
                            runtimeLoadPercentOfConfiguredCapacity = b.Load.HasValue && b.Capacity.HasValue && b.Capacity.Value > 0 ? DiagPercent(b.Load.Value, b.Capacity.Value) : null,
                            coverageScore = (double?)null,
                            facilityData = b.FacilityData,
                            hearses = b.Hearses,
                            flags = b.Flags,
                            notifications = byOwner.TryGetValue(b.Entity, out List<string> ownerIcons) ? ownerIcons : new List<string>(),
                            nativeRaw = b.NativeRaw,
                        });
                    }
                }
                Dictionary<string, int> mapped = serviceIconMap[key];
                var reasons = new List<object>();
                var evidenceList = new List<string>();
                foreach (KeyValuePair<string, int> pair in mapped)
                {
                    reasons.Add(new { code = pair.Key, count = pair.Value, confidence = "observed-icon", evidence = serviceIconTypes[key] });
                    evidenceList.Add("/city/notifications: " + string.Join(", ", serviceIconTypes[key]));
                }
                List<string> unknownCodes;
                switch (key)
                {
                    case "deathcare": unknownCodes = new List<string> { "capacity", "staff", "coverage", "traffic_delay" }; break;
                    case "parks": unknownCodes = new List<string> { "capacity", "staff", "coverage", "maintenance_backlog" }; break;
                    case "healthcare": unknownCodes = new List<string> { "capacity", "staff", "coverage", "traffic_delay" }; break;
                    case "education": unknownCodes = new List<string> { "capacity", "staff", "coverage", "enrollment" }; break;
                    default: unknownCodes = new List<string> { "capacity", "staff", "coverage" }; break;
                }
                foreach (string code in unknownCodes)
                {
                    reasons.Add(new { code, count = (int?)null, confidence = "unknown", evidence = new[] { "not measurable from safe read-only ECS systems in P0; native capacity/coverage adapters pending" } });
                }
                object nativeAggregate = null;
                if (key == "deathcare")
                {
                    int withData = all.Count(b => b.ConfiguredStorageCapacity.HasValue);
                    int hearseDataBuildings = all.Count(b => b.HearseCount.HasValue);
                    var flagSums = new int[6];
                    int totalHearses = 0;
                    long corpseCap = 0;
                    bool corpseCapKnown = false;
                    foreach (DiagServiceBuilding b in all)
                    {
                        if (b.HearseCount.HasValue) totalHearses += b.HearseCount.Value;
                        if (b.ConfiguredCorpseCapacity.HasValue) { corpseCap += b.ConfiguredCorpseCapacity.Value; corpseCapKnown = true; }
                        if (b.HearseFlagsCounts != null && b.HearseFlagsCounts.Length == 6)
                        {
                            for (int i = 0; i < 6; i++) flagSums[i] += b.HearseFlagsCounts[i];
                        }
                    }
                    nativeAggregate = new
                    {
                        configuredHearseCapacity = withData > 0 ? all.Where(b => b.ConfiguredHearseCapacity.HasValue).Sum(b => b.ConfiguredHearseCapacity.Value) : (long?)null,
                        configuredStorageCapacity = withData > 0 ? all.Where(b => b.ConfiguredStorageCapacity.HasValue).Sum(b => b.ConfiguredStorageCapacity.Value) : (long?)null,
                        configuredHearseCapacityBuildings = withData,
                        longTermStoredBodies = loadKnownBuildings > 0 ? (long?)loadSum : null,
                        hearseCorpseCapacityTotal = corpseCapKnown ? (long?)corpseCap : null,
                        hearseDataBuildings,
                        ownedHearses = hearseDataBuildings > 0 ? (int?)totalHearses : null,
                        hearsesByState = hearseDataBuildings > 0 ? (object)new { returning = flagSums[0], dispatched = flagSums[1], transporting = flagSums[2], atTarget = flagSums[3], disembarking = flagSums[4], disabled = flagSums[5] } : null,
                        basis = "DeathcareFacilityData.m_HearseCapacity/m_StorageCapacity + runtime LongTermStoredCount + OwnedVehicle/Hearse state (base prefabs, upgrades not combined)",
                        coverageNote = "coverage score/radius remain null: native ServiceCoverageSystem/Game.Net.ServiceCoverage is not read (P1)",
                    };
                }
                var unmet = new Dictionary<string, object>(StringComparer.Ordinal);
                foreach (KeyValuePair<string, int> pair in mapped)
                {
                    unmet[pair.Key] = pair.Value;
                }
                services[key] = new
                {
                    label = DiagServiceLabel(key),
                    internalServiceEnum = (string)null,
                    buildingCount = all.Count,
                    kinds,
                    metrics = new
                    {
                        capacity = (long?)null,
                        load = (long?)null,
                        loadPercent = (double?)null,
                        configuredCapacity = capacityAggregate,
                        configuredCapacityBasis = capacityKnownBuildings > 0 ? "sum of per-building prefab facility data capacities (base prefabs, upgrades not combined); see capacityCoverage for missing buildings" : null,
                        runtimeLoad = loadAggregate,
                        runtimeLoadBasis = loadKnownBuildings > 0 ? "sum of per-building runtime load counters where measured (currently deathcare LongTermStoredCount only)" : null,
                        runtimeLoadPercentOfConfiguredCapacity = loadAggregate.HasValue && capacityAggregate.HasValue && capacityAggregate.Value > 0 ? DiagPercent(loadAggregate.Value, capacityAggregate.Value) : null,
                        workers,
                        maxWorkers,
                        staffedPercent = workers.HasValue && maxWorkers.HasValue && maxWorkers.Value > 0 ? DiagPercent(workers.Value, maxWorkers.Value) : null,
                        staffCoverage = new
                        {
                            buildingsWithStaffData = all.Count(b => b.Employees.HasValue),
                            buildingsWithMaxWorkers = all.Count(b => b.MaxWorkers.HasValue),
                            staffMatchedBuildings = staffMatched,
                            buildingsWithEmployeesOnly = staffEmployeesOnly,
                            buildingsWithMaxWorkersOnly = staffMaxWorkersOnly,
                            buildingsWithoutAnyStaffData = staffNoData,
                            totalBuildings = all.Count,
                            aggregation = "workers sum Employee buffer length over buildings that expose it; maxWorkers sum WorkProvider.m_MaxWorkers over buildings that expose it; staffedPercent = workers/maxWorkers; the staffed subset is buildings exposing BOTH. Every building outside the staffed subset (missing Employee buffer and/or missing WorkProvider.m_MaxWorkers) is listed in excludedStaffSubset/excludedNoWorkplace with the exact missing piece and is never zero-filled",
                            excludedStaffSubset = staffExcluded,
                            excludedNoWorkplace = staffExcluded,
                            excludedNoWorkplaceNote = "legacy field name kept for compatibility; it now lists every building outside the staffed subset, not only those without WorkProvider",
                        },
                        capacityCoverage = new
                        {
                            buildingsWithCapacity = capacityKnownBuildings,
                            totalBuildings = all.Count,
                            missing = capacityMissing,
                            basis = "prefab *Data components (base prefab only; upgrades/installed extensions not combined)",
                        },
                        loadCoverage = new
                        {
                            buildingsWithLoad = loadKnownBuildings,
                            totalBuildings = all.Count,
                            basis = "only runtime counters that exist are summed; buildings without a measured load counter are not zero-filled",
                        },
                        coverageScore = (double?)null,
                        coveredBuildings = (int?)null,
                        uncoveredBuildings = (int?)null,
                        unmet,
                    },
                    buildings = buildingsJson,
                    unmetReasons = reasons,
                    native = nativeAggregate,
                    coverageFlags = new
                    {
                        capacity = false,
                        load = false,
                        staff = staffSubsetComplete,
                        coverage = false,
                        unmetReasons = mapped.Count > 0,
                        note = "legacy capacity/load/loadPercent/coverageScore stay null with capacity=false, load=false, coverage=false (P1 native coverage not read); real prefab numbers are in configuredCapacity(+Basis) and real runtime counters in runtimeLoad(+Basis), never mixed into the legacy fields; staff = staffed subset (excluded buildings listed, never zero-filled); unmet = observed warning-icon counts only (causes unknown)",
                    },
                };
            }
            if (includeCoverage)
            {
                warnings.Add("includeCoverage=true was requested but native capacity/coverage adapters are not implemented; coverage fields remain null with coverageFlags=false (no fabricated values)");
            }
            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = "cs2-diag/service-diagnostics-v1",
                snapshot = BuildDiagSnapshot(start, end),
                request = new { service = serviceFilter, includeBuildings, includeCoverage, limit, offset, filteredByRegion = region, x = region ? (float?)rx : null, z = region ? (float?)rz : null, radius = region ? (float?)radius : null },
                services,
                unmappedIcons,
                budgetCrossCheck = new
                {
                    source = "/city/service-budgets",
                    note = "buildings field ignored (reported 0 for every service in the live V1 sample); budgetPercent/efficiencyPercent/estimatedUpkeep are passed through unchanged",
                    byService = byServiceBudget,
                },
                cityServiceWorkers = new
                {
                    workers = cityServiceWorkers,
                    maxWorkers = cityServiceMaxWorkers,
                    source = "/city/statistics CityServiceWorkers / CityServiceMaxWorkers parameter 0 (aggregate over all city services in the game's own parameter numbering; NOT mapped to individual services here)",
                    staffedPercent = cityServiceWorkers.HasValue && cityServiceMaxWorkers.HasValue && cityServiceMaxWorkers.Value > 0 ? DiagPercent(cityServiceWorkers.Value, cityServiceMaxWorkers.Value) : null,
                },
                diagnostics = new
                {
                    scannedBuildings,
                    totalServiceBuildings = totalListed,
                    regionFilter = region ? new { x = rx, z = rz, radius } : null,
                },
                pagination = new { limit, offset, totalBuildings = totalListed, returnedBuildings = includeBuildings ? returnedBuildings : 0, truncated = includeBuildings && offset + limit < totalListed, includeBuildings },
                coverage = new
                {
                    buildingInventory = "ecs-components+yellow-icon-name-heuristics",
                    staffCurrent = "Employee buffer length per building (null when the building has no Employee buffer)",
                    staffMax = "WorkProvider.m_MaxWorkers (nullable per building)",
                    capacity = false,
                    load = false,
                    coverage = false,
                    unmetReasons = "observed-icon only; causes unknown",
                    serviceBudgetsBuildingsUsed = false,
                    note = "P0 basic diagnostics: per-building facts are real ECS reads; native capacity/coverage adapters are P1 and deliberately not faked",
                },
                warnings = warningList.Concat(warnings).ToList(),
            });
        }
    }
}
