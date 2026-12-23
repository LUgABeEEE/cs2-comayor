using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using Game;
using Game.Areas;
using Game.City;
using Game.Common;
using Game.Prefabs;
using Game.Simulation;
using Game.Tools;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;

namespace CS2MCP
{
    /// <summary>
    /// Fiscal Overhaul v1.3.3 (assembly FiscalOverhaul.dll) integration.
    ///
    /// This file is additive and self-contained: it does not reference the mod at
    /// compile time. Every access to mod types goes through reflection at request
    /// time, inside try/catch. If the mod is missing / a different version / the
    /// city is not loaded, the handler returns a structured JSON error and never
    /// throws into the base bridge.
    ///
    /// Routes (dispatched by RequestHandlers.Handle via /fiscal/*):
    ///   GET  /fiscal/status
    ///   GET  /fiscal/summary
    ///   GET  /fiscal/tax-rates[?district=...]
    ///   GET  /fiscal/district?district=<name|index:version|outside>
    ///   GET  /fiscal/service-budgets
    ///   GET  /fiscal/history[?district=...]
    ///   POST /fiscal/district-tax/set
    ///   POST /fiscal/district-tax/clear
    ///   POST /fiscal/district-tax/restore
    ///   POST /fiscal/district-service-budget/set
    ///   POST /fiscal/district-service-budget/restore
    ///
    /// Write contract (both write families):
    ///   params may be sent in the query string or as a JSON object body
    ///   (query wins). dryRun defaults to TRUE: omitting it only previews.
    ///   A real mutation requires dryRun=false AND confirm=true.
    ///   verify defaults to true (read back raw row + effective value).
    ///   rollback=true restores the exact previous row after verifying.
    ///
    /// Evidence (FiscalOverhaul.dll v1.3.3, decompiled with ilspycmd):
    ///   - TaxRatesSystem.Rates (FiscalOverhaul.Logic.TaxRateTable) is the
    ///     persisted store (IDefaultSerializable/ISerializable). It holds every
    ///     city density offset and every district override.
    ///   - DensityTaxState.Table wraps that same table; DensityTaxState exposes
    ///     the public static API the mod's own UI uses:
    ///       SetDistrictValue(type, zone, key, area, areaVersion, value,
    ///                        cityRates, limits) : bool
    ///       ClearDistrictValue(type, zone, key, area, areaVersion) : bool
    ///     TaxRatesUISystem.SetTaxRate (binding "fiscalOverhaul.setTaxRate")
    ///     calls exactly these two methods; TaxRateModel clamps values and
    ///     removes an override when it equals the inherited rate.
    ///   - DistrictServiceBudgetSystem.Set(service, isOutside, district, budget)
    ///     is the public method called by DistrictServiceBudgetUISystem's
    ///     "fiscalOverhaul.setDistrictServiceBudget" binding. Budget 0 clears;
    ///     positive values are clamped to 50..150.
    ///   - TaxEngineSystem.Mode / Warning / Ledger, DistrictBudgetSystem
    ///     .TryGetHistory / .TryGetServiceWeights / .LiveValues,
    ///     ServiceUpkeepSystem.Columns / .History / .LiveWeights are public and
    ///     are read here without mutation.
    /// No private member of the mod is written by this file.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        // ------------------------------------------------------------------
        // Constants / small data types
        // ------------------------------------------------------------------

        private const string FiscalAssemblySimpleName = "FiscalOverhaul";

        private static readonly string[] FiscalZoneNames = { "Residential", "Commercial", "Industrial", "Office" };
        private static readonly string[] FiscalDensityNames = { "Low", "Medium", "High" };
        private static readonly string[] FiscalTaxTypeNames = { "Density", "District", "ZoneRate", "ResourceRate" };

        // DistrictHistory slot -> (side, source name). Mirrors DistrictBudgetMath.Spread:
        // income slots 0..10 map to DistrictIncomeSources, expense slots 11..15 to DistrictExpenseSources.
        private static readonly string[][] FiscalDistrictSlotLabels =
        {
            new[] { "income", "TaxResidential" },
            new[] { "income", "TaxCommercial" },
            new[] { "income", "TaxIndustrial" },
            new[] { "income", "TaxOffice" },
            new[] { "income", "FeeElectricity" },
            new[] { "income", "FeeWater" },
            new[] { "income", "FeeHealthcare" },
            new[] { "income", "FeeEducation" },
            new[] { "income", "FeeGarbage" },
            new[] { "income", "FeePublicTransport" },
            new[] { "income", "FeeParking" },
            new[] { "expense", "SubsidyResidential" },
            new[] { "expense", "SubsidyCommercial" },
            new[] { "expense", "SubsidyIndustrial" },
            new[] { "expense", "SubsidyOffice" },
            new[] { "expense", "ServiceUpkeep" },
        };

        private sealed class FiscalModException : Exception
        {
            public readonly int Status;
            public readonly string Code;

            public FiscalModException(string code, int status, string message) : base(message)
            {
                Code = code;
                Status = status;
            }
        }

        private sealed class FiscalEnv
        {
            public Assembly Asm;
            public Type TaxRatesType, TaxEngineType, DistrictBudgetType, ServiceUpkeepType, DistrictServiceBudgetType;
            public Type DensityStateType, TaxRateModelType, TaxResolverType, TaxRateTableType, TaxLimitsType;
            public Type TaxTypeEnum, TaxZoneEnum, DensityEnum, BudgetHistoryMathType, ServiceUpkeepSplitType;
            public ComponentSystemBase TaxRates, TaxEngine, DistrictBudget, ServiceUpkeep, DistrictServiceBudget;
        }

        private sealed class FiscalRateRow
        {
            public int Type, Zone, Key, Area, AreaVersion, Value;

            public FiscalRateRow Clone()
            {
                return new FiscalRateRow { Type = Type, Zone = Zone, Key = Key, Area = Area, AreaVersion = AreaVersion, Value = Value };
            }
        }

        private sealed class FiscalAreaRef
        {
            public Entity Entity;
            public int Area;
            public int AreaVersion;
            public bool IsOutside;
            public string Key;   // "index:version" or "outside"
            public int Index;    // entity index when district
            public string Name;
        }

        private sealed class FiscalDistrictRef
        {
            public Entity Entity;
            public int Index;
            public int Version;
            public string Key;
            public string Name;
        }

        private sealed class FiscalRateSnapshot
        {
            public object TableObject;
            public object LimitsObject;
            public int[] CityRates = new int[0];
            public int[] ZoneMin = new int[4];
            public int[] ZoneMax = new int[4];
            public int JobLevelMin, JobLevelMax, ResourceMin, ResourceMax;
            public bool DensityEnabled, DensityCharged;
            public bool SameTableAsTaxRatesStore;
            public readonly List<FiscalRateRow> Rows = new List<FiscalRateRow>();

            public int CityZoneRate(int zone)
            {
                return CityRates[0] + CityRates[1 + zone];
            }

            public int CityItemRate(int zone, int key)
            {
                return CityZoneRate(zone) + CityRates[OffsetIndex(zone, key)];
            }

            public static int OffsetIndex(int zone, int key)
            {
                if (zone == 0) return 5 + key;
                if (zone == 1) return 10 + key;
                return 51 + key;
            }

            public int ItemMin(int zone) { return zone == 0 ? JobLevelMin : ResourceMin; }
            public int ItemMax(int zone) { return zone == 0 ? JobLevelMax : ResourceMax; }

            public static int Clamp(int value, int min, int max)
            {
                if (value < min) return min;
                if (value > max) return max;
                return value;
            }

            public FiscalRateRow FindRow(int type, int zone, int key, int area, int areaVersion)
            {
                for (int i = 0; i < Rows.Count; i++)
                {
                    FiscalRateRow r = Rows[i];
                    if (r.Type == type && r.Zone == zone && r.Key == key && r.Area == area && r.AreaVersion == areaVersion)
                    {
                        return r;
                    }
                }
                return null;
            }

            public int CityDensityRaw(int zone, int density)
            {
                FiscalRateRow r = FindRow(0, zone, density, 0, 0);
                return r != null ? r.Value : 0;
            }

            public int DistrictZoneRate(int area, int areaVersion, int zone)
            {
                FiscalRateRow r = FindRow(2, zone, 0, area, areaVersion);
                return r != null ? r.Value : CityZoneRate(zone);
            }

            // Mirrors FiscalOverhaul.Logic.TaxRateModel.DistrictItemRate.
            public int DistrictItemRate(int area, int areaVersion, int zone, int key)
            {
                FiscalRateRow zoneRow = FindRow(2, zone, 0, area, areaVersion);
                FiscalRateRow itemRow = FindRow(3, zone, key, area, areaVersion);
                if (zoneRow == null && itemRow == null)
                {
                    return CityItemRate(zone, key);
                }
                int zoneValue = zoneRow != null ? zoneRow.Value : CityZoneRate(zone);
                int offsetValue = itemRow != null ? itemRow.Value : CityRates[OffsetIndex(zone, key)];
                return Clamp(zoneValue + offsetValue, ItemMin(zone), ItemMax(zone));
            }

            // Mirrors TaxRateModel.DistrictDensityRate: district row, else city density entry, else 0.
            public int DistrictDensityRate(int area, int areaVersion, int zone, int density)
            {
                FiscalRateRow r = FindRow(0, zone, density, area, areaVersion);
                return r != null ? r.Value : CityDensityRaw(zone, density);
            }

            public int Effective(int type, int zone, int key, int area, int areaVersion)
            {
                if (type == 2) return DistrictZoneRate(area, areaVersion, zone);
                if (type == 3) return DistrictItemRate(area, areaVersion, zone, key);
                if (type == 0) return DistrictDensityRate(area, areaVersion, zone, key);
                return 0;
            }

            public FiscalRateSnapshot Clone()
            {
                var copy = new FiscalRateSnapshot
                {
                    TableObject = TableObject,
                    LimitsObject = LimitsObject,
                    CityRates = CityRates,
                    ZoneMin = ZoneMin,
                    ZoneMax = ZoneMax,
                    JobLevelMin = JobLevelMin,
                    JobLevelMax = JobLevelMax,
                    ResourceMin = ResourceMin,
                    ResourceMax = ResourceMax,
                    DensityEnabled = DensityEnabled,
                    DensityCharged = DensityCharged,
                    SameTableAsTaxRatesStore = SameTableAsTaxRatesStore,
                };
                foreach (FiscalRateRow r in Rows) copy.Rows.Add(r.Clone());
                return copy;
            }

            public FiscalRateRow Upsert(int type, int zone, int key, int area, int areaVersion, int value)
            {
                FiscalRateRow r = FindRow(type, zone, key, area, areaVersion);
                if (r == null)
                {
                    r = new FiscalRateRow { Type = type, Zone = zone, Key = key, Area = area, AreaVersion = areaVersion, Value = value };
                    Rows.Add(r);
                }
                else
                {
                    r.Value = value;
                }
                return r;
            }

            public bool RemoveRow(int type, int zone, int key, int area, int areaVersion)
            {
                for (int i = 0; i < Rows.Count; i++)
                {
                    FiscalRateRow r = Rows[i];
                    if (r.Type == type && r.Zone == zone && r.Key == key && r.Area == area && r.AreaVersion == areaVersion)
                    {
                        Rows.RemoveAt(i);
                        return true;
                    }
                }
                return false;
            }

            // Simulates TaxRateModel.SetDistrictValue's raw-row effect on this snapshot.
            public void SimulateSet(int type, int zone, int key, int area, int areaVersion, int value)
            {
                if (type == 2)
                {
                    int target = Clamp(value, ZoneMin[zone], ZoneMax[zone]);
                    if (target == CityZoneRate(zone)) RemoveRow(2, zone, 0, area, areaVersion);
                    else Upsert(2, zone, 0, area, areaVersion, target);
                }
                else if (type == 3)
                {
                    int target = Clamp(value, ItemMin(zone), ItemMax(zone));
                    RemoveRow(3, zone, key, area, areaVersion);
                    int inherited = DistrictItemRate(area, areaVersion, zone, key);
                    if (target == inherited) return;
                    int zoneRate = DistrictZoneRate(area, areaVersion, zone);
                    Upsert(3, zone, key, area, areaVersion, target - zoneRate);
                }
                else if (type == 0)
                {
                    int target = Clamp(value, -5, 10);
                    if (target == CityDensityRaw(zone, key)) RemoveRow(0, zone, key, area, areaVersion);
                    else Upsert(0, zone, key, area, areaVersion, target);
                }
            }
        }

        // ------------------------------------------------------------------
        // Router
        // ------------------------------------------------------------------

