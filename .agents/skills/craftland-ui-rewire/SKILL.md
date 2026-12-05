---
name: craftland-ui-rewire
description: >-
  Agent-guided workflow to replace an existing Craftland Studio .ui asset with
  an edited or redesigned HTML UI while preserving and rewiring all 5 binding
  layers (FC registrations, attached ecaScripts, button clickHandlers, custom
  components & EntityRefer properties, and .fcg/.eca script references).
  Trigger whenever the user pastes a Workbench Agent Handoff Prompt, points to
  a *.rewire-todo.json report, or asks to replace an existing Craftland .ui
  with a heavily redesigned HTML UI.
---

# Craftland UI Replace & Rewire Workflow (Tier 2)

Use this skill whenever:
1. The user clicked **`Replace & Rewire .ui`** in the Workbench and copied an **Agent Handoff Prompt** pointing to `previews/<slug>/verification/<Name>.rewire-todo.json` (partial replace with unresolved items or affected `.fcg` scripts), **or**
2. The user wants to replace an existing Craftland `.ui` with a brand-new or heavily restructured HTML UI from scratch and wants an agent to handle mapping, rewiring, script migration, and verification.

---

## Core Architecture (The 5 Craftland UI Binding Layers)

Replacing a `.ui` asset in Craftland Studio affects 5 distinct binding layers:
1. **FC Asset & Nested Widget Registrations**: `EResUI.<Key>` -> `.ui` `assetId`, and `EResUI<Key>.<ChildKey>` -> widget `_entityId` (`EResUI<Key>.<ChildKey>` / `EResKey<Key>.<ChildKey>`).
2. **Attached Scripts (`ecaScripts`)**: `.fcg` / `.eca` scripts attached to `UIRootEntity` (required host for button callbacks) and child widgets.
3. **Button Click Handlers (`button.clickHandlers`)**: `{ type: "eca"|"ugcscript", fileID, funcKey, eventName }` bound on `UIButtonEntity` widgets.
4. **Custom Components & Inspector Properties (`componentList` + `ecaProps`)**: Attached custom components (e.g. `ItemBackpackComponent`) plus intra-UI `EntityRefer` widget pointers (`{ entityId, fileId, _tag: { type: "EntityRefer" } }`) and custom enum/property values on built-in components (e.g. `HudButtonWidget.PROP_*`).
5. **External `.fcg` / `.eca` Script References**: Game scripts referencing `EResUI.<Key>`, `EResUI<Key>.<ChildKey>`, or `<CustomComponentLabel>`.

---

## Mode A: Finishing a Workbench Partial Replace (`*.rewire-todo.json`)

Follow these steps when the user hands you a `*.rewire-todo.json` file or Workbench Handoff Prompt:

1. **Read the Todo & Backup Manifest**:
   - Read `<Name>.rewire-todo.json` completely.
   - Note `newUi.uiId`, `newUi.uiPath`, `backupInfo.backupUiPath`, `backupInfo.rollbackCommand`, `unresolvedItems`, `preexistingDangling`, and `affectedScripts`.
   - Call `asset-get(assetId=newUi.uiId, withEntities="true")` on Craftland MCP so you see every actual entity ID, name, and `entityType` in the new `.ui`.

2. **Check Resource Registration Lock First**:
   - Call `fc-asset-registration-list`.
   - If `editorSessionActive: true`, **STOP** and ask the user to close the Resource Registration editor window in Craftland Studio before modifying registrations.

