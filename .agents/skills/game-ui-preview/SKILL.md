---
name: game-ui-preview
description: >-
  End-to-end workflow to slice packed PNG sprite sheets, map real pixel-art
  assets via visual contact sheets, build an interactive HTML/CSS Game UI
  preview, and self-verify with Playwright (DOM/geometry checks + multimodal
  screenshot critique). Trigger whenever the user provides sprite assets and
  asks to design or preview a game UI in HTML.
---

# Game UI Preview & Playwright Self-Verification Workflow

Use this skill whenever the user provides PNG sprite assets (single sprites or packed sheets) and a prompt describing a game UI they want to design and preview in HTML.

---

## Core Rules

1. **Never guess sprite coordinates or invent filenames.** Always slice the source PNGs with `slice_sprites.py` and visually inspect the generated `contact_sheet_*.png` files with `read_file` before writing HTML.
2. **Preserve pixel-art crispness, direct button sprites, 9-slice minimum sizes, and safe border spacing.** Use `.px-9slice` (plus `.px-btn` on clickable buttons) and `.px-sprite-box` / `.px-icon` via `data-slice-id="..."` so `pixel-ui-kit.js` hydrates real paths, native dimensions, and 9-slice insets from `catalog-data.js`. **Direct Button Sprite Rule:** Always place `data-slice-id` (plus optional `data-slice-pressed`, `data-tint`, `data-slice-9`) directly on `<button class="px-btn ...">` using `.px-9slice.px-9slice--hd` (9-slice), `.px-img-simple` (Simple), or `.px-img-fit` (Fit) so Craftland exports a single `UIButtonEntity` with `button.spriteName` set directly. Never nest a redundant child `<img>`, `.px-sprite-box`, or `.px-btn-square` inside `<button>` solely to display the button's sprite. **Valid exceptions** for a child `<img>` / `UIImageEntity` under `UIButtonEntity`: (1) **Composite buttons** (button has its own frame sprite on `<button data-slice-id>` plus a separate inner icon), (2) **Single-axis flipped sprites** (`UIButtonEntity` MCP schema does not expose `reverse.x` / `reverse.y`), and (3) **Decoupled touch hit-area** vs. a smaller visual icon when transparent PNG padding is not used. **Hard 9-Slice Minimum-Size Law (Craftland 1:1 corners):** in 9-slice (`fillType: 1`), corner borders render 1:1 and **never scale down** — every 9-slice widget MUST satisfy `width >= (slice_L + slice_R) * scale` and `height >= (slice_T + slice_B) * scale` (otherwise downscale the sprite via Stage 1.5, enlarge the widget, or explicitly switch the widget to `Simple` / `Fit`). `verify_ui.mjs` hard-fails undersized 9-slice widgets (`9slice-smaller-than-borders`), and the exporter never silently downgrades 9-slice to `Simple`. Always size `.px-9slice` frames/slots large enough so child icons and labels stay strictly inside the inner box (`outer_size - (slice_1 + slice_2) * scale`, use `data-border-overlap-ok="true"` only for intentional badges/tags).
3. **Treat auto 9-slice as a heuristic, not 100% ground truth.** Switch to **`Edit UI`** mode (`[data-wb-mode="edit"]`) in the Workbench to inspect widgets or pick any sprite directly from the bottom **`Resources`** tab to open its **9-Slice Editor** + **Live Stretch Preview** in the Right tab. You can tune 9-slice insets and click **`Save 9-Slice`** to persist them to `previews/_catalog/overrides.json`, `manifest.json`, and `catalog-data.js` — and automatically sync `borderTop/Right/Bottom/Left` back to Craftland `<sprite>.png.meta` when a sibling `.png.meta` exists (via `slice_sprites.py --serve` or `--set-slice9 <id> T,R,B,L`), edit widget text directly (via the Right Widget Inspector or by double-clicking text on the canvas), and swap widget sprites via **`Browse Sprites…`** / Slice ID input (saved per-UI to `previews/<slug>/ui-edits.js` and `ui-edits.json`).
4. **Never skip Playwright + Visual Self-Verification.** A preview is only done when `verify_ui.mjs` exits `0` (`status: "PASSED"`) **and** you have inspected every `*-clean.png` screenshot via `read_file`.
5. **Preserve the shared `.workbench-bar` template and enforce BOTH human-in-the-loop gates.** Every preview must keep all preview controls (`Mode` → `View` → optional `State` → `Scale`) inside `<header class="workbench-bar">` using `.wb-group` + `.wb-label` + `.wb-btn` — **never** place custom `State`, `View`, or preset toolbars inside `#game-canvas` (keep `#game-canvas` strictly in-game UI).
   - **Gate A (Stage 2.5 Wireframe Gate — MANDATORY for new UIs & layout redesigns)**: Whenever designing a new UI or redesigning a layout, **STOP cleanly at Stage 2.5** (structural HTML wireframe + grouped behavior spec) and wait for explicit user approval before Stage 3 sprite hydration — never jump straight to Stage 3 unless the user explicitly asked to skip wireframe review. **Only exception**: a **1:1 conversion/port of an already-finalized HTML prototype or existing layout** may skip Gate A **only after passing Stage 1.5 (Asset Standards Audit)**; **Gate B (Stage 6)** still remains mandatory before `.ui` export.
   - **Gate B (Stage 6 Final Preview Gate — MANDATORY before Stage 7 `.ui` Export)**: After Stage 5 passes, start the Studio Save Server, present the finished HTML preview + verified screenshots, and **STOP for the user's explicit go-ahead before running Stage 7 (`export_craftland_ui.py`)**. Never auto-convert to `.ui` immediately after Stage 5 unless the user explicitly asked to skip final HTML preview review.