        /// <summary>
        /// Single entry point for every /fiscal/* route. Read-only routes answer
        /// GET; mutation routes answer POST only. Never lets an exception escape.
        /// </summary>
        private BridgeResponse HandleFiscal(BridgeRequest request)
        {
            string path = request == null ? "" : (request.Path ?? "");
            string method = request == null ? "" : (request.Method ?? "GET");
            try
            {
                bool isReadOnly;
                switch (path)
                {
                    case "/fiscal/status":
                    case "/fiscal/summary":
                    case "/fiscal/tax-rates":
                    case "/fiscal/district":
                    case "/fiscal/service-budgets":
                    case "/fiscal/history":
                        isReadOnly = true;
                        break;
                    case "/fiscal/district-tax/set":
                    case "/fiscal/district-tax/clear":
                    case "/fiscal/district-tax/restore":
                    case "/fiscal/district-service-budget/set":
                    case "/fiscal/district-service-budget/restore":
                        isReadOnly = false;
                        break;
                    default:
                        return FiscalError(404, "UNKNOWN_FISCAL_ENDPOINT",
                            "unknown fiscal endpoint '" + path + "'; see /fiscal/status");
                }

                if (!isReadOnly && !string.Equals(method, "POST", StringComparison.OrdinalIgnoreCase))
                {
                    return FiscalError(405, "POST_REQUIRED", path + " changes Fiscal Overhaul state and requires POST");
                }
                if (isReadOnly && !string.Equals(method, "GET", StringComparison.OrdinalIgnoreCase)
                    && !string.Equals(method, "POST", StringComparison.OrdinalIgnoreCase))
                {
                    return FiscalError(405, "GET_REQUIRED", path + " is read-only; use GET");
                }

                switch (path)
                {
                    case "/fiscal/status": return FiscalRouteStatus();
                    case "/fiscal/summary": return FiscalRouteSummary();
                    case "/fiscal/tax-rates": return FiscalRouteTaxRates(FiscalReadParams(request));
                    case "/fiscal/district": return FiscalRouteDistrict(FiscalReadParams(request), false);
                    case "/fiscal/service-budgets": return FiscalRouteServiceBudgets();
                    case "/fiscal/history": return FiscalRouteHistory(FiscalReadParams(request));
                    case "/fiscal/district-tax/set": return FiscalRouteDistrictTaxSet(FiscalReadParams(request));
                    case "/fiscal/district-tax/clear": return FiscalRouteDistrictTaxClear(FiscalReadParams(request));
                    case "/fiscal/district-tax/restore": return FiscalRouteDistrictTaxRestore(FiscalReadParams(request));
                    case "/fiscal/district-service-budget/set": return FiscalRouteServiceBudgetSet(FiscalReadParams(request));
                    case "/fiscal/district-service-budget/restore": return FiscalRouteServiceBudgetRestore(FiscalReadParams(request));
                    default:
                        return FiscalError(404, "UNKNOWN_FISCAL_ENDPOINT", "unknown fiscal endpoint '" + path + "'");
                }
            }
            catch (FiscalModException ex)
            {
                return FiscalError(ex.Status, ex.Code, ex.Message);
            }
            catch (MissingMemberException ex)
            {
                return FiscalError(503, "MOD_INCOMPATIBLE",
                    "FiscalOverhaul is loaded but its API differs from the supported v1.3.3 surface: " + ex.Message);
            }
            catch (ArgumentException ex)
            {
                return FiscalError(400, "BAD_REQUEST", ex.Message);
            }
            catch (FormatException ex)
            {
                return FiscalError(400, "BAD_REQUEST", ex.Message);
            }
            catch (Exception ex)
            {
                Exception inner = ex is TargetInvocationException && ex.InnerException != null ? ex.InnerException : ex;
                return FiscalError(500, "FISCAL_ERROR", inner.GetType().Name + ": " + inner.Message);
            }
        }

        private static BridgeResponse FiscalError(int status, string code, string message)
        {
            return BridgeResponse.Json(new Dictionary<string, object>
            {
                { "ok", false },
                { "error", new Dictionary<string, object> { { "code", code }, { "message", message } } },
            }, status);
        }

        private static Dictionary<string, object> FiscalOk()
        {
            return new Dictionary<string, object> { { "ok", true } };
        }

        private static string FiscalModMessage(string code, string message)
        {
            return "[" + code + "] " + message;
        }

        // ------------------------------------------------------------------
        // Reflection plumbing (no static initialization touches the mod)
        // ------------------------------------------------------------------

        private static object FiscalUnwrap(Exception ex)
        {
            while (ex is TargetInvocationException && ex.InnerException != null) ex = ex.InnerException;
            return ex;
        }

        private static Assembly FiscalFindAssembly()
        {
            Assembly[] loaded = AppDomain.CurrentDomain.GetAssemblies();
            for (int i = 0; i < loaded.Length; i++)
            {
                Assembly asm = loaded[i];
                if (asm == null) continue;
                string name;
                try { name = asm.GetName().Name; }
                catch { continue; }
                if (string.Equals(name, FiscalAssemblySimpleName, StringComparison.OrdinalIgnoreCase))
                {
                    return asm;
                }
            }
            return null;
        }

        private static string FiscalAssemblyVersion(Assembly asm)
        {
            if (asm == null) return null;
            try
            {
                AssemblyInformationalVersionAttribute info = asm.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
                if (info != null && !string.IsNullOrEmpty(info.InformationalVersion)) return info.InformationalVersion;
            }
            catch { }
            try
            {
                System.Version v = asm.GetName().Version;
                return v != null ? v.ToString() : null;
            }
            catch { return null; }
        }

        private static ComponentSystemBase FiscalFindSystem(World world, string fullName)
        {
            if (world == null || string.IsNullOrEmpty(fullName)) return null;
            foreach (ComponentSystemBase s in world.Systems)
            {
                if (s != null && string.Equals(s.GetType().FullName, fullName, StringComparison.Ordinal))
                {
                    return s;
                }
            }
            return null;
        }

        private FiscalEnv FiscalLoadEnv(bool requireCoreSystems)
        {
            Assembly asm = FiscalFindAssembly();
            if (asm == null)
            {
                throw new FiscalModException("MOD_NOT_LOADED", 503,
                    "FiscalOverhaul assembly is not loaded in this process (mod not installed, disabled, or still loading)");
            }

            var env = new FiscalEnv { Asm = asm };
            env.TaxRatesType = asm.GetType("FiscalOverhaul.TaxRatesSystem", false);
            env.TaxEngineType = asm.GetType("FiscalOverhaul.TaxEngineSystem", false);
            env.DistrictBudgetType = asm.GetType("FiscalOverhaul.DistrictBudgetSystem", false);
            env.ServiceUpkeepType = asm.GetType("FiscalOverhaul.ServiceUpkeepSystem", false);
            env.DistrictServiceBudgetType = asm.GetType("FiscalOverhaul.DistrictServiceBudgetSystem", false);
            env.DensityStateType = asm.GetType("FiscalOverhaul.DensityTaxState", false);
            env.TaxRateModelType = asm.GetType("FiscalOverhaul.Logic.TaxRateModel", false);
            env.TaxResolverType = asm.GetType("FiscalOverhaul.TaxRateResolver", false);
            env.TaxRateTableType = asm.GetType("FiscalOverhaul.Logic.TaxRateTable", false);
            env.TaxLimitsType = asm.GetType("FiscalOverhaul.Logic.TaxLimits", false);
            env.TaxTypeEnum = asm.GetType("FiscalOverhaul.Logic.TaxType", false);
            env.TaxZoneEnum = asm.GetType("FiscalOverhaul.Logic.TaxZone", false);
            env.DensityEnum = asm.GetType("FiscalOverhaul.Logic.Density", false);
            env.BudgetHistoryMathType = asm.GetType("FiscalOverhaul.Logic.BudgetHistoryMath", false);
            env.ServiceUpkeepSplitType = asm.GetType("FiscalOverhaul.Logic.ServiceUpkeepSplit", false);

            if (env.TaxRatesType == null || env.TaxEngineType == null || env.DensityStateType == null
                || env.TaxRateModelType == null || env.TaxResolverType == null || env.TaxRateTableType == null
                || env.TaxLimitsType == null || env.TaxTypeEnum == null || env.TaxZoneEnum == null || env.DensityEnum == null)
            {
                throw new FiscalModException("MOD_INCOMPATIBLE", 503,
                    "FiscalOverhaul is loaded but the expected public types were not found (not v1.3.3?)");
            }

            env.TaxRates = FiscalFindSystem(World, env.TaxRatesType.FullName);
            env.TaxEngine = FiscalFindSystem(World, env.TaxEngineType.FullName);
            env.DistrictBudget = env.DistrictBudgetType != null ? FiscalFindSystem(World, env.DistrictBudgetType.FullName) : null;
            env.ServiceUpkeep = env.ServiceUpkeepType != null ? FiscalFindSystem(World, env.ServiceUpkeepType.FullName) : null;
            env.DistrictServiceBudget = env.DistrictServiceBudgetType != null ? FiscalFindSystem(World, env.DistrictServiceBudgetType.FullName) : null;

            if (requireCoreSystems && (env.TaxRates == null || env.TaxEngine == null))
            {
                throw new FiscalModException("MOD_NOT_READY", 409,
                    "FiscalOverhaul is loaded but its tax systems are not registered in the active world yet (save still loading?)");
            }
            return env;
        }

        private bool FiscalRequireCity(out BridgeResponse error)
        {
            error = null;
            Game.SceneFlow.GameManager manager = Game.SceneFlow.GameManager.instance;
            if (manager == null || manager.gameMode != Game.GameMode.Game)
            {
                error = FiscalError(409, "NO_CITY", "no city loaded (in main menu or editor); load a save first");
                return false;
            }
            Entity city = World.GetOrCreateSystemManaged<CitySystem>().City;
            if (city == Entity.Null)
            {
                error = FiscalError(409, "NO_CITY", "city entity not initialized yet, try again shortly");
                return false;
            }
            return true;
        }

        private static MethodInfo FiscalFindMethod(Type type, string name, bool isStatic, object[] args)
        {
            MethodInfo best = null;
            int bestScore = int.MinValue;
            int argCount = args == null ? 0 : args.Length;
            BindingFlags flags = BindingFlags.Public | (isStatic ? BindingFlags.Static : BindingFlags.Instance);
            foreach (MethodInfo method in type.GetMethods(flags))
            {
                if (!string.Equals(method.Name, name, StringComparison.Ordinal)) continue;
                ParameterInfo[] ps = method.GetParameters();
                if (ps.Length != argCount) continue;
                bool ok = true;
                int score = 0;
                for (int i = 0; i < ps.Length; i++)
                {
                    Type pt = ps[i].ParameterType;
                    object arg = args[i];
                    if (pt.IsByRef)
                    {
                        if (arg != null) { ok = false; break; }
                        score += 1;
                        continue;
                    }
                    if (arg == null)
                    {
                        if (pt.IsValueType && Nullable.GetUnderlyingType(pt) == null) { ok = false; break; }
                        score += 1;
                        continue;
                    }
                    if (pt == arg.GetType()) score += 3;
                    else if (pt.IsInstanceOfType(arg)) score += 2;
                    else { ok = false; break; }
                }
                if (ok && score > bestScore)
                {
                    best = method;
                    bestScore = score;
                }
            }
            if (best == null)
            {
                throw new MissingMethodException(type.FullName, name + "(" + argCount + " args)");
            }
            return best;
        }

        private static object FiscalInvoke(MethodInfo method, object target, object[] args)
        {
            try
            {
                return method.Invoke(target, args);
            }
            catch (TargetInvocationException ex)
            {
                if (ex.InnerException != null) throw ex.InnerException;
                throw;
            }
        }

        private static object FiscalCall(object target, string name, params object[] args)
        {
            if (target == null) throw new InvalidOperationException("Fiscal call '" + name + "' on null target");
            return FiscalInvoke(FiscalFindMethod(target.GetType(), name, false, args), target, args);
        }

        private static object FiscalCallStatic(Type type, string name, params object[] args)
        {
            if (type == null) throw new MissingMemberException("FiscalOverhaul", name);
            return FiscalInvoke(FiscalFindMethod(type, name, true, args), null, args);
        }

        private static object FiscalGetProp(object target, string name)
        {
            if (target == null) throw new MissingMemberException("FiscalOverhaul", name);
            PropertyInfo p = target.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            if (p == null) throw new MissingMemberException(target.GetType().FullName, name);
            try { return p.GetValue(target); }
            catch (TargetInvocationException ex) { throw ex.InnerException ?? ex; }
        }

        private static object FiscalStaticProp(Type type, string name)
        {
            if (type == null) throw new MissingMemberException("FiscalOverhaul", name);
            PropertyInfo p = type.GetProperty(name, BindingFlags.Public | BindingFlags.Static);
            if (p == null) throw new MissingMemberException(type.FullName, name);
            try { return p.GetValue(null); }
            catch (TargetInvocationException ex) { throw ex.InnerException ?? ex; }
        }

        private static object FiscalGetField(object target, string name)
        {
            if (target == null) throw new MissingMemberException("FiscalOverhaul", name);
            FieldInfo f = target.GetType().GetField(name, BindingFlags.Public | BindingFlags.Instance);
            if (f == null) throw new MissingMemberException(target.GetType().FullName, name);
            return f.GetValue(target);
        }

        private static int FiscalToInt(object value)
        {
            if (value == null) return 0;
            return Convert.ToInt32(value, CultureInfo.InvariantCulture);
        }

        private static long FiscalToLong(object value)
        {
            if (value == null) return 0L;
            return Convert.ToInt64(value, CultureInfo.InvariantCulture);
        }

        private static bool FiscalToBool(object value)
        {
            if (value == null) return false;
            return Convert.ToBoolean(value, CultureInfo.InvariantCulture);
        }

        private static string FiscalToStr(object value)
        {
            if (value == null) return null;
            return Convert.ToString(value, CultureInfo.InvariantCulture);
        }

