# Contributing to CS2 Co-Mayor

Thanks for helping improve CS2 Co-Mayor / Rail Surgeon. This is a research-oriented,
human-in-the-loop toolkit for Cities: Skylines II. Contributions are welcome when they
keep the safety boundaries and evidence standard intact.

## Before you start

- Read [README.md](README.md), [ARCHITECTURE.md](ARCHITECTURE.md) and the relevant API doc.
- Only **Cities: Skylines II 1.7.0f1 on Windows/Steam** is a validated game host. New game
  or Mod versions need new evidence; never assume compatibility.
- Do not open a public issue with save files, account identifiers, tokens, private Mod
  binaries, game DLLs, decompiled proprietary code or unredacted logs. Follow
  [SECURITY.md](SECURITY.md) for vulnerability reports.
- Be respectful and precise. Label proposals as proposals, diagnostics as diagnostics,
  and verified writes as verified only with reproducible evidence.

## Repository boundaries

- Original project code and docs are licensed under **MITNC-1.0** ([LICENSE](LICENSE)).
- The bridge under `bridge/CS2MCP.Bridge/` is a modified source fork of CS2MCP and remains
  subject to **Apache-2.0** ([bridge/LICENSE-CS2MCP](bridge/LICENSE-CS2MCP)); keep upstream
  notices intact.
- Do not commit or redistribute third-party Mod binaries, decompiled source, game managed
  DLLs, saves, PDBs, raw logs, backups or secrets. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Do not import the old private-history repository. This public repository uses a fresh,
  clean history.

## Development setup

Requirements: Python 3.10+ for helpers; .NET SDK 8+ and a licensed local CS2 install to
compile the C# bridge.

```powershell
git clone https://github.com/LUgABeEEE/cs2-comayor.git
cd cs2-comayor
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m unittest discover -s helpers\tests -v
python tools\check_release_hygiene.py
```

The C# bridge cannot be compiled on a hosted runner without the licensed game's managed
assemblies. Build locally without deploying to the running game:

```powershell
dotnet build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental
```

If you change `bridge/`, include the local build result (warnings/errors) in the pull
request. Any live verification must be read-only first, use a backup save, and explicitly
document whether it performed a write. Do not run destructive checks against another
person's save or an unsupported game version.

## Pull request expectations

- Keep changes small and scoped. Update docs/tests with behavior changes.
- Never describe a planned/dry-run/approximate endpoint as implemented, native-validated
  or enforced. Preserve labels such as `nativeValidated=false` and `enforcement.active=false`
  until real implementation and evidence exist.
- For `/mods/contracts`, version/SHA/game checks are exact. Do not add force, ranges or silent
  fallback to weak matching. Any version bump needs a reviewed manifest/contract update.
- Document license/provenance for any new dependency; prefer standard-library-only helpers.
- Run the hygiene script and offline tests before opening a pull request. Fix `git diff --check`
  issues and keep generated binaries/bytecode/logs out of the diff.
- Use clear English commit subjects (for example `fix: ...`, `docs: ...`, `test: ...`).

## Reporting bugs and proposing features

Use [SUPPORT.md](SUPPORT.md) for the information to include. Feature proposals for more
game operations are welcome if they state human workflow, current bridge/Mod capability,
risks, preview/confirm/rollback design, and a safe acceptance test.

By contributing, you confirm you have the right to submit the work and agree that original
contributions are provided under MITNC-1.0; upstream or third-party portions keep their
own licenses.