6. **Apply Craftland Mobile Standards for Free Fire Craftland UIs.** When designing or auditing a Free Fire Craftland UI, follow [references/craftland-mobile-standards.md](./references/craftland-mobile-standards.md), scaffold with `--profile craftland` (default `1500×750` 2:1 canvas with live 4-resolution switching across `1500×750`, `1334×750`, `1625×750`, and `1280×960`), run a quick **Reuse Check** against existing `assets/` before requesting new art, and verify across Craftland viewports (`verify_ui.mjs --profile craftland --mode both`, or `--res all` for all 4 resolutions).

---

## Stage 0 (Craftland UIs): Reuse & Readability Check

Before scaffolding a Craftland screen, scan `assets/` and `previews/_catalog/manifest.json` and note:
- **Reuse**: Existing 9-slice frames/slots/icons that already fit unchanged (or via `data-tint`).
- **New / Split**: Only the minimum new pieces required (prefer pure-white tintable 9-slice pieces via `ui-asset-creator`).
- **Readability Floors**: Text `≥ 23` hard floor (`35–38` main reading target), touch targets `≥ 58×58` hard floor (`78×78` phone standard, `92×92` primary CTA), contrast `≥ 4.5:1`, popups inside centered `1280×750` safe frame (`≤ 640` tall), and clear of Free Fire bottom-left/bottom-right native controls.

---

## Stage 1: Slice & Catalog Sprites

Run the sprite slicer on the input sprite directory (skip only if `previews/_catalog/manifest.json` already exists for the exact same input assets):

```powershell
python .agents/skills/game-ui-preview/scripts/slice_sprites.py --input "Sprite sheets" --output "previews/_catalog"
```

