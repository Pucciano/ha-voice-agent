/*
 * x1-map-card - Lovelace custom card for the X1 Omni robot vacuum.
 *
 * 2D map (SVG) with room selection and a map editor (rename, merge, divide,
 * boundaries, cleaning order, area cleaning) plus a 3D view rendered on a plain
 * canvas with an own projection. Vanilla web component: no imports, no CDN, no
 * build step, no external libraries.
 *
 * Commands are published through mqtt.publish; results arrive on the edit
 * entity (see the config keys below).
 *
 * Input handling uses pointer events only (no click handlers): the card is
 * meant to sit inside a button-card that prevents the synthetic click on touch.
 *
 * Config (all optional):
 *   geometry_entity, meta_entity, image_entity, vacuum_entity, edit_entity,
 *   edit_topic, clean_segments_topic, editable (true), height (460)
 */
(() => {
'use strict';

if (customElements.get('x1-map-card')) return;

/* ------------------------------------------------------------------ */
/* Constants                                                           */
/* ------------------------------------------------------------------ */

const DEFAULTS = {
  geometry_entity: 'sensor.x1_omni_map_geometry',
  meta_entity: 'sensor.x1_omni_rooms',
  image_entity: 'image.x1_omni_map',
  vacuum_entity: 'vacuum.x1_omni',
  edit_entity: 'sensor.x1_omni_map_edit',
  edit_topic: 'ecovacs-local/x1-omni/command/map_edit',
  clean_segments_topic: 'ecovacs-local/x1-omni/command/clean_segments',
  editable: true,
  height: 460,
  title: 'Karte',
  floorplan: true,        // draw the aligned floor plan (walls, doors, windows) when present         // false or '' = no title (e.g. inside a titled section)
};

const SUBTYPES = {
  0: 'Zimmer', 1: 'Wohnzimmer', 3: 'Schlafzimmer', 4: 'Büro', 5: 'Küche',
  6: 'Badezimmer', 9: 'Lagerraum', 10: 'Kinderzimmer', 12: 'Flur',
};
// Inferred from positions, not verified: labelled with "?".
const FURN_NAMES = { 2: 'Sofa?', 4: 'Esstisch?', 5: 'Couchtisch?', 6: 'TV-Möbel?', 8: 'Bett?', 10: 'WC?' };
const FURN_HEIGHTS = { 2: 800, 4: 750, 5: 450, 6: 500, 8: 500, 10: 400 };
const FURN_DEFAULT_H = 600;

const TINTS = ['#E9D8C4', '#DCE3D5', '#D8E0E6', '#EBD3CB', '#E4DCC0', '#D6D3E3', '#CFE0DB', '#EADFCF'];

const BUSY_STATES = new Set(['cleaning', 'returning', 'paused', 'unavailable', 'unknown']);

const TOOLS = [
  { id: 'rooms', label: 'Räume', edit: false },
  { id: 'rename', label: 'Umbenennen', edit: true },
  { id: 'merge', label: 'Zusammenführen', edit: true },
  { id: 'divide', label: 'Teilen', edit: true },
  { id: 'bounds', label: 'Grenzen', edit: true },
  { id: 'order', label: 'Reihenfolge', edit: true },
  { id: 'area', label: 'Bereich', edit: true },
];

const BOUND_LABELS = { vw: 'Sperrzone', mw: 'Wischsperre' };

const ACCENT = '#A86F43';
const HINT_NO_EDIT = 'Bearbeiten nur, wenn der Roboter in der Station ist';
const WALL_H = 900;
const WALL_T = 60;
const WINDOW_SILL_H = 450; // windows: a low parapet, so the opening shows
const LABEL_Z = 950;
const RESULT_TIMEOUT_MS = 30000;

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const fmtM = (mm) => (mm / 1000).toFixed(1).replace('.', ',');
const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const SVG_NS = 'http://www.w3.org/2000/svg';

function h(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const k of Object.keys(attrs)) {
      const v = attrs[k];
      if (v == null || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else node.setAttribute(k, v === true ? '' : v);
    }
  }
  for (const kid of kids) if (kid != null && kid !== false) node.append(kid);
  return node;
}

function svg(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) for (const k of Object.keys(attrs)) node.setAttribute(k, attrs[k]);
  return node;
}

function pointInPoly(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0], yi = poly[i][1], xj = poly[j][0], yj = poly[j][1];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function distToSeg(px, py, ax, ay, bx, by) {
  const dx = bx - ax, dy = by - ay;
  const l2 = dx * dx + dy * dy;
  let t = l2 ? ((px - ax) * dx + (py - ay) * dy) / l2 : 0;
  t = clamp(t, 0, 1);
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

function bboxOf(pts) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const p of pts) {
    if (p[0] < x0) x0 = p[0];
    if (p[0] > x1) x1 = p[0];
    if (p[1] < y0) y0 = p[1];
    if (p[1] > y1) y1 = p[1];
  }
  return [x0, y0, x1, y1];
}

function polyArea(poly) {
  let a = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    a += poly[j][0] * poly[i][1] - poly[i][0] * poly[j][1];
  }
  return a / 2;
}

function polyCentroid(poly) {
  const a = polyArea(poly);
  if (Math.abs(a) < 1e-6) { const b = bboxOf(poly); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; }
  let cx = 0, cy = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const f = poly[j][0] * poly[i][1] - poly[i][0] * poly[j][1];
    cx += (poly[j][0] + poly[i][0]) * f;
    cy += (poly[j][1] + poly[i][1]) * f;
  }
  return [cx / (6 * a), cy / (6 * a)];
}

const roundPt = (p) => [Math.round(p[0]), Math.round(p[1])];
const copyPts = (pts) => pts.map((p) => [p[0], p[1]]);

// Colour helpers: colours are plain [r, g, b] arrays.
function parseRgb(str, fallback) {
  const m = /rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/.exec(str || '');
  return m ? [+m[1], +m[2], +m[3]] : fallback;
}
function hexRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const mixRgb = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const rgbStr = (c, k = 1) =>
  `rgb(${Math.round(clamp(c[0] * k, 0, 255))},${Math.round(clamp(c[1] * k, 0, 255))},${Math.round(clamp(c[2] * k, 0, 255))})`;
const luminance = (c) => (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255;

/**
 * Tap semantics for buttons using pointer events only: pointerdown + pointerup
 * on the same element without much movement. Elements carrying the class "off"
 * ignore the tap. Also reacts to Enter/Space for keyboard use.
 */
function onTap(node, fn) {
  let st = null;
  const release = () => { st = null; node.classList.remove('press'); };
  node.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    st = { x: e.clientX, y: e.clientY, id: e.pointerId };
    node.classList.add('press');
  });
  node.addEventListener('pointerup', (e) => {
    const s = st;
    release();
    if (!s || s.id !== e.pointerId) return;
    if (Math.hypot(e.clientX - s.x, e.clientY - s.y) > 14) return;
    if (node.classList.contains('off')) return;
    fn(e);
  });
  node.addEventListener('pointercancel', release);
  node.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') release(); });
  node.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && !node.classList.contains('off')) { e.preventDefault(); fn(e); }
  });
}

/* ------------------------------------------------------------------ */
/* Styles                                                              */
/* ------------------------------------------------------------------ */

