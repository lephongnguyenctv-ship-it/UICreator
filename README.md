# Pixel Game UI Preview & Studio Workbench

An AI-assisted workflow and interactive browser studio for turning packed 2D pixel-art sprite sheets (`.png`) into crisp `1280×720` interactive HTML/CSS game UI previews — complete with a live **Wireframe ↔ Edit UI ↔ Interactive** switcher, **UI Hierarchy Tree**, **Unity-style 9-Slice Editor**, permanent catalog saving, and automated Playwright geometry verification.

---

## 1. How the Workflow Works (Human-in-the-Loop)

1. **Provide Input & Clarify**: Give the AI your sprite folder (e.g. `Sprite sheets/`), a description of the UI you want, and game context (optionally using `/grill-me` so it asks clarifying questions up front).
2. **Automatic Sprite Slicing & Contact Sheets**: The pipeline slices packed PNG sheets into `previews/_catalog/slices/*.png` and generates labeled visual contact sheets (`previews/_catalog/contact_sheets/`) so the AI inspects real pixels instead of guessing sprite names or coordinates. *(Your original source PNGs are never modified.)*
3. **HTML Wireframe & Behavior Review (`Wireframe` Mode)**: Before building finished art, the agent generates an interactive **structural wireframe** on the same `previews/<slug>/index.html` page alongside a grouped **Behavior Spec** drawer below the canvas for your approval.
4. **Final Sprite UI & Automated Playwright QA**: Once approved, the agent upgrades the same preview to full pixel-art sprites and verifies every state in headless Chromium (`verify_ui.mjs --mode both`) for console errors, broken images, crisp `image-rendering: pixelated`, layout overflows, overlaps, and children intruding on `.px-9slice` borders.
5. **Interactive Review & Live 9-Slice Tuning (Mandatory Sign-Off Gate)**: Review the finished HTML UI in **`Interactive`** mode, inspect or tweak transforms/borders visually in **`Edit UI`** mode (`Save 9-Slice` syncs both the web catalog and Craftland `<sprite>.png.meta`), and give explicit approval before exporting to a Craftland `.ui` file.
6. **Craftland Studio `.ui` Export**: Once approved, click **`Export .ui`** (or run `export_craftland_ui.py`) to push the UI hierarchy, matching Transform anchors/pivots, and synced 9-slice `.png.meta` borders directly into Craftland Studio via MCP.

---

## 2. Viewing All UIs (`launch_ui_hub.bat` & `previews/index.html`)

- **One-Click Launcher (Recommended)**: Double-click **`launch_ui_hub.bat`** right in the `UICreator` root (immediately available after cloning or adding `Tools/UICreator` as a git submodule — auto-detects Craftland submodule, generic submodule, or standalone mode) to start the local Studio Backend (`127.0.0.1:17890`) and automatically open the **Game UI Preview Hub** in your browser.
- **Exporting `.ui` Files**: Click **`Export .ui`** in the Workbench toolbar (or run `export_craftland_ui.py`). UICreator auto-detects Craftland Studio MCP from `.mcp.json`, `.codex/config.toml`, `.cursor/mcp.json`, `.vscode/mcp.json`, `.craftland/mcp.json`, `~/.claude.json`, or `CRAFTLAND_MCP_URL`. If **no MCP is detected**, both the Export modal and CLI automatically prompt you to enter your **Craftland MCP URL** and choose a **target output directory** (with an option to save the MCP URL to `.mcp.json` for future runs).
- **Game UI Preview Hub (`previews/index.html`)**:
  - **Multi-State UI Cards**: View all created UIs in one place with QA verification badges (`PASSED` / `FAILED`), interactive view tabs (`HUD`, `Upgrade Shop`, `Inventory`, etc.), a per-card & global `Final UI` vs `Wireframe` thumbnail toggle, and deep links to open directly in **`Interactive`**, **`Edit UI`**, or **`Wireframe`** mode.
  - **`Group by UI` vs `Expand All Screens`**: Flip between one card per UI and an expanded storyboard grid showing every screen of every UI side-by-side.
  - **`Sprite Catalog & Contact Sheets` Tab**: Browse all sliced sprites (`previews/_catalog`) and inspect full-resolution contact sheets.
- **Built-In Top-Bar UI Switcher**: Every individual preview (`previews/<slug>/index.html`) includes a **`⊞ All UIs`** hub link and a **`UI`** dropdown in its top title bar so you can jump directly to any other UI while keeping your active mode (`Interactive`, `Edit UI`, or `Wireframe`).

---

## 3. Using the Browser Workbench (`previews/<slug>/index.html`)

### Mode Switcher (`MODE`)
| Mode | Purpose | Canvas Click Behavior |
| :--- | :--- | :--- |
| **`Wireframe`** | Reviews structural layout boxes without visual art and auto-opens the **Behavior Spec** table below the canvas. | Static layout preview (no gameplay actions). |
| **`Edit UI`** | Opens the 3-panel Studio (**Left UI Hierarchy Tree** + **Center `1280×720` Canvas** + **Right Inspector & 9-Slice Editor**). | Selecting any element outlines it and inspects its sprite **without** triggering buttons or closing modals. |
| **`Interactive`** | Hides Studio sidebars for clean `1280×720` presentation and playtesting. | Normal button clicks, tab switches, upgrades, and modal open/close interactions work normally. *(Tip: hold `Shift + Click` anytime to jump straight into `Edit UI` on that element.)* |

