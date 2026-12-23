using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using Game.Modding;
using Newtonsoft.Json.Linq;

namespace CS2MCP
{
    /// <summary>
    /// Optional external-mod bridge host (TTE / Fiscal Overhaul).
    ///
    /// Design rules:
    ///  - This assembly never references an external mod DLL at compile time.
    ///    External mods are discovered at request time through
    ///    AppDomain.CurrentDomain.GetAssemblies() and reflected on with try/catch.
    ///  - Nothing here runs from a static constructor or field initializer, so a
    ///    missing / half-loaded / incompatible mod can never prevent the base
    ///    bridge (Mod.OnLoad, BridgeSystem.OnCreate) from loading.
    ///  - Handlers run on the simulation main thread because BridgeSystem.OnUpdate
    ///    calls RequestHandlers.Handle; reflection into a mod therefore happens on
    ///    that same thread, never on the HTTP listener threads.
    ///  - /tte/... and /fiscal/... handlers live in their own partial files
    ///    (RequestHandlers.ModTte.cs / RequestHandlers.ModFiscal.cs). They are
    ///    bound by name at request time, so this build still compiles and /mods/status
    ///    still works when one of those files is absent.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private const BindingFlags kModHandlerBinding =
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;

        private MethodInfo m_TteHandlerMethod;
        private bool m_TteHandlerMethodResolved;
        private MethodInfo m_FiscalHandlerMethod;
        private bool m_FiscalHandlerMethodResolved;

