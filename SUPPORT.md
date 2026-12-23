# Getting support

This is a community/research project maintained on a best-effort basis. It is not
affiliated with or supported by Colossal Order or Paradox Interactive.

## Where to look first

1. [README.md](README.md) — verified scope, limitations, installation and quick start.
2. [CHANGELOG.md](CHANGELOG.md) — stable and beta release notes.
3. [docs/API-REFERENCE.md](docs/API-REFERENCE.md) — read-only vs write routes and safety flags.
4. [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md) — what `unverified` and
   `enforcement.active=false` mean today.
5. [docs/BETA-TESTING.md](docs/BETA-TESTING.md) — beta-channel scope and a safe test recipe.

## Opening an issue

Use GitHub Issues for reproducible bugs, documentation problems and feature suggestions.
Include:

- project version/tag, commit if self-built, Windows version;
- game version exactly as reported by the game and whether it is a modded install;
- relevant Mod names/versions (only those actually involved);
- the route/helper/command and minimal redacted request/response or error;
- whether the game was paused, whether a backup save existed, and whether any write occurred.

Never post real access tokens, passwords, SteamID/save paths, private save or city names,
account credentials, proprietary DLLs, or full raw save files. Replace with placeholders.
For security issues or private-data leaks, follow [SECURITY.md](SECURITY.md) instead.

## Scope of support

Help is focused on the published source and documented, independently validated snapshot
(Cities: Skylines II 1.7.0f1, Windows/Steam). Other game versions/platforms, modified forks,
third-party Mod internals, unreviewed binaries and requests to gate/forge game unlocks are
outside support. Good bug reports with an isolated reproduction and honest boundaries are
still welcome.
