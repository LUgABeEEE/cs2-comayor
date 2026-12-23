using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Newtonsoft.Json.Linq;

namespace CS2MCP
{
    /// <summary>
    /// t20 — read-only Mod adapter version-contract checker (phase 1: diagnostics only).
    ///
    /// Route: GET /mods/contracts (GET only; non-GET -> 405). It is explicitly allow-listed as
    /// non-mutating in HttpBridgeServer.IsMutatingPath. This file NEVER writes files, never
    /// loads an assembly from disk, never instantiates/touches a Mod type's members/static state,
    /// never modifies a third-party Mod and never changes any existing /tte/* or /fiscal/* route.
    /// Reflection is metadata-only (GetName/GetCustomAttribute/GetTypes names) over assemblies
    /// already loaded in AppDomain.CurrentDomain.
    ///
    /// Manifest: schema "cs2mcp/mod-adapter-manifest-v1" embedded read-only as the resource
    /// CS2MCP.mod-adapter-manifest-v1.json. For operational testing an explicit read-only file
    /// override may be supplied via CS2MCP_MOD_MANIFEST_PATH, else
    /// %LocalLow%/Mods/CS2MCP/mod-adapter-manifest-v1.json if present. The loaded text's SHA-256
    /// is always reported. The pure evaluator ModContractsEvaluate(manifestJson, probeJson)
    /// accepts arbitrary manifest/probe JSON for contract tests (bad JSON, version/hash/dependency/
    /// contract/fingerprint mismatches, missing/ambiguous candidates). The runtime probe builder
    /// reads the real game version file, already-loaded assembly identities/type names, candidate
    /// DLL files under the manifest-allowed roots and Modding.log display-version evidence.
    ///
    /// Status semantics (only four values): supported | unverified | incompatible | disabled.
    ///   - disabled: adapter disabled in manifest, or enabled but its main Mod is not loaded.
    ///   - incompatible: probe failure/ambiguity or any exact identity/contract mismatch.
    ///   - unverified: all checked identities match, but capability fingerprint expectedDigest is
    ///     null/not captured or verification.status != "verified". TTE 4.2.0 / Fiscal 1.3.3 are
    ///     intentionally in this state: t17 has no signed-off fingerprint, so this phase must
    ///     never promote them to supported. actualCapabilityDigests is empty at runtime because
    ///     the cs2mcp-capfp-1 collector is a separate task; no digest is invented.
    ///   - supported: only if every exact check passes AND expectedDigest is a valid 64-hex value
    ///     AND actualDigest equals it AND verification.status == "verified". Not reachable for
    ///     the embedded real manifest (expectedDigest=null, verification pending).
    ///
    /// PHASE 1 DOES NOT ENFORCE ANYTHING. gate/ready/endpointGates are target-contract diagnostics;
    /// enforcement.active is always false and existing /tte/* and /fiscal/* write handlers keep
    /// their current behavior. Do not describe this diagnostic as having blocked any write.
    ///
    /// Probe JSON schema (internal, built by ModContractsBuildProbe or supplied by tests):
    /// {
    ///   "probeStatus":"ok"|"error", "probeErrors":[...], "probeTimeUtc":"...",
    ///   "gameVersionFull":"1.7.0f1 (1452.d68f) [6384.36357]", "gameVersionSource":"%LocalLow%/version",
    ///   "actualCapabilityDigests": { "<adapterKey>": "<64hex>" } (runtime: empty),
    ///   "loadedAssemblies":[{"simpleName","version","informationalVersion","fileVersion",
    ///                       "productVersion","location","dynamic","mvid","typesReadable","typeNames":[...]}],
    ///   "diskFiles": { "<assemblyName>.dll":[{"path","bytes","sha256","mtimeUtc","fileVersion",
    ///                                      "productVersion","modJsonId","modJsonVersion"}] },
    ///   "moddingLogVersions":[{"name","version","id"}]
    /// }
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private const string kModContractsSchema = "cs2mcp/mods-contracts-v1";
        private const string kModManifestSchema = "cs2mcp/mod-adapter-manifest-v1";
        private const string kModManifestResource = "CS2MCP.mod-adapter-manifest-v1.json";
        private const bool kModContractsAllowUnverifiedReads = true;
        private const bool kModContractsEnforcementActive = false;
        private const string kModContractsEnforcementNote =
            "DIAGNOSTIC ONLY (phase 1): this endpoint does not enforce any Mod gate. Existing /tte/* and /fiscal/* read and write handlers keep their current behavior; gate/ready/endpointGates describe the target contract and are NOT active enforcement.";

        private sealed class ModContractsDiskResult
        {
            public bool Pass;
            public string Code;
            public string Detail;
            public JObject Resolved;
            public JArray CandidatesJson;
        }

        private static string ModContractsNow()
        {
            return DateTimeOffset.Now.ToString("yyyy-MM-dd'T'HH:mm:sszzz", CultureInfo.InvariantCulture);
        }

