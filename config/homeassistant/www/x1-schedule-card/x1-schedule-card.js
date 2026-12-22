/*
 * x1-schedule-card - Lovelace custom card for the cleaning schedules of the
 * X1 Omni robot vacuum.
 *
 * Lists the schedules stored on the robot and edits them: time, weekdays,
 * whole home or chosen rooms, and (optional) own suction, water and passes per
 * room. Also sets the robot's do-not-disturb window. Vanilla web component: no imports, no CDN, no build step.
 *
 * Requests are published through mqtt.publish; the list arrives on
 * schedules_entity, the outcome of a request on edit_entity.
 *
 * Input handling uses pointer events only (no click handlers): the card is
 * meant to sit inside a button-card that prevents the synthetic click on touch.
 *
 * Config (all optional): schedules_entity, edit_entity, rooms_entity,
 *   vacuum_entity, water_entity, topic
 */
(() => {
'use strict';

if (customElements.get('x1-schedule-card')) return;

const DEFAULTS = {
  schedules_entity: 'sensor.x1_omni_schedules',
  edit_entity: 'sensor.x1_omni_schedule_edit',
  rooms_entity: 'sensor.x1_omni_rooms',
  vacuum_entity: 'vacuum.x1_omni',
  water_entity: 'select.x1_omni_water_level',
  topic: 'ecovacs-local/x1-omni/command/schedule',
};

const ACCENT = '#A86F43';
const RESULT_TIMEOUT_MS = 30000;
// Robot order: Sunday first. Shown Monday first.
const DAY_ORDER = [1, 2, 3, 4, 5, 6, 0];
const DAY_NAMES = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'];
const FANS = [[1000, 'Leise'], [0, 'Normal'], [1, 'Stark'], [2, 'Maximal']];
const WATERS = [[1, 'Niedrig'], [2, 'Mittel'], [3, 'Hoch']];
const COUNTS = [[1, '1×'], [2, '2×']];

const labelOf = (list, v) => { const e = list.find((x) => x[0] === v); return e ? e[1] : '–'; };
const two = (n) => String(n).padStart(2, '0');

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

/** Tap from pointer events only; elements with the class "off" ignore it. */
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
    if (!node.classList.contains('off')) fn();
  });
  node.addEventListener('pointercancel', release);
  node.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') release(); });
  node.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && !node.classList.contains('off')) { e.preventDefault(); fn(); }
  });
}

/** Tap = fn(false); while held, fn(true) repeats. */
function onHold(node, fn) {
  let timer = 0;
  const stop = () => { clearTimeout(timer); timer = 0; node.classList.remove('press'); };
  node.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    stop();
    node.classList.add('press');
    fn(false);
    const tick = () => {
      if (!node.isConnected) { stop(); return; }
      fn(true);
      timer = setTimeout(tick, 220);
    };
    timer = setTimeout(tick, 500);
  });
  for (const t of ['pointerup', 'pointercancel', 'pointerleave']) node.addEventListener(t, stop);
  node.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fn(false); }
  });
}

