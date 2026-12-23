# Third-party notices

This file records third-party components, references and licenses relevant to `cs2-comayor`.
It does not replace the full license texts shipped by upstream projects. License observations are
a good-faith engineering audit as of **2026-12-23**, not legal advice; third-party terms may change.

## MITNC-1.0 (repository original work)

Original code and documentation in this repository are licensed under the
**MIT + NO CLAUDE License (MITNC-1.0)**. See [`LICENSE`](LICENSE).
The license text is adapted from [`the-shop/mitnc`](https://github.com/the-shop/mitnc)
with the copyright holder changed to `lugabe` (2026).

MITNC-1.0 is a source-available license derived from MIT. Because it excludes a specific
organization (Anthropic, PBC and its affiliates as defined in the license), it is **not
OSI-approved open source** and GitHub reports it as `Other`. It is not a non-commercial
license: other parties keep MIT-style rights, including commercial use.

## CS2MCP — Apache-2.0

`bridge/CS2MCP.Bridge/` is a modified source fork of
[CS2MCP](https://github.com/LancerComet/cities-skylines-2-mcp) by LancerComet.
The upstream license and notices are kept in [`bridge/LICENSE-CS2MCP`](bridge/LICENSE-CS2MCP)
(Apache License 2.0). The fork adds native terrain/toggle endpoints, diagnostics routes,
ModHost adapters, the quiet-tool (linger) patch, **Rail Surgeon**, four-domain census,
the power-line precheck prototype and Mod contract diagnostics/manifest. Upstream and
derived fork files remain under Apache-2.0 with the upstream notices; the repository-level
MITNC-1.0 applies only to original work added here. No Apache-2.0 code from any other
project is copied into this repository.

## Design references (no code copied)

- [`Zedas030/cs2-agent-helpers`](https://github.com/Zedas030/cs2-agent-helpers) — MIT.
  Studied for workflow patterns (map reconnaissance, grid plans, resumable step queues,
  dry-run growth loops). Our helper implementation is an independent rewrite against our
  own HTTP bridge and is not a copy of that repository.
- [`FTPAiYT/cities2-agent-bridge-ndc`](https://github.com/FTPAiYT/cities2-agent-bridge-ndc) —
  no open-source license was declared at review time; not used, not redistributed and not
  compatible with the current game build in this repository.
- [AIRI Mayor](https://github.com/proj-airi/airimayor) — Apache-2.0. Public notes on the
  Gameface CDP probing pattern informed `tools/cdp.mjs`; no code is copied.

## External mods and optional adapters (not bundled or relicensed)

The optional ModHost adapter source and the versioned contract manifest **target, reference,
but never include or redistribute** third-party Mods. Mod names, versions, hashes, type
names and API observations in our reports/manifest are interoperability facts for the
user's locally installed Mods; they do not grant any license to third-party code.

| Mod (reviewed version) | Relationship to this repository | License observation (2026-12-23) | Redistributed here? |
|---|---|---|---|
| **Traffic Tool Essentials (TTE)** 4.2.0 | Optional ModHost adapter; `/mods/contracts` read-only diagnostic | **No license grant detected** (GitHub API `license=null`; repository tree has no `LICENSE`/`COPYING`/`NOTICE`). Default copyright applies. | **No** TTE binary, source or copied code. Adapter uses runtime reflection only; reports contain only behavioural notes, names/hashes and our own code. |
| **Fiscal Overhaul** 1.3.3 | Optional ModHost adapter; `/mods/contracts` read-only diagnostic | **Not audited** in the release work; third-party terms apply. | **No** Fiscal binary/source or copied code; runtime reflection only; factual notes/hashes only. |
| **Auto Bus Lines** 2.1.7 | Surveyed only; not integrated | **All Rights Reserved** (README/License; redistribution, derivatives, paywalls prohibited). | **No** code, binary, fork or derivative. |
| **Move It** 0.5.16 | Design reference for rail-node geometry; rail capability is self-developed Native | MIT (local `LICENSE.txt`; upstream/fork repos MIT) | **No** code or binary; not a dependency. |
| **Anarchy** 1.8.1 | Surveyed only; manual tool | MIT | **No** code/binary. |
| **Better Bulldozer** 1.3.19 | Surveyed only; manual tool | MIT | **No** code/binary. |
| **Road Builder** | Future template-asset evaluation only; not installed in the verified snapshot | MIT (repository metadata) | **No** code/binary; not an active adapter. |
| **Advanced Line Tool** | Surveyed only; manual tool | Apache-2.0 (repository metadata); no code copied and no NOTICE obligation triggered | **No** code/binary. |
| **Tree Controller** | Surveyed only; manual tool | MIT | **No** code/binary. |
| **TimeWeatherAnarchy** | Surveyed only; not in current tool stack | Apache-2.0 | **No** code/binary. |
| **ExtraLandscapingTools** | Surveyed and not adopted | Current CS2 repository: **no license detected** (`license=null`); old BepInEx variant: MIT; the same-name CS1 GPL-3.0 project is a different game and is excluded | **No** code/binary. |

- **Cities: Skylines II** — game and managed assemblies are the property of their respective
  owners (Colossal Order / Paradox Interactive). Game DLLs are required locally to build the
  bridge; they are not committed or distributed here. This project is not affiliated with or
  endorsed by them.
- Optional adapters are not needed for Rail Surgeon, census, power-line precheck, Mod
  contract diagnostics or the Python helpers. No third-party Mod is a build dependency.
- No third-party decompiled source, Mod DLL/PDB, settings dumps or copied code snippets are
  part of the **current release-candidate worktree** (the single verbatim TTE excerpt in
  `analysis/tte/TTE-INTEGRATION-REPORT.md` was replaced with a behavioural description).
  **History boundary (t24 B2 remediation):** the old excerpt and earlier personal paths remain only in the separately archived private repository. The public repository is a new single-root-commit snapshot created from the independently audited clean files; those old commits are not reachable here. See [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md).

## Evidence reports

Reports under [`docs/evidence/`](docs/evidence/README.md), [`analysis/`](analysis/) and
[`evidence/`](evidence/) are our own engineering notes/verification records. Where they
name third-party types, fields or hashes, that is factual interoperability observation, not
a redistribution of third-party source or a claim of ownership. Public copies under `docs/evidence/` were redacted in t27 after the t24 audit (personal workspace paths,
save IDs/names, private custom city name and account-directory metadata; technical results
and hashes unchanged) and independently passed t28. This public repository contains only
a new single-root-commit snapshot of those audited files; the old private history is archived
separately and is not distributed here.

## Other tools

- **ILSpy / ilspycmd** (MIT) is used locally for read-only inspection of assemblies. It is not
  vendored; local downloads under `tools/ilspycmd/` are git-ignored.
- **Python** (helpers) uses only the standard library; no third-party Python packages are
  bundled or required. Node.js tools under `tools/` use built-in modules only.
- **GitHub Actions** used by CI (`actions/checkout`, `actions/setup-python`) are third-party
  services under their own terms; Dependabot keeps their versions current. They are not
  distributed as part of this repository.