Outputs created in `previews/_catalog/`:
- `slices/*.png` — Individual tightly cropped PNG sprites.
- `manifest.json` — Metadata (`width`, `height`, `category`, suggested `slice_9`, `is_white_mask_candidate`).
- `catalog-data.js` — `window.SPRITE_CATALOG` script for zero-CORS `file://` preview loading.
- `contact_sheets/contact_sheet_*.png` — Checkerboard contact sheets showing each sprite scaled up with its `[slice_id]` and `WxH` dimensions.
- **Importing from Craftland Studio / Unity projects**: Always check each copied texture's sidecar `.meta` file for `borderTop`, `borderRight`, `borderBottom`, and `borderLeft` (the texture's **9-Grid Pattern**). `.ui` widget JSON often leaves `slicedBorder` at `0,0,0,0` when inheriting texture-level `.meta` borders — record those exact `.meta` insets into `slice_9` in `manifest.json` / `catalog-data.js` instead of guessing or treating the sprite as plain stretch.
- **Craftland Submodule Mode (Zero Duplicated PNGs)**: When `UICreator` is added as a git submodule at `Tools/UICreator` inside a Craftland Studio repository, ensure the submodule and Playwright are initialized first (`git submodule update --init --recursive` then `Tools/UICreator/setup_uicreator.bat --auto --no-pause` and `Tools/UICreator/setup_uicreator.bat --check`), or pass `--craftland-assets` to index `Assets/Sprites` in-place without slicing or copying any PNGs:
  ```powershell
  python Tools/UICreator/.agents/skills/game-ui-preview/scripts/slice_sprites.py `
    --craftland-assets `
    --project-root . `
    --input Assets/Sprites `
    --extra-input Tools/UICreator/assets/WorkshopIconLibrary `
    --output Tools/ui-previews/_catalog
  ```
  This reads every `<sprite>.png.meta` `fileId` (`craftland_file_id`) and 9-slice border (`slice_9`) directly from `Assets/Sprites/` and sets `project_root_rel` so previews under `Tools/ui-previews/<slug>/index.html` load textures directly from `Assets/`.

---

## Stage 1.5: Asset Standards Audit & Opt-In Preprocessing Gate

`slice_sprites.py` automatically audits indexed PNGs against Craftland mobile UI size, 9-slice corner border, aspect ratio, and file-weight standards, printing `[ASSET AUDIT]` warnings and saving `audit_warnings` in `manifest.json` / `catalog-data.js` (also surfaced as amber badges in the Workbench **Resources** dock).

- **If `[ASSET AUDIT]` flags any sprite used by the target UI** (e.g. a `533×156` wide button with `L50+R50=100px` borders that cannot fit a `68×68` button, or a `642×802` 575KB panel):
  1. **Prompt the user before Stage 3 hydration** with the audit table and suggested dimensions / rescaled 9-slice borders (or recommend a dedicated square button sprite when an extreme aspect-ratio button `>3:1` is reused as a square close/arrow button).
  2. Preview changes safely with `--dry-run`, then apply only after user confirmation:
     ```powershell
     python .agents/skills/game-ui-preview/scripts/preprocess_sprites.py --catalog "Tools/ui-previews/_catalog/manifest.json" --dry-run
     python .agents/skills/game-ui-preview/scripts/preprocess_sprites.py --catalog "Tools/ui-previews/_catalog/manifest.json" --apply --mcp-url "<mcp_url>"
     ```
     `preprocess_sprites.py` uses premultiplied-alpha Lanczos resizing, preserves existing `.png.meta` `fileId`s, proportionally rescales `.png.meta` 9-slice borders & `overrides.json`, compresses to PNG8 (`compress_png.mjs`), and refreshes Craftland Studio via MCP `asset-refresh`. Always re-run `slice_sprites.py` afterward.

---

## Stage 2: Visual Sprite Selection (`read_file`)

1. List the contact sheets in `previews/_catalog/contact_sheets/`.
2. Open the relevant contact sheet PNGs using `read_file` so you can see the actual pixels and exact IDs.
3. Write down an explicit **Sprite Mapping Table** before coding (matching each UI role — panel, button normal/pressed, icon, emote, dialog frame, cursor — to a verified `slice_id`).

---

## Stage 2.5: HTML Wireframe & Element Behavior Gate (Same Preview Page)

> **Mandatory Gate (Gate A):** Always stop here and wait for user approval before Stage 3 on any new UI or layout redesign (unless the user explicitly instructed skipping wireframe review). Only a **1:1 port of an already-finalized HTML prototype or existing layout** may bypass Stage 2.5, and **only after Stage 1.5 (Asset Standards Audit)** has cleared all sprites.

After understanding the user's request (including any upfront clarification or `/grill-me` interview) and mapping the available sprites, **never output a text-only / ASCII wireframe in chat as a substitute for the HTML preview page**. The user must view the wireframe in the browser on the exact same `previews/<slug>/index.html` page (or localhost URL) that will host the finished product.

1. Scaffold the shared preview page in wireframe mode (add `--profile craftland` for Free Fire Craftland mobile UIs):

```powershell
python .agents/skills/game-ui-preview/scripts/scaffold_preview.py --slug "<slug>" --title "<UI Title>" --mode wireframe --profile craftland
```

2. Build the **structural HTML wireframe** inside `#game-canvas` in `previews/<slug>/index.html` with `data-default-mode="wireframe"`:
   - Lay out all planned views (`[data-ui-view="<stateId>"]`) and regions (`.px-hud-top`, `.px-hud-bottom`, `.px-modal-backdrop`, `.px-wire-box` / container boxes, labels, placeholder icon slots) with **no Stage 3 sprite hydration, animations, or gameplay logic yet**, and pause at Step 4 for user approval before proceeding to Stage 3.
   - **Mobile HUD Ergonomics & Craftland QA Guides**: Keep the **Center 40% Focus Zone** clear on active gameplay HUD views (≤ 22% HUD Visual Budget), keep center-anchored popups inside the **`1280×750` Safe Frame**, and keep custom gameplay controls clear of Free Fire's bottom-left/bottom-right native controls. Designers can live-switch Craftland's 4 resolutions (`1500×750`, `1334×750`, `1625×750`, `1280×960`), toggle **`Safe Zones`** and **`Focus Zone`**, stress-test **`L10n`** (`Base` / `Long 1.6× + Tall` / `RTL`), drop in a **`Backdrop`** gameplay screenshot, and check the live **`HUD: X% · Center: Y%`** badge right in the Workbench bar.
   - Keep view switching (`[data-ui-state-trigger]`) and any contextual edge-case `State` toggles (Empty, Low Resource, Sold Out, Locked, Max Values) strictly inside `<header class="workbench-bar">` as `.wb-group` sections in fixed order: **`Mode` → `View` → `State` → `Scale`**. Never render workbench/state tabs inside `#game-canvas`.
   - Populate `#wb-behavior-drawer` (`.behavior-table`) right below the canvas with the **Grouped Element Behavior Spec**. **Group repeated elements that share the same behavior into a single row** (for example, describe `"Inventory Slots (4×3 grid)"` with count `12` once instead of writing 12 separate rows, or `"Hotbar Slots (1–5)"` as one entry).