        // ------------------------------------------------------------------
        // Request parameter helpers (query string + JSON / form body)
        // ------------------------------------------------------------------

        private static Dictionary<string, string> FiscalReadParams(BridgeRequest request)
        {
            var p = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (request.Query != null)
            {
                foreach (KeyValuePair<string, string> kv in request.Query) p[kv.Key] = kv.Value;
            }
            string body = request.Body;
            if (string.IsNullOrWhiteSpace(body)) return p;
            body = body.Trim();
            if (body.StartsWith("{", StringComparison.Ordinal))
            {
                JObject jo;
                try { jo = JObject.Parse(body); }
                catch (Exception ex) { throw new ArgumentException("request body is not a valid JSON object: " + ex.Message); }
                foreach (JProperty prop in jo.Properties())
                {
                    if (request.Query != null && request.Query.ContainsKey(prop.Name)) continue; // query wins
                    JToken v = prop.Value;
                    if (v == null || v.Type == JTokenType.Null || v.Type == JTokenType.Object || v.Type == JTokenType.Array) continue;
                    string s = v.Type == JTokenType.Boolean
                        ? (((bool)v) ? "true" : "false")
                        : v.ToString();
                    p[prop.Name] = s;
                }
            }
            else if (body.IndexOf('=') >= 0)
            {
                foreach (string pair in body.Split('&'))
                {
                    if (pair.Length == 0) continue;
                    int eq = pair.IndexOf('=');
                    string key = eq < 0 ? pair : pair.Substring(0, eq);
                    string val = eq < 0 ? "" : pair.Substring(eq + 1);
                    key = Uri.UnescapeDataString(key.Replace('+', ' '));
                    val = Uri.UnescapeDataString(val.Replace('+', ' '));
                    if (request.Query != null && request.Query.ContainsKey(key)) continue; // query wins
                    p[key] = val;
                }
            }
            return p;
        }

        private static string FiscalParam(Dictionary<string, string> p, string key)
        {
            string value;
            return p.TryGetValue(key, out value) ? value : null;
        }

