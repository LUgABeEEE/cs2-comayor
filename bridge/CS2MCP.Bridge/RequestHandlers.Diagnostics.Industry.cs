using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Game.Buildings;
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
    /// Read-only industry diagnostics (t11 / P0-B3):
    ///   GET /city/industry-diagnostics?scope=areas|companies|all&area=index:version&resource=Timber
    ///       [&includeCompanies=true|false] [&limit=1..500] [&offset=0] [&includeIdle=true|false]
    /// cityResources/topDeficits/topSurpluses are produced by the existing GetProduction handler in
    /// the same call (same numbers as GET /city/production). Extractor areas are the existing
    /// /build/specialized-area/list data enriched with the owner building's real ECS state.
    /// Reported extractor.m_TotalExtracted and the renter Employee buffer are KNOWN-UNRELIABLE for
    /// extractor companies (live: all 20 areas read 0.0, every extractor renter reads 0 employees);
    /// they are returned as reported values + reliability flags, while actualExtraction /
    /// actualEmployees stay null unless a trustworthy native ledger is read (it is not here).
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private sealed class DiagCompanyInfo
        {
            public Entity Renter;
            public Entity Building;
            public string BuildingPrefab;
            public string CompanyPrefab;
            public string Kind;
            public float3 Position;
            public int? Employees;
            public int? MaxWorkers;
            public List<string> Notifications = new List<string>();
        }

        private static string DiagMapFeatureResource(string mapFeature)
        {
            switch ((mapFeature ?? string.Empty).ToLowerInvariant())
            {
                case "forest": return "Timber";
                case "ore": return "Ore";
                case "oil": return "Oil";
                case "fertileland": return "Grain";
                case "fish": return "Fish";
                default: return null;
            }
        }

        private string DiagClassifyCompany(Entity renter, string companyPrefab)
        {
            if (EntityManager.HasComponent<Game.Companies.ExtractorCompany>(renter))
            {
                return "extractor";
            }
            if (EntityManager.HasComponent<Game.Companies.IndustrialCompany>(renter))
            {
                return "manufacturer";
            }
            if (EntityManager.HasComponent<Game.Companies.ProcessingCompany>(renter))
            {
                return "processor";
            }
            if (EntityManager.HasComponent<Game.Companies.StorageCompany>(renter))
            {
                return "storage";
            }
            string n = (companyPrefab ?? string.Empty).ToLowerInvariant();
            if (n.Contains("extractor")) return "extractor";
            if (n.Contains("smelter") || n.Contains("manufactur") || n.Contains("factory")) return "manufacturer";
            if (n.Contains("processor") || n.Contains("refiner") || n.Contains("mill") || n.Contains(" bakery") || n.Contains("bakery")) return "processor";
            if (n.Contains("storage") || n.Contains("warehouse") || n.Contains("depot")) return "storage";
            return null;
        }

        // ---- extractor company / job-slot diagnostics (t17/t18) -------------------------

        private static readonly string[] kDiagExtractorCompanyComponents =
        {
            "CompanyStatisticData", "ExtractorCompany", "PropertyRenter", "Resources", "PrefabRef",
            "WorkProvider", "UpdateFrame", "CompanyData", "Employee",
        };

        private static string DiagResourceName(Game.Economy.Resource resource)
        {
            return resource.ToString();
        }

        /// <summary>
        /// Read-only breakdown of why an extractor company's real job cap (WorkProvider.m_MaxWorkers,
        /// maintained by ExtractorAISystem on the renter company entity) is what it is. Reproduces the
        /// documented rule from metadata/IL without writing anything:
        /// areaCells = sum(m_SurfaceArea of the owner building's SubArea entries carrying Lot)/64;
        /// fittingWorkers = ceil(IndustrialProcessData.m_MaxWorkersPerCell * areaCells / 2);
        /// growth requires employeeCount == currentMaxWorkers, fittingWorkers - currentMaxWorkers > 1
        /// and outputStored < StorageLimitData.m_Limit; shrink requires currentMaxWorkers > 5 and
        /// outputStored >= limit. predictionOnly:true - nothing is written back.
        /// </summary>
        private Dictionary<string, object> DiagExtractorDiagnostics(Entity company, Entity building, bool includeRaw)
        {
            var d = new Dictionary<string, object>(StringComparer.Ordinal) { ["method"] = "extractor-jobs-readonly-v1" };
            var gateReasons = new List<string>();
            if (company == Entity.Null || !EntityManager.Exists(company))
            {
                d["available"] = false;
                d["reason"] = "company_entity_missing";
                d["gateReasons"] = new[] { "company_missing_required_component" };
                return d;
            }
            bool cStat = EntityManager.HasComponent<Game.Companies.CompanyStatisticData>(company);
            bool cExt = EntityManager.HasComponent<Game.Companies.ExtractorCompany>(company);
            bool cProp = EntityManager.HasComponent<Game.Buildings.PropertyRenter>(company);
            bool cRes = EntityManager.HasBuffer<Game.Economy.Resources>(company);
            bool cPrefab = EntityManager.HasComponent<PrefabRef>(company);
            bool cWP = EntityManager.HasComponent<Game.Companies.WorkProvider>(company);
            bool cUpd = EntityManager.HasComponent<Game.Simulation.UpdateFrame>(company);
            bool cCoData = EntityManager.HasComponent<Game.Companies.CompanyData>(company);
            bool cEmp = EntityManager.HasBuffer<Game.Companies.Employee>(company);
            var present = new List<string>();
            var missing = new List<string>();
            bool[] flags = { cStat, cExt, cProp, cRes, cPrefab, cWP, cUpd, cCoData, cEmp };
            for (int i = 0; i < kDiagExtractorCompanyComponents.Length; i++)
            {
                if (flags[i]) present.Add(kDiagExtractorCompanyComponents[i]);
                else missing.Add(kDiagExtractorCompanyComponents[i]);
            }
            if (missing.Count > 0) gateReasons.Add("company_missing_required_component");
            string companyPrefab = PrefabNameOf(company);
            Entity companyPrefabEntity = cPrefab ? EntityManager.GetComponentData<PrefabRef>(company).m_Prefab : Entity.Null;

            // IndustrialProcessData (m_Output resource, m_MaxWorkersPerCell): on the company entity,
            // else on its prefab entity (reads only; missing -> null + reason).
            Game.Prefabs.IndustrialProcessData? process = null;
            string processSource = null;
            if (EntityManager.HasComponent<Game.Prefabs.IndustrialProcessData>(company))
            {
                process = EntityManager.GetComponentData<Game.Prefabs.IndustrialProcessData>(company);
                processSource = "company entity Game.Prefabs.IndustrialProcessData";
            }
            else if (companyPrefabEntity != Entity.Null && EntityManager.HasComponent<Game.Prefabs.IndustrialProcessData>(companyPrefabEntity))
            {
                process = EntityManager.GetComponentData<Game.Prefabs.IndustrialProcessData>(companyPrefabEntity);
                processSource = "company prefab entity Game.Prefabs.IndustrialProcessData";
            }
            string outputResource = process.HasValue ? DiagResourceName(process.Value.m_Output.m_Resource) : null;
            double? maxWorkersPerCell = process.HasValue ? (double?)process.Value.m_MaxWorkersPerCell : null;
            if (!process.HasValue) gateReasons.Add("industrial_process_data_missing");
            if (maxWorkersPerCell.HasValue && maxWorkersPerCell.Value <= 0) gateReasons.Add("max_workers_per_cell_zero");

            // PropertyRenter -> property building -> Attached.m_Parent (owner) -> SubArea entries with Lot
            Entity property = Entity.Null;
            string propertyPrefab = null;
            bool propertyHasAttached = false;
            Entity owner = Entity.Null;
            string ownerPrefab = null;
            int subAreaCount = 0;
            double surfaceAreaTotal = 0.0;
            var lotAreas = new List<object>();
            if (cProp)
            {
                property = EntityManager.GetComponentData<Game.Buildings.PropertyRenter>(company).m_Property;
                if (property != Entity.Null && EntityManager.Exists(property))
                {
                    propertyPrefab = PrefabNameOf(property);
                    if (EntityManager.HasComponent<Game.Objects.Attached>(property))
                    {
                        propertyHasAttached = true;
                        owner = EntityManager.GetComponentData<Game.Objects.Attached>(property).m_Parent;
                    }
                }
            }
            bool ownerSubAreaKnown = false;
            if (owner != Entity.Null && EntityManager.Exists(owner))
            {
                ownerPrefab = PrefabNameOf(owner);
                if (EntityManager.HasBuffer<Game.Areas.SubArea>(owner))
                {
                    ownerSubAreaKnown = true;
                    DynamicBuffer<Game.Areas.SubArea> subs = EntityManager.GetBuffer<Game.Areas.SubArea>(owner, isReadOnly: true);
                    subAreaCount = subs.Length;
                    for (int i = 0; i < subs.Length; i++)
                    {
                        Entity sub = subs[i].m_Area;
                        if (sub == Entity.Null || !EntityManager.Exists(sub)) continue;
                        bool hasLot = EntityManager.HasComponent<Game.Areas.Lot>(sub);
                        bool hasGeom = EntityManager.HasComponent<Game.Areas.Geometry>(sub);
                        if (!hasLot || !hasGeom) continue;
                        float sa = EntityManager.GetComponentData<Game.Areas.Geometry>(sub).m_SurfaceArea;
                        surfaceAreaTotal += sa;
                        if (lotAreas.Count < 50)
                        {
                            lotAreas.Add(new { entity = DiagEntityJson(sub), prefab = PrefabNameOf(sub), surfaceArea = DiagRound(sa, 2) });
                        }
                    }
                }
            }
            double? areaCells = ownerSubAreaKnown ? (double?)Math.Round(surfaceAreaTotal / 64.0, 4) : null;
            if (!cProp || property == Entity.Null || !EntityManager.Exists(property)) gateReasons.Add("no_property_renter");
            else if (!propertyHasAttached) gateReasons.Add("property_missing_attached");
            else if (owner == Entity.Null || !EntityManager.Exists(owner)) gateReasons.Add("owner_missing");
            else if (!ownerSubAreaKnown) gateReasons.Add("owner_missing_subarea_buffer");
            else if (areaCells.HasValue && areaCells.Value <= 0) gateReasons.Add("area_cells_zero");

            int? employees = cEmp ? EntityManager.GetBuffer<Game.Companies.Employee>(company, isReadOnly: true).Length : (int?)null;
            int? currentMaxWorkers = cWP ? EntityManager.GetComponentData<Game.Companies.WorkProvider>(company).m_MaxWorkers : (int?)null;
            double? fittingWorkersExact = maxWorkersPerCell.HasValue && areaCells.HasValue ? (double?)Math.Ceiling(maxWorkersPerCell.Value * areaCells.Value / 2.0) : null;
            int? fittingWorkers = fittingWorkersExact.HasValue ? (int?)Math.Min(1000000.0, fittingWorkersExact.Value) : null;

            var resourcesRaw = new List<object>();
            int? outputStored = null;
            if (cRes)
            {
                DynamicBuffer<Game.Economy.Resources> resBuf = EntityManager.GetBuffer<Game.Economy.Resources>(company, isReadOnly: true);
                int storedSum = 0;
                bool matched = false;
                for (int i = 0; i < resBuf.Length; i++)
                {
                    string rn = DiagResourceName(resBuf[i].m_Resource);
                    if (resourcesRaw.Count < 30) resourcesRaw.Add(new { resource = rn, amount = resBuf[i].m_Amount });
                    if (outputResource != null && string.Equals(rn, outputResource, StringComparison.OrdinalIgnoreCase))
                    {
                        storedSum += resBuf[i].m_Amount;
                        matched = true;
                    }
                }
                if (outputResource != null && (matched || resBuf.Length == 0)) outputStored = storedSum;
            }
            int? storageLimit = EntityManager.HasComponent<Game.Companies.StorageLimitData>(company)
                ? (int?)EntityManager.GetComponentData<Game.Companies.StorageLimitData>(company).m_Limit
                : null;
            bool? outputFull = outputStored.HasValue && storageLimit.HasValue ? (bool?)(storageLimit.Value > 0 && outputStored.Value >= storageLimit.Value) : null;
            bool? canGrow = null;
            if (employees.HasValue && currentMaxWorkers.HasValue && fittingWorkers.HasValue && outputStored.HasValue && storageLimit.HasValue)
            {
                canGrow = employees.Value == currentMaxWorkers.Value
                    && fittingWorkers.Value - currentMaxWorkers.Value > 1
                    && outputStored.Value < storageLimit.Value;
            }
            int? predictedNext = null;
            if (employees.HasValue && currentMaxWorkers.HasValue && fittingWorkers.HasValue && outputStored.HasValue && storageLimit.HasValue)
            {
                int cur = currentMaxWorkers.Value;
                int next = cur;
                if (employees.Value == cur && fittingWorkers.Value - cur > 1 && outputStored.Value < storageLimit.Value)
                {
                    next = cur < 80 ? Math.Min(80, fittingWorkers.Value) : cur + 1;
                }
                else if (cur > 5 && outputStored.Value >= storageLimit.Value)
                {
                    next = cur - 1;
                }
                predictedNext = next;
            }
            if (fittingWorkers.HasValue)
            {
                if (fittingWorkers.Value <= 1)
                {
                    gateReasons.Add("fitting_workers_le_1");
                    if (maxWorkersPerCell.HasValue && maxWorkersPerCell.Value > 0) gateReasons.Add("area_too_small_for_one_position");
                }
                else if (currentMaxWorkers.HasValue && fittingWorkers.Value - currentMaxWorkers.Value <= 1)
                {
                    gateReasons.Add("fitting_not_above_current");
                }
            }
            if (employees.HasValue && currentMaxWorkers.HasValue && employees.Value != currentMaxWorkers.Value) gateReasons.Add("not_fully_staffed");
            if (outputFull == true) gateReasons.Add("output_storage_full");
            if (currentMaxWorkers.HasValue && currentMaxWorkers.Value == 0) gateReasons.Add("current_max_workers_zero");
            bool chainIncomplete = missing.Count > 0 || gateReasons.Contains("no_property_renter") || gateReasons.Contains("property_missing_attached")
                || gateReasons.Contains("owner_missing") || gateReasons.Contains("owner_missing_subarea_buffer") || gateReasons.Contains("area_cells_zero")
                || gateReasons.Contains("industrial_process_data_missing");
            string assessment;
            if (chainIncomplete) assessment = "company_not_processed_or_chain_incomplete";
            else if (maxWorkersPerCell.HasValue && maxWorkersPerCell.Value <= 0) assessment = "max_workers_per_cell_zero_expansion_never_helps";
            else if (canGrow == true) assessment = "growth_gates_open_prediction_only";
            else if (fittingWorkers.HasValue && fittingWorkers.Value <= 1) assessment = "scale_below_one_position";
            else if (outputFull == true) assessment = "output_storage_full_cap_may_shrink";
            else if (employees.HasValue && currentMaxWorkers.HasValue && employees.Value != currentMaxWorkers.Value) assessment = "waiting_for_workers_to_fill_current_cap";
            else if (fittingWorkers.HasValue && currentMaxWorkers.HasValue && fittingWorkers.Value - currentMaxWorkers.Value <= 1) assessment = "fitting_not_above_current_cap";
            else assessment = "unknown_gate_state";
            d["available"] = true;
            d["company"] = new { entity = DiagEntityJson(company), prefab = companyPrefab, kind = "extractor" };
            d["building"] = building != Entity.Null ? (object)new { entity = DiagEntityJson(building), prefab = PrefabNameOf(building) } : null;
            d["companyPrefab"] = new
            {
                entity = companyPrefabEntity != Entity.Null ? (object)DiagEntityJson(companyPrefabEntity) : null,
                name = companyPrefab,
                industrialProcess = process.HasValue ? (object)new
                {
                    source = processSource,
                    outputResource,
                    outputAmount = process.Value.m_Output.m_Amount,
                    maxWorkersPerCell = DiagRound(maxWorkersPerCell, 4),
                    workPerUnit = process.Value.m_WorkPerUnit,
                    isImport = process.Value.m_IsImport,
                } : null,
                industrialProcessMissingReason = process.HasValue ? null : "no IndustrialProcessData component on company or prefab entity",
            };
            d["queriesPresent"] = present;
            d["missingCompanyComponents"] = missing;
            d["propertyRenter"] = new
            {
                exists = cProp && property != Entity.Null && EntityManager.Exists(property),
                property = property != Entity.Null && EntityManager.Exists(property) ? (object)new { entity = DiagEntityJson(property), prefab = propertyPrefab } : null,
                propertyHasAttached,
                ownerParent = owner != Entity.Null && EntityManager.Exists(owner) ? (object)new { entity = DiagEntityJson(owner), prefab = ownerPrefab } : null,
            };
            d["area"] = new
            {
                known = ownerSubAreaKnown,
                cells = areaCells,
                surfaceAreaTotal = ownerSubAreaKnown ? (double?)Math.Round(surfaceAreaTotal, 2) : null,
                cellSize = 64.0,
                ownerSubAreaCount = ownerSubAreaKnown ? (int?)subAreaCount : null,
                lotAreas,
                lotAreasTruncated = lotAreas.Count >= 50,
                basis = "owner = PropertyRenter.m_Property -> Game.Objects.Attached.m_Parent; cells = sum(SubArea entities with Lot & Geometry: m_SurfaceArea)/64 (base building, InstalledUpgrades not applied)",
            };
            d["workforce"] = new
            {
                employees = employees.HasValue ? (int?)employees.Value : null,
                currentMaxWorkers = currentMaxWorkers.HasValue ? (int?)currentMaxWorkers.Value : null,
                maxWorkersSource = "Game.Companies.WorkProvider.m_MaxWorkers on the renter company entity (ExtractorAISystem-maintained real cap; not a wrong layer)",
                employeesSource = cEmp ? "Game.Companies.Employee buffer length on the company" : "Employee buffer missing",
                fittingWorkers = fittingWorkers.HasValue ? (int?)fittingWorkers.Value : null,
                fittingWorkersFormula = "ceil(IndustrialProcessData.m_MaxWorkersPerCell * areaCells / 2)",
                maxWorkersPerCell = DiagRound(maxWorkersPerCell, 4),
                outputResource,
                outputStored,
                storageLimit,
                outputFull,
                canGrow,
                gateReasons,
                assessment,
                predictedNextMaxWorkers = predictedNext,
                nextMaxWorkersIfUpdated = predictedNext,
                predictionOnly = true,
                rule = "ExtractorAISystem/ExtractorAITickJob: grow only when employeeCount==m_MaxWorkers && fittingWorkers-m_MaxWorkers>1 && outputStored<limit (jump to min(80,fitting) while <80 else +1); shrink when m_MaxWorkers>5 && outputStored>=limit; kMinimumEmployee=5,kMaximumInitEmployee=80,kUpdatesPerDay=32",
            };
            d["raw"] = new
            {
                companyStatsPresent = cStat,
                resources = resourcesRaw,
                resourcesTruncated = resourcesRaw.Count >= 30,
                storageLimitSource = storageLimit.HasValue ? "Game.Companies.StorageLimitData.m_Limit on company (upgrades not combined)" : null,
                workProviderRaw = currentMaxWorkers.HasValue ? (object)new { m_MaxWorkers = currentMaxWorkers.Value } : null,
                employeeBufferLength = employees,
                surfaceAreaTotal,
            };
            if (includeRaw)
            {
                var suspect = new Dictionary<string, object>(StringComparer.Ordinal);
                suspect["Workplaces_note"] = "Game.Companies.Workplaces/FreeWorkplaces are plain structs, not ECS components in this Game.dll build; they are NOT read and NOT used as a job source (ExtractorAISystem maintains WorkProvider.m_MaxWorkers)";
                suspect["ExtractorFacilityOnCompany"] = EntityManager.HasComponent<Game.Buildings.ExtractorFacility>(company);
                suspect["UpdateFrame"] = cUpd ? (object)new { present = true, note = "Game.Simulation.UpdateFrame shared component present; m_Index not read" } : null;
                suspect["resourcesFullBuffer"] = resourcesRaw;
                d["rawComponents"] = suspect;
            }
            return d;
        }

        /// <summary>Read-only component audit for ?inspect=index:version (company / extractor building / extractor area / other).</summary>
        private Dictionary<string, object> DiagInspectEntity(Entity entity, bool includeRaw)
        {
            bool isCompany = EntityManager.HasComponent<Game.Companies.ExtractorCompany>(entity) || EntityManager.HasComponent<Game.Companies.WorkProvider>(entity) || EntityManager.HasComponent<Game.Companies.Employee>(entity);
            bool isArea = EntityManager.HasComponent<Game.Areas.Extractor>(entity);
            bool isBuilding = EntityManager.HasComponent<Building>(entity);
            string kind = isArea ? "extractor_area" : isCompany ? "company_or_workplace" : isBuilding ? "building" : "other";
            var audit = new Dictionary<string, object>(StringComparer.Ordinal)
            {
                ["entity"] = DiagEntityJson(entity),
                ["prefab"] = PrefabNameOf(entity),
                ["kind"] = kind,
                ["readOnly"] = true,
            };
            var present = new List<string>();
            var absent = new List<string>();
            Action<string, bool> mark = (name, ok) => { if (ok) present.Add(name); else absent.Add(name); };
            mark("PrefabRef", EntityManager.HasComponent<PrefabRef>(entity));
            mark("Transform", EntityManager.HasComponent<Transform>(entity));
            mark("Building", EntityManager.HasComponent<Building>(entity));
            mark("Attached", EntityManager.HasComponent<Game.Objects.Attached>(entity));
            mark("Owner", EntityManager.HasComponent<Game.Common.Owner>(entity));
            mark("PropertyRenter", EntityManager.HasComponent<Game.Buildings.PropertyRenter>(entity));
            mark("ExtractorCompany", EntityManager.HasComponent<Game.Companies.ExtractorCompany>(entity));
            mark("WorkProvider", EntityManager.HasComponent<Game.Companies.WorkProvider>(entity));
            mark("Employee(buffer)", EntityManager.HasBuffer<Game.Companies.Employee>(entity));
            mark("Renter(buffer)", EntityManager.HasBuffer<Game.Buildings.Renter>(entity));
            mark("Resources(buffer)", EntityManager.HasBuffer<Game.Economy.Resources>(entity));
            mark("StorageLimitData", EntityManager.HasComponent<Game.Companies.StorageLimitData>(entity));
            mark("IndustrialProcessData", EntityManager.HasComponent<Game.Prefabs.IndustrialProcessData>(entity));
            mark("ExtractorFacility", EntityManager.HasComponent<Game.Buildings.ExtractorFacility>(entity));
            mark("Extractor", EntityManager.HasComponent<Game.Areas.Extractor>(entity));
            mark("Geometry", EntityManager.HasComponent<Game.Areas.Geometry>(entity));
            mark("Lot", EntityManager.HasComponent<Game.Areas.Lot>(entity));
            mark("SubArea(buffer)", EntityManager.HasBuffer<Game.Areas.SubArea>(entity));
            mark("OwnedVehicle(buffer)", EntityManager.HasBuffer<Game.Vehicles.OwnedVehicle>(entity));
            mark("DeathcareFacility", EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(entity));
            mark("Hospital", EntityManager.HasComponent<Game.Buildings.Hospital>(entity));
            mark("GarbageFacility", EntityManager.HasComponent<Game.Buildings.GarbageFacility>(entity));
            mark("School", EntityManager.HasComponent<Game.Buildings.School>(entity));
            mark("FireStation", EntityManager.HasComponent<Game.Buildings.FireStation>(entity));
            mark("PoliceStation", EntityManager.HasComponent<Game.Buildings.PoliceStation>(entity));
            mark("Park", EntityManager.HasComponent<Game.Buildings.Park>(entity));
            audit["present"] = present;
            audit["absent"] = absent;
            var raw = new Dictionary<string, object>(StringComparer.Ordinal);
            if (EntityManager.HasComponent<Building>(entity))
            {
                raw["Building"] = new { optionMask = EntityManager.GetComponentData<Building>(entity).m_OptionMask };
            }
            if (EntityManager.HasComponent<Game.Companies.WorkProvider>(entity))
            {
                raw["WorkProvider"] = new { m_MaxWorkers = EntityManager.GetComponentData<Game.Companies.WorkProvider>(entity).m_MaxWorkers };
            }
            if (EntityManager.HasBuffer<Game.Companies.Employee>(entity))
            {
                raw["EmployeeLength"] = EntityManager.GetBuffer<Game.Companies.Employee>(entity, isReadOnly: true).Length;
            }
            if (EntityManager.HasComponent<Game.Buildings.ExtractorFacility>(entity))
            {
                Game.Buildings.ExtractorFacility ef = EntityManager.GetComponentData<Game.Buildings.ExtractorFacility>(entity);
                raw["ExtractorFacility"] = new { flags = ef.m_Flags.ToString(), timer = ef.m_Timer, mainBuildingFlags = ef.m_MainBuildingFlags.ToString(), note = "animation/facility state only; NOT a job source" };
            }
            if (EntityManager.HasComponent<Game.Areas.Extractor>(entity))
            {
                raw["Extractor"] = DiagExtractorRaw(EntityManager.GetComponentData<Game.Areas.Extractor>(entity));
            }
            if (EntityManager.HasComponent<Game.Areas.Geometry>(entity))
            {
                Game.Areas.Geometry g = EntityManager.GetComponentData<Game.Areas.Geometry>(entity);
                raw["Geometry"] = new { surfaceArea = DiagRound(g.m_SurfaceArea, 2), center = new { x = DiagRound(g.m_CenterPosition.x, 2), y = DiagRound(g.m_CenterPosition.y, 2), z = DiagRound(g.m_CenterPosition.z, 2) } };
            }
            raw["Workplaces_note"] = "Game.Companies.Workplaces/FreeWorkplaces are plain structs (not ECS components) and are deliberately not read as a job source";
            if (EntityManager.HasComponent<Game.Prefabs.IndustrialProcessData>(entity))
            {
                Game.Prefabs.IndustrialProcessData ip = EntityManager.GetComponentData<Game.Prefabs.IndustrialProcessData>(entity);
                raw["IndustrialProcessData"] = new { outputResource = DiagResourceName(ip.m_Output.m_Resource), outputAmount = ip.m_Output.m_Amount, maxWorkersPerCell = DiagRound(ip.m_MaxWorkersPerCell, 4), workPerUnit = ip.m_WorkPerUnit, isImport = ip.m_IsImport };
            }
            if (EntityManager.HasBuffer<Game.Economy.Resources>(entity))
            {
                var res = new List<object>();
                DynamicBuffer<Game.Economy.Resources> rb = EntityManager.GetBuffer<Game.Economy.Resources>(entity, isReadOnly: true);
                for (int i = 0; i < rb.Length && i < 30; i++) res.Add(new { resource = DiagResourceName(rb[i].m_Resource), amount = rb[i].m_Amount });
                raw["Resources"] = res;
            }
            if (EntityManager.HasComponent<Game.Buildings.PropertyRenter>(entity))
            {
                Entity p = EntityManager.GetComponentData<Game.Buildings.PropertyRenter>(entity).m_Property;
                raw["PropertyRenter"] = new { property = p != Entity.Null && EntityManager.Exists(p) ? (object)new { entity = DiagEntityJson(p), prefab = PrefabNameOf(p), hasAttached = EntityManager.HasComponent<Game.Objects.Attached>(p) } : null };
            }
            if (EntityManager.HasComponent<Game.Areas.Extractor>(entity) && EntityManager.HasBuffer<Game.Areas.SubArea>(entity))
            {
                raw["SubAreaLength"] = EntityManager.GetBuffer<Game.Areas.SubArea>(entity, isReadOnly: true).Length;
            }
            if (EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(entity))
            {
                Game.Buildings.DeathcareFacility df = EntityManager.GetComponentData<Game.Buildings.DeathcareFacility>(entity);
                raw["DeathcareFacility"] = new { flags = (int)df.m_Flags, processingState = DiagRound(df.m_ProcessingState, 4), longTermStoredCount = df.m_LongTermStoredCount };
            }
            if (isCompany && EntityManager.HasComponent<Game.Buildings.PropertyRenter>(entity))
            {
                audit["extractorDiagnostics"] = DiagExtractorDiagnostics(entity, Entity.Null, true);
            }
            audit["raw"] = raw;
            return audit;
        }

        private static object DiagExtractorRaw(Game.Areas.Extractor ex)
        {
            return new
            {
                resourceAmount = DiagRound(ex.m_ResourceAmount, 4),
                maxConcentration = DiagRound(ex.m_MaxConcentration, 6),
                extractedAmount = DiagRound(ex.m_ExtractedAmount, 4),
                workAmount = DiagRound(ex.m_WorkAmount, 4),
                harvestedAmount = DiagRound(ex.m_HarvestedAmount, 4),
                totalExtracted = DiagRound(ex.m_TotalExtracted, 4),
                workType = ex.m_WorkType.ToString(),
                note = "raw runtime Game.Areas.Extractor fields; totalExtracted is known-unreliable for actual extraction; extracted/work/harvested are exposed raw without interpretation",
            };
        }

        private BridgeResponse GetIndustryDiagnostics(BridgeRequest request)
        {
            if (!DiagGetOnly(request, out BridgeResponse getError))
            {
                return getError;
            }
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            string scope = "all";
            if (request.Query.TryGetValue("scope", out string rawScope) && !string.IsNullOrWhiteSpace(rawScope))
            {
                scope = rawScope.Trim().ToLowerInvariant();
                if (scope != "areas" && scope != "companies" && scope != "all")
                {
                    return BridgeResponse.Error(400, "scope must be areas|companies|all");
                }
            }
            bool includeCompanies = !request.TryGetBool("includeCompanies", out bool rawIncludeCompanies) || rawIncludeCompanies;
            int limit = request.TryGetInt("limit", out int rawLimit) ? math.clamp(rawLimit, 1, 500) : 200;
            int offset = request.TryGetInt("offset", out int rawOffset) ? System.Math.Max(0, rawOffset) : 0;
            string areaFilter = request.Query.TryGetValue("area", out string rawArea) && !string.IsNullOrWhiteSpace(rawArea) ? rawArea.Trim() : null;
            string resourceFilter = request.Query.TryGetValue("resource", out string rawResource) && !string.IsNullOrWhiteSpace(rawResource) ? rawResource.Trim() : null;
            bool includeIdle = request.TryGetBool("includeIdle", out bool rawIncludeIdle) && rawIncludeIdle;
            bool includeRawComponents = request.TryGetBool("includeRawComponents", out bool rawRawComponents) && rawRawComponents;
            string inspectRef = request.Query.TryGetValue("inspect", out string rawInspect) && !string.IsNullOrWhiteSpace(rawInspect) ? rawInspect.Trim() : null;
            object inspection = null;
            if (inspectRef != null)
            {
                if (!TryParseEntityRef(inspectRef, out Entity inspectEntity) || !EntityManager.Exists(inspectEntity))
                {
                    return BridgeResponse.Error(404, $"inspect entity '{inspectRef}' does not exist (stale index:version? re-read from the current endpoint response)");
                }
                inspection = DiagInspectEntity(inspectEntity, true);
            }

            DiagFrame start = ReadDiagFrame();
            var warnings = new List<string>
            {
                "reportedTotalExtracted is NOT actual extraction: Extractor.m_TotalExtracted read 0.0 for all 20 areas while /city/production reported Timber production in the millions; treat it as an unimplemented/unreliable field",
                "extractor renter Employee buffers read 0 employees while manufacturers read real values; actualEmployees/actualExtraction stay null because no trustworthy native ledger is read here",
            };
            var prodQuery = new BridgeRequest { Method = "GET", Path = "/city/production" };
            if (resourceFilter != null) prodQuery.Query["resource"] = resourceFilter;
            if (includeIdle) prodQuery.Query["includeIdle"] = "true";
            JObject production = DiagParse(GetProduction(prodQuery));
            if (production == null)
            {
                return BridgeResponse.Error(503, "GET /city/production did not return a JSON object");
            }
            var cityResources = new List<JToken>();
            if (production["resources"] is JArray prodResources)
            {
                foreach (JToken row in prodResources)
                {
                    cityResources.Add(row);
                }
            }
            var productionByName = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
            foreach (JToken row in cityResources)
            {
                string name = row["resource"]?.ToString();
                if (!string.IsNullOrEmpty(name) && row["production"] != null)
                {
                    productionByName[name] = row["production"].Value<long>();
                }
            }

            // ---- icons (owner -> icon types) for No Inputs per company/building
            List<DiagIcon> icons = ScanDiagIcons(out Dictionary<string, int> iconCounts);
            var iconsByOwner = new Dictionary<Entity, List<string>>();
            foreach (DiagIcon icon in icons)
            {
                if (icon.Owner == Entity.Null)
                {
                    continue;
                }
                if (!iconsByOwner.TryGetValue(icon.Owner, out List<string> list))
                {
                    list = new List<string>();
                    iconsByOwner[icon.Owner] = list;
                }
                if (!list.Contains(icon.Type))
                {
                    list.Add(icon.Type);
                }
            }
            int noInputsIcons = iconCounts.Where(p => p.Key.IndexOf("No Inputs", StringComparison.OrdinalIgnoreCase) >= 0).Sum(p => p.Value);

            // ---- companies from Renter buffers
            var allCompanies = new List<DiagCompanyInfo>();
            var manufacturingBuildings = new HashSet<Entity>();
            using (NativeArray<Entity> buildings = PlacedBuildingQuery.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity building in buildings.OrderBy(e => e.Index))
                {
                    if (!EntityManager.HasBuffer<Game.Buildings.Renter>(building))
                    {
                        continue;
                    }
                    DynamicBuffer<Game.Buildings.Renter> renters = EntityManager.GetBuffer<Game.Buildings.Renter>(building, isReadOnly: true);
                    if (renters.Length == 0)
                    {
                        continue;
                    }
                    string buildingPrefab = PrefabNameOf(building);
                    float3 position = EntityManager.GetComponentData<Transform>(building).m_Position;
                    for (int i = 0; i < renters.Length; i++)
                    {
                        Entity renter = renters[i].m_Renter;
                        if (renter == Entity.Null || !EntityManager.Exists(renter))
                        {
                            continue;
                        }
                        string companyPrefab = PrefabNameOf(renter);
                        string kind = DiagClassifyCompany(renter, companyPrefab);
                        if (kind == null)
                        {
                            continue;
                        }
                        var info = new DiagCompanyInfo
                        {
                            Renter = renter,
                            Building = building,
                            BuildingPrefab = buildingPrefab,
                            CompanyPrefab = companyPrefab,
                            Kind = kind,
                            Position = position,
                            Employees = EntityManager.HasBuffer<Game.Companies.Employee>(renter) ? EntityManager.GetBuffer<Game.Companies.Employee>(renter, isReadOnly: true).Length : (int?)null,
                            MaxWorkers = EntityManager.HasComponent<Game.Companies.WorkProvider>(renter) ? EntityManager.GetComponentData<Game.Companies.WorkProvider>(renter).m_MaxWorkers : (int?)null,
                        };
                        if (iconsByOwner.TryGetValue(renter, out List<string> renterIcons)) info.Notifications.AddRange(renterIcons);
                        if (iconsByOwner.TryGetValue(building, out List<string> buildingIcons))
                        {
                            foreach (string t in buildingIcons)
                            {
                                if (!info.Notifications.Contains(t)) info.Notifications.Add(t);
                            }
                        }
                        if (kind == "manufacturer" || kind == "processor")
                        {
                            manufacturingBuildings.Add(building);
                        }
                        allCompanies.Add(info);
                    }
                }
            }

            // ---- extractor areas (existing handler output) enriched with owner-building ECS readings
            var existingAreas = new List<object>();
            var existingAreasJson = new List<JObject>();
            int zeroResourceAreas = 0;
            int noRenterAreas = 0;
            int reportedZero = 0;
            bool areaFilterMatched = areaFilter == null;
            BridgeResponse areaResponse = ListSpecializedAreas(DiagSubRequest("/build/specialized-area/list"));
            JObject areaJson = areaResponse != null && areaResponse.Status == 200 ? DiagParse(areaResponse) : null;
            if (areaJson == null)
            {
                return BridgeResponse.Error(503, "GET /build/specialized-area/list did not return a JSON object");
            }
            var areaRows = new List<JObject>();
            if (areaJson["existingAreas"] is JArray rawAreas)
            {
                foreach (JToken token in rawAreas)
                {
                    if (token is JObject obj)
                    {
                        areaRows.Add(obj);
                    }
                }
            }
            foreach (JObject area in areaRows)
            {
                JToken entityToken = area["entity"];
                int aIndex = entityToken != null && entityToken["index"] != null ? entityToken["index"].Value<int>() : 0;
                int aVersion = entityToken != null && entityToken["version"] != null ? entityToken["version"].Value<int>() : 0;
                string entityRef = aIndex.ToString(CultureInfo.InvariantCulture) + ":" + aVersion.ToString(CultureInfo.InvariantCulture);
                string mapFeature = area["mapFeature"]?.ToString();
                double surfaceArea = area["surfaceArea"] != null ? area["surfaceArea"].Value<double>() : 0;
                double resourceAmount = area["resourceAmount"] != null ? area["resourceAmount"].Value<double>() : 0;
                double reportedTotal = area["totalExtracted"] != null ? area["totalExtracted"].Value<double>() : 0;
                if (resourceAmount <= 0) zeroResourceAreas++;
                if (reportedTotal == 0) reportedZero++;
                string mappedResource = DiagMapFeatureResource(mapFeature);
                if (resourceFilter != null && (mappedResource == null || !string.Equals(mappedResource, resourceFilter, StringComparison.OrdinalIgnoreCase)))
                {
                    continue;
                }
                if (areaFilter != null && !string.Equals(entityRef, areaFilter, StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                areaFilterMatched = true;
                bool? reportedReliable = null;
                if (reportedTotal != 0)
                {
                    reportedReliable = true;
                }
                else if (mappedResource != null && productionByName.TryGetValue(mappedResource, out long mappedProduction) && mappedProduction > 0)
                {
                    reportedReliable = false;
                }
                var flags = new List<string> { "actual_extraction_unavailable" };
                if (resourceAmount <= 0) flags.Add("zero_resource");
                if (reportedTotal == 0) flags.Add("reported_total_extracted_zero");
                JToken ownerToken = area["owner"];
                JToken extractorBuildingToken = ownerToken != null ? ownerToken["extractorBuilding"] : null;
                bool broken = ownerToken != null && ownerToken["broken"] != null && ownerToken["broken"].Value<bool>();
                if (broken) flags.Add("owner_broken");
                int renterCount = extractorBuildingToken != null && extractorBuildingToken["renters"] != null ? extractorBuildingToken["renters"].Value<int>() : 0;
                if (extractorBuildingToken == null) flags.Add("no_extractor_building");
                else if (renterCount == 0)
                {
                    noRenterAreas++;
                    flags.Add("no_renter");
                }
                object extractorCompany = null;
                object workProvider = null;
                object extractorDiagnostics = null;
                object extractorRaw = null;
                object extractorOutputStored = null;
                bool? buildingEnabled = null;
                Entity extractorAreaEntity = DiagEntityRef(aIndex, aVersion);
                if (EntityManager.Exists(extractorAreaEntity) && EntityManager.HasComponent<Game.Areas.Extractor>(extractorAreaEntity))
                {
                    extractorRaw = DiagExtractorRaw(EntityManager.GetComponentData<Game.Areas.Extractor>(extractorAreaEntity));
                }
                if (extractorBuildingToken != null && extractorBuildingToken["index"] != null && extractorBuildingToken["version"] != null)
                {
                    Entity eb = DiagEntityRef(extractorBuildingToken["index"].Value<int>(), extractorBuildingToken["version"].Value<int>());
                    Entity firstCompanyEntity = Entity.Null;
                    if (EntityManager.Exists(eb))
                    {
                        if (EntityManager.HasComponent<Building>(eb))
                        {
                            Building b = EntityManager.GetComponentData<Building>(eb);
                            buildingEnabled = (b.m_OptionMask & (1u << (int)BuildingOption.Inactive)) == 0u;
                        }
                        int renterWorkers = 0;
                        bool renterWorkersKnown = false;
                        int? renterMax = null;
                        string firstCompany = null;
                        if (EntityManager.HasBuffer<Game.Buildings.Renter>(eb))
                        {
                            DynamicBuffer<Game.Buildings.Renter> rl = EntityManager.GetBuffer<Game.Buildings.Renter>(eb, isReadOnly: true);
                            for (int i = 0; i < rl.Length; i++)
                            {
                                Entity r = rl[i].m_Renter;
                                if (r == Entity.Null || !EntityManager.Exists(r)) continue;
                                if (firstCompanyEntity == Entity.Null) firstCompanyEntity = r;
                                string rp = PrefabNameOf(r);
                                if (firstCompany == null) firstCompany = rp;
                                if (EntityManager.HasBuffer<Game.Companies.Employee>(r))
                                {
                                    renterWorkersKnown = true;
                                    renterWorkers += EntityManager.GetBuffer<Game.Companies.Employee>(r, isReadOnly: true).Length;
                                }
                                if (EntityManager.HasComponent<Game.Companies.WorkProvider>(r))
                                {
                                    int mw = EntityManager.GetComponentData<Game.Companies.WorkProvider>(r).m_MaxWorkers;
                                    renterMax = (renterMax ?? 0) + mw;
                                }
                            }
                        }
                        if (EntityManager.HasComponent<Game.Companies.WorkProvider>(eb))
                        {
                            int mw = EntityManager.GetComponentData<Game.Companies.WorkProvider>(eb).m_MaxWorkers;
                            if (renterMax == null) renterMax = mw;
                        }
                        extractorCompany = firstCompany;
                        workProvider = new { workers = renterWorkersKnown ? (int?)renterWorkers : null, maxWorkers = renterMax, employees = (int?)null, source = "renters' Employee buffer length + WorkProvider.m_MaxWorkers (ExtractorAISystem-maintained real cap on the company entity; see extractorDiagnostics)" };
                        extractorDiagnostics = firstCompanyEntity != Entity.Null
                            ? (object)DiagExtractorDiagnostics(firstCompanyEntity, eb, includeRawComponents)
                            : new Dictionary<string, object> { ["available"] = false, ["reason"] = "extractor_building_has_no_renter_entity" };
                    }
                }
                if (extractorDiagnostics == null)
                {
                    extractorDiagnostics = new Dictionary<string, object> { ["available"] = false, ["reason"] = extractorBuildingToken == null ? "no_extractor_building" : "extractor_building_missing_or_stale" };
                }
                if (extractorDiagnostics is Dictionary<string, object> diagDict
                    && diagDict.TryGetValue("workforce", out object wfObj) && wfObj is Dictionary<string, object> wf
                    && wf.TryGetValue("outputStored", out object outputStoredValue))
                {
                    extractorOutputStored = outputStoredValue;
                }
                existingAreas.Add(new
                {
                    entity = new { index = aIndex, version = aVersion },
                    prefab = area["prefab"]?.ToString(),
                    mapFeature,
                    mappedResource,
                    center = area["center"],
                    surfaceArea,
                    resourceAmount,
                    maxConcentration = area["maxConcentration"],
                    reportedTotalExtracted = reportedTotal,
                    reportedReliable,
                    actualExtraction = (double?)null,
                    extractorCompany,
                    extractorRaw,
                    extractorDiagnostics,
                    owner = ownerToken,
                    extractorBuilding = extractorBuildingToken == null ? null : new
                    {
                        index = extractorBuildingToken["index"]?.Value<int>(),
                        version = extractorBuildingToken["version"]?.Value<int>(),
                        prefab = extractorBuildingToken["prefab"]?.ToString(),
                        renters = renterCount,
                        renterCompanyPrefab = extractorCompany,
                        enabled = buildingEnabled,
                        workProvider,
                        outputStored = extractorOutputStored,
                        inputs = (object)null,
                    },
                    flags,
                });
            }
            if (areaFilter != null && !areaFilterMatched)
            {
                return BridgeResponse.Error(404, $"no extractor area matches '{areaFilter}' (use 'index:version' from /build/specialized-area/list)");
            }

            // ---- companies JSON (paginated)
            List<DiagCompanyInfo> companiesInScope = scope == "areas" || !includeCompanies ? new List<DiagCompanyInfo>() : allCompanies;
            int returned = 0;
            var companiesJson = new List<object>();
            foreach (DiagCompanyInfo c in companiesInScope.Skip(offset).Take(limit))
            {
                returned++;
                bool suspectZero = c.Kind == "extractor" && c.Employees == 0;
                companiesJson.Add(new
                {
                    entity = DiagEntityJson(c.Renter),
                    building = new { entity = DiagEntityJson(c.Building), prefab = c.BuildingPrefab, position = new { x = DiagRound(c.Position.x, 1), z = DiagRound(c.Position.z, 1) } },
                    prefab = c.CompanyPrefab,
                    companyPrefab = c.CompanyPrefab,
                    kind = c.Kind,
                    employees = c.Employees,
                    employeesSource = "company Employee buffer length (legacy renter gauge)",
                    employeesReliable = c.Kind == "extractor" ? (bool?)false : (c.Employees.HasValue ? (bool?)null : null),
                    actualEmployees = (int?)null,
                    maxWorkers = c.MaxWorkers,
                    inputs = (object)null,
                    outputStored = (long?)null,
                    shortages = (object)null,
                    notifications = c.Notifications,
                    flags = suspectZero ? new[] { "employees_zero_suspect_extractor_gauge" } : new string[0],
                    extractorDiagnostics = c.Kind == "extractor" ? (object)DiagExtractorDiagnostics(c.Renter, c.Building, includeRawComponents) : null,
                });
            }
            int totalCompanies = allCompanies.Count;
            bool companiesTruncated = scope != "areas" && includeCompanies && offset + limit < allCompanies.Count;
            var kindCounts = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (DiagCompanyInfo c in allCompanies)
            {
                kindCounts[c.Kind] = kindCounts.TryGetValue(c.Kind, out int kc) ? kc + 1 : 1;
            }
            bool extractorLedgerRead = false;

            DiagFrame end = ReadDiagFrame();
            return BridgeResponse.Json(new
            {
                schema = "cs2-diag/industry-v1",
                snapshot = BuildDiagSnapshot(start, end),
                request = new { scope, area = areaFilter, resource = resourceFilter, includeCompanies, limit, offset, includeIdle, includeRawComponents, inspect = inspectRef },
                inspection,
                cityResources = scope == "companies" ? new List<JToken>() : cityResources,
                topDeficits = production["topDeficits"] ?? new JArray(),
                topSurpluses = production["topSurpluses"] ?? new JArray(),
                areas = scope == "companies" ? new List<object>() : existingAreas,
                companies = companiesJson,
                summary = new
                {
                    areas = areaRows.Count,
                    zeroResourceAreas,
                    noRenterAreas,
                    areasWithReportedExtractionZero = reportedZero,
                    noInputsIcons,
                    companies = allCompanies.Count,
                    companyKinds = kindCounts,
                    manufacturingBuildings = manufacturingBuildings.Count,
                    returnedCityResources = cityResources.Count,
                },
                pagination = new { limit, offset, totalCompanies, returnedCompanies = returned, truncated = companiesTruncated },
                coverage = new
                {
                    cityProduction = true,
                    areaResourceStock = true,
                    reportedTotalExtracted = "unreliable",
                    actualExtraction = false,
                    companyLedger = false,
                    actualEmployees = false,
                    workProviderMaxWorkers = true,
                    extractorJobs = new
                    {
                        maxWorkers = true,
                        employees = true,
                        fittingWorkers = true,
                        maxWorkersPerCell = true,
                        areaCells = true,
                        outputStored = true,
                        storageLimit = true,
                        note = "extractorDiagnostics is a read-only breakdown of the ExtractorAISystem-maintained company WorkProvider cap; predictionOnly=true values are derived, never written; missing fields are null with gateReasons",
                    },
                    renterEmployeesLegacyGauge = true,
                    rawComponents = includeRawComponents,
                    inspection = inspection != null,
                    extractorLedgerRead,
                    limitations = new[]
                    {
                        "reportedTotalExtracted comes straight from Game.Areas.Extractor.m_TotalExtracted and is not actual extraction",
                        "per-company inputs/outputs/stored/shortages are not read (no safe public ledger read is implemented)",
                        "actualExtraction and actualEmployees remain null; only city-level /city/production is real output data",
                        "No Inputs icon counts are observed icons; their cause (no inputs vs no workers vs logistics) is not attributed here",
                    },
                },
                warnings,
            });
        }
    }
}