### Toolbar Controls
- **`VIEW`**: Switches directly between UI screens and modals (e.g., `HUD`, `Upgrade Shop`, `Success / Maxed`).
- **`SCALE`**: Toggles pixel-art scale (`2x`, `3x`, `4x`).
- **`SCENE`**: Switches preview backdrop lighting (`Meadow`, `Night`, `Dungeon`, `Checker`).
- **`Behavior Spec`**: Toggles the grouped interaction specification table below the canvas.
- **`Outlines`**: Shows layout bounding boxes for alignment debugging.
- **`Sprites Used`**: Opens the asset manifest table listing every `slice_id`, role, source PNG, native dimensions, and active 9-slice insets used on the page.

### Left Panel: `UI HIERARCHY` (`Edit UI` Mode)
- Displays the nested DOM structure of all `[data-ui-view]` screens and HUD elements with type tags (`9s` for 9-slice, `spr`, `img`, `btn`).
- Use `▾` / `▸` arrows to expand or collapse containers.
- Clicking any node selects it on the canvas (activating its parent view if hidden) and opens its metadata on the right.

### Right Panel: `INSPECTOR & 9-SLICE` (`Edit UI` Mode)
- **Selected Element**: Shows the element role/selector, rendered size (`W × H px`), **Safe Interior** (`W × H px` strictly inside 9-slice borders), and pixel scale.
  - Displays a live warning if a child element touches or overlaps the `.px-9slice` frame border.
  - If the selected element is a screen navigation button (`data-ui-state-trigger`), an **`Open View: <name> →`** button lets you jump to that target view without leaving `Edit UI`.
- **Widget `Transform` (`RectTransform`)**: Collapsible layout inspector card with a **`4×4` (16-preset) Anchor Preset** picker (`Click` preserves visual position while updating `PosX`/`PosY`; `Alt/Shift+Click` snaps directly to that anchor or stretch axis), `PosX`, `PosY` (bottom-left `Y`-up coordinates), `Width`, `Height`, aspect-ratio lock (`🔗`), reset (`↻`), `⋯` menu (`Snap to Active Anchor`, `Reset Transform`, `Copy Transform JSON`), `AnchorMin`, `AnchorMax`, `Pivot`, and `Rotate`. Synchronized two-way with interactive canvas gizmos (anchor crosshairs, pivot marker, drag-to-move, and 8 rotation-aware resize handles) and saved to `ui-edits.js` / `ui-edits.json`.
- **Sprite Metadata**: Shows `Slice ID`, native size, category, and source PNG filename (plus state tabs if `data-slice-pressed` / `data-slice-on` / `data-slice-off` are present).
- **Unity-Style 9-Slice Editor**:
  - Zoomed checkerboard preview with **4 draggable green slice guides** (`T`, `R`, `B`, `L`) and exact numeric inputs (`Top`, `Right`, `Bottom`, `Left`).
  - Toggle **`Apply to all N instances of sprite`** to update every element using that `slice_id` live, or uncheck to test on the selected element only.
  - **`Save 9-Slice`** (green button): Permanently saves your `T/R/B/L` insets!
    - When the local Studio Save Server is running, it updates `previews/_catalog/overrides.json`, `previews/_catalog/manifest.json`, and `previews/_catalog/catalog-data.js` on disk immediately (works even when opening `index.html` directly via `file://`).
    - Also saves to browser `localStorage`, and supports Chrome/Edge's `showSaveFilePicker` (`catalog-data.js`) fallback if the server is offline.
  - **`Reset Default`**: Removes the manual override, re-computes default auto-slicing from the sprite PNG on disk, and restores the element and catalog.

---

## 4. Using This Project as a Submodule in Another Project

Everything required — prompt instructions, Python slicer & Studio save server, gallery hub builder, CSS/JS UI kit templates, Craftland `.ui` exporter, and one-click launcher (`launch_ui_hub.bat`) — is tracked directly inside `UICreator`:

1. **Add as a Git Submodule** (recommended path for Craftland projects: `Tools/UICreator`):
   ```powershell
   git submodule add https://github.com/lephongnguyenctv-ship-it/UICreator.git Tools/UICreator
   git submodule update --init --recursive
   ```
   **Submodule Setup Checklist (for Users & AI Agents)**:
   ```powershell
   # 1. Install Playwright (into Tools/UICreator/node_modules), check Python/Pillow/uv, index sprites & build Hub
   Tools\UICreator\setup_uicreator.bat --auto --no-pause
   # 2. Verify everything is ready (exits 0 only if submodule, Python, and Playwright are OK)
   Tools\UICreator\setup_uicreator.bat --check
   # 3. Verify launch pre-flight or start the Studio Backend + Hub
   Tools\UICreator\launch_ui_hub.bat --check-only --no-pause
   ```