const CSS = `
:host { display: block; text-align: left; font-family: var(--wd-font, 'Figtree', system-ui, sans-serif); color: var(--wd-ink, #2B2420); }
* { box-sizing: border-box; }
[hidden] { display: none !important; }
.card { position: relative; background: var(--wd-card, #FAF6F1); border-radius: 20px; padding: 12px; min-height: 90px;
  display: flex; flex-direction: column; gap: 10px;
  -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; -webkit-tap-highlight-color: transparent; }
.body { display: flex; flex-direction: column; gap: 10px; }
.hint { font-size: 13px; font-weight: 600; line-height: 1.4; color: var(--wd-muted, #5B4D44); }
.warn { font-size: 13px; font-weight: 600; line-height: 1.4; padding: 8px 12px; border-radius: 12px;
  background: var(--wd-warn-bg, #FCEBD0); color: var(--wd-warn-ink, #7A4500); }
.item { display: flex; align-items: center; gap: 12px; width: 100%; padding: 12px; border-radius: 16px;
  background: var(--wd-surface2, #F2E9DF); }
.item .main { flex: 1; min-width: 0; text-align: left; cursor: pointer; touch-action: manipulation; outline-offset: 4px; }
.item .top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 10px; }
.item .time { font-size: 24px; font-weight: 800; font-variant-numeric: tabular-nums; }
.item .name { font-size: 16px; font-weight: 800; }
.item .days { font-size: 14px; font-weight: 700; }
.item .what { margin-top: 2px; font-size: 13px; font-weight: 600; line-height: 1.4; color: var(--wd-muted, #5B4D44); overflow-wrap: anywhere; }
.item .bad { margin-top: 4px; font-size: 13px; font-weight: 700; color: var(--wd-warn-ink, #7A4500); }
.item.disabled .main { opacity: .55; }
.switch { flex: none; position: relative; width: 56px; height: 44px; border: 0; padding: 0; background: transparent; cursor: pointer;
  touch-action: manipulation; }
.switch::before { content: ''; position: absolute; left: 2px; right: 2px; top: 7px; height: 30px; border-radius: 15px;
  background: var(--wd-line-strong, rgba(43,36,32,.22)); transition: background .15s; }
.switch::after { content: ''; position: absolute; left: 5px; top: 10px; width: 24px; height: 24px; border-radius: 50%;
  background: #fff; box-shadow: 0 1px 3px rgba(43,36,32,.35); transition: transform .15s; }
.switch.on::before { background: var(--wd-home, #2E7D32); }
.switch.on::after { transform: translateX(22px); }
button.chip, button.btn { font: inherit; font-size: 13px; font-weight: 700; min-height: 42px; padding: 0 14px; border-radius: 14px;
  border: 1px solid var(--wd-line-strong, rgba(43,36,32,.22)); background: var(--wd-card, #FAF6F1); color: var(--wd-ink, #2B2420);
  cursor: pointer; touch-action: manipulation; }
button.chip.active { background: var(--wd-accent-bg, rgba(196,138,90,.20)); border-color: ${ACCENT}; }
button.press { transform: scale(.97); }
button.btn.primary { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
button.btn.primary.danger { background: #B5483C; border-color: #B5483C; color: #fff; }
button.btn.danger:not(.primary) { color: #9C2F25; border-color: rgba(181,72,60,.55); }
button.off { opacity: .45; cursor: default; }
.group { display: flex; flex-direction: column; gap: 8px; padding: 12px; border-radius: 16px; background: var(--wd-surface2, #F2E9DF); }
.label { font-size: 13px; font-weight: 800; color: var(--wd-muted, #5B4D44); }
.row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.clock { display: flex; align-items: center; justify-content: center; gap: 10px; }
.clock .unit { display: flex; flex-direction: column; align-items: center; gap: 4px; }
.clock .num { font-size: 40px; font-weight: 800; line-height: 1.1; min-width: 60px; text-align: center; font-variant-numeric: tabular-nums; }
.clock .colon { font-size: 36px; font-weight: 800; }
.clock button { width: 72px; font-size: 20px; touch-action: none; }
.week { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 6px; }
.week button.chip { padding: 0; }
.opts { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 6px; }
.opts button.chip { padding: 0 4px; }
.line { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 8px; align-items: center; }
.line .k { font-size: 13px; font-weight: 700; }
.group.all { outline: 1.5px dashed var(--wd-line-strong, rgba(43,36,32,.22)); outline-offset: -1.5px; }
.group .rn { font-size: 15px; font-weight: 800; }
.end { justify-content: flex-end; }
.end .btn.danger:not(.primary) { margin-right: auto; }
.toast { max-width: 100%; padding: 9px 16px; border-radius: 14px; font-size: 13px; font-weight: 700; text-align: center; }
.toast.err { background: var(--wd-warn-bg, #FCEBD0); color: var(--wd-warn-ink, #7A4500); }
.toast.ok { background: var(--wd-ok-bg, #E3F0E0); color: var(--wd-ok-ink, #1F5E23); }
`;