3. **Resolve Every Item in `unresolvedItems`**:
   - **`fc-widget-registration`**:
     - Look at `oldName`, `oldEntityType`, `expectedType`, and `candidates` (plus the new entity tree from `asset-get`).
     - If the widget was **renamed or rebuilt**: call `fc-asset-registration-upsert` with `registrationType="ui"`, `assetId=newUi.uiId`, `key=parentKey`, `childId=<new_entity_id>`, `childKey=childKey`, `dryRun=false`.
     - If the widget was **intentionally removed**: remove any references in `affectedScripts` (or update script logic) and verify it is no longer registered.
   - **`attached-scripts`**:
     - If the host widget was renamed/rebuilt, call `entity-eca-script-update(assetId=newUi.uiId, entityId=<new_entity_id>, scriptFileIds=[...], mode="replace")`.
   - **`custom-components`**:
     - Call `asset-entity-update-components(assetId=newUi.uiId, entityId=<new_entity_id>, components=[...], mode="replace")`.
   - **`button-click-handlers`**:
     - Ensure the target callback script is attached to `UIRootEntity` (`newUi.rootId`), then call `asset-entity-update(assetId=newUi.uiId, entityIds=<new_button_id>, properties={"button.clickHandlers": [...]})`.
   - **`entity-refer` / `remote-ecaprops-manual`**:
     - Call `definition-get(definitionType="custom_component", key=componentKey)` if you need to double-check field labels and expected `Hud*Widget` types.
     - Remap `{ "entityId": <new_target_id>, "fileId": newUi.uiId, "_tag": { "type": "EntityRefer" } }` on the owner widget (via `asset-entity-update`, or by patching local `.ui` JSON + `asset-refresh` if Craftland's MCP facade does not expose dynamic `ecaProps` keys).
     - Note: ignore `preexistingDangling` entries unless the user asks to clean up broken refs that already existed before the redesign.

4. **Update Affected `.fcg` / `.eca` Scripts**:
   - Read each file and line listed in `affectedScripts`.
   - Update any references to deleted, split, or type-changed widgets (e.g. if an icon changed from `UIImageEntity` to `UITextEntity`, or a button was removed/merged).
   - For `.fcg` files edited on disk, call `asset-refresh(targets=[<modified .fcg paths>], saveBefore=false)`.
   - Save the `.ui` via `asset-save(assetId=newUi.uiId)` if any entities were updated via MCP.

5. **Verify End-to-End**:
   - Call `fc-asset-registration-list` and confirm **0** `stale: true` or `childExists: false` entries under `newUi.uiId` / `parentKey`.
   - Call `eca-check-export` on modified `.eca` files and run `game-build` (or ask the user if they want a full build check) to confirm `.fcg` scripts compile with 0 errors against the regenerated `EditorGenLib`.
   - Call `asset-open(assetId=newUi.uiPath)` and `ui-snapshot` to visually inspect the replaced UI inside Craftland Studio.

---

## Mode B: Pre-Swap Mapping for Brand-New HTML Redesigns

When replacing an existing `.ui` with a brand-new HTML UI **before** running the swap:

1. **Run a Read-Only Pre-Flight Diff**:
   ```powershell
   uv run --with pillow python .agents/skills/game-ui-preview/scripts/export_craftland_ui.py `
     --page "previews/<slug>/index.html" `
     --ui-directory "<dir>" `
     --ui-name "<Name>" `
     --diff-only
   ```
2. **Author `mapping.json` for Renamed/Rebuilt Bound Widgets**:
   Inspect `<Name>.rewire-diff.json` and create a mapping file pairing old bound IDs or registration keys to new plan IDs (or marking intentionally removed ones):
   ```json
   {
     "byEntityId": {
       "wdbiSI36": { "targetPlanId": "<planId-of-DragonTabButton>" },
       "y9G0bFDo": { "action": "remove" }
     },
     "byRegistrationKey": {
       "EquipBestButton": { "action": "remove" }
     }
   }
   ```
3. **Execute Clean Swap & Rewire**:
   ```powershell
   uv run --with pillow python .agents/skills/game-ui-preview/scripts/export_craftland_ui.py `
     --page "previews/<slug>/index.html" `
     --ui-directory "<dir>" `
     --ui-name "<Name>" `
     --replace --apply-partial --mapping "<path/to/mapping.json>"
   ```
   Then follow Mode A Steps 4–5 for any `.fcg`/`.eca` script edits and final verification.

---

## Rollback Escape Hatch

Every replacement saves a timestamped copy of the old `.ui` + `.meta` in `<dir>/_Backup/` alongside `<Name>_<YYYYMMDD_HHMMSS>.bindings-backup.json`. To revert completely:

```powershell
uv run --with pillow python .agents/skills/game-ui-preview/scripts/export_craftland_ui.py `
  --rollback "<path/to/_Backup/Name_YYYYMMDD_HHMMSS.bindings-backup.json>"
```