3. Verify the HTML wireframe layout before showing it to the user:

```powershell
node .agents/skills/game-ui-preview/scripts/verify_ui.mjs --page "previews/<slug>/index.html" --out "previews/<slug>/verification" --mode wireframe
```

4. Read the generated `*-wireframe-clean.png` screenshots with `read_file` to confirm the wireframe layout is clean, then give the user the clickable preview link (`previews/<slug>/index.html`, and/or the active localhost preview URL) plus the wireframe screenshots and wait for approval or layout adjustments before Stage 3. Once approved, run Stages 3–6 autonomously without interrupting the user, then **STOP at Stage 6** for final HTML review before Stage 7 (`.ui` export).

---

## Stage 3: Upgrade to Finished Interactive UI (Preserving Wireframe <-> Edit UI <-> Interactive Switch)

1. Upgrade the **same** `previews/<slug>/index.html` into the finished sprite-hydrated UI and change `<body ... data-default-mode="final">` (also updating the active workbench `Mode` button class to `data-wb-mode="final"` labeled `Interactive`):
   - Place all UI screens/modals inside `#game-canvas` (`1280x720`).
   - Use `[data-ui-view="<stateId>"]` for each screen/modal view and `[data-ui-state-trigger="<stateId>"]` on both workbench toolbar tabs and in-canvas navigation buttons.
   - Bind sprites with `data-slice-id="<id>"` (and optional `data-slice-pressed="<pressed_id>"` for tactile button presses, `data-slice-9="t,r,b,l"` to override 9-slice insets when needed). Always put `data-slice-id` directly on `<button class="px-btn ...">` using `.px-9slice.px-9slice--hd`, `.px-img-simple`, or `.px-img-fit` (never wrap a redundant child `<img>`, `.px-sprite-box`, or `.px-btn-square` inside `<button>` solely for the button's sprite, and never let native button backgrounds/borders bleed through transparent corners). Only add a child `<img>` / `UIImageEntity` under a button for composite frame+icon buttons, single-axis flipped sprites, or a decoupled hit-area around a smaller icon.
   - **Engine-Accurate Dual Sprite Tinting**: Use `data-tint="#RRGGBB"` (and optional `data-tint-mode="auto|mask|multiply"`) to tint sprites cleanly. `auto` uses CSS `mask-image` for pure-white icons/glyphs (`is_white_mask_candidate: true`) and `isolation: isolate` + `mix-blend-mode: multiply` for shaded wood/metal/rarity frames so texture shading is preserved. Designers can also tune tints live in **`Edit UI`** → Right Inspector (**Sprite Tint**), persisted to `ui-edits.json`.
   - **Scene-Readable HUD Text Outlines**: Apply `.px-text-outline` (or `.px-text-outline-lg`) to text rendered directly over live gameplay scenes so it stays legible against both light and dark backgrounds — avoid adding outlines to text already sitting inside opaque panels/popups.
   - **Design Tokens & Visual Hierarchy Discipline**: Use the 4px spacing tokens (`--px-sp-1..6`) and named type scale (`--px-fs-caption`, `--px-fs-body`, `--px-fs-label`, `--px-fs-title`, `--px-fs-popup`, `--px-fs-hero`). Keep at most **one hero element** and **one primary CTA button** per modal, use `.px-num` for right-aligned tabular numbers in stat tables, prefer wrapping over silent clipping (use `.px-ellipsis` only for single-line names), and avoid hard-coding fixed `height` (or over-tall `min-height` + `justify-content: space-between`) on modals so content defines popup height with even vertical rhythm.
   - **HUD Craft, Slot Ratios & Progressive Disclosure**:
     - **Icon-to-Slot Fill Ratio**: Hero item/weapon icons inside hotbar or inventory slots should fill **60–75%** of the inner slot box (never tiny postage-stamp icons surrounded by dead space).
     - **Zero Redundant Micro-Copy**: Omit redundant state text (`ACTIVE`, `SLOT 2`, `TAP`) when a glowing active frame, subtle corner badge (`★`/`🔒`), or slot position already communicates the state.
     - **Progressive Disclosure for Secondary Buffs**: Collapse passive/low-urgency modifiers (e.g., time/friend/rebirth boosts) into a compact icon button + **tap-to-toggle popover** rather than cluttering the combat HUD with text pills.
     - **Rail Shape Consistency**: Grouped HUD navigation/event rails should share a consistent column width and tile geometry; featured promos should differentiate via color/frame treatment rather than breaking the rail's grid width.
   - **Contextual Non-Happy-Path State Toggles**: Place compact state toggles for realistic edge cases — such as **Empty** (no items/quests), **Locked / Insufficient** (can't afford, disabled state), **Sold Out**, **Critical / Low-Resource** (low HP/cooldown), or **Max-Value** (`999.9M` large numbers / long names) — inside `<header class="workbench-bar">` as a `<div class="wb-group"><span class="wb-label">State</span>...</div>` right between `View` and `Scale` (never inside `#game-canvas`), so designers can stress-test beyond the default happy path with consistent workbench controls across previews.
   - **9-Slice Border Safe Interior & Wireframe Parity Rule**: For frames, slots, and badges built with `.px-9slice`, calculate outer dimensions from the sprite's insets and `3x` pixel scale (`inner_w = outer_w - (L + R) * 3`, `inner_h = outer_h - (T + B) * 3`) so icons and labels sit strictly inside the inner box without hugging or overlapping the frame border. If a preview uses `::before` 9-slice rendering (`border: none`), apply `border: none` consistently in **both** Wireframe and Interactive modes (so layout geometry never shifts between modes) and set internal `padding ≥ (slice_inset × pixel_scale) + 8px`. Mark intentional border-straddling elements (like corner hotkeys or badges) with `data-border-overlap-ok="true"`.
   - **High-Res / Painted 9-Slice Textures (`.px-9slice--hd`)**: For non-pixel-art UI textures with 9-slice insets (e.g., Craftland/Unity `32×32`–`256×256` sprites with `.meta` 9-Grid Pattern borders), **never** fall back to `.px-sprite-box` (`background-size: 100% 100%`), which distorts corners and border thickness. Instead, use `.px-9slice.px-9slice--hd` (`border: none`, centered `::before` `border-image` at `--pixel-scale: 1`, `image-rendering: auto`, and `inset: 0` on `.px-tint-overlay`) so corners render 1:1 centered with the editor while only center regions stretch. Every `.px-9slice--hd` widget must still satisfy `width >= L+R` and `height >= T+B`, or explicitly switch to `.px-img-simple` / `.px-img-fit`.
   - **Semantic Hierarchy Naming & Transform Anchors**: Name every logical group container and widget with `data-craftland-name="..."` so the `Edit UI` **Hierarchy Tree** mirrors the exact nested Craftland `.ui` entity tree and supports draw-order sibling reordering (`orderEdits`). Emit explicit Craftland Y-up anchors (`data-anchor-min="x,y"` / `data-anchor-max="x,y"`, keeping center `pivot="0.5,0.5"`): bottom-left tags/counters `0,0`, bottom-right levels `1,0`, top-left stars `0,1`, top-right close/check badges `1,1`, top-center titles `0.5,1`, bottom-center pagination `0.5,0`, and full-bleed backgrounds `0,0` to `1,1`. Unannotated widgets automatically fall back to shared 9-point / stretch smart anchor inference in both the Web Inspector and `extract_craftland_plan.mjs`.
   - Use flow layout helpers (`.px-row`, `.px-stack`, `.px-grid`, `.px-hud-top`, `.px-hud-bottom`, `.px-modal-backdrop`) so elements never overflow or collide.
2. **Preserve the 3-mode switcher (`Wireframe` | `Edit UI` | `Interactive`) on the same page**:
   - Keep the `Mode` buttons (`[data-wb-mode="wireframe"]`, `[data-wb-mode="edit"]`, `[data-wb-mode="final"]`), the `Behavior Spec` drawer (`#wb-behavior-drawer`), and `data-wireframe-hide="true"` (or `.world-backdrop-props`) on purely decorative backdrop scenery.
   - `Interactive` (`[data-wb-mode="final"]`) hides the Studio sidebars and plays buttons/modals normally without canvas click interception.
   - `Edit UI` (`[data-wb-mode="edit"]`) opens the **Studio Workbench** (Left UI Hierarchy Tree + direct canvas click/double-click on `#game-canvas` + Right Inspector + Bottom **Resources** dock). Selecting any sprite in the bottom **Resources** tab opens the **Sprite 9-Slice Editor** + **Live Stretch Preview** in the Right tab; clicking a canvas widget inspects text and sprite swapping in the Right tab (with an **`Edit 9-Slice →`** shortcut). Saving writes `overrides.json`/`catalog-data.js` and per-preview `ui-edits.js`/`ui-edits.json` permanently when the local Studio daemon (`python .agents/skills/game-ui-preview/scripts/slice_sprites.py --output "previews/_catalog" --serve --port 17890`) is running (with `localStorage` fallback).
   - Guard all custom interactive/animation handlers in `index.html` with `if (window.PixelUI && window.PixelUI.isWireframeMode()) return;` so switching back to **Wireframe** mode restores the clean, static structural wireframe alongside the grouped behavior spec at any time.

---

## Stage 4: Run Playwright Automated Verification (Final + Wireframe Modes)

Execute the Playwright verifier across both modes against the HTML preview:

```powershell
node .agents/skills/game-ui-preview/scripts/verify_ui.mjs --page "previews/<slug>/index.html" --out "previews/<slug>/verification" --mode both
```

*(For Craftland profiles, `verify_ui.mjs` auto-detects `data-ui-profile="craftland"` — or accepts `--profile craftland` — and sweeps `1500x750` + `1280x960` by default. Pass `--res all` to sweep all 4 Craftland presets: `1500x750`, `1334x750`, `1625x750`, `1280x960`.)*

What `verify_ui.mjs` tests automatically in headless Chromium (`?clean=1`) for both `final` and `wireframe` modes:
- **Console & JS Errors**: Fails on any `console.error` or uncaught `pageerror`.
- **Asset Integrity**: Verifies every visible `<img>`, CSS `background-image`, and `border-image-source` loads with `naturalWidth > 0` (skipping unhydrated wireframe placeholders in `--mode wireframe`).
- **Pixel Rendering**: Confirms `image-rendering: pixelated` on sprite elements in `final` mode.
- **Computed Geometry (`getBoundingClientRect`)**: Detects viewport out-of-bounds, text/child container overflows, undersized 9-slice widgets smaller than their 1:1 corner border sum (`9slice-smaller-than-borders` hard fail), child overlap with `.px-9slice` / `.px-9slice--hd` inner border insets (`child-overlaps-9slice-border` in `final` mode), and unintended sibling overlaps inside layout containers in both modes.
- **Craftland Tiered Mobile QA (`--profile craftland`)**:
  - **Hard Failures**: Visible text `< 23px` (opt-out `data-font-floor-ok="true"`) and interactive touch targets `< 58×58` (opt-out `data-touch-floor-ok="true"`).
  - **Advisory Warnings**: Main reading text `< 35px`, touch targets `< 78×78` (`92×92` recommended for primary CTAs), WCAG text contrast `< 4.5:1` (`< 3.0:1` for `≥ 65px`), modal height `> 640px` (`> 85%` of `750` phone height), center modals outside `1280×750` safe frame, or gameplay HUD widgets intruding into Free Fire bottom-left/bottom-right native controls.
- **Interactive States**: Switches through every `[data-ui-view]` (preferring real in-canvas triggers) and captures `verification/screenshots/<state>-clean.png` and `<state>-wireframe-clean.png` (plus `<state>-<res>-clean.png` for secondary resolutions and `*-annotated.png` if geometry defects appear).
- **Non-Blocking Design Warnings**: Logs advisory `warnings` in `report.json` (never failing the run) for silent text clipping (`nowrap + overflow:hidden` without ellipsis), fixed inline modal heights, or high gameplay HUD coverage / Center 40% focus-zone intrusion.

---

## Stage 5: Multimodal Visual Self-Critique & Fix Loop (Up to 3 Iterations)

1. Read `previews/<slug>/verification/report.json`.
   - If `status === "FAILED"`, inspect the failing selectors and any `*-annotated.png` screenshots, fix the HTML/CSS/sprite mapping, and re-run `verify_ui.mjs --mode both`.
2. Once `status === "PASSED"`, **call `read_file` on EVERY `verification/screenshots/<state>-clean.png` and `<state>-wireframe-clean.png`** and evaluate this 6-point rubric:
   - **9-Slice Crispness**: Are frame/button corners sharp and unstretched, with zero distortion or double-borders?
   - **Semantic Icon Match**: Does every icon visually match its label/tooltip/action?
   - **Typography & Contrast**: Is text legible, centered in buttons/headers, properly padded inside panels, and outlined (`.px-text-outline`) when sitting over live gameplay?
   - **Layout Balance & Anchoring**: Are HUD bars, modals, and dialog boxes cleanly anchored with comfortable whitespace and clear visual hierarchy (max 1 hero & 1 primary CTA per modal)?
   - **HUD Focus & Edge-State Clarity**: Is the Center 40% Focus Zone clear in gameplay HUD views, and do contextual non-happy-path states (Empty, Locked/Insufficient, Critical, Max-Value) look intentional?
   - **Prompt Fidelity**: Does every requested view, modal, interactive control, and mode toggle (`Wireframe` <-> `Final UI`) match the user's prompt?
3. If any visual issue appears in a screenshot, refine `previews/<slug>/index.html` (or CSS) and re-run `verify_ui.mjs --mode both` until both the automated check and visual inspection pass cleanly.

---

## Stage 6: Start Studio Save Server & Mandatory User Review Gate

1. **Ensure the self-contained Studio Save Server is running** (`IsDaemon: true`) before presenting the preview so the user's **`Save 9-Slice`** edits write directly to `previews/_catalog/overrides.json`, `manifest.json`, `catalog-data.js`, and Craftland `<sprite>.png.meta` (and the master UI Hub is accessible):
   ```powershell
   python .agents/skills/game-ui-preview/scripts/slice_sprites.py --output "previews/_catalog" --serve --port 17890
   ```
   *(Skip launching a duplicate if `GET http://127.0.0.1:17890/api/ping` is already responding for the current workspace. Users on Windows can also double-click `launch_ui_hub.bat` to start the backend and open the Hub automatically.)*
2. Present the **Game UI Preview Hub** (`previews/index.html` / `http://127.0.0.1:17890/previews/index.html` — which aggregates all created UIs and includes the top-bar UI switcher across previews), the specific clickable preview link (`previews/<slug>/index.html` and `http://127.0.0.1:17890/previews/<slug>/index.html`), the verified `*-clean.png` screenshots, and a brief summary of what was verified. (`verify_ui.mjs` and `scaffold_preview.py` automatically update `previews/index.html` and `previews/_catalog/previews-data.js` via `build_gallery.py`.)
3. **STOP & Wait for Explicit User Go-Ahead Before Stage 7 (`.ui` Export)**:
   - **Do NOT proceed to Stage 7 automatically.** Pause here so the user can inspect the finished HTML preview in the browser (`Interactive` and `Edit UI` modes), test responsive Craftland resolutions / L10n stress modes, or tweak Transform anchors, text, sprites, and 9-slice borders directly.
   - Ask the user whether the final preview looks ready to convert to a Craftland `.ui` file or if they want adjustments first.
4. When the user reviews the UI and requests layout, asset, or behavior changes:
   - Apply the requested updates to `previews/<slug>/index.html` (and CSS/JS if needed).
   - **Always re-run Stage 4 (`verify_ui.mjs`) and Stage 5 (read updated `*-clean.png` screenshots)** before presenting the revised preview back to the user and again waiting for explicit go-ahead before Stage 7.

---

## Stage 7: Export Approved Preview to Craftland Studio `.ui` Draft via MCP

> **Prerequisite Gate (MANDATORY):** Only run Stage 7 **after** the user has reviewed the finished Stage 6 HTML preview and explicitly given the go-ahead to convert it to a Craftland Studio `.ui` file (unless the user explicitly instructed skipping final HTML review).

Once the user approves the Craftland preview (`data-ui-profile="craftland"`), compile any `[data-ui-view]` directly into a Craftland Studio `.ui` draft asset (`Assets/HUDs/_Draft/<Name>Draft.ui` or a user-selected directory). The exporter preserves Web Inspector Transform anchors/pivots/rotations (using explicit `data-anchor-*` or shared smart 9-point/stretch anchor inference, with center pivot `(0.5, 0.5)`), honors Hierarchy Tree `orderEdits` as Craftland `priority`, faithfully preserves `fillType` without silently downgrading 9-slice to `Simple` (warning loudly if any 9-slice widget is smaller than its borders), and syncs web 9-slice borders back to Craftland `<sprite>.png.meta` (`borderTop/Right/Bottom/Left`; pass `--no-sync-slice9-meta` to opt out):

1. **Check for Craftland MCP Configuration First (Mandatory Prompt Gate)**:
   - Look for a Craftland Studio MCP server URL in `.mcp.json`, `.codex/config.toml`, `.cursor/mcp.json`, `.vscode/mcp.json`, `.craftland/mcp.json`, `~/.claude.json`, or `CRAFTLAND_MCP_URL`.
   - **If no MCP server is detected**, **STOP and prompt the user for BOTH**:
     1. Their **Craftland Studio MCP URL** (e.g. `http://127.0.0.1:<port>/mcp`), and
     2. Their **target output directory** (e.g. `Assets/HUDs/_Draft` or another `Assets/...` folder).
   - *(Both the browser **`Export .ui`** modal and the interactive `export_craftland_ui.py` CLI enforce this same prompt automatically and offer to save the MCP URL to `.mcp.json` for future exports.)*
2. **Mark preview-only context layers with `data-export-ignore="true"`**: Add `data-export-ignore="true"` to reference-only context layers (e.g., `.ctx-hud-layer`, `.ctx-runner-sprite-row`) so only the target HUD/popup component tree is exported.
3. **Offline Dry-Run Plan & Texture Validation**:
   ```powershell
   python Tools/UICreator/.agents/skills/game-ui-preview/scripts/export_craftland_ui.py `
     --page "Tools/ui-previews/<slug>/index.html" `
     --view "<viewId>" `
     --ui-name "<PascalSlug>Draft" `
     --dry-run
   ```
   Inspect `<slug>/verification/<viewId>.craftland-plan.json` to confirm clean hierarchy, bottom-left Y-up coordinates inside `1500×750`, and 0 unresolved texture `fileId` warnings.
4. **Live Craftland Studio MCP Push** (or click **`Export .ui`** in the browser Workbench toolbar while `launch_ui_hub.bat` / `slice_sprites.py --serve` and Craftland Studio are running):
   ```powershell
   python Tools/UICreator/.agents/skills/game-ui-preview/scripts/export_craftland_ui.py `
     --page "Tools/ui-previews/<slug>/index.html" `
     --view "<viewId>" `
     --ui-name "<PascalSlug>Draft" `
     --ui-directory "<target_output_dir>" `
     --mcp-url "<mcp_url_if_not_auto_detected>" `
     --snapshot
   ```

### Replacing an Existing Craftland `.ui` (Preserve Bindings & Rewire)
- In the Workbench **`Export .ui`** modal, imported previews automatically prefill the original `.ui` directory/name (and you can click **`Browse…`** to open File Explorer or **`Pick Existing .ui (MCP)`**). Whenever the target `<dir>/<Name>.ui` already exists, the modal warns you with live binding counts, offers **`Preview Binding Diff`**, and switches to **`Replace & Rewire .ui`**.
- Replacing moves the old `.ui` + `.meta` to `<dir>/_Backup/<Name>_<timestamp>.ui`, creates the new `.ui`, auto-rewires all 5 Craftland binding layers (`EResUI*` FC registrations, `ecaScripts`, `componentList`, `button.clickHandlers`, and `ecaProps` `EntityRefer` pointers), runs a fast audit, and writes `<Name>.rewire-todo.json` + a one-click **Copy Agent Handoff Prompt** for any unresolved structural changes.
- **CLI flags**: `--diff-only` (read-only binding diff), `--replace --apply-partial` (swap + rewire + emit `rewire-todo.json`), `--mapping <file.json>`, and `--rollback <bindings-backup.json>`.
- **Tier-2 Agent Workflow**: If `rewire-todo.json` reports unmatched/deleted/type-changed widgets or affected `.fcg` scripts, follow the **`craftland-ui-rewire`** skill (`.agents/skills/craftland-ui-rewire/SKILL.md`).

---

## Importing Existing Craftland `.ui` Files → HTML Preview

Use `import_craftland_ui.py` (or click **`Import .ui`** in the **Game UI Preview Hub** while `slice_sprites.py --serve` is running) to convert existing Craftland Studio `.ui` files—either from local disk or via Craftland MCP—into interactive `UICreator` HTML previews (`previews/<slug>/index.html`):

- **Supported Core Widgets**: `UIRootEntity`, `UIEmptyEntity`, `UIImageEntity` (including 9-slice, `Simple`/`Tiled`/`Filled`/`Fit`, tint, flip, non-identity gradients), `UIButtonEntity`, and `UITextEntity` (with responsive CSS RectTransform anchors/pivots/rotation across all 4 Craftland resolutions, plus `activeSelf: false` hidden preservation).
- **Graceful Passthrough for Unsupported Widgets**: Complex widgets (`UIScrollViewEntity`, `UILayoutEntityV2`, `UIEasyListEntity`, `UIProfileEntity`, `UI3DContainerEntity`, `UIInputEntity`, etc.) degrade to plain RectTransform containers (`overflow: hidden` / CSS Grid & Flex layout preservation for child widgets) and carry `data-craftland-type` + `data-craftland-props` so they survive `.ui` → HTML → `.ui` round-trip exports via `export_craftland_ui.py`.

```powershell
# List .ui assets from Craftland MCP
python .agents/skills/game-ui-preview/scripts/import_craftland_ui.py --mcp-url "<mcp_url>" --list

# Convert specific or all MCP .ui assets (with optional Playwright QA & MCP snapshot)
python .agents/skills/game-ui-preview/scripts/import_craftland_ui.py --mcp-url "<mcp_url>" --ui-asset "Assets/HUDs/Currency.ui" --verify --snapshot-compare

# Convert local .ui file(s) or folder offline
python .agents/skills/game-ui-preview/scripts/import_craftland_ui.py --ui-dir "C:/path/to/Project/Assets/HUDs"
```