class X1ScheduleCard extends HTMLElement {
  static getStubConfig() { return {}; }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._cfg = null;
    this._hass = null;
    this._objs = {};
    this._draft = null;      // the schedule being edited; null = list view
    this._dnd = null;        // the do-not-disturb window being edited
    this._ask = false;       // delete confirmation shown
    this._pending = null;
    this._toastT = 0;
  }

  setConfig(config) {
    this._cfg = Object.assign({}, DEFAULTS, config && typeof config === 'object' ? config : {});
    if (!this._body) this._build();
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._cfg) return;
    let changed = false;
    for (const key of ['schedules_entity', 'edit_entity', 'rooms_entity']) {
      const obj = hass.states[this._cfg[key]];
      if (this._objs[key] !== obj) {
        this._objs[key] = obj;
        // An open editor only needs the rooms again when it is saved.
        if (key === 'edit_entity') this._checkResult(obj);
        else changed = true;
      }
    }
    if (changed && !this._draft && !this._dnd) this._render();
  }

  get hass() { return this._hass; }

  getCardSize() { return 4; }

  disconnectedCallback() {
    clearTimeout(this._toastT);
    if (this._pending) { clearTimeout(this._pending.timer); this._pending = null; }
  }

  connectedCallback() { if (this._body) this._render(); }

  _build() {
    this._body = h('div', { class: 'body' });
    this._toastEl = h('div', { class: 'toast', hidden: true, role: 'status' });
    const card = h('div', { class: 'card' }, this._body, this._toastEl);
    // The outer button-card must not treat these as its own tap.
    for (const type of ['pointerdown', 'pointerup', 'pointermove', 'pointercancel',
      'touchstart', 'touchend', 'touchmove', 'mousedown', 'mouseup', 'click']) {
      card.addEventListener(type, (e) => e.stopPropagation());
    }
    this.shadowRoot.append(h('style', { text: CSS }), card);
  }

  /* ----------------------------- data ----------------------------- */

  _attrs() {
    const s = this._objs.schedules_entity;
    return s && s.state !== 'unavailable' && s.state !== 'unknown' ? s.attributes : null;
  }

  _rooms() {
    const s = this._objs.rooms_entity;
    const rows = (s && s.attributes && s.attributes.rooms) || [];
    return rows.map((r) => ({ id: Number(r.id), name: r.name || `Raum ${r.id}` }));
  }

  /** Suction and water as set on the robot now, the start values of a new schedule. */
  _current() {
    const vac = this._hass && this._hass.states[this._cfg.vacuum_entity];
    const water = this._hass && this._hass.states[this._cfg.water_entity];
    const fan = Number(vac && vac.attributes.fan_speed);
    const w = WATERS.find((x) => water && x[1] === water.state);
    return { fan: FANS.some((f) => f[0] === fan) ? fan : 0, water: w ? w[0] : 2, count: 1 };
  }

  _daysText(days) {
    if (days === '0000000') return 'Einmalig';
    if (days === '1111111') return 'Täglich';
    if (days === '0111110') return 'Mo–Fr';
    if (days === '1000001') return 'Sa, So';
    return DAY_ORDER.filter((d) => days[d] === '1').map((d) => DAY_NAMES[d]).join(', ');
  }

  _settingsText(r) {
    return `${labelOf(FANS, r.fan)}, Wasser ${labelOf(WATERS, r.water).toLowerCase()}, ${labelOf(COUNTS, r.count)}`;
  }

  _whatText(s) {
    if (s.mode === 'auto') return 'Ganze Wohnung · aktuelle Einstellungen';
    if (s.mode === 'rooms') return s.rooms.map((r) => r.name).join(', ') + ' · aktuelle Einstellungen';
    if (s.mode !== 'custom') return 'Mit der App erstellt, hier nur schaltbar';
    if (!s.rooms.length) return 'Eigene Einstellungen';
    const texts = s.rooms.map((r) => this._settingsText(r));
    if (texts.every((t) => t === texts[0])) {
      return s.rooms.map((r) => r.name).join(', ') + ' · ' + texts[0];
    }
    return s.rooms.map((r, i) => `${r.name} (${texts[i]})`).join(' · ');
  }

  /** The robot skips schedules inside its do-not-disturb window. */
  _inDnd(hour, minute) {
    const a = this._attrs();
    const d = a && a.dnd;
    if (!d || !d.enabled || !d.start || !d.end) return false;
    const t = `${two(hour)}:${two(minute)}`;
    return d.start <= d.end ? t >= d.start && t < d.end : t >= d.start || t < d.end;
  }

  _dndText() {
    const d = this._attrs().dnd;
    return `„Nicht stören“ ist von ${d.start} bis ${d.end} Uhr aktiv. In dieser Zeit startet der Roboter keinen Zeitplan.`;
  }

  /* --------------------------- requests --------------------------- */

  _send(act, fields, okMsg) {
    if (this._pending || !this._hass) return;
    const id = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
    const timer = setTimeout(() => this._finish(id, 'Keine Antwort vom Roboter', 'err'), RESULT_TIMEOUT_MS);
    this._pending = { id, okMsg, timer };
    this._render();
    Promise.resolve()
      .then(() => this._hass.callService('mqtt', 'publish', {
        topic: this._cfg.topic, payload: JSON.stringify(Object.assign({ id, act }, fields)), qos: 1, retain: false,
      }))
      .catch(() => this._finish(id, 'Senden fehlgeschlagen', 'err'));
  }

  _finish(id, msg, kind) {
    const p = this._pending;
    if (!p || p.id !== id) return;
    clearTimeout(p.timer);
    this._pending = null;
    if (kind === 'ok') { this._draft = null; this._dnd = null; this._ask = false; }
    this._render();
    this._toast(msg, kind);
  }

  _checkResult(e) {
    const p = this._pending;
    if (!p || !e || !e.attributes || e.attributes.id !== p.id) return;
    if (e.attributes.ok === true) this._finish(p.id, p.okMsg, 'ok');
    else this._finish(p.id, this._errorText(e.attributes), 'err');
  }

  _errorText(a) {
    switch (a.error) {
      case 'rejected': return 'Abgelehnt: ' + (a.detail || 'unbekannt');
      case 'same_time': return 'Zu dieser Zeit gibt es schon einen Zeitplan';
      case 'full': return 'Der Roboter kann keine weiteren Zeitpläne speichern';
      case 'robot not connected': return 'Roboter nicht verbunden';
      case 'not_verified': return 'Nicht bestätigt – bitte Liste prüfen';
      default: return 'Fehler: ' + (a.error || (a.code != null ? `Code ${a.code}` : 'unbekannt'));
    }
  }

  _toast(msg, kind) {
    const t = this._toastEl;
    t.textContent = msg;
    t.className = 'toast ' + kind;
    t.hidden = false;
    clearTimeout(this._toastT);
    this._toastT = setTimeout(() => { t.hidden = true; }, kind === 'err' ? 6000 : 2800);
  }

  /* ----------------------------- views ---------------------------- */

  _button(cls, text, fn, attrs) {
    const b = h('button', Object.assign({ type: 'button', class: cls, text }, attrs));
    if (this._pending) b.classList.add('off');
    onTap(b, fn);
    return b;
  }

  _render() {
    if (!this._body) return;
    this._body.replaceChildren(...(this._draft ? this._editView() : this._dnd ? this._dndView() : this._listView()));
  }

  _listView() {
    const a = this._attrs();
    if (!a) return [h('div', { class: 'hint', text: 'Zeitpläne nicht verfügbar – Roboter nicht verbunden.' })];
    const list = a.schedules || [];
    const out = [];
    if (!list.length) out.push(h('div', { class: 'hint', text: 'Kein Zeitplan eingerichtet.' }));
    if (list.some((s) => s.enabled && this._inDnd(s.hour, s.minute))) {
      out.push(h('div', { class: 'warn', text: this._dndText() }));
    }
    for (const s of list) out.push(this._item(s));
    out.push(h('div', { class: 'row' }, this._button('btn primary', 'Neuer Zeitplan', () => this._open(null))));
    if (a.dnd && a.dnd.start && a.dnd.end) out.push(this._dndItem(a.dnd));
    return out;
  }

  _dndItem(d) {
    const main = h('div', { class: 'main', role: 'button', tabindex: '0', 'aria-label': 'Nicht stören bearbeiten' },
      h('div', { class: 'top' },
        h('span', { class: 'name', text: 'Nicht stören' }),
        h('span', { class: 'days', text: `${d.start}–${d.end}` })),
      h('div', { class: 'what', text: 'In dieser Zeit startet der Roboter keinen Zeitplan.' }));
    if (this._pending) main.classList.add('off');
    onTap(main, () => {
      const [h1, m1] = d.start.split(':').map(Number);
      const [h2, m2] = d.end.split(':').map(Number);
      this._dnd = { enabled: d.enabled, start: { hour: h1, minute: m1 }, end: { hour: h2, minute: m2 } };
      this._toastEl.hidden = true;
      this._render();
    });
    const sw = this._button('switch' + (d.enabled ? ' on' : ''), '', () => {
      this._send('dnd', { enabled: !d.enabled, start: d.start, end: d.end },
        d.enabled ? '„Nicht stören“ ausgeschaltet' : '„Nicht stören“ eingeschaltet');
    }, { role: 'switch', 'aria-checked': String(!!d.enabled), 'aria-label': 'Nicht stören' });
    return h('div', { class: 'item' + (d.enabled ? '' : ' disabled') }, main, sw);
  }

  _dndView() {
    const d = this._dnd;
    const text = (t) => `${two(t.hour)}:${two(t.minute)}`;
    const save = this._button('btn primary', this._pending ? 'Speichert …' : 'Speichern', () => {
      this._send('dnd', { enabled: d.enabled, start: text(d.start), end: text(d.end) }, '„Nicht stören“ gespeichert');
    });
    const check = () => save.classList.toggle('off', !!this._pending || text(d.start) === text(d.end));
    check();
    return [
      h('div', { class: 'label', text: 'Nicht stören' }),
      h('div', { class: 'group' }, h('div', { class: 'label', text: 'Beginn' }), this._clock(d.start, 'Beginn', check)),
      h('div', { class: 'group' }, h('div', { class: 'label', text: 'Ende' }), this._clock(d.end, 'Ende', check)),
      !d.enabled && h('div', { class: 'hint', text: '„Nicht stören“ ist ausgeschaltet. Speichern ändert nur die Zeiten.' }),
      h('div', { class: 'row end' },
        this._button('btn', 'Abbrechen', () => { this._dnd = null; this._render(); }), save),
    ].filter(Boolean);
  }

  /** Hour and minute steppers that change t.hour and t.minute. */
  _clock(t, name, changed) {
    const unit = (key, mod) => {
      const num = h('div', { class: 'num', text: two(t[key]) });
      const step = (dir) => (held) => {
        const by = held && key === 'minute' ? 5 : 1;
        let v = t[key] + dir * by;
        if (by === 5) v = dir > 0 ? Math.floor(v / 5) * 5 : Math.ceil(v / 5) * 5;
        t[key] = (v + mod) % mod;
        num.textContent = two(t[key]);
        changed();
      };
      const mk = (text, dir, label) => {
        const b = h('button', { type: 'button', class: 'chip', text, 'aria-label': label });
        onHold(b, step(dir));
        return b;
      };
      const label = `${name} ${key === 'hour' ? 'Stunde' : 'Minute'}`;
      return h('div', { class: 'unit' }, mk('+', 1, label + ' später'), num, mk('−', -1, label + ' früher'));
    };
    return h('div', { class: 'clock' }, unit('hour', 24), h('span', { class: 'colon', text: ':' }), unit('minute', 60));
  }

  _item(s) {
    const time = `${two(s.hour)}:${two(s.minute)}`;
    const main = h('div', { class: 'main', role: 'button', tabindex: '0', 'aria-label': `Zeitplan ${time} bearbeiten` },
      h('div', { class: 'top' },
        h('span', { class: 'time', text: time }),
        h('span', { class: 'days', text: this._daysText(s.days) })),
      h('div', { class: 'what', text: this._whatText(s) }),
      !s.valid && h('div', { class: 'bad', text: 'Passt nicht mehr zur Karte – bitte neu speichern' }),
      s.enabled && this._inDnd(s.hour, s.minute) && h('div', { class: 'bad', text: 'Startet nicht: „Nicht stören“' }));
    if (this._pending) main.classList.add('off');
    onTap(main, () => this._open(s));
    const sw = this._button('switch' + (s.enabled ? ' on' : ''), '', () => {
      this._send('enable', { sid: s.sid, enabled: !s.enabled }, s.enabled ? 'Ausgeschaltet' : 'Eingeschaltet');
    }, { role: 'switch', 'aria-checked': String(!!s.enabled), 'aria-label': `Zeitplan ${time}` });
    return h('div', { class: 'item' + (s.enabled ? '' : ' disabled') }, main, sw);
  }

  _open(s) {
    const cur = this._current();
    const known = new Set(this._rooms().map((r) => r.id));
    const d = {
      sid: s ? s.sid : null,
      enabled: s ? s.enabled : true,
      hour: s ? s.hour : 9,
      minute: s ? s.minute : 0,
      days: s ? s.days : '0111110',
      mode: s ? s.mode : 'auto',
      whole: true,
      own: s ? s.mode === 'custom' : false,
      sel: new Set(),
      set: new Map(),
      all: cur,
    };
    if (s) {
      for (const r of s.rooms) {
        if (!known.has(r.id)) continue;
        d.sel.add(r.id);
        if (r.fan != null) d.set.set(r.id, { fan: r.fan, water: r.water || cur.water, count: r.count || 1 });
      }
      d.whole = s.mode === 'auto' || (d.own && known.size > 0 && d.sel.size === known.size);
      const first = d.set.values().next().value;
      if (first) d.all = Object.assign({}, first);
    }
    this._draft = d;
    this._ask = false;
    this._toastEl.hidden = true;
    this._render();
  }

  _options(list, value, fn) {
    const box = h('div', { class: 'opts' });
    for (const [v, text] of list) {
      box.append(this._button('chip' + (v === value ? ' active' : ''), text, () => fn(v), { 'aria-pressed': String(v === value) }));
    }
    return box;
  }

  _settings(values, change) {
    return [['Saugstufe', FANS, 'fan'], ['Wasser', WATERS, 'water'], ['Durchgänge', COUNTS, 'count']].map(([k, list, key]) =>
      h('div', { class: 'line' }, h('span', { class: 'k', text: k }),
        this._options(list, values[key], (v) => { change(key, v); this._render(); })));
  }

  _valuesOf(id) {
    const d = this._draft;
    if (!d.set.has(id)) d.set.set(id, Object.assign({}, d.all));
    return d.set.get(id);
  }

  _editView() {
    const d = this._draft;
    const rooms = this._rooms();
    const out = [];

    if (d.mode === 'other') {
      out.push(h('div', { class: 'hint', text: 'Dieser Zeitplan wurde mit der App erstellt und lässt sich hier nur schalten oder löschen.' }));
      out.push(this._footer(d, false));
      return out;
    }

    // time
    this._warnEl = h('div', { class: 'warn', hidden: true });
    out.push(h('div', { class: 'group' },
      h('div', { class: 'label', text: 'Uhrzeit' }),
      this._clock(d, 'Start', () => this._updateWarn()),
      this._warnEl));
    this._updateWarn();

    // weekdays
    const week = h('div', { class: 'week' });
    for (const i of DAY_ORDER) {
      const on = d.days[i] === '1';
      week.append(this._button('chip' + (on ? ' active' : ''), DAY_NAMES[i], () => {
        d.days = d.days.slice(0, i) + (on ? '0' : '1') + d.days.slice(i + 1);
        this._render();
      }, { 'aria-pressed': String(on) }));
    }
    const once = d.days === '0000000';
    out.push(h('div', { class: 'group' },
      h('div', { class: 'label', text: 'Wiederholen' }), week,
      once && h('div', { class: 'hint', text: 'Ohne Wochentag läuft der Zeitplan einmal und schaltet sich danach aus.' })));

    // where
    const where = h('div', { class: 'group' }, h('div', { class: 'label', text: 'Bereich' }),
      this._options([[true, 'Ganze Wohnung'], [false, 'Räume']], d.whole, (v) => { d.whole = v; this._render(); }));
    if (!d.whole) {
      const row = h('div', { class: 'row' });
      for (const r of rooms) {
        const on = d.sel.has(r.id);
        row.append(this._button('chip' + (on ? ' active' : ''), r.name, () => {
          if (on) d.sel.delete(r.id); else d.sel.add(r.id);
          this._render();
        }, { 'aria-pressed': String(on) }));
      }
      where.append(row);
    }
    out.push(where);

    // settings
    const picked = d.whole ? rooms : rooms.filter((r) => d.sel.has(r.id));
    out.push(h('div', { class: 'group' }, h('div', { class: 'label', text: 'Einstellungen' }),
      this._options([[false, 'Aktuelle'], [true, 'Eigene']], d.own, (v) => { d.own = v; this._render(); }),
      h('div', { class: 'hint', text: d.own
        ? 'Saugstufe, Wasser und Durchgänge gelten nur für diesen Zeitplan.'
        : 'Es gilt, was beim Start am Roboter eingestellt ist.' })));
    if (d.own && picked.length) {
      if (picked.length > 1) {
        out.push(h('div', { class: 'group all' }, h('div', { class: 'rn', text: 'Für alle Räume' }),
          ...this._settings(this._common(picked), (key, v) => {
            d.all[key] = v;
            for (const r of picked) this._valuesOf(r.id)[key] = v;
          })));
      }
      for (const r of picked) {
        const vals = this._valuesOf(r.id);
        out.push(h('div', { class: 'group' }, h('div', { class: 'rn', text: r.name }),
          ...this._settings(vals, (key, v) => { vals[key] = v; })));
      }
    }
    out.push(this._footer(d, picked.length > 0));
    return out;
  }

  /** Values shared by all rooms; undefined where they differ. */
  _common(picked) {
    const out = {};
    for (const key of ['fan', 'water', 'count']) {
      const vals = new Set(picked.map((r) => this._valuesOf(r.id)[key]));
      if (vals.size === 1) out[key] = [...vals][0];
    }
    return out;
  }

  _updateWarn() {
    const d = this._draft;
    const hit = this._inDnd(d.hour, d.minute);
    this._warnEl.hidden = !hit;
    if (hit) this._warnEl.textContent = this._dndText();
  }

  _footer(d, canSave) {
    if (this._ask) {
      return h('div', { class: 'group' },
        h('div', { class: 'rn', text: 'Zeitplan löschen?' }),
        h('div', { class: 'row end' },
          this._button('btn', 'Behalten', () => { this._ask = false; this._render(); }),
          this._button('btn primary danger', this._pending ? 'Löscht …' : 'Löschen',
            () => this._send('delete', { sid: d.sid }, 'Zeitplan gelöscht'))));
    }
    const save = d.mode !== 'other' && this._button('btn primary', this._pending ? 'Speichert …' : 'Speichern', () => this._save());
    if (save && !canSave) save.classList.add('off');
    return h('div', { class: 'row end' },
      d.sid && this._button('btn danger', 'Löschen', () => { this._ask = true; this._render(); }),
      this._button('btn', 'Abbrechen', () => { this._draft = null; this._render(); }),
      save);
  }

  _save() {
    const d = this._draft;
    const rooms = this._rooms();
    const picked = d.whole ? rooms : rooms.filter((r) => d.sel.has(r.id));
    const req = { enabled: d.enabled, hour: d.hour, minute: d.minute, days: d.days };
    if (d.sid) req.sid = d.sid;
    if (d.own) {
      req.mode = 'custom';
      req.rooms = picked.map((r) => Object.assign({ id: r.id }, this._valuesOf(r.id)));
    } else if (d.whole) {
      req.mode = 'auto';
    } else {
      req.mode = 'rooms';
      req.rooms = picked.map((r) => r.id);
    }
    this._send('save', req, 'Zeitplan gespeichert');
  }
}

customElements.define('x1-schedule-card', X1ScheduleCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: 'x1-schedule-card',
  name: 'X1 Schedules',
  description: 'Cleaning schedules of the X1 Omni robot vacuum',
});
})();
