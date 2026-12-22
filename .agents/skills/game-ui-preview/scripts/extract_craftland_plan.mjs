#!/usr/bin/env node
/**
 * extract_craftland_plan.mjs — Headless Playwright DOM layout & style extractor
 * that compiles a live 1500x750 UICreator preview view into a deterministic
 * Craftland Studio entity plan (craftland-ui-entity-plan/v2).
 */

import { createRequire } from 'node:module';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

function loadPlaywright() {
  const require = createRequire(import.meta.url);
  try {
    return require('playwright');
  } catch {
    const localAppData =
      process.env.LOCALAPPDATA ||
      path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
    const npxCache = path.join(localAppData, 'npm-cache', '_npx');
    if (fs.existsSync(npxCache)) {
      for (const dir of fs.readdirSync(npxCache)) {
        const candidate = path.join(npxCache, dir, 'node_modules', 'playwright');
        if (fs.existsSync(candidate)) {
          return require(candidate);
        }
      }
    }
    throw new Error('Playwright module not found in node_modules or npx cache.');
  }
}

function resolveChromiumExecutable(chromium) {
  try {
    const defaultPath = chromium.executablePath();
    if (defaultPath && fs.existsSync(defaultPath)) {
      return defaultPath;
    }
  } catch {
    // Fallback to ms-playwright cache discovery
  }

  const localAppData =
    process.env.LOCALAPPDATA ||
    path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
  const pwRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(localAppData, 'ms-playwright');
  if (fs.existsSync(pwRoot)) {
    const dirs = fs
      .readdirSync(pwRoot)
      .filter(d => d.startsWith('chromium-') || d.startsWith('chromium_headless_shell-'))
      .sort()
      .reverse();
    for (const d of dirs) {
      for (const rel of [
        path.join('chrome-win64', 'chrome.exe'),
        path.join('chrome-win', 'chrome.exe'),
        path.join('chrome-headless-shell-win64', 'chrome-headless-shell.exe'),
        path.join('chrome-linux', 'chrome'),
      ]) {
        const full = path.join(pwRoot, d, rel);
        if (fs.existsSync(full)) return full;
      }
    }
  }
  for (const sysChrome of [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  ]) {
    if (fs.existsSync(sysChrome)) return sysChrome;
  }
  return undefined;
}

function parseArgs(argv) {
  const opts = {
    page: '',
    view: '',
    width: 1500,
    height: 750,
    out: '',
    projectRoot: '',
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--page' && argv[i + 1]) {
      opts.page = argv[++i];
    } else if (arg === '--view' && argv[i + 1]) {
      opts.view = argv[++i].trim();
    } else if (arg === '--width' && argv[i + 1]) {
      opts.width = parseInt(argv[++i], 10) || 1500;
    } else if (arg === '--height' && argv[i + 1]) {
      opts.height = parseInt(argv[++i], 10) || 750;
    } else if (arg === '--out' && argv[i + 1]) {
      opts.out = argv[++i];
    } else if (arg === '--project-root' && argv[i + 1]) {
      opts.projectRoot = argv[++i];
    }
  }
  if (!opts.page) {
    console.error(
      'Usage: node extract_craftland_plan.mjs --page <path/to/index.html> [--view <viewId>] [--width 1500] [--height 750] [--out <plan.json>]'
    );
    process.exit(2);
  }
  return opts;
}