2. **Ready Immediately After Setup**:
   - **`Tools/UICreator/setup_uicreator.bat`** — One-click environment & submodule setup checker/installer (verifies submodule integrity, Git, Python/Pillow or `uv`, Node.js + Playwright `npm install`, indexes Craftland sprites, seeds starter wireframe templates, and optionally saves your Craftland MCP URL to `.mcp.json`).
   - **`Tools/UICreator/launch_ui_hub.bat`** — Runs pre-flight checks (verifying submodule files/registration, auto-running `npm install` if Playwright is missing, and confirming Python/Pillow/`uv`) before auto-detecting Craftland (`main.gproj`), host submodule, or standalone mode, starting the Studio backend on port `17890`, and opening the UI Preview Hub.
   - **`Tools/UICreator/update_uicreator.bat`** — Pulls the latest `UICreator` `main` commit (auto-detecting system Git, Git for Windows, or GitHub Desktop's bundled Git), ensures Playwright is installed, and re-syncs the catalog.
3. **Exporting `.ui` Files (Auto-Detect MCP or Guided Prompt)**:
   - When exporting via the Workbench **`Export .ui`** button or `export_craftland_ui.py`, `UICreator` auto-detects Craftland Studio MCP URLs from `.mcp.json`, `.codex/config.toml`, `.cursor/mcp.json`, `.vscode/mcp.json`, `.craftland/mcp.json`, `~/.claude.json`, or `CRAFTLAND_MCP_URL`.
   - If **no MCP configuration is detected**, both the browser modal and the CLI automatically prompt you for a **Craftland MCP URL** and a **target output directory** (with an option to save the MCP URL to `.mcp.json` for future exports).
4. **Prerequisites**:
   - **Python 3** with **Pillow** (`pip install pillow`) or **`uv`**
   - **Node.js** + **Playwright Chromium** (`npx playwright install chromium` or existing Playwright cache)
5. **What Gets Created in the Target Project**:
   - `Tools/ui-previews/index.html` (or `previews/index.html`) — Master UI Preview Hub.
   - `Tools/ui-previews/_catalog/` — Sprite manifest (`manifest.json`, `catalog-data.js`), `contact_sheets/`, `previews-data.js`, and `overrides.json` (your saved manual 9-slice tweaks).
   - `Tools/ui-previews/<slug>/` — Self-contained HTML preview (`index.html`, `pixel-ui-kit.css`, `pixel-ui-kit.js`) and `verification/` Playwright screenshots & JSON reports.
   - **Source PNGs** inside your sprite folder are never altered or overwritten.

---

## 5. Included Examples & CLI Reference

### Included Demo Previews
- **All-UI Preview Hub**: `previews/index.html` (or run `launch_ui_hub.bat` for `http://127.0.0.1:17890/previews/index.html`)
- **Multi-Category Upgrade Shop**: `previews/upgrade-shop/index.html` (or `http://127.0.0.1:17890/previews/upgrade-shop/index.html` when server is active)
- **Cozy Valley RPG Showcase**: `previews/basic-pack-rpg-showcase/index.html` (or `http://127.0.0.1:17890/previews/basic-pack-rpg-showcase/index.html`)

### CLI Commands

**1. Slice source PNG sprite sheets & build contact sheets:**
```powershell
python .agents/skills/game-ui-preview/scripts/slice_sprites.py --input "Sprite sheets" --output "previews/_catalog"
```

**2. Run the Studio Save Server & open the Preview Hub (enables one-click permanent `Save 9-Slice`):**
```powershell
python .agents/skills/game-ui-preview/scripts/slice_sprites.py --output "previews/_catalog" --serve --port 17890 --open
```

**3. Rebuild the UI Preview Hub index manually:**
```powershell
python .agents/skills/game-ui-preview/scripts/build_gallery.py --previews-root "previews" --catalog "previews/_catalog"
```

**4. Manually set/override a sprite's 9-slice borders via CLI:**
```powershell
python .agents/skills/game-ui-preview/scripts/slice_sprites.py --output "previews/_catalog" --set-slice9 basic_pack_056 4,4,5,4
```

**5. Scaffold a new preview workspace:**
```powershell
python .agents/skills/game-ui-preview/scripts/scaffold_preview.py --slug "my-inventory" --title "Inventory UI" --mode wireframe
```

**6. Run automated Playwright verification (`Final UI` + `Wireframe` modes):**
```powershell
node .agents/skills/game-ui-preview/scripts/verify_ui.mjs --page "previews/<slug>/index.html" --out "previews/<slug>/verification" --mode both
```

**7. Import Craftland `.ui` files into HTML previews (or click `Import .ui` in the Preview Hub):**
```powershell
# Local .ui file or folder (offline)
python .agents/skills/game-ui-preview/scripts/import_craftland_ui.py --ui "C:/path/to/Project/Assets/HUDs/Currency.ui"

# Via Craftland Studio MCP (list, select, or --all)
python .agents/skills/game-ui-preview/scripts/import_craftland_ui.py --mcp-url "http://127.0.0.1:<port>/.../mcp" --ui-asset "Assets/HUDs/Currency.ui" --verify
```