const CSS = `
:host { display: block; font-family: var(--wd-font, 'Figtree', system-ui, sans-serif); color: var(--wd-ink, #2B2420); }
* { box-sizing: border-box; }
[hidden] { display: none !important; }
.card { position: relative; background: var(--wd-card, #FAF6F1); border-radius: 20px; padding: 12px;
  -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; -webkit-tap-highlight-color: transparent; }
.head { display: flex; align-items: center; justify-content: space-between; margin: 0 2px 10px; }
.head .title:empty { display: none; }
.head .title:empty + .seg { margin-left: auto; }
.title { font-size: 17px; font-weight: 800; letter-spacing: .01em; }
.seg { display: inline-flex; background: var(--wd-surface2, #F2E9DF); border-radius: 14px; padding: 3px; gap: 2px; }
.seg button { font: inherit; font-size: 13px; font-weight: 800; min-width: 52px; min-height: 36px; border: 0; border-radius: 11px;
  background: transparent; color: var(--wd-muted, #5B4D44); cursor: pointer; touch-action: manipulation; }
.seg button.active { background: var(--wd-card, #FAF6F1); color: var(--wd-ink, #2B2420); box-shadow: 0 1px 3px rgba(43,36,32,.18); }

.surface { position: relative; width: 100%; border-radius: 16px; overflow: hidden; background: var(--wd-surface2, #F2E9DF);
  touch-action: none; cursor: grab; }
.surface.drag { cursor: grabbing; }
.map2d, .map3d, .overlay { position: absolute; left: 0; top: 0; width: 100%; height: 100%; pointer-events: none; }
.map2d { overflow: hidden; }
.map2d polygon, .map2d polyline, .map2d line, .map2d rect { vector-effect: non-scaling-stroke; }
.overlay { overflow: hidden; }
.surface[data-mode="2d"] .map3d { display: none; }
.surface[data-mode="3d"] .map2d, .surface[data-mode="3d"] .overlay { display: none; }

.room { fill: transparent; stroke: none; }
.room.sel { fill: rgba(168,111,67,.26); stroke: ${ACCENT}; stroke-width: 2.2; }
.room.keep { fill: rgba(46,125,50,.20); stroke: var(--wd-home, #2E7D32); stroke-width: 2.2; }
.room.dim { fill: var(--wd-surface2, #F2E9DF); fill-opacity: .62; }
.room.pick { stroke: var(--wd-line-strong, rgba(43,36,32,.22)); stroke-width: 1.2; }
.pw { stroke-linecap: round; fill: none; }
.pw.wall { stroke: var(--wd-ink, #2B2420); stroke-opacity: .55; stroke-width: 2.6; }
.pw.window { stroke: #6FA3C1; stroke-width: 3.4; }
.pw.door { stroke: var(--wd-muted, #5B4D44); stroke-opacity: .45; stroke-width: 1.2; stroke-dasharray: 3 3; }
.furn { fill: none; stroke: var(--wd-muted, #5B4D44); stroke-opacity: .5; stroke-width: 1.2; }
.bd { fill: none; stroke-width: 2.2; stroke-linejoin: round; stroke-linecap: round; }
.bd.vw { stroke: #B5483C; }
.bd.mw { stroke: #3B7EA1; stroke-dasharray: 8 5; }
.bd.vw.rect { fill: rgba(181,72,60,.15); }
.bd.mw.rect { fill: rgba(59,126,161,.15); }
.bd.faded { opacity: .6; }
.bd.prom { stroke-width: 3.4; }
.bd.vw.rect.prom { fill: rgba(181,72,60,.2); }
.bd.mw.rect.prom { fill: rgba(59,126,161,.2); }
.bd.sel { stroke-width: 4.2; }
.cut { fill: none; stroke: ${ACCENT}; stroke-width: 3; stroke-linecap: round; stroke-dasharray: 10 6; }
.area { fill: rgba(168,111,67,.18); stroke: ${ACCENT}; stroke-width: 2.5; }

.ov { position: absolute; left: 0; top: 0; will-change: transform; pointer-events: none; }
.pill { display: flex; align-items: center; gap: 5px; white-space: nowrap; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 700;
  background: var(--wd-card, #FAF6F1); color: var(--wd-ink, #2B2420); border: 1px solid var(--wd-line-strong, rgba(43,36,32,.22));
  opacity: .94; }
.pill.sel { background: #F3DFCC; border-color: ${ACCENT}; color: #2B2420; }
.pill.keep { background: #DDEBD9; border-color: var(--wd-home, #2E7D32); color: #2B2420; }
.pill.dim { opacity: .5; }
.pill .num { display: inline-flex; align-items: center; justify-content: center; min-width: 20px; height: 20px; border-radius: 10px;
  margin: -1px -6px -1px -6px; padding: 0 5px; background: ${ACCENT}; color: #fff; font-size: 12px; font-weight: 800; }
.handle { width: 28px; height: 28px; border-radius: 50%; background: var(--wd-card, #FAF6F1); border: 3px solid ${ACCENT};
  box-shadow: 0 1px 5px rgba(43,36,32,.3); }
.robot { width: 22px; height: 22px; border-radius: 50%; background: ${ACCENT}; border: 2px solid var(--wd-card, #FAF6F1);
  box-shadow: 0 1px 3px rgba(43,36,32,.35); }
.robot i { position: absolute; left: 50%; top: 50%; width: 10px; height: 3px; margin-top: -1.5px; border-radius: 2px; background: #fff;
  transform-origin: 0 50%; }
.charger { width: 15px; height: 15px; border-radius: 50%; background: var(--wd-home, #2E7D32); border: 2px solid var(--wd-card, #FAF6F1);
  box-shadow: 0 1px 3px rgba(43,36,32,.3); }

.empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; text-align: center;
  padding: 24px; font-size: 14px; font-weight: 700; color: var(--wd-muted, #5B4D44); pointer-events: none; }
.toast { position: absolute; left: 50%; bottom: 12px; transform: translateX(-50%); max-width: 92%; padding: 9px 16px; border-radius: 14px;
  background: var(--wd-ink, #2B2420); color: var(--wd-card, #FAF6F1); font-size: 13px; font-weight: 700; text-align: center;
  pointer-events: none; opacity: 0; transition: opacity .2s; z-index: 5; }
.toast.show { opacity: 1; }
.toast.err { background: var(--wd-warn-bg, #FCEBD0); color: var(--wd-warn-ink, #7A4500); border: 1px solid var(--wd-warn-ink, #7A4500); }
.toast.ok { background: var(--wd-ok-bg, #E3F0E0); color: var(--wd-ok-ink, #1F5E23); border: 1px solid var(--wd-ok-ink, #1F5E23); }

.toolbar { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
button.chip, button.btn { font: inherit; font-size: 13px; font-weight: 700; min-height: 40px; padding: 0 14px; border-radius: 14px;
  border: 1px solid var(--wd-line-strong, rgba(43,36,32,.22)); background: var(--wd-card, #FAF6F1); color: var(--wd-ink, #2B2420);
  cursor: pointer; touch-action: manipulation; }
button.chip.active { background: var(--wd-accent-bg, rgba(196,138,90,.20)); border-color: ${ACCENT}; }
button.chip.dim { opacity: .45; }
button.chip.press, button.btn.press { transform: scale(.97); }
button.btn.primary { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
button.btn.primary.danger { background: #B5483C; border-color: #B5483C; color: #fff; }
button.btn.danger { color: #9C2F25; border-color: rgba(181,72,60,.55); }
button.off { opacity: .45; cursor: default; }
.note { margin: 8px 2px 0; font-size: 12px; font-weight: 600; color: var(--wd-muted, #5B4D44); }

.panel { margin-top: 10px; background: var(--wd-surface2, #F2E9DF); border-radius: 16px; padding: 12px; min-height: 60px;
  display: flex; flex-direction: column; gap: 10px; }
.panel .hint { font-size: 13px; font-weight: 600; color: var(--wd-muted, #5B4D44); line-height: 1.4; }
.panel .line { font-size: 14px; font-weight: 700; line-height: 1.35; }
.panel .sub { font-size: 12px; font-weight: 600; color: var(--wd-muted, #5B4D44); }
.panel .warn { font-size: 12px; font-weight: 600; line-height: 1.4; padding: 8px 10px; border-radius: 12px;
  background: var(--wd-warn-bg, #FCEBD0); color: var(--wd-warn-ink, #7A4500); }
.panel .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.panel input.name { width: 100%; min-height: 44px; border-radius: 12px; border: 1px solid var(--wd-line-strong, rgba(43,36,32,.22));
  background: var(--wd-card, #FAF6F1); color: var(--wd-ink, #2B2420); font: inherit; font-size: 16px; padding: 0 12px;
  -webkit-user-select: text; user-select: text; outline: none; }
.panel input.name:focus { border-color: ${ACCENT}; }

.modal { position: absolute; inset: 0; z-index: 10; display: flex; align-items: center; justify-content: center; border-radius: 20px;
  background: rgba(43,36,32,.4); }
.dlg { width: calc(100% - 32px); max-width: 340px; background: var(--wd-card, #FAF6F1); border-radius: 18px; padding: 18px;
  display: flex; flex-direction: column; gap: 10px; box-shadow: 0 8px 30px rgba(0,0,0,.3); }
.dlg .dt { font-size: 16px; font-weight: 800; }
.dlg .dx { font-size: 14px; font-weight: 500; line-height: 1.45; color: var(--wd-muted, #5B4D44); }
.dlg .row { display: flex; gap: 8px; justify-content: flex-end; margin-top: 6px; }
`;

/* ------------------------------------------------------------------ */
/* The card                                                            */
/* ------------------------------------------------------------------ */

class X1MapCard extends HTMLElement {
  static getStubConfig() {
    return { editable: true, height: 460 };
  }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._cfg = null;
    this._hass = null;
    this._built = false;

    this._mode = '2d';
    this._tool = 'rooms';
    this._ts = { sel: [] };

    this._geo = null;
    this._names = new Map();
    this._meta = null;
    this._vac = 'none';
    this._objs = {};
    this._keys = {};

    this._w = 0;
    this._h = 0;
    this._view = null;      // 2D view: { cx, cy, s } (mm centre, px per mm)
    this._fitScale = 1;
    this._needFit = true;
    this._userView = false;
    this._rasterUrl = '';
    this._rasterWant = '';

    this._cam = { yaw: -30, pitch: 50, zoom: 1 };
    this._scene = null;
    this._pal = null;
    this._palAt = 0;
    this._palSig = '';

    this._ptrs = new Map();
    this._gesture = null;
    this._lastTap = null;
    this._ovItems = [];

