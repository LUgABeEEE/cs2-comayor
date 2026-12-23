# Beta channel — v0.9.1-beta.1

`v0.9.1-beta.1` is the first **prerelease** on the new public repository. It packages the
reviewed runtime sources from `v0.9.0` together with stronger repository CI and contributor
documentation. **No rail/Ecs write behavior, manifest version rules or live-verified
capabilities were expanded in this beta.** Treat it as a documentation/CI beta, not as a
claim that previously unimplemented game operations now work.

## What is new in this beta

- CI now validates the MITNC root marker, required docs, exact reviewed Mod manifest shape,
  all local Markdown links and tracked-file hygiene (no binaries/large files/selected
  sensitive patterns).
- CI runs on main branches, pull requests and version tags; tagged builds verify that the
  version heading exists in `CHANGELOG.md`.
- Added contributor/security/support/architecture/beta documents and an explicit beta badge
  in README.
- Offline Python helper tests still run on Windows Python 3.10 and 3.13.

## What beta testers can do safely

1. Clone or download the tagged source; do not use old private-history archives.
2. Run the offline checks from [CONTRIBUTING.md](../CONTRIBUTING.md). They need no game or network.
3. If you build locally, use `-p:SkipDeploy=true` and your own licensed game installation.
   Do not deploy over a running game or attach built binaries to issues.
4. For game verification, start read-only: `/rail/graph`, census and `/mods/contracts`.
   Remember `/mods/contracts` is diagnostic only and `/power/line/precheck` is approximate.
5. Any live node move is experimental: use a disposable backup save, dry-run first, tiny
   aligned displacement, then confirm/undo only if you accept the documented limits.

## Known boundaries

- Only CS2 1.7.0f1 Windows/Steam is tested.
- C# bridge compilation is local-only; hosted CI cannot legally bundle game DLLs.
- Mod enforcement, automatic power-line building, generic curve reconstruction, welding,
  terrain/trees, passenger ferry APIs and other future work are not included in this beta.
- MITNC-1.0 is source-available and not OSI-approved; GitHub displays it as `Other`.

Report reproducible beta issues using [SUPPORT.md](../SUPPORT.md); report vulnerabilities or
privacy issues privately per [SECURITY.md](../SECURITY.md).