        private static string ModContractsSha256Bytes(byte[] bytes)
        {
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(bytes);
                var sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++) sb.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
                return sb.ToString();
            }
        }

        private static string ModContractsSha256Text(string text)
        {
            return ModContractsSha256Bytes(new UTF8Encoding(false).GetBytes(text ?? ""));
        }

        private static string ModContractsSha256File(string path)
        {
            using (SHA256 sha = SHA256.Create())
            using (FileStream stream = File.OpenRead(path))
            {
                byte[] hash = sha.ComputeHash(stream);
                var sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++) sb.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
                return sb.ToString();
            }
        }

        private static bool ModContractsIsSha256Hex(string value)
        {
            if (value == null || value.Length != 64) return false;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
            }
            return true;
        }

        private static JToken ModContractsToken(object value)
        {
            if (value == null) return JValue.CreateNull();
            JToken token = value as JToken;
            if (token != null) return token;
            return JToken.FromObject(value);
        }

        private static JObject ModContractsCheck(string id, bool? pass, object expected, object actual, string code, string detail = null)
        {
            var check = new JObject();
            check["id"] = id;
            check["pass"] = pass.HasValue ? (JToken)new JValue(pass.Value) : JValue.CreateNull();
            check["expected"] = ModContractsToken(expected);
            check["actual"] = ModContractsToken(actual);
            check["code"] = code != null ? (JToken)new JValue(code) : JValue.CreateNull();
            if (detail != null) check["detail"] = detail;
            return check;
        }

        private static string ModContractsShortVersion(string full)
        {
            if (string.IsNullOrEmpty(full)) return null;
            int space = full.IndexOf(' ');
            return space > 0 ? full.Substring(0, space) : full;
        }

        private static string ModContractsLocalLowRoot()
        {
            string env = Environment.GetEnvironmentVariable("CS2MCP_LOCALLOW");
            if (!string.IsNullOrWhiteSpace(env) && Directory.Exists(env)) return env.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            try
            {
                string user = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                if (!string.IsNullOrEmpty(user))
                {
                    string candidate = Path.Combine(user, "AppData", "LocalLow", "Colossal Order", "Cities Skylines II");
                    if (Directory.Exists(candidate)) return candidate;
                }
            }
            catch
            {
                // best effort only
            }
            return null;
        }

        // ---------------------------------------------------------------------------------------
        // Manifest loading (read-only) + runtime probe builder (read-only filesystem/reflection)
        // ---------------------------------------------------------------------------------------
        private static string ModContractsLoadManifest(out string source, out string loadError)
        {
            source = null;
            loadError = null;
            string envPath = Environment.GetEnvironmentVariable("CS2MCP_MOD_MANIFEST_PATH");
            if (!string.IsNullOrWhiteSpace(envPath))
            {
                source = "env:CS2MCP_MOD_MANIFEST_PATH";
                try
                {
                    if (!File.Exists(envPath))
                    {
                        loadError = "CS2MCP_MOD_MANIFEST_PATH does not point to an existing file";
                        return null;
                    }
                    return File.ReadAllText(envPath, Encoding.UTF8);
                }
                catch (Exception e)
                {
                    loadError = "cannot read CS2MCP_MOD_MANIFEST_PATH: " + e.GetType().Name + ": " + e.Message;
                    return null;
                }
            }
            string localLow = ModContractsLocalLowRoot();
            if (localLow != null)
            {
                string overridePath = Path.Combine(localLow, "Mods", "CS2MCP", "mod-adapter-manifest-v1.json");
                if (File.Exists(overridePath))
                {
                    source = "%LocalLow%/Mods/CS2MCP/mod-adapter-manifest-v1.json";
                    try
                    {
                        return File.ReadAllText(overridePath, Encoding.UTF8);
                    }
                    catch (Exception e)
                    {
                        loadError = "cannot read manifest override: " + e.GetType().Name + ": " + e.Message;
                        return null;
                    }
                }
            }
            source = "embedded-resource:" + kModManifestResource;
            try
            {
                Assembly assembly = typeof(Mod).Assembly;
                using (Stream stream = assembly.GetManifestResourceStream(kModManifestResource))
                {
                    if (stream == null)
                    {
                        loadError = "embedded manifest resource '" + kModManifestResource + "' is missing from this build";
                        return null;
                    }
                    using (var reader = new StreamReader(stream, Encoding.UTF8, true))
                    {
                        return reader.ReadToEnd();
                    }
                }
            }
            catch (Exception e)
            {
                loadError = "cannot read embedded manifest: " + e.GetType().Name + ": " + e.Message;
                return null;
            }
        }

        /// <summary>Expands a manifest sourcePathCandidates pattern under LocalLow only (no arbitrary roots).</summary>
        private static List<string> ModContractsExpandPattern(string localLow, string pattern)
        {
            var results = new List<string>();
            if (string.IsNullOrEmpty(localLow) || string.IsNullOrWhiteSpace(pattern)) return results;
            string p = pattern.Trim().Replace('\\', '/');
            const string prefix = "%LocalLow%/";
            if (p.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) p = p.Substring(prefix.Length);
            bool allowed = p.StartsWith(".cache/Mods/pdx_mods/", StringComparison.OrdinalIgnoreCase)
                || p.StartsWith("Mods/", StringComparison.OrdinalIgnoreCase);
            if (!allowed) return results;
            string[] segments = p.Split(new[] { '/' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < segments.Length; i++)
            {
                if (segments[i] == ".." || segments[i] == ".") return results;
            }
            Action<string, int> walk = null;
            walk = (dir, index) =>
            {
                if (index >= segments.Length) return;
                string segment = segments[index];
                if (segment == "*")
                {
                    if (!Directory.Exists(dir)) return;
                    string[] children;
                    try { children = Directory.GetDirectories(dir); } catch { return; }
                    Array.Sort(children, StringComparer.Ordinal);
                    foreach (string child in children) walk(child, index + 1);
                    return;
                }
                string next = Path.Combine(dir, segment);
                if (index == segments.Length - 1)
                {
                    if (File.Exists(next)) results.Add(Path.GetFullPath(next));
                    return;
                }
                if (Directory.Exists(next)) walk(next, index + 1);
            };
            try { walk(localLow, 0); } catch { }
            return results;
        }

        private static JObject ModContractsDiskFileJson(string path)
        {
            var file = new JObject();
            string full = Path.GetFullPath(path);
            file["path"] = full;
            byte[] bytes;
            try
            {
                bytes = File.ReadAllBytes(full);
            }
            catch (Exception e)
            {
                file["path"] = full;
                file["bytes"] = (JToken)null;
                file["sha256"] = (JToken)null;
                file["readError"] = e.GetType().Name + ": " + e.Message;
                return file;
            }
            file["bytes"] = bytes.LongLength;
            file["sha256"] = ModContractsSha256Bytes(bytes);
            try { file["mtimeUtc"] = File.GetLastWriteTimeUtc(full).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture); } catch { }
            try
            {
                FileVersionInfo vi = FileVersionInfo.GetVersionInfo(full);
                file["fileVersion"] = vi.FileVersion;
                file["productVersion"] = vi.ProductVersion;
            }
            catch { }
            try
            {
                string modJson = Path.Combine(Path.GetDirectoryName(full), "mod.json");
                if (File.Exists(modJson))
                {
                    JObject mj = JObject.Parse(File.ReadAllText(modJson, Encoding.UTF8));
                    file["modJsonPath"] = modJson;
                    file["modJsonId"] = mj["id"] != null ? mj["id"].ToString() : null;
                    file["modJsonVersion"] = mj["version"] != null ? mj["version"].ToString() : null;
                }
            }
            catch { }
            return file;
        }

        private static JArray ModContractsParseModdingLog(string localLow)
        {
            var rows = new JArray();
            if (string.IsNullOrEmpty(localLow)) return rows;
            string path = Path.Combine(localLow, "Logs", "Modding.log");
            if (!File.Exists(path)) return rows;
            var regex = new Regex(@"^-\s+(?<name>.+?)\s+v(?<ver>[0-9][^\s]*)\s+\((?<id>\d+)\)\s*$", RegexOptions.CultureInvariant);
            var byName = new Dictionary<string, JObject>(StringComparer.Ordinal);
            var order = new List<string>();
            try
            {
                foreach (string line in File.ReadLines(path, Encoding.UTF8))
                {
                    Match m = regex.Match(line.Trim());
                    if (!m.Success) continue;
                    string name = m.Groups["name"].Value.Trim();
                    JObject row;
                    if (!byName.TryGetValue(name, out row))
                    {
                        row = new JObject();
                        row["name"] = name;
                        row["source"] = "Logs/Modding.log enabled-mods line";
                        byName[name] = row;
                        order.Add(name);
                    }
                    row["version"] = m.Groups["ver"].Value;
                    row["id"] = m.Groups["id"].Value;
                }
            }
            catch { }
            foreach (string name in order) rows.Add(byName[name]);
            return rows;
        }

        private static JObject ModContractsBuildProbe(string manifestJson, List<string> warnings)
        {
            var probe = new JObject();
            probe["probeStatus"] = "ok";
            probe["probeErrors"] = new JArray();
            probe["probeTimeUtc"] = DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture);
            string localLow = ModContractsLocalLowRoot();

            // ---- game version (the launcher's LocalLow/version file carries the full tested string) ----
            string gameVersionFull = null;
            string gameVersionSource = null;
            if (localLow != null)
            {
                try
                {
                    string versionPath = Path.Combine(localLow, "version");
                    if (File.Exists(versionPath))
                    {
                        string first = File.ReadLines(versionPath, Encoding.UTF8).FirstOrDefault();
                        if (!string.IsNullOrWhiteSpace(first))
                        {
                            gameVersionFull = first.Trim();
                            gameVersionSource = "%LocalLow%/version";
                        }
                    }
                }
                catch (Exception e)
                {
                    warnings.Add("could not read %LocalLow%/version: " + e.GetType().Name + ": " + e.Message);
                }
            }
            probe["gameVersionFull"] = gameVersionFull;
            probe["gameVersionSource"] = gameVersionSource;
            probe["actualCapabilityDigests"] = new JObject();
            probe["capabilityDigestNote"] = "cs2mcp-capfp-1 collector is not implemented in t20 phase 1; no actualDigest is computed or invented; all real adapters stay unverified because expectedDigest is null";

            // ---- which assembly names/filenames does the manifest ask us to probe? ----
            var needed = new HashSet<string>(StringComparer.Ordinal);
            var patterns = new Dictionary<string, List<string>>(StringComparer.Ordinal);
            Action<JObject> addFile = spec =>
            {
                if (spec == null) return;
                string assemblyName = spec["assemblyName"] != null ? spec["assemblyName"].ToString() : null;
                if (string.IsNullOrEmpty(assemblyName)) return;
                needed.Add(assemblyName);
                List<string> list;
                if (!patterns.TryGetValue(assemblyName, out list)) { list = new List<string>(); patterns[assemblyName] = list; }
                JArray p = spec["sourcePathCandidates"] as JArray;
                if (p != null)
                {
                    foreach (JToken t in p)
                    {
                        string s = t != null ? t.ToString() : null;
                        if (!string.IsNullOrWhiteSpace(s) && !list.Contains(s)) list.Add(s);
                    }
                }
            };
            JObject manifest = null;
            try { manifest = JObject.Parse(manifestJson); } catch { }
            if (manifest != null)
            {
                JArray adapters = manifest["adapters"] as JArray;
                if (adapters != null)
                {
                    foreach (JObject adapter in adapters.OfType<JObject>())
                    {
                        bool enabled = adapter["enabledByDefault"] != null && adapter["enabledByDefault"].Value<bool>();
                        if (!enabled) continue;
                        foreach (JObject mod in (adapter["testedMods"] as JArray ?? new JArray()).OfType<JObject>()) addFile(mod);
                        foreach (JObject dep in (adapter["dependencies"] as JArray ?? new JArray()).OfType<JObject>()) addFile(dep);
                    }
                }
            }

            // ---- loaded assemblies in the current AppDomain (metadata only; never Load/LoadFrom) ----
            var loadedArr = new JArray();
            var loadedBySimpleName = new Dictionary<string, List<JObject>>(StringComparer.Ordinal);
            foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                string simpleName = null;
                try { simpleName = assembly.GetName().Name; } catch { continue; }
                if (simpleName == null || !needed.Contains(simpleName)) continue;
                var entry = new JObject();
                entry["simpleName"] = simpleName;
                try { entry["version"] = assembly.GetName().Version != null ? assembly.GetName().Version.ToString() : null; } catch { entry["version"] = null; }
                string info = null;
                try
                {
                    AssemblyInformationalVersionAttribute attr = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
                    info = attr != null ? attr.InformationalVersion : null;
                }
                catch { }
                entry["informationalVersion"] = info;
                string fv = null;
                try
                {
                    AssemblyFileVersionAttribute attr = assembly.GetCustomAttribute<AssemblyFileVersionAttribute>();
                    fv = attr != null ? attr.Version : null;
                }
                catch { }
                entry["fileVersion"] = fv;
                string loc = null;
                bool dynamic = false;
                try { dynamic = assembly.IsDynamic; } catch { }
                try { if (!dynamic) loc = assembly.Location; } catch { }
                entry["dynamic"] = dynamic;
                entry["location"] = string.IsNullOrEmpty(loc) ? null : loc;
                string pv = null;
                if (!string.IsNullOrEmpty(loc))
                {
                    try
                    {
                        FileVersionInfo vi = FileVersionInfo.GetVersionInfo(loc);
                        if (string.IsNullOrEmpty(fv)) fv = vi.FileVersion;
                        pv = vi.ProductVersion;
                    }
                    catch { }
                }
                entry["productVersion"] = string.IsNullOrEmpty(pv) ? null : pv;
                try { entry["mvid"] = assembly.ManifestModule.ModuleVersionId.ToString(); } catch { entry["mvid"] = null; }
                var typeNames = new JArray();
                bool typesReadable = true;
                try
                {
                    Type[] types = assembly.GetTypes();
                    foreach (Type type in types)
                    {
                        if (type != null && type.FullName != null) typeNames.Add(type.FullName);
                    }
                }
                catch (ReflectionTypeLoadException e)
                {
                    typesReadable = false;
                    if (e.Types != null)
                    {
                        foreach (Type type in e.Types)
                        {
                            if (type != null && type.FullName != null) typeNames.Add(type.FullName);
                        }
                    }
                }
                catch
                {
                    typesReadable = false;
                }
                entry["typesReadable"] = typesReadable;
                entry["typeNames"] = typeNames;
                loadedArr.Add(entry);
                List<JObject> byName;
                if (!loadedBySimpleName.TryGetValue(simpleName, out byName)) { byName = new List<JObject>(); loadedBySimpleName[simpleName] = byName; }
                byName.Add(entry);
            }
            probe["loadedAssemblies"] = loadedArr;

            // ---- disk candidates under the manifest-declared LocalLow patterns ----
            var diskFiles = new JObject();
            foreach (KeyValuePair<string, List<string>> pair in patterns.OrderBy(k => k.Key, StringComparer.Ordinal))
            {
                string assemblyName = pair.Key;
                var rows = new List<JObject>();
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (string pattern in pair.Value)
                {
                    foreach (string path in ModContractsExpandPattern(localLow, pattern))
                    {
                        if (!seen.Add(path)) continue;
                        rows.Add(ModContractsDiskFileJson(path));
                    }
                }
                // Assembly.Location (when available) is an extra candidate and must also hash-match.
                List<JObject> loadedEntries;
                if (loadedBySimpleName.TryGetValue(assemblyName, out loadedEntries))
                {
                    foreach (JObject entry in loadedEntries)
                    {
                        string loc = entry["location"] != null ? entry["location"].ToString() : null;
                        if (string.IsNullOrEmpty(loc)) continue;
                        try
                        {
                            string full = Path.GetFullPath(loc);
                            if (File.Exists(full) && seen.Add(full)) rows.Add(ModContractsDiskFileJson(full));
                        }
                        catch { }
                    }
                }
                rows = rows.OrderBy(r => r["path"] != null ? r["path"].ToString() : "", StringComparer.Ordinal).ToList();
                diskFiles[assemblyName + ".dll"] = new JArray(rows);
            }
            probe["diskFiles"] = diskFiles;
            probe["moddingLogVersions"] = ModContractsParseModdingLog(localLow);
            return probe;
        }

        // ---------------------------------------------------------------------------------------
        // GET /mods/contracts
        // ---------------------------------------------------------------------------------------
        private BridgeResponse GetModContracts(BridgeRequest request)
        {
            if (!string.Equals(request.Method, "GET", StringComparison.OrdinalIgnoreCase))
            {
                return BridgeResponse.Error(405, "/mods/contracts is read-only; use GET");
            }
            string source;
            string loadError;
            string manifestJson = ModContractsLoadManifest(out source, out loadError);
            string generatedAt = ModContractsNow();
            JObject payload;
            if (manifestJson == null)
            {
                payload = ModContractsInvalidPayload(loadError ?? "manifest unavailable", null, generatedAt);
                payload["manifest"]["source"] = source;
            }
            else
            {
                var warnings = new List<string>();
                string probeJson;
                try
                {
                    JObject probe = ModContractsBuildProbe(manifestJson, warnings);
                    probeJson = probe.ToString(Newtonsoft.Json.Formatting.None);
                }
                catch (Exception e)
                {
                    var errorProbe = new JObject();
                    errorProbe["probeStatus"] = "error";
                    errorProbe["probeErrors"] = new JArray(e.GetType().Name + ": " + e.Message);
                    probeJson = errorProbe.ToString(Newtonsoft.Json.Formatting.None);
                }
                payload = ModContractsEvaluate(manifestJson, probeJson);
                if (warnings.Count > 0 && payload["warnings"] is JArray)
                {
                    foreach (string warning in warnings) ((JArray)payload["warnings"]).Add(warning);
                }
                if (payload["manifest"] is JObject)
                {
                    payload["manifest"]["source"] = source;
                    payload["manifest"]["loadedAt"] = generatedAt;
                }
            }
            payload["generatedAt"] = generatedAt;
            Assembly bridgeAssembly = typeof(Mod).Assembly;
            string bridgeAssemblyVersion = null;
            try { bridgeAssemblyVersion = bridgeAssembly.GetName().Version != null ? bridgeAssembly.GetName().Version.ToString() : null; } catch { }
            string bridgeInfo = null;
            try
            {
                AssemblyInformationalVersionAttribute attr = bridgeAssembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>();
                bridgeInfo = attr != null ? attr.InformationalVersion : null;
            }
            catch { }
            int pid = 0;
            try { pid = Process.GetCurrentProcess().Id; } catch { }
            payload["bridge"] = new JObject
            {
                ["version"] = Mod.Version,
                ["assemblyVersion"] = bridgeAssemblyVersion,
                ["informationalVersion"] = bridgeInfo,
                ["processId"] = pid,
            };
            payload["cacheControl"] = "no-store";
            return BridgeResponse.Json(payload);
        }

        // ---------------------------------------------------------------------------------------
        // Pure evaluation: manifest JSON + probe JSON -> contracts payload. No I/O and no ECS.
        // ---------------------------------------------------------------------------------------
        private static JObject ModContractsInvalidPayload(string error, string manifestSha, string generatedAt)
        {
            var errors = new JArray();
            errors.Add(error);
            var payload = new JObject();
            payload["ok"] = false;
            payload["schema"] = kModContractsSchema;
            payload["readOnly"] = true;
            payload["generatedAt"] = generatedAt;
            payload["errorCode"] = "MANIFEST_INVALID";
            payload["manifest"] = new JObject { ["schema"] = null, ["manifestVersion"] = null, ["sha256"] = manifestSha, ["loaded"] = false, ["error"] = error };
            payload["identityPolicy"] = new JObject { ["versionMatch"] = "exact-string", ["hash"] = "sha256-exact-bytes", ["requireFingerprint"] = true, ["requireGameVersion"] = true, ["allowPrefix"] = false, ["force"] = false };
            payload["enforcement"] = new JObject { ["active"] = kModContractsEnforcementActive, ["writesEnforced"] = false, ["readsEnforced"] = false, ["phase"] = "diagnostic-only", ["note"] = kModContractsEnforcementNote };
            payload["game"] = null;
            payload["adapters"] = new JArray();
            payload["nonAdapterRegistry"] = new JArray();
            payload["summary"] = new JObject { ["adaptersTotal"] = 0, ["supported"] = 0, ["unverified"] = 0, ["incompatible"] = 0, ["disabled"] = 0, ["writesEnabled"] = new JArray(), ["readsAllowedUnverified"] = new JArray(), ["nativeCoreUnaffected"] = true, ["enforcementActive"] = false };
            payload["warnings"] = new JArray();
            payload["errors"] = errors;
            return payload;
        }

        private static ModContractsDiskResult ModContractsCheckDisk(JArray candidates, string expectedSha, long expectedBytes)
        {
            var result = new ModContractsDiskResult { CandidatesJson = new JArray() };
            string normalizedExpected = expectedSha != null ? expectedSha.Trim().ToLowerInvariant() : null;
            var rows = candidates != null ? candidates.OfType<JObject>().ToList() : new List<JObject>();
            var distinct = new HashSet<string>(StringComparer.Ordinal);
            JObject resolved = null;
            foreach (JObject candidate in rows)
            {
                string sha = candidate["sha256"] != null && candidate["sha256"].Type != JTokenType.Null ? candidate["sha256"].ToString().ToLowerInvariant() : null;
                long? bytes = null;
                try { if (candidate["bytes"] != null && candidate["bytes"].Type != JTokenType.Null) bytes = candidate["bytes"].Value<long>(); } catch { }
                bool match = sha != null && normalizedExpected != null && string.Equals(sha, normalizedExpected, StringComparison.Ordinal)
                    && (!(expectedBytes >= 0) || (bytes.HasValue && bytes.Value == expectedBytes));
                if (sha != null) distinct.Add(sha);
                var row = new JObject();
                row["path"] = candidate["path"] != null ? candidate["path"].DeepClone() : null;
                row["bytes"] = bytes.HasValue ? (JToken)new JValue(bytes.Value) : JValue.CreateNull();
                row["sha256"] = sha != null ? (JToken)new JValue(sha) : JValue.CreateNull();
                row["mtimeUtc"] = candidate["mtimeUtc"] != null ? candidate["mtimeUtc"].DeepClone() : null;
                row["match"] = match;
                if (candidate["readError"] != null) row["readError"] = candidate["readError"].ToString();
                result.CandidatesJson.Add(row);
                if (match && resolved == null) resolved = candidate;
            }
            if (rows.Count == 0)
            {
                result.Pass = false;
                result.Code = "MOD_SHA256_MISMATCH";
                result.Detail = "no candidate file was found under the manifest-declared roots";
                return result;
            }
            if (rows.Any(r => r["readError"] != null))
            {
                result.Pass = false;
                result.Code = "MOD_CONTRACT_PROBE_FAILED";
                result.Detail = "a candidate file could not be read";
                return result;
            }
            if (distinct.Count > 1)
            {
                result.Pass = false;
                result.Code = "MOD_PROBE_AMBIGUOUS";
                result.Detail = "multiple same-name candidate files with different SHA-256 hashes were found; refusing to guess (fail-closed)";
                return result;
            }
            if (resolved == null)
            {
                result.Pass = false;
                result.Code = "MOD_SHA256_MISMATCH";
                string actualSha = rows[0]["sha256"] != null ? rows[0]["sha256"].ToString().ToLowerInvariant() : null;
                long? actualBytes = null;
                try { actualBytes = rows[0]["bytes"].Value<long>(); } catch { }
                result.Detail = "disk candidate sha256=" + (actualSha ?? "<null>") + " bytes=" + (actualBytes.HasValue ? actualBytes.Value.ToString(CultureInfo.InvariantCulture) : "<null>")
                    + " does not exactly match expected sha256=" + normalizedExpected + " bytes=" + expectedBytes.ToString(CultureInfo.InvariantCulture);
                return result;
            }
            result.Pass = true;
            result.Resolved = resolved;
            result.Detail = rows.Count > 1 ? "multiple candidates all share the expected SHA-256 and size (accepted, recorded)" : "single byte-exact candidate";
            return result;
        }

        private static string ModContractsActualDisplayVersion(JArray diskCandidates, JArray logVersions, string expectedId, string expectedName, out string source)
        {
            source = null;
            if (diskCandidates != null)
            {
                foreach (JObject candidate in diskCandidates.OfType<JObject>())
                {
                    string ver = candidate["modJsonVersion"] != null && candidate["modJsonVersion"].Type != JTokenType.Null ? candidate["modJsonVersion"].ToString() : null;
                    if (string.IsNullOrEmpty(ver)) continue;
                    string id = candidate["modJsonId"] != null && candidate["modJsonId"].Type != JTokenType.Null ? candidate["modJsonId"].ToString() : null;
                    if (id != null && expectedId != null && !string.Equals(id, expectedId, StringComparison.Ordinal)) continue;
                    source = "mod.json sibling of disk candidate";
                    return ver;
                }
            }
            if (logVersions != null)
            {
                foreach (JObject row in logVersions.OfType<JObject>())
                {
                    string name = row["name"] != null ? row["name"].ToString() : null;
                    if (name != null && (string.Equals(name, expectedName, StringComparison.Ordinal) || string.Equals(name, expectedName, StringComparison.OrdinalIgnoreCase)))
                    {
                        source = row["source"] != null ? row["source"].ToString() : "Logs/Modding.log";
                        return row["version"] != null ? row["version"].ToString() : null;
                    }
                }
            }
            return null;
        }

        private static JObject ModContractsEvaluate(string manifestJson, string probeJson)
        {
            string now = ModContractsNow();
            string manifestSha = ModContractsSha256Text(manifestJson);
            JObject manifest = null;
            try
            {
                manifest = JObject.Parse(manifestJson ?? "");
            }
            catch (Exception e)
            {
                return ModContractsInvalidPayload("invalid manifest JSON: " + e.Message, manifestSha, now);
            }
            if (manifest == null || !string.Equals(manifest["schema"] != null ? manifest["schema"].ToString() : null, kModManifestSchema, StringComparison.Ordinal))
            {
                return ModContractsInvalidPayload("manifest schema must be exact '" + kModManifestSchema + "'", manifestSha, now);
            }
            if (!(manifest["adapters"] is JArray))
            {
                return ModContractsInvalidPayload("manifest has no adapters[] array", manifestSha, now);
            }
            JObject probe = null;
            try
            {
                probe = JObject.Parse(probeJson ?? "{}");
            }
            catch (Exception e)
            {
                probe = new JObject();
                probe["probeStatus"] = "error";
                probe["probeErrors"] = new JArray("invalid probe JSON: " + e.Message);
            }
            string probeStatus = probe["probeStatus"] != null ? probe["probeStatus"].ToString() : "error";
            bool probeFailed = !string.Equals(probeStatus, "ok", StringComparison.Ordinal);
            string actualGame = probe["gameVersionFull"] != null && probe["gameVersionFull"].Type != JTokenType.Null ? probe["gameVersionFull"].ToString() : null;
            string actualGameSource = probe["gameVersionSource"] != null && probe["gameVersionSource"].Type != JTokenType.Null ? probe["gameVersionSource"].ToString() : null;
            string expectedGame = manifest["gameVersion"] is JObject && manifest["gameVersion"]["testedFull"] != null ? manifest["gameVersion"]["testedFull"].ToString() : null;
            bool gameMatches = expectedGame != null && actualGame != null && string.Equals(expectedGame, actualGame, StringComparison.Ordinal);
            JObject identityPolicyIn = manifest["identityPolicy"] as JObject;
            bool allowUnverified = kModContractsAllowUnverifiedReads;
            if (identityPolicyIn != null && identityPolicyIn["allowUnverifiedReadsDefault"] != null)
            {
                try
                {
                    bool policyValue = identityPolicyIn["allowUnverifiedReadsDefault"].Value<bool>();
                    allowUnverified = kModContractsAllowUnverifiedReads && policyValue;
                }
                catch { }
            }
            JArray loadedAll = probe["loadedAssemblies"] as JArray ?? new JArray();
            JObject diskAll = probe["diskFiles"] as JObject ?? new JObject();
            JArray logVersions = probe["moddingLogVersions"] as JArray ?? new JArray();
            JObject actualDigests = probe["actualCapabilityDigests"] as JObject ?? new JObject();
            string probeTimeUtc = probe["probeTimeUtc"] != null ? probe["probeTimeUtc"].ToString() : null;

            var warnings = new List<string>();
            warnings.Add(kModContractsEnforcementNote);
            if (probeFailed)
            {
                warnings.Add("contract probe failed: " + (probe["probeErrors"] != null ? probe["probeErrors"].ToString(Newtonsoft.Json.Formatting.None) : "unknown probe error"));
            }
            if (!gameMatches)
            {
                warnings.Add("current game version does not exactly equal manifest gameVersion.testedFull (expected='" + (expectedGame ?? "<null>") + "', actual='" + (actualGame ?? "<null>") + "')");
            }

            var adaptersOut = new JArray();
            int supportedCount = 0, unverifiedCount = 0, incompatibleCount = 0, disabledCount = 0;
            var writesEnabled = new JArray();
            var readsAllowedUnverified = new JArray();
            var incompatibleKeys = new JArray();
            JArray adaptersIn = (JArray)manifest["adapters"];

            foreach (JObject adapter in adaptersIn.OfType<JObject>())
            {
                string key = adapter["key"] != null ? adapter["key"].ToString() : null;
                string displayName = adapter["displayName"] != null ? adapter["displayName"].ToString() : key;
                string decision = adapter["decision"] != null ? adapter["decision"].ToString() : null;
                bool implemented = adapter["implemented"] != null && adapter["implemented"].Type == JTokenType.Boolean && adapter["implemented"].Value<bool>();
                bool enabledByDefault = adapter["enabledByDefault"] != null && adapter["enabledByDefault"].Type == JTokenType.Boolean && adapter["enabledByDefault"].Value<bool>();
                string manifestAdapterStatus = adapter["status"] != null ? adapter["status"].ToString() : null;
                string decisionLower = decision != null ? decision.ToLowerInvariant() : "";
                bool manifestDisabled = !implemented || !enabledByDefault || string.Equals(manifestAdapterStatus, "disabled", StringComparison.OrdinalIgnoreCase)
                    || decisionLower.StartsWith("deferred", StringComparison.Ordinal) || decisionLower.StartsWith("manual_only", StringComparison.Ordinal) || decisionLower.StartsWith("rejected", StringComparison.Ordinal);

                var checks = new JArray();
                var statusReasons = new List<string>();
                var hardCodes = new List<string>();
                var expectedMods = new JArray();
                var expectedDeps = new JArray();
                var actualMods = new JArray();
                var actualDeps = new JArray();
                string effectiveTestedGame = adapter["testedGameVersion"] != null ? adapter["testedGameVersion"].ToString() : expectedGame;
                JArray endpointsRead = adapter["endpoints"] is JObject && adapter["endpoints"]["read"] is JArray ? (JArray)adapter["endpoints"]["read"] : new JArray();
                JArray endpointsWrite = adapter["endpoints"] is JObject && adapter["endpoints"]["write"] is JArray ? (JArray)adapter["endpoints"]["write"] : new JArray();
                JObject verification = adapter["verification"] as JObject;
                string verificationStatus = verification != null && verification["status"] != null ? verification["status"].ToString() : null;
                JArray nativeAlternatives = adapter["fallback"] is JObject && adapter["fallback"]["nativeCoreRoutes"] is JArray ? (JArray)adapter["fallback"]["nativeCoreRoutes"] : new JArray();
                JArray testedMods = adapter["testedMods"] as JArray ?? new JArray();
                JArray dependencies = adapter["dependencies"] as JArray ?? new JArray();

                string status;
                string reasonCode = null;
                bool reads = false;
                bool writes = false;
                string readsPolicy = "blocked";
                int? blockedHttpStatus = null;
                string blockedCode = null;
                string fpContractVersion = null;
                string fpAlgorithm = null;
                string fpExpectedDigest = null;
                string fpActualDigest = null;
                string fpStatus = "not_evaluated";
                var actualAssemblyContract = new JObject();
                string assemblyContractTopSummary = null;

                if (manifestDisabled)
                {
                    status = "disabled";
                    reasonCode = adapter["reasonCode"] != null ? adapter["reasonCode"].ToString() : "ADAPTER_DISABLED";
                    checks.Add(ModContractsCheck("adapter_enabled", false, "implemented=true,enabledByDefault=true", "disabled in manifest", reasonCode, "adapter is disabled/deferred in the manifest; not probed"));
                    if (adapter["statusReasons"] is JArray)
                    {
                        foreach (JToken t in (JArray)adapter["statusReasons"]) statusReasons.Add(t.ToString());
                    }
                    else statusReasons.Add(reasonCode);
                    reads = false;
                    writes = false;
                    readsPolicy = "blocked";
                    blockedHttpStatus = null;
                    blockedCode = reasonCode;
                    fpStatus = "not_evaluated";
                    var disabledExpected = new JObject();
                    disabledExpected["gameVersion"] = effectiveTestedGame;
                    disabledExpected["mods"] = new JArray();
                    disabledExpected["dependencies"] = new JArray();
                    disabledExpected["contractVersion"] = null;
                    disabledExpected["fingerprint"] = new JObject { ["algorithm"] = null, ["expectedDigest"] = null };
                    disabledExpected["endpoints"] = adapter["endpoints"] != null ? adapter["endpoints"].DeepClone() : new JObject { ["read"] = new JArray(), ["write"] = new JArray() };
                    disabledExpected["capabilities"] = adapter["capabilities"] != null ? adapter["capabilities"].DeepClone() : new JArray();
                    var disabledActual = new JObject();
                    disabledActual["observedAt"] = now;
                    disabledActual["note"] = "adapter disabled in manifest; no Mod probing performed";
                    disabledActual["mods"] = new JArray();
                    disabledActual["dependencies"] = new JArray();
                    var disabledFp = new JObject();
                    disabledFp["contractVersion"] = null;
                    disabledFp["algorithm"] = null;
                    disabledFp["expectedDigest"] = null;
                    disabledFp["actualDigest"] = null;
                    disabledFp["digestComputedAt"] = null;
                    disabledFp["status"] = "not_evaluated";
                    disabledFp["evaluateMs"] = 0;
                    disabledCount++;
                    adaptersOut.Add(ModContractsBuildAdapterPayload(key, displayName, decision, status, false, false, reasonCode, statusReasons, disabledExpected, disabledActual, checks, disabledFp, endpointsRead, endpointsWrite, nativeAlternatives, "disabled in manifest", adapter["license"], verification, now, probeFailed, allowUnverified));
                    continue;
                }

                checks.Add(ModContractsCheck("adapter_enabled", true, "implemented=true,enabledByDefault=true", "enabled", null));
                bool anyNotLoaded = false;
                bool anyHardFail = false;
                bool anySoftUnverified = false;
                bool fingerprintExpectedSeen = false;
                bool fingerprintMatchSeen = false;
                if (probeFailed)
                {
                    anyHardFail = true;
                    checks.Add(ModContractsCheck("probe", false, "probeStatus=ok", probeStatus, "MOD_CONTRACT_PROBE_FAILED", probe["probeErrors"] != null ? probe["probeErrors"].ToString() : null));
                    hardCodes.Add("MOD_CONTRACT_PROBE_FAILED");
                }
                if (testedMods.Count == 0)
                {
                    anyHardFail = true;
                    checks.Add(ModContractsCheck("tested_mods", false, "at least one testedMods entry", 0, "MOD_CONTRACT_PROBE_FAILED", "enabled adapter has no testedMods; fail-closed"));
                    hardCodes.Add("MOD_CONTRACT_PROBE_FAILED");
                }

                foreach (JObject mod in testedMods.OfType<JObject>())
                {
                    string id = mod["id"] != null ? mod["id"].ToString() : null;
                    string name = mod["name"] != null ? mod["name"].ToString() : null;
                    string expectedModVersion = mod["modVersion"] != null ? mod["modVersion"].ToString() : null;
                    string asmName = mod["assemblyName"] != null ? mod["assemblyName"].ToString() : null;
                    string expectedAsmVersion = mod["assemblyVersion"] != null ? mod["assemblyVersion"].ToString() : null;
                    string expectedInfo = mod["informationalVersion"] != null ? mod["informationalVersion"].ToString() : null;
                    string expectedFileVersion = mod["fileVersion"] != null ? mod["fileVersion"].ToString() : null;
                    string expectedProductVersion = mod["productVersion"] != null ? mod["productVersion"].ToString() : null;
                    string expectedSha = mod["sha256"] != null ? mod["sha256"].ToString().ToLowerInvariant() : null;
                    long expectedBytes = mod["bytes"] != null ? mod["bytes"].Value<long>() : -1L;
                    expectedMods.Add(new JObject
                    {
                        ["id"] = id, ["name"] = name, ["modVersion"] = expectedModVersion, ["assemblyName"] = asmName,
                        ["assemblyVersion"] = expectedAsmVersion, ["informationalVersion"] = expectedInfo,
                        ["fileVersion"] = expectedFileVersion, ["productVersion"] = expectedProductVersion,
                        ["bytes"] = expectedBytes, ["sha256"] = expectedSha,
                    });

                    var modActual = new JObject();
                    modActual["id"] = id;
                    modActual["assemblyName"] = asmName;
                    List<JObject> loadedMatches = loadedAll.OfType<JObject>().Where(a => string.Equals(a["simpleName"] != null ? a["simpleName"].ToString() : null, asmName, StringComparison.Ordinal)).ToList();
                    var loadedJson = new JArray();
                    foreach (JObject la in loadedMatches)
                    {
                        loadedJson.Add(new JObject
                        {
                            ["simpleName"] = la["simpleName"], ["version"] = la["version"], ["informationalVersion"] = la["informationalVersion"],
                            ["fileVersion"] = la["fileVersion"], ["productVersion"] = la["productVersion"], ["location"] = la["location"],
                            ["dynamic"] = la["dynamic"], ["mvid"] = la["mvid"],
                        });
                    }
                    modActual["loaded"] = loadedJson;
                    modActual["matchedLoadedAssemblies"] = loadedMatches.Count;
                    JArray candidates = diskAll[asmName + ".dll"] as JArray ?? new JArray();
                    ModContractsDiskResult disk = ModContractsCheckDisk(candidates, expectedSha, expectedBytes);
                    var diskJson = new JObject();
                    diskJson["expectedSha256"] = expectedSha;
                    diskJson["expectedBytes"] = expectedBytes;
                    diskJson["candidates"] = disk.CandidatesJson;
                    diskJson["resolvedPath"] = disk.Resolved != null && disk.Resolved["path"] != null ? (JToken)disk.Resolved["path"].DeepClone() : JValue.CreateNull();
                    diskJson["resolvedSha256"] = disk.Resolved != null && disk.Resolved["sha256"] != null ? (JToken)disk.Resolved["sha256"].DeepClone() : JValue.CreateNull();
                    diskJson["bytes"] = disk.Resolved != null && disk.Resolved["bytes"] != null ? (JToken)disk.Resolved["bytes"].DeepClone() : JValue.CreateNull();
                    diskJson["mtimeUtc"] = disk.Resolved != null && disk.Resolved["mtimeUtc"] != null ? (JToken)disk.Resolved["mtimeUtc"].DeepClone() : JValue.CreateNull();
                    modActual["disk"] = diskJson;

                    string evidenceVersion = ModContractsActualDisplayVersion(candidates, logVersions, id, name, out string evidenceSource);
                    modActual["modVersionEvidence"] = new JObject { ["version"] = evidenceVersion, ["source"] = evidenceSource };

                    if (loadedMatches.Count == 0)
                    {
                        anyNotLoaded = true;
                        checks.Add(ModContractsCheck("mod_loaded", false, asmName, 0, "MOD_NOT_LOADED", "main Mod assembly is not loaded in this process"));
                        statusReasons.Add("MOD_NOT_LOADED: " + displayName + " assembly " + asmName + " not loaded");
                        actualMods.Add(modActual);
                        continue;
                    }
                    if (loadedMatches.Count > 1)
                    {
                        anyHardFail = true;
                        checks.Add(ModContractsCheck("mod_loaded", false, "exactly one loaded assembly named " + asmName, loadedMatches.Count, "MOD_PROBE_AMBIGUOUS", "multiple loaded assemblies share the main simple name; refusing to guess"));
                        hardCodes.Add("MOD_PROBE_AMBIGUOUS");
                        statusReasons.Add("MOD_PROBE_AMBIGUOUS: multiple loaded assemblies named " + asmName);
                    }
                    else
                    {
                        checks.Add(ModContractsCheck("mod_loaded", true, asmName, 1, null));
                    }
                    JObject loaded = loadedMatches[0];
                    string actualAsmVersion = loaded["version"] != null && loaded["version"].Type != JTokenType.Null ? loaded["version"].ToString() : null;
                    string actualInfo = loaded["informationalVersion"] != null && loaded["informationalVersion"].Type != JTokenType.Null ? loaded["informationalVersion"].ToString() : null;
                    string actualFileVersion = loaded["fileVersion"] != null && loaded["fileVersion"].Type != JTokenType.Null ? loaded["fileVersion"].ToString() : null;
                    string actualProductVersion = loaded["productVersion"] != null && loaded["productVersion"].Type != JTokenType.Null ? loaded["productVersion"].ToString() : null;
                    if (string.IsNullOrEmpty(actualFileVersion) && disk.Resolved != null && disk.Resolved["fileVersion"] != null) actualFileVersion = disk.Resolved["fileVersion"].ToString();
                    if (string.IsNullOrEmpty(actualProductVersion) && disk.Resolved != null && disk.Resolved["productVersion"] != null) actualProductVersion = disk.Resolved["productVersion"].ToString();

                    bool modVersionPass = evidenceVersion != null && expectedModVersion != null && string.Equals(evidenceVersion, expectedModVersion, StringComparison.Ordinal);
                    checks.Add(ModContractsCheck("mod_version", modVersionPass, expectedModVersion, evidenceVersion, modVersionPass ? null : "MOD_VERSION_UNSUPPORTED",
                        evidenceVersion == null ? "no mod.json or Modding.log display-version evidence found (exact modVersion cannot be confirmed)" : "source=" + evidenceSource + "; ordinal exact equality only"));
                    if (!modVersionPass) { anyHardFail = true; hardCodes.Add("MOD_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_VERSION_UNSUPPORTED: " + asmName + " display version expected '" + expectedModVersion + "' actual '" + (evidenceVersion ?? "<unavailable>") + "'"); }

                    bool asmVersionPass = expectedAsmVersion != null && actualAsmVersion != null && string.Equals(actualAsmVersion, expectedAsmVersion, StringComparison.Ordinal);
                    checks.Add(ModContractsCheck("assembly_version", asmVersionPass, expectedAsmVersion, actualAsmVersion, asmVersionPass ? null : "MOD_VERSION_UNSUPPORTED", "ordinal exact equality"));
                    if (!asmVersionPass) { anyHardFail = true; hardCodes.Add("MOD_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_VERSION_UNSUPPORTED: " + asmName + " AssemblyVersion expected '" + expectedAsmVersion + "' actual '" + (actualAsmVersion ?? "<null>") + "'"); }

                    bool infoPass = expectedInfo != null && actualInfo != null && string.Equals(actualInfo, expectedInfo, StringComparison.Ordinal);
                    checks.Add(ModContractsCheck("informational_version", infoPass, expectedInfo, actualInfo, infoPass ? null : "MOD_VERSION_UNSUPPORTED", "full InformationalVersion string ordinal exact equality (never prefix/truncate)"));
                    if (!infoPass) { anyHardFail = true; hardCodes.Add("MOD_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_VERSION_UNSUPPORTED: " + asmName + " InformationalVersion expected '" + expectedInfo + "' actual '" + (actualInfo ?? "<null>") + "'"); }

                    if (!string.IsNullOrEmpty(expectedFileVersion))
                    {
                        bool? filePass = actualFileVersion != null ? (bool?)string.Equals(actualFileVersion, expectedFileVersion, StringComparison.Ordinal) : null;
                        checks.Add(ModContractsCheck("file_version", filePass, expectedFileVersion, actualFileVersion, filePass == true ? null : (filePass == false ? "MOD_VERSION_UNSUPPORTED" : null), "auxiliary metadata check; unavailable actual is not treated as a pass"));
                        if (filePass == false) { anyHardFail = true; hardCodes.Add("MOD_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_VERSION_UNSUPPORTED: " + asmName + " FileVersion expected '" + expectedFileVersion + "' actual '" + actualFileVersion + "'"); }
                    }
                    if (!string.IsNullOrEmpty(expectedProductVersion))
                    {
                        bool? productPass = actualProductVersion != null ? (bool?)string.Equals(actualProductVersion, expectedProductVersion, StringComparison.Ordinal) : null;
                        checks.Add(ModContractsCheck("product_version", productPass, expectedProductVersion, actualProductVersion, productPass == true ? null : (productPass == false ? "MOD_VERSION_UNSUPPORTED" : null), "auxiliary metadata check; unavailable actual is not treated as a pass"));
                        if (productPass == false) { anyHardFail = true; hardCodes.Add("MOD_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_VERSION_UNSUPPORTED: " + asmName + " ProductVersion expected '" + expectedProductVersion + "' actual '" + actualProductVersion + "'"); }
                    }

                    bool shaPass = disk.Pass;
                    checks.Add(ModContractsCheck("sha256", shaPass, new JObject { ["sha256"] = expectedSha, ["bytes"] = expectedBytes }, new JObject { ["resolvedPath"] = diskJson["resolvedPath"], ["resolvedSha256"] = diskJson["resolvedSha256"], ["candidateCount"] = candidates.Count }, shaPass ? null : disk.Code, disk.Detail));
                    if (!shaPass) { anyHardFail = true; hardCodes.Add(disk.Code); statusReasons.Add(disk.Code + ": " + asmName + " " + disk.Detail); }

                    // ---- assembly contract: requiredTypes must all exist in the loaded main assembly ----
                    JArray requiredTypes = mod["assemblyContract"] is JObject ? mod["assemblyContract"]["requiredTypes"] as JArray : null;
                    var found = new JArray();
                    var missing = new JArray();
                    bool typesReadable = loaded["typesReadable"] != null && loaded["typesReadable"].Type == JTokenType.Boolean && loaded["typesReadable"].Value<bool>();
                    var typeNameSet = new HashSet<string>(StringComparer.Ordinal);
                    if (loaded["typeNames"] is JArray)
                    {
                        foreach (JToken t in (JArray)loaded["typeNames"]) typeNameSet.Add(t.ToString());
                    }
                    if (requiredTypes != null)
                    {
                        foreach (JToken rt in requiredTypes)
                        {
                            string typeName = rt.ToString();
                            if (typeNameSet.Contains(typeName)) found.Add(typeName); else missing.Add(typeName);
                        }
                    }
                    bool contractPass = requiredTypes != null && typesReadable && missing.Count == 0;
                    string contractCode = contractPass ? null : (!typesReadable ? "MOD_CONTRACT_PROBE_FAILED" : "MOD_ASSEMBLY_CONTRACT_MISMATCH");
                    string contractDetail = requiredTypes == null ? "manifest testedMod has no assemblyContract.requiredTypes (fail-closed)"
                        : (!typesReadable ? "loaded assembly type metadata could not be read completely" : (missing.Count > 0 ? "missing required types: " + missing.ToString(Newtonsoft.Json.Formatting.None) : "all required types present"));
                    checks.Add(ModContractsCheck("assembly_contract", contractPass, requiredTypes != null ? (object)requiredTypes : null, new JObject { ["requiredTypesFound"] = found, ["requiredTypesMissing"] = missing, ["typesReadable"] = typesReadable }, contractCode, contractDetail));
                    if (!contractPass) { anyHardFail = true; hardCodes.Add(contractCode); statusReasons.Add(contractCode + ": " + asmName + " " + contractDetail); }
                    actualAssemblyContract = new JObject { ["requiredTypesFound"] = found, ["requiredTypesMissing"] = missing, ["typesReadable"] = typesReadable };
                    assemblyContractTopSummary = contractDetail;
                    modActual["assemblyContract"] = actualAssemblyContract.DeepClone();

                    // ---- capability fingerprint (expectedDigest null => not captured / unverified, never supported) ----
                    JObject fp = mod["capabilityFingerprint"] as JObject;
                    string algorithm = fp != null && fp["algorithm"] != null ? fp["algorithm"].ToString() : null;
                    string contractVersion = fp != null && fp["contractVersion"] != null ? fp["contractVersion"].ToString() : null;
                    string expectedDigest = fp != null && fp["expectedDigest"] != null && fp["expectedDigest"].Type != JTokenType.Null && !string.IsNullOrWhiteSpace(fp["expectedDigest"].ToString())
                        ? fp["expectedDigest"].ToString().ToLowerInvariant() : null;
                    string actualDigest = actualDigests[key] != null && actualDigests[key].Type != JTokenType.Null && !string.IsNullOrWhiteSpace(actualDigests[key].ToString())
                        ? actualDigests[key].ToString().ToLowerInvariant() : null;
                    fpContractVersion = contractVersion;
                    fpAlgorithm = algorithm;
                    fpExpectedDigest = expectedDigest;
                    fpActualDigest = actualDigest;
                    bool fpPass;
                    string fpCode;
                    string fpDetail;
                    if (expectedDigest == null)
                    {
                        fingerprintExpectedSeen = true;
                        fpPass = false;
                        fpCode = "MOD_CAPABILITY_UNVERIFIED";
                        fpDetail = "expectedDigest is null (fingerprint not yet captured/signed off); runtime actualDigest is not computed in phase1; capability remains unverified";
                        fpStatus = "not_captured";
                        anySoftUnverified = true;
                        // pass null (not executed / not captured), code tells why this is not supported
                        checks.Add(ModContractsCheck("capability_fingerprint", null, new JObject { ["algorithm"] = algorithm, ["contractVersion"] = contractVersion, ["expectedDigest"] = null }, new JObject { ["algorithm"] = algorithm, ["actualDigest"] = actualDigest }, fpCode, fpDetail));
                    }
                    else
                    {
                        fingerprintExpectedSeen = true;
                        bool validExpected = ModContractsIsSha256Hex(expectedDigest);
                        fpPass = validExpected && actualDigest != null && string.Equals(actualDigest, expectedDigest, StringComparison.Ordinal);
                        fpCode = fpPass ? null : "MOD_FINGERPRINT_MISMATCH";
                        fpDetail = !validExpected ? "expectedDigest is not 64 lowercase hex (contract invalid)"
                            : (actualDigest == null ? "expectedDigest is present but no actual capability digest was captured/computed" : (fpPass ? "actualDigest exactly equals expectedDigest" : "actualDigest differs from expectedDigest"));
                        fpStatus = fpPass ? "match" : "mismatch";
                        if (fpPass) fingerprintMatchSeen = true; else { anyHardFail = true; hardCodes.Add("MOD_FINGERPRINT_MISMATCH"); statusReasons.Add("MOD_FINGERPRINT_MISMATCH: " + asmName + " " + fpDetail); }
                        checks.Add(ModContractsCheck("capability_fingerprint", fpPass, new JObject { ["algorithm"] = algorithm, ["contractVersion"] = contractVersion, ["expectedDigest"] = expectedDigest }, new JObject { ["algorithm"] = algorithm, ["actualDigest"] = actualDigest }, fpCode, fpDetail));
                    }
                    actualMods.Add(modActual);
                }

                // ---- dependencies (exact assemblyVersion/infoVersion/hash; missing/mismatch fail-closed) ----
                foreach (JObject dep in dependencies.OfType<JObject>())
                {
                    string depName = dep["name"] != null ? dep["name"].ToString() : (dep["assemblyName"] != null ? dep["assemblyName"].ToString() : null);
                    string depAsm = dep["assemblyName"] != null ? dep["assemblyName"].ToString() : depName;
                    string depAsmVersion = dep["assemblyVersion"] != null ? dep["assemblyVersion"].ToString() : null;
                    string depInfo = dep["informationalVersion"] != null ? dep["informationalVersion"].ToString() : null;
                    string depSha = dep["sha256"] != null ? dep["sha256"].ToString().ToLowerInvariant() : null;
                    long depBytes = dep["bytes"] != null ? dep["bytes"].Value<long>() : -1L;
                    expectedDeps.Add(new JObject { ["name"] = depName, ["assemblyName"] = depAsm, ["version"] = dep["version"], ["assemblyVersion"] = depAsmVersion, ["informationalVersion"] = depInfo, ["bytes"] = depBytes, ["sha256"] = depSha, ["required"] = dep["required"] });
                    var depActual = new JObject();
                    depActual["assemblyName"] = depAsm;
                    List<JObject> depLoaded = loadedAll.OfType<JObject>().Where(a => string.Equals(a["simpleName"] != null ? a["simpleName"].ToString() : null, depAsm, StringComparison.Ordinal)).ToList();
                    var depLoadedJson = new JArray();
                    foreach (JObject la in depLoaded) depLoadedJson.Add(new JObject { ["simpleName"] = la["simpleName"], ["version"] = la["version"], ["informationalVersion"] = la["informationalVersion"], ["location"] = la["location"] });
                    depActual["loaded"] = depLoadedJson;
                    depActual["matchedLoadedAssemblies"] = depLoaded.Count;
                    JArray depCands = diskAll[depAsm + ".dll"] as JArray ?? new JArray();
                    ModContractsDiskResult depDisk = ModContractsCheckDisk(depCands, depSha, depBytes);
                    depActual["disk"] = new JObject { ["expectedSha256"] = depSha, ["expectedBytes"] = depBytes, ["candidates"] = depDisk.CandidatesJson, ["resolvedPath"] = depDisk.Resolved != null ? depDisk.Resolved["path"] : null, ["resolvedSha256"] = depDisk.Resolved != null ? depDisk.Resolved["sha256"] : null };
                    string depCheckId = "dependency:" + depAsm;
                    bool depFailedHard = false;
                    if (depLoaded.Count == 0)
                    {
                        depFailedHard = true;
                        checks.Add(ModContractsCheck(depCheckId, false, "loaded " + depAsm, 0, "MOD_DEPENDENCY_MISMATCH", "required dependency assembly is not loaded"));
                        anyHardFail = true; hardCodes.Add("MOD_DEPENDENCY_MISMATCH"); statusReasons.Add("MOD_DEPENDENCY_MISMATCH: dependency " + depAsm + " not loaded");
                    }
                    else if (depLoaded.Count > 1)
                    {
                        depFailedHard = true;
                        checks.Add(ModContractsCheck(depCheckId, false, "exactly one loaded " + depAsm, depLoaded.Count, "MOD_PROBE_AMBIGUOUS", "multiple loaded assemblies share dependency simple name"));
                        anyHardFail = true; hardCodes.Add("MOD_PROBE_AMBIGUOUS"); statusReasons.Add("MOD_PROBE_AMBIGUOUS: dependency " + depAsm + " loaded " + depLoaded.Count + " times");
                    }
                    else
                    {
                        JObject dl = depLoaded[0];
                        string av = dl["version"] != null && dl["version"].Type != JTokenType.Null ? dl["version"].ToString() : null;
                        string iv = dl["informationalVersion"] != null && dl["informationalVersion"].Type != JTokenType.Null ? dl["informationalVersion"].ToString() : null;
                        bool avOk = depAsmVersion == null || (av != null && string.Equals(av, depAsmVersion, StringComparison.Ordinal));
                        bool ivOk = depInfo == null || (iv != null && string.Equals(iv, depInfo, StringComparison.Ordinal));
                        checks.Add(ModContractsCheck(depCheckId + ":version", avOk && ivOk, new JObject { ["assemblyVersion"] = depAsmVersion, ["informationalVersion"] = depInfo }, new JObject { ["assemblyVersion"] = av, ["informationalVersion"] = iv }, (avOk && ivOk) ? null : "MOD_DEPENDENCY_MISMATCH", "dependency version strings checked with ordinal exact equality"));
                        if (!(avOk && ivOk)) { depFailedHard = true; anyHardFail = true; hardCodes.Add("MOD_DEPENDENCY_MISMATCH"); statusReasons.Add("MOD_DEPENDENCY_MISMATCH: dependency " + depAsm + " version expected " + depAsmVersion + "/" + depInfo + " actual " + av + "/" + iv); }
                    }
                    bool depShaPass = depDisk.Pass;
                    string depCode = depShaPass ? null : (depDisk.Code == "MOD_PROBE_AMBIGUOUS" ? "MOD_PROBE_AMBIGUOUS" : (depDisk.Code == "MOD_CONTRACT_PROBE_FAILED" ? "MOD_CONTRACT_PROBE_FAILED" : "MOD_DEPENDENCY_MISMATCH"));
                    checks.Add(ModContractsCheck(depCheckId + ":sha256", depShaPass, new JObject { ["sha256"] = depSha, ["bytes"] = depBytes }, new JObject { ["resolvedPath"] = depDisk.Resolved != null ? depDisk.Resolved["path"] : null, ["resolvedSha256"] = depDisk.Resolved != null ? depDisk.Resolved["sha256"] : null, ["candidateCount"] = depCands.Count }, depCode, depDisk.Detail));
                    if (!depShaPass) { depFailedHard = true; anyHardFail = true; hardCodes.Add(depCode); statusReasons.Add(depCode + ": dependency " + depAsm + " " + depDisk.Detail); }
                    depActual["pass"] = !depFailedHard;
                    actualDeps.Add(depActual);
                }

                // ---- game version exact ----
                bool adapterGamePass = effectiveTestedGame != null && actualGame != null && string.Equals(actualGame, effectiveTestedGame, StringComparison.Ordinal);
                checks.Add(ModContractsCheck("game_version", adapterGamePass, effectiveTestedGame, actualGame, adapterGamePass ? null : "MOD_GAME_VERSION_UNSUPPORTED", "full version string ordinal exact equality (source=" + (actualGameSource ?? "<null>") + ")"));
                if (!adapterGamePass) { anyHardFail = true; hardCodes.Add("MOD_GAME_VERSION_UNSUPPORTED"); statusReasons.Add("MOD_GAME_VERSION_UNSUPPORTED: expected '" + effectiveTestedGame + "' actual '" + (actualGame ?? "<null>") + "'"); }

                // ---- verification sign-off ----
                bool verified = string.Equals(verificationStatus, "verified", StringComparison.Ordinal);
                checks.Add(ModContractsCheck("evidence_verified", verified, "verification.status=verified", verificationStatus ?? "<missing>", verified ? null : "MOD_CAPABILITY_UNVERIFIED", "verification evidence sign-off required before supported"));
                if (!verified)
                {
                    anySoftUnverified = true;
                    statusReasons.Add("MOD_CAPABILITY_UNVERIFIED: verification.status='" + (verificationStatus ?? "<missing>") + "' (not signed off)");
                }

                // ---- final status / primary reason (deterministic severity order) ----
                if (anyHardFail)
                {
                    status = "incompatible";
                    string[] priority = { "MOD_CONTRACT_PROBE_FAILED", "MOD_PROBE_AMBIGUOUS", "MOD_VERSION_UNSUPPORTED", "MOD_SHA256_MISMATCH", "MOD_DEPENDENCY_MISMATCH", "MOD_GAME_VERSION_UNSUPPORTED", "MOD_ASSEMBLY_CONTRACT_MISMATCH", "MOD_FINGERPRINT_MISMATCH" };
                    foreach (string code in priority) { if (hardCodes.Contains(code)) { reasonCode = code; break; } }
                    if (reasonCode == null) reasonCode = "MOD_VERSION_UNSUPPORTED";
                    reads = false; writes = false; readsPolicy = "blocked";
                    blockedHttpStatus = reasonCode == "MOD_CONTRACT_PROBE_FAILED" ? 503 : 409;
                    blockedCode = reasonCode;
                    incompatibleCount++;
                    incompatibleKeys.Add(key);
                    warnings.Add(displayName + ": status incompatible (" + reasonCode + ") — target contract would block reads+writes; phase1 only reports this, nothing is enforced");
                }
                else if (anyNotLoaded)
                {
                    status = "disabled";
                    reasonCode = "MOD_NOT_LOADED";
                    reads = false; writes = false; readsPolicy = "blocked";
                    blockedHttpStatus = 503;
                    blockedCode = "MOD_NOT_LOADED";
                    disabledCount++;
                    warnings.Add(displayName + ": main Mod assembly not loaded (disabled, MOD_NOT_LOADED)");
                }
                else if (anySoftUnverified || !fingerprintExpectedSeen || !fingerprintMatchSeen || !verified)
                {
                    status = "unverified";
                    reasonCode = "MOD_CAPABILITY_UNVERIFIED";
                    reads = allowUnverified;
                    writes = false;
                    readsPolicy = reads ? "allowed_unverified" : "blocked";
                    blockedHttpStatus = 409;
                    blockedCode = "MOD_CAPABILITY_UNVERIFIED";
                    unverifiedCount++;
                    if (reads) readsAllowedUnverified.Add(key);
                    warnings.Add(displayName + ": identity/contract checks match but capability fingerprint or verification sign-off is not complete: status unverified; target-design writes blocked, reads " + readsPolicy + " (phase1 diagnostic only — NOT enforced)");
                }
                else
                {
                    status = "supported";
                    reasonCode = null;
                    reads = true; writes = true; readsPolicy = "allowed";
                    blockedHttpStatus = null; blockedCode = null;
                    supportedCount++;
                    writesEnabled.Add(key);
                }

                var fpObject = new JObject();
                fpObject["contractVersion"] = fpContractVersion;
                fpObject["algorithm"] = fpAlgorithm;
                fpObject["expectedDigest"] = fpExpectedDigest != null ? (JToken)new JValue(fpExpectedDigest) : JValue.CreateNull();
                fpObject["actualDigest"] = fpActualDigest != null ? (JToken)new JValue(fpActualDigest) : JValue.CreateNull();
                fpObject["digestComputedAt"] = fpActualDigest != null ? (JToken)new JValue(probeTimeUtc) : JValue.CreateNull();
                fpObject["status"] = fpStatus;
                fpObject["evaluateMs"] = 0;
                fpObject["collectorImplemented"] = false;
                fpObject["note"] = fpExpectedDigest == null ? "expectedDigest null in manifest; fingerprint not captured; no digest invented" : "pure evaluator compared expectedDigest with probe actualDigest";
                var expectedObj = new JObject();
                expectedObj["gameVersion"] = effectiveTestedGame;
                expectedObj["mods"] = expectedMods;
                expectedObj["dependencies"] = expectedDeps;
                expectedObj["contractVersion"] = fpContractVersion;
                expectedObj["fingerprint"] = new JObject { ["algorithm"] = fpAlgorithm, ["expectedDigest"] = fpExpectedDigest != null ? (JToken)new JValue(fpExpectedDigest) : JValue.CreateNull() };
                expectedObj["endpoints"] = adapter["endpoints"] != null ? adapter["endpoints"].DeepClone() : new JObject { ["read"] = new JArray(), ["write"] = new JArray() };
                expectedObj["capabilities"] = adapter["capabilities"] != null ? adapter["capabilities"].DeepClone() : new JArray();

                var actualObj = new JObject();
                actualObj["observedAt"] = now;
                actualObj["game"] = new JObject { ["versionFull"] = actualGame, ["short"] = ModContractsShortVersion(actualGame), ["source"] = actualGameSource };
                actualObj["mods"] = actualMods;
                actualObj["dependencies"] = actualDeps;
                actualObj["assemblyContract"] = actualAssemblyContract;
                actualObj["fingerprint"] = new JObject { ["algorithm"] = fpAlgorithm, ["actualDigest"] = fpActualDigest != null ? (JToken)new JValue(fpActualDigest) : JValue.CreateNull(), ["durationMs"] = 0, ["captured"] = fpActualDigest != null };
                if (actualAssemblyContract != null && actualAssemblyContract["requiredTypesMissing"] is JArray && ((JArray)actualAssemblyContract["requiredTypesMissing"]).Count > 0)
                {
                    actualObj["assemblyContractNote"] = assemblyContractTopSummary;
                }

                var nextActions = new JArray();
                if (status == "unverified") nextActions.Add("Capture cs2mcp-capfp-1 digest via a separately reviewed collector; fill expectedDigest/requiredSurface; rerun contract tests; mark verification.status=verified only with signed evidence.");
                else if (status == "incompatible") nextActions.Add("Do not force or auto-trust this Mod: investigate the failed checks, use Native Core, and restore a known-good backup only through an approved manual rollback.");
                else if (status == "supported") nextActions.Add("Contract checks passed; any future write still requires its own dryRun/confirm/backup/P2 gates (not implemented by t20).");
                else nextActions.Add("No action required; adapter is not enabled/loaded.");
                adaptersOut.Add(ModContractsBuildAdapterPayload(key, displayName, decision, status, reads, writes, reasonCode, statusReasons, expectedObj, actualObj, checks, fpObject, endpointsRead, endpointsWrite, nativeAlternatives, readsPolicy, adapter["license"], verification, now, probeFailed, allowUnverified, nextActions));
            }

            var payload = new JObject();
            payload["ok"] = true;
            payload["schema"] = kModContractsSchema;
            payload["readOnly"] = true;
            payload["generatedAt"] = now;
            payload["cacheControl"] = "no-store";
            payload["manifest"] = new JObject
            {
                ["schema"] = manifest["schema"] != null ? manifest["schema"].ToString() : null,
                ["manifestVersion"] = manifest["manifestVersion"] != null ? manifest["manifestVersion"].ToString() : null,
                ["sha256"] = manifestSha,
                ["loaded"] = true,
                ["source"] = null,
                ["loadedAt"] = now,
            };
            payload["identityPolicy"] = new JObject
            {
                ["versionMatch"] = "exact-string",
                ["hash"] = "sha256-exact-bytes",
                ["requireModVersionExact"] = true,
                ["requireAssemblyVersionExact"] = true,
                ["requireInformationalVersionExact"] = true,
                ["requireAssemblyContract"] = true,
                ["requireCapabilityFingerprint"] = true,
                ["requireGameVersion"] = true,
                ["requireTestedVerification"] = true,
                ["allowPrefix"] = false,
                ["allowPrefixOrRange"] = false,
                ["force"] = false,
                ["forceAllowed"] = false,
                ["allowUnverifiedReads"] = allowUnverified,
            };
            payload["enforcement"] = new JObject
            {
                ["active"] = kModContractsEnforcementActive,
                ["writesEnforced"] = false,
                ["readsEnforced"] = false,
                ["phase"] = "diagnostic-only",
                ["note"] = kModContractsEnforcementNote,
            };
            payload["game"] = new JObject
            {
                ["versionFull"] = actualGame,
                ["short"] = ModContractsShortVersion(actualGame),
                ["source"] = actualGameSource,
                ["testedFull"] = expectedGame,
                ["matchesTested"] = gameMatches,
            };
            payload["adapters"] = adaptersOut;
            JArray registryIn = manifest["nonAdapterRegistry"] as JArray;
            payload["nonAdapterRegistry"] = registryIn != null ? (JArray)registryIn.DeepClone() : new JArray();
            payload["summary"] = new JObject
            {
                ["adaptersTotal"] = adaptersOut.Count,
                ["supported"] = supportedCount,
                ["unverified"] = unverifiedCount,
                ["incompatible"] = incompatibleCount,
                ["disabled"] = disabledCount,
                ["writesEnabled"] = writesEnabled,
                ["readsAllowedUnverified"] = readsAllowedUnverified,
                ["incompatibleAdapters"] = incompatibleKeys,
                ["nativeCoreUnaffected"] = true,
                ["enforcementActive"] = false,
            };
            payload["warnings"] = new JArray(warnings.Select(w => (JToken)new JValue(w)).ToArray());
            payload["errors"] = new JArray();
            return payload;
        }

        private static JObject ModContractsBuildAdapterPayload(
            string key, string displayName, string decision, string status, bool reads, bool writes, string reasonCode,
            List<string> statusReasons, JObject expected, JObject actual, JArray checks, JObject fingerprint,
            JArray endpointsRead, JArray endpointsWrite, JArray nativeAlternatives, string readsPolicy,
            JToken license, JObject verification, string now, bool probeFailed, bool allowUnverified, JArray nextActions = null)
        {
            var adapter = new JObject();
            adapter["key"] = key;
            adapter["displayName"] = displayName;
            adapter["decision"] = decision;
            adapter["status"] = status;
            adapter["ready"] = new JObject { ["reads"] = reads, ["readsPolicy"] = readsPolicy, ["writes"] = writes };
            adapter["reasonCode"] = reasonCode != null ? (JToken)new JValue(reasonCode) : JValue.CreateNull();
            adapter["statusReasons"] = new JArray(statusReasons.Select(s => (JToken)new JValue(s)).ToArray());
            adapter["expected"] = expected;
            adapter["actual"] = actual;
            adapter["checks"] = checks;
            adapter["capabilityFingerprint"] = fingerprint;
            adapter["license"] = license != null ? license.DeepClone() : JValue.CreateNull();

            // testedEndpoints + endpointGates (target contract only; never enforced in phase1)
            var testedRead = new JArray();
            var testedWrite = new JArray();
            var gates = new JArray();
            var readAvailability = status == "supported" || (status == "unverified" && allowUnverified);
            var writeAvailability = status == "supported";
            Action<JArray, string> addEndpoints = (source, cls) =>
            {
                foreach (JObject ep in source.OfType<JObject>())
                {
                    string method = ep["method"] != null ? ep["method"].ToString() : (cls == "read" ? "GET" : "POST");
                    string path = ep["path"] != null ? ep["path"].ToString() : null;
                    if (cls == "read") testedRead.Add(new JObject { ["method"] = method, ["path"] = path, ["tested"] = true });
                    else testedWrite.Add(new JObject { ["method"] = method, ["path"] = path, ["tested"] = true });
                    bool available = cls == "read" ? readAvailability : writeAvailability;
                    int? blockedStatus = null;
                    string gateCode = null;
                    string note;
                    if (available)
                    {
                        note = cls == "read" && status == "unverified" ? "allowed_unverified under target policy (tested read only); phase1 diagnostic — NOT enforced" : "allowed by target contract; phase1 diagnostic — NOT enforced";
                    }
                    else if (status == "unverified")
                    {
                        blockedStatus = cls == "read" ? 503 : 409;
                        gateCode = "MOD_CAPABILITY_UNVERIFIED";
                        note = "target contract: blocked until fingerprint+verification signed off; phase1 diagnostic — NOT enforced";
                    }
                    else if (status == "incompatible")
                    {
                        blockedStatus = reasonCode == "MOD_CONTRACT_PROBE_FAILED" ? 503 : 409;
                        gateCode = reasonCode;
                        note = "target contract: blocked (incompatible); phase1 diagnostic — NOT enforced";
                    }
                    else if (status == "disabled")
                    {
                        blockedStatus = reasonCode == "MOD_NOT_LOADED" ? 503 : null;
                        gateCode = reasonCode ?? "ADAPTER_DISABLED";
                        note = "target contract: adapter disabled/not loaded; phase1 diagnostic — NOT enforced";
                    }
                    else
                    {
                        blockedStatus = 503; gateCode = "MOD_CAPABILITY_UNVERIFIED";
                        note = "target contract: read blocked (allowUnverifiedReads=false); phase1 diagnostic — NOT enforced";
                    }
                    gates.Add(new JObject
                    {
                        ["method"] = method, ["path"] = path, ["class"] = cls, ["available"] = available,
                        ["blockedStatus"] = blockedStatus.HasValue ? (JToken)new JValue(blockedStatus.Value) : JValue.CreateNull(),
                        ["blockedCode"] = gateCode != null ? (JToken)new JValue(gateCode) : JValue.CreateNull(),
                        ["enforcement"] = "diagnostic-only-not-enforced", ["note"] = note,
                    });
                }
            };
            addEndpoints(endpointsRead, "read");
            addEndpoints(endpointsWrite, "write");
            adapter["testedEndpoints"] = new JObject { ["read"] = testedRead, ["write"] = testedWrite };
            adapter["endpointGates"] = gates;

            string gateReads = status == "supported" ? "allowed" : (status == "unverified" && allowUnverified ? "allowed_unverified" : "blocked");
            string gateWrites = status == "supported" ? "allowed" : "blocked";
            string gateBlockedCode = status == "supported" ? null : (status == "disabled" && reasonCode == "ADAPTER_DISABLED" ? "ADAPTER_DISABLED" : reasonCode);
            int? gateBlockedHttp = null;
            if (status == "unverified") gateBlockedHttp = 409;
            else if (status == "incompatible") gateBlockedHttp = reasonCode == "MOD_CONTRACT_PROBE_FAILED" ? 503 : 409;
            else if (status == "disabled" && reasonCode == "MOD_NOT_LOADED") gateBlockedHttp = 503;
            adapter["gate"] = new JObject
            {
                ["reads"] = gateReads,
                ["writes"] = gateWrites,
                ["blockedHttpStatus"] = gateBlockedHttp.HasValue ? (JToken)new JValue(gateBlockedHttp.Value) : JValue.CreateNull(),
                ["blockedCode"] = gateBlockedCode != null ? (JToken)new JValue(gateBlockedCode) : JValue.CreateNull(),
                ["degradeTo"] = "native-core",
                ["nativeCoreRoutesUnaffected"] = true,
                ["nativeAlternatives"] = nativeAlternatives != null ? nativeAlternatives.DeepClone() : new JArray(),
                ["enforcement"] = "diagnostic-only-not-enforced",
                ["note"] = "Target contract only. Phase 1 does not intercept or block any /tte/* or /fiscal/* call.",
            };
            if (nextActions == null)
            {
                nextActions = new JArray();
                if (status == "disabled") nextActions.Add("No action required; adapter is disabled in the manifest.");
            }
            adapter["nextActions"] = nextActions;
            var evidence = new JArray();
            if (verification != null && verification["evidence"] is JArray)
            {
                foreach (JToken t in (JArray)verification["evidence"]) evidence.Add(t.DeepClone());
            }
            adapter["evidence"] = evidence;
            adapter["evaluatedAt"] = now;
            adapter["evaluateDurationMs"] = 0;
            adapter["cache"] = new JObject { ["enabled"] = false, ["note"] = "fresh read-only probe/evaluation per request" };
            return adapter;
        }
    }
}
