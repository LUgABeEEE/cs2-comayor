# Security policy

## Supported versions

Security fixes are applied to the latest published release line. The current reviewed
runtime snapshot is documented in [README.md](README.md) and [CHANGELOG.md](CHANGELOG.md).
Older prereleases, rebuilt binaries and unmerged forks are not supported.

## Reporting a vulnerability

Please report suspected security or privacy issues **privately**, not in a public issue.

1. Open this repository's **Security** tab and use **Report a vulnerability** if private
   vulnerability reporting is enabled.
2. If that channel is unavailable, open a minimal public issue asking the maintainer for
   a private reporting channel. Do not include exploit details, credentials, personal data
   or attached saves in that issue.

Include the affected route/file/version, game and Mod versions, minimal reproduction, and
the expected impact. Redact access tokens, account identifiers, SteamID/save paths, private
city/save names and unrelated personal content. Never send a real game save or proprietary
game/Mod binary.

## In scope

- The local HTTP bridge: authentication/origin/host handling, request validation, tool
  queue behavior, unintended writes, path traversal or disclosure of local files.
- Rail Surgeon: dry-run/confirm gates, journal clearing on reload, undo stale checks,
  out-of-bounds ECS writes, topology corruption or unsafe recovery claims.
- Mod contract diagnostics: false `supported` status, version/hash verification mistakes,
  handling of untrusted manifest input, or unintended loading/execution of Mod code.
- Helper scripts and CI: leaked credentials, command injection, unsafe defaults, release
  archive accidentally containing private data/binaries.
- Documentation that materially overstates a safety guarantee.

## Out of scope

- Vulnerabilities in Cities: Skylines II, its managed assemblies, Steam or third-party Mods
  themselves; report those to their owners.
- Requests to bypass license checks, attack another user's game/session, or tamper with
  saves/systems you do not own.
- Missing features or known limitations listed in the README, unless they create an
  additional security impact not already documented.

## Safety expectations for researchers

Use only your own isolated save and a current backup. Do not test against another player's
save, the live game of an unwilling user, or public infrastructure. Keep the bridge bound
to loopback and never expose it to the internet. Stop if a test could corrupt a save or
modify third-party Mod binaries; preserve logs with private values redacted.

This is a volunteer project; response and remediation are best effort. Please allow time
for a fix before public disclosure. Reporters acting in good faith and within these rules
will not be pursued for their research.