        /// <summary>
        /// GET /mods/status — always read-only. Reports bridge identity, the HTTP
        /// safety boundary, whether the optional /tte and /fiscal handlers are
        /// linked into this build, and which external mod assemblies are loaded
        /// in the current AppDomain. Never throws and never writes game state.
        /// </summary>
        private BridgeResponse GetModsStatus(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "GET", StringComparison.OrdinalIgnoreCase))
            {
                return BridgeResponse.Error(405, "/mods/status is read-only; use GET");
            }

            JObject tte = ModReflection.DescribeMod(ModReflection.Tte);
            JObject fiscal = ModReflection.DescribeMod(ModReflection.Fiscal);
            bool tteHandler = ResolveModHandler("HandleTte") != null;
            bool fiscalHandler = ResolveModHandler("HandleFiscal") != null;
            Assembly bridgeAssembly = typeof(Mod).Assembly;
            string assemblyVersion = bridgeAssembly.GetName().Version != null
                ? bridgeAssembly.GetName().Version.ToString()
                : null;
            string informationalVersion = null;
            try
            {
                AssemblyInformationalVersionAttribute info =
                    bridgeAssembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
                informationalVersion = info != null ? info.InformationalVersion : null;
            }
            catch
            {
                // cosmetic only
            }

            string token = Environment.GetEnvironmentVariable("CS2MCP_TOKEN");
            bool tokenConfigured = !string.IsNullOrWhiteSpace(token);

            var warnings = new JArray();
            if (!string.IsNullOrEmpty(assemblyVersion)
                && !string.Equals(Mod.Version, assemblyVersion, StringComparison.Ordinal)
                && !string.Equals(Mod.Version, assemblyVersion.Split('.')[0] + ".0.0", StringComparison.Ordinal))
            {
                warnings.Add("bridge version labels differ: Mod.Version='" + Mod.Version +
                             "' (reported by /ping and diagnostics) vs AssemblyVersion='" + assemblyVersion +
                             "' (csproj <Version>); both are included here verbatim");
            }
            if (!tokenConfigured)
            {
                warnings.Add("CS2MCP_TOKEN is not set: requests are unauthenticated (loopback listener, Host/Origin/POST checks still apply)");
            }
            if (!tteHandler)
            {
                warnings.Add("TTE handler (HandleTte) is not present in this bridge build; /tte/* returns 503");
            }
            if (!fiscalHandler)
            {
                warnings.Add("Fiscal handler (HandleFiscal) is not present in this bridge build; /fiscal/* returns 503");
            }
            if (!(bool)tte["detected"])
            {
                warnings.Add("Traffic Tool Essentials assembly is not loaded in this process");
            }
            if (!(bool)fiscal["detected"])
            {
                warnings.Add("Fiscal Overhaul assembly is not loaded in this process");
            }

            JObject payload = new JObject
            {
                ["schema"] = "cs2mcp/mods-status-v1",
                ["readOnly"] = true,
                ["generatedAt"] = DateTimeOffset.Now.ToString("yyyy-MM-dd'T'HH:mm:sszzz", CultureInfo.InvariantCulture),
                ["bridgeVersion"] = Mod.Version,
                ["bridgeAssemblyVersion"] = assemblyVersion,
                ["bridgeInformationalVersion"] = informationalVersion,
                ["bridge"] = new JObject
                {
                    ["name"] = Mod.Name,
                    ["version"] = Mod.Version,
                    ["assemblyName"] = bridgeAssembly.GetName().Name,
                    ["assemblyVersion"] = assemblyVersion,
                    ["informationalVersion"] = informationalVersion,
                    ["processId"] = System.Diagnostics.Process.GetCurrentProcess().Id,
                    ["clrVersion"] = Environment.Version.ToString(),
                },
                ["server"] = new JObject
                {
                    ["bindAddress"] = "127.0.0.1",
                    ["loopbackOnly"] = true,
                    ["hostHeaderCheck"] = true,
                    ["originHeaderRejected"] = true,
                    ["authTokenConfigured"] = tokenConfigured,
                    ["authTokenHeader"] = "X-CS2MCP-Token",
                    ["note"] = "TcpListener is bound to IPAddress.Loopback only; Host must be 127.0.0.1:<port> or localhost:<port>; any Origin header is rejected; CS2MCP_TOKEN is optional and enforced only when set for the game process",
                },
                ["handlers"] = new JObject
                {
                    ["tte"] = new JObject
                    {
                        ["prefix"] = "/tte/",
                        ["method"] = "HandleTte",
                        ["available"] = tteHandler,
                    },
                    ["fiscal"] = new JObject
                    {
                        ["prefix"] = "/fiscal/",
                        ["method"] = "HandleFiscal",
                        ["available"] = fiscalHandler,
                    },
                },
                ["mods"] = new JObject
                {
                    ["tte"] = tte,
                    ["fiscal"] = fiscal,
                },
                ["tte"] = tte,
                ["fiscal"] = fiscal,
                ["modRoutePolicy"] = new JObject
                {
                    ["default"] = "POST required for /tte/* and /fiscal/* unless the exact path is in readOnlyRoutes",
                    ["readOnlyRoutes"] = new JArray(ModRoutePolicy.ReadOnlyExternalModRoutes),
                    ["note"] = "read-only diagnostics use GET; every state-changing mod endpoint must use POST (same rule as /build/* and */set)",
                },
                ["warnings"] = warnings,
            };
            return BridgeResponse.Json(payload);
        }

        private MethodInfo ResolveModHandler(string methodName)
        {
            try
            {
                return GetType().GetMethod(
                    methodName,
                    kModHandlerBinding,
                    null,
                    new[] { typeof(BridgeRequest) },
                    null);
            }
            catch
            {
                return null;
            }
        }

        /// <summary>
        /// Dispatches a /tte/* or /fiscal/* request to the optional partial-class
        /// handler. Missing handler = 503; any exception (including
        /// TargetInvocationException from reflected mod code) is contained here
        /// and returned as 500 JSON, so it can never break BridgeSystem.OnUpdate
        /// or the base endpoints. A null return is passed through because the
        /// bridge's async-handler convention uses null (see BridgeSystem.OnUpdate).
        /// </summary>
        private BridgeResponse DispatchExternalMod(
            string key,
            string displayName,
            string methodName,
            ref MethodInfo cachedMethod,
            ref bool resolved,
            BridgeRequest request)
        {
            if (!resolved)
            {
                cachedMethod = ResolveModHandler(methodName);
                resolved = true;
            }

            MethodInfo method = cachedMethod;
            if (method == null || method.ReturnType != typeof(BridgeResponse))
            {
                return BridgeResponse.Error(
                    503,
                    displayName + " bridge handler is not available in this build (" + methodName +
                    " missing); the base bridge is unaffected");
            }

            object result;
            try
            {
                result = method.Invoke(this, new object[] { request });
            }
            catch (TargetInvocationException e)
            {
                Exception inner = e.InnerException ?? e;
                Mod.Log.Warn(key + " handler failed for " + request.Method + " " + request.Path + ": " + inner);
                return BridgeResponse.Error(500, key + " handler failed: " + inner.GetType().Name + ": " + inner.Message);
            }
            catch (Exception e)
            {
                Mod.Log.Warn(key + " handler could not be invoked for " + request.Method + " " + request.Path + ": " + e);
                return BridgeResponse.Error(500, key + " handler could not be invoked: " + e.GetType().Name + ": " + e.Message);
            }

            if (result == null)
            {
                return null; // async handler contract; BridgeSystem will wait for request.Complete
            }
            BridgeResponse response = result as BridgeResponse;
            if (response == null)
            {
                return BridgeResponse.Error(500, key + " handler returned an unexpected type: " + result.GetType().FullName);
            }
            return response;
        }
    }

    /// <summary>
    /// Shared HTTP method policy for the optional external-mod routes.
    /// Unlisted paths under /tte/ and /fiscal/ are treated as state-changing and
    /// require POST (fail closed). Read-only diagnostics are whitelisted by exact
    /// path here after their handler has been confirmed GET-only.
    /// </summary>
    internal static class ModRoutePolicy
    {
        public const string TtePrefix = "/tte/";
        public const string FiscalPrefix = "/fiscal/";

        private static readonly string[] s_ReadOnlyExternalModRoutes =
        {
            // Fiscal Overhaul — confirmed GET-only read surface (RequestHandlers.ModFiscal.cs).
            "/fiscal/status",
            "/fiscal/summary",
            "/fiscal/tax-rates",
            "/fiscal/district",
            "/fiscal/service-budgets",
            "/fiscal/history",
            // TTE — confirmed GET-only reads in RequestHandlers.ModTte.cs (HandleTte
            // switch lines: /tte/status, /tte/diagnostics, /tte/intersections,
            // /tte/intersection, /tte/inspect; aliases share TteGet* handlers).
            // Writes (/tte/phases/set, /tte/pattern/set, /tte/rollback) stay POST-only.
            "/tte/status",
            "/tte/diagnostics",
            "/tte/intersections",
            "/tte/intersection",
            "/tte/inspect",
        };

        public static string[] ReadOnlyExternalModRoutes
        {
            get { return (string[])s_ReadOnlyExternalModRoutes.Clone(); }
        }

        public static bool IsExternalModPath(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return false;
            }
            return path == "/tte" || path.StartsWith(TtePrefix, StringComparison.Ordinal)
                || path == "/fiscal" || path.StartsWith(FiscalPrefix, StringComparison.Ordinal);
        }

        public static bool IsReadOnlyExternalModRoute(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return false;
            }
            for (int i = 0; i < s_ReadOnlyExternalModRoutes.Length; i++)
            {
                if (string.Equals(path, s_ReadOnlyExternalModRoutes[i], StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        /// <summary>True when the route must be POST (i.e. not an allow-listed read-only route).</summary>
        public static bool IsMutatingExternalModRoute(string path)
        {
            return IsExternalModPath(path) && !IsReadOnlyExternalModRoute(path);
        }
    }

    internal sealed class ExternalModSpec
    {
        public readonly string Key;
        public readonly string DisplayName;
        public readonly string[] AssemblyTokens;
        public readonly string[] TypeNameTokens;
        public readonly string EnvironmentTokenVariable;

        public ExternalModSpec(string key, string displayName, string[] assemblyTokens, string[] typeNameTokens, string environmentTokenVariable)
        {
            Key = key;
            DisplayName = displayName;
            AssemblyTokens = assemblyTokens;
            TypeNameTokens = typeNameTokens;
            EnvironmentTokenVariable = environmentTokenVariable;
        }
    }

    /// <summary>
    /// Reflection-only status probe. Every call takes a fresh snapshot of the
    /// AppDomain and never caches Assembly/Type/instance references from external
    /// mods, so a failed or reloaded mod cannot leave a stale handle behind.
    /// </summary>
    internal static class ModReflection
    {
        public static readonly ExternalModSpec Tte = new ExternalModSpec(
            "tte",
            "Traffic Tool Essentials",
            new[] { "traffictoolessentials", "c2vm" },
            new[] { "C2VM.TrafficToolEssentials.Mod" },
            "CS2MCP_MOD_TTE_ASSEMBLY_TOKENS");

        public static readonly ExternalModSpec Fiscal = new ExternalModSpec(
            "fiscal",
            "Fiscal Overhaul",
            new[] { "fiscaloverhaul" },
            new[] { "FiscalOverhaul.Mod" },
            "CS2MCP_MOD_FISCAL_ASSEMBLY_TOKENS");

        private static readonly string[] s_InstanceMemberNames =
        {
            "Instance", "m_Instance", "s_Instance", "ModInstance", "m_Mod",
        };

        private static readonly string[] s_ReadOnlyStaticMemberNames =
        {
            "Version", "m_Version", "m_InformationalVersion", "m_Id",
        };

        /// <summary>Lower-case ASCII letters/digits only, for stable name matching.</summary>
        public static string NormalizeName(string raw)
        {
            if (string.IsNullOrEmpty(raw))
            {
                return string.Empty;
            }
            var sb = new System.Text.StringBuilder(raw.Length);
            for (int i = 0; i < raw.Length; i++)
            {
                char c = raw[i];
                if (c >= 'A' && c <= 'Z')
                {
                    sb.Append((char)(c + 32));
                }
                else if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'))
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        private static string[] EffectiveAssemblyTokens(ExternalModSpec spec)
        {
            var tokens = new List<string>(spec.AssemblyTokens);
            try
            {
                string extra = Environment.GetEnvironmentVariable(spec.EnvironmentTokenVariable);
                if (!string.IsNullOrEmpty(extra))
                {
                    foreach (string part in extra.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries))
                    {
                        string normalized = NormalizeName(part);
                        if (normalized.Length > 0 && !tokens.Contains(normalized))
                        {
                            tokens.Add(normalized);
                        }
                    }
                }
            }
            catch
            {
                // environment override is optional
            }
            return tokens.ToArray();
        }

        private static bool MatchesAssembly(string simpleName, string[] normalizedTokens)
        {
            string normalized = NormalizeName(simpleName);
            if (normalized.Length == 0)
            {
                return false;
            }
            for (int i = 0; i < normalizedTokens.Length; i++)
            {
                if (normalizedTokens[i].Length > 0
                    && normalized.IndexOf(normalizedTokens[i], StringComparison.Ordinal) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static string SafeLocation(Assembly assembly)
        {
            try
            {
                if (assembly.IsDynamic)
                {
                    return null;
                }
                return assembly.Location;
            }
            catch
            {
                return null;
            }
        }

        private static string SafeVersion(Assembly assembly)
        {
            try
            {
                return assembly.GetName().Version != null ? assembly.GetName().Version.ToString() : null;
            }
            catch
            {
                return null;
            }
        }

        private static string SafeInformationalVersion(Assembly assembly)
        {
            try
            {
                AssemblyInformationalVersionAttribute info =
                    assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
                return info != null ? info.InformationalVersion : null;
            }
            catch
            {
                return null;
            }
        }

        private static Type[] GetLoadableTypes(Assembly assembly, List<string> errors)
        {
            try
            {
                return assembly.GetTypes();
            }
            catch (ReflectionTypeLoadException e)
            {
                if (e.LoaderExceptions != null)
                {
                    for (int i = 0; i < e.LoaderExceptions.Length && errors.Count < 8; i++)
                    {
                        Exception le = e.LoaderExceptions[i];
                        if (le != null)
                        {
                            errors.Add(le.GetType().Name + ": " + le.Message);
                        }
                    }
                }
                return e.Types != null ? e.Types.Where(t => t != null).ToArray() : Array.Empty<Type>();
            }
            catch (Exception e)
            {
                errors.Add(e.GetType().Name + ": " + e.Message);
                return Array.Empty<Type>();
            }
        }

        private static object TryReadStaticMember(Type type, string name, out bool memberExists, out string error)
        {
            memberExists = false;
            error = null;
            try
            {
                PropertyInfo property = type.GetProperty(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.FlattenHierarchy);
                if (property != null && property.GetIndexParameters().Length == 0)
                {
                    memberExists = true;
                    MethodInfo getter = property.GetGetMethod(true);
                    if (getter == null)
                    {
                        return null;
                    }
                    return getter.Invoke(null, null);
                }
                FieldInfo field = type.GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.FlattenHierarchy);
                if (field != null)
                {
                    memberExists = true;
                    return field.GetValue(null);
                }
            }
            catch (Exception e)
            {
                Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                error = inner.GetType().Name + ": " + inner.Message;
            }
            return null;
        }

        /// <summary>
        /// Best-effort, side-effect-free status for one optional external mod.
        /// Scans AppDomain assemblies by normalized assembly-name token; never
        /// loads an assembly from disk and never constructs a mod type.
        /// </summary>
        public static JObject DescribeMod(ExternalModSpec spec)
        {
            string[] tokens = EffectiveAssemblyTokens(spec);
            var result = new JObject
            {
                ["key"] = spec.Key,
                ["displayName"] = spec.DisplayName,
                ["detected"] = false,
                ["assemblyNameTokens"] = new JArray(tokens),
            };
            var assembliesJson = new JArray();
            var modTypesJson = new JArray();
            var loadErrors = new JArray();
            int scanned = 0;
            int total = 0;
            try
            {
                Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
                total = assemblies.Length;
                for (int i = 0; i < assemblies.Length; i++)
                {
                    Assembly assembly = assemblies[i];
                    if (assembly == null)
                    {
                        continue;
                    }
                    string simpleName = null;
                    try
                    {
                        simpleName = assembly.GetName().Name;
                    }
                    catch
                    {
                        continue;
                    }
                    if (!MatchesAssembly(simpleName, tokens))
                    {
                        continue;
                    }
                    scanned++;
                    string location = SafeLocation(assembly);
                    var assemblyInfo = new JObject
                    {
                        ["name"] = simpleName,
                        ["fullName"] = assembly.FullName,
                        ["version"] = SafeVersion(assembly),
                        ["informationalVersion"] = SafeInformationalVersion(assembly),
                        ["location"] = location,
                        ["dynamic"] = assembly.IsDynamic,
                    };
                    assembliesJson.Add(assemblyInfo);

                    Type[] types = GetLoadableTypes(assembly, new List<string>());
                    for (int t = 0; t < types.Length; t++)
                    {
                        Type type = types[t];
                        if (type == null)
                        {
                            continue;
                        }
                        bool isMod = false;
                        try
                        {
                            isMod = typeof(IMod).IsAssignableFrom(type) && type.IsClass && !type.IsAbstract;
                        }
                        catch
                        {
                            isMod = false;
                        }
                        if (!isMod)
                        {
                            continue;
                        }
                        var typeInfo = new JObject
                        {
                            ["fullName"] = type.FullName,
                            ["assembly"] = simpleName,
                        };
                        bool instanceMemberExists = false;
                        object instance = null;
                        string firstError = null;
                        string foundMember = null;
                        for (int m = 0; m < s_InstanceMemberNames.Length; m++)
                        {
                            string error;
                            bool exists;
                            object value = TryReadStaticMember(type, s_InstanceMemberNames[m], out exists, out error);
                            if (exists)
                            {
                                instanceMemberExists = true;
                                foundMember = foundMember ?? s_InstanceMemberNames[m];
                                if (error != null && firstError == null)
                                {
                                    firstError = error;
                                }
                                if (value != null)
                                {
                                    instance = value;
                                    break;
                                }
                            }
                        }
                        typeInfo["staticInstanceMember"] = foundMember;
                        typeInfo["staticInstanceMemberExists"] = instanceMemberExists;
                        typeInfo["staticInstanceAvailable"] = instance != null;
                        if (firstError != null)
                        {
                            typeInfo["staticInstanceError"] = firstError;
                        }
                        for (int m = 0; m < s_ReadOnlyStaticMemberNames.Length; m++)
                        {
                            bool exists;
                            string error;
                            object value = TryReadStaticMember(type, s_ReadOnlyStaticMemberNames[m], out exists, out error);
                            if (exists && value != null)
                            {
                                try
                                {
                                    typeInfo["static_" + s_ReadOnlyStaticMemberNames[m]] = value.ToString();
                                }
                                catch
                                {
                                    // ignore unconvertible diagnostic values
                                }
                            }
                        }
                        modTypesJson.Add(typeInfo);
                    }
                }
            }
            catch (Exception e)
            {
                loadErrors.Add("AppDomain scan failed: " + e.GetType().Name + ": " + e.Message);
            }
            result["detected"] = assembliesJson.Count > 0;
            result["matchedAssemblies"] = scanned;
            result["loadedAssembliesScanned"] = total;
            result["assemblies"] = assembliesJson;
            result["modTypes"] = modTypesJson;
            if (loadErrors.Count > 0)
            {
                result["errors"] = loadErrors;
            }
            return result;
        }

        /// <summary>Fresh snapshot of loaded assemblies matching an external mod spec.</summary>
        public static Assembly[] FindLoadedAssemblies(ExternalModSpec spec)
        {
            var found = new List<Assembly>();
            try
            {
                string[] tokens = EffectiveAssemblyTokens(spec);
                Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
                for (int i = 0; i < assemblies.Length; i++)
                {
                    Assembly assembly = assemblies[i];
                    if (assembly == null)
                    {
                        continue;
                    }
                    try
                    {
                        if (MatchesAssembly(assembly.GetName().Name, tokens))
                        {
                            found.Add(assembly);
                        }
                    }
                    catch
                    {
                        // skip assemblies whose metadata cannot be read
                    }
                }
            }
            catch
            {
                // AppDomain unavailable: report as not loaded
            }
            return found.ToArray();
        }

        /// <summary>Find a loaded type by exact full name across one assembly, or null.</summary>
        public static Type FindType(Assembly assembly, string fullName)
        {
            if (assembly == null || string.IsNullOrEmpty(fullName))
            {
                return null;
            }
            try
            {
                Type direct = assembly.GetType(fullName, false);
                if (direct != null)
                {
                    return direct;
                }
                foreach (Type type in GetLoadableTypes(assembly, new List<string>()))
                {
                    if (type != null && string.Equals(type.FullName, fullName, StringComparison.Ordinal))
                    {
                        return type;
                    }
                }
            }
            catch
            {
                // treated as not found
            }
            return null;
        }
    }
}