        private static bool FiscalTryInt(Dictionary<string, string> p, string key, out int value)
        {
            value = 0;
            string raw = FiscalParam(p, key);
            if (raw == null) return false;
            return int.TryParse(raw.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
        }

        private static int FiscalIntParam(Dictionary<string, string> p, string key, int? defaultValue)
        {
            string raw = FiscalParam(p, key);
            if (raw == null)
            {
                if (defaultValue.HasValue) return defaultValue.Value;
                throw new ArgumentException("missing required integer parameter '" + key + "'");
            }
            int value;
            if (!int.TryParse(raw.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out value))
            {
                throw new ArgumentException("parameter '" + key + "' must be an integer (got '" + raw + "')");
            }
            return value;
        }

        private static bool FiscalBoolParam(Dictionary<string, string> p, string key, bool defaultValue)
        {
            string raw = FiscalParam(p, key);
            if (raw == null) return defaultValue;
            switch (raw.Trim().ToLowerInvariant())
            {
                case "true": case "1": case "yes": case "on": return true;
                case "false": case "0": case "no": case "off": return false;
                default:
                    throw new ArgumentException("parameter '" + key + "' must be true|false (got '" + raw + "')");
            }
        }

        // ------------------------------------------------------------------
        // District / area resolution
        // ------------------------------------------------------------------

        private static bool FiscalTryParseEntityRef(string raw, out Entity entity)
        {
            entity = Entity.Null;
            if (string.IsNullOrEmpty(raw)) return false;
            string[] parts = raw.Trim().Split(':');
            if (parts.Length != 2) return false;
            int index, version;
            if (!int.TryParse(parts[0], NumberStyles.Integer, CultureInfo.InvariantCulture, out index)
                || !int.TryParse(parts[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out version))
            {
                return false;
            }
            entity = new Entity { Index = index, Version = version };
            return true;
        }

        private static string FiscalEntityKey(Entity entity)
        {
            return entity.Index.ToString(CultureInfo.InvariantCulture) + ":" + entity.Version.ToString(CultureInfo.InvariantCulture);
        }

        private List<FiscalDistrictRef> FiscalEnumerateDistricts()
        {
            var list = new List<FiscalDistrictRef>();
            EntityQuery query = EntityManager.CreateEntityQuery(
                ComponentType.ReadOnly<District>(),
                ComponentType.Exclude<Deleted>(),
                ComponentType.Exclude<Game.Tools.Temp>());
            try
            {
                Game.UI.NameSystem names = null;
                try { names = World.GetOrCreateSystemManaged<Game.UI.NameSystem>(); }
                catch { }
                using (NativeArray<Entity> entities = query.ToEntityArray(Allocator.Temp))
                {
                    foreach (Entity e in entities)
                    {
                        string label = null;
                        if (names != null) label = LabelOf(names, e);
                        list.Add(new FiscalDistrictRef
                        {
                            Entity = e,
                            Index = e.Index,
                            Version = e.Version,
                            Key = FiscalEntityKey(e),
                            Name = label,
                        });
                    }
                }
            }
            finally
            {
                query.Dispose();
            }
            list.Sort((a, b) =>
            {
                int c = string.CompareOrdinal(a.Name ?? "", b.Name ?? "");
                return c != 0 ? c : a.Key.CompareTo(b.Key);
            });
            return list;
        }

        private bool FiscalIsLiveDistrict(Entity entity)
        {
            return entity != Entity.Null
                && EntityManager.Exists(entity)
                && EntityManager.HasComponent<District>(entity)
                && !EntityManager.HasComponent<Deleted>(entity)
                && !EntityManager.HasComponent<Game.Tools.Temp>(entity);
        }

        /// <summary>
        /// Resolves ?district= as an entity ref "index:version", the literal
        /// "outside", or a rendered district name (exact, case-insensitive;
        /// ambiguous names are rejected with the candidate keys).
        /// </summary>
        private FiscalAreaRef FiscalResolveArea(Dictionary<string, string> p)
        {
            string raw = FiscalParam(p, "district");
            if (string.IsNullOrWhiteSpace(raw))
            {
                throw new ArgumentException("provide ?district=<name|index:version|outside> (see GET /fiscal/summary for district keys)");
            }
            raw = raw.Trim();
            if (raw.Equals("outside", StringComparison.OrdinalIgnoreCase))
            {
                return new FiscalAreaRef { Entity = Entity.Null, Area = -1, AreaVersion = 0, IsOutside = true, Key = "outside", Index = -1, Name = "outside" };
            }

            Entity entity;
            if (FiscalTryParseEntityRef(raw, out entity))
            {
                if (!FiscalIsLiveDistrict(entity))
                {
                    throw new FiscalModException("DISTRICT_NOT_FOUND", 404,
                        "entity '" + raw + "' is not an existing district (see GET /fiscal/summary)");
                }
                string label = null;
                try { label = LabelOf(World.GetOrCreateSystemManaged<Game.UI.NameSystem>(), entity); }
                catch { }
                return new FiscalAreaRef { Entity = entity, Area = entity.Index, AreaVersion = entity.Version, IsOutside = false, Key = FiscalEntityKey(entity), Index = entity.Index, Name = label };
            }

            List<FiscalDistrictRef> matches = FiscalEnumerateDistricts().FindAll(d =>
                d.Name != null && string.Equals(d.Name.Trim(), raw, StringComparison.OrdinalIgnoreCase));
            if (matches.Count == 0)
            {
                throw new FiscalModException("DISTRICT_NOT_FOUND", 404,
                    "no district named '" + raw + "'; use GET /fiscal/summary to list districts with their index:version keys");
            }
            if (matches.Count > 1)
            {
                string keys = "";
                for (int i = 0; i < matches.Count; i++) keys += (i > 0 ? "," : "") + matches[i].Key;
                throw new FiscalModException("DISTRICT_NAME_AMBIGUOUS", 409,
                    "district name '" + raw + "' matches multiple districts (" + keys + "); pass ?district=index:version instead");
            }
            FiscalDistrictRef d = matches[0];
            return new FiscalAreaRef { Entity = d.Entity, Area = d.Index, AreaVersion = d.Version, IsOutside = false, Key = d.Key, Index = d.Index, Name = d.Name };
        }

        // ------------------------------------------------------------------
        // Mod data readers
        // ------------------------------------------------------------------

        private object FiscalEngineTable(FiscalEnv env)
        {
            object wrapper = FiscalStaticProp(env.DensityStateType, "Table");
            return FiscalGetProp(wrapper, "Rates");
        }

        private FiscalRateSnapshot FiscalReadRates(FiscalEnv env, TaxSystem tax)
        {
            var snap = new FiscalRateSnapshot();
            snap.CityRates = (int[])FiscalCallStatic(env.TaxResolverType, "CityRates", new object[] { tax });
            if (snap.CityRates == null || snap.CityRates.Length < 92)
            {
                throw new FiscalModException("MOD_INCOMPATIBLE", 503, "FiscalOverhaul TaxRateResolver.CityRates returned fewer than 92 rates");
            }
            snap.LimitsObject = FiscalCallStatic(env.TaxResolverType, "LimitsFrom", new object[] { tax.GetTaxParameterData() });
            snap.ZoneMin = (int[])FiscalGetField(snap.LimitsObject, "ZoneMin");
            snap.ZoneMax = (int[])FiscalGetField(snap.LimitsObject, "ZoneMax");
            snap.JobLevelMin = FiscalToInt(FiscalGetField(snap.LimitsObject, "JobLevelMin"));
            snap.JobLevelMax = FiscalToInt(FiscalGetField(snap.LimitsObject, "JobLevelMax"));
            snap.ResourceMin = FiscalToInt(FiscalGetField(snap.LimitsObject, "ResourceMin"));
            snap.ResourceMax = FiscalToInt(FiscalGetField(snap.LimitsObject, "ResourceMax"));
            snap.DensityEnabled = FiscalToBool(FiscalStaticProp(env.DensityStateType, "Enabled"));
            snap.DensityCharged = FiscalToBool(FiscalStaticProp(env.DensityStateType, "IsCharged"));
            snap.TableObject = FiscalEngineTable(env);

            try
            {
                object storeTable = env.TaxRates != null ? FiscalGetProp(env.TaxRates, "Rates") : null;
                snap.SameTableAsTaxRatesStore = storeTable != null && object.ReferenceEquals(storeTable, snap.TableObject);
            }
            catch { snap.SameTableAsTaxRatesStore = false; }

            IEnumerable entries = (IEnumerable)FiscalCall(snap.TableObject, "Entries", new object[0]);
            foreach (object entry in entries)
            {
                Type et = entry.GetType();
                FieldInfo ft = et.GetField("Type", BindingFlags.Public | BindingFlags.Instance);
                FieldInfo fz = et.GetField("Zone", BindingFlags.Public | BindingFlags.Instance);
                FieldInfo fk = et.GetField("Key", BindingFlags.Public | BindingFlags.Instance);
                FieldInfo fa = et.GetField("Area", BindingFlags.Public | BindingFlags.Instance);
                FieldInfo fv = et.GetField("AreaVersion", BindingFlags.Public | BindingFlags.Instance);
                FieldInfo fval = et.GetField("Value", BindingFlags.Public | BindingFlags.Instance);
                if (ft == null || fz == null || fk == null || fa == null || fv == null || fval == null)
                {
                    throw new MissingMemberException(et.FullName, "TaxRateEntry fields");
                }
                snap.Rows.Add(new FiscalRateRow
                {
                    Type = FiscalToInt(ft.GetValue(entry)),
                    Zone = FiscalToInt(fz.GetValue(entry)),
                    Key = FiscalToInt(fk.GetValue(entry)),
                    Area = FiscalToInt(fa.GetValue(entry)),
                    AreaVersion = FiscalToInt(fv.GetValue(entry)),
                    Value = FiscalToInt(fval.GetValue(entry)),
                });
            }
            return snap;
        }

        private static string FiscalAreaKind(FiscalRateRow r)
        {
            if (r.Area == 0 && r.AreaVersion == 0) return "city";
            if (r.Area == -1 && r.AreaVersion == 0) return "outside";
            return "district";
        }

        private static string FiscalAreaKey(int area, int areaVersion)
        {
            if (area == 0 && areaVersion == 0) return "city";
            if (area == -1 && areaVersion == 0) return "outside";
            return area.ToString(CultureInfo.InvariantCulture) + ":" + areaVersion.ToString(CultureInfo.InvariantCulture);
        }

        private static string FiscalZoneName(int zone)
        {
            return zone >= 0 && zone < 4 ? FiscalZoneNames[zone] : zone.ToString(CultureInfo.InvariantCulture);
        }

        private static string FiscalTypeName(int type)
        {
            return type >= 0 && type < FiscalTaxTypeNames.Length ? FiscalTaxTypeNames[type] : type.ToString(CultureInfo.InvariantCulture);
        }

        private static string FiscalKeyName(int type, int key)
        {
            if (type == 0 && key >= 0 && key < 3) return FiscalDensityNames[key];
            return null;
        }

        private static Dictionary<string, object> FiscalRowJson(FiscalRateRow r)
        {
            string kind = FiscalAreaKind(r);
            var d = new Dictionary<string, object>
            {
                { "type", FiscalTypeName(r.Type) },
                { "zone", FiscalZoneName(r.Zone) },
                { "zoneIndex", r.Zone },
                { "key", r.Key },
                { "areaKey", FiscalAreaKey(r.Area, r.AreaVersion) },
                { "areaIndex", r.Area },
                { "areaVersion", r.AreaVersion },
                { "areaKind", kind },
                { "value", r.Value },
            };
            string keyName = FiscalKeyName(r.Type, r.Key);
            if (keyName != null) d["keyName"] = keyName;
            return d;
        }

        private static bool FiscalDensitySupported(int zone, int density)
        {
            if (zone == 0) return true;
            if (zone == 1 || zone == 3) return density != 1;
            if (zone == 2) return density == 0;
            return false;
        }

        private static Dictionary<string, object> FiscalLimitsJson(FiscalRateSnapshot snap)
        {
            return new Dictionary<string, object>
            {
                { "zoneMin", new Dictionary<string, object> { { "Residential", snap.ZoneMin[0] }, { "Commercial", snap.ZoneMin[1] }, { "Industrial", snap.ZoneMin[2] }, { "Office", snap.ZoneMin[3] } } },
                { "zoneMax", new Dictionary<string, object> { { "Residential", snap.ZoneMax[0] }, { "Commercial", snap.ZoneMax[1] }, { "Industrial", snap.ZoneMax[2] }, { "Office", snap.ZoneMax[3] } } },
                { "jobLevelMin", snap.JobLevelMin },
                { "jobLevelMax", snap.JobLevelMax },
                { "resourceMin", snap.ResourceMin },
                { "resourceMax", snap.ResourceMax },
                { "densityMin", -5 },
                { "densityMax", 10 },
            };
        }

        private static Dictionary<string, object> FiscalCityTaxesJson(FiscalRateSnapshot snap, TaxSystem tax)
        {
            var zoneRates = new Dictionary<string, object>();
            for (int z = 0; z < 4; z++) zoneRates[FiscalZoneNames[z]] = snap.CityZoneRate(z);

            var densityOffsets = new List<object>();
            for (int z = 0; z < 4; z++)
            {
                for (int d = 0; d < 3; d++)
                {
                    densityOffsets.Add(new Dictionary<string, object>
                    {
                        { "zone", FiscalZoneNames[z] },
                        { "density", FiscalDensityNames[d] },
                        { "key", d },
                        { "offset", snap.CityDensityRaw(z, d) },
                        { "supported", FiscalDensitySupported(z, d) },
                        { "charged", snap.DensityCharged && FiscalDensitySupported(z, d) },
                    });
                }
            }

            var reported = new Dictionary<string, object>();
            try
            {
                TaxAreaType[] areas = { TaxAreaType.Residential, TaxAreaType.Commercial, TaxAreaType.Industrial, TaxAreaType.Office };
                for (int i = 0; i < areas.Length; i++)
                {
                    reported[areas[i].ToString()] = tax.GetTaxRate(areas[i]);
                }
            }
            catch { }

            var d2 = new Dictionary<string, object>
            {
                { "cityBaseRate", snap.CityRates[0] },
                { "cityZoneRates", zoneRates },
                { "vanillaReportedTaxRates", reported },
                { "limits", FiscalLimitsJson(snap) },
                { "densityTax", new Dictionary<string, object>
                    {
                        { "enabled", snap.DensityEnabled },
                        { "charged", snap.DensityCharged },
                        { "cityOffsets", densityOffsets },
                    }
                },
            };
            return d2;
        }

        private static Dictionary<string, object> FiscalEngineJson(FiscalEnv env)
        {
            var d = new Dictionary<string, object>();
            if (env.TaxEngine == null)
            {
                d["available"] = false;
                return d;
            }
            d["available"] = true;
            d["mode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
            d["warning"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Warning"));
            long signature = 0;
            try { signature = FiscalToLong(FiscalGetProp(env.TaxEngine, "RateSignatureNow")); }
            catch { }
            d["rateSignatureNow"] = signature;

            try
            {
                object ledger = FiscalGetProp(env.TaxEngine, "Ledger");
                bool empty = FiscalToBool(FiscalGetProp(ledger, "IsEmpty"));
                bool settled = FiscalToBool(FiscalCall(ledger, "Settled", new object[] { signature }));
                var monthly = new Dictionary<string, object>();
                for (int z = 0; z < 4; z++)
                {
                    object zoneEnum = Enum.ToObject(env.TaxZoneEnum, z);
                    object[] args = { zoneEnum, null, null, null };
                    FiscalCall(ledger, "Monthly", args);
                    long vanilla = FiscalToLong(FiscalCall(ledger, "VanillaMonthly", new object[] { zoneEnum }));
                    monthly[FiscalZoneNames[z]] = new Dictionary<string, object>
                    {
                        { "districtRevenueDelta", FiscalToLong(args[1]) },
                        { "densitySurcharge", FiscalToLong(args[2]) },
                        { "densitySubsidy", FiscalToLong(args[3]) },
                        { "vanillaIncome", vanilla },
                    };
                }
                var cells = new List<object>();
                for (int cell = 0; cell < 12; cell++)
                {
                    object[] cargs = { cell, null, null };
                    FiscalCall(ledger, "CellMonthly", cargs);
                    int zone = cell / 3;
                    int density = cell % 3;
                    cells.Add(new Dictionary<string, object>
                    {
                        { "cell", cell },
                        { "zone", FiscalZoneName(zone) },
                        { "density", FiscalDensityNames[density] },
                        { "supported", FiscalDensitySupported(zone, density) },
                        { "taxableIncomeBooked", FiscalToLong(cargs[1]) },
                        { "densityTaxBooked", FiscalToLong(cargs[2]) },
                    });
                }
                d["ledger"] = new Dictionary<string, object>
                {
                    { "isEmpty", empty },
                    { "settled", settled },
                    { "note", "monthly rolling figures booked by TaxBookingSystem into CityServiceBudgetSystem; settled=false means the 16-frame window mixes old and new rates" },
                    { "monthly", monthly },
                    { "densityCells", cells },
                };
            }
            catch (Exception ex)
            {
                d["ledgerError"] = ex.GetType().Name + ": " + ex.Message;
            }
            return d;
        }

        private Dictionary<string, object> FiscalBudgetJson()
        {
            CityServiceBudgetSystem budget = World.GetOrCreateSystemManaged<CityServiceBudgetSystem>();
            var income = new Dictionary<string, object>();
            for (int i = 0; i < (int)IncomeSource.Count; i++)
            {
                income[((IncomeSource)i).ToString()] = budget.GetIncome((IncomeSource)i);
            }
            var expenses = new Dictionary<string, object>();
            for (int i = 0; i < (int)ExpenseSource.Count; i++)
            {
                expenses[((ExpenseSource)i).ToString()] = budget.GetExpense((ExpenseSource)i);
            }
            return new Dictionary<string, object>
            {
                { "note", "live CityServiceBudgetSystem figures (positive = income / cost). In Engine mode TaxBookingSystem books Fiscal's monthly ledger into these rows." },
                { "totalIncome", budget.GetTotalIncome() },
                { "totalExpenses", budget.GetTotalExpenses() },
                { "totalTaxIncome", budget.GetTotalTaxIncome() },
                { "balance", budget.GetBalance() },
                { "income", income },
                { "expenses", expenses },
            };
        }

        private Dictionary<string, object> FiscalServiceUpkeepSection(FiscalEnv env)
        {
            var d = new Dictionary<string, object>();
            if (env.ServiceUpkeep == null)
            {
                d["available"] = false;
                return d;
            }
            d["available"] = true;
            object columns = FiscalGetProp(env.ServiceUpkeep, "Columns");
            IEnumerable namesRaw = (IEnumerable)FiscalGetProp(columns, "Names");
            var names = new List<string>();
            foreach (object n in namesRaw) names.Add(FiscalToStr(n));
            d["columns"] = names;

            float[] liveWeights = (float[])FiscalCall(env.ServiceUpkeep, "LiveWeights", new object[0]);
            var liveList = new List<double>();
            var weightByName = new Dictionary<string, object>();
            for (int i = 0; i < liveWeights.Length; i++)
            {
                liveList.Add(liveWeights[i]);
                if (i < names.Count) weightByName[names[i]] = liveWeights[i];
            }
            d["liveWeights"] = liveList;
            d["liveWeightsByName"] = weightByName;

            object history = FiscalGetProp(env.ServiceUpkeep, "History");
            int count = FiscalToInt(FiscalGetProp(history, "Count"));
            d["historySampleCount"] = count;
            if (count > 0)
            {
                d["lastHistoryTag"] = FiscalToInt(FiscalCall(history, "TagAt", new object[] { count - 1 }));
                float[] last = (float[])FiscalCall(history, "At", new object[] { count - 1 });
                var lastList = new List<double>();
                for (int i = 0; i < last.Length; i++) lastList.Add(last[i]);
                d["lastHistoryWeights"] = lastList;
            }

            try
            {
                List<int> order = (List<int>)FiscalCall(env.ServiceUpkeep, "ColumnOrder", new object[0]);
                d["columnOrder"] = order;
            }
            catch { }

            // Estimated current monthly service upkeep split, using Fiscal's own
            // ServiceUpkeepSplit.Split(total, weights) on the live weights.
            try
            {
                CityServiceBudgetSystem budget = World.GetOrCreateSystemManaged<CityServiceBudgetSystem>();
                int totalUpkeep = Math.Abs(budget.GetExpense(ExpenseSource.ServiceUpkeep));
                long[] split = (long[])FiscalCallStatic(env.ServiceUpkeepSplitType, "Split", new object[] { (long)totalUpkeep, liveList });
                var byName = new Dictionary<string, object>();
                var rows = new List<object>();
                for (int i = 0; i < names.Count && i < split.Length; i++)
                {
                    byName[names[i]] = split[i];
                    rows.Add(new Dictionary<string, object> { { "name", names[i] }, { "estimatedMonthlyUpkeep", split[i] }, { "weight", i < liveWeights.Length ? liveWeights[i] : 0f } });
                }
                d["cityServiceUpkeepExpense"] = totalUpkeep;
                d["estimatedMonthlyUpkeepByName"] = byName;
                d["estimatedMonthlyUpkeep"] = rows;
                d["estimateNote"] = "estimate: |CityServiceBudgetSystem.GetExpense(ServiceUpkeep)| apportioned by FiscalOverhaul ServiceUpkeepSplit.Split with live service weights";
            }
            catch (Exception ex)
            {
                d["estimateError"] = ex.GetType().Name + ": " + ex.Message;
            }
            return d;
        }

        private Dictionary<string, object> FiscalDistrictServiceBudgetsSection(FiscalEnv env)
        {
            var d = new Dictionary<string, object>();
            if (env.DistrictServiceBudget == null)
            {
                d["available"] = false;
                return d;
            }
            d["available"] = true;
            d["applies"] = FiscalToBool(FiscalGetProp(env.DistrictServiceBudget, "Applies"));
            object table = FiscalGetProp(env.DistrictServiceBudget, "Table");
            IEnumerable entries = (IEnumerable)FiscalCall(table, "ToEntries", new object[0]);
            var list = new List<object>();
            foreach (object entry in entries)
            {
                Type et = entry.GetType();
                string service = FiscalToStr(FiscalGetField(entry, "Service"));
                bool isOutside = FiscalToBool(FiscalGetField(entry, "IsOutside"));
                Entity dist = (Entity)FiscalGetField(entry, "District");
                int budget = FiscalToInt(FiscalGetField(entry, "Budget"));
                list.Add(new Dictionary<string, object>
                {
                    { "service", service },
                    { "district", isOutside ? "outside" : FiscalEntityKey(dist) },
                    { "isOutside", isOutside },
                    { "budgetPercent", budget },
                });
            }
            d["overrideCount"] = list.Count;
            d["entries"] = list;
            d["note"] = "budgetPercent 50-150; entries are only overrides, otherwise the city service budget applies (GET /city/service-budgets)";
            return d;
        }

        private bool FiscalTryDistrictHistory(FiscalEnv env, Entity district, out object history)
        {
            history = null;
            if (env.DistrictBudget == null) return false;
            object[] args = { district, null };
            bool ok = FiscalToBool(FiscalCall(env.DistrictBudget, "TryGetHistory", args));
            if (!ok) return false;
            history = args[1];
            return history != null;
        }

        private bool FiscalTryDistrictWeights(FiscalEnv env, Entity district, out object weights)
        {
            weights = null;
            if (env.DistrictBudget == null) return false;
            object[] args = { district, null };
            bool ok = FiscalToBool(FiscalCall(env.DistrictBudget, "TryGetServiceWeights", args));
            if (!ok) return false;
            weights = args[1];
            return weights != null;
        }

        private List<string> FiscalServiceColumnNames(FiscalEnv env, out object columnsObj)
        {
            columnsObj = null;
            var names = new List<string>();
            if (env.DistrictBudget == null) return names;
            columnsObj = FiscalGetProp(env.DistrictBudget, "ServiceColumns");
            IEnumerable raw = (IEnumerable)FiscalGetProp(columnsObj, "Names");
            foreach (object n in raw) names.Add(FiscalToStr(n));
            return names;
        }

        private Dictionary<string, object> FiscalDistrictDetail(FiscalEnv env, FiscalRateSnapshot snap, FiscalAreaRef area, bool nameResolutionDone)
        {
            var d = new Dictionary<string, object>
            {
                { "district", area.Key },
                { "name", area.Name },
                { "index", area.IsOutside ? -1 : area.Index },
                { "version", area.IsOutside ? 0 : area.AreaVersion },
                { "isOutside", area.IsOutside },
            };

            // Raw overrides living on this area.
            var overrides = new List<object>();
            foreach (FiscalRateRow r in snap.Rows)
            {
                if (FiscalAreaKind(r) == "city") continue;
                if (r.Area != area.Area || r.AreaVersion != area.AreaVersion) continue;
                overrides.Add(FiscalRowJson(r));
            }
            d["overrides"] = overrides;

            // Effective rates = inherited city rate + this area's overrides.
            var zoneRates = new Dictionary<string, object>();
            for (int z = 0; z < 4; z++)
            {
                zoneRates[FiscalZoneNames[z]] = new Dictionary<string, object>
                {
                    { "districtZoneRate", snap.DistrictZoneRate(area.Area, area.AreaVersion, z) },
                    { "cityZoneRate", snap.CityZoneRate(z) },
                    { "hasZoneOverride", snap.FindRow(2, z, 0, area.Area, area.AreaVersion) != null },
                };
            }
            d["zoneRates"] = zoneRates;

            var densityRates = new List<object>();
            for (int z = 0; z < 4; z++)
            {
                for (int den = 0; den < 3; den++)
                {
                    densityRates.Add(new Dictionary<string, object>
                    {
                        { "zone", FiscalZoneNames[z] },
                        { "density", FiscalDensityNames[den] },
                        { "key", den },
                        { "supported", FiscalDensitySupported(z, den) },
                        { "districtOffset", snap.DistrictDensityRate(area.Area, area.AreaVersion, z, den) },
                        { "cityOffset", snap.CityDensityRaw(z, den) },
                        { "hasDistrictOverride", snap.FindRow(0, z, den, area.Area, area.AreaVersion) != null },
                        { "charged", snap.DensityCharged && snap.DensityEnabled && FiscalDensitySupported(z, den) },
                    });
                }
            }
            d["densityRates"] = densityRates;

            var itemRates = new Dictionary<string, object>();
            for (int z = 0; z < 4; z++)
            {
                int count = z == 0 ? 5 : 41;
                var arr = new List<object>();
                for (int k = 0; k < count; k++)
                {
                    arr.Add(new Dictionary<string, object>
                    {
                        { "key", k },
                        { "districtItemRate", snap.DistrictItemRate(area.Area, area.AreaVersion, z, k) },
                        { "cityItemRate", snap.CityItemRate(z, k) },
                        { "hasDistrictOverride", snap.FindRow(3, z, k, area.Area, area.AreaVersion) != null },
                    });
                }
                itemRates[FiscalZoneNames[z]] = arr;
            }
            d["itemRates"] = itemRates;
            d["itemRatesNote"] = "key = job level 0..4 for Residential, resource index 0..40 (EconomyUtils.GetResourceIndex) for Commercial/Industrial/Office";

            // Fiscal's own per-district history (recorded every 8192 frames, max 1152 samples).
            if (!area.IsOutside)
            {
                try
                {
                    object history;
                    if (FiscalTryDistrictHistory(env, area.Entity, out history))
                    {
                        int count = FiscalToInt(FiscalGetProp(history, "Count"));
                        float[] live = null;
                        try { live = (float[])FiscalCall(env.DistrictBudget, "LiveValues", new object[] { area.Entity }); }
                        catch { }
                        var series = new List<object>();
                        for (int slot = 0; slot < 16; slot++)
                        {
                            double[] raw = (double[])FiscalCall(history, "Series", new object[] { slot });
                            var values = new List<object>();
                            for (int i = 0; i < raw.Length; i++) values.Add((long)Math.Round(raw[i]));
                            if (live != null && slot < live.Length) values.Add((long)Math.Round((double)live[slot]));
                            series.Add(new Dictionary<string, object>
                            {
                                { "slot", slot },
                                { "side", FiscalDistrictSlotLabels[slot][0] },
                                { "source", FiscalDistrictSlotLabels[slot][1] },
                                { "label", FiscalDistrictSlotLabels[slot][1] },
                                { "values", values },
                            });
                        }
                        d["history"] = new Dictionary<string, object>
                        {
                            { "available", true },
                            { "sampleCount", count },
                            { "seriesLength", count + (live != null ? 1 : 0) },
                            { "liveValuesAvailable", live != null },
                            { "note", "one sample per DistrictBudgetSystem update (8192 frames); the last value (when liveValuesAvailable) is the live reading. Values are rounded to integers like the mod's BudgetHistoryUISystem." },
                            { "series", series },
                        };

                        object weights;
                        if (FiscalTryDistrictWeights(env, area.Entity, out weights))
                        {
                            int wc = FiscalToInt(FiscalGetProp(weights, "Count"));
                            object colsObj;
                            List<string> colNames = FiscalServiceColumnNames(env, out colsObj);
                            var weightRows = new List<object>();
                            if (wc > 0)
                            {
                                float[] latest = (float[])FiscalCall(weights, "At", new object[] { wc - 1 });
                                for (int i = 0; i < latest.Length; i++)
                                {
                                    weightRows.Add(new Dictionary<string, object>
                                    {
                                        { "service", i < colNames.Count ? colNames[i] : ("column_" + i) },
                                        { "weight", latest[i] },
                                    });
                                }
                            }
                            d["serviceWeights"] = new Dictionary<string, object>
                            {
                                { "available", true },
                                { "sampleCount", wc },
                                { "columns", colNames },
                                { "latestWeights", weightRows },
                                { "note", "DistrictBudgetSystem weights used to apportion service upkeep to this district; weights are relative, not currency." },
                            };
                        }
                    }
                    else
                    {
                        d["history"] = new Dictionary<string, object>
                        {
                            { "available", false },
                            { "reason", "no samples recorded for this district yet (Fiscal samples every 8192 frames while budget chart + district budget are enabled, and the economy panel may need to have opened once)" },
                        };
                    }
                }
                catch (Exception ex)
                {
                    d["history"] = new Dictionary<string, object>
                    {
                        { "available", false },
                        { "error", ex.GetType().Name + ": " + ex.Message },
                    };
                }
            }
            else
            {
                d["history"] = new Dictionary<string, object> { { "available", false }, { "reason", "outside is not a stored DistrictHistory entry" } };
            }
            return d;
        }

        // ------------------------------------------------------------------
        // GET handlers
        // ------------------------------------------------------------------

        private BridgeResponse FiscalRouteStatus()
        {
            var result = FiscalOk();
            result["mod"] = FiscalAssemblySimpleName;
            Assembly asm = FiscalFindAssembly();
            if (asm == null)
            {
                result["ok"] = false;
                result["loaded"] = false;
                result["error"] = new Dictionary<string, object>
                {
                    { "code", "MOD_NOT_LOADED" },
                    { "message", "FiscalOverhaul assembly is not loaded in this process (mod not installed, disabled, or still loading)" },
                };
                result["hint"] = "other /fiscal/* endpoints return HTTP 503 with the same code until the mod is loaded";
                return BridgeResponse.Json(result);
            }

            result["loaded"] = true;
            result["assembly"] = new Dictionary<string, object>
            {
                { "name", FiscalToStr(asm.GetName().Name) },
                { "version", FiscalAssemblyVersion(asm) },
                { "location", string.IsNullOrEmpty(asm.Location) ? null : asm.Location },
            };

            var env = FiscalLoadEnv(false);
            result["types"] = new Dictionary<string, object>
            {
                { "taxRatesSystem", env.TaxRatesType != null },
                { "taxEngineSystem", env.TaxEngineType != null },
                { "districtBudgetSystem", env.DistrictBudgetType != null },
                { "serviceUpkeepSystem", env.ServiceUpkeepType != null },
                { "districtServiceBudgetSystem", env.DistrictServiceBudgetType != null },
                { "densityTaxState", env.DensityStateType != null },
                { "taxRateModel", env.TaxRateModelType != null },
                { "taxRateResolver", env.TaxResolverType != null },
                { "taxRateTable", env.TaxRateTableType != null },
                { "taxLimits", env.TaxLimitsType != null },
            };
            result["systems"] = new Dictionary<string, object>
            {
                { "taxRates", env.TaxRates != null },
                { "taxEngine", env.TaxEngine != null },
                { "districtBudget", env.DistrictBudget != null },
                { "serviceUpkeep", env.ServiceUpkeep != null },
                { "districtServiceBudget", env.DistrictServiceBudget != null },
            };

            Entity city = Entity.Null;
            bool cityLoaded = false;
            try
            {
                Game.SceneFlow.GameManager gm = Game.SceneFlow.GameManager.instance;
                if (gm != null && gm.gameMode == Game.GameMode.Game)
                {
                    city = World.GetOrCreateSystemManaged<CitySystem>().City;
                    cityLoaded = city != Entity.Null;
                }
            }
            catch { }
            result["inCity"] = cityLoaded;

            var effective = new Dictionary<string, object>();
            try
            {
                if (env.TaxEngine != null)
                {
                    effective["engineMode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
                    effective["engineWarning"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Warning"));
                }
                if (env.DensityStateType != null)
                {
                    effective["densityTaxEnabled"] = FiscalToBool(FiscalStaticProp(env.DensityStateType, "Enabled"));
                    effective["densityTaxCharged"] = FiscalToBool(FiscalStaticProp(env.DensityStateType, "IsCharged"));
                }
                try
                {
                    TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
                    effective["vanillaTaxSystemEnabled"] = tax.Enabled;
                }
                catch { }
                if (env.DistrictServiceBudget != null)
                {
                    effective["districtServiceBudgetsApply"] = FiscalToBool(FiscalGetProp(env.DistrictServiceBudget, "Applies"));
                }
            }
            catch (Exception ex)
            {
                effective["error"] = ex.GetType().Name + ": " + ex.Message;
            }
            result["effectiveState"] = effective;

            result["writeSupport"] = new Dictionary<string, object>
            {
                { "districtTax", env.TaxRates != null && env.TaxEngine != null && env.DensityStateType != null },
                { "districtServiceBudget", env.DistrictServiceBudget != null },
                { "contract", "POST only; dryRun defaults to true; real write needs dryRun=false&confirm=true; verify defaults true; rollback=true restores" },
            };
            result["endpoints"] = new Dictionary<string, object>
            {
                { "read", new[] { "/fiscal/status", "/fiscal/summary", "/fiscal/tax-rates", "/fiscal/district", "/fiscal/service-budgets", "/fiscal/history" } },
                { "write", new[] { "/fiscal/district-tax/set", "/fiscal/district-tax/clear", "/fiscal/district-tax/restore", "/fiscal/district-service-budget/set", "/fiscal/district-service-budget/restore" } },
            };
            if (env.TaxRates == null || env.TaxEngine == null)
            {
                result["warning"] = "Fiscal types are loaded but tax systems are not registered in this world yet";
            }
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteSummary()
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;

            FiscalEnv env = FiscalLoadEnv(true);
            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot snap = FiscalReadRates(env, tax);

            var result = FiscalOk();
            result["mod"] = new Dictionary<string, object>
            {
                { "name", FiscalAssemblySimpleName },
                { "version", FiscalAssemblyVersion(env.Asm) },
            };

            var sections = new Dictionary<string, object>();
            var sectionErrors = new Dictionary<string, object>();

            try { sections["engine"] = FiscalEngineJson(env); }
            catch (Exception ex) { sectionErrors["engine"] = ex.GetType().Name + ": " + ex.Message; }

            try
            {
                var taxes = FiscalCityTaxesJson(snap, tax);
                taxes["tableIsTaxRatesStore"] = snap.SameTableAsTaxRatesStore;
                taxes["rawRowCount"] = snap.Rows.Count;
                var cityDensity = new List<object>();
                var overrides = new List<object>();
                foreach (FiscalRateRow r in snap.Rows)
                {
                    string kind = FiscalAreaKind(r);
                    if (kind == "city") cityDensity.Add(FiscalRowJson(r));
                    else overrides.Add(FiscalRowJson(r));
                }
                taxes["cityDensityEntries"] = cityDensity;
                taxes["overrides"] = overrides;
                taxes["overrideCount"] = overrides.Count;
                sections["taxes"] = taxes;
            }
            catch (Exception ex) { sectionErrors["taxes"] = ex.GetType().Name + ": " + ex.Message; }

            try { sections["budget"] = FiscalBudgetJson(); }
            catch (Exception ex) { sectionErrors["budget"] = ex.GetType().Name + ": " + ex.Message; }

            try { sections["serviceUpkeep"] = FiscalServiceUpkeepSection(env); }
            catch (Exception ex) { sectionErrors["serviceUpkeep"] = ex.GetType().Name + ": " + ex.Message; }

            try { sections["districtServiceBudgets"] = FiscalDistrictServiceBudgetsSection(env); }
            catch (Exception ex) { sectionErrors["districtServiceBudgets"] = ex.GetType().Name + ": " + ex.Message; }

            try
            {
                var districts = new List<object>();
                foreach (FiscalDistrictRef d in FiscalEnumerateDistricts())
                {
                    var item = new Dictionary<string, object>
                    {
                        { "index", d.Index },
                        { "version", d.Version },
                        { "key", d.Key },
                        { "name", d.Name },
                    };
                    try
                    {
                        object h;
                        if (FiscalTryDistrictHistory(env, d.Entity, out h))
                        {
                            item["historySamples"] = FiscalToInt(FiscalGetProp(h, "Count"));
                        }
                        else
                        {
                            item["historySamples"] = 0;
                        }
                    }
                    catch { item["historySamples"] = null; }
                    districts.Add(item);
                }
                sections["districts"] = districts;
            }
            catch (Exception ex) { sectionErrors["districts"] = ex.GetType().Name + ": " + ex.Message; }

            result["data"] = sections;
            result["sectionErrors"] = sectionErrors;
            result["notes"] = new[]
            {
                "taxes.overrides = raw rows stored by Fiscal Overhaul for districts / outside (not city rows); use GET /fiscal/district?district=... for effective rates",
                "budget = live CityServiceBudgetSystem rows; Fiscal books its monthly tax ledger into those rows in Engine mode",
                "history = per-district samples (GET /fiscal/district) and per-service weight history (GET /fiscal/history); there is no file/HTTP interface inside Fiscal Overhaul itself",
            };
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteTaxRates(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot snap = FiscalReadRates(env, tax);

            var result = FiscalOk();
            result["engineMode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
            result["tableIsTaxRatesStore"] = snap.SameTableAsTaxRatesStore;
            result["rawRowCount"] = snap.Rows.Count;
            var d = FiscalCityTaxesJson(snap, tax);
            foreach (KeyValuePair<string, object> kv in d) result[kv.Key] = kv.Value;

            var overrides = new List<object>();
            var entries = new List<object>();
            foreach (FiscalRateRow r in snap.Rows)
            {
                entries.Add(FiscalRowJson(r));
                if (FiscalAreaKind(r) != "city") overrides.Add(FiscalRowJson(r));
            }
            result["overrides"] = overrides;
            result["overrideCount"] = overrides.Count;
            result["entries"] = entries;

            string districtRaw = FiscalParam(p, "district");
            if (!string.IsNullOrWhiteSpace(districtRaw))
            {
                FiscalAreaRef area = FiscalResolveArea(p);
                result["district"] = new Dictionary<string, object>
                {
                    { "key", area.Key },
                    { "name", area.Name },
                    { "effective", FiscalDistrictDetail(env, snap, area, true) },
                };
            }
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteDistrict(Dictionary<string, string> p, bool unused)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot snap = FiscalReadRates(env, tax);
            FiscalAreaRef area = FiscalResolveArea(p);

            var result = FiscalOk();
            result["engineMode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
            result["detail"] = FiscalDistrictDetail(env, snap, area, true);
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteServiceBudgets()
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            var result = FiscalOk();
            result["districtServiceBudgets"] = FiscalDistrictServiceBudgetsSection(env);

            try
            {
                CityServiceBudgetSystem budgetSystem = World.GetOrCreateSystemManaged<CityServiceBudgetSystem>();
                PrefabSystem prefabSystem = World.GetOrCreateSystemManaged<PrefabSystem>();
                var services = new List<object>();
                using (NativeArray<Entity> entities = ServicePrefabQuery.ToEntityArray(Allocator.Temp))
                {
                    foreach (Entity entity in entities)
                    {
                        ServicePrefab prefab = prefabSystem.GetPrefab<ServicePrefab>(entity);
                        if (prefab == null) continue;
                        int budget = budgetSystem.GetServiceBudget(entity);
                        int upkeep;
                        budgetSystem.GetEstimatedServiceBudget(entity, out upkeep);
                        services.Add(new Dictionary<string, object>
                        {
                            { "name", prefab.name },
                            { "budgetPercent", budget },
                            { "efficiencyPercent", budgetSystem.GetServiceEfficiency(entity, budget) },
                            { "estimatedUpkeep", upkeep },
                            { "buildings", budgetSystem.GetNumberOfServiceBuildings(entity) },
                        });
                    }
                }
                result["cityServiceBudgets"] = services;
            }
            catch (Exception ex)
            {
                result["cityServiceBudgetsError"] = ex.GetType().Name + ": " + ex.Message;
            }
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteHistory(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();

            string districtRaw = FiscalParam(p, "district");
            if (!string.IsNullOrWhiteSpace(districtRaw))
            {
                FiscalRateSnapshot snap = FiscalReadRates(env, tax);
                FiscalAreaRef area = FiscalResolveArea(p);
                Dictionary<string, object> detail = FiscalDistrictDetail(env, snap, area, true);
                var result = FiscalOk();
                result["district"] = new Dictionary<string, object>
                {
                    { "key", area.Key },
                    { "name", area.Name },
                };
                result["history"] = detail.ContainsKey("history") ? detail["history"] : null;
                if (detail.ContainsKey("serviceWeights")) result["serviceWeights"] = detail["serviceWeights"];
                return BridgeResponse.Json(result);
            }

            var result2 = FiscalOk();
            try { result2["engine"] = FiscalEngineJson(env); }
            catch (Exception ex) { result2["engineError"] = ex.GetType().Name + ": " + ex.Message; }
            try { result2["serviceUpkeep"] = FiscalServiceUpkeepSection(env); }
            catch (Exception ex) { result2["serviceUpkeepError"] = ex.GetType().Name + ": " + ex.Message; }
            try
            {
                var districts = new List<object>();
                foreach (FiscalDistrictRef d in FiscalEnumerateDistricts())
                {
                    object h = null;
                    bool has = false;
                    try { has = FiscalTryDistrictHistory(env, d.Entity, out h); }
                    catch { }
                    districts.Add(new Dictionary<string, object>
                    {
                        { "key", d.Key },
                        { "name", d.Name },
                        { "historySamples", has ? FiscalToInt(FiscalGetProp(h, "Count")) : 0 },
                        { "detailEndpoint", "/fiscal/history?district=" + d.Key },
                    });
                }
                result2["districts"] = districts;
            }
            catch (Exception ex) { result2["districtsError"] = ex.GetType().Name + ": " + ex.Message; }
            result2["note"] = "pass ?district=<name|index:version> for the per-district 16-slot history and service weights; without it this returns city service-weight history plus the rolling tax ledger";
            return BridgeResponse.Json(result2);
        }

        // ------------------------------------------------------------------
        // Write helpers
        // ------------------------------------------------------------------

        private static int FiscalParseTaxType(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return 2; // ZoneRate default
            switch (raw.Trim().ToLowerInvariant())
            {
                case "zone": case "zonerate": case "zone_rate": return 2;
                case "item": case "resource": case "resourcerate": case "resource_rate": return 3;
                case "density": case "densities": case "densityrate": return 0;
                default: throw new ArgumentException("parameter 'type' must be zone|item|density (got '" + raw + "')");
            }
        }

        private static int FiscalParseZone(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) throw new ArgumentException("provide ?zone=Residential|Commercial|Industrial|Office");
            string s = raw.Trim();
            for (int i = 0; i < 4; i++)
            {
                if (string.Equals(s, FiscalZoneNames[i], StringComparison.OrdinalIgnoreCase)) return i;
            }
            int n;
            if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) && n >= 0 && n < 4) return n;
            throw new ArgumentException("parameter 'zone' must be Residential|Commercial|Industrial|Office (got '" + raw + "')");
        }

        private static int FiscalParseKey(int type, int zone, Dictionary<string, string> p)
        {
            string rawKey = FiscalParam(p, "key");
            if (type == 0)
            {
                // density key: Low|Medium|High or 0..2
                if (!string.IsNullOrWhiteSpace(rawKey))
                {
                    string s = rawKey.Trim();
                    for (int i = 0; i < 3; i++)
                    {
                        if (string.Equals(s, FiscalDensityNames[i], StringComparison.OrdinalIgnoreCase)) return i;
                    }
                    if (string.Equals(s, "density", StringComparison.OrdinalIgnoreCase)) { }
                }
                string rawDensity = FiscalParam(p, "density");
                if (!string.IsNullOrWhiteSpace(rawDensity))
                {
                    string s = rawDensity.Trim();
                    for (int i = 0; i < 3; i++)
                    {
                        if (string.Equals(s, FiscalDensityNames[i], StringComparison.OrdinalIgnoreCase)) return i;
                    }
                    int dn;
                    if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out dn) && dn >= 0 && dn < 3) return dn;
                    throw new ArgumentException("parameter 'density' must be Low|Medium|High (got '" + rawDensity + "')");
                }
            }
            int key = FiscalIntParam(p, "key", type == 0 ? 0 : (int?)null);
            if (type == 0)
            {
                if (key < 0 || key >= 3) throw new ArgumentException("density key must be 0..2 (Low=0, Medium=1, High=2)");
                if (!FiscalDensitySupported(zone, key))
                {
                    throw new ArgumentException("density tax cell " + FiscalZoneNames[zone] + "/" + FiscalDensityNames[key] + " is not supported by Fiscal Overhaul (supported: all Residential; Commercial & Office Low/High; Industrial Low)");
                }
            }
            else if (type == 3)
            {
                int max = zone == 0 ? 4 : 40;
                if (key < 0 || key > max) throw new ArgumentException("item key for " + FiscalZoneNames[zone] + " must be 0.." + max);
            }
            else
            {
                if (key != 0) throw new ArgumentException("key must be 0 (or omitted) for type=zone");
            }
            return key;
        }

        private static Dictionary<string, object> FiscalWriteFlags(Dictionary<string, string> p)
        {
            bool dryRun = FiscalBoolParam(p, "dryRun", true);
            bool confirm = FiscalBoolParam(p, "confirm", false);
            bool verify = FiscalBoolParam(p, "verify", true);
            bool rollback = FiscalBoolParam(p, "rollback", false);
            if (!dryRun && !confirm)
            {
                throw new FiscalModException("CONFIRMATION_REQUIRED", 400,
                    "real writes require both dryRun=false and confirm=true; omit dryRun (or set dryRun=true) to preview without changing anything");
            }
            return new Dictionary<string, object>
            {
                { "dryRun", dryRun },
                { "confirm", confirm },
                { "verify", verify },
                { "rollback", rollback },
            };
        }

        private static Dictionary<string, object> FiscalRowState(FiscalRateRow row, int effective)
        {
            return new Dictionary<string, object>
            {
                { "hasOverride", row != null },
                { "rawValue", row != null ? (object)row.Value : null },
                { "effectiveRate", effective },
            };
        }

        private static void FiscalFillBeforeAfter(Dictionary<string, object> result, FiscalRateSnapshot before, FiscalRateRow beforeRow, FiscalRateSnapshot afterSim, FiscalRateRow afterRow, FiscalAreaRef area, int type, int zone, int key)
        {
            int beforeEff = before.Effective(type, zone, key, area.Area, area.AreaVersion);
            int afterEff = afterSim.Effective(type, zone, key, area.Area, area.AreaVersion);
            result["before"] = FiscalRowState(beforeRow, beforeEff);
            result["afterExpected"] = FiscalRowState(afterRow, afterEff);
            bool wouldChange = (beforeRow == null) != (afterRow == null) || (beforeRow != null && afterRow != null && beforeRow.Value != afterRow.Value);
            result["wouldChange"] = wouldChange;
        }

        // ------------------------------------------------------------------
        // POST /fiscal/district-tax/set
        // ------------------------------------------------------------------

        private BridgeResponse FiscalRouteDistrictTaxSet(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);

            int zone = FiscalParseZone(FiscalParam(p, "zone"));
            int type = FiscalParseTaxType(FiscalParam(p, "type"));
            int key = FiscalParseKey(type, zone, p);
            int value = FiscalIntParam(p, "value", null);
            Dictionary<string, object> flags = FiscalWriteFlags(p);
            bool dryRun = (bool)flags["dryRun"];
            bool verify = (bool)flags["verify"];
            bool rollback = (bool)flags["rollback"];
            FiscalAreaRef area = FiscalResolveArea(p);

            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot before = FiscalReadRates(env, tax);
            FiscalRateRow beforeRow = before.FindRow(type, zone, key, area.Area, area.AreaVersion);

            int target;
            if (type == 2) target = FiscalRateSnapshot.Clamp(value, before.ZoneMin[zone], before.ZoneMax[zone]);
            else if (type == 3) target = FiscalRateSnapshot.Clamp(value, before.ItemMin(zone), before.ItemMax(zone));
            else target = FiscalRateSnapshot.Clamp(value, -5, 10);

            FiscalRateSnapshot sim = before.Clone();
            sim.SimulateSet(type, zone, key, area.Area, area.AreaVersion, target);
            FiscalRateRow expectedRow = sim.FindRow(type, zone, key, area.Area, area.AreaVersion);

            var result = FiscalOk();
            result["operation"] = "set";
            result["dryRun"] = dryRun;
            result["applied"] = false;
            result["changed"] = false;
            result["verified"] = null;
            result["rolledBack"] = null;
            result["modVersion"] = FiscalAssemblyVersion(env.Asm);
            result["engineMode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
            result["densityTaxCharged"] = before.DensityCharged;
            result["district"] = new Dictionary<string, object> { { "key", area.Key }, { "name", area.Name }, { "index", area.IsOutside ? -1 : area.Index }, { "version", area.IsOutside ? 0 : area.AreaVersion } };
            result["zone"] = FiscalZoneNames[zone];
            result["type"] = FiscalTypeName(type);
            result["key"] = key;
            result["requestedValue"] = value;
            result["appliedValueParameter"] = target;
            result["clamped"] = target != value;
            FiscalFillBeforeAfter(result, before, beforeRow, sim, expectedRow, area, type, zone, key);
            result["writeApi"] = "FiscalOverhaul.DensityTaxState.SetDistrictValue (public static; same entry point as the mod's TaxRatesUISystem binding)";
            result["note"] = "for type=zone, value is the absolute district zone rate; for type=item, value is the absolute district item rate (clamped); for type=density, value is the district density offset (-5..10)";

            if (dryRun)
            {
                result["message"] = "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to apply.";
                return BridgeResponse.Json(result);
            }

            bool rawAlreadyEquals = (expectedRow == null) == (beforeRow == null) && (expectedRow == null || expectedRow.Value == beforeRow.Value);
            bool accepted = true;
            if (!rawAlreadyEquals)
            {
                object[] setArgs = { Enum.ToObject(env.TaxTypeEnum, type), Enum.ToObject(env.TaxZoneEnum, zone), key, area.Area, area.AreaVersion, target, before.CityRates, before.LimitsObject };
                accepted = FiscalToBool(FiscalCallStatic(env.DensityStateType, "SetDistrictValue", setArgs));
            }

            FiscalRateSnapshot after = FiscalReadRates(env, tax);
            FiscalRateRow actualRow = after.FindRow(type, zone, key, area.Area, area.AreaVersion);
            int actualEff = after.Effective(type, zone, key, area.Area, area.AreaVersion);
            int expectedEff = sim.Effective(type, zone, key, area.Area, area.AreaVersion);
            bool rowsMatch = (expectedRow == null) == (actualRow == null) && (expectedRow == null || expectedRow.Value == actualRow.Value);
            bool verified = accepted && rowsMatch && (!verify || actualEff == expectedEff);
            bool changed = (actualRow == null) != (beforeRow == null) || (actualRow != null && beforeRow != null && actualRow.Value != beforeRow.Value) || actualEff != before.Effective(type, zone, key, area.Area, area.AreaVersion);
            result["applied"] = changed;
            result["changed"] = changed;
            result["after"] = FiscalRowState(actualRow, actualEff);
            result["verified"] = verified;
            result["rawRowMatchedExpected"] = rowsMatch;
            result["effectiveRateMatchedExpected"] = actualEff == expectedEff;
            result["previousState"] = new Dictionary<string, object>
            {
                { "hadOverride", beforeRow != null },
                { "rawValue", beforeRow != null ? (object)beforeRow.Value : null },
                { "valueToPassForResourceRestore", type == 3 && beforeRow != null ? (object)FiscalRateSnapshot.Clamp(before.DistrictZoneRate(area.Area, area.AreaVersion, zone) + beforeRow.Value, before.ItemMin(zone), before.ItemMax(zone)) : null },
                { "restoreEndpoint", "/fiscal/district-tax/restore" },
            };

            bool ok = verified;
            string errorCode = null;
            string errorMessage = null;
            if (!verified)
            {
                errorCode = "VERIFICATION_FAILED";
                errorMessage = "Fiscal Overhaul did not end in the expected state after SetDistrictValue";
            }

            if (rollback)
            {
                bool restoreCall = FiscalRestoreTaxRow(env, tax, area, type, zone, key, beforeRow);
                FiscalRateSnapshot restored = FiscalReadRates(env, tax);
                FiscalRateRow restoredRow = restored.FindRow(type, zone, key, area.Area, area.AreaVersion);
                bool restoredOk = (beforeRow == null) == (restoredRow == null) && (beforeRow == null || restoredRow.Value == beforeRow.Value);
                result["rolledBack"] = restoreCall && restoredOk;
                result["restoredState"] = FiscalRowState(restoredRow, restored.Effective(type, zone, key, area.Area, area.AreaVersion));
                result["rollbackVerified"] = restoredOk;
                if (!restoredOk)
                {
                    ok = false;
                    errorCode = errorCode ?? "ROLLBACK_FAILED";
                    errorMessage = errorMessage ?? "the original raw row could not be restored; use POST /fiscal/district-tax/restore with previousState";
                }
            }

            result["ok"] = ok;
            if (!ok)
            {
                result["error"] = new Dictionary<string, object> { { "code", errorCode }, { "message", errorMessage } };
                return BridgeResponse.Json(result, 500);
            }
            result["message"] = changed ? (rollback ? "written, verified, then rolled back to the previous row" : "written and read back") : "already in the requested raw state; no change made";
            return BridgeResponse.Json(result);
        }

        // ------------------------------------------------------------------
        // POST /fiscal/district-tax/clear
        // ------------------------------------------------------------------

        private BridgeResponse FiscalRouteDistrictTaxClear(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);

            int zone = FiscalParseZone(FiscalParam(p, "zone"));
            int type = FiscalParseTaxType(FiscalParam(p, "type"));
            int key = FiscalParseKey(type, zone, p);
            Dictionary<string, object> flags = FiscalWriteFlags(p);
            bool dryRun = (bool)flags["dryRun"];
            bool verify = (bool)flags["verify"];
            bool rollback = (bool)flags["rollback"];
            FiscalAreaRef area = FiscalResolveArea(p);

            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot before = FiscalReadRates(env, tax);
            FiscalRateRow beforeRow = before.FindRow(type, zone, key, area.Area, area.AreaVersion);

            FiscalRateSnapshot sim = before.Clone();
            sim.RemoveRow(type, zone, key, area.Area, area.AreaVersion);

            var result = FiscalOk();
            result["operation"] = "clear";
            result["dryRun"] = dryRun;
            result["applied"] = false;
            result["changed"] = false;
            result["verified"] = null;
            result["rolledBack"] = null;
            result["modVersion"] = FiscalAssemblyVersion(env.Asm);
            result["engineMode"] = FiscalToStr(FiscalGetProp(env.TaxEngine, "Mode"));
            result["district"] = new Dictionary<string, object> { { "key", area.Key }, { "name", area.Name }, { "index", area.IsOutside ? -1 : area.Index }, { "version", area.IsOutside ? 0 : area.AreaVersion } };
            result["zone"] = FiscalZoneNames[zone];
            result["type"] = FiscalTypeName(type);
            result["key"] = key;
            FiscalFillBeforeAfter(result, before, beforeRow, sim, null, area, type, zone, key);
            result["writeApi"] = "FiscalOverhaul.DensityTaxState.ClearDistrictValue (public static; same entry point as the mod's TaxRatesUISystem binding)";
            result["restoreHint"] = beforeRow != null ? "the raw override can be restored with POST /fiscal/district-tax/restore using previousState, or by rollback=true on this call" : null;

            if (dryRun)
            {
                result["message"] = "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to apply.";
                return BridgeResponse.Json(result);
            }

            if (beforeRow == null)
            {
                result["verified"] = true;
                result["message"] = "no override was stored for this target; nothing to clear";
                return BridgeResponse.Json(result);
            }

            object cleared = FiscalCallStatic(env.DensityStateType, "ClearDistrictValue",
                new object[] { Enum.ToObject(env.TaxTypeEnum, type), Enum.ToObject(env.TaxZoneEnum, zone), key, area.Area, area.AreaVersion });
            FiscalRateSnapshot after = FiscalReadRates(env, tax);
            FiscalRateRow actualRow = after.FindRow(type, zone, key, area.Area, area.AreaVersion);
            int actualEff = after.Effective(type, zone, key, area.Area, area.AreaVersion);
            int expectedEff = sim.Effective(type, zone, key, area.Area, area.AreaVersion);
            bool verified = actualRow == null && (!verify || actualEff == expectedEff);
            bool changed = beforeRow != null && actualRow == null;
            result["applied"] = changed;
            result["changed"] = changed;
            result["after"] = FiscalRowState(actualRow, actualEff);
            result["verified"] = verified;
            result["effectiveRateMatchedExpected"] = actualEff == expectedEff;
            result["apiReturned"] = cleared;
            result["previousState"] = new Dictionary<string, object>
            {
                { "hadOverride", true },
                { "rawValue", beforeRow.Value },
            };

            bool ok = verified;
            string errorCode = null, errorMessage = null;
            if (!verified)
            {
                errorCode = "VERIFICATION_FAILED";
                errorMessage = "the override row still exists or the effective rate differs after ClearDistrictValue";
            }

            if (rollback)
            {
                bool restoreCall = FiscalRestoreTaxRow(env, tax, area, type, zone, key, beforeRow);
                FiscalRateSnapshot restored = FiscalReadRates(env, tax);
                FiscalRateRow restoredRow = restored.FindRow(type, zone, key, area.Area, area.AreaVersion);
                bool restoredOk = restoredRow != null && restoredRow.Value == beforeRow.Value;
                result["rolledBack"] = restoreCall && restoredOk;
                result["restoredState"] = FiscalRowState(restoredRow, restored.Effective(type, zone, key, area.Area, area.AreaVersion));
                result["rollbackVerified"] = restoredOk;
                if (!restoredOk)
                {
                    ok = false;
                    errorCode = errorCode ?? "ROLLBACK_FAILED";
                    errorMessage = errorMessage ?? "the original override could not be restored; use POST /fiscal/district-tax/restore with previousState";
                }
            }

            result["ok"] = ok;
            if (!ok)
            {
                result["error"] = new Dictionary<string, object> { { "code", errorCode }, { "message", errorMessage } };
                return BridgeResponse.Json(result, 500);
            }
            result["message"] = rollback ? "cleared, verified, then restored the previous override" : "cleared and read back (district now inherits the parent rate)";
            return BridgeResponse.Json(result);
        }

        // ------------------------------------------------------------------
        // POST /fiscal/district-tax/restore
        // ------------------------------------------------------------------

        private bool FiscalRestoreTaxRow(FiscalEnv env, TaxSystem tax, FiscalAreaRef area, int type, int zone, int key, FiscalRateRow originalRow)
        {
            FiscalRateSnapshot current = FiscalReadRates(env, tax);
            if (originalRow == null)
            {
                FiscalCallStatic(env.DensityStateType, "ClearDistrictValue",
                    new object[] { Enum.ToObject(env.TaxTypeEnum, type), Enum.ToObject(env.TaxZoneEnum, zone), key, area.Area, area.AreaVersion });
                return true;
            }
            int valueArg = originalRow.Value;
            if (type == 3)
            {
                // ResourceRate rows store an offset relative to the district zone rate.
                int zoneRate = current.DistrictZoneRate(area.Area, area.AreaVersion, zone);
                valueArg = FiscalRateSnapshot.Clamp(zoneRate + originalRow.Value, current.ItemMin(zone), current.ItemMax(zone));
            }
            object accepted = FiscalCallStatic(env.DensityStateType, "SetDistrictValue",
                new object[] { Enum.ToObject(env.TaxTypeEnum, type), Enum.ToObject(env.TaxZoneEnum, zone), key, area.Area, area.AreaVersion, valueArg, current.CityRates, current.LimitsObject });
            return FiscalToBool(accepted);
        }

        private BridgeResponse FiscalRouteDistrictTaxRestore(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);

            int zone = FiscalParseZone(FiscalParam(p, "zone"));
            int type = FiscalParseTaxType(FiscalParam(p, "type"));
            int key = FiscalParseKey(type, zone, p);
            bool hadOverride = FiscalBoolParam(p, "hadOverride", false);
            int rawValue = FiscalIntParam(p, "rawValue", 0);
            if (hadOverride && type == 2)
            {
                // range sanity for zone raw values is validated by the mod; keep our own broad guard
                if (rawValue < -100 || rawValue > 100) throw new ArgumentException("rawValue for ZoneRate must be -100..100");
            }
            if (hadOverride && type == 0 && (rawValue < -5 || rawValue > 10)) throw new ArgumentException("rawValue for Density must be -5..10");
            Dictionary<string, object> flags = FiscalWriteFlags(p);
            bool dryRun = (bool)flags["dryRun"];
            bool verify = (bool)flags["verify"];
            FiscalAreaRef area = FiscalResolveArea(p);

            TaxSystem tax = World.GetOrCreateSystemManaged<TaxSystem>();
            FiscalRateSnapshot before = FiscalReadRates(env, tax);
            FiscalRateRow beforeRow = before.FindRow(type, zone, key, area.Area, area.AreaVersion);
            var wantedRow = hadOverride ? new FiscalRateRow { Type = type, Zone = zone, Key = key, Area = area.Area, AreaVersion = area.AreaVersion, Value = rawValue } : null;

            FiscalRateSnapshot sim = before.Clone();
            if (hadOverride)
            {
                int zoneRate = sim.DistrictZoneRate(area.Area, area.AreaVersion, zone);
                int absValue = type == 3 ? FiscalRateSnapshot.Clamp(zoneRate + rawValue, sim.ItemMin(zone), sim.ItemMax(zone)) : rawValue;
                sim.SimulateSet(type, zone, key, area.Area, area.AreaVersion, absValue);
            }
            else
            {
                sim.RemoveRow(type, zone, key, area.Area, area.AreaVersion);
            }
            FiscalRateRow expectedRow = sim.FindRow(type, zone, key, area.Area, area.AreaVersion);
            int expectedEff = sim.Effective(type, zone, key, area.Area, area.AreaVersion);

            var result = FiscalOk();
            result["operation"] = "restore";
            result["dryRun"] = dryRun;
            result["applied"] = false;
            result["changed"] = false;
            result["verified"] = null;
            result["modVersion"] = FiscalAssemblyVersion(env.Asm);
            result["district"] = new Dictionary<string, object> { { "key", area.Key }, { "name", area.Name }, { "index", area.IsOutside ? -1 : area.Index }, { "version", area.IsOutside ? 0 : area.AreaVersion } };
            result["zone"] = FiscalZoneNames[zone];
            result["type"] = FiscalTypeName(type);
            result["key"] = key;
            result["restoreTarget"] = new Dictionary<string, object>
            {
                { "hadOverride", hadOverride },
                { "rawValue", hadOverride ? (object)rawValue : null },
            };
            result["before"] = FiscalRowState(beforeRow, before.Effective(type, zone, key, area.Area, area.AreaVersion));
            result["afterExpected"] = FiscalRowState(expectedRow, expectedEff);
            bool wouldChange = (beforeRow == null) != (expectedRow == null) || (beforeRow != null && expectedRow != null && beforeRow.Value != expectedRow.Value);
            result["wouldChange"] = wouldChange;

            if (dryRun)
            {
                result["message"] = "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to restore.";
                return BridgeResponse.Json(result);
            }

            bool callOk = FiscalRestoreTaxRow(env, tax, area, type, zone, key, wantedRow);
            FiscalRateSnapshot after = FiscalReadRates(env, tax);
            FiscalRateRow actualRow = after.FindRow(type, zone, key, area.Area, area.AreaVersion);
            int actualEff = after.Effective(type, zone, key, area.Area, area.AreaVersion);
            bool rowMatches = (expectedRow == null) == (actualRow == null) && (expectedRow == null || expectedRow.Value == actualRow.Value);
            bool verified = callOk && rowMatches && (!verify || actualEff == expectedEff);
            result["applied"] = wouldChange;
            result["changed"] = (actualRow == null) != (beforeRow == null) || (actualRow != null && beforeRow != null && actualRow.Value != beforeRow.Value);
            result["after"] = FiscalRowState(actualRow, actualEff);
            result["verified"] = verified;
            result["ok"] = verified;
            if (!verified)
            {
                result["error"] = new Dictionary<string, object>
                {
                    { "code", "RESTORE_VERIFICATION_FAILED" },
                    { "message", "the table did not end in the requested restored row (for ResourceRate the clamped value may differ from the stored offset)" },
                };
                return BridgeResponse.Json(result, 500);
            }
            result["message"] = wouldChange ? "row restored and read back" : "row already matched the restore target; no change made";
            return BridgeResponse.Json(result);
        }

        // ------------------------------------------------------------------
        // POST /fiscal/district-service-budget/set | restore
        // ------------------------------------------------------------------

        private object FiscalServiceBudgetTable(FiscalEnv env)
        {
            if (env.DistrictServiceBudget == null)
            {
                throw new FiscalModException("MOD_NOT_READY", 409, "FiscalOverhaul DistrictServiceBudgetSystem is not present in this world");
            }
            return FiscalGetProp(env.DistrictServiceBudget, "Table");
        }

        private static bool FiscalBudgetTableTryGet(object table, string service, Entity areaEntity, out int budget)
        {
            object[] args = { service, areaEntity, null };
            bool found = FiscalToBool(FiscalCall(table, "TryGet", args));
            budget = found ? FiscalToInt(args[2]) : 0;
            return found;
        }

        private static int FiscalClampServiceBudget(int requested)
        {
            if (requested <= 0) return 0;
            if (requested < 50) return 50;
            if (requested > 150) return 150;
            return requested;
        }

        private BridgeResponse FiscalRouteServiceBudgetSet(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            object table = FiscalServiceBudgetTable(env);

            string service = FiscalParam(p, "service");
            if (string.IsNullOrWhiteSpace(service)) throw new ArgumentException("provide ?service=<prefab name from GET /fiscal/service-budgets cityServiceBudgets>");
            service = service.Trim();
            int requestedPercent = FiscalIntParam(p, "percent", null);
            Dictionary<string, object> flags = FiscalWriteFlags(p);
            bool dryRun = (bool)flags["dryRun"];
            bool verify = (bool)flags["verify"];
            bool rollback = (bool)flags["rollback"];
            FiscalAreaRef area = FiscalResolveArea(p);
            Entity areaEntity = area.IsOutside ? Entity.Null : area.Entity;

            bool known = FiscalToBool(FiscalCall(env.DistrictServiceBudget, "IsKnownService", new object[] { service }));
            if (!known)
            {
                throw new FiscalModException("UNKNOWN_SERVICE", 400,
                    "Fiscal Overhaul does not know a service named '" + service + "'; list names at GET /fiscal/service-budgets -> cityServiceBudgets[].name");
            }

            int appliedPercent = FiscalClampServiceBudget(requestedPercent);
            int beforeBudget;
            bool beforeHad = FiscalBudgetTableTryGet(table, service, areaEntity, out beforeBudget);
            bool expectedHad = appliedPercent > 0;

            var result = FiscalOk();
            result["operation"] = "set";
            result["dryRun"] = dryRun;
            result["applied"] = false;
            result["changed"] = false;
            result["verified"] = null;
            result["rolledBack"] = null;
            result["modVersion"] = FiscalAssemblyVersion(env.Asm);
            result["service"] = service;
            result["district"] = new Dictionary<string, object> { { "key", area.Key }, { "name", area.Name }, { "index", area.IsOutside ? -1 : area.Index }, { "version", area.IsOutside ? 0 : area.AreaVersion } };
            result["requestedPercent"] = requestedPercent;
            result["appliedPercent"] = appliedPercent;
            result["clamped"] = appliedPercent != requestedPercent;
            result["before"] = new Dictionary<string, object> { { "hasOverride", beforeHad }, { "budgetPercent", beforeHad ? (object)beforeBudget : null } };
            result["afterExpected"] = new Dictionary<string, object> { { "hasOverride", expectedHad }, { "budgetPercent", expectedHad ? (object)appliedPercent : null } };
            result["wouldChange"] = (beforeHad != expectedHad) || (beforeHad && beforeBudget != appliedPercent);
            result["writeApi"] = "FiscalOverhaul.DistrictServiceBudgetSystem.Set(service, isOutside, district, budget) (public; same method as the mod's setDistrictServiceBudget UI binding); percent<=0 clears, positive is clamped to 50..150";
            result["previousState"] = new Dictionary<string, object>
            {
                { "hadOverride", beforeHad },
                { "budgetPercent", beforeHad ? (object)beforeBudget : null },
                { "restoreEndpoint", "/fiscal/district-service-budget/restore" },
            };

            if (dryRun)
            {
                result["message"] = "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to apply.";
                return BridgeResponse.Json(result);
            }

            if (!result["wouldChange"].Equals(true))
            {
                result["verified"] = true;
                result["message"] = "override already in the requested state; no change made";
                return BridgeResponse.Json(result);
            }

            int stored = FiscalToInt(FiscalCall(env.DistrictServiceBudget, "Set", new object[] { service, area.IsOutside, area.IsOutside ? Entity.Null : area.Entity, appliedPercent }));
            int afterBudget;
            bool afterHad = FiscalBudgetTableTryGet(table, service, areaEntity, out afterBudget);
            bool rowMatches = afterHad == expectedHad && (!afterHad || afterBudget == appliedPercent);
            bool verified = stored == appliedPercent && rowMatches;
            bool changed = (beforeHad != afterHad) || (beforeHad && afterHad && beforeBudget != afterBudget);
            result["applied"] = changed;
            result["changed"] = changed;
            result["apiReturnedPercent"] = stored;
            result["after"] = new Dictionary<string, object> { { "hasOverride", afterHad }, { "budgetPercent", afterHad ? (object)afterBudget : null } };
            result["verified"] = verified;

            bool ok = verified;
            string errorCode = null, errorMessage = null;
            if (!verified)
            {
                errorCode = "VERIFICATION_FAILED";
                errorMessage = "the district service budget table did not read back the expected override";
            }

            if (rollback)
            {
                int restoreArg = beforeHad ? beforeBudget : 0;
                FiscalCall(env.DistrictServiceBudget, "Set", new object[] { service, area.IsOutside, area.IsOutside ? Entity.Null : area.Entity, restoreArg });
                int restoredBudget;
                bool restoredHad = FiscalBudgetTableTryGet(table, service, areaEntity, out restoredBudget);
                bool restoredOk = restoredHad == beforeHad && (!restoredHad || restoredBudget == beforeBudget);
                result["rolledBack"] = restoredOk;
                result["restoredState"] = new Dictionary<string, object> { { "hasOverride", restoredHad }, { "budgetPercent", restoredHad ? (object)restoredBudget : null } };
                result["rollbackVerified"] = restoredOk;
                if (!restoredOk)
                {
                    ok = false;
                    errorCode = errorCode ?? "ROLLBACK_FAILED";
                    errorMessage = errorMessage ?? "the previous district service budget override could not be restored; use POST /fiscal/district-service-budget/restore with previousState";
                }
            }

            result["ok"] = ok;
            if (!ok)
            {
                result["error"] = new Dictionary<string, object> { { "code", errorCode }, { "message", errorMessage } };
                return BridgeResponse.Json(result, 500);
            }
            result["message"] = rollback ? "written, verified, then rolled back to the previous override" : "written and read back";
            return BridgeResponse.Json(result);
        }

        private BridgeResponse FiscalRouteServiceBudgetRestore(Dictionary<string, string> p)
        {
            BridgeResponse cityError;
            if (!FiscalRequireCity(out cityError)) return cityError;
            FiscalEnv env = FiscalLoadEnv(true);
            object table = FiscalServiceBudgetTable(env);

            string service = FiscalParam(p, "service");
            if (string.IsNullOrWhiteSpace(service)) throw new ArgumentException("provide ?service=<name>");
            service = service.Trim();
            bool hadOverride = FiscalBoolParam(p, "hadOverride", false);
            int budgetPercent = FiscalIntParam(p, "budgetPercent", 0);
            Dictionary<string, object> flags = FiscalWriteFlags(p);
            bool dryRun = (bool)flags["dryRun"];
            bool verify = (bool)flags["verify"];
            FiscalAreaRef area = FiscalResolveArea(p);
            Entity areaEntity = area.IsOutside ? Entity.Null : area.Entity;

            int beforeBudget;
            bool beforeHad = FiscalBudgetTableTryGet(table, service, areaEntity, out beforeBudget);
            bool targetHad = hadOverride && budgetPercent > 0;
            int targetBudget = targetHad ? FiscalClampServiceBudget(budgetPercent) : 0;

            var result = FiscalOk();
            result["operation"] = "restore";
            result["dryRun"] = dryRun;
            result["applied"] = false;
            result["changed"] = false;
            result["verified"] = null;
            result["modVersion"] = FiscalAssemblyVersion(env.Asm);
            result["service"] = service;
            result["district"] = new Dictionary<string, object> { { "key", area.Key }, { "name", area.Name }, { "index", area.IsOutside ? -1 : area.Index }, { "version", area.IsOutside ? 0 : area.AreaVersion } };
            result["restoreTarget"] = new Dictionary<string, object> { { "hasOverride", targetHad }, { "budgetPercent", targetHad ? (object)targetBudget : null } };
            result["before"] = new Dictionary<string, object> { { "hasOverride", beforeHad }, { "budgetPercent", beforeHad ? (object)beforeBudget : null } };
            result["afterExpected"] = new Dictionary<string, object> { { "hasOverride", targetHad }, { "budgetPercent", targetHad ? (object)targetBudget : null } };
            result["wouldChange"] = (beforeHad != targetHad) || (beforeHad && beforeBudget != targetBudget);

            if (dryRun)
            {
                result["message"] = "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to restore.";
                return BridgeResponse.Json(result);
            }

            int stored = FiscalToInt(FiscalCall(env.DistrictServiceBudget, "Set", new object[] { service, area.IsOutside, area.IsOutside ? Entity.Null : area.Entity, targetBudget }));
            int afterBudget;
            bool afterHad = FiscalBudgetTableTryGet(table, service, areaEntity, out afterBudget);
            bool rowMatches = afterHad == targetHad && (!afterHad || afterBudget == targetBudget);
            bool verified = stored == targetBudget && rowMatches;
            result["applied"] = result["wouldChange"];
            result["changed"] = result["wouldChange"];
            result["after"] = new Dictionary<string, object> { { "hasOverride", afterHad }, { "budgetPercent", afterHad ? (object)afterBudget : null } };
            result["verified"] = verified;
            result["ok"] = verified;
            if (!verified)
            {
                result["error"] = new Dictionary<string, object>
                {
                    { "code", "RESTORE_VERIFICATION_FAILED" },
                    { "message", "the district service budget table did not read back the requested restore target" },
                };
                return BridgeResponse.Json(result, 500);
            }
            result["message"] = result["wouldChange"].Equals(true) ? "override restored and read back" : "override already matched the restore target; no change made";
            return BridgeResponse.Json(result);
        }
    }
}