function stableId(key) {
  return crypto.createHash('sha1').update(String(key)).digest('hex').slice(0, 12);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const pagePath = path.resolve(opts.page);
  if (!fs.existsSync(pagePath)) {
    console.error(`Error: Preview HTML file not found at ${pagePath}`);
    process.exit(2);
  }

  const { chromium } = loadPlaywright();
  const executablePath = resolveChromiumExecutable(chromium);
  const browser = await chromium.launch({
    headless: true,
    ...(executablePath ? { executablePath } : {}),
  });

  try {
    const context = await browser.newContext({
      viewport: {
        width: Math.max(1600, opts.width + 100),
        height: Math.max(960, opts.height + 120),
      },
      deviceScaleFactor: 1,
    });
    const page = await context.newPage();
    const baseUrl = pathToFileURL(pagePath).href;
    const targetUrl = `${baseUrl}?clean=1&mode=final&res=${opts.width}x${opts.height}${
      opts.view ? `&state=${encodeURIComponent(opts.view)}` : ''
    }`;

    await page.goto(targetUrl, { waitUntil: 'load', timeout: 30000 });
    await page.evaluate(() => (document.fonts ? document.fonts.ready : Promise.resolve()));

    let diskUiEditsFallback = {};
    const editsJsonPath = path.join(path.dirname(pagePath), 'ui-edits.json');
    if (fs.existsSync(editsJsonPath)) {
      try {
        const parsedEdits = JSON.parse(fs.readFileSync(editsJsonPath, 'utf8'));
        if (parsedEdits && typeof parsedEdits === 'object') {
          diskUiEditsFallback = parsedEdits;
        }
      } catch {
        // Ignore malformed optional ui-edits.json
      }
    }

    const extracted = await page.evaluate(
      async ({ targetView, canvasW, canvasH, diskUiEditsFallback }) => {
        if (window.PixelUI) {
          if (typeof window.PixelUI.setRenderMode === 'function') {
            window.PixelUI.setRenderMode('final');
          }
          if (typeof window.PixelUI.setCanvasResolution === 'function') {
            window.PixelUI.setCanvasResolution(`${canvasW}x${canvasH}`);
          }
          if (targetView && typeof window.PixelUI.setState === 'function') {
            window.PixelUI.setState(targetView);
          }
        }

        const canvas = document.getElementById('game-canvas');
        if (canvas) {
          canvas.style.width = `${canvasW}px`;
          canvas.style.height = `${canvasH}px`;
          document.documentElement.style.setProperty('--px-canvas-w', `${canvasW}px`);
          document.documentElement.style.setProperty('--px-canvas-h', `${canvasH}px`);
        }

        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));

        if (!canvas) {
          throw new Error('Missing #game-canvas in preview page');
        }

        const catalog = window.SPRITE_CATALOG || { slices: {} };
        const slicesMap = catalog.slices || {};
        const views = Array.from(canvas.querySelectorAll('[data-ui-view]'));
        let activeViewEl =
          (targetView && canvas.querySelector(`[data-ui-view="${targetView}"]`)) ||
          canvas.querySelector('[data-ui-view].is-active') ||
          views.find(v => !v.hidden && getComputedStyle(v).display !== 'none') ||
          views[0] ||
          null;
        const resolvedViewId = activeViewEl ? activeViewEl.getAttribute('data-ui-view') || 'main' : 'main';
        const importedUi = (document.body && document.body.getAttribute('data-imported-ui') || '').trim() || null;

        // Temporarily reveal Craftland inactive (.px-cl-inactive) nodes off-paint so RectTransform boxes measure accurately
        const revealStyle = document.createElement('style');
        revealStyle.id = '__px_extract_reveal__';
        revealStyle.textContent = [
          '.px-cl-inactive, [data-craftland-active="false"] { display: block !important; visibility: hidden !important; }',
          '.px-cl-inactive.px-cl-text, [data-craftland-active="false"].px-cl-text { display: flex !important; visibility: hidden !important; }',
          '.px-cl-inactive.px-cl-layout-grid, [data-craftland-active="false"].px-cl-layout-grid { display: grid !important; visibility: hidden !important; }',
          '.px-cl-inactive.px-cl-layout-fill, [data-craftland-active="false"].px-cl-layout-fill { display: flex !important; visibility: hidden !important; }',
        ].join('\n');
        document.head.appendChild(revealStyle);
        void canvas.offsetHeight;

        if (
          window.PixelUI &&
          typeof window.PixelUI.applyExternalUiEdits === 'function' &&
          diskUiEditsFallback &&
          Object.keys(diskUiEditsFallback).length > 0
        ) {
          window.PixelUI.applyExternalUiEdits(diskUiEditsFallback);
          void canvas.offsetHeight;
        }

        // Identify preview slug for saved ui-edits (merging optional ui-edits.json fallback under window.PIXELUI_EDITS)
        const pathParts = window.location.pathname.replace(/\\/g, '/').split('/').filter(Boolean);
        const rawSlug = pathParts.length >= 2 ? pathParts[pathParts.length - 2] : 'default';
        let slug = rawSlug;
        try {
          slug = decodeURIComponent(rawSlug);
        } catch {
          slug = rawSlug;
        }
        const windowEdits = (window.PIXELUI_EDITS && (window.PIXELUI_EDITS[slug] || window.PIXELUI_EDITS[rawSlug])) || {};
        const mergeEditBucket = key =>
          Object.assign(
            {},
            (diskUiEditsFallback && diskUiEditsFallback[key]) || {},
            (windowEdits && windowEdits[key]) || {}
          );
        const transformEdits = mergeEditBucket('transformEdits');
        const labelEdits = mergeEditBucket('labelEdits');
        const imageEdits = mergeEditBucket('imageEdits');
        const tintEdits = mergeEditBucket('tintEdits');
        const orderEdits = mergeEditBucket('orderEdits');

        const canvasRect = canvas.getBoundingClientRect();
        const warnings = [];
        const rawEntities = [];
        let priorityCounter = 0;

        // Exact mirror of pixel-ui-kit.js isInternalOverlayElement() so getCanvasPath() keys
        // always match saved ui-edits.json paths.
        function isDomPathOverlay(el) {
          if (!el || el.nodeType !== 1) return true;
          if (
            el.id === '__verify_annotations__' ||
            el.id === '__px_transform_gizmo__' ||
            el.id === '__px_hover_highlight__' ||
            el.id === '__px_focus_zone__' ||
            el.id === '__px_safe_zones__' ||
            el.id === '__px_drop_target__'
          ) {
            return true;
          }
          if (el.classList.contains('px-tint-overlay') || el.classList.contains('px-grad-overlay')) {
            return true;
          }
          return false;
        }

        // Snapshot original DOM paths before applying saved sibling orderEdits so edit lookups stay stable
        const origPathMap = new WeakMap();
        const origPathToEl = new Map();
        const origKidsMap = new WeakMap();
        (function snapOrig(parent, prefix) {
          const kids = Array.from(parent.children).filter(
            c =>
              !isDomPathOverlay(c) &&
              !(c.hasAttribute && (c.hasAttribute('data-ui-clone-id') || c.hasAttribute('data-wb-created')))
          );
          origKidsMap.set(parent, kids);
          kids.forEach((child, idx) => {
            const p = prefix ? `${prefix}.${idx}` : String(idx);
            origPathMap.set(child, p);
            origPathToEl.set(p, child);
            snapOrig(child, p);
          });
        })(canvas, '');

        // Apply saved Hierarchy Tree sibling orderEdits so DOM order & Craftland priority match the Workbench
        const alreadyAppliedByKit = Boolean(
          window.PixelUI &&
            typeof window.PixelUI.hasAppliedUiEdits === 'function' &&
            window.PixelUI.hasAppliedUiEdits()
        );
        if (!alreadyAppliedByKit) {
          for (const [parentPath, perm] of Object.entries(orderEdits || {})) {
            if (!Array.isArray(perm) || perm.length === 0) continue;
            const parentEl = parentPath === '__canvas__' ? canvas : origPathToEl.get(parentPath);
            if (!parentEl) continue;
            const origKids = origKidsMap.get(parentEl) || [];
            if (!origKids.length) continue;
            const ordered = [];
            const seen = new Set();
            for (const rawIdx of perm) {
              const n = parseInt(rawIdx, 10);
              if (Number.isFinite(n) && n >= 0 && n < origKids.length && !seen.has(n)) {
                seen.add(n);
                ordered.push(origKids[n]);
              }
            }
            origKids.forEach((child, idx) => {
              if (!seen.has(idx)) ordered.push(child);
            });
            const overlays = Array.from(parentEl.children).filter(c => isDomPathOverlay(c));
            ordered.forEach(child => {
              if (child.parentElement === parentEl) parentEl.appendChild(child);
            });
            overlays.forEach(ov => {
              if (ov.parentElement === parentEl) parentEl.appendChild(ov);
            });
          }
        }

        function isInternalOverlay(el) {
          if (isDomPathOverlay(el)) return true;
          if (
            el.classList.contains('world-backdrop-props') ||
            el.classList.contains('ctx-icon-only-label')
          ) {
            return true;
          }
          return false;
        }

        function isCraftlandActive(el) {
          if (!el || el.nodeType !== 1) return true;
          return !(el.getAttribute('data-craftland-active') === 'false' || el.classList.contains('px-cl-inactive'));
        }

        function hasCraftlandInactiveAncestor(el) {
          let cur = el;
          while (cur && cur !== canvas) {
            if (!isCraftlandActive(cur)) return true;
            cur = cur.parentElement;
          }
          return false;
        }

        function shouldSkipElement(el) {
          if (!el || el.nodeType !== 1) return true;
          if (isInternalOverlay(el)) return true;
          if (el.hidden) return true;
          if (el.getAttribute('data-ui-deleted') === '1') return true;
          if (el.getAttribute('data-export-ignore') === 'true') return true;
          if (el.getAttribute('data-render-mode') === 'wireframe') return true;
          if (el.hasAttribute('data-ui-view') && activeViewEl && el !== activeViewEl) return true;

          const isCraftlandNode = el.hasAttribute('data-craftland-id') || el.classList.contains('px-cl-node');
          const inInactiveTree = hasCraftlandInactiveAncestor(el);
          const cs = getComputedStyle(el);
          if (cs.display === 'none') return true;
          if (cs.visibility === 'hidden' && !(isCraftlandNode || inInactiveTree)) return true;
          if (parseFloat(cs.opacity || '1') <= 0.001 && !isCraftlandNode) return true;

          const r = el.getBoundingClientRect();
          if (r.width < 0.5 || r.height < 0.5) {
            if (!(el.hasAttribute('data-ui-view') && el === activeViewEl)) return true;
          }
          return false;
        }

        function getCanvasPath(el) {
          if (!el || !canvas.contains(el) || el === canvas || isDomPathOverlay(el)) return '';
          const stamped = el.getAttribute && el.getAttribute('data-wb-path');
          if (stamped) return stamped;
          const cached = origPathMap.get(el);
          if (cached) return cached;
          const parts = [];
          let cur = el;
          while (cur && cur !== canvas) {
            const p = cur.parentElement;
            if (!p) return '';
            const kids = Array.from(p.children).filter(c => !isDomPathOverlay(c));
            const idx = kids.indexOf(cur);
            if (idx < 0) return '';
            parts.unshift(String(idx));
            cur = p;
          }
          return parts.join('.');
        }

        function rgbToHexAndAlpha(cssColor) {
          if (!cssColor || cssColor === 'transparent' || cssColor === 'none') {
            return { hex: '#FFFFFF', alpha: 0 };
          }
          const s = String(cssColor).trim();
          if (/^#[0-9a-fA-F]{6}$/.test(s)) {
            return { hex: s.toUpperCase(), alpha: 1 };
          }
          if (/^#[0-9a-fA-F]{3}$/.test(s)) {
            return {
              hex: ('#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3]).toUpperCase(),
              alpha: 1,
            };
          }
          const m = s.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/i);
          if (!m) return { hex: '#FFFFFF', alpha: 1 };
          const r = Math.max(0, Math.min(255, Math.round(parseFloat(m[1]))));
          const g = Math.max(0, Math.min(255, Math.round(parseFloat(m[2]))));
          const b = Math.max(0, Math.min(255, Math.round(parseFloat(m[3]))));
          const a = m[4] === undefined ? 1 : Math.max(0, Math.min(1, parseFloat(m[4])));
          const toHex = n => n.toString(16).padStart(2, '0').toUpperCase();
          return { hex: `#${toHex(r)}${toHex(g)}${toHex(b)}`, alpha: a };
        }

        function roundAlpha3(a) {
          const n = Number(a);
          if (!Number.isFinite(n)) return 1;
          return Math.round(Math.max(0, Math.min(1, n)) * 1000) / 1000;
        }

        function hexAlphaToRgbaObj(hexStr, alphaUnit = 1) {
          const parsed = rgbToHexAndAlpha(hexStr);
          const h = parsed.hex.replace('#', '');
          const r = parseInt(h.slice(0, 2), 16) || 0;
          const g = parseInt(h.slice(2, 4), 16) || 0;
          const b = parseInt(h.slice(4, 6), 16) || 0;
          return { r, g, b, a: roundAlpha3(alphaUnit) };
        }

        function parseCssColorToRgbaObj(colorStr) {
          if (!colorStr) return null;
          const s = String(colorStr).trim();
          if (/^#[0-9a-fA-F]{8}$/.test(s)) {
            return {
              r: parseInt(s.slice(1, 3), 16),
              g: parseInt(s.slice(3, 5), 16),
              b: parseInt(s.slice(5, 7), 16),
              a: roundAlpha3(parseInt(s.slice(7, 9), 16) / 255),
            };
          }
          if (/^#[0-9a-fA-F]{6}$/.test(s) || /^#[0-9a-fA-F]{3}$/.test(s)) {
            return hexAlphaToRgbaObj(s, 1);
          }
          const m = s.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/i);
          if (!m) return null;
          return {
            r: Math.max(0, Math.min(255, Math.round(parseFloat(m[1])))),
            g: Math.max(0, Math.min(255, Math.round(parseFloat(m[2])))),
            b: Math.max(0, Math.min(255, Math.round(parseFloat(m[3])))),
            a: roundAlpha3(m[4] === undefined ? 1 : parseFloat(m[4])),
          };
        }

        function isIdentityWhiteGradientObj(gradMode, topObj, botObj) {
          if (!gradMode) return true;
          const isWhite = o =>
            o &&
            Number(o.r) === 255 &&
            Number(o.g) === 255 &&
            Number(o.b) === 255 &&
            Math.abs(Number(o.a ?? 1) - 1) <= 1e-3;
          return isWhite(topObj) && isWhite(botObj);
        }

        function parseCssLinearGradient(gradStr) {
          if (!gradStr) return null;
          const s = String(gradStr);
          const idx = s.toLowerCase().indexOf('linear-gradient(');
          if (idx < 0) return null;
          let depth = 0;
          let start = -1;
          let end = -1;
          for (let i = idx; i < s.length; i++) {
            const ch = s[i];
            if (ch === '(') {
              if (depth === 0) start = i + 1;
              depth++;
            } else if (ch === ')') {
              depth--;
              if (depth === 0) {
                end = i;
                break;
              }
            }
          }
          if (start < 0 || end <= start) return null;
          const inner = s.slice(start, end);
          const args = [];
          let cur = '';
          let pDepth = 0;
          for (let i = 0; i < inner.length; i++) {
            const ch = inner[i];
            if (ch === '(') pDepth++;
            else if (ch === ')') pDepth = Math.max(0, pDepth - 1);
            if (ch === ',' && pDepth === 0) {
              if (cur.trim()) args.push(cur.trim());
              cur = '';
            } else {
              cur += ch;
            }
          }
          if (cur.trim()) args.push(cur.trim());
          if (args.length < 2) return null;

          let angleDeg = 180;
          let stopStartIdx = 0;
          const firstArg = args[0].toLowerCase().trim();
          const angMatch = firstArg.match(/^(-?[\d.eE+-]+)\s*(deg|rad|grad|turn)$/i);
          if (firstArg.startsWith('to ')) {
            stopStartIdx = 1;
            if (firstArg.includes('right')) angleDeg = 90;
            else if (firstArg.includes('left')) angleDeg = 270;
            else if (firstArg.includes('top')) angleDeg = 0;
            else angleDeg = 180;
          } else if (angMatch) {
            stopStartIdx = 1;
            const val = parseFloat(angMatch[1]);
            const unit = angMatch[2].toLowerCase();
            if (unit === 'rad') angleDeg = (val * 180) / Math.PI;
            else if (unit === 'grad') angleDeg = val * 0.9;
            else if (unit === 'turn') angleDeg = val * 360;
            else angleDeg = val;
          }
          angleDeg = ((angleDeg % 360) + 360) % 360;
          const isHoriz = (angleDeg >= 45 && angleDeg < 135) || (angleDeg >= 225 && angleDeg < 315);
          const reverseStops = angleDeg < 45 || angleDeg >= 315 || (angleDeg >= 225 && angleDeg < 315);

          const stops = [];
          for (let i = stopStartIdx; i < args.length; i++) {
            const cm = args[i].match(/rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/);
            if (cm) {
              const parsed = parseCssColorToRgbaObj(cm[0]);
              if (parsed) stops.push(parsed);
            }
          }
          if (stops.length < 2) return null;
          let top = stops[0];
          let bot = stops[stops.length - 1];
          if (reverseStops) {
            const tmp = top;
            top = bot;
            bot = tmp;
          }
          return {
            gradient: isHoriz ? 2 : 1,
            gradientTop: top,
            gradientBottom: bot,
          };
        }

        function extractWidgetGradient(el, cs, imgEdit) {
          const white = { r: 255, g: 255, b: 255, a: 1 };
          if (imgEdit && imgEdit.gradient !== undefined) {
            const mode = Math.max(0, Math.min(2, Number(imgEdit.gradient) || 0));
            const top = hexAlphaToRgbaObj(
              imgEdit.gradientTop || '#FFFFFF',
              (imgEdit.gradientTopAlpha !== undefined ? Number(imgEdit.gradientTopAlpha) : 100) / 100
            );
            const bot = hexAlphaToRgbaObj(
              imgEdit.gradientBottom || '#FFFFFF',
              (imgEdit.gradientBottomAlpha !== undefined ? Number(imgEdit.gradientBottomAlpha) : 100) / 100
            );
            if (!isIdentityWhiteGradientObj(mode, top, bot)) {
              return { gradient: mode, gradientTop: top, gradientBottom: bot };
            }
            return { gradient: 0, gradientTop: white, gradientBottom: white };
          }
          if (el && (el.classList.contains('px-has-grad') || el.classList.contains('px-img-grad'))) {
            const rawGrad =
              (el.style && el.style.getPropertyValue('--px-grad-bg')) ||
              (cs && cs.getPropertyValue('--px-grad-bg')) ||
              '';
            const parsed = parseCssLinearGradient(rawGrad);
            if (parsed && !isIdentityWhiteGradientObj(parsed.gradient, parsed.gradientTop, parsed.gradientBottom)) {
              return parsed;
            }
          }
          return { gradient: 0, gradientTop: white, gradientBottom: white };
        }

        function extractCssUrl(val) {
          if (!val || val === 'none') return null;
          const m = /url\((['"]?)(.*?)\1\)/.exec(val);
          if (!m || !m[2] || m[2].startsWith('data:')) return null;
          return m[2];
        }

        function cleanEntityName(el, fallbackTag) {
          const explicit = el.getAttribute('data-craftland-name') || el.getAttribute('cname');
          if (explicit && explicit.trim()) return explicit.trim();

          const role = el.getAttribute('data-ui-role');
          if (role && role.trim()) {
            const cleaned = role
              .replace(/\s*\([^)]*\)\s*$/, '')
              .replace(/^Context:\s*/i, '')
              .trim();
            if (cleaned) return cleaned;
          }

          if (el.id && el.id.trim()) return el.id.trim();

          const cpField = el.getAttribute('data-cp-field');
          if (cpField && cpField.trim()) return cpField.trim();

          const semClass = Array.from(el.classList || []).find(
            c =>
              !c.startsWith('px-') &&
              !c.startsWith('is-') &&
              c !== 'cp-canvas-layer' &&
              c !== 'hud-base-layer'
          );
          if (semClass) return semClass;
          return fallbackTag || el.tagName.toLowerCase();
        }

        function isCompositeInlineTextElement(el) {
          if (!el || el.tagName === 'IMG' || el.tagName === 'BUTTON') return false;
          if (el.hasAttribute('data-slice-id') || el.classList.contains('px-9slice') || el.classList.contains('px-sprite-box')) {
            return false;
          }
          if (el.getAttribute('data-craftland-type') === 'UITextEntity' || el.classList.contains('px-cl-text')) {
            return true;
          }
          const hasDirectText = Array.from(el.childNodes).some(
            n => n.nodeType === 3 && n.textContent && n.textContent.trim().length > 0
          );
          const elemChildren = Array.from(el.children).filter(c => !isInternalOverlay(c));
          if (elemChildren.length === 0) {
            return hasDirectText;
          }
          // Check if all children are pure inline text spans/strongs without sprites or backgrounds
          const INLINE_TAGS = new Set(['SPAN', 'STRONG', 'EM', 'B', 'I', 'SMALL', 'U']);
          const allInlineText = elemChildren.every(child => {
            if (!INLINE_TAGS.has(child.tagName)) return false;
            if (
              child.hasAttribute('data-slice-id') ||
              child.classList.contains('px-9slice') ||
              child.classList.contains('px-sprite-box') ||
              child.classList.contains('px-icon') ||
              child.querySelector('[data-slice-id], img, .px-9slice, .px-sprite-box')
            ) {
              return false;
            }
            const ccs = getComputedStyle(child);
            const cpcs = getComputedStyle(child, '::before');
            const bg = rgbToHexAndAlpha(ccs.backgroundColor);
            if (bg.alpha > 0.05) return false;
            if (ccs.backgroundImage && ccs.backgroundImage !== 'none') return false;
            if (cpcs && cpcs.backgroundImage && cpcs.backgroundImage !== 'none') return false;
            return true;
          });
          if (!allInlineText) return false;
          const totalText = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          return totalText.length > 0 && (hasDirectText || elemChildren.length === 1);
        }

        function resolveElementSpriteInfo(el, cs, cPath) {
          const sliceId = (el.getAttribute('data-slice-id') || '').trim();
          const imgEdit = imageEdits[cPath] || {};
          const tintEdit = tintEdits[cPath] || {};

          if (sliceId && slicesMap[sliceId]) {
            const rec = slicesMap[sliceId];
            const nativeSlice9 = Array.isArray(rec.slice_9) && rec.slice_9.length === 4 ? [...rec.slice_9] : null;
            let slice9 = nativeSlice9 ? [...nativeSlice9] : null;
            const attrS9 = el.getAttribute('data-slice-9');
            if (attrS9) {
              const parts = attrS9.split(',').map(n => parseInt(n.trim(), 10));
              if (parts.length === 4 && parts.every(n => !Number.isNaN(n))) {
                slice9 = parts;
              }
            }
            return {
              sliceId,
              fileId: rec.craftland_file_id || null,
              assetPath: rec.craftland_asset_path || rec.source_file || rec.file || null,
              slice9,
              nativeSlice9,
              nativeWidth: rec.width || 0,
              nativeHeight: rec.height || 0,
              category: rec.category || 'panel',
            };
          }

          // Check <img src> or CSS background-image / border-image-source (including ::before sprite layer)
          let rawUrl = null;
          if (el.tagName === 'IMG' && el.getAttribute('src')) {
            rawUrl = el.getAttribute('src');
          } else {
            const pcs = getComputedStyle(el, '::before');
            rawUrl =
              extractCssUrl(cs.borderImageSource) ||
              extractCssUrl(cs.backgroundImage) ||
              (pcs ? extractCssUrl(pcs.borderImageSource) || extractCssUrl(pcs.backgroundImage) : null);
          }

          if (rawUrl) {
            return {
              sliceId: sliceId || null,
              fileId: null,
              assetPath: rawUrl,
              slice9: null,
              nativeWidth: el.naturalWidth || 0,
              nativeHeight: el.naturalHeight || 0,
              category: 'image',
            };
          }

          // Check visible solid background-color fallback
          const bg = rgbToHexAndAlpha(cs.backgroundColor);
          if (bg.alpha > 0.02) {
            return {
              sliceId: 'ws_t_34_m_ws_icon_square',
              fileId: 'b063b0439839b3d97a8fd2aa6a57ef8b',
              assetPath: 'lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png',
              slice9: null,
              nativeWidth: 64,
              nativeHeight: 64,
              category: 'solid-color',
              solidColor: bg.hex,
              solidAlpha: bg.alpha,
            };
          }

          return null;
        }

        function resolveFillType(el, cs, spriteInfo, cPath, elRect) {
          const imgEdit = imageEdits[cPath] || {};
          let resolved = 0;
          if (typeof imgEdit.fillType === 'number' && [0, 1, 2, 3, 5].includes(imgEdit.fillType)) {
            resolved = imgEdit.fillType;
          } else {
            const attrFt = el.getAttribute('data-fill-type');
            if (attrFt !== null && attrFt !== '') {
              const parsed = parseInt(attrFt, 10);
              if ([0, 1, 2, 3, 5].includes(parsed)) {
                resolved = parsed;
              }
            } else if (el.classList.contains('px-img-filled')) {
              resolved = 3;
            } else if (el.classList.contains('px-img-tiled')) {
              resolved = 2;
            } else if (el.classList.contains('px-img-fit')) {
              resolved = 5;
            } else if (el.classList.contains('px-img-simple')) {
              resolved = 0;
            } else if (
              el.classList.contains('px-9slice') ||
              el.hasAttribute('data-slice-9') ||
              (spriteInfo && spriteInfo.slice9 && el.tagName !== 'IMG' && !el.classList.contains('px-icon'))
            ) {
              resolved = 1;
            } else if (el.tagName === 'IMG' || el.classList.contains('px-icon') || cs.objectFit === 'contain') {
              resolved = 5;
            } else {
              resolved = 0;
            }
          }

          // Strict parity: NEVER silently downgrade fillType 1 (9-Grid Pattern) to Simple (0).
          // Warn loudly instead when a 9-slice widget is smaller than its 1:1 corner border sum.
          if (resolved === 1 && el.getAttribute('data-slice9-overflow-ok') !== 'true') {
            const effS9 = (spriteInfo && (spriteInfo.slice9 || spriteInfo.nativeSlice9)) || null;
            if (effS9 && elRect) {
              const minH = (Number(effS9[0]) || 0) + (Number(effS9[2]) || 0);
              const minW = (Number(effS9[1]) || 0) + (Number(effS9[3]) || 0);
              if (elRect.height + 0.5 < minH || elRect.width + 0.5 < minW) {
                warnings.push({
                  type: '9slice-smaller-than-borders',
                  selector: cleanEntityName(el),
                  sliceId: (spriteInfo && spriteInfo.sliceId) || null,
                  message: `Widget "${cleanEntityName(el)}" (${Math.round(elRect.width)}x${Math.round(elRect.height)}) uses 9-slice (${(spriteInfo && spriteInfo.sliceId) || 'sprite'}) whose corner borders require at least ${Math.round(minW)}x${Math.round(minH)} (T${effS9[0]},R${effS9[1]},B${effS9[2]},L${effS9[3]}). Resize widget, downscale sprite, or explicitly switch to Simple/Fit.`,
                });
              }
            }
          }
          return resolved;
        }

        function resolveTintAndAlpha(el, cs, spriteInfo, cPath) {
          const imgEdit = imageEdits[cPath] || {};
          const tintEdit = tintEdits[cPath] || {};
          let colorHex = '#FFFFFF';

          if (imgEdit.color) {
            colorHex = imgEdit.color.toUpperCase();
          } else if (tintEdit.color) {
            colorHex = tintEdit.color.toUpperCase();
          } else if (el.getAttribute('data-tint')) {
            colorHex = rgbToHexAndAlpha(el.getAttribute('data-tint')).hex;
          } else if (spriteInfo && spriteInfo.solidColor) {
            colorHex = spriteInfo.solidColor;
          } else {
            const tintChild = Array.from(el.children).find(c => c.classList.contains('px-tint-overlay'));
            if (tintChild) {
              const tcs = getComputedStyle(tintChild);
              const parsed = rgbToHexAndAlpha(tcs.backgroundColor);
              if (parsed.alpha > 0) colorHex = parsed.hex;
            }
          }

          let opacity = parseFloat(cs.opacity || '1');
          if (!Number.isFinite(opacity)) opacity = 1;
          if (spriteInfo && typeof spriteInfo.solidAlpha === 'number') {
            opacity *= spriteInfo.solidAlpha;
          }
          let alphaPct = Math.round(Math.max(0, Math.min(1, opacity)) * 100);
          if (typeof imgEdit.alpha === 'number') {
            alphaPct = Math.round(Math.max(0, Math.min(100, imgEdit.alpha)));
          }
          return { colorHex, alphaPct };
        }

        function numOr(val, fallback) {
          const n = Number(val);
          return Number.isFinite(n) ? n : fallback;
        }

        function parsePairAttr(raw) {
          if (!raw) return null;
          const parts = String(raw)
            .split(',')
            .map(s => Number(s.trim()));
          if (parts.length === 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
            return parts;
          }
          return null;
        }

        function normalizeAngle180(deg) {
          if (!Number.isFinite(deg)) return 0;
          let a = ((deg % 360) + 360) % 360;
          if (a > 180) a -= 360;
          a = Math.round(a * 100) / 100;
          if (Math.abs(a) < 1e-4) return 0;
          if (Math.abs(a + 180) < 1e-4) return 180;
          return a;
        }

        function parseCssTransformMatrix(transformStr) {
          const identity = {
            a: 1,
            b: 0,
            c: 0,
            d: 1,
            tx: 0,
            ty: 0,
            sxMag: 1,
            syMag: 1,
            isIdentityLinear: true,
          };
          if (!transformStr || transformStr === 'none') return identity;
          const m2 = String(transformStr).match(/^matrix\(\s*([^)]+)\s*\)$/i);
          let a = 1;
          let b = 0;
          let c = 0;
          let d = 1;
          let tx = 0;
          let ty = 0;
          if (m2) {
            const vals = m2[1].split(',').map(s => parseFloat(s.trim()));
            if (vals.length >= 6 && vals.slice(0, 6).every(Number.isFinite)) {
              [a, b, c, d, tx, ty] = vals;
            } else {
              return identity;
            }
          } else {
            const m3 = String(transformStr).match(/^matrix3d\(\s*([^)]+)\s*\)$/i);
            if (!m3) return identity;
            const vals = m3[1].split(',').map(s => parseFloat(s.trim()));
            if (vals.length >= 16 && vals.slice(0, 16).every(Number.isFinite)) {
              a = vals[0];
              b = vals[1];
              c = vals[4];
              d = vals[5];
              tx = vals[12];
              ty = vals[13];
            } else {
              return identity;
            }
          }
          const sxMag = Math.hypot(a, b) || 1;
          const syMag = Math.hypot(c, d) || 1;
          const isIdentityLinear =
            Math.abs(a - 1) <= 1e-4 &&
            Math.abs(b) <= 1e-4 &&
            Math.abs(c) <= 1e-4 &&
            Math.abs(d - 1) <= 1e-4;
          return { a, b, c, d, tx, ty, sxMag, syMag, isIdentityLinear };
        }

        function parseCssRotatePropDeg(el, cs) {
          const raw = (el && el.style && el.style.rotate) || (cs && cs.rotate) || '';
          if (!raw || raw === 'none') return 0;
          const str = String(raw).trim();
          const m =
            str.match(/(-?[\d.eE+-]+)\s*(deg|rad|grad|turn)\b/i) ||
            str.match(/^(-?[\d.eE+-]+)$/);
          if (!m) return 0;
          const val = parseFloat(m[1]);
          if (!Number.isFinite(val)) return 0;
          const unit = (m[2] || 'deg').toLowerCase();
          if (unit === 'rad') return normalizeAngle180((val * 180) / Math.PI);
          if (unit === 'grad') return normalizeAngle180(val * 0.9);
          if (unit === 'turn') return normalizeAngle180(val * 360);
          return normalizeAngle180(val);
        }

        function isPxImgClass(el) {
          return Boolean(
            el &&
              el.classList &&
              (el.classList.contains('px-img-simple') ||
                el.classList.contains('px-img-tiled') ||
                el.classList.contains('px-img-fit') ||
                el.classList.contains('px-img-filled'))
          );
        }

        function usesPxFlipScaleOnSelf(el) {
          return Boolean(
            el &&
              el.classList &&
              el.classList.contains('px-flip-active') &&
              (el.tagName === 'IMG' || (!el.classList.contains('px-9slice--hd') && !isPxImgClass(el)))
          );
        }

        function isNonHdPxFlipCounterChild(el) {
          const p = el && el.parentElement;
          return Boolean(
            p &&
              p.classList &&
              p.classList.contains('px-flip-active') &&
              p.tagName !== 'IMG' &&
              !p.classList.contains('px-9slice--hd') &&
              !isPxImgClass(p) &&
              el.classList &&
              !el.classList.contains('px-tint-overlay') &&
              !el.classList.contains('px-grad-overlay')
          );
        }

        function parseCssScaleProp(el, cs) {
          if (usesPxFlipScaleOnSelf(el) || isNonHdPxFlipCounterChild(el)) {
            return { sx: 1, sy: 1, hasScale: false };
          }
          const raw = (cs && cs.scale) || (el && el.style && el.style.scale) || '';
          if (!raw || raw === 'none') return { sx: 1, sy: 1, hasScale: false };
          const parts = String(raw)
            .trim()
            .split(/\s+/)
            .map(s => {
              if (s.endsWith('%')) {
                const p = parseFloat(s);
                return Number.isFinite(p) ? p / 100 : NaN;
              }
              return parseFloat(s);
            })
            .filter(Number.isFinite);
          if (parts.length === 0) return { sx: 1, sy: 1, hasScale: false };
          const sx = parts[0];
          const sy = parts.length >= 2 ? parts[1] : sx;
          const hasScale = Math.abs(sx - 1) > 1e-4 || Math.abs(sy - 1) > 1e-4;
          return { sx, sy, hasScale };
        }

        function decomposeCss2dTransform(el, cs) {
          const rotatePropDeg = parseCssRotatePropDeg(el, cs);
          const { sx, sy, hasScale } = parseCssScaleProp(el, cs);
          const mt = parseCssTransformMatrix((cs && cs.transform) || (el && el.style && el.style.transform) || '');

          const rad = (rotatePropDeg * Math.PI) / 180;
          const cr = Math.cos(rad);
          const sr = Math.sin(rad);
          const r00 = cr * sx;
          const r01 = -sr * sy;
          const r10 = sr * sx;
          const r11 = cr * sy;

          const a = r00 * mt.a + r01 * mt.b;
          const c = r00 * mt.c + r01 * mt.d;
          const b = r10 * mt.a + r11 * mt.b;
          const d = r10 * mt.c + r11 * mt.d;

          const det = a * d - b * c;
          if (Math.abs(det) < 1e-8) {
            return { cssRotateDeg: 0, cssFlipX: false, cssFlipY: false, mt, hasScale, rotatePropDeg };
          }
          if (det > 0) {
            const cssRotateDeg = normalizeAngle180((Math.atan2(b, a) * 180) / Math.PI);
            return { cssRotateDeg, cssFlipX: false, cssFlipY: false, mt, hasScale, rotatePropDeg };
          }
          // Reflection (det < 0): compare R(theta)*S(-1,1) vs R(theta)*S(1,-1) and pick smaller |theta|
          const thetaX = normalizeAngle180((Math.atan2(-b, -a) * 180) / Math.PI);
          const thetaY = normalizeAngle180((Math.atan2(b, a) * 180) / Math.PI);
          if (Math.abs(thetaX) <= Math.abs(thetaY)) {
            return { cssRotateDeg: thetaX, cssFlipX: true, cssFlipY: false, mt, hasScale, rotatePropDeg };
          }
          return { cssRotateDeg: thetaY, cssFlipX: false, cssFlipY: true, mt, hasScale, rotatePropDeg };
        }

        function measureUnrotatedRect(el, cs, cssDecomp = null) {
          const decomp = cssDecomp || decomposeCss2dTransform(el, cs);
          const prevInlineRotate = el && el.style ? el.style.rotate : '';
          const prevInlineScale = el && el.style ? el.style.scale : '';
          const prevInlineTransform = el && el.style ? el.style.transform : '';
          const hasRotateProp = Boolean(
            (prevInlineRotate && prevInlineRotate !== 'none' && prevInlineRotate !== '0deg') ||
              (cs && cs.rotate && cs.rotate !== 'none' && cs.rotate !== '0deg')
          );
          const hasScaleProp = Boolean(
            decomp.hasScale ||
              usesPxFlipScaleOnSelf(el) ||
              isNonHdPxFlipCounterChild(el) ||
              (prevInlineScale && prevInlineScale !== 'none')
          );
          const hasMatrixLinear = Boolean(decomp.mt && !decomp.mt.isIdentityLinear);
          if (!hasRotateProp && !hasScaleProp && !hasMatrixLinear) {
            return el.getBoundingClientRect();
          }
          if (hasRotateProp) el.style.rotate = '0deg';
          if (hasScaleProp) el.style.scale = 'none';
          if (hasMatrixLinear) {
            const { sxMag, syMag, tx, ty } = decomp.mt;
            el.style.transform = `matrix(${sxMag}, 0, 0, ${syMag}, ${tx}, ${ty})`;
          }
          const rect = el.getBoundingClientRect();
          if (hasMatrixLinear) el.style.transform = prevInlineTransform;
          if (hasScaleProp) el.style.scale = prevInlineScale;
          if (hasRotateProp) el.style.rotate = prevInlineRotate;
          return rect;
        }

        function inferDefaultAnchor(el, elRect, parentRect, isFullBleedChild) {
          if (isFullBleedChild) {
            return { anchorMin: [0, 0], anchorMax: [1, 1] };
          }
          const Wp = Math.max(1, parentRect.width);
          const Hp = Math.max(1, parentRect.height);
          const w = Math.max(1, elRect.width);
          const h = Math.max(1, elRect.height);
          const dL = elRect.left - parentRect.left;
          const dR = parentRect.right - elRect.right;
          const dT = elRect.top - parentRect.top;
          const dB = parentRect.bottom - elRect.bottom;

          // Full-bleed child (even if not position:absolute) -> Stretch [0,0]..[1,1]
          if (
            Math.abs(dL) <= 2 &&
            Math.abs(dT) <= 2 &&
            Math.abs(w - Wp) <= 3 &&
            Math.abs(h - Hp) <= 3
          ) {
            return { anchorMin: [0, 0], anchorMax: [1, 1] };
          }

          // Full-width top/bottom bar -> Horizontal stretch anchored to top or bottom
          if (w >= Wp * 0.92 && h <= Hp * 0.42 && Math.abs(dL) <= Wp * 0.06 && Math.abs(dR) <= Wp * 0.06) {
            if (dT <= Hp * 0.22 && dT < dB) return { anchorMin: [0, 1], anchorMax: [1, 1] };
            if (dB <= Hp * 0.22 && dB < dT) return { anchorMin: [0, 0], anchorMax: [1, 0] };
          }

          const inlineStyle = (el && el.style) || {};
          let ax = 0.5;
          let ay = 0.5;
          const cxDiff = Math.abs((dL + w / 2) - Wp / 2);
          const cyDiff = Math.abs((dT + h / 2) - Hp / 2);
          const centerTolX = Math.max(8, Wp * 0.08);
          const centerTolY = Math.max(8, Hp * 0.08);

          if (inlineStyle.right && !inlineStyle.left) {
            ax = 1;
          } else if (cxDiff > centerTolX) {
            const edgeBandX = Math.max(24, Wp * 0.28);
            if (dL <= edgeBandX && dL < dR * 0.65) ax = 0;
            else if (dR <= edgeBandX && dR < dL * 0.65) ax = 1;
          }

          if (inlineStyle.bottom && !inlineStyle.top) {
            ay = 0;
          } else if (cyDiff > centerTolY) {
            const edgeBandY = Math.max(24, Hp * 0.28);
            if (dT <= edgeBandY && dT < dB * 0.65) ay = 1; // Craftland Y-up: top = 1
            else if (dB <= edgeBandY && dB < dT * 0.65) ay = 0; // Craftland Y-up: bottom = 0
          }

          const parentEl = el && el.parentElement;
          if (parentEl && (parentEl.id === 'game-canvas' || parentEl.hasAttribute('data-ui-view'))) {
            if (cxDiff <= Math.max(12, Wp * 0.06)) ax = 0.5;
            if (cyDiff <= Math.max(12, Hp * 0.06)) ay = 0.5;
          }

          return { anchorMin: [ax, ay], anchorMax: [ax, ay] };
        }

        function computeCraftlandTransform(el, cs, elRect, parentRect, cPath, isFullBleedChild = false, cssDecomp = null) {
          const tfEdit = transformEdits[cPath] || null;
          const Wp = Math.max(1, parentRect.width);
          const Hp = Math.max(1, parentRect.height);
          const w = Math.max(1, elRect.width);
          const h = Math.max(1, elRect.height);
          const xBL = elRect.left - parentRect.left;
          const yBL = Hp - (elRect.top - parentRect.top) - h;

          // Match pixel-ui-kit.js Web Inspector smart anchor inference & Center Pivot (0.5, 0.5)
          let aMin = [0.5, 0.5];
          let aMax = [0.5, 0.5];
          let pivot = [0.5, 0.5];
          const decomp = cssDecomp || decomposeCss2dTransform(el, cs);
          let cssRotateDeg = decomp.cssRotateDeg;

          const hasExplicitTfAnchor = Boolean(
            tfEdit &&
              ((Array.isArray(tfEdit.anchorMin) && tfEdit.anchorMin.length === 2) ||
                (Array.isArray(tfEdit.anchorMax) && tfEdit.anchorMax.length === 2))
          );
          const attrMin = parsePairAttr(el && el.getAttribute('data-anchor-min'));
          const attrMax = parsePairAttr(el && el.getAttribute('data-anchor-max'));
          const attrPivot = parsePairAttr(el && el.getAttribute('data-pivot'));

          if (hasExplicitTfAnchor) {
            if (Array.isArray(tfEdit.anchorMin) && tfEdit.anchorMin.length === 2) {
              aMin = [numOr(tfEdit.anchorMin[0], 0.5), numOr(tfEdit.anchorMin[1], 0.5)];
            }
            if (Array.isArray(tfEdit.anchorMax) && tfEdit.anchorMax.length === 2) {
              aMax = [numOr(tfEdit.anchorMax[0], aMin[0]), numOr(tfEdit.anchorMax[1], aMin[1])];
            } else {
              aMax = [aMin[0], aMin[1]];
            }
          } else if (attrMin || attrMax) {
            if (attrMin) aMin = attrMin;
            aMax = attrMax || [aMin[0], aMin[1]];
          } else {
            const inferred = inferDefaultAnchor(el, elRect, parentRect, isFullBleedChild);
            aMin = inferred.anchorMin;
            aMax = inferred.anchorMax;
          }

          if (tfEdit && Array.isArray(tfEdit.pivot) && tfEdit.pivot.length === 2) {
            pivot = [numOr(tfEdit.pivot[0], 0.5), numOr(tfEdit.pivot[1], 0.5)];
          } else if (attrPivot) {
            pivot = attrPivot;
          }

          if (tfEdit && tfEdit.rotate !== undefined) {
            cssRotateDeg = numOr(tfEdit.rotate, cssRotateDeg);
          }
          // Craftland/Unity UI Z-rotation is counter-clockwise; CSS rotate is clockwise.
          const rotate = normalizeAngle180(-cssRotateDeg);

          const Wa = (aMax[0] - aMin[0]) * Wp;
          const Ha = (aMax[1] - aMin[1]) * Hp;
          const sizeDeltaX = Math.round((w - Wa) * 100) / 100;
          const sizeDeltaY = Math.round((h - Ha) * 100) / 100;

          const anchorRefX = aMin[0] * Wp + pivot[0] * Wa;
          const anchorRefY = aMin[1] * Hp + pivot[1] * Ha;
          const childPivotX = xBL + pivot[0] * w;
          const childPivotY = yBL + pivot[1] * h;

          const posX = Math.round((childPivotX - anchorRefX) * 100) / 100;
          const posY = Math.round((childPivotY - anchorRefY) * 100) / 100;

          return {
            rotate,
            anchorMin: { x: aMin[0], y: aMin[1] },
            anchorMax: { x: aMax[0], y: aMax[1] },
            pivot: { x: pivot[0], y: pivot[1] },
            anchoredPosition: { x: posX, y: posY },
            sizeDelta: { x: sizeDeltaX, y: sizeDeltaY },
            computedRect: {
              x: Math.round(elRect.left - canvasRect.left),
              y: Math.round(canvasRect.height - (elRect.top - canvasRect.top) - h),
              width: Math.round(w),
              height: Math.round(h),
            },
          };
        }

        function resolveLabelEditAndStyle(el, cs, cPath) {
          const elemKids = Array.from(el.children).filter(c => !isInternalOverlay(c));
          const hasDirectText = Array.from(el.childNodes).some(
            n => n.nodeType === 3 && n.textContent && n.textContent.trim().length > 0
          );
          const INLINE_TAGS = new Set(['SPAN', 'STRONG', 'EM', 'B', 'I', 'SMALL', 'U']);
          const innerEl =
            elemKids.find(c => c.classList && c.classList.contains('px-cl-text-inner')) ||
            (!hasDirectText && elemKids.length === 1 && INLINE_TAGS.has(elemKids[0].tagName) ? elemKids[0] : null);
          const outerEdit = (cPath && labelEdits[cPath]) || null;
          let innerEdit = null;
          if (innerEl) {
            const innerPath = getCanvasPath(innerEl);
            innerEdit =
              (innerPath && labelEdits[innerPath]) ||
              (cPath && labelEdits[`${cPath}.0`]) ||
              (cPath && labelEdits[`${cPath}/0`]) ||
              null;
          }
          const mergedEdit = Object.assign({}, outerEdit || {}, innerEdit || {});
          const styleEl = innerEl || el;
          const styleCs = innerEl ? getComputedStyle(innerEl) : cs;
          return { lblEdit: mergedEdit, styleEl, styleCs, innerEl };
        }

        function applyCssTextTransform(str, transform) {
          if (!str) return '';
          const t = String(transform || '').toLowerCase();
          if (t === 'uppercase') return str.toUpperCase();
          if (t === 'lowercase') return str.toLowerCase();
          if (t === 'capitalize') return str.replace(/\b\w/g, ch => ch.toUpperCase());
          return str;
        }

        function extractRichTextValue(el, styleEl, baseColorHex, baseBold, baseItalic, baseUnderline, hasExplicitColor) {
          const plainFallback = () => {
            const raw = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
            return raw.length > 0 ? raw : ' ';
          };
          if (hasExplicitColor) return plainFallback();
          const elemKids = Array.from(el.children).filter(c => !isInternalOverlay(c));
          if (elemKids.length === 0) return plainFallback();
          if (styleEl && styleEl !== el && styleEl.classList && styleEl.classList.contains('px-cl-text-inner')) {
            return plainFallback();
          }

          let out = '';
          let usedTags = false;
          const INLINE_TAGS = new Set(['SPAN', 'STRONG', 'EM', 'B', 'I', 'SMALL', 'U']);

          function appendChunk(text) {
            if (!text) return;
            if (text === ' ' && (out === '' || /\s$/.test(out))) return;
            if (out.endsWith(' ') && text.startsWith(' ')) {
              out += text.slice(1);
            } else {
              out += text;
            }
          }

          function walkTextNodes(node, parentCs, inheritedHex, inheritedBold, inheritedItalic, inheritedUnderline) {
            if (!node) return;
            if (node.nodeType === 3) {
              const collapsed = String(node.textContent || '').replace(/\s+/g, ' ');
              const transformed = applyCssTextTransform(collapsed, parentCs && parentCs.textTransform);
              appendChunk(transformed);
              return;
            }
            if (node.nodeType !== 1 || isInternalOverlay(node)) return;
            const ncs = getComputedStyle(node);
            if (ncs.display === 'none' || ncs.visibility === 'hidden') return;
            if (!INLINE_TAGS.has(node.tagName)) {
              const rawChild = applyCssTextTransform(
                String(node.innerText || node.textContent || '').replace(/\s+/g, ' '),
                ncs.textTransform
              );
              appendChunk(rawChild);
              return;
            }

            const ml = parseFloat(ncs.marginLeft || '0') || 0;
            const mr = parseFloat(ncs.marginRight || '0') || 0;
            if (ml >= 3 && out !== '' && !/\s$/.test(out)) {
              out += ' ';
            }

            const nHex = rgbToHexAndAlpha(ncs.color).hex;
            const fw = ncs.fontWeight || '400';
            const nBold = fw === 'bold' || fw === 'bolder' || parseInt(fw, 10) >= 600;
            const nItalic = ncs.fontStyle === 'italic' || ncs.fontStyle === 'oblique';
            const nUnderline = (ncs.textDecorationLine || ncs.textDecoration || '').includes('underline');

            const addColor = nHex !== inheritedHex;
            const addBold = nBold && !inheritedBold;
            const addItalic = nItalic && !inheritedItalic;
            const addUnderline = nUnderline && !inheritedUnderline;

            const prevOut = out;
            out = '';
            for (const ch of node.childNodes) {
              walkTextNodes(ch, ncs, nHex, nBold, nItalic, nUnderline);
            }
            let seg = out;
            out = prevOut;

            if (seg.trim().length > 0) {
              let wrapped = seg;
              if (addUnderline) {
                wrapped = `[u]${wrapped}[/u]`;
                usedTags = true;
              }
              if (addItalic) {
                wrapped = `[i]${wrapped}[/i]`;
                usedTags = true;
              }
              if (addBold) {
                wrapped = `[b]${wrapped}[/b]`;
                usedTags = true;
              }
              if (addColor) {
                wrapped = `[${nHex.slice(1)}]${wrapped}[-]`;
                usedTags = true;
              }
              appendChunk(wrapped);
            } else {
              appendChunk(seg);
            }

            if (mr >= 3 && out !== '' && !/\s$/.test(out)) {
              out += ' ';
            }
          }

          const rootCs = getComputedStyle(el);
          for (const ch of el.childNodes) {
            walkTextNodes(ch, rootCs, baseColorHex, baseBold, baseItalic, baseUnderline);
          }
          const finalVal = out.trim();
          if (!usedTags || !finalVal) return plainFallback();
          return finalVal;
        }

        function extractTextProperties(el, cs, cPath) {
          const { lblEdit, styleEl, styleCs } = resolveLabelEditAndStyle(el, cs, cPath);

          const fontSize = Math.max(
            1,
            Math.round(Number(lblEdit.fontSize) || parseFloat(styleCs.fontSize || cs.fontSize || '24') || 24)
          );

          const fw = styleCs.fontWeight || cs.fontWeight || '400';
          const isBold =
            lblEdit.bold !== undefined
              ? Boolean(lblEdit.bold)
              : fw === 'bold' || fw === 'bolder' || parseInt(fw, 10) >= 600;
          const isItalic =
            lblEdit.italic !== undefined
              ? Boolean(lblEdit.italic)
              : (styleCs.fontStyle || cs.fontStyle) === 'italic' ||
                (styleCs.fontStyle || cs.fontStyle) === 'oblique';
          const isUnderline =
            lblEdit.underline !== undefined
              ? Boolean(lblEdit.underline)
              : (styleCs.textDecorationLine || styleCs.textDecoration || '').includes('underline') ||
                (cs.textDecorationLine || cs.textDecoration || '').includes('underline');

          let alignH = lblEdit.alignH || 'left';
          if (!lblEdit.alignH) {
            const ta = (styleCs.textAlign || cs.textAlign || '').toLowerCase();
            if (ta.includes('center')) alignH = 'center';
            else if (ta.includes('right') || ta.includes('end')) alignH = 'right';
            else alignH = 'left';
          }
          const alignV = lblEdit.alignV || 'middle';

          let lineSpacing = 0;
          if (typeof lblEdit.lineSpacing === 'number' && Number.isFinite(lblEdit.lineSpacing)) {
            lineSpacing = Math.round(lblEdit.lineSpacing * 100) / 100;
          } else {
            const rawLh = (styleEl.style && styleEl.style.lineHeight) || (el.style && el.style.lineHeight) || '';
            const lhm = String(rawLh).match(/calc\(\s*1\.2em\s*([+-])\s*([\d.]+)px\s*\)/i);
            if (lhm) {
              const mag = parseFloat(lhm[2]) || 0;
              lineSpacing = lhm[1] === '-' ? -mag : mag;
            }
          }

          const rawShadow =
            (styleCs.textShadow && styleCs.textShadow !== 'none' ? styleCs.textShadow : '') ||
            (cs.textShadow && cs.textShadow !== 'none' ? cs.textShadow : '');
          const shadowParts = rawShadow ? rawShadow.split(/,(?![^(]*\))/) : [];
          const hasOutlineClass =
            el.classList.contains('px-text-outline') ||
            el.classList.contains('px-text-outline-lg') ||
            styleEl.classList.contains('px-text-outline') ||
            styleEl.classList.contains('px-text-outline-lg');
          const strokeWidth = Math.max(
            parseFloat(styleCs.webkitTextStrokeWidth || '0') || 0,
            parseFloat(cs.webkitTextStrokeWidth || '0') || 0
          );
          const hasCssStroke = strokeWidth > 0.05;
          const inferredOutline = hasOutlineClass || hasCssStroke || shadowParts.length >= 4;
          const inferredShadow = !inferredOutline && shadowParts.length >= 1;

          const outline = lblEdit.outline !== undefined ? Boolean(lblEdit.outline) : inferredOutline;
          const shadow = lblEdit.shadow !== undefined ? Boolean(lblEdit.shadow) : inferredShadow;

          let parsedShadowColor = '#000000';
          let parsedShadowAlpha = 1;
          if (rawShadow) {
            const colMatch = rawShadow.match(/rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/);
            if (colMatch) {
              const parsed = rgbToHexAndAlpha(colMatch[0]);
              parsedShadowColor = parsed.hex;
              parsedShadowAlpha = roundAlpha3(parsed.alpha);
            }
          }
          let parsedStrokeColor = '';
          if (hasCssStroke) {
            const sc = styleCs.webkitTextStrokeColor || cs.webkitTextStrokeColor || '';
            if (sc) parsedStrokeColor = rgbToHexAndAlpha(sc).hex;
          }

          const outlineColor = (
            lblEdit.outlineColor ||
            parsedStrokeColor ||
            (inferredOutline ? parsedShadowColor : '#000000')
          ).toUpperCase();
          const outlineAlpha = roundAlpha3(
            lblEdit.outlineAlpha !== undefined
              ? Number(lblEdit.outlineAlpha)
              : inferredOutline
              ? parsedShadowAlpha
              : 1
          );
          const rawOutlineW =
            lblEdit.outlineWidth !== undefined
              ? Number(lblEdit.outlineWidth)
              : lblEdit.outlineOffset !== undefined
              ? Number(lblEdit.outlineOffset)
              : hasCssStroke
              ? strokeWidth
              : styleEl.classList.contains('px-text-outline-lg') || el.classList.contains('px-text-outline-lg')
              ? 2
              : 1;
          const outlineWidth = Math.max(0, Math.min(5, Number.isFinite(rawOutlineW) ? rawOutlineW : 1));

          const shadowColor = (lblEdit.shadowColor || (!inferredOutline ? parsedShadowColor : '#000000')).toUpperCase();

          // Gradient extraction (Priority: labelEdits -> .px-label-gradient -> CSS background-clip:text)
          const white = { r: 255, g: 255, b: 255, a: 1 };
          let gradient = 0;
          let gradientTop = white;
          let gradientBottom = white;
          let fromCssBgClipGradient = false;

          if (lblEdit.gradient !== undefined) {
            const mode = Math.max(0, Math.min(3, Number(lblEdit.gradient) || 0));
            const topObj = hexAlphaToRgbaObj(
              lblEdit.gradientTop || '#FFFFFF',
              (lblEdit.gradientTopAlpha !== undefined ? Number(lblEdit.gradientTopAlpha) : 100) / 100
            );
            const botObj = hexAlphaToRgbaObj(
              lblEdit.gradientBottom || '#FFFFFF',
              (lblEdit.gradientBottomAlpha !== undefined ? Number(lblEdit.gradientBottomAlpha) : 100) / 100
            );
            if (!isIdentityWhiteGradientObj(mode, topObj, botObj)) {
              gradient = mode;
              gradientTop = topObj;
              gradientBottom = botObj;
            }
          } else if (el.classList.contains('px-label-gradient') || styleEl.classList.contains('px-label-gradient')) {
            const rawLblGrad =
              (styleEl.style && styleEl.style.getPropertyValue('--px-label-grad-bg')) ||
              (el.style && el.style.getPropertyValue('--px-label-grad-bg')) ||
              (styleCs && styleCs.getPropertyValue('--px-label-grad-bg')) ||
              (cs && cs.getPropertyValue('--px-label-grad-bg')) ||
              '';
            const parsed = parseCssLinearGradient(rawLblGrad);
            if (parsed && !isIdentityWhiteGradientObj(parsed.gradient, parsed.gradientTop, parsed.gradientBottom)) {
              gradient = parsed.gradient;
              gradientTop = parsed.gradientTop;
              gradientBottom = parsed.gradientBottom;
            }
          } else {
            const hasBgClipText =
              styleCs.backgroundClip === 'text' ||
              styleCs.webkitBackgroundClip === 'text' ||
              cs.backgroundClip === 'text' ||
              cs.webkitBackgroundClip === 'text';
            const bgImg =
              (styleCs.backgroundImage && styleCs.backgroundImage.includes('linear-gradient(')
                ? styleCs.backgroundImage
                : '') ||
              (cs.backgroundImage && cs.backgroundImage.includes('linear-gradient(') ? cs.backgroundImage : '');
            if (hasBgClipText && bgImg) {
              const parsed = parseCssLinearGradient(bgImg);
              if (parsed && !isIdentityWhiteGradientObj(parsed.gradient, parsed.gradientTop, parsed.gradientBottom)) {
                gradient = parsed.gradient;
                gradientTop = parsed.gradientTop;
                gradientBottom = parsed.gradientBottom;
                fromCssBgClipGradient = true;
              }
            }
          }

          let color = lblEdit.color
            ? lblEdit.color.toUpperCase()
            : fromCssBgClipGradient
            ? '#FFFFFF'
            : rgbToHexAndAlpha(styleCs.color || cs.color).hex;

          const value = extractRichTextValue(
            el,
            styleEl,
            color,
            isBold,
            isItalic,
            isUnderline,
            Boolean(lblEdit.color || fromCssBgClipGradient)
          );

          return {
            value,
            font: 'Default',
            fontSize,
            color,
            alignment: { h: alignH, v: alignV },
            lineSpacing,
            bold: isBold,
            italic: isItalic,
            underline: isUnderline,
            outline,
            outlineColor,
            outlineAlpha,
            outlineWidth,
            shadow,
            shadowColor,
            shadowOffset: Array.isArray(lblEdit.shadowOffset)
              ? { x: Number(lblEdit.shadowOffset[0]) || 1, y: Number(lblEdit.shadowOffset[1]) || 1 }
              : { x: 1, y: 1 },
            overflow: typeof lblEdit.overflow === 'number' ? lblEdit.overflow : 0,
            gradient,
            gradientTop,
            gradientBottom,
          };
        }

        function isPassThroughWrapper(el, spriteInfo, isText, isBtn) {
          if (spriteInfo || isText || isBtn) return false;
          if (el.hasAttribute('data-ui-view')) return true;
          if (el.getAttribute('data-craftland-unsupported') === 'true') return false;
          const hasSemanticIdentity =
            el.hasAttribute('data-craftland-name') ||
            el.hasAttribute('data-ui-role') ||
            el.hasAttribute('cname') ||
            Boolean(el.id);
          return !hasSemanticIdentity;
        }

        const rootKey = 'root';
        const rootSourceId =
          activeViewEl && activeViewEl.getAttribute('data-craftland-id')
            ? activeViewEl.getAttribute('data-craftland-id').trim()
            : null;
        const rootName =
          activeViewEl && activeViewEl.getAttribute('data-craftland-name')
            ? activeViewEl.getAttribute('data-craftland-name').trim()
            : 'Root';
        const rootSourceType =
          activeViewEl && activeViewEl.getAttribute('data-craftland-type')
            ? activeViewEl.getAttribute('data-craftland-type').trim()
            : null;
        rawEntities.push({
          key: rootKey,
          parentKey: null,
          entityType: 'UIRootEntity',
          name: rootName || 'Root',
          sourceEntityId: rootSourceId,
          sourceEntityType: rootSourceType,
          activeSelf: true,
          priority: 0,
          alpha: 100,
          transform: {
            rotate: 0,
            anchorMin: { x: 0, y: 0 },
            anchorMax: { x: 0, y: 0 },
            pivot: { x: 0.5, y: 0.5 },
            anchoredPosition: { x: canvasW / 2, y: canvasH / 2 },
            sizeDelta: { x: canvasW, y: canvasH },
            computedRect: { x: 0, y: 0, width: canvasW, height: canvasH },
          },
        });

        function walk(el, parentKey, parentRect, domPath) {
          if (shouldSkipElement(el)) return;

          const cs = getComputedStyle(el);
          const cssDecomp = decomposeCss2dTransform(el, cs);
          const elRect = measureUnrotatedRect(el, cs, cssDecomp);
          const cPath = getCanvasPath(el);

          const sourceEntityId = (el.getAttribute('data-craftland-id') || '').trim() || null;
          const sourceEntityType = (el.getAttribute('data-craftland-type') || '').trim() || null;
          const activeSelf = isCraftlandActive(el);

          const isBtn =
            el.tagName === 'BUTTON' ||
            el.classList.contains('px-btn') ||
            el.classList.contains('px-btn-square') ||
            el.getAttribute('role') === 'button' ||
            sourceEntityType === 'UIButtonEntity';
          const isText = isCompositeInlineTextElement(el);
          const spriteInfo = !isText ? resolveElementSpriteInfo(el, cs, cPath) : null;

          // Check for unsupported CSS features to report as advisory warnings
          const isBgClipTextGradient =
            isText && (cs.backgroundClip === 'text' || cs.webkitBackgroundClip === 'text');
          if (
            cs.backgroundImage &&
            cs.backgroundImage.includes('gradient(') &&
            !el.classList.contains('px-label-gradient') &&
            !isBgClipTextGradient &&
            !el.hasAttribute('data-slice-id')
          ) {
            warnings.push({
              type: 'unsupported-css-gradient',
              selector: cleanEntityName(el),
              message: `Element "${cleanEntityName(el)}" uses a CSS gradient without a sprite texture.`,
            });
          }

          if (isPassThroughWrapper(el, spriteInfo, isText, isBtn)) {
            const kids = Array.from(el.children);
            for (let i = 0; i < kids.length; i++) {
              walk(kids[i], parentKey, parentRect, `${domPath}/${kids[i].tagName.toLowerCase()}[${i}]`);
            }
            return;
          }

          const name = cleanEntityName(el);
          const nodeKey = `${domPath}:${name}`;
          priorityCounter += 10;
          const zAdjust = parseInt(cs.zIndex, 10);
          const priority = priorityCounter + (Number.isFinite(zAdjust) ? Math.max(-9, Math.min(9, zAdjust)) : 0);

          const isFullBleed =
            Math.abs(elRect.left - parentRect.left) <= 1.5 &&
            Math.abs(elRect.top - parentRect.top) <= 1.5 &&
            Math.abs(elRect.width - parentRect.width) <= 2.5 &&
            Math.abs(elRect.height - parentRect.height) <= 2.5 &&
            cs.position === 'absolute';

          const transform = computeCraftlandTransform(el, cs, elRect, parentRect, cPath, isFullBleed, cssDecomp);

          const unsupportedType =
            el.getAttribute('data-craftland-unsupported') === 'true'
              ? (el.getAttribute('data-craftland-type') || '').trim()
              : '';
          if (unsupportedType) {
            let passthroughProps = {};
            const rawProps = el.getAttribute('data-craftland-props');
            if (rawProps) {
              try {
                const parsed = JSON.parse(rawProps);
                if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
                  passthroughProps = parsed;
                }
              } catch {
                passthroughProps = {};
              }
            }
            const rawOpacity = parseFloat(cs.opacity || '1');
            const alpha = Math.round(Math.max(0, Math.min(1, Number.isFinite(rawOpacity) ? rawOpacity : 1)) * 100);
            rawEntities.push({
              key: nodeKey,
              parentKey,
              entityType: unsupportedType,
              name,
              sourceEntityId,
              sourceEntityType,
              activeSelf,
              priority,
              alpha,
              transform,
              passthroughProps,
            });
            const passthroughKids = Array.from(el.children).filter(c => !shouldSkipElement(c));
            for (let i = 0; i < passthroughKids.length; i++) {
              walk(
                passthroughKids[i],
                nodeKey,
                elRect,
                `${domPath}/${passthroughKids[i].tagName.toLowerCase()}[${i}]`
              );
            }
            return;
          }

          if (isText) {
            const textProps = extractTextProperties(el, cs, cPath);
            const { lblEdit, styleCs } = resolveLabelEditAndStyle(el, cs, cPath);
            const effOpacity =
              parseFloat(cs.opacity || '1') * (styleCs !== cs ? parseFloat(styleCs.opacity || '1') : 1);
            const alpha =
              typeof lblEdit.alpha === 'number'
                ? Math.round(lblEdit.alpha)
                : Math.round(Math.max(0, Math.min(1, effOpacity)) * 100);
            rawEntities.push({
              key: nodeKey,
              parentKey,
              entityType: 'UITextEntity',
              name,
              sourceEntityId,
              sourceEntityType,
              activeSelf,
              priority,
              alpha,
              transform,
              text: textProps,
            });
            return;
          }

          const visibleKids = Array.from(el.children).filter(c => !shouldSkipElement(c));
          const { colorHex, alphaPct } = resolveTintAndAlpha(el, cs, spriteInfo, cPath);
          const fillType = spriteInfo ? resolveFillType(el, cs, spriteInfo, cPath, elRect) : 0;
          const imgEdit = imageEdits[cPath] || {};
          const gradInfo = extractWidgetGradient(el, cs, imgEdit);

          if (isBtn) {
            const domFlipX =
              el.classList.contains('px-flip-active') &&
              (el.style.getPropertyValue('--px-flip-x') || cs.getPropertyValue('--px-flip-x') || '').trim() === '-1';
            const domFlipY =
              el.classList.contains('px-flip-active') &&
              (el.style.getPropertyValue('--px-flip-y') || cs.getPropertyValue('--px-flip-y') || '').trim() === '-1';
            const effBtnFlipX =
              typeof imgEdit.flipX === 'boolean' ? imgEdit.flipX : Boolean(domFlipX) !== Boolean(cssDecomp.cssFlipX);
            const effBtnFlipY =
              typeof imgEdit.flipY === 'boolean' ? imgEdit.flipY : Boolean(domFlipY) !== Boolean(cssDecomp.cssFlipY);
            if (effBtnFlipX !== effBtnFlipY || cssDecomp.cssFlipX || cssDecomp.cssFlipY) {
              warnings.push({
                type: 'unsupported-button-flip',
                selector: name,
                message: `Button "${name}" uses single-axis sprite flip, which Craftland UIButtonEntity MCP schema does not expose (use UIImageEntity for flipped sprites or 180deg rotation for both-axis flip).`,
              });
            }

            let hoistChild = null;
            let hoistData = null;
            let hasRealChildSprite = false;
            if (!spriteInfo && !sourceEntityId) {
              const fullBleedHoistCandidates = [];
              for (let i = 0; i < visibleKids.length; i++) {
                const child = visibleKids[i];
                const childCs = getComputedStyle(child);
                const childCssDecomp = decomposeCss2dTransform(child, childCs);
                const childRect = measureUnrotatedRect(child, childCs, childCssDecomp);
                const childPath = getCanvasPath(child);
                const childSprite = resolveElementSpriteInfo(child, childCs, childPath);
                if (!childSprite || childSprite.category === 'solid-color') continue;
                hasRealChildSprite = true;

                const isFullBleedMatch =
                  Math.abs(childRect.left - elRect.left) <= 2.5 &&
                  Math.abs(childRect.top - elRect.top) <= 2.5 &&
                  Math.abs(childRect.width - elRect.width) <= 4 &&
                  Math.abs(childRect.height - elRect.height) <= 4;
                if (!isFullBleedMatch) continue;

                const childVisibleKids = Array.from(child.children).filter(c => !shouldSkipElement(c));
                const childImgEdit = imageEdits[childPath] || {};
                const childDomFlipX =
                  child.classList.contains('px-flip-active') &&
                  (child.style.getPropertyValue('--px-flip-x') || childCs.getPropertyValue('--px-flip-x') || '').trim() === '-1';
                const childDomFlipY =
                  child.classList.contains('px-flip-active') &&
                  (child.style.getPropertyValue('--px-flip-y') || childCs.getPropertyValue('--px-flip-y') || '').trim() === '-1';
                const effChildFlipX =
                  typeof childImgEdit.flipX === 'boolean'
                    ? childImgEdit.flipX
                    : Boolean(childDomFlipX) !== Boolean(childCssDecomp.cssFlipX);
                const effChildFlipY =
                  typeof childImgEdit.flipY === 'boolean'
                    ? childImgEdit.flipY
                    : Boolean(childDomFlipY) !== Boolean(childCssDecomp.cssFlipY);
                const childFillType = resolveFillType(child, childCs, childSprite, childPath, childRect);
                const childTint = resolveTintAndAlpha(child, childCs, childSprite, childPath);
                const childTfEdit = transformEdits[childPath];
                const childHasRotation =
                  Math.abs(childCssDecomp.cssRotateDeg) >= 0.5 ||
                  Boolean(childTfEdit && Number(childTfEdit.rotate));
                const childCenterInvisible = Boolean(
                  childImgEdit.centerInvisible || child.classList.contains('px-9slice-no-center')
                );
                const isSafeLeafSprite =
                  !child.hasAttribute('data-craftland-id') &&
                  child.getAttribute('data-craftland-unsupported') !== 'true' &&
                  child.tagName !== 'BUTTON' &&
                  !child.classList.contains('px-btn') &&
                  !child.classList.contains('px-btn-square') &&
                  child.getAttribute('role') !== 'button' &&
                  !isCompositeInlineTextElement(child) &&
                  childVisibleKids.length === 0 &&
                  isCraftlandActive(child) === activeSelf &&
                  !childHasRotation &&
                  effChildFlipX === effChildFlipY &&
                  !childCssDecomp.cssFlipX &&
                  !childCssDecomp.cssFlipY &&
                  !childCenterInvisible &&
                  childFillType !== 3 &&
                  !(childTint.alphaPct < 100 && visibleKids.length > 1);

                fullBleedHoistCandidates.push({
                  idx: i,
                  child,
                  childCs,
                  childSprite,
                  childFillType,
                  childTint,
                  childImgEdit,
                  isSafeLeafSprite,
                });
              }

              if (
                fullBleedHoistCandidates.length === 1 &&
                fullBleedHoistCandidates[0].idx === 0 &&
                fullBleedHoistCandidates[0].isSafeLeafSprite
              ) {
                hoistData = fullBleedHoistCandidates[0];
                hoistChild = hoistData.child;
              } else if (hasRealChildSprite) {
                warnings.push({
                  type: 'button-fallback-with-child-image',
                  selector: name,
                  message: `Button "${name}" has no sprite of its own (fell back to T_34_M_WS_ICON_SQUARE.png) while wrapping a child image. Put data-slice-id directly on <button class="px-btn ..."> unless the child is intentionally smaller/flipped or part of a composite button.`,
                });
              }
            }

            const btnSp =
              spriteInfo ||
              (hoistData && hoistData.childSprite) || {
                sliceId: 'ws_t_34_m_ws_icon_square',
                fileId: 'b063b0439839b3d97a8fd2aa6a57ef8b',
                assetPath: 'lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png',
                slice9: null,
              };
            const effFillType = hoistData ? hoistData.childFillType : fillType;
            const effColorHex = hoistData
              ? colorHex !== '#FFFFFF'
                ? colorHex
                : hoistData.childTint.colorHex
              : colorHex;
            const effAlphaPct = hoistData
              ? Math.round((alphaPct * hoistData.childTint.alphaPct) / 100)
              : alphaPct;
            const effPressed = (
              imgEdit.pressedColor ||
              (hoistData && hoistData.childImgEdit.pressedColor) ||
              '#C5C5C5'
            ).toUpperCase();
            const effDisabled = (
              imgEdit.disableColor ||
              (hoistData && hoistData.childImgEdit.disableColor) ||
              '#808080'
            ).toUpperCase();
            const effGradInfo =
              gradInfo.gradient > 0
                ? gradInfo
                : hoistData
                ? extractWidgetGradient(hoistData.child, hoistData.childCs, hoistData.childImgEdit)
                : gradInfo;

            rawEntities.push({
              key: nodeKey,
              parentKey,
              entityType: 'UIButtonEntity',
              name,
              sourceEntityId,
              sourceEntityType,
              activeSelf,
              priority,
              alpha: effAlphaPct,
              transform,
              button: {
                sliceId: btnSp.sliceId || null,
                fileId: btnSp.fileId || null,
                assetPath: btnSp.assetPath || null,
                normal: effColorHex,
                highlight: effColorHex,
                pressed: effPressed,
                disabled: effDisabled,
                fillType: effFillType,
                slicedBorder: btnSp.slice9
                  ? {
                      top: btnSp.slice9[0],
                      right: btnSp.slice9[1],
                      bottom: btnSp.slice9[2],
                      left: btnSp.slice9[3],
                    }
                  : { top: 0, right: 0, bottom: 0, left: 0 },
                catalogSlice9: btnSp.nativeSlice9 ? [...btnSp.nativeSlice9] : null,
                disableCollider: Boolean(imgEdit.passthrough || el.classList.contains('px-btn-passthrough')),
                gradient: effGradInfo.gradient,
                gradientTop: effGradInfo.gradientTop,
                gradientBottom: effGradInfo.gradientBottom,
              },
            });

            const remainingKids = hoistChild ? visibleKids.filter(k => k !== hoistChild) : visibleKids;

            // If button itself has direct text and no child elements, emit a child UITextEntity
            const directText = Array.from(el.childNodes)
              .filter(n => n.nodeType === 3)
              .map(n => n.textContent || '')
              .join(' ')
              .replace(/\s+/g, ' ')
              .trim();
            if (directText && remainingKids.length === 0) {
              const lblKey = `${nodeKey}/Label`;
              priorityCounter += 10;
              rawEntities.push({
                key: lblKey,
                parentKey: nodeKey,
                entityType: 'UITextEntity',
                name: `${name}Txt`,
                sourceEntityId: null,
                sourceEntityType: null,
                activeSelf,
                priority: priorityCounter,
                alpha: 100,
                transform: {
                  rotate: 0,
                  anchorMin: { x: 0, y: 0 },
                  anchorMax: { x: 1, y: 1 },
                  pivot: { x: 0.5, y: 0.5 },
                  anchoredPosition: { x: 0, y: 0 },
                  sizeDelta: { x: 0, y: 0 },
                  computedRect: transform.computedRect,
                },
                text: extractTextProperties(el, cs, cPath),
              });
            }

            for (let i = 0; i < remainingKids.length; i++) {
              walk(remainingKids[i], nodeKey, elRect, `${domPath}/${remainingKids[i].tagName.toLowerCase()}[${i}]`);
            }
            return;
          }

          if (spriteInfo) {
            const domFlipX =
              el.classList.contains('px-flip-active') &&
              (el.style.getPropertyValue('--px-flip-x') || cs.getPropertyValue('--px-flip-x') || '').trim() === '-1';
            const domFlipY =
              el.classList.contains('px-flip-active') &&
              (el.style.getPropertyValue('--px-flip-y') || cs.getPropertyValue('--px-flip-y') || '').trim() === '-1';
            const imagePayload = {
              sliceId: spriteInfo.sliceId || null,
              fileId: spriteInfo.fileId || null,
              assetPath: spriteInfo.assetPath || null,
              color: colorHex,
              fillType,
              slicedBorder: spriteInfo.slice9
                ? {
                    top: spriteInfo.slice9[0],
                    right: spriteInfo.slice9[1],
                    bottom: spriteInfo.slice9[2],
                    left: spriteInfo.slice9[3],
                  }
                : { top: 0, right: 0, bottom: 0, left: 0 },
              catalogSlice9: spriteInfo.nativeSlice9 ? [...spriteInfo.nativeSlice9] : null,
              centerInvisible: Boolean(
                imgEdit.centerInvisible || el.classList.contains('px-9slice-no-center')
              ),
              fillDir: typeof imgEdit.fillDir === 'number' ? imgEdit.fillDir : 0,
              fillAmount: typeof imgEdit.fillAmount === 'number' ? imgEdit.fillAmount : 1,
              reverse: {
                x:
                  typeof imgEdit.flipX === 'boolean'
                    ? imgEdit.flipX
                    : Boolean(domFlipX) !== Boolean(cssDecomp.cssFlipX),
                y:
                  typeof imgEdit.flipY === 'boolean'
                    ? imgEdit.flipY
                    : Boolean(domFlipY) !== Boolean(cssDecomp.cssFlipY),
              },
              gradient: gradInfo.gradient,
              gradientTop: gradInfo.gradientTop,
              gradientBottom: gradInfo.gradientBottom,
            };

            // Alpha-cascade safety: if background has alpha < 100 and also has child entities,
            // emit a UIEmptyEntity container (alpha 100) + first-child UIImageEntity for the background,
            // UNLESS this node was imported directly as a Craftland UIImageEntity (keep 1:1 widget identity).
            const preserveImportedImage = Boolean(sourceEntityId && sourceEntityType === 'UIImageEntity');
            if (alphaPct < 100 && visibleKids.length > 0 && !preserveImportedImage) {
              rawEntities.push({
                key: nodeKey,
                parentKey,
                entityType: 'UIEmptyEntity',
                name,
                sourceEntityId,
                sourceEntityType,
                activeSelf,
                priority,
                alpha: 100,
                transform,
              });
              const bgKey = `${nodeKey}/Bg`;
              priorityCounter += 10;
              rawEntities.push({
                key: bgKey,
                parentKey: nodeKey,
                entityType: 'UIImageEntity',
                name: `${name}Bg`,
                sourceEntityId: null,
                sourceEntityType: null,
                activeSelf,
                priority: priorityCounter,
                alpha: alphaPct,
                transform: {
                  rotate: 0,
                  anchorMin: { x: 0, y: 0 },
                  anchorMax: { x: 1, y: 1 },
                  pivot: { x: 0.5, y: 0.5 },
                  anchoredPosition: { x: 0, y: 0 },
                  sizeDelta: { x: 0, y: 0 },
                  computedRect: transform.computedRect,
                },
                image: imagePayload,
              });
            } else {
              rawEntities.push({
                key: nodeKey,
                parentKey,
                entityType: 'UIImageEntity',
                name,
                sourceEntityId,
                sourceEntityType,
                activeSelf,
                priority,
                alpha: alphaPct,
                transform,
                image: imagePayload,
              });
            }

            for (let i = 0; i < visibleKids.length; i++) {
              walk(visibleKids[i], nodeKey, elRect, `${domPath}/${visibleKids[i].tagName.toLowerCase()}[${i}]`);
            }
            return;
          }

          // Structural container (UIEmptyEntity)
          rawEntities.push({
            key: nodeKey,
            parentKey,
            entityType: 'UIEmptyEntity',
            name,
            sourceEntityId,
            sourceEntityType,
            activeSelf,
            priority,
            alpha: alphaPct,
            transform,
          });

          for (let i = 0; i < visibleKids.length; i++) {
            walk(visibleKids[i], nodeKey, elRect, `${domPath}/${visibleKids[i].tagName.toLowerCase()}[${i}]`);
          }
        }

        try {
          const topChildren = Array.from(canvas.children);
          for (let i = 0; i < topChildren.length; i++) {
            walk(topChildren[i], rootKey, canvasRect, `root/${topChildren[i].tagName.toLowerCase()}[${i}]`);
          }
        } finally {
          if (revealStyle && revealStyle.parentNode) {
            revealStyle.parentNode.removeChild(revealStyle);
          }
        }

        // Flag duplicate sourceEntityId occurrences (e.g. copy-pasted HTML)
        const sourceIdCounts = new Map();
        for (const ent of rawEntities) {
          if (ent.sourceEntityId) {
            const list = sourceIdCounts.get(ent.sourceEntityId) || [];
            list.push(ent);
            sourceIdCounts.set(ent.sourceEntityId, list);
          }
        }
        for (const [sid, list] of sourceIdCounts.entries()) {
          if (list.length > 1) {
            for (const ent of list) {
              ent.sourceEntityIdAmbiguous = true;
            }
            warnings.push({
              type: 'duplicate-craftland-id',
              sourceEntityId: sid,
              entities: list.map(e => e.name),
              message: `Multiple elements share data-craftland-id="${sid}" (${list.map(e => e.name).join(', ')}); ID matching will treat this ID as ambiguous.`,
            });
          }
        }

        return {
          view: resolvedViewId,
          slug,
          importedUi,
          canvas: { width: canvasW, height: canvasH },
          rawEntities,
          warnings,
        };
      },
      { targetView: opts.view, canvasW: opts.width, canvasH: opts.height, diskUiEditsFallback }
    );

    const keyToId = new Map();
    for (const ent of extracted.rawEntities) {
      keyToId.set(ent.key, stableId(ent.key));
    }

    const entities = extracted.rawEntities.map(ent => {
      const { key, parentKey, ...rest } = ent;
      return {
        id: keyToId.get(key),
        parentId: parentKey ? keyToId.get(parentKey) || null : null,
        ...rest,
      };
    });

    const plan = {
      format: 'craftland-ui-entity-plan/v2',
      sourceHtml: pagePath.replace(/\\/g, '/'),
      slug: extracted.slug,
      importedUi: extracted.importedUi || null,
      view: extracted.view,
      canvas: extracted.canvas,
      entityCount: entities.length,
      warnings: extracted.warnings,
      entities,
    };

    const jsonText = JSON.stringify(plan, null, 2) + '\n';
    if (opts.out) {
      const outPath = path.resolve(opts.out);
      fs.mkdirSync(path.dirname(outPath), { recursive: true });
      fs.writeFileSync(outPath, jsonText, 'utf8');
    } else {
      process.stdout.write(jsonText);
    }
  } finally {
    await browser.close();
  }
}

main().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