    this._pending = null;
    this._drawQ = 0;
    this._toastT = 0;
    this._panelKey = '';
  }

  /* ------------------------- lifecycle ------------------------- */

  setConfig(config) {
    const cfg = Object.assign({}, DEFAULTS, config && typeof config === 'object' ? config : {});
    cfg.height = clamp(Number(cfg.height) || DEFAULTS.height, 200, 1400);
    cfg.editable = cfg.editable !== false;
    this._cfg = cfg;
    if (!this._built) this._build();
    this._surface.style.height = cfg.height + 'px';
    const titleEl = this.shadowRoot.querySelector('.head .title');
    if (titleEl) titleEl.textContent = cfg.title ? String(cfg.title) : '';
    this._keys = {};
    this._objs = {};
    if (!cfg.editable && this._tool !== 'rooms') this._tool = 'rooms';
    this._ts = this._freshState(this._tool);
    if (this._hass) this._sync(true);
    this._renderToolbar();
    this._renderPanel();
    this._scheduleDraw();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._cfg) return;
    this._sync(false);
    this._checkTheme();
  }

  get hass() {
    return this._hass;
  }

  getCardSize() {
    return 8;
  }

  connectedCallback() {
    if (this._ro) this._ro.observe(this._surface);
    this._onResize();
  }

  disconnectedCallback() {
    if (this._ro) this._ro.disconnect();
    if (this._drawQ) cancelAnimationFrame(this._drawQ);
    this._drawQ = 0;
    clearTimeout(this._toastT);
  }

  /** Re-read the palette (call after changing the --wd-* custom properties). */
  refreshTheme() {
    this._palette(true);
    this._scheduleDraw();
  }

  /* --------------------------- DOM shell --------------------------- */

  _build() {
    this._built = true;
    this.shadowRoot.innerHTML = `<style>${CSS}</style>
<div class="card">
  <div class="head"><div class="title">Karte</div><div class="seg"></div></div>
  <div class="surface" data-mode="2d">
    <svg class="map2d" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="none">
      <image class="raster" preserveAspectRatio="none" opacity="0.9"></image>
      <g class="shapes"></g>
    </svg>
    <div class="overlay"></div>
    <canvas class="map3d"></canvas>
    <div class="empty" hidden>Kartendaten nicht verfügbar</div>
    <div class="toast"></div>
  </div>
  <div class="toolbar"></div>
  <div class="note" hidden></div>
  <div class="panel"></div>
  <div class="modal" hidden></div>
  <span class="probe" hidden></span>
</div>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this._card = $('.card');
    this._surface = $('.surface');
    this._svg = $('.map2d');
    this._raster = $('.raster');
    this._gShapes = $('.shapes');
    this._overlay = $('.overlay');
    this._canvas = $('.map3d');
    this._empty = $('.empty');
    this._toastEl = $('.toast');
    this._toolbar = $('.toolbar');
    this._note = $('.note');
    this._panel = $('.panel');
    this._modal = $('.modal');
    this._probe = $('.probe');

    // Keep pointer/touch/mouse events inside the card: the outer button-card
    // must not treat them as its own tap.
    for (const type of ['pointerdown', 'pointerup', 'pointermove', 'pointercancel',
      'touchstart', 'touchend', 'touchmove', 'mousedown', 'mouseup', 'click']) {
      this._card.addEventListener(type, (e) => e.stopPropagation());
    }

    const seg = $('.seg');
    this._segBtns = {};
    for (const m of ['2d', '3d']) {
      const b = h('button', { type: 'button', text: m.toUpperCase() });
      onTap(b, () => this._setMode(m));
      this._segBtns[m] = b;
      seg.append(b);
    }
    this._updateSeg();

    const s = this._surface;
    s.addEventListener('pointerdown', (e) => this._pDown(e));
    s.addEventListener('pointermove', (e) => this._pMove(e));
    s.addEventListener('pointerup', (e) => this._pUp(e));
    s.addEventListener('pointercancel', (e) => this._pCancel(e));
    s.addEventListener('wheel', (e) => this._onWheel(e), { passive: false });
    s.addEventListener('contextmenu', (e) => e.preventDefault());

    this._ro = new ResizeObserver(() => this._onResize());
    if (this.isConnected) this._ro.observe(s);
  }

  _updateSeg() {
    for (const m of ['2d', '3d']) {
      this._segBtns[m].classList.toggle('active', this._mode === m);
      this._segBtns[m].setAttribute('aria-pressed', String(this._mode === m));
    }
  }

  _onResize() {
    if (!this._built) return;
    const w = this._surface.clientWidth;
    const hh = this._surface.clientHeight;
    if (!w || !hh) return;
    this._w = w;
    this._h = hh;
    if (this._needFit || !this._view || !this._userView) this._fit();
    this._scheduleDraw();
  }

  _scheduleDraw() {
    if (this._drawQ || !this._built) return;
    this._drawQ = requestAnimationFrame(() => {
      this._drawQ = 0;
      this._empty.hidden = this._hasContent();
      if (this._mode === '2d') this._draw2D();
      else this._render3D();
    });
  }

  /* ------------------------------ data ------------------------------ */

  _sync(force) {
    const hass = this._hass;
    const c = this._cfg;
    if (!hass || !c) return;
    const st = hass.states || {};
    const o = this._objs;
    let redraw = false;
    let ui = false;

    const g = st[c.geometry_entity];
    if (force || g !== o.geo) {
      o.geo = g;
      const a = g && g.attributes;
      const key = a ? `${g.state}|${a.mid}|${a.rev}|${Array.isArray(a.rooms) ? a.rooms.length : 0}` : 'none';
      if (force || key !== this._keys.geo) {
        this._keys.geo = key;
        this._ingestGeo(g);
        redraw = true;
        ui = true;
      }
    }

    const m = st[c.meta_entity];
    if (force || m !== o.meta) {
      o.meta = m;
      const a = m && m.attributes;
      const key = a ? JSON.stringify([a.width, a.height, a.origin, a.robot, a.charger]) : 'none';
      if (force || key !== this._keys.meta) {
        this._keys.meta = key;
        this._ingestMeta(m);
        if (!this._geo) this._needFit = true;
        redraw = true;
      }
    }

    const im = st[c.image_entity];
    if (force || im !== o.img) {
      o.img = im;
      const url = (im && im.attributes && im.attributes.entity_picture) || '';
      if (force || url !== this._keys.img) {
        this._keys.img = url;
        this._setRaster(url);
      }
    }

    const v = st[c.vacuum_entity];
    const vs = v ? String(v.state) : 'none';
    if (force || vs !== this._keys.vac) {
      this._keys.vac = vs;
      this._vac = vs;
      ui = true;
    }

    const e = st[c.edit_entity];
    if (force || e !== o.edit) {
      o.edit = e;
      this._checkResult(e);
    }

    if (ui) this._afterStateChange();
    if (redraw) this._scheduleDraw();
  }

  _ingestGeo(g) {
    const prev = this._geo;
    const a = g && g.attributes;
    this._scene = null;
    if (!a || !Array.isArray(a.rooms)) { this._geo = null; this._names = new Map(); return; }

    const rooms = [];
    for (const r of a.rooms) {
      if (!r || !Array.isArray(r.poly)) continue;
      const poly = r.poly.filter((p) => Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]));
      if (poly.length < 3) continue;
      rooms.push({
        id: Number(r.id),
        name: typeof r.name === 'string' ? r.name.trim() : '',
        subtype: Number(r.subtype) || 0,
        label: Array.isArray(r.label) && isFinite(r.label[0]) && isFinite(r.label[1]) ? r.label : polyCentroid(poly),
        order: Number(r.order) || 0,
        neighbours: Array.isArray(r.neighbours) ? r.neighbours.map(Number) : [],
        prefs: Array.isArray(r.prefs) ? r.prefs : [],
        poly,
        bb: bboxOf(poly),
        area: Math.abs(polyArea(poly)),
      });
    }
    if (!rooms.length) {
      if (prev) this._needFit = true;  // new map without contours: fit the raster instead
      this._geo = null; this._names = new Map(); return;
    }

    const validB = (b) => b && Array.isArray(b.pts) && b.pts.length >= 2 &&
      b.pts.every((p) => Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]));
    const bd = a.boundaries && typeof a.boundaries === 'object' ? a.boundaries : {};
    const geo = {
      mid: String(a.mid == null ? '' : a.mid),
      rev: a.rev,
      rooms,
      byId: new Map(rooms.map((r) => [r.id, r])),
      walls: Array.isArray(a.walls) ? a.walls.filter((w) => Array.isArray(w) && w.length >= 4) : [],
      furniture: Array.isArray(a.furniture) ? a.furniture.filter((f) => f && Array.isArray(f.pts) && f.pts.length >= 3) : [],
      vw: Array.isArray(bd.vw) ? bd.vw.filter(validB) : [],
      mw: Array.isArray(bd.mw) ? bd.mw.filter(validB) : [],
      plan: null,
    };
    const pl = a.plan && typeof a.plan === 'object' ? a.plan : null;
    if (pl) {
      const okPoly = (q) => Array.isArray(q) && q.length >= 3 &&
        q.every((pt) => Array.isArray(pt) && isFinite(pt[0]) && isFinite(pt[1]));
      const planRooms = (Array.isArray(pl.rooms) ? pl.rooms : []).filter((r) => r && okPoly(r.poly)).map((r) => {
        const poly = r.poly.map((pt) => [+pt[0], +pt[1]]);
        return { name: String(r.name || ''), poly, bb: bboxOf(poly), robot: r.robot_room == null ? null : Number(r.robot_room) };
      });
      const planWalls = (Array.isArray(pl.walls) ? pl.walls : []).filter((w) => Array.isArray(w) && w.length >= 5 &&
        [0, 1, 2, 3].every((i) => isFinite(w[i])) && ['wall', 'door', 'window'].includes(w[4]));
      if (planRooms.length || planWalls.length) geo.plan = { rooms: planRooms, walls: planWalls };
    }
    this._geo = geo;
    this._names = this._computeNames(rooms);

    if (!prev || prev.mid !== geo.mid) this._needFit = true;

    // Stale tool state (room ids may have changed) is dropped; the rooms
    // selection is just filtered, the area rectangle does not depend on rooms.
    if (this._tool === 'rooms') {
      this._ts.sel = this._ts.sel.filter((id) => geo.byId.has(id));
    } else if (this._tool !== 'area' && prev && !this._pending) {
      this._ts = this._freshState(this._tool);
    }
  }

  _ingestMeta(m) {
    const a = m && m.attributes;
    if (!a) { this._meta = null; return; }
    const o = a.origin;
    const okOrigin = o && isFinite(o.x0_mm) && isFinite(o.y0_mm) && o.mm_per_px > 0 && a.width > 0 && a.height > 0;
    const pose = (p) => (p && isFinite(p.x) && isFinite(p.y) ? { x: +p.x, y: +p.y, a: isFinite(p.a) ? +p.a : 0 } : null);
    this._meta = {
      raster: okOrigin ? { x0: +o.x0_mm, y0: +o.y0_mm, mpp: +o.mm_per_px, w: +a.width, h: +a.height } : null,
      robot: pose(a.robot),
      charger: pose(a.charger),
    };
  }

  /** Preload the raster so the old image stays visible until the new one is ready. */
  _setRaster(url) {
    this._rasterWant = url;
    if (!url) { this._rasterUrl = ''; this._raster.removeAttribute('href'); return; }
    if (url === this._rasterUrl) return;
    const img = new Image();
    img.onload = () => {
      if (this._rasterWant !== url) return;
      this._rasterUrl = url;
      this._raster.setAttribute('href', url);
      if (!this._geo) this._scheduleDraw();  // raster-only view: drop the placeholder
    };
    img.src = url;
  }

  _computeNames(rooms) {
    const names = new Map();
    const counters = {};
    for (const r of [...rooms].sort((a, b) => a.id - b.id)) {
      if (r.name) { names.set(r.id, r.name); continue; }
      const label = SUBTYPES[r.subtype] || 'Raum';
      counters[label] = (counters[label] || 0) + 1;
      names.set(r.id, label + counters[label]);
    }
    return names;
  }

  _name(id) {
    return this._names.get(id) || `Raum ${id}`;
  }

  _isGeneratedName(text, room) {
    const t = (text || '').trim();
    if (!t) return true;
    if (room && !room.name && t === this._name(room.id)) return true;
    return Object.values(SUBTYPES).some((l) => new RegExp('^' + escRe(l) + '\\d+$').test(t));
  }

  /** Next free "<label><n>" among all other rooms' display names. */
  _nextFreeName(label, exceptId) {
    const used = new Set();
    const re = new RegExp('^' + escRe(label) + '(\\d+)$');
    this._names.forEach((nm, id) => {
      if (id === exceptId) return;
      const m = re.exec(nm);
      if (m) used.add(+m[1]);
    });
    let n = 1;
    while (used.has(n)) n++;
    return label + n;
  }

  _contentBBox() {
    if (this._geo) {
      const bbs = this._geo.rooms.map((r) => r.bb);
      if (this._usePlan()) for (const r of this._geo.plan.rooms) bbs.push(r.bb);
      return [Math.min(...bbs.map((b) => b[0])), Math.min(...bbs.map((b) => b[1])),
        Math.max(...bbs.map((b) => b[2])), Math.max(...bbs.map((b) => b[3]))];
    }
    const r = this._meta && this._meta.raster;
    if (r) return [r.x0, r.y0 - r.h * r.mpp, r.x0 + r.w * r.mpp, r.y0];
    return null;
  }

  _usePlan() {
    return !!(this._geo && this._geo.plan && this._cfg && this._cfg.floorplan !== false);
  }

  _canEdit() {
    if (!this._cfg || !this._cfg.editable || !this._geo) return false;
    const v = this._hass && this._hass.states ? this._hass.states[this._cfg.vacuum_entity] : null;
    const s = v ? String(v.state) : 'unavailable';
    return !BUSY_STATES.has(s);
  }

  /** Vacuum state or geometry changed: toolbar/panel may need to follow. */
  _afterStateChange() {
    if (!this._canEdit() && this._tool !== 'rooms') {
      this._tool = 'rooms';
      this._ts = this._freshState('rooms');
    }
    this._renderToolbar();
    this._renderPanel();
  }

  /* ---------------------------- theme ---------------------------- */

  _palette(force) {
    const now = performance.now();
    if (!force && this._pal && now - this._palAt < 1500) return this._pal;
    const probe = this._probe;
    const col = (v, fb) => {
      probe.style.color = '';
      probe.style.color = `var(${v}, ${fb})`;
      return parseRgb(getComputedStyle(probe).color, hexRgb(fb));
    };
    probe.style.fontFamily = "var(--wd-font, 'Figtree', system-ui, sans-serif)";
    const font = getComputedStyle(probe).fontFamily || 'system-ui, sans-serif';
    const pal = {
      card: col('--wd-card', '#FAF6F1'),
      surface2: col('--wd-surface2', '#F2E9DF'),
      ink: col('--wd-ink', '#2B2420'),
      muted: col('--wd-muted', '#5B4D44'),
      home: col('--wd-home', '#2E7D32'),
      accent: hexRgb(ACCENT),
      font,
    };
    pal.night = luminance(pal.card) < 0.45;
    this._pal = pal;
    this._palAt = now;
    const sig = [pal.card, pal.surface2, pal.ink, pal.font].join('|');
    this._palSig = sig;
    return pal;
  }

  _checkTheme() {
    if (!this._built || performance.now() - this._palAt < 1500) return;
    const before = this._palSig;
    this._palette(true);
    if (before !== this._palSig) this._scheduleDraw();
  }

  /* --------------------------- feedback --------------------------- */

  _toast(msg, kind) {
    const t = this._toastEl;
    t.textContent = msg;
    t.className = 'toast show ' + (kind || '');
    clearTimeout(this._toastT);
    this._toastT = setTimeout(() => t.classList.remove('show'), kind === 'err' ? 5000 : 2800);
  }

  _confirm(title, text, okLabel, onOk, danger) {
    const m = this._modal;
    m.replaceChildren();
    const close = () => { m.hidden = true; m.replaceChildren(); };
    const cancel = h('button', { type: 'button', class: 'btn', text: 'Abbrechen' });
    const ok = h('button', { type: 'button', class: 'btn primary' + (danger ? ' danger' : ''), text: okLabel });
    onTap(cancel, close);
    onTap(ok, () => { close(); onOk(); });
    m.append(h('div', { class: 'dlg' },
      h('div', { class: 'dt', text: title }),
      h('div', { class: 'dx', text }),
      h('div', { class: 'row' }, cancel, ok)));
    m.hidden = false;
  }

  /* --------------------------- commands --------------------------- */

  _publish(topic, payload) {
    return this._hass.callService('mqtt', 'publish', { topic, payload, qos: 1, retain: false });
  }

  /** Send a map_edit request; the result arrives on the edit entity. */
  _send(act, fields, okMsg) {
    if (!this._hass) return;
    if (!this._canEdit()) { this._toast(HINT_NO_EDIT, 'err'); return; }
    if (this._pending) return;
    const id = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
    const req = Object.assign({ id, act }, fields);
    const timer = setTimeout(() => {
      if (this._pending && this._pending.id === id) {
        this._pending = null;
        this._toast('Keine Antwort vom Roboter', 'err');
        this._renderPanel();
      }
    }, RESULT_TIMEOUT_MS);
    this._pending = { id, act, okMsg: okMsg || 'Gespeichert', timer };
    this._renderPanel();
    this._publishSafe(this._cfg.edit_topic, JSON.stringify(req), id);
  }

  _publishSafe(topic, payload, pendingId) {
    const fail = () => {
      if (pendingId && this._pending && this._pending.id === pendingId) {
        clearTimeout(this._pending.timer);
        this._pending = null;
        this._renderPanel();
      }
      this._toast('Senden fehlgeschlagen', 'err');
    };
    try {
      const p = this._publish(topic, payload);
      if (p && typeof p.catch === 'function') p.catch(fail);
    } catch (err) {
      fail();
    }
  }

  _checkResult(e) {
    const p = this._pending;
    if (!p || !e || !e.attributes || e.attributes.id !== p.id) return;
    clearTimeout(p.timer);
    this._pending = null;
    const a = e.attributes;
    if (a.ok === true || a.ok === 'true') {
      this._toast(p.okMsg, 'ok');
      if (this._tool !== 'rooms') {
        this._ts = this._freshState(this._tool);
        if (this._tool === 'area') this._defaultArea();
      }
    } else {
      this._toast(this._errorText(a), 'err');
    }
    this._renderPanel();
    this._scheduleDraw();
  }

  _errorText(a) {
    const err = String(a.error == null ? '' : a.error);
    switch (err) {
      case 'rejected': return 'Abgelehnt: ' + (a.detail || 'unbekannt');
      case 'busy': return 'Der Roboter ist gerade unterwegs';
      case 'robot not connected': return 'Roboter nicht verbunden';
      case 'no_change': return 'Der Roboter hat den Raum nicht geteilt. Die Linie muss den Raum von Wand zu Wand schneiden.';
      case 'not_verified': return 'Nicht bestätigt – bitte Karte prüfen';
      default: return 'Fehler: ' + (err || 'unbekannt');
    }
  }

  /* ------------------------- mode and tools ------------------------- */

  _setMode(m) {
    if (m === this._mode) return;
    this._cancelGesture();
    if (m === '3d' && this._tool !== 'rooms') {
      this._tool = 'rooms';
      this._ts = this._freshState('rooms');
    }
    this._mode = m;
    this._surface.dataset.mode = m;
    this._updateSeg();
    this._renderToolbar();
    this._renderPanel();
    this._scheduleDraw();
  }

  _freshState(tool) {
    switch (tool) {
      case 'rename': return { room: null, name: '', subtype: 0 };
      case 'merge': return { a: null, b: null };
      case 'divide': return { room: null, line: null };
      case 'bounds': return { edit: null };
      case 'order': return { seq: [] };
      case 'area': return { pts: null, count: 1 };
      default: return { sel: [] };
    }
  }

  _setTool(id) {
    this._cancelGesture();
    this._tool = id;
    this._ts = this._freshState(id);
    if (id === 'area') this._defaultArea();
    this._renderToolbar();
    this._renderPanel();
    this._scheduleDraw();
  }

  _renderToolbar() {
    if (!this._built || !this._cfg) return;
    const show = this._cfg.editable && this._mode === '2d';
    this._toolbar.hidden = !show;
    const canEdit = this._canEdit();
    this._note.hidden = !(show && !canEdit);
    this._note.textContent = HINT_NO_EDIT;
    this._toolbar.replaceChildren();
    if (!show) return;
    for (const t of TOOLS) {
      const dim = t.edit && !canEdit;
      const chip = h('button', {
        type: 'button',
        class: 'chip' + (this._tool === t.id ? ' active' : '') + (dim ? ' dim' : ''),
        text: t.label,
      });
      onTap(chip, () => {
        if (t.edit && !this._canEdit()) { this._toast(HINT_NO_EDIT, 'err'); return; }
        this._setTool(t.id);
      });
      this._toolbar.append(chip);
    }
  }

  /* ============================ 2D VIEW ============================ */

  _fit() {
    const bb = this._contentBBox();
    if (!bb || !this._w || !this._h) return;
    const bw = Math.max(bb[2] - bb[0], 1000);
    const bh = Math.max(bb[3] - bb[1], 1000);
    const s = Math.min(this._w / (bw * 1.16), this._h / (bh * 1.16));
    this._view = { cx: (bb[0] + bb[2]) / 2, cy: (bb[1] + bb[3]) / 2, s };
    this._fitScale = s;
    this._needFit = false;
    this._userView = false;
  }

  _toScreen(x, y) {
    const v = this._view;
    return [(x - v.cx) * v.s + this._w / 2, (v.cy - y) * v.s + this._h / 2];
  }

  /** 2D can draw the raster alone; 3D needs room contours. */
  _hasContent() {
    if (this._geo) return true;
    return this._mode === '2d' && !!(this._meta && this._meta.raster && this._rasterUrl);
  }

  /** Charger and robot markers (screen-space overlay). */
  _drawPoses() {
    const meta = this._meta;
    if (meta && meta.charger) this._ov(h('div', { class: 'charger' }), meta.charger.x, meta.charger.y);
    if (meta && meta.robot) {
      const rb = h('div', { class: 'robot' });
      const tick = h('i');
      tick.style.transform = `rotate(${-meta.robot.a}deg)`;
      rb.append(tick);
      this._ov(rb, meta.robot.x, meta.robot.y);
    }
  }

  _toMM(px, py) {
    const v = this._view;
    return [v.cx + (px - this._w / 2) / v.s, v.cy - (py - this._h / 2) / v.s];
  }

  /** Apply the view to the SVG viewBox and the screen-space overlay items. */
  _applyView() {
    const v = this._view;
    if (!v || !this._w) return;
    const vw = this._w / v.s;
    const vh = this._h / v.s;
    this._svg.setAttribute('viewBox', `${v.cx - vw / 2} ${-v.cy - vh / 2} ${vw} ${vh}`);
    for (const it of this._ovItems) {
      const px = (it.x - v.cx) * v.s + this._w / 2;
      const py = (v.cy - it.y) * v.s + this._h / 2;
      it.el.style.transform = `translate(${px.toFixed(1)}px,${py.toFixed(1)}px) translate(-50%,-50%)`;
    }
  }

  _zoomAt(px, py, f) {
    const v = this._view;
    if (!v) return;
    const a = this._toMM(px, py);
    v.s = clamp(v.s * f, this._fitScale * 0.4, this._fitScale * 16);
    v.cx = a[0] - (px - this._w / 2) / v.s;
    v.cy = a[1] + (py - this._h / 2) / v.s;
    this._userView = true;
    this._applyView();
  }

  _isNeighbour(a, b) {
    const ra = this._geo.byId.get(a);
    const rb = this._geo.byId.get(b);
    return !!((ra && ra.neighbours.includes(b)) || (rb && rb.neighbours.includes(a)));
  }

  _ov(node, x, y) {
    node.classList.add('ov');
    this._overlay.append(node);
    this._ovItems.push({ el: node, x, y });
  }

  _pill(text, x, y, cls, num) {
    const p = h('div', { class: 'pill' + (cls ? ' ' + cls : '') });
    if (num != null) p.append(h('span', { class: 'num', text: String(num) }));
    p.append(h('span', { text }));
    this._ov(p, x, y);
  }

  _polyPts(pts) {
    return pts.map((p) => `${p[0]},${-p[1]}`).join(' ');
  }

  _draw2D() {
    const geo = this._geo;
    this._gShapes.replaceChildren();
    this._overlay.replaceChildren();
    this._ovItems = [];
    this._empty.hidden = this._hasContent();

    const rs = this._meta && this._meta.raster;
    if (rs) {
      const r = this._raster;
      r.style.display = '';
      r.setAttribute('x', rs.x0);
      r.setAttribute('y', -rs.y0);
      r.setAttribute('width', rs.w * rs.mpp);
      r.setAttribute('height', rs.h * rs.mpp);
    } else {
      this._raster.style.display = 'none';
    }
    if (!this._view) return;
    if (!geo) {  // new map, rooms not traced yet: raster, charger and robot only
      this._drawPoses();
      this._applyView();
      return;
    }

    const tool = this._tool;
    const ts = this._ts;
    const sel = new Set();
    let keep = null;
    let mergeA = null;
    if (tool === 'rooms') ts.sel.forEach((id) => sel.add(id));
    else if ((tool === 'rename' || tool === 'divide') && ts.room != null) sel.add(ts.room);
    else if (tool === 'merge') { mergeA = ts.a; keep = ts.b; if (ts.a != null) sel.add(ts.a); }
    else if (tool === 'order') ts.seq.forEach((id) => sel.add(id));

    const dimmed = (r) => tool === 'merge' && mergeA != null && r.id !== mergeA && !this._isNeighbour(mergeA, r.id);

    // Rooms
    for (const r of geo.rooms) {
      let cls = 'room';
      if (sel.has(r.id)) cls += ' sel';
      if (keep === r.id) cls += ' keep';
      if (dimmed(r)) cls += ' dim';
      else if (tool === 'merge' && mergeA != null && r.id !== mergeA) cls += ' pick';
      this._gShapes.append(svg('polygon', { points: this._polyPts(r.poly), class: cls }));
    }

    // Floor plan walls, doors and windows
    if (this._usePlan()) {
      for (const w of geo.plan.walls) {
        this._gShapes.append(svg('line', { x1: w[0], y1: -w[1], x2: w[2], y2: -w[3], class: 'pw ' + w[4] }));
      }
    }

    // Furniture (only while selecting rooms)
    if (tool === 'rooms') {
      for (const f of geo.furniture) this._gShapes.append(svg('polygon', { points: this._polyPts(f.pts), class: 'furn' }));
    }

    // Boundaries
    const edit = tool === 'bounds' ? ts.edit : null;
    for (const kind of ['vw', 'mw']) {
      for (const b of geo[kind]) {
        const isEdit = edit && edit.id === b.id && edit.kind === kind;
        const pts = isEdit ? edit.pts : b.pts;
        this._drawBoundary(kind, pts, tool === 'bounds', isEdit);
      }
    }
    if (edit && edit.id == null) this._drawBoundary(edit.kind, edit.pts, true, true);

    // Divide cut line
    if (tool === 'divide' && ts.line) {
      this._gShapes.append(svg('line', {
        x1: ts.line[0][0], y1: -ts.line[0][1], x2: ts.line[1][0], y2: -ts.line[1][1], class: 'cut',
      }));
    }

    // Cleaning area
    if (tool === 'area' && ts.pts) {
      this._gShapes.append(svg('polygon', { points: this._polyPts(ts.pts), class: 'area' }));
      const bb = bboxOf(ts.pts);
      this._pill(`${fmtM(bb[2] - bb[0])} × ${fmtM(bb[3] - bb[1])} m`, (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2, '');
    }

    // Labels
    for (const r of geo.rooms) {
      const cls = [];
      if (sel.has(r.id) && tool !== 'order') cls.push('sel');
      if (keep === r.id) cls.push('keep');
      if (dimmed(r)) cls.push('dim');
      const num = tool === 'order' && ts.seq.includes(r.id) ? ts.seq.indexOf(r.id) + 1 : null;
      this._pill(this._name(r.id), r.label[0], r.label[1], cls.join(' '), num);
    }

    this._drawPoses();

    // Handles
    for (const hd of this._handleList()) this._ov(h('div', { class: 'handle' }), hd.x, hd.y);

    this._applyView();
  }

  _drawBoundary(kind, pts, prominent, selected) {
    const rect = pts.length >= 4;
    const cls = `bd ${kind}${rect ? ' rect' : ''}${prominent ? ' prom' : ' faded'}${selected ? ' sel' : ''}`;
    if (rect) this._gShapes.append(svg('polygon', { points: this._polyPts(pts), class: cls }));
    else this._gShapes.append(svg('polyline', { points: this._polyPts(pts), class: cls }));
  }

  /* ---------------------- shapes, handles, hits ---------------------- */

  /** The shape currently being edited: { type: 'line'|'rect', pts, aligned } or null. */
  _shape() {
    const ts = this._ts;
    if (this._tool === 'divide' && ts.line) return { type: 'line', pts: ts.line };
    if (this._tool === 'bounds' && ts.edit) return { type: ts.edit.shape, pts: ts.edit.pts, aligned: ts.edit.aligned };
    if (this._tool === 'area' && ts.pts) return { type: 'rect', pts: ts.pts, aligned: true };
    return null;
  }

  _rectCorners(pts) {
    const bb = bboxOf(pts);
    return [[bb[0], bb[1]], [bb[2], bb[1]], [bb[2], bb[3]], [bb[0], bb[3]]];
  }

  _handleList() {
    const sh = this._shape();
    if (!sh) return [];
    if (sh.type === 'line') return sh.pts.map((p, i) => ({ x: p[0], y: p[1], k: 'end', i }));
    if (sh.aligned === false) return [];
    return this._rectCorners(sh.pts).map((p, i) => ({ x: p[0], y: p[1], k: 'corner', i }));
  }

  _bodyHit(px, py) {
    const sh = this._shape();
    if (!sh) return false;
    const sp = sh.pts.map((p) => this._toScreen(p[0], p[1]));
    if (sh.type === 'line') return distToSeg(px, py, sp[0][0], sp[0][1], sp[1][0], sp[1][1]) < 18;
    const mm = this._toMM(px, py);
    if (pointInPoly(mm[0], mm[1], sh.pts)) return true;
    for (let i = 0; i < sp.length; i++) {
      const a = sp[i], b = sp[(i + 1) % sp.length];
      if (distToSeg(px, py, a[0], a[1], b[0], b[1]) < 14) return true;
    }
    return false;
  }

  _hitRoom(x, y) {
    let best = null;
    for (const r of this._geo.rooms) {
      if (x < r.bb[0] || x > r.bb[2] || y < r.bb[1] || y > r.bb[3]) continue;
      if (pointInPoly(x, y, r.poly) && (!best || r.area < best.area)) best = r;
    }
    return best;
  }

  _hitBoundary(px, py) {
    let best = null;
    let bd = 12;
    const mm = this._toMM(px, py);
    for (const kind of ['vw', 'mw']) {
      for (const b of this._geo[kind]) {
        const sp = b.pts.map((p) => this._toScreen(p[0], p[1]));
        const n = sp.length;
        const closed = n >= 3;
        let d = Infinity;
        for (let i = 0; i < (closed ? n : n - 1); i++) {
          const a = sp[i], c = sp[(i + 1) % n];
          d = Math.min(d, distToSeg(px, py, a[0], a[1], c[0], c[1]));
        }
        if (closed && pointInPoly(mm[0], mm[1], b.pts)) d = Math.min(d, 11.5);
        if (d < bd) { bd = d; best = { kind, b }; }
      }
    }
    return best;
  }

  /** Re-assign rectangle corners from a bounding box, keeping the original corner order. */
  _applyRect(pts, flags, bb) {
    for (let i = 0; i < pts.length; i++) {
      pts[i] = [flags[i][0] ? bb[2] : bb[0], flags[i][1] ? bb[3] : bb[1]];
    }
  }

  _rectFlags(pts) {
    const bb = bboxOf(pts);
    const mx = (bb[0] + bb[2]) / 2;
    const my = (bb[1] + bb[3]) / 2;
    return pts.map((p) => [p[0] > mx, p[1] > my]);
  }

  _ccwRect(bb) {
    return [[bb[0], bb[1]], [bb[2], bb[1]], [bb[2], bb[3]], [bb[0], bb[3]]];
  }

  _dragHandle(g, mm) {
    const sh = this._shape();
    if (!sh) return;
    if (g.h.k === 'end') {
      sh.pts[g.h.i] = [mm[0], mm[1]];
    } else {
      const min = 100;
      let x = mm[0];
      let y = mm[1];
      if (Math.abs(x - g.anchor[0]) < min) x = g.anchor[0] + (x < g.anchor[0] ? -min : min);
      if (Math.abs(y - g.anchor[1]) < min) y = g.anchor[1] + (y < g.anchor[1] ? -min : min);
      this._applyRect(sh.pts, g.flags, bboxOf([g.anchor, [x, y]]));
    }
  }

  _dragBody(g, mm) {
    const sh = this._shape();
    if (!sh) return;
    const dx = mm[0] - g.start[0];
    const dy = mm[1] - g.start[1];
    for (let i = 0; i < sh.pts.length; i++) sh.pts[i] = [g.snap[i][0] + dx, g.snap[i][1] + dy];
  }

  /* --------------------------- gestures --------------------------- */

  _local(e) {
    const r = this._surface.getBoundingClientRect();
    const kx = r.width ? this._w / r.width : 1;
    const ky = r.height ? this._h / r.height : 1;
    return { x: (e.clientX - r.left) * kx, y: (e.clientY - r.top) * ky };
  }

  _cancelGesture() {
    this._ptrs.clear();
    this._gesture = null;
    if (this._surface) this._surface.classList.remove('drag');
  }

  _pDown(e) {
    if (!this._w || !this._modal.hidden) return;
    if (e.pointerType === 'mouse' && e.button !== 0 && e.button !== 1) return;
    e.preventDefault();
    try { this._surface.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    const p = this._local(e);
    this._ptrs.set(e.pointerId, { x: p.x, y: p.y, x0: p.x, y0: p.y, t0: performance.now(), moved: false });
    if (this._ptrs.size === 2) { this._beginPinch(); return; }
    if (this._ptrs.size > 2) return;
    this._beginSingle(e.pointerId, p, e);
  }

  _beginSingle(id, p, e) {
    if (this._mode === '3d') { this._gesture = { type: 'rot', id }; return; }
    if (!this._view) { this._gesture = { type: 'none', id }; return; }
    if (e.button === 1 || e.shiftKey) {
      this._gesture = { type: 'pan', id, force: true };
      this._surface.classList.add('drag');
      return;
    }
    // Handles first (generous touch radius), then the shape body.
    let best = null;
    let bd = 24;
    for (const hd of this._handleList()) {
      const sp = this._toScreen(hd.x, hd.y);
      const d = Math.hypot(sp[0] - p.x, sp[1] - p.y);
      if (d < bd) { bd = d; best = hd; }
    }
    const sh = this._shape();
    if (best && sh) {
      const g = { type: 'handle', id, h: best };
      if (best.k === 'corner') {
        const corners = this._rectCorners(sh.pts);
        g.anchor = corners[(best.i + 2) % 4];
        g.flags = this._rectFlags(sh.pts);
      }
      this._gesture = g;
      return;
    }
    if (sh && this._bodyHit(p.x, p.y)) {
      this._gesture = { type: 'body', id, start: this._toMM(p.x, p.y), snap: copyPts(sh.pts) };
      return;
    }
    if (this._tool === 'area') {
      this._gesture = { type: 'draw', id, anchor: this._toMM(p.x, p.y) };
      return;
    }
    this._gesture = { type: 'pan', id };
  }

  _beginPinch() {
    const [a, b] = [...this._ptrs.values()];
    const d0 = Math.max(Math.hypot(a.x - b.x, a.y - b.y), 1);
    const mid = [(a.x + b.x) / 2, (a.y + b.y) / 2];
    const g = { type: 'pinch', d0, mid0: mid, cam0: this._cam.zoom };
    if (this._mode === '2d' && this._view) {
      g.view0 = Object.assign({}, this._view);
      g.anchor = this._toMM(mid[0], mid[1]);
    }
    this._gesture = g;
  }

  _updatePinch(g) {
    const pts = [...this._ptrs.values()];
    if (pts.length < 2) return;
    const [a, b] = pts;
    const d = Math.max(Math.hypot(a.x - b.x, a.y - b.y), 1);
    if (this._mode === '3d') {
      this._cam.zoom = clamp(g.cam0 * (d / g.d0), 0.4, 8);
      this._scheduleDraw();
      return;
    }
    if (!g.view0) return;
    const mid = [(a.x + b.x) / 2, (a.y + b.y) / 2];
    const v = this._view;
    v.s = clamp(g.view0.s * (d / g.d0), this._fitScale * 0.4, this._fitScale * 16);
    v.cx = g.anchor[0] - (mid[0] - this._w / 2) / v.s;
    v.cy = g.anchor[1] + (mid[1] - this._h / 2) / v.s;
    this._userView = true;
    this._applyView();
  }

  _pMove(e) {
    const ptr = this._ptrs.get(e.pointerId);
    if (!ptr) return;
    const p = this._local(e);
    const wasMoved = ptr.moved;
    const prevX = ptr.x;
    const prevY = ptr.y;
    ptr.x = p.x;
    ptr.y = p.y;
    if (!ptr.moved && Math.hypot(p.x - ptr.x0, p.y - ptr.y0) >= 6) ptr.moved = true;
    const g = this._gesture;
    if (!g) return;
    if (g.type === 'pinch') { this._updatePinch(g); return; }
    if (g.id !== e.pointerId) return;

    // Movement since the last event; the first event after the tap threshold
    // carries the whole distance since pointerdown so nothing is lost.
    let dx = 0;
    let dy = 0;
    if (ptr.moved || g.force) {
      dx = wasMoved || g.force ? p.x - prevX : p.x - ptr.x0;
      dy = wasMoved || g.force ? p.y - prevY : p.y - ptr.y0;
    }

    switch (g.type) {
      case 'pan':
        if (!dx && !dy) return;
        this._view.cx -= dx / this._view.s;
        this._view.cy += dy / this._view.s;
        this._userView = true;
        this._surface.classList.add('drag');
        this._applyView();
        break;
      case 'rot':
        if (!dx && !dy) return;
        this._cam.yaw -= dx * 0.4;
        this._cam.pitch = clamp(this._cam.pitch + dy * 0.3, 20, 80);
        this._surface.classList.add('drag');
        this._scheduleDraw();
        break;
      case 'handle':
        this._dragHandle(g, this._toMM(p.x, p.y));
        this._afterShapeChange();
        break;
      case 'body':
        if (!ptr.moved) return;
        this._dragBody(g, this._toMM(p.x, p.y));
        this._afterShapeChange();
        break;
      case 'draw': {
        if (!ptr.moved) return;
        const mm = this._toMM(p.x, p.y);
        this._ts.pts = this._ccwRect(bboxOf([g.anchor, mm]));
        this._afterShapeChange();
        break;
      }
      default:
        break;
    }
  }

  _afterShapeChange() {
    this._scheduleDraw();
    if (!this._shapePanelQ) {
      this._shapePanelQ = requestAnimationFrame(() => { this._shapePanelQ = 0; this._renderPanel(); });
    }
  }

  _pUp(e) {
    const ptr = this._ptrs.get(e.pointerId);
    if (!ptr) return;
    this._ptrs.delete(e.pointerId);
    try { this._surface.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    const g = this._gesture;
    if (g && g.type === 'pinch') {
      if (this._ptrs.size < 2) this._gesture = this._ptrs.size ? { type: 'none' } : null;
      return;
    }
    if (!g || g.id !== e.pointerId) {
      if (!this._ptrs.size) this._gesture = null;
      return;
    }
    this._gesture = null;
    this._surface.classList.remove('drag');
    const dt = performance.now() - ptr.t0;
    const dist = Math.hypot(ptr.x - ptr.x0, ptr.y - ptr.y0);
    if ((g.type === 'pan' || g.type === 'rot' || g.type === 'none') && dist < 8 && dt < 350) {
      this._onTap(ptr.x, ptr.y);
    } else if (g.type === 'handle' || g.type === 'body' || g.type === 'draw') {
      this._renderPanel();
    }
  }

  _pCancel(e) {
    this._ptrs.delete(e.pointerId);
    try { this._surface.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    if (!this._ptrs.size) this._gesture = null;
    else if (this._gesture && this._gesture.type === 'pinch') this._gesture = { type: 'none' };
    this._surface.classList.remove('drag');
  }

  _onWheel(e) {
    // Plain wheel scrolls the page; zoom needs Ctrl/Cmd (a trackpad pinch sends ctrlKey).
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    const f = Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015));
    if (this._mode === '3d') {
      this._cam.zoom = clamp(this._cam.zoom * f, 0.4, 8);
      this._scheduleDraw();
    } else if (this._w) {
      const p = this._local(e);
      this._zoomAt(p.x, p.y, f);
    }
  }

  _onTap(x, y) {
    const now = performance.now();
    const lt = this._lastTap;
    if (lt && now - lt.t < 350 && Math.hypot(x - lt.x, y - lt.y) < 30) {
      this._lastTap = null;
      this._resetView();
      return;
    }
    this._lastTap = { t: now, x, y };
    if (this._mode === '2d' && this._view && this._geo) this._tap2D(x, y);
  }

  _resetView() {
    if (this._mode === '3d') {
      this._cam = { yaw: -30, pitch: 50, zoom: 1 };
      this._scheduleDraw();
    } else {
      this._fit();
      this._applyView();
    }
  }

  /* ============================ 3D VIEW ============================ */

  /** Append the faces of an extruded polygon (side faces + top) to `out`. */
  _extrude(base, z0, z1, kind, out, bias) {
    const poly = polyArea(base) >= 0 ? base : base.slice().reverse(); // counter-clockwise
    out.push({ pts: poly.map((p) => [p[0], p[1], z1]), n: [0, 0, 1], kind, top: true, bias: bias || 0 });
    for (let i = 0; i < poly.length; i++) {
      const a = poly[i];
      const b = poly[(i + 1) % poly.length];
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const len = Math.hypot(dx, dy);
      if (len < 1) continue;
      out.push({
        pts: [[a[0], a[1], z0], [b[0], b[1], z0], [b[0], b[1], z1], [a[0], a[1], z1]],
        n: [dy / len, -dx / len, 0], kind, top: false, bias: bias || 0,
      });
    }
  }

  /** Wall segment as a thin box, subdivided so the painter's sort stays sane. */
  _wallBox(x1, y1, x2, y2, out, height = WALL_H) {
    const len = Math.hypot(x2 - x1, y2 - y1);
    if (len < 1) return;
    const ux = (x2 - x1) / len;
    const uy = (y2 - y1) / len;
    const ax = x1 - ux * WALL_T / 2;
    const ay = y1 - uy * WALL_T / 2;
    const total = len + WALL_T;
    const n = Math.max(1, Math.ceil(total / 600));
    const vx = -uy * WALL_T / 2;
    const vy = ux * WALL_T / 2;
    for (let i = 0; i < n; i++) {
      const s0 = (total * i) / n;
      const s1 = (total * (i + 1)) / n;
      const p0 = [ax + ux * s0, ay + uy * s0];
      const p1 = [ax + ux * s1, ay + uy * s1];
      this._extrude([[p0[0] + vx, p0[1] + vy], [p1[0] + vx, p1[1] + vy], [p1[0] - vx, p1[1] - vy], [p0[0] - vx, p0[1] - vy]],
        0, height, 'wall', out);
    }
  }

  _buildScene() {
    const geo = this._geo;
    if (!geo) return null;
    const bb = this._contentBBox();
    const sc = {
      floors: this._usePlan() && geo.plan.rooms.length
        ? geo.plan.rooms.map((r) => ({ id: r.robot, pts: r.poly.map((p) => [p[0], p[1], 0]) }))
        : geo.rooms.map((r) => ({ id: r.id, pts: r.poly.map((p) => [p[0], p[1], 0]) })),
      solids: [],
      cx: (bb[0] + bb[2]) / 2,
      cy: (bb[1] + bb[3]) / 2,
      radius: Math.max(Math.hypot(bb[2] - bb[0], bb[3] - bb[1]) / 2, 500),
    };

    if (this._usePlan() && geo.plan.walls.length) {
      for (const w of geo.plan.walls) {
        if (w[4] === 'door') continue; // doors are gaps
        this._wallBox(w[0], w[1], w[2], w[3], sc.solids, w[4] === 'window' ? WINDOW_SILL_H : WALL_H);
      }
    } else if (geo.walls.length) {
      for (const w of geo.walls) {
        if (w[4] === 'door') continue; // doors are gaps
        this._wallBox(w[0], w[1], w[2], w[3], sc.solids);
      }
    } else {
      // No wall list: extrude every room edge once (edges shared by two rooms are drawn once).
      const seen = new Set();
      const q = (v) => Math.round(v / 60);
      for (const r of geo.rooms) {
        for (let i = 0; i < r.poly.length; i++) {
          const a = r.poly[i];
          const b = r.poly[(i + 1) % r.poly.length];
          const ka = `${q(a[0])},${q(a[1])}`;
          const kb = `${q(b[0])},${q(b[1])}`;
          const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
          if (seen.has(key)) continue;
          seen.add(key);
          this._wallBox(a[0], a[1], b[0], b[1], sc.solids);
        }
      }
    }

    for (const f of geo.furniture) {
      this._extrude(f.pts, 0, FURN_HEIGHTS[f.type] || FURN_DEFAULT_H, 'furn', sc.solids);
    }
    return sc;
  }

  /** Robot and charger change often: built per frame, they are tiny. */
  _dynamicSolids() {
    const out = [];
    const m = this._meta;
    if (!m) return out;
    if (m.charger) {
      const a = (m.charger.a * Math.PI) / 180;
      const ux = Math.cos(a), uy = Math.sin(a);
      const hl = 90, hw = 130;
      const c = m.charger;
      this._extrude([
        [c.x + ux * hl - uy * hw, c.y + uy * hl + ux * hw], [c.x + ux * hl + uy * hw, c.y + uy * hl - ux * hw],
        [c.x - ux * hl + uy * hw, c.y - uy * hl - ux * hw], [c.x - ux * hl - uy * hw, c.y - uy * hl + ux * hw],
      ], 0, 120, 'charger', out);
    }
    if (m.robot) {
      const r = m.robot;
      const base = [];
      for (let i = 0; i < 8; i++) {
        const t = ((i * 45 + 22.5) * Math.PI) / 180;
        base.push([r.x + Math.cos(t) * 180, r.y + Math.sin(t) * 180]);
      }
      this._extrude(base, 0, 100, 'robot', out);
      const a = (r.a * Math.PI) / 180;
      const ux = Math.cos(a), uy = Math.sin(a);
      out.push({
        pts: [[r.x + ux * 150, r.y + uy * 150, 101], [r.x + ux * 30 - uy * 70, r.y + uy * 30 + ux * 70, 101],
          [r.x + ux * 30 + uy * 70, r.y + uy * 30 - ux * 70, 101]],
        n: [0, 0, 1], kind: 'tip', top: true, bias: 8,
      });
    }
    return out;
  }

  _roundRect(ctx, x, y, w, hgt, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + hgt, r);
    ctx.arcTo(x + w, y + hgt, x, y + hgt, r);
    ctx.arcTo(x, y + hgt, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  _render3D() {
    const t0 = performance.now();
    const cv = this._canvas;
    const W = this._w;
    const H = this._h;
    if (!W || !H) return;
    const dpr = window.devicePixelRatio || 1;
    const pw = Math.round(W * dpr);
    const ph = Math.round(H * dpr);
    if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!this._geo) return;
    if (!this._scene) this._scene = this._buildScene();
    const sc = this._scene;
    if (!sc) return;
    const pal = this._palette();

    // Colours
    const selSet = new Set(this._tool === 'rooms' ? this._ts.sel : []);
    const floorRgb = (id) => {
      let c = id == null ? mixRgb(pal.surface2, pal.ink, 0.06) : hexRgb(TINTS[((id % 8) + 8) % 8]);
      if (pal.night) c = mixRgb(pal.surface2, c, 0.55);
      if (selSet.has(id)) c = mixRgb(c, pal.accent, 0.4);
      return c;
    };
    const kindRgb = {
      wall: mixRgb(pal.surface2, pal.ink, 0.2),
      furn: mixRgb(pal.surface2, pal.ink, 0.32),
      robot: pal.accent,
      tip: [250, 246, 241],
      charger: pal.home,
    };
    const lineCol = `rgba(${pal.ink.map(Math.round).join(',')},.28)`;

    // Camera
    const yaw = (this._cam.yaw * Math.PI) / 180;
    const pitch = (this._cam.pitch * Math.PI) / 180;
    const focal = H / 2 / Math.tan((38 * Math.PI) / 360);
    const dist = ((sc.radius * 0.96 * focal) / (0.5 * Math.min(W, H))) / this._cam.zoom;
    const cp = Math.cos(pitch), sp = Math.sin(pitch), cyw = Math.cos(yaw), syw = Math.sin(yaw);
    const ex = sc.cx + dist * syw * cp;
    const ey = sc.cy - dist * cyw * cp;
    const ez = dist * sp;
    const f0 = -syw * cp, f1 = cyw * cp, f2 = -sp;
    const r0 = cyw, r1 = syw;
    const u0 = r1 * f2, u1 = -r0 * f2, u2 = r0 * f1 - r1 * f0;
    const near = Math.max(20, dist * 0.03);
    const hw = W / 2;
    const hh = H / 2;

    const project = (pts) => {
      const cam = new Array(pts.length);
      let clipNeeded = false;
      for (let i = 0; i < pts.length; i++) {
        const p = pts[i];
        const vx = p[0] - ex, vy = p[1] - ey, vz = p[2] - ez;
        const zc = vx * f0 + vy * f1 + vz * f2;
        cam[i] = [vx * r0 + vy * r1, vx * u0 + vy * u1 + vz * u2, zc];
        if (zc < near) clipNeeded = true;
      }
      let list = cam;
      if (clipNeeded) {
        list = [];
        for (let i = 0; i < cam.length; i++) {
          const a = cam[i];
          const b = cam[(i + 1) % cam.length];
          const ain = a[2] >= near;
          const bin = b[2] >= near;
          if (ain) list.push(a);
          if (ain !== bin) {
            const t = (near - a[2]) / (b[2] - a[2]);
            list.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, near]);
          }
        }
        if (list.length < 3) return null;
      }
      let depth = 0;
      const scr = list.map((c) => {
        depth += c[2];
        return [hw + (focal * c[0]) / c[2], hh - (focal * c[1]) / c[2]];
      });
      return { scr, depth: depth / list.length };
    };

    const tracePath = (scr) => {
      ctx.beginPath();
      ctx.moveTo(scr[0][0], scr[0][1]);
      for (let i = 1; i < scr.length; i++) ctx.lineTo(scr[i][0], scr[i][1]);
      ctx.closePath();
    };

    // Floors first (flat, never occlude anything above them).
    ctx.lineJoin = 'round';
    ctx.lineWidth = 1;
    for (const fl of sc.floors) {
      const pr = project(fl.pts);
      if (!pr) continue;
      tracePath(pr.scr);
      ctx.fillStyle = rgbStr(floorRgb(fl.id));
      ctx.fill();
      ctx.strokeStyle = lineCol;
      ctx.stroke();
    }

    // Solids: back-face culling, depth sort (far to near), directional light.
    const L = [0.45, -0.55, 0.7];
    const ll = Math.hypot(L[0], L[1], L[2]);
    const light = [L[0] / ll, L[1] / ll, L[2] / ll];
    const items = [];
    const consider = (face) => {
      const p0 = face.pts[0];
      if (face.n[0] * (ex - p0[0]) + face.n[1] * (ey - p0[1]) + face.n[2] * (ez - p0[2]) <= 0) return;
      const pr = project(face.pts);
      if (!pr) return;
      const dot = Math.abs(face.n[0] * light[0] + face.n[1] * light[1] + face.n[2] * light[2]);
      const k = face.top ? (face.kind === 'tip' ? 1 : 1.04) : 0.58 + 0.42 * dot;
      items.push({ scr: pr.scr, depth: pr.depth - face.bias, color: rgbStr(kindRgb[face.kind], k) });
    };
    for (const face of sc.solids) consider(face);
    for (const face of this._dynamicSolids()) consider(face);
    items.sort((a, b) => b.depth - a.depth);
    ctx.lineWidth = 0.7;
    for (const it of items) {
      tracePath(it.scr);
      ctx.fillStyle = it.color;
      ctx.fill();
      ctx.strokeStyle = it.color; // closes hairline seams between adjacent faces
      ctx.stroke();
    }

    // Room labels on top.
    ctx.font = `700 12px ${pal.font}`;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    for (const r of this._geo.rooms) {
      const pr = project([[r.label[0], r.label[1], LABEL_Z]]);
      if (!pr) continue;
      const [sx, sy] = pr.scr[0];
      const text = this._name(r.id);
      const tw = ctx.measureText(text).width;
      const pw2 = tw + 20;
      if (sx + pw2 / 2 < 0 || sx - pw2 / 2 > W || sy < -20 || sy > H + 20) continue;
      this._roundRect(ctx, sx - pw2 / 2, sy - 11, pw2, 22, 11);
      ctx.fillStyle = selSet.has(r.id) ? '#F3DFCC' : rgbStr(pal.card);
      ctx.globalAlpha = 0.93;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.strokeStyle = lineCol;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = selSet.has(r.id) ? '#2B2420' : rgbStr(pal.ink);
      ctx.fillText(text, sx, sy + 0.5);
    }

    this._last3dMs = performance.now() - t0;
    this._last3dFaces = items.length + sc.floors.length;
  }

  /* =========================== TOOLS (2D) =========================== */

  _tap2D(px, py) {
    if (this._pending) return;
    const tool = this._tool;
    const ts = this._ts;
    if (tool === 'bounds') { this._tapBounds(px, py); return; }
    if (tool === 'area') return;
    const mm = this._toMM(px, py);
    const room = this._hitRoom(mm[0], mm[1]);
    if (!room) return;
    switch (tool) {
      case 'rooms': {
        const i = ts.sel.indexOf(room.id);
        if (i >= 0) ts.sel.splice(i, 1);
        else ts.sel.push(room.id);
        break;
      }
      case 'rename':
        ts.room = room.id;
        ts.subtype = room.subtype;
        ts.name = room.name || this._name(room.id);
        break;
      case 'merge':
        if (ts.a == null) { ts.a = room.id; ts.b = null; }
        else if (room.id === ts.a) { ts.a = null; ts.b = null; }
        else if (this._isNeighbour(ts.a, room.id)) ts.b = ts.b === room.id ? null : room.id;
        else this._toast('Nur angrenzende Räume lassen sich zusammenführen', 'err');
        break;
      case 'divide':
        ts.room = room.id;
        ts.line = this._defaultCut(room);
        break;
      case 'order': {
        const i = ts.seq.indexOf(room.id);
        if (i < 0) ts.seq.push(room.id);
        else if (i === ts.seq.length - 1) ts.seq.pop(); // tapping the last one again undoes it
        break;
      }
      default:
        return;
    }
    this._renderPanel();
    this._scheduleDraw();
  }

  /** Cut line through the room's bounding box centre, 30 % longer than the room. */
  _defaultCut(room) {
    const [x0, y0, x1, y1] = room.bb;
    const w = x1 - x0;
    const hgt = y1 - y0;
    const cx = (x0 + x1) / 2;
    const cy = (y0 + y1) / 2;
    // Keep the end handles inside the visible area so they stay reachable.
    const tl = this._toMM(24, 24);
    const br = this._toMM(this._w - 24, this._h - 24);
    const cx0 = (v) => clamp(v, tl[0], br[0]);
    const cy0 = (v) => clamp(v, br[1], tl[1]);
    if (w >= hgt) return [[cx0(x0 - 0.3 * w), cy], [cx0(x1 + 0.3 * w), cy]];
    return [[cx, cy0(y0 - 0.3 * hgt)], [cx, cy0(y1 + 0.3 * hgt)]];
  }

  _defaultArea() {
    const c = this._view ? [this._view.cx, this._view.cy] : [0, 0];
    // 1 x 1 m, but never so small on screen that the corner handles overlap.
    const half = Math.max(500, 40 / (this._view ? this._view.s : 0.03));
    this._ts.pts = this._ccwRect([c[0] - half, c[1] - half, c[0] + half, c[1] + half]).map(roundPt);
  }

  _isAligned(pts) {
    if (pts.length !== 4) return false;
    const bb = bboxOf(pts);
    const near = (v, a, b) => Math.abs(v - a) < 3 || Math.abs(v - b) < 3;
    return pts.every((p) => near(p[0], bb[0], bb[2]) && near(p[1], bb[1], bb[3]));
  }

  _editFrom(kind, b) {
    return {
      kind, id: b.id, pts: copyPts(b.pts), orig: copyPts(b.pts),
      shape: b.pts.length >= 4 ? 'rect' : 'line', aligned: b.pts.length >= 4 ? this._isAligned(b.pts) : true,
    };
  }

  _boundChanged(e) {
    if (!e || e.id == null) return true;
    return JSON.stringify(e.pts.map(roundPt)) !== JSON.stringify(e.orig.map(roundPt));
  }

  _newBound(kind, shape) {
    const c = this._view ? [this._view.cx, this._view.cy] : [0, 0];
    // Default 1.5 x 1 m rectangle / 2 m line, enlarged when zoomed far out so the handles stay usable.
    const s = this._view ? this._view.s : 0.03;
    const hx = Math.max(750, 60 / s);
    const hy = Math.max(500, 40 / s);
    const hl = Math.max(1000, 60 / s);
    const pts = shape === 'rect'
      ? this._ccwRect([c[0] - hx, c[1] - hy, c[0] + hx, c[1] + hy])
      : [[c[0] - hl, c[1]], [c[0] + hl, c[1]]];
    this._ts.edit = { kind, id: null, pts, orig: null, shape, aligned: true };
  }

  _tapBounds(px, py) {
    const ts = this._ts;
    const e = ts.edit;
    if (e && e.id == null) return; // a new shape is being placed: only the handles act
    const hit = this._hitBoundary(px, py);
    if (hit) {
      if (e && e.id === hit.b.id && e.kind === hit.kind) return;
      if (e && this._boundChanged(e)) { this._toast('Erst speichern oder abbrechen', 'err'); return; }
      ts.edit = this._editFrom(hit.kind, hit.b);
    } else if (e) {
      if (this._boundChanged(e)) { this._toast('Erst speichern oder abbrechen', 'err'); return; }
      ts.edit = null;
    } else {
      return;
    }
    this._renderPanel();
    this._scheduleDraw();
  }

  /* ----------------------------- actions ----------------------------- */

  _cleanOrderIds() {
    const sel = this._ts.sel;
    const rooms = sel.map((id) => this._geo.byId.get(id)).filter(Boolean);
    if (rooms.length && rooms.every((r) => r.order > 0)) return [...rooms].sort((a, b) => a.order - b.order).map((r) => r.id);
    return rooms.map((r) => r.id);
  }

  _askCleanRooms() {
    const ids = this._cleanOrderIds();
    if (!ids.length) return;
    const names = ids.map((id) => this._name(id)).join(', ');
    this._confirm('Reinigung starten', `${names} jetzt reinigen?`, 'Reinigen', () => {
      this._publishSafe(this._cfg.clean_segments_topic, JSON.stringify(ids.map(String)));
      this._toast('Reinigung gestartet', 'ok');
      this._ts.sel = [];
      this._renderPanel();
      this._scheduleDraw();
    });
  }

  _doRename() {
    const ts = this._ts;
    const name = ts.name.trim();
    if (ts.room == null || !name || name.length > 32 || this._pending) return;
    this._send('rename', { room: ts.room, name, subtype: ts.subtype });
  }

  _doMerge() {
    const { a, b } = this._ts;
    if (a == null || b == null) return;
    this._confirm('Räume zusammenführen?',
      `${this._name(a)} wird an ${this._name(b)} angefügt. Alle Zeitpläne werden gelöscht, Name und Raumtyp von ${this._name(b)} werden zurückgesetzt.`,
      'Zusammenführen', () => this._send('merge', { rooms: [a, b] }), true);
  }

  _cutLength(line) {
    return Math.hypot(line[1][0] - line[0][0], line[1][1] - line[0][1]);
  }

  _doDivide() {
    const ts = this._ts;
    if (ts.room == null || !ts.line || this._cutLength(ts.line) < 300) return;
    const line = ts.line.map(roundPt);
    this._confirm('Raum teilen?',
      `${this._name(ts.room)} wird entlang der Linie geteilt. Alle Zeitpläne werden gelöscht und alle Raumtypen zurückgesetzt.`,
      'Teilen', () => this._send('divide', { room: ts.room, line }), true);
  }

  _doBoundSave() {
    const e = this._ts.edit;
    if (!e) return;
    if (e.id == null) {
      const pts = e.shape === 'rect' ? this._ccwRect(bboxOf(e.pts)).map(roundPt) : e.pts.map(roundPt);
      this._send('boundary_add', { kind: e.kind, pts });
    } else if (this._boundChanged(e)) {
      this._send('boundary_mod', { kind: e.kind, boundary: e.id, pts: e.pts.map(roundPt) });
    }
  }

  _doBoundDelete() {
    const e = this._ts.edit;
    if (!e || e.id == null) return;
    this._confirm(`${BOUND_LABELS[e.kind]} löschen?`, 'Die Grenze wird vom Roboter entfernt.', 'Löschen',
      () => this._send('boundary_del', { kind: e.kind, boundary: e.id }, 'Gelöscht'), true);
  }

  _doOrder() {
    const seq = this._ts.seq;
    if (!this._geo || seq.length !== this._geo.rooms.length) return;
    this._send('order', { rooms: [...seq] });
  }

  _areaRect() {
    const bb = bboxOf(this._ts.pts).map(Math.round);
    return bb;
  }

  _areaValid() {
    const bb = this._areaRect();
    const w = bb[2] - bb[0];
    const hgt = bb[3] - bb[1];
    return w >= 300 && w <= 20000 && hgt >= 300 && hgt <= 20000;
  }

  _doArea() {
    const ts = this._ts;
    if (!ts.pts || !this._areaValid()) return;
    const rect = this._areaRect();
    this._confirm('Bereich jetzt reinigen?',
      `${fmtM(rect[2] - rect[0])} × ${fmtM(rect[3] - rect[1])} m, ${ts.count}× reinigen.`,
      'Reinigen', () => this._send('clean_area', { rect, count: ts.count }, 'Reinigung gestartet'));
  }

  /* ----------------------------- panel ----------------------------- */

  _hint(text) {
    return h('div', { class: 'hint', text });
  }

  _btn(label, cls, fn, enabled) {
    const b = h('button', { type: 'button', class: 'btn' + (cls ? ' ' + cls : '') + (enabled === false ? ' off' : ''), text: label });
    onTap(b, fn);
    return b;
  }

  /** Primary action button: disabled while an edit request is pending. */
  _primary(label, fn, enabled) {
    const b = this._btn(label, 'primary', fn, true);
    this._setPrimary(b, label, enabled);
    return b;
  }

  _setPrimary(b, label, enabled) {
    const pending = !!this._pending;
    b.textContent = pending ? 'Sende…' : label;
    b.classList.toggle('off', pending || !enabled);
  }

  _renderPanel() {
    if (!this._built || !this._cfg) return;
    const p = this._panel;
    const tool = this._tool;
    const ts = this._ts;

    // The rename input keeps its focus: only sync it while the room stays the same.
    if (tool === 'rename' && this._mode === '2d' && this._rn && this._geo &&
        this._panelKey === `rename:${ts.room}` && ts.room != null) {
      this._syncRename();
      return;
    }
    this._panelKey = tool + ':' + (tool === 'rename' ? ts.room : '');
    this._rn = null;
    p.replaceChildren();

    if (!this._geo) { p.append(this._hint('Keine Kartendaten.')); return; }
    if (this._mode === '3d') {
      if (ts.sel && ts.sel.length) this._panelRooms(p);
      else p.append(this._hint('Ziehen zum Drehen, zwei Finger oder Strg + Mausrad zum Zoomen, doppelt tippen zum Zurücksetzen.'));
      return;
    }
    switch (tool) {
      case 'rename': this._panelRename(p); break;
      case 'merge': this._panelMerge(p); break;
      case 'divide': this._panelDivide(p); break;
      case 'bounds': this._panelBounds(p); break;
      case 'order': this._panelOrder(p); break;
      case 'area': this._panelArea(p); break;
      default: this._panelRooms(p); break;
    }
  }

  _panelRooms(p) {
    const sel = this._ts.sel;
    if (!sel.length) {
      p.append(this._hint('Räume antippen, um sie auszuwählen und zu reinigen.'));
      return;
    }
    p.append(h('div', { class: 'line', text: 'Ausgewählt: ' + sel.map((id) => this._name(id)).join(', ') }));
    if (sel.length === 1) {
      const r = this._geo.byId.get(sel[0]);
      if (r) {
        const parts = [`Raumtyp: ${SUBTYPES[r.subtype] || 'Raum'}`];
        if (r.prefs.length >= 3) parts.push(`${r.prefs[0]}× · Stufe ${r.prefs[1]} · Wasser ${r.prefs[2]}`);
        p.append(h('div', { class: 'sub', text: parts.join(' · ') }));
      }
    }
    p.append(h('div', { class: 'row' },
      this._btn('Reinigen', 'primary', () => this._askCleanRooms(), true),
      this._btn('Abwählen', '', () => { this._ts.sel = []; this._renderPanel(); this._scheduleDraw(); }, true)));
  }

  _panelRename(p) {
    const ts = this._ts;
    if (ts.room == null) { p.append(this._hint('Raum antippen, um Name und Raumtyp zu ändern.')); return; }
    const room = this._geo.byId.get(ts.room);
    if (!room) { p.append(this._hint('Raum antippen, um Name und Raumtyp zu ändern.')); return; }

    const input = h('input', {
      class: 'name', type: 'text', maxlength: '32', autocomplete: 'off', spellcheck: 'false',
      'aria-label': 'Raumname', placeholder: 'Raumname',
    });
    input.value = ts.name;
    input.addEventListener('input', () => { ts.name = input.value; this._syncRename(); });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); this._doRename(); }
    });

    const chips = h('div', { class: 'row' });
    const chipEls = {};
    for (const k of Object.keys(SUBTYPES)) {
      const c = h('button', { type: 'button', class: 'chip', text: SUBTYPES[k] });
      onTap(c, () => this._pickSubtype(Number(k)));
      chipEls[k] = c;
      chips.append(c);
    }
    const save = this._primary('Speichern', () => this._doRename(), true);
    const cancel = this._btn('Abbrechen', '', () => this._setTool('rename'), true);
    p.append(
      h('div', { class: 'sub', text: 'Raum: ' + this._name(room.id) }),
      input,
      h('div', { class: 'sub', text: 'Raumtyp' }),
      chips,
      h('div', { class: 'row' }, save, cancel));
    this._rn = { input, chipEls, save };
    this._syncRename();
  }

  _pickSubtype(k) {
    const ts = this._ts;
    const room = this._geo && this._geo.byId.get(ts.room);
    if (!room || !this._rn) return;
    ts.subtype = k;
    if (this._isGeneratedName(ts.name, room)) {
      ts.name = this._nextFreeName(SUBTYPES[k], room.id);
      this._rn.input.value = ts.name;
    }
    this._syncRename();
  }

  _syncRename() {
    const rn = this._rn;
    if (!rn) return;
    const ts = this._ts;
    for (const k of Object.keys(rn.chipEls)) rn.chipEls[k].classList.toggle('active', Number(k) === ts.subtype);
    const name = ts.name.trim();
    this._setPrimary(rn.save, 'Speichern', name.length >= 1 && name.length <= 32);
  }

  _panelMerge(p) {
    const { a, b } = this._ts;
    const reset = this._btn('Abbrechen', '', () => this._setTool('merge'), true);
    if (a == null) {
      p.append(this._hint('Ersten Raum antippen, danach den angrenzenden Raum, der erhalten bleiben soll.'));
      return;
    }
    if (b == null) {
      p.append(h('div', { class: 'line', text: `${this._name(a)} gewählt.` }),
        this._hint('Jetzt den angrenzenden Raum antippen, der erhalten bleiben soll.'),
        h('div', { class: 'row' }, reset));
      return;
    }
    p.append(
      h('div', { class: 'line', text: `${this._name(b)} bleibt erhalten, ${this._name(a)} wird angefügt.` }),
      h('div', { class: 'warn', text: 'Name und Raumtyp werden zurückgesetzt. Alle Zeitpläne werden gelöscht.' }),
      h('div', { class: 'row' }, this._primary('Zusammenführen', () => this._doMerge(), true), reset));
  }

  _panelDivide(p) {
    const ts = this._ts;
    if (ts.room == null || !ts.line) { p.append(this._hint('Raum antippen, der geteilt werden soll.')); return; }
    const len = this._cutLength(ts.line);
    p.append(
      h('div', { class: 'line', text: `${this._name(ts.room)} teilen` }),
      h('div', { class: 'sub', text: `Linie an den Punkten oder am Strich verschieben (${fmtM(len)} m).` }),
      h('div', { class: 'warn', text: 'Alle Zeitpläne werden gelöscht und alle Raumtypen zurückgesetzt. Die Linie muss den Raum ganz durchschneiden.' }),
      h('div', { class: 'row' },
        this._primary('Teilen', () => this._doDivide(), len >= 300),
        this._btn('Abbrechen', '', () => this._setTool('divide'), true)));
  }

  _panelBounds(p) {
    const ts = this._ts;
    const e = ts.edit;
    if (!e) {
      const n = this._geo.vw.length + this._geo.mw.length;
      p.append(this._hint(n ? 'Grenze antippen, um sie zu ändern, oder eine neue anlegen.' : 'Noch keine Grenzen. Lege eine neue an.'),
        h('div', { class: 'row' },
          this._btn('Neue Sperrzone', '', () => { this._newBound('vw', 'rect'); this._renderPanel(); this._scheduleDraw(); }, true),
          this._btn('Neue Wischsperre', '', () => { this._newBound('mw', 'rect'); this._renderPanel(); this._scheduleDraw(); }, true)),
        h('div', { class: 'sub', text: 'Sperrzone: nicht saugen und nicht wischen. Wischsperre: nur nicht wischen.' }));
      return;
    }
    const isNew = e.id == null;
    p.append(h('div', { class: 'line', text: (isNew ? 'Neue ' : '') + BOUND_LABELS[e.kind] }));
    if (isNew) {
      const row = h('div', { class: 'row' });
      for (const [shape, label] of [['rect', 'Rechteck'], ['line', 'Linie']]) {
        const c = h('button', { type: 'button', class: 'chip' + (e.shape === shape ? ' active' : ''), text: label });
        onTap(c, () => { if (e.shape !== shape) { this._newBound(e.kind, shape); this._renderPanel(); this._scheduleDraw(); } });
        row.append(c);
      }
      p.append(row);
    }
    p.append(h('div', { class: 'sub', text: e.aligned === false
      ? 'Diese Grenze ist gedreht und lässt sich nur verschieben.'
      : 'Griffe ziehen zum Ändern, Fläche ziehen zum Verschieben.' }));
    const row = h('div', { class: 'row' });
    row.append(this._primary('Speichern', () => this._doBoundSave(), isNew || this._boundChanged(e)));
    if (!isNew) {
      const del = this._btn('Löschen', 'danger', () => this._doBoundDelete(), !this._pending);
      row.append(del);
    }
    row.append(this._btn(isNew ? 'Abbrechen' : 'Schließen', '', () => {
      ts.edit = null;
      this._renderPanel();
      this._scheduleDraw();
    }, true));
    p.append(row);
  }

  _panelOrder(p) {
    const seq = this._ts.seq;
    const total = this._geo.rooms.length;
    p.append(
      h('div', { class: 'line', text: `Reihenfolge: ${seq.length} von ${total}` }),
      this._hint('Räume in der gewünschten Reihenfolge antippen. Den zuletzt gewählten Raum erneut antippen, um ihn zurückzunehmen.'),
      h('div', { class: 'row' },
        this._primary('Speichern', () => this._doOrder(), seq.length === total),
        this._btn('Zurücksetzen', '', () => { this._ts.seq = []; this._renderPanel(); this._scheduleDraw(); }, seq.length > 0)));
  }

  _panelArea(p) {
    const ts = this._ts;
    if (!ts.pts) { p.append(this._hint('Karte noch nicht bereit.')); return; }
    const bb = this._areaRect();
    const w = bb[2] - bb[0];
    const hgt = bb[3] - bb[1];
    const valid = this._areaValid();
    p.append(h('div', { class: 'line', text: `Bereich: ${fmtM(w)} × ${fmtM(hgt)} m` }));
    if (!valid) p.append(h('div', { class: 'warn', text: 'Jede Seite muss zwischen 0,3 und 20 m lang sein.' }));
    else p.append(h('div', { class: 'sub', text: 'Rechteck mit den Griffen anpassen, in der Fläche verschieben oder außerhalb neu aufziehen.' }));
    const row = h('div', { class: 'row' });
    for (const n of [1, 2]) {
      const c = h('button', { type: 'button', class: 'chip' + (ts.count === n ? ' active' : ''), text: `${n}×` });
      onTap(c, () => { ts.count = n; this._renderPanel(); });
      row.append(c);
    }
    p.append(row, h('div', { class: 'row' },
      this._primary('Reinigen', () => this._doArea(), valid),
      this._btn('Zurücksetzen', '', () => { this._defaultArea(); this._renderPanel(); this._scheduleDraw(); }, true)));
  }
}

customElements.define('x1-map-card', X1MapCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === 'x1-map-card')) {
  window.customCards.push({
    type: 'x1-map-card',
    name: 'X1 Karte',
    description: 'Karte, Editor und 3D-Ansicht für den Saugroboter',
  });
}
})();
