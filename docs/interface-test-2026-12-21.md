# Bridge extension live test — 2026-12-21

Game: Cities: Skylines II 1.7.0f1, hidden desktop, save "Helmsley — Optimized" (read-only
test; test edits were discarded by killing the process without saving).

## Building toggle

- `GET /build/toggle/state?index=183569&version=1` on a `GroundwaterPumpingStation01`
  reported `inactive:true, optionMask:2, enabled:false` (matched the in-game
  `Turned Off` notification list).
- `POST /build/toggle?...&enabled=true` returned `queued:true`; 0.9 s later state read
  `inactive:false, optionMask:0, enabled:true` and the station disappeared from the
  `Turned Off` notifications (two container yards remained).
- `POST ...&enabled=false` restored `inactive:true, optionMask:2` — reversible.

## Terrain flatten

- First call at (-700, -900), radius 24 m, 12 frames, strength 8, no `height`
  (level to current centre): response `startHeight=endHeight=249.628815`.
- Second call same pad, `height=252.63`, 16 frames, strength 10: response
  `startHeight=249.628815`, `endHeight=252.62886`,
  `probeHeightHalfRadiusAway=252.263977` — target reached at the centre with the
  expected brush falloff at half radius.
- Implementation calls `TerrainSystem.ApplyBrush(TerraformingType.Level, ...)` once per
  UIUpdate frame with a `Level/Height` `TerraformingPrefab`; no direct heightmap writes.

## Caveats

- No undo entry; object removal is not performed. Flatten before placing things and
  verify with `/city/terrain` and a screenshot.
- Toggle works for city-service buildings/service upgrades that carry the policy +
  efficiency components; ordinary growable buildings are rejected with a clear error.
- Both are experimental; keep checkpoints.
