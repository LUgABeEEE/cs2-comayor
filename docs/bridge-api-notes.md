# Bridge API research notes (terrain + building toggle)

Date: 2026-12-21. Target: CS2MCP bridge fork (Cities: Skylines II 1.7.0f1).
Status: reconnaissance only — endpoints not implemented or tested yet.

## Terrain

Stock CS2MCP exposes only `GET /city/terrain` (read). Its README lists terrain
modification as not implemented. Symbols found in the installed `Game.dll` that point
at the vanilla landscaping pipeline:

- `TerrainToolSystem`, `TerrainToolSystemUI`, `TerrainToolTooltipSystem`, `TerrainTools`
- `TerraformingData`, `TerraformingBrush`, `TerraformingBrushData`, `TerraformingBrushValues`
- `TerraformData`, `TerraformingPrefab`, `TerraformingTarget`, `TerraformingType`
- `FlattenTerrain`, `TerraformElement`, `TerraformRenderJob`, `TerraformingPriority`

Plan: implement `POST /build/terrain/flatten` (and optional `raise`/`lower`) as a bridge
`ToolBaseSystem` that feeds the vanilla terrain tool definitions/brushes, returns a
dry-run height preview from `/city/terrain`, and is validated by the game. Never write
heightmap data behind the tool pipeline.

## Building on/off

No toggle route exists in the stock bridge; notifications show the game state
`TurnedOff` for buildings that were switched off in the panel.

Relevant symbols found:

- `TurnedOffNotification`
- `ToggleEnabledStatus`, `ToggleEntityJob`
- UI localisation keys `kToggleOperatingStatus`, `kTogglePower`, `kToggleFire`
- `BuildingOption`, `BuildingOptionData`, `BuildingOptions`

Plan: inspect the IL behind `ToggleEntityJob` / `ToggleEnabledStatus` to find the exact
component or command the vanilla button uses, then expose
`GET /build/toggle/state` and `POST /build/toggle?index=&version=&enabled=true|false`
(plus a batch form). Must not be implemented by demolishing/re-placing buildings.

## Verification checklist (once coded)

1. Backup the save folder first; work on the test checkpoint.
2. Launch the game hidden; `ping` the new endpoints.
3. Terrain: flatten a small test patch on land, read `/city/terrain` before/after,
   confirm buildings nearby are untouched.
4. Toggle: switch an off/on building in game, cross-check notification `Turned Off`
   appears/disappears and `/entity/inspect` state.
5. Reload the checkpoint after tests; commit only tested code.
