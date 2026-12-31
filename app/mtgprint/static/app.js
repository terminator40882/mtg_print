/* MTG Print Studio – Web-Oberfläche (ohne Build-Schritt, ohne externe Abhängigkeiten) */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n, d = 1) => Number(n).toLocaleString('de-DE', { minimumFractionDigits: d, maximumFractionDigits: d });
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (_) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (_) { /* ignore */ } };

const S = {
  info: null, settings: null,
  cards: [], cardMap: {},
  projects: [], project: null, geo: null,
  sel: null,            // {p, s}
  clipboard: null,
  busy: false,          // MPC-Fill-Import läuft (UI gesperrt)
  history: [], future: [],
  view: 'editor',
  side: 'front',        // Blattseite im Layout: 'front' | 'back' (eigene Rückseiten)
  filter: '',
  libSel: new Set(),
  zoom: 1,
  printer: null, calib: null,
};

// ------------------------------------------------------------------ API
async function api(method, url, body, isForm = false) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opt.body = body;
    else { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  }
  const r = await fetch(url, opt);
  let data = null;
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('json')) data = await r.json();
  if (!r.ok) {
    let msg = data && data.detail ? data.detail : `${r.status} ${r.statusText}`;
    if (Array.isArray(msg)) msg = msg.map((m) => m.msg).join(', ');
    throw new Error(msg);
  }
  return data;
}

function toast(msg, kind = '', ms = 4200) {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), ms);
}

async function guard(fn, okMsg) {
  try {
    const r = await fn();
    if (okMsg) toast(okMsg, 'ok');
    return r;
  } catch (e) {
    console.error(e);
    toast(e.message || String(e), 'bad', 7000);
    return undefined;
  }
}

// ------------------------------------------------------------------ Modal
function modal({ title, body, buttons = [], wide = false, blocking = false, onOpen }) {
  return new Promise((resolve) => {
    const bg = document.createElement('div');
    // blocking: nur über die eigenen Knöpfe bzw. close() schließbar (kein ×, Esc, Klick daneben)
    bg.className = `modal-bg${blocking ? ' busy-modal' : ''}`;
    bg.innerHTML = `<div class="modal ${wide ? 'wide' : ''}">
      <header><h2>${esc(title)}</h2>${blocking ? '' : '<button class="x" data-x>×</button>'}</header>
      <div class="body">${body}</div>
      <footer></footer></div>`;
    const footer = $('footer', bg);
    const close = (v) => { bg.remove(); document.removeEventListener('keydown', onKey); resolve(v); };
    buttons.forEach((b) => {
      const btn = document.createElement('button');
      btn.className = `btn ${b.cls || ''}`;
      btn.textContent = b.label;
      btn.onclick = async () => {
        if (b.onClick) {
          btn.disabled = true;
          const res = await b.onClick(bg);
          btn.disabled = false;
          if (res === false) return;
          close(res === undefined ? b.value : res);
        } else close(b.value);
      };
      footer.appendChild(btn);
    });
    if (!blocking) {
      $('[data-x]', bg).onclick = () => close(null);
      bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(null); });
    }
    const onKey = (e) => {
      if (e.key === 'Escape' && !blocking) close(null);
      if (e.key === 'Enter' && e.target.tagName === 'INPUT' && e.target.type !== 'file') {
        const primary = $('footer .primary', bg);
        if (primary) { e.preventDefault(); primary.click(); }
      }
    };
    document.addEventListener('keydown', onKey);
    $('#modal-root').appendChild(bg);
    if (onOpen) onOpen(bg, close);
    const first = $('[autofocus]', bg);
    if (first) setTimeout(() => { first.focus(); first.select && first.select(); }, 30);
  });
}

async function prompt(title, label, value = '') {
  let v = null;
  const r = await modal({
    title,
    body: `<div class="form"><label>${esc(label)}</label><input type="text" id="prompt-in" value="${esc(value)}" autofocus></div>`,
    buttons: [{ label: 'Abbrechen' }, { label: 'OK', cls: 'primary', onClick: (bg) => { v = $('#prompt-in', bg).value.trim(); return v; } }],
  });
  return r === null ? null : v;
}

async function confirmBox(title, text, okLabel = 'OK', danger = false) {
  const r = await modal({ title, body: `<p>${text}</p>`, buttons: [{ label: 'Abbrechen', value: false }, { label: okLabel, cls: danger ? 'danger' : 'primary', value: true }] });
  return r === true;
}

// ------------------------------------------------------------------ Karten-Thumbnails
function thumbHTML(card, extra = '') {
  if (!card) return `<div class="cardthumb ${extra}"></div>`;
  const fx = card.fx || 0, fy = card.fy || 0;
  const w = 100 / (1 - 2 * fx), h = 100 / (1 - 2 * fy);
  const l = -fx * w, t = -fy * h;
  return `<div class="cardthumb ${extra}"><img loading="lazy" src="${card.thumb}" style="width:${w}%;height:${h}%;left:${l}%;top:${t}%"></div>`;
}

function cardWarnings(c) {
  const w = [];
  if (c.dpi < 250) w.push({ cls: 'bad', text: `${c.dpi} DPI – unscharf` });
  else if (c.dpi < 300) w.push({ cls: 'warn', text: `${c.dpi} DPI` });
  const hasPad = !['none'].includes(c.bleed_mode);
  // MPC/Auto erkennen Bilder ohne Padding selbst (künstlicher Bleed) – dann kein Warnhinweis
  if (c.suggested_mode === 'none' && hasPad && !['custom', 'mpc', 'auto'].includes(c.bleed_mode)) w.push({ cls: 'warn', text: 'Sieht aus wie ohne Padding' });
  if (c.suggested_mode === 'mpc' && c.bleed_mode === 'none') w.push({ cls: 'warn', text: 'Sieht aus wie mit Padding' });
  if (['mpc', 'auto'].includes(c.bleed_mode) && c.detected_mismatch_pct > 0.5) {
    w.push({ cls: 'warn', text: 'Bildformat passt zu keiner Bleed-Konvention' });
  }
  if (c.bleed_mode === 'eighth' && c.detected_bleed_mm > 0.5 && Math.abs(c.detected_bleed_mm - 3.175) > 0.1) {
    w.push({ cls: 'warn', text: `Bild passt eher zu ${c.detected_convention}` });
  }
  return w;
}

// Neutrale Hinweise (keine Warnung): z.B. automatisch erkanntes Bild ohne Padding
function cardNotes(c) {
  const n = [];
  if (c.synthetic_bleed && c.bleed_mode !== 'none') n.push({ cls: 'ok', text: 'Ohne Padding erkannt – künstlicher Bleed' });
  if (c.watermark_box) n.push({ cls: 'ok', text: 'Wasserzeichen geschwärzt' });
  if (symPlace(c)) n.push({ cls: 'ok', text: 'Symbol eingesetzt' });
  return n;
}

// ------------------------------------------------------------------ Daten laden
async function loadCards() {
  S.cards = await api('GET', '/api/cards');
  S.cardMap = Object.fromEntries(S.cards.map((c) => [c.id, c]));
  watchRefresh();
}

// Nach einem Update analysiert der Server ältere Karten im Hintergrund neu: Fortschritt in der
// Navbar zeigen, am Ende die Kartenliste einmal neu laden. Die Oberfläche bleibt benutzbar.
let refreshWatched = false;
async function watchRefresh() {
  if (refreshWatched) return;
  refreshWatched = true;
  const note = $('#refresh-note');
  let ran = false;
  try {
    for (;;) {
      const r = await api('GET', '/api/cards/refresh').catch(() => null);
      if (r && !r.running) break;
      if (r) {
        ran = true;
        note.hidden = false;
        note.textContent = `Karten werden nach Update neu analysiert: ${r.done} / ${r.total}`;
        note.title = 'Läuft im Hintergrund, du kannst normal weiterarbeiten. Neuladen der Seite ist nicht nötig.';
      }
      await new Promise((res) => setTimeout(res, 3000));
    }
  } finally {
    note.hidden = true;
    refreshWatched = false;
  }
  if (ran) await guard(async () => { await loadCards(); if (!$('.modal-bg') && ['editor', 'library'].includes(S.view)) refreshView(); });
}

async function loadProjects() {
  S.projects = await api('GET', '/api/projects');
}

async function openProject(id, keepHistory = false) {
  const p = await api('GET', `/api/projects/${id}`);
  setProject(p);
  if (!keepHistory) { S.history = []; S.future = []; S.side = 'front'; }
  if (!S.sel || S.sel.p >= p.pages.length) S.sel = { p: 0, s: 0 };
  renderEditor();
}

function setProject(p) {
  S.project = p;
  S.geo = p.geometry;
}

// ------------------------------------------------------------------ Projekt-Mutationen (mit Undo)
let saveTimer = null;
function snapshot() { return JSON.stringify(S.project.pages); }
function mutate(fn, { render = true } = {}) {
  S.history.push(snapshot());
  if (S.history.length > 80) S.history.shift();
  S.future = [];
  fn(S.project.pages);
  normalizePages();
  scheduleSave();
  if (render) renderEditor();
}
function normalizePages() {
  const per = S.geo.slots.length;
  const pages = S.project.pages;
  if (!pages.length) pages.push(Array(per).fill(null));
  pages.forEach((p) => { while (p.length < per) p.push(null); p.length = per; });
}
function undo() {
  if (!S.history.length) return toast('Nichts zum Rückgängigmachen');
  S.future.push(snapshot());
  S.project.pages = JSON.parse(S.history.pop());
  scheduleSave(); renderEditor();
}
function redo() {
  if (!S.future.length) return;
  S.history.push(snapshot());
  S.project.pages = JSON.parse(S.future.pop());
  scheduleSave(); renderEditor();
}
function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveNow, 400);
}
async function saveNow() {
  clearTimeout(saveTimer);
  saveTimer = null;
  if (!S.project) return;
  await guard(async () => {
    const p = await api('PUT', `/api/projects/${S.project.id}`, { pages: S.project.pages });
    S.project.updated = p.updated;
  });
}
async function flushSave() { if (saveTimer) await saveNow(); }

const flat = () => S.project.pages.flat();
// Slot = "<Karten-ID>" oder "<Karten-ID>|<ID der eigenen Rückseite>" (doppelseitige Karte)
const frontId = (slot) => (slot ? slot.split('|')[0] : null);
const backId = (slot) => (slot && slot.split('|')[1]) || null;
const withBack = (slot, back) => (back ? `${frontId(slot)}|${back}` : frontId(slot));
const isBack = () => S.side === 'back';
const shownId = (slot) => (isBack() ? backId(slot) : frontId(slot));   // Karte der angezeigten Blattseite
// Rückseite einer Karte setzen (null = Standard-Rückseite)
function setBack(p, s, id) {
  const slot = S.project.pages[p][s];
  if (!slot) return toast('Hier liegt keine Karte – zuerst in der Ansicht „Vorderseiten“ eine einsetzen', 'bad');
  if (backId(slot) !== id) mutate((pg) => { pg[p][s] = withBack(slot, id); });
}
// Slot leeren; in der Rückseiten-Ansicht nur die Rückseite entfernen
function clearSlot(p, s) {
  if (isBack()) { if (backId(S.project.pages[p][s])) setBack(p, s, null); } else mutate((pg) => { pg[p][s] = null; });
}
function fromFlat(list) {
  const per = S.geo.slots.length;
  while (list.length && list[list.length - 1] == null) list.pop();
  const pages = [];
  for (let i = 0; i < list.length; i += per) pages.push(list.slice(i, i + per));
  if (!pages.length) pages.push([]);
  pages.forEach((p) => { while (p.length < per) p.push(null); });
  return pages;
}
function appendCards(ids) {
  mutate((pages) => {
    const list = pages.flat();
    while (list.length && list[list.length - 1] == null) list.pop();
    const per = S.geo.slots.length;
    const startIdx = list.length;
    list.push(...ids);
    S.project.pages = fromFlat(list);
    S.sel = { p: Math.floor((startIdx + ids.length) / per), s: (startIdx + ids.length) % per };
    if (S.sel.p >= S.project.pages.length) S.sel = { p: S.project.pages.length - 1, s: per - 1 };
  });
}
function placeInSelected(cardId) {
  if (!S.sel) S.sel = { p: 0, s: 0 };
  if (isBack()) return setBack(S.sel.p, S.sel.s, frontId(cardId));
  const per = S.geo.slots.length;
  mutate((pages) => {
    pages[S.sel.p][S.sel.s] = cardId;
    // Auswahl weiterschieben -> schnelles Befüllen per Klick
    let { p, s } = S.sel;
    s++;
    if (s >= per) { s = 0; p++; if (p >= pages.length) pages.push(Array(per).fill(null)); }
    S.sel = { p, s };
  });
}
function nextFree(p, s) {
  const per = S.geo.slots.length;
  const list = flat();
  for (let i = p * per + s + 1; i < list.length; i++) if (!list[i]) return { p: Math.floor(i / per), s: i % per };
  return null;
}
function duplicateSlot(p, s) {
  const id = S.project.pages[p][s];
  if (!id) return;
  const nf = nextFree(p, s);
  mutate((pages) => {
    if (nf) pages[nf.p][nf.s] = id;
    else { const per = S.geo.slots.length; const np = Array(per).fill(null); np[0] = id; pages.push(np); }
  });
}

// ------------------------------------------------------------------ Rendering: Editor
function pxPerMm() { return (420 * S.zoom) / S.geo.page_w; }

function renderEditor() {
  if (!S.project) return;
  renderProjectSelect();
  renderSide();
  renderSideLib();
  renderPages();
  renderSummary();
  renderSlotPanel();
  renderSymbolPanel();
}

// Umschalter Vorderseiten / Rückseiten über den Bögen
function renderSide() {
  const back = isBack();
  $$('#side-switch [data-side]').forEach((b) => {
    b.classList.toggle('active', b.dataset.side === S.side);
    b.setAttribute('aria-pressed', b.dataset.side === S.side);
  });
  $('#sort-double').hidden = !back;
  $('#back-shift').hidden = !back;
  $('#back-shift-in').value = backShift();
  showShiftArrow();
  $('#view-editor').classList.toggle('side-back', back);
  $('[data-action="print-dialog"]').textContent = back ? '🖨 Rückseiten drucken…' : '🖨 Drucken…';
  $('#lib-hint').innerHTML = back
    ? 'Klick = als <b>Rückseite</b> in markierten Slot · Ziehen = Rückseite setzen · Slot hierher ziehen = Rückseite entfernen'
    : 'Klick = in markierten Slot · Ziehen = platzieren · <b>+</b> = anhängen · Slot hierher ziehen = entfernen';
}
// Versatz der Rückseiten in mm (+ = rechts), gespeichert im aktiven Druckprofil
const backShift = () => activePP().layout.back_shift_x;
const mmTxt = (v) => `${fmt(Math.abs(v))} mm nach ${v < 0 ? 'links' : 'rechts'}`;
function showShiftArrow() { $('#back-shift-arrow').textContent = Number($('#back-shift-in').value) < 0 ? '←' : '→'; }
let shiftSave = null;    // laufendes Speichern – PDF/Druck warten darauf
function saveBackShift() {
  const inp = $('#back-shift-in');
  const v = Math.round(Math.min(10, Math.max(-10, Number(inp.value))) * 10) / 10;
  if (inp.value === '' || !Number.isFinite(v)) { inp.value = backShift(); showShiftArrow(); return; }
  inp.value = v;
  showShiftArrow();
  if (v !== backShift()) shiftSave = Promise.resolve(shiftSave).then(() => updatePP({ layout: { back_shift_x: v } }));
}
function setSide(side) {
  if (side === S.side) return;
  S.side = side;
  renderEditor();
}

// Symbol unten rechts: pro Projekt (S.info.symbol_options); Vorschau blendet es über das Kartenbild
const projectSymbol = () => (S.project && S.project.symbol && S.project.symbol !== 'none' ? S.project.symbol : null);
// Platz und Farben des Projekt-Symbols auf dieser Karte ({box, ink, badge}) oder null. Karten, die
// nach einem Update noch nicht neu analysiert sind, kennen nur den Platz des Goblins.
function symPlace(card) {
  const sym = projectSymbol();
  if (!sym) return null;
  if (card.symbol_places) return card.symbol_places[sym] || null;
  return sym === 'goblin' && card.symbol_box ? { box: card.symbol_box, ink: card.symbol_ink, badge: card.symbol_badge } : null;
}

function renderSymbolPanel() {
  const cur = S.project.symbol || 'none';
  $('#symbol-panel').innerHTML = `<div class="panel-title">Symbol unten rechts</div>
    <div class="seg seg-light sym-seg" role="group">${Object.entries(S.info.symbol_options).map(([k, label]) => `
      <button type="button" data-symbol="${k}" class="${k === cur ? 'active' : ''}">${k !== 'none' ? `<img src="/api/symbols/${k}/preview.png?height=32&transparent=1" alt="">` : ''}${esc(label)}</button>`).join('')}</div>
    <div class="hint">Nur auf Karten mit freiem schwarzem Rand unten rechts (Wasserzeichen dort werden vorher geschwärzt). Gilt für Vorschau, PDF und Druck dieses Projekts.</div>`;
}

async function setProjectSymbol(key) {
  if (key === (S.project.symbol || 'none')) return;
  await flushSave();
  const p = await guard(() => api('PUT', `/api/projects/${S.project.id}`, { symbol: key }));
  if (!p) return;
  setProject(p);
  renderPages(); renderSlotPanel(); renderSymbolPanel();
}

function renderProjectSelect() {
  const sel = $('#project-select');
  sel.innerHTML = S.projects.map((p) => `<option value="${p.id}" ${p.id === S.project.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
  if (!S.projects.find((p) => p.id === S.project.id)) sel.insertAdjacentHTML('afterbegin', `<option value="${S.project.id}" selected>${esc(S.project.name)}</option>`);
}

function usageCounts() {
  const counts = {};
  flat().forEach((slot) => [frontId(slot), backId(slot)].forEach((id) => { if (id) counts[id] = (counts[id] || 0) + 1; }));
  return counts;
}

function filteredCards() {
  const f = S.filter.toLowerCase();
  return S.cards.filter((c) => !f || c.name.toLowerCase().includes(f) || (c.original_name || '').toLowerCase().includes(f))
    // neueste zuerst (links oben); gleich alt: nach Name
    .sort((a, b) => (b.created || 0) - (a.created || 0) || a.name.localeCompare(b.name, 'de', { numeric: true }));
}

function renderSideLib() {
  const counts = usageCounts();
  const list = filteredCards();
  const box = $('#side-lib');
  if (!S.cards.length) {
    box.innerHTML = `<div class="empty-state" style="padding:30px 6px">Noch keine Karten.<br><br><button class="btn primary small" data-action="open-upload">Bilder hochladen</button></div>`;
    return;
  }
  box.innerHTML = list.map((c) => {
    const warn = cardWarnings(c).length ? '<span class="warn-dot">!</span>' : '';
    return `<div class="lib-item" draggable="true" data-card="${c.id}" title="${esc(c.name)}">
      ${thumbHTML(c)}
      ${counts[c.id] ? `<span class="count">${counts[c.id]}×</span>` : ''}
      <button class="add" data-add="${c.id}" title="Ans Ende anhängen (Shift: 4×)">+</button>${warn}
      <div class="name">${esc(c.name)}</div></div>`;
  }).join('') || '<div class="empty-state">Keine Treffer</div>';
}

function visRect(slot, card) {
  const fx = card ? card.fx || 0 : 0, fy = card ? card.fy || 0 : 0;
  const rot = !!slot.rotated;
  // Karte im Bild ist immer hochkant; bei gedrehten Slots sind die Achsen vertauscht
  const cw = rot ? slot.h : slot.w, ch = rot ? slot.w : slot.h;
  const imgW = cw / (1 - 2 * fx), imgH = ch / (1 - 2 * fy);
  let ax = fx * imgW, ay = fy * imgH;
  if (rot) [ax, ay] = [ay, ax];
  const b = slot.bleed;
  const l = Math.min(b.l, ax), r = Math.min(b.r, ax), t = Math.min(b.t, ay), bt = Math.min(b.b, ay);
  const v = { x: slot.x - l, y: slot.y - t, w: slot.w + l + r, h: slot.h + t + bt, iw: imgW, ih: imgH, rot };
  // runde Ecken (Abstand „Die Cutter“): Kartenradius + Bleed, konzentrisch zur Kartenecke
  v.rad = slot.corner_radius > 0 ? slot.corner_radius + Math.min(l, r, t, bt) : 0;
  // Bild so platzieren, dass sein Mittelpunkt auf der Slotmitte liegt (dann ggf. drehen)
  v.ix = slot.x + slot.w / 2 - v.x - imgW / 2;
  v.iy = slot.y + slot.h / 2 - v.y - imgH / 2;
  return v;
}

// Symbol unten rechts so einblenden, wie es gedruckt wird: hell oder schwarz, ggf. an einer Farbkante
// zweigeteilt oder weiß auf schwarzer Ellipse. pw/ph: Größe des Kartenbilds in px.
function symOverlayHTML(card, sym, pw, ph) {
  const place = symPlace(card);
  if (!place) return '';
  const sb = place.box;
  const ink = place.ink || { left: 'light', right: 'light', split: null };
  const pct = (b) => `left:${b[0] * 100}%;top:${b[1] * 100}%;width:${(b[2] - b[0]) * 100}%;height:${(b[3] - b[1]) * 100}%`;
  const src = (i) => `/api/symbols/${sym}/preview.png?height=48&transparent=1&ink=${i}`;
  const s = ink.split;
  const imgs = s == null || ink.left === ink.right
    ? `<img src="${src(ink.left)}" draggable="false">`
    : `<img src="${src(ink.left)}" draggable="false" style="clip-path:inset(0 ${(1 - s) * 100}% 0 0)">`
      + `<img src="${src(ink.right)}" draggable="false" style="clip-path:inset(0 0 0 ${s * 100}%)">`;
  // gedrehte Karte: das Symbol dreht mit (Box ist dann hochkant)
  const rot = ((+card.rotation || 0) % 360 + 360) % 360;
  const bw = (sb[2] - sb[0]) * pw, bh = (sb[3] - sb[1]) * ph;
  const turned = rot === 90 || rot === 270;
  const iw = turned ? bh : bw, ih = turned ? bw : bh;
  const inner = `<div class="sym-in" style="width:${iw}px;height:${ih}px;left:${(bw - iw) / 2}px;top:${(bh - ih) / 2}px${rot ? `;transform:rotate(${rot}deg)` : ''}">${imgs}</div>`;
  const badge = place.badge ? `<div class="sym-badge" style="${pct(place.badge)}"></div>` : '';
  return `${badge}<div class="sym-ov" style="${pct(sb)}">${inner}</div>`;
}

function renderPages() {
  const k = pxPerMm();
  const g = S.geo;
  const lay = S.project.layout;
  const sym = projectSymbol();
  const W = g.page_w * k, H = g.page_h * k;
  const html = S.project.pages.map((page, pi) => {
    const filled = page.filter(shownId).length;
    let inner = '';
    g.slots.forEach((slot, si) => {
      const id = shownId(page[si]);
      const card = id ? S.cardMap[id] : null;
      if (card) {
        const v = visRect(slot, card);
        const ov = symOverlayHTML(card, sym, v.iw * k, v.ih * k);
        inner += `<div class="slot-img" style="left:${v.x * k}px;top:${v.y * k}px;width:${v.w * k}px;height:${v.h * k}px;border-radius:${v.rad * k}px">
          <div class="slot-pic" style="left:${v.ix * k}px;top:${v.iy * k}px;width:${v.iw * k}px;height:${v.ih * k}px${v.rot ? ';transform:rotate(-90deg)' : ''}"><img src="${card.thumb}" draggable="false">${ov}</div></div>`;
      }
      const sel = S.sel && S.sel.p === pi && S.sel.s === si ? 'sel' : '';
      const low = card && card.dpi < 300 ? `<span class="lowdpi" title="Effektive Auflösung">${card.dpi} DPI</span>` : '';
      // Rückseiten-Ansicht: Karte mit Standard-Rückseite bleibt leer, nur der Name der Vorderseite steht da
      const front = isBack() && !id && page[si] ? S.cardMap[frontId(page[si])] : null;
      const free = front ? `${si + 1}<small>${esc(front.name)}</small>` : si + 1;
      inner += `<div class="slot-hit ${card ? '' : 'empty'} ${front ? 'no-back' : ''} ${sel}" data-p="${pi}" data-s="${si}" draggable="${card ? 'true' : 'false'}"
        style="left:${slot.x * k}px;top:${slot.y * k}px;width:${slot.w * k}px;height:${slot.h * k}px">
        ${card ? `<div class="lbl">${si + 1} · ${esc(card.name)}</div>${low}` : (id ? '<small>fehlt</small>' : free)}</div>`;
    });
    // Schnittmarken (wie im PDF) – die Vorschau zeigt nur Linien, die auch gedruckt werden
    if (lay.cut_marks && !lay.hide_cut_marks && !isBack()) {
      const off = g.outer_bleed + lay.cut_mark_gap, len = lay.cut_mark_len;
      const top = g.grid.y - off, bot = g.grid.y + g.grid.h + off, left = g.grid.x - off, right = g.grid.x + g.grid.w + off;
      const lw = Math.max(1, lay.cut_mark_width * k);
      g.cuts_x.forEach((x) => {
        const y0 = len ? Math.max(0, top - len) : 0, y1 = len ? Math.min(g.page_h, bot + len) : g.page_h;
        inner += `<div class="cutmark" style="left:${x * k - lw / 2}px;top:${y0 * k}px;width:${lw}px;height:${(top - y0) * k}px"></div>`;
        inner += `<div class="cutmark" style="left:${x * k - lw / 2}px;top:${bot * k}px;width:${lw}px;height:${(y1 - bot) * k}px"></div>`;
      });
      g.cuts_y.forEach((y) => {
        const x0 = len ? Math.max(0, left - len) : 0, x1 = len ? Math.min(g.page_w, right + len) : g.page_w;
        inner += `<div class="cutmark" style="top:${y * k - lw / 2}px;left:${x0 * k}px;height:${lw}px;width:${(left - x0) * k}px"></div>`;
        inner += `<div class="cutmark" style="top:${y * k - lw / 2}px;left:${right * k}px;height:${lw}px;width:${(x1 - right) * k}px"></div>`;
      });
    }
    return `<div class="page-wrap">
      <div class="page-head"><b>Seite ${pi + 1}</b><span class="muted">${filled}/${page.length}</span>
        <button class="btn" data-page-act="up" data-p="${pi}" title="Nach vorne">↑</button>
        <button class="btn" data-page-act="down" data-p="${pi}" title="Nach hinten">↓</button>
        <button class="btn" data-page-act="dup" data-p="${pi}" title="Seite duplizieren">⧉</button>
        <button class="btn" data-page-act="clear" data-p="${pi}" title="${isBack() ? 'Alle Rückseiten dieser Seite entfernen' : 'Seite leeren'}">⌫</button>
        <button class="btn" data-page-act="del" data-p="${pi}" title="Seite löschen">🗑</button></div>
      <div class="page ${S.sel && S.sel.p === pi ? 'current' : ''}" style="width:${W}px;height:${H}px" data-page="${pi}">${inner}</div></div>`;
  }).join('');
  $('#pages').innerHTML = html + `<div class="page-wrap"><div class="page-head"><b>&nbsp;</b></div>
    <button class="btn" data-action="add-page" style="width:${W}px;height:${H}px;border-style:dashed;font-size:16px;color:var(--muted)">+ Seite hinzufügen</button></div>`;
  applyFind();
}

// Nur die Auswahl-Markierung umsetzen (statt alle Seiten samt Bildern neu aufzubauen)
function updateSelection({ scroll = false } = {}) {
  $$('#pages .slot-hit.sel').forEach((el) => el.classList.remove('sel'));
  $$('#pages .page.current').forEach((el) => el.classList.remove('current'));
  if (S.sel) {
    const el = $(`#pages .slot-hit[data-p="${S.sel.p}"][data-s="${S.sel.s}"]`);
    if (el) {
      el.classList.add('sel');
      el.closest('.page').classList.add('current');
      if (scroll) el.scrollIntoView({ block: scroll === 'center' ? 'center' : 'nearest', inline: 'nearest' });
    }
  }
  renderSlotPanel();
}

// ------------------------------------------------------------------ Strg+F: Karten in den Bögen suchen
const FIND = { q: '', hits: [], idx: -1 };
function cardMatches(card, q) {
  return !!card && (card.name.toLowerCase().includes(q) || (card.original_name || '').toLowerCase().includes(q));
}
function applyFind() {
  const q = FIND.q.trim().toLowerCase();
  FIND.hits = [];
  $$('#pages .slot-hit').forEach((el) => {
    const p = +el.dataset.p, s = +el.dataset.s;
    const slot = S.project.pages[p] && S.project.pages[p][s];
    const hit = !!q && [frontId(slot), backId(slot)].some((id) => cardMatches(S.cardMap[id], q));
    if (hit) FIND.hits.push({ p, s });
    el.classList.toggle('hit', hit);
    el.classList.toggle('miss', !!q && !hit);
    el.classList.remove('hit-cur');
  });
  if (FIND.idx >= FIND.hits.length) FIND.idx = FIND.hits.length - 1;
  const cur = FIND.hits[FIND.idx];
  if (cur) $(`#pages .slot-hit[data-p="${cur.p}"][data-s="${cur.s}"]`).classList.add('hit-cur');
  const cnt = $('#find-count');
  if (cnt) cnt.textContent = q ? (FIND.hits.length ? `${FIND.idx + 1 || 0}/${FIND.hits.length}` : 'keine Treffer') : '';
}
function findStep(dir) {
  if (!FIND.hits.length) return;
  FIND.idx = (FIND.idx + dir + FIND.hits.length) % FIND.hits.length;
  S.sel = { ...FIND.hits[FIND.idx] };
  applyFind();
  updateSelection({ scroll: 'center' });
}
function openFind() {
  const bar = $('#sheet-find');
  bar.hidden = false;
  const inp = $('#find-in');
  inp.focus(); inp.select();
}
function closeFind() {
  $('#sheet-find').hidden = true;
  FIND.q = ''; FIND.idx = -1;
  $('#find-in').value = '';
  applyFind();
}

function renderSummary() {
  const n = flat().filter(Boolean).length;
  const dbl = flat().filter(backId).length;
  const g = S.geo;
  const lay = S.project.layout;
  let warn = g.fits ? '' : '<div class="alert warn wide">Raster + Bleed passt nicht aufs Papier! Im Druckprofil (Reiter <i>Drucker</i>) ein anderes Papier oder einen anderen Abstand wählen.</div>';
  if (g.fits && !g.printable) warn += '<div class="alert warn wide">Karten reichen in den nicht bedruckbaren Rand (oben 3, unten 5, seitlich 3,4 mm). Im Druckprofil ein randloses Papier oder einen anderen Abstand wählen.</div>';
  const paperTxt = `${esc(S.info.paper_labels[lay.paper] || lay.paper)}${lay.borderless ? ' · randlos' : ''}${lay.rotate_cards ? ' · quer' : ''}`;
  const pp = activePP();
  $('#project-summary').innerHTML = `
    <div class="k"><b>${n}</b><span>Karten</span></div>
    <div class="k"><b>${S.project.pages.length}</b><span>Seiten</span></div>
    ${dbl || isBack() ? `<div class="k wide"><b>${dbl}</b><span>doppelseitig (eigene Rückseite)</span></div>` : ''}
    <div class="k wide"><span>Papier</span> <b style="font-size:14px">${paperTxt}</b></div>
    <div class="k wide" data-goto-printer title="Druckprofil im Reiter Drucker bearbeiten" style="cursor:pointer"><span>Druckprofil</span> <b style="font-size:14px" title="${esc(pp ? ppSummary(pp) : '')}">${esc(pp ? pp.name : '–')}</b></div>${warn}`;
}

function renderSlotPanel() {
  const box = $('#slot-panel');
  if (!S.sel || !S.project.pages[S.sel.p]) { box.innerHTML = '<div class="muted">Kein Slot gewählt</div>'; return; }
  const slot = S.project.pages[S.sel.p][S.sel.s];
  const back = isBack();
  const id = shownId(slot);
  const card = id ? S.cardMap[id] : null;
  const head = `<div class="muted" style="margin-bottom:6px">Seite ${S.sel.p + 1} · Slot ${S.sel.s + 1}${back ? ' · Rückseite' : ''}</div>`;
  const front = S.cardMap[frontId(slot)], own = S.cardMap[backId(slot)];
  if (!card && back) {
    box.innerHTML = head + (front
      ? `<div class="hint"><b>${esc(front.name)}</b> hat die Standard-Rückseite. Karte links anklicken, um sie als eigene Rückseite zu setzen.</div>`
      : '<div class="hint">Leerer Slot. Karten werden in der Ansicht „Vorderseiten“ eingesetzt.</div>');
    return;
  }
  if (!card) {
    box.innerHTML = head + '<div class="hint">Leerer Slot. Karte links anklicken, um sie hier einzusetzen (danach springt die Auswahl automatisch weiter).</div>';
    return;
  }
  const warns = [...cardWarnings(card), ...cardNotes(card)].map((w) => `<span class="badge ${w.cls}">${esc(w.text)}</span>`).join(' ');
  box.innerHTML = head + `<div class="slotinfo">${thumbHTML(card)}<div class="meta"><b>${esc(card.name)}</b>
      ${card.w}×${card.h}px · ${card.dpi} DPI<br>Padding: ${esc(S.info.bleed_modes[card.bleed_mode] || card.bleed_mode)}<br>${back ? `Vorderseite: ${esc(front ? front.name : 'fehlt')}<br>` : own ? `Rückseite: ${esc(own.name)}<br>` : ''}${warns}</div></div>
    <div class="btn-col" style="margin-top:8px">
      ${back ? '' : '<div class="btn-row"><button class="btn small" data-slot-act="dup">Duplizieren</button><button class="btn small" data-slot-act="fill">Seite füllen</button></div>'}
      <div class="${back ? 'btn-col' : 'btn-row'}"><button class="btn small" data-slot-act="edit">Bild-Einstellungen</button><button class="btn small danger-ghost" data-slot-act="clear">${back ? 'Rückseite entfernen' : 'Leeren'}</button></div>
    </div>`;
}

// ------------------------------------------------------------------ Layout-Formular (Druckprofil: Schnitt & Ausgabe)
// Papier, Raster, Abstand und Bildqualität stehen direkt im Druckprofil; hier die übrigen Layoutwerte.
function layoutFormHTML(l, prefix, hideMarks = false) {
  // dep: Zeile nur zeigen, wenn die Bedingung zutrifft (siehe syncLayoutForm)
  const row = (inner, dep = '') => `<div class="row"${dep ? ` data-dep="${dep}"` : ''}>${inner}</div>`;
  const num = (key, label, step = 0.1, unit = 'mm', note = '', dep = '') => row(`
    <label for="${prefix}-${key}">${label}</label>
    <div class="unit"><input type="number" id="${prefix}-${key}" data-key="${key}" step="${step}" value="${l[key]}"> ${unit}</div>
    ${note ? `<div class="note">${note}</div>` : ''}`, dep);
  const chk = (key, label, dep = '') => row(`<label class="chk full"><input type="checkbox" data-key="${key}" ${l[key] ? 'checked' : ''}> ${label}</label>`, dep);
  const adv = lsGet(`layoutAdv-${prefix}`) === '1';
  return `<div class="form" data-layout-form="${prefix}">
    ${chk('cut_marks', 'Schnittmarken drucken')}
    ${hideMarks ? '<div class="note">Mit dem Abstand „Die Cutter“ werden keine Schnittmarken gedruckt.</div>' : ''}
    ${chk('page_label', 'Projektname/Seitenzahl in den Rand drucken')}
    <details class="adv full" data-adv="${prefix}" ${adv ? 'open' : ''}><summary>Erweitert</summary><div class="form">
      <h4>Karten</h4>
      ${num('card_w', 'Kartenbreite')}
      ${num('card_h', 'Kartenhöhe', 0.1, 'mm', 'Original Magic: 63 × 88 mm')}
      <h4>Bleed &amp; Position</h4>
      ${num('outer_bleed', 'Außen-Bleed', 0.1, 'mm', 'Bild ragt an den Außenkanten so weit über die Schnittlinie.')}
      ${num('synthetic_bleed', 'Künstl. Bleed', 0.1, 'mm', 'Für Bilder ohne Padding (Randpixel werden verlängert).')}
      ${num('offset_x', 'Raster-Versatz X')}
      ${num('offset_y', 'Raster-Versatz Y', 0.1, 'mm', 'Bewusste Verschiebung. Druckerfehler über die Kalibrierung (Reiter Drucker) ausgleichen.')}
      <h4 data-dep="marks">Schnittmarken</h4>
      ${num('cut_mark_len', 'Markenlänge', 0.5, 'mm', '0 = bis zum Blattrand (ideal für Schneidemaschinen)', 'marks')}
      ${num('cut_mark_width', 'Linienstärke', 0.05, 'mm', '', 'marks')}
      ${num('cut_mark_gap', 'Abstand z. Bild', 0.1, 'mm', '', 'marks')}
    </div></details></div>`;
}

// Nur relevante Felder zeigen: Marken-Details nur mit Schnittmarken
function syncLayoutForm(root, hideMarks = false) {
  const form = root && $('[data-layout-form]', root);
  if (!form) return;
  const v = readLayoutForm(form);
  const show = { marks: v.cut_marks && !hideMarks };
  $$('[data-dep]', form).forEach((el) => { el.hidden = !show[el.dataset.dep]; });
}

function readLayoutForm(root) {
  const out = {};
  $$('[data-key]', root).forEach((el) => {
    const k = el.dataset.key;
    if (el.type === 'checkbox') out[k] = el.checked;
    else if (el.type === 'number') out[k] = el.value === '' ? 0 : Number(el.value);
    else out[k] = el.value;
  });
  return out;
}

// ------------------------------------------------------------------ Editor-Events
function slotFromEl(el) {
  const hit = el.closest('.slot-hit');
  return hit ? { p: +hit.dataset.p, s: +hit.dataset.s } : null;
}

function setupEditorEvents() {
  const pages = $('#pages');
  pages.addEventListener('click', (e) => {
    const pa = e.target.closest('[data-page-act]');
    if (pa) return pageAction(pa.dataset.pageAct, +pa.dataset.p);
    const s = slotFromEl(e.target);
    if (s) { S.sel = s; updateSelection(); }
  });
  pages.addEventListener('dblclick', (e) => {
    const s = slotFromEl(e.target);
    if (s) { const id = shownId(S.project.pages[s.p][s.s]); if (id) openCardDetail(id); }
  });
  pages.addEventListener('dragstart', (e) => {
    const s = slotFromEl(e.target);
    if (!s) return;
    e.dataTransfer.setData('text/x-slot', `${s.p}:${s.s}`);
    e.dataTransfer.effectAllowed = 'copyMove';
  });
  pages.addEventListener('dragover', (e) => {
    const types = e.dataTransfer.types;
    if (!types.includes('text/x-slot') && !types.includes('text/x-card')) return;
    const hit = e.target.closest('.slot-hit');
    if (!hit) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = e.altKey || types.includes('text/x-card') ? 'copy' : 'move';
    $$('.slot-hit.over').forEach((x) => x !== hit && x.classList.remove('over'));
    hit.classList.add('over');
  });
  pages.addEventListener('dragleave', (e) => { const hit = e.target.closest('.slot-hit'); if (hit) hit.classList.remove('over'); });
  pages.addEventListener('drop', (e) => {
    const to = slotFromEl(e.target);
    $$('.slot-hit.over').forEach((x) => x.classList.remove('over'));
    if (!to) return;
    const cardId = e.dataTransfer.getData('text/x-card');
    const from = e.dataTransfer.getData('text/x-slot');
    if (!cardId && !from) return;
    e.preventDefault();
    e.stopPropagation();
    if (cardId) {
      S.sel = to;
      if (isBack()) setBack(to.p, to.s, cardId);
      else mutate((pg) => { pg[to.p][to.s] = cardId; });
    } else {
      const [fp, fs] = from.split(':').map(Number);
      if (fp === to.p && fs === to.s) return;
      S.sel = to;
      mutate((pg) => {
        const a = pg[fp][fs];
        if (e.altKey || e.ctrlKey) pg[to.p][to.s] = a;
        else { pg[fp][fs] = pg[to.p][to.s]; pg[to.p][to.s] = a; }
      });
    }
  });

  const side = $('#side-lib');
  side.addEventListener('click', (e) => {
    const add = e.target.closest('[data-add]');
    if (add) { appendCards(Array(e.shiftKey ? 4 : 1).fill(add.dataset.add)); return; }
    const item = e.target.closest('[data-card]');
    if (item) placeInSelected(item.dataset.card);
  });
  side.addEventListener('dblclick', (e) => { const item = e.target.closest('[data-card]'); if (item) openCardDetail(item.dataset.card); });
  side.addEventListener('dragstart', (e) => {
    const item = e.target.closest('[data-card]');
    if (!item) return;
    e.dataTransfer.setData('text/x-card', item.dataset.card);
    e.dataTransfer.effectAllowed = 'copy';
  });
  // Slot auf die Bibliothek ziehen = entfernen
  side.addEventListener('dragover', (e) => {
    if (e.dataTransfer.types.includes('text/x-slot')) { e.preventDefault(); side.classList.add('drop-remove'); }
  });
  side.addEventListener('dragleave', () => side.classList.remove('drop-remove'));
  side.addEventListener('drop', (e) => {
    side.classList.remove('drop-remove');
    const from = e.dataTransfer.getData('text/x-slot');
    if (!from) return;
    e.preventDefault();
    const [fp, fs] = from.split(':').map(Number);
    clearSlot(fp, fs);
  });

  $('#slot-panel').addEventListener('click', (e) => {
    const b = e.target.closest('[data-slot-act]');
    if (!b || !S.sel) return;
    const { p, s } = S.sel;
    const id = S.project.pages[p][s];
    if (b.dataset.slotAct === 'clear') clearSlot(p, s);
    if (b.dataset.slotAct === 'dup') duplicateSlot(p, s);
    if (b.dataset.slotAct === 'fill') mutate((pg) => { pg[p] = pg[p].map(() => id); });
    if (b.dataset.slotAct === 'edit') openCardDetail(shownId(id));
  });

  $('#symbol-panel').addEventListener('click', (e) => { const b = e.target.closest('[data-symbol]'); if (b) setProjectSymbol(b.dataset.symbol); });
  $('#side-switch').addEventListener('click', (e) => { const b = e.target.closest('[data-side]'); if (b) setSide(b.dataset.side); });
  $('#back-shift-in').addEventListener('input', showShiftArrow);
  $('#back-shift-in').addEventListener('change', saveBackShift);
  $('#project-select').addEventListener('change', async (e) => { await flushSave(); openProject(e.target.value); });
  $('#lib-search').addEventListener('input', (e) => { S.filter = e.target.value; $('#lib-search2').value = S.filter; renderSideLib(); });
  const findIn = $('#find-in');
  findIn.addEventListener('input', () => { FIND.q = findIn.value; FIND.idx = -1; applyFind(); if (FIND.hits.length) findStep(1); });
  findIn.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); findStep(e.shiftKey ? -1 : 1); }
    if (e.key === 'Escape') { e.preventDefault(); closeFind(); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); findIn.select(); }
  });
  $('#sheet-find').addEventListener('click', (e) => {
    const b = e.target.closest('[data-find]');
    if (!b) return;
    if (b.dataset.find === 'close') closeFind(); else findStep(Number(b.dataset.find));
  });
  $('#zoom').addEventListener('input', (e) => { S.zoom = +e.target.value; lsSet('zoom', S.zoom); renderPages(); });

  let printOpening = false;
  document.addEventListener('keydown', async (e) => {
    // Strg+P: Druckdialog der App statt des Browsers (in jedem Reiter, auch aus Eingabefeldern)
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'p') return;
    e.preventDefault();
    if (e.repeat || printOpening || !S.project || $('.modal-bg')) return;
    document.activeElement.blur();   // angefangene Eingabe (z.B. Versatz) noch übernehmen
    printOpening = true;
    // openPrintDialog endet, sobald der Dialog offen ist
    try { await guard(() => openPrintDialog()); } finally { printOpening = false; }
  });

  document.addEventListener('keydown', (e) => {
    const ctrl = e.ctrlKey || e.metaKey;
    // Strg+F: im Editor die Bögen durchsuchen, in der Bibliothek das Suchfeld
    if (ctrl && e.key.toLowerCase() === 'f' && !$('.modal-bg')) {
      if (S.view === 'editor') { e.preventDefault(); return openFind(); }
      if (S.view === 'library') { e.preventDefault(); $('#lib-search2').focus(); $('#lib-search2').select(); return; }
    }
    if (S.view !== 'editor' || $('.modal-bg')) return;
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    if (ctrl && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); return undo(); }
    if ((ctrl && e.key.toLowerCase() === 'y') || (ctrl && e.shiftKey && e.key.toLowerCase() === 'z')) { e.preventDefault(); return redo(); }
    if (!S.sel) return;
    const per = S.geo.slots.length, cols = S.geo.cols;
    let idx = S.sel.p * per + S.sel.s;
    const total = S.project.pages.length * per;
    const move = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
    if (move) {
      e.preventDefault();
      idx = Math.min(total - 1, Math.max(0, idx + move));
      S.sel = { p: Math.floor(idx / per), s: idx % per };
      updateSelection({ scroll: true });
      return;
    }
    const { p, s } = S.sel;
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); clearSlot(p, s); }
    if (ctrl && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicateSlot(p, s); }
    if (ctrl && e.key.toLowerCase() === 'c') { S.clipboard = isBack() ? backId(S.project.pages[p][s]) : S.project.pages[p][s]; if (S.clipboard) toast('Karte kopiert'); }
    if (ctrl && e.key.toLowerCase() === 'v' && S.clipboard) { e.preventDefault(); placeInSelected(S.clipboard); }
  });
}

function pageAction(act, pi) {
  const per = S.geo.slots.length;
  if (act === 'up' && pi > 0) mutate((pg) => { [pg[pi - 1], pg[pi]] = [pg[pi], pg[pi - 1]]; });
  if (act === 'down' && pi < S.project.pages.length - 1) mutate((pg) => { [pg[pi + 1], pg[pi]] = [pg[pi], pg[pi + 1]]; });
  if (act === 'dup') mutate((pg) => { pg.splice(pi + 1, 0, [...pg[pi]]); });
  if (act === 'clear') mutate((pg) => { pg[pi] = isBack() ? pg[pi].map(frontId) : Array(per).fill(null); });
  if (act === 'del') {
    mutate((pg) => { pg.splice(pi, 1); });
    if (S.sel && S.sel.p >= S.project.pages.length) S.sel = { p: S.project.pages.length - 1, s: 0 };
    toast('Seite gelöscht – Strg+Z macht es rückgängig');
  }
}

// ------------------------------------------------------------------ Bibliothek-Ansicht
function renderLibrary() {
  const list = filteredCards();
  const counts = S.project ? usageCounts() : {};
  $('#lib-selcount').textContent = S.libSel.size ? `${S.libSel.size} ausgewählt` : `${S.cards.length} Karten`;
  const grid = $('#lib-grid');
  if (!S.cards.length) {
    grid.innerHTML = `<div class="empty-state"><h2>Noch keine Karten</h2><p>Ziehe MPC-Fill-Bilder (oder einen ganzen Ordner / eine ZIP) einfach ins Fenster.</p>
      <button class="btn primary" data-action="open-upload">Bilder hochladen</button></div>`;
    return;
  }
  grid.innerHTML = list.map((c) => {
    const badges = [
      `<span class="badge">${c.bleed_mode === 'none' ? 'ohne Padding' : c.bleed_mode === 'custom' ? `Padding ${fmt(c.bleed_mm)} mm` : c.bleed_mode === 'auto' ? 'Padding auto' : c.bleed_mode === 'eighth' ? 'Padding 1/8"' : 'MPC-Padding'}</span>`,
      `<span class="badge ${c.dpi < 250 ? 'bad' : c.dpi < 300 ? 'warn' : 'ok'}">${c.dpi} DPI</span>`,
      c.rotation ? `<span class="badge">↻ ${c.rotation}°</span>` : '',
      counts[c.id] ? `<span class="badge">${counts[c.id]}× im Projekt</span>` : '',
      ...[...cardWarnings(c).filter((w) => !w.text.includes('DPI')), ...cardNotes(c)].map((w) => `<span class="badge ${w.cls}">${esc(w.text)}</span>`),
    ].join('');
    return `<div class="lib-card ${S.libSel.has(c.id) ? 'sel' : ''}" data-id="${c.id}">
      <span class="check"></span>${thumbHTML(c)}
      <div class="title" title="${esc(c.original_name)}">${esc(c.name)}</div><div class="sub">${badges}</div></div>`;
  }).join('') || '<div class="empty-state">Keine Treffer</div>';
}

function setupLibraryEvents() {
  let lastClicked = null;
  $('#lib-grid').addEventListener('click', (e) => {
    const cardEl = e.target.closest('.lib-card');
    if (!cardEl) return;
    const id = cardEl.dataset.id;
    if (e.target.closest('.check') || e.ctrlKey || e.metaKey) {
      S.libSel.has(id) ? S.libSel.delete(id) : S.libSel.add(id);
    } else if (e.shiftKey && lastClicked) {
      const ids = filteredCards().map((c) => c.id);
      const [a, b] = [ids.indexOf(lastClicked), ids.indexOf(id)].sort((x, y) => x - y);
      ids.slice(a, b + 1).forEach((x) => S.libSel.add(x));
    } else {
      return openCardDetail(id);
    }
    lastClicked = id;
    renderLibrary();
  });
  $('#lib-search2').addEventListener('input', (e) => { S.filter = e.target.value; $('#lib-search').value = S.filter; renderLibrary(); });
  $('#bulk-bleed').innerHTML = Object.entries(S.info.bleed_modes).filter(([k]) => k !== 'custom').map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
  $('#bulk-wm').innerHTML = Object.entries(S.info.watermark_modes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
}

async function bulkUpdate(patchFn) {
  const ids = [...S.libSel];
  if (!ids.length) return toast('Bitte zuerst Karten auswählen (Häkchen oder Strg+Klick)');
  // gleiche Änderungen bündeln -> ein Request, Server verarbeitet parallel
  const groups = {};
  ids.forEach((id) => { const k = JSON.stringify(patchFn(S.cardMap[id])); (groups[k] = groups[k] || []).push(id); });
  toast(`${ids.length} Karte(n) werden aktualisiert…`);
  for (const [k, gids] of Object.entries(groups)) await api('POST', '/api/cards/bulk', { ids: gids, patch: JSON.parse(k) });
  await loadCards();
  renderLibrary();
  toast(`${ids.length} Karte(n) aktualisiert`, 'ok');
}

// ------------------------------------------------------------------ Karten-Detail
function openCardDetail(id) {
  const c = S.cardMap[id];
  if (!c) return;
  const modes = Object.entries(S.info.bleed_modes).map(([k, v]) => `<option value="${k}" ${k === c.bleed_mode ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const body = `<div class="detail">
    <div class="preview" id="cd-prev"><img src="${c.thumb}"><div class="cut" id="cd-cut"></div></div>
    <div class="form" id="cd-form">
      <label>Name</label><input type="text" id="cd-name" value="${esc(c.name)}" autofocus>
      <label>Padding</label><select id="cd-mode">${modes}</select>
      <div class="row" id="cd-mm-row"><label>Eigene Breite</label><div class="unit"><input type="number" id="cd-mm" step="0.05" value="${c.bleed_mm ?? 3}"> mm pro Seite</div></div>
      <label>Drehung</label><select id="cd-rot">${[0, 90, 180, 270].map((r) => `<option value="${r}" ${r === c.rotation ? 'selected' : ''}>${r}°</option>`).join('')}</select>
      <label class="chk full"><input type="checkbox" id="cd-corners" ${c.fill_corners ? 'checked' : ''}> Transparente (runde) Ecken mit Randfarbe füllen</label>
      <div class="row" id="cd-fill-row"><label>Künstl. Bleed</label><select id="cd-fill"><option value="edge" ${c.bleed_fill !== 'mirror' ? 'selected' : ''}>Randpixel verlängern</option><option value="mirror" ${c.bleed_fill === 'mirror' ? 'selected' : ''}>Spiegeln</option></select>
      <div class="note">Bild ohne Padding: so wird der Rand nach außen ergänzt.</div></div>
      <label>Wasserzeichen</label><select id="cd-wm">${Object.entries(S.info.watermark_modes).map(([k, v]) => `<option value="${k}" ${k === (c.watermark || 'auto') ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
      <div class="note">Schrift/Logos im schwarzen Rand unten rechts (z.B. „mpcautofill.com“, „Playtest Card – Not For Sale“).
        ${c.watermark_box ? '<b>Erkannt und geschwärzt</b> (rot markiert).' : (c.watermark === 'off' ? 'Aus.' : 'Nichts erkannt.')}
        ${symPlace(c) ? ' Symbol eingesetzt (grün markiert).' : ''}</div>
      <div class="full muted" style="font-size:12px;line-height:1.6">
        ${c.w} × ${c.h} px · effektiv <b>${c.dpi} DPI</b> · Die gestrichelte Linie zeigt die spätere Schnittkante.</div>
      <details class="adv full"><summary>Details</summary><div class="muted" style="font-size:12px;line-height:1.6">
        Datei: ${esc(c.original_name)}<br>
        Seitenverhältnis spricht für: <b>${c.suggested_mode === 'none' ? 'ohne Padding' : 'mit Padding (MPC)'}</b><br>
        Erkannte Konvention: <b>${esc(c.detected_convention || '–')}</b> · ${c.detected_dpi || '?'} DPI (Achsen-Abweichung ${fmt(c.detected_mismatch_pct ?? 0, 3)} %)</div></details>
    </div></div>`;
  modal({
    title: 'Bild-Einstellungen', body, wide: true,
    onOpen: (bg) => {
      const cut = $('#cd-cut', bg);
      const fx = c.fx || 0, fy = c.fy || 0;
      cut.style.left = `${fx * 100}%`; cut.style.right = `${fx * 100}%`;
      cut.style.top = `${fy * 100}%`; cut.style.bottom = `${fy * 100}%`;
      // je Fund eine Markierung (Zusatz links, Wasserzeichen rechts) – nicht die bleibenden Sammlerinfos dazwischen
      for (const [x0, y0, x1, y1] of c.watermark_parts || (c.watermark_box ? [c.watermark_box] : [])) {
        const m = document.createElement('div');
        m.className = 'wm-box';
        Object.assign(m.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
        $('#cd-prev', bg).appendChild(m);
      }
      if (symPlace(c)) {
        const [x0, y0, x1, y1] = symPlace(c).box;
        const m = document.createElement('div');
        m.className = 'wm-box sym-box';
        Object.assign(m.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
        $('#cd-prev', bg).appendChild(m);
      }
      // nur relevante Felder: eigene Breite nur bei "Eigene Breite", künstl. Bleed nur ohne Padding
      const toggleMm = () => {
        const mode = $('#cd-mode', bg).value;
        $('#cd-mm-row', bg).hidden = mode !== 'custom';
        $('#cd-fill-row', bg).hidden = !(mode === 'none' || c.synthetic_bleed);
      };
      $('#cd-mode', bg).addEventListener('change', toggleMm); toggleMm();
    },
    buttons: [
      { label: 'Löschen', cls: 'danger-ghost', onClick: async () => { if (await deleteCards([id])) return true; return false; } },
      { label: 'Original öffnen', onClick: () => { window.open(`/api/cards/${id}/original`, '_blank'); return false; } },
      { label: 'Abbrechen' },
      {
        label: 'Speichern', cls: 'primary', onClick: async (bg) => {
          const patch = {
            name: $('#cd-name', bg).value.trim() || c.name, bleed_mode: $('#cd-mode', bg).value, bleed_mm: Number($('#cd-mm', bg).value),
            rotation: Number($('#cd-rot', bg).value), fill_corners: $('#cd-corners', bg).checked, bleed_fill: $('#cd-fill', bg).value,
            watermark: $('#cd-wm', bg).value,
          };
          const r = await guard(() => api('PATCH', `/api/cards/${id}`, patch));
          if (!r) return false;
          await loadCards(); refreshView();
          toast('Gespeichert', 'ok');
          return true;
        },
      },
    ],
  });
}

async function deleteCards(ids) {
  const used = ids.filter((id) => usageCounts()[id]).length;
  const ok = await confirmBox('Karten löschen', `${ids.length} Karte(n) endgültig löschen?${used ? ' Sie werden auch aus allen Projekten entfernt.' : ''}`, 'Löschen', true);
  if (!ok) return false;
  const r = await guard(() => api('POST', '/api/cards/delete', { ids }));
  if (!r) return false;
  ids.forEach((id) => S.libSel.delete(id));
  await loadCards();
  if (S.project) await openProject(S.project.id, true);
  refreshView();
  toast(`${ids.length} Karte(n) gelöscht`, 'ok');
  return true;
}

// ------------------------------------------------------------------ Upload
function bleedRadioHTML(selected) {
  const hints = { mpc: 'Standard für MPC-Fill', eighth: 'manche Vorlagen', auto: 'pro Bild erkannt', custom: '', none: 'z.B. Scryfall-Bilder' };
  return `<div class="radio-list">${Object.entries(S.info.bleed_modes).map(([k, v]) => `
    <label><input type="radio" name="bleed" value="${k}" ${k === selected ? 'checked' : ''}> ${esc(v)}
    ${k === 'custom' ? '<input type="number" id="up-mm" step="0.05" style="width:80px" value="3"> mm' : ''}<small>${hints[k]}</small></label>`).join('')}</div>`;
}

// Dateien nach Art sortieren: Bilder/ZIP (Upload), MPC-Fill-XML (Import), Rest (ignoriert)
const UPLOAD_RE = /\.(png|jpe?g|webp|bmp|tiff?|gif|zip)$/i;
const XML_RE = /\.xml$/i;
function splitFiles(list) {
  const out = { images: [], xml: [], other: [] };
  [...(list || [])].forEach((f) => {
    if (UPLOAD_RE.test(f.name)) out.images.push(f);
    else if (XML_RE.test(f.name)) out.xml.push(f);
    else out.other.push(f);
  });
  return out;
}

// Offener Dialog, der gezogene Dateien annimmt (Upload / MPC-Import); sonst null
let dropHandler = null;

function handleDroppedFiles(files) {
  const { images, xml, other } = splitFiles(files);
  if (other.length) {
    const names = other.slice(0, 3).map((f) => f.name).join(', ');
    toast(`${other.length} Datei(en) ignoriert – nur Bilder, ZIP oder MPC-Fill-XML: ${names}${other.length > 3 ? ' …' : ''}`, 'bad', 7000);
  }
  if (dropHandler) return dropHandler(images, xml);
  if (S.busy) return toast('Bitte warten, bis der laufende Import fertig ist');
  if ($('.modal-bg')) return toast('Bitte zuerst den offenen Dialog schließen');
  if (!images.length && !xml.length) {
    if (!other.length) toast('Keine Dateien erkannt – bitte Dateien (nicht Links oder Bilder aus dem Browser) ziehen', 'bad', 7000);
    return;
  }
  if (xml.length) runMpcImport(xml[0], images);   // MPC-Fill: ein gesperrter Ablauf bis zum fertigen Projekt
  else openUpload(images);
}

function openUpload(preFiles = null) {
  const d = S.settings.upload_defaults;
  const files = [];
  const body = `
    <div class="dropzone" id="up-drop"><b>Dateien hierher ziehen</b> oder klicken<br><small>PNG, JPG, WEBP … oder ZIP-Archiv · auch ganze Ordner · MPC-Fill-XML startet den Import</small></div>
    <div style="display:flex;gap:8px;margin-top:8px">
      <button class="btn small" id="up-pick">Dateien wählen</button><button class="btn small" id="up-pick-dir">Ordner wählen</button>
      <span id="up-count" class="muted" style="margin-left:auto"></span></div>
    <input type="file" id="up-files" multiple accept="image/*,.zip,.xml" hidden>
    <input type="file" id="up-dir" webkitdirectory multiple hidden>
    <h4 style="margin:16px 0 4px">Haben die Bilder ein Padding (Bleed)?</h4>
    ${bleedRadioHTML(d.bleed_mode)}
    <div class="form" style="margin-top:12px">
      <label class="chk full"><input type="checkbox" id="up-wm" ${d.watermark !== 'off' ? 'checked' : ''}> Wasserzeichen im schwarzen Rand automatisch schwärzen</label>
      <label class="chk full" id="up-place-row"><input type="checkbox" id="up-place" ${S.project ? 'checked' : ''}> Direkt ins Projekt „${esc(S.project ? S.project.name : '')}“ einfügen</label>
      <div class="row" id="up-qty-row"><label>Anzahl je Karte</label><input type="number" id="up-qty" min="1" max="99" value="1"></div>
      <details class="adv full"><summary>Erweitert</summary><div class="form">
        <label class="chk full"><input type="checkbox" id="up-corners" ${d.fill_corners ? 'checked' : ''}> Runde/transparente Ecken mit Randfarbe füllen</label>
        <label class="chk full"><input type="checkbox" id="up-rotate" ${d.auto_rotate ? 'checked' : ''}> Querformat-Bilder automatisch hochkant drehen</label>
      </div></details>
    </div>
    <div class="progress" hidden id="up-prog"><div></div></div>`;
  modal({
    title: 'Karten hochladen', body,
    onOpen: (bg, close) => {
      const sync = () => {
        $('#up-count', bg).textContent = files.length ? `${files.length} Datei(en) bereit` : '';
        $('#up-qty-row', bg).hidden = !$('#up-place', bg).checked;
      };
      const add = (list) => {
        const { images, xml, other } = splitFiles(list);
        const known = new Set(files.map((f) => `${f.name}|${f.size}`));
        images.forEach((f) => { if (!known.has(`${f.name}|${f.size}`)) files.push(f); });
        if (other.length) toast(`${other.length} Datei(en) ignoriert (kein Bild/ZIP/XML)`, 'bad');
        if (xml.length) {   // MPC-Fill-XML: dieser Dialog weicht dem gesperrten Import (mit den Bildern hier)
          const imgs = [...files];
          close(null);
          setTimeout(() => runMpcImport(xml[0], imgs), 0);
          return;
        }
        sync();
      };
      add(preFiles || []);
      dropHandler = (images, xml) => add([...images, ...xml]);
      const drop = $('#up-drop', bg);
      drop.onclick = () => $('#up-files', bg).click();
      $('#up-pick', bg).onclick = () => $('#up-files', bg).click();
      $('#up-pick-dir', bg).onclick = () => $('#up-dir', bg).click();
      $('#up-files', bg).onchange = (e) => { add(e.target.files); e.target.value = ''; };
      $('#up-dir', bg).onchange = (e) => { add(e.target.files); e.target.value = ''; };
      $('#up-place', bg).onchange = sync;
      const mmIn = $('#up-mm', bg);
      if (mmIn) mmIn.addEventListener('focus', () => { $('input[name=bleed][value=custom]', bg).checked = true; });
      // Hervorhebung; das Ablegen selbst erledigt der globale Drop-Handler (überall im Dialog)
      drop.addEventListener('dragover', () => drop.classList.add('over'));
      drop.addEventListener('dragleave', () => drop.classList.remove('over'));
      drop.addEventListener('drop', () => drop.classList.remove('over'));
    },
    buttons: [
      { label: 'Abbrechen' },
      {
        label: 'Hochladen', cls: 'primary', onClick: async (bg) => {
          if (!files.length) { toast('Keine Dateien ausgewählt'); return false; }
          const place = $('#up-place', bg).checked && S.project;
          const opts = {
            bleed_mode: $('input[name=bleed]:checked', bg).value,
            bleed_mm: customMm(bg),
            fill_corners: $('#up-corners', bg).checked,
            auto_rotate: $('#up-rotate', bg).checked,
            watermark: $('#up-wm', bg).checked ? 'auto' : 'off',
            project_id: place ? S.project.id : '',
            quantity: $('#up-qty', bg).value || 1,
          };
          await uploadFiles(files, opts, $('#up-prog', bg));
          return true;
        },
      },
    ],
  }).then(() => { dropHandler = null; });
  function customMm(bg) { const el = $('#up-mm', bg); return el ? el.value : 3; }
}

async function filesFromDrop(dt) {
  // Alles synchron einsammeln: nach dem ersten await ist dataTransfer im Browser leer
  const fallback = [...(dt.files || [])];
  const entries = [...(dt.items || [])].filter((i) => i.kind === 'file')
    .map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
  const sortByName = (l) => l.sort((a, b) => a.name.localeCompare(b.name, 'de', { numeric: true }));
  if (!entries.length || entries.some((e) => !e)) return sortByName(fallback);
  const out = [];
  const walk = async (entry) => {
    try {
      if (entry.isFile) out.push(await new Promise((res, rej) => entry.file(res, rej)));
      else if (entry.isDirectory) {
        const reader = entry.createReader();
        let batch;
        do {
          batch = await new Promise((res, rej) => reader.readEntries(res, rej));
          for (const e of batch) await walk(e);
        } while (batch.length);
      }
    } catch (err) {
      console.warn('Datei konnte nicht gelesen werden:', entry.fullPath, err);
    }
  };
  for (const e of entries) await walk(e);
  return sortByName(out.length ? out : fallback);
}

// Formular-Upload mit Fortschritt der Übertragung (fetch kann das nicht). Abbruch (signal) stoppt
// nur eine laufende Übertragung – ist alles beim Server, speichert er es ohnehin: dann abwarten.
function apiUpload(url, fd, onProgress, signal) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let sent = false;
    xhr.open('POST', url);
    xhr.responseType = 'text';
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.upload.onload = () => { sent = true; if (onProgress) onProgress(1); };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* keine JSON-Antwort */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data);
      let msg = data && data.detail ? data.detail : `${xhr.status} ${xhr.statusText}`;
      if (Array.isArray(msg)) msg = msg.map((m) => m.msg).join(', ');
      reject(new Error(msg));
    };
    xhr.onerror = () => reject(new Error('Verbindung zum Server unterbrochen'));
    xhr.onabort = () => reject(new DOMException('Abgebrochen', 'AbortError'));
    if (signal) {
      if (signal.aborted) { reject(new DOMException('Abgebrochen', 'AbortError')); return; }
      signal.addEventListener('abort', () => { if (!sent) xhr.abort(); }, { once: true });
    }
    xhr.send(fd);
  });
}

// Bilder in Paketen hochladen. onProgress(Anteil 0..1, serverBusy): serverBusy = Paket übertragen,
// der Server bereitet es noch auf. Bei Abbruch (signal) bleiben fertige Pakete gespeichert.
async function uploadChunks(files, opts, { onProgress, signal } = {}) {
  const chunks = [];
  let cur = [], size = 0;
  for (const f of files) {
    if (cur.length && (cur.length >= 6 || size + f.size > 40e6)) { chunks.push(cur); cur = []; size = 0; }
    cur.push(f); size += f.size;
  }
  if (cur.length) chunks.push(cur);
  const total = files.reduce((a, f) => a + f.size, 0) || 1;
  const res = { added: 0, existing: 0, updated: 0, placed: 0, errors: [], aborted: false };
  let sent = 0;
  for (const chunk of chunks) {
    if (signal && signal.aborted) { res.aborted = true; break; }
    const bytes = chunk.reduce((a, f) => a + f.size, 0);
    const fd = new FormData();
    chunk.forEach((f) => fd.append('files', f, f.webkitRelativePath || f.name));
    Object.entries(opts).forEach(([k, v]) => fd.append(k, v));
    try {
      const r = await apiUpload('/api/cards/upload', fd, (frac) => {
        if (onProgress) onProgress((sent + frac * bytes) / total, frac >= 1);
      }, signal);
      res.added += r.added.length; res.existing += r.existing.length; res.updated += (r.updated || []).length;
      res.placed += r.placed; res.errors.push(...r.errors);
    } catch (e) {
      if (e.name === 'AbortError') { res.aborted = true; break; }
      res.errors.push(`${chunk.map((f) => f.name).join(', ')}: ${e.message}`);
    }
    sent += bytes;
    if (onProgress) onProgress(sent / total, false);
  }
  return res;
}

async function uploadFiles(files, opts, progEl) {
  await flushSave();
  if (progEl) progEl.hidden = false;
  const r = await uploadChunks(files, opts, {
    onProgress: (frac, busy) => {
      if (!progEl) return;
      $('div', progEl).style.width = `${frac * 100}%`;
      progEl.classList.toggle('indeterminate', busy);
    },
  });
  await loadCards();
  if (S.project) await openProject(S.project.id, true);
  refreshView();
  toast(`${r.added} neu, ${r.existing} bereits vorhanden${r.updated ? ` (davon ${r.updated} mit neuen Padding-Einstellungen)` : ''}${r.placed ? `, ${r.placed} ins Projekt eingefügt` : ''}`, r.errors.length ? '' : 'ok', 6000);
  if (r.errors.length) {
    modal({ title: `${r.errors.length} Fehler beim Hochladen`, body: `<ul class="desc">${r.errors.map((m) => `<li>${esc(m)}</li>`).join('')}</ul>`, buttons: [{ label: 'OK', cls: 'primary' }] });
  }
}

// ------------------------------------------------------------------ MPC-Fill-Import
// XML (gezogen oder gewählt, optional mit Bildern/ZIP) -> alle Vorderseiten laden -> neues Projekt
function openMpcImport() {
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.multiple = true;
  inp.accept = '.xml,text/xml,image/*,.zip';
  inp.onchange = () => {
    const { images, xml } = splitFiles(inp.files);
    if (!xml.length) return toast('Bitte eine MPC-Fill-XML-Datei wählen (Bilder/ZIP optional dazu)', 'bad');
    return runMpcImport(xml[0], images);
  };
  inp.click();
}

// Fortschritt eines Server-Vorgangs abfragen, bis er fertig ist
async function pollJob(jid, onUpdate) {
  for (;;) {
    let j = null;
    try {
      j = await api('GET', `/api/jobs/${jid}`);
    } catch (e) {
      if (/Unbekannter Vorgang/.test(e.message)) throw new Error('Der Server hat den Import verloren (Neustart?)');
      console.warn('Fortschritt nicht abrufbar', e);
    }
    if (j) {
      onUpdate(j);
      if (j.state !== 'running') return j;
    }
    await new Promise((r) => setTimeout(r, 500));
  }
}

// Ein durchgehend blockierender Ablauf: (Bilder hochladen) -> Vorderseiten laden -> Projekt öffnen
async function runMpcImport(xmlFile, images = []) {
  if (S.busy) { toast('Es läuft bereits ein Import'); return; }
  S.busy = true;
  const leave = (e) => { e.preventDefault(); e.returnValue = ''; };
  window.addEventListener('beforeunload', leave);
  const name = xmlFile.name.replace(/\.xml$/i, '').trim() || 'MPC-Fill-Bestellung';
  const ctrl = new AbortController();
  let cancelled = false, jobId = null, closeBusy = null, uploaded = null, job = null, error = null;
  const body = `
    <p class="busy-file">Bestellung <b>${esc(xmlFile.name)}</b> → neues Projekt <b>„${esc(name)}“</b></p>
    <div class="busy-phase" id="mi-phase">Wird gestartet …</div>
    <div class="progress busy-prog indeterminate" id="mi-prog"><div style="width:100%"></div></div>
    <div class="busy-count" id="mi-count">&nbsp;</div>
    <div class="busy-current muted" id="mi-cur">&nbsp;</div>
    <div class="busy-stats" id="mi-stats" hidden>
      <span>Geladen: <b id="mi-dl">0</b></span><span>Aus der Bibliothek: <b id="mi-re">0</b></span><span>Fehlgeschlagen: <b id="mi-fail">0</b></span>
    </div>
    <p class="hint">Geladen werden alle Vorderseiten und die eigenen Rückseiten doppelseitiger Karten (nicht die Standard-Rückseite),
      immer im MPC-Fill-Format (Padding MPC). Doppelseitige Karten kommen auf die ersten Seiten. Fehlende Bilder kommen von Google Drive. Die Oberfläche bleibt bis zum Ende gesperrt. Abbrechen ist jederzeit möglich –
      bereits geladene Bilder bleiben in der Bibliothek gespeichert.</p>`;
  const closed = modal({
    title: 'MPC-Fill-Bestellung wird importiert', body, blocking: true,
    buttons: [{
      label: 'Abbrechen', cls: 'danger-ghost', onClick: async () => {
        if (cancelled) return false;
        if (!confirm('Import abbrechen?\n\nBereits geladene Bilder bleiben in der Bibliothek gespeichert, es wird kein Projekt angelegt.')) return false;
        cancelled = true;
        ctrl.abort();
        if (jobId) await api('POST', `/api/jobs/${jobId}/cancel`).catch(() => {});
        setText('#mi-phase', 'Wird abgebrochen …');
        setText('#mi-cur', jobId ? 'Laufende Downloads werden noch fertig geladen und gespeichert'
          : 'Bereits übertragene Bilder werden noch gespeichert');
        return false;   // schließt erst, wenn der Vorgang wirklich beendet ist
      },
    }],
    onOpen: (bg, close) => { closeBusy = close; },
  });
  function setText(sel, txt) { const el = $(sel); if (el) el.textContent = txt; }
  function bar(pct, busy = false) {
    const el = $('#mi-prog');
    if (!el) return;
    el.classList.toggle('indeterminate', busy);
    $('div', el).style.width = `${busy ? 100 : pct}%`;
  }
  const showJob = (j) => {
    bar(j.steps_total ? (j.steps_done / j.steps_total) * 100 : 0, j.phase === 'start' || j.phase === 'project');
    setText('#mi-count', `${j.done} / ${j.total} Bilder`);
    if (!j.cancel) setText('#mi-cur', j.current || ' ');
    if ($('#mi-stats')) $('#mi-stats').hidden = false;
    setText('#mi-dl', j.downloaded || 0);
    setText('#mi-re', j.reused || 0);
    setText('#mi-fail', (j.failed || []).length);
    if (j.phase === 'project') setText('#mi-phase', 'Projekt wird angelegt …');
  };
  try {
    await flushSave();
    if (images.length && !cancelled) {
      setText('#mi-phase', `Bilder werden hochgeladen (${images.length} Datei${images.length === 1 ? '' : 'en'}) …`);
      const d = S.settings.upload_defaults;
      uploaded = await uploadChunks(images, {
        bleed_mode: 'mpc', bleed_mm: 3, fill_corners: d.fill_corners, auto_rotate: d.auto_rotate,
        watermark: d.watermark || 'auto', project_id: '',
      }, {
        signal: ctrl.signal,
        onProgress: (frac, busy) => {
          if (cancelled) return;
          bar(frac * 100, busy);
          setText('#mi-count', `${Math.round(frac * 100)} % hochgeladen`);
          setText('#mi-cur', busy ? 'Server bereitet die Bilder auf …' : 'Übertragung …');
        },
      });
    }
    if (!cancelled) {
      setText('#mi-phase', 'Kartenbilder werden geladen …');
      bar(0, true);
      setText('#mi-count', ' ');
      setText('#mi-cur', 'Bestellung wird gelesen …');
      const fd = new FormData();
      fd.append('file', xmlFile);
      fd.append('bleed_mode', 'mpc');   // MPC-Fill-Bilder: immer im offiziellen MPC-Format
      const start = await api('POST', '/api/mpcfill/import', fd, true);
      jobId = start.job_id;
      if (cancelled) await api('POST', `/api/jobs/${jobId}/cancel`).catch(() => {});
      job = await pollJob(jobId, showJob);
    }
    const btn = $('.busy-modal footer button');
    if (btn) btn.disabled = true;
    if (job && job.state === 'done') {
      setText('#mi-phase', 'Projekt wird geöffnet …');
      setText('#mi-cur', ' ');
      bar(100, true);
      await loadCards();
      await loadProjects();
      await openProject(job.result.project_id);
      showView('editor');
    } else {
      setText('#mi-phase', 'Bibliothek wird aktualisiert …');
      bar(100, true);
      await loadCards();
      refreshView();
    }
  } catch (e) {
    error = e;
  } finally {
    window.removeEventListener('beforeunload', leave);
    S.busy = false;
    if (closeBusy) closeBusy(null);
    await closed;
  }
  const saved = ((uploaded && uploaded.added) || 0) + ((job && job.downloaded) || 0);
  if (error) {
    toast(`Import fehlgeschlagen: ${error.message}${saved ? ` – ${saved} Bild(er) gespeichert` : ''}`, 'bad', 9000);
  } else if (cancelled || (job && job.state === 'cancelled')) {
    toast(`Abgebrochen – ${saved} Bild(er) gespeichert, kein Projekt angelegt`, '', 7000);
  } else if (job && job.state === 'error') {
    toast(`Import fehlgeschlagen: ${job.error}`, 'bad', 9000);
  } else if (job && job.state === 'done') {
    const r = job.result;
    toast(`${r.placed} Karten in Projekt „${r.project_name}“${r.double_sided ? ` (${r.double_sided} doppelseitig, auf den ersten Seiten)` : ''} – ${r.downloaded} geladen, ${r.reused} aus der Bibliothek`, 'ok', 7000);
  }
  const failed = (job && job.failed) || [];
  const missing = (job && job.result && job.result.missing) || [];
  const upErr = (uploaded && uploaded.errors) || [];
  if (job && job.state === 'done' && (missing.length || upErr.length)) {
    const why = Object.fromEntries(failed.map((f) => [f.name, f.error]));
    modal({
      title: missing.length ? `${missing.length} Bild(er) fehlen im Projekt` : 'Fehler beim Hochladen',
      body: `${missing.length ? `<p>Diese Bilder konnten nicht geladen werden:</p>
        <ul class="desc">${missing.map((m) => `<li><b>${esc(m)}</b>${why[m] ? ` – ${esc(why[m])}` : ''}</li>`).join('')}</ul>` : ''}
        ${upErr.length ? `<p>Beim Hochladen:</p><ul class="desc">${upErr.map((m) => `<li>${esc(m)}</li>`).join('')}</ul>` : ''}
        <p class="hint">Bilder selbst hochladen (Name oder Drive-ID im Dateinamen) und die XML erneut ziehen – vorhandene Bilder werden dann übernommen.</p>`,
      buttons: [{ label: 'OK', cls: 'primary' }],
    });
  }
}

// ------------------------------------------------------------------ PDF & Druck
function paperKey(lay) { return lay.paper + (lay.borderless ? '-randlos' : ''); }

// Zusatz für Meldungen: welche Blätter die Rückseiten betreffen
const sheetsTxt = (sheets) => `Blatt ${sheets.join(', ')}`;
const backSheets = () => S.project.pages.flatMap((pg, i) => (pg.some(backId) ? [i + 1] : []));

async function exportPdf(download) {
  await flushSave();
  await shiftSave;
  const side = S.side;
  const r = await guard(() => api('POST', `/api/projects/${S.project.id}/pdf`, { calibrated: S.settings.print.use_calibration, printer: curPrinter(), side }));
  if (!r) return;
  if (r.missing.length) toast(`${r.missing.length} Bild(er) fehlen`, 'bad');
  if (download) {
    const a = document.createElement('a');
    a.href = `${r.url}?download=1`; a.download = r.file; document.body.appendChild(a); a.click(); a.remove();
  } else window.open(r.url, '_blank');
  toast(`PDF erstellt: ${r.pages} Seite(n), ${r.cards} ${side === 'back' ? `Rückseiten, gespiegelt (${sheetsTxt(r.sheets)})` : 'Karten'}${S.settings.print.use_calibration ? ' (kalibriert)' : ''}`, 'ok');
}

// Wirksame Druckoptionen kurz, z.B. „Papiertyp Glossy · Qualität High“ (Labels wie vom Drucker gemeldet)
function printOptionsSummary(pr) {
  const label = (key, name) => {
    const o = (pr.options || []).find((x) => x.key === key);
    const c = o && o.choices.find((x) => x.value === pr.effective[key]);
    return c ? `${name} ${c.label}` : '';
  };
  return [label('MediaType', 'Papiertyp'), label('cupsPrintQuality', 'Qualität'), pr.monochrome ? 'nur Schwarz' : ''].filter(Boolean).join(' · ');
}

async function openPrintDialog(keep = null) {
  const side = S.side, back = side === 'back';
  const sheets = backSheets();
  if (back && !sheets.length) return toast('Keine Karte in diesem Projekt hat eine eigene Rückseite', 'bad');
  await flushSave();
  await shiftSave;
  await loadCalibration();
  const pr = await guard(() => api('GET', `/api/printer?project_id=${S.project.id}&printer=${curPrinter()}`));
  if (!pr) return;
  S.printer = pr;
  const lay = S.project.layout;
  const pkey = paperKey(lay);
  const curPage = (S.sel ? S.sel.p : 0) + 1;
  const ready = pr.configured && pr.queue_ready;
  let warn = '';
  if (!pr.configured) warn = `<div class="alert bad">${esc(pr.label)} ist nicht konfiguriert. Trage <code>${envVar()}</code> in die <code>.env</code> ein und starte den Container neu. Du kannst das PDF trotzdem erzeugen.</div>`;
  else if (!pr.queue_ready) warn = `<div class="alert bad">Drucker-Queue nicht bereit: ${esc(pr.error || 'wird eingerichtet…')}</div>`;
  // Kalibrierung und Druckoptionen kommen aus dem Druckprofil (Reiter Drucker)
  const pp = activePP();
  const profActive = (pp && pp.calibration) || (S.calib ? S.calib.active : 'default');
  const calProf = S.calib ? S.calib.profiles.find((p) => p.id === profActive) : null;
  if (ready && !pr.effective.PageSize) warn += `<div class="alert bad">Der Drucker meldet keine Seitengröße für ${esc(S.info.paper_labels[lay.paper] || lay.paper)}${lay.borderless ? ' randlos' : ''}. Bitte im Reiter <a href="#" data-goto-printer>Drucker</a> unter „Druckoptionen“ eine Seitengröße wählen.</div>`;
  const pc = pr.paper_check;
  const paperName = esc(S.info.paper_labels[lay.paper] || lay.paper);
  if (pc && pc.known && !pc.match) {
    warn += `<div class="alert bad"><b>Papier passt nicht:</b> Der Drucker meldet als eingelegt <b>${pc.loaded.map((m) => `${esc(m.name)} (${fmt(m.w)} × ${fmt(m.h)} mm)`).join(', ')}</b>, das Layout braucht ${paperName}.
      Beim Einlegen am Drucker-Display Papiergröße passend einstellen (13×18 = „2L/5x7“) – sonst meldet der Drucker „falsches Papierformat“.</div>`;
  } else if (pc && pc.known) {
    warn += `<div class="alert ok">Laut Drucker eingelegt: ${pc.loaded.map((m) => esc(m.name)).join(', ')} ✓</div>`;
  }
  if (profActive === 'default') warn += '<div class="alert info">Das Druckprofil ist unkalibriert. Tipp: im Reiter <i>Drucker</i> unter „Kalibrierung“ ein Profil für dieses Papier anlegen.</div>';
  else if (calProf && calProf.paper && calProf.paper !== pkey) warn += `<div class="alert warn">Das Kalibrierprofil „${esc(calProf.name)}“ wurde für „${esc(paperLabel(calProf.paper))}“ angelegt, gedruckt wird auf ${esc(paperLabel(pkey))}.</div>`;
  if (back) warn = `<div class="alert info"><b>Nur Rückseiten, links ↔ rechts gespiegelt.</b> Die Blätter mit den gedruckten Vorderseiten wie eine Buchseite
      um die lange Kante wenden (oben bleibt oben) und wieder einlegen. Betrifft <b>${sheetsTxt(sheets)}</b>; Blätter ohne eigene Rückseite werden übersprungen.${backShift() ? ` Versatz: <b>${mmTxt(backShift())}</b>.` : ''}</div>${warn}`;
  // Seiten ohne Bild lässt der Server weg, außer das Häkchen ist gesetzt
  const filled = S.project.pages.filter((p) => p.some((s) => S.cardMap[frontId(s)])).length;
  const empty = S.project.pages.length - filled;
  const k = keep || {};
  const pgSel = k.pages ?? '';
  const optTxt = printOptionsSummary(pr);
  const body = `<div class="form"><label>Druckprofil</label><div><select id="pr-pp">${ppOptions()}</select>
      <div class="note">${esc(ppSummary(pp))} · ${esc(S.info.qualities[pp.quality] || pp.quality)} · Kalibrierung: ${esc(calProf ? calProf.name : '–')}${optTxt ? ` · ${esc(optTxt)}` : ''}
        · <a href="#" data-goto-printer title="Druckprofil und Druckoptionen im Reiter Drucker ändern">ändern</a></div></div></div>${warn}
    <div class="form">
      <label>Seiten</label>
      <div class="radio-list" style="margin:0">
        <label><input type="radio" name="pr-pages" value="" ${pgSel === '' ? 'checked' : ''}> ${back ? `Alle mit Rückseiten (${sheets.length})` : `Alle mit Karten (${filled})`}</label>
        <label><input type="radio" name="pr-pages" value="${curPage}" ${pgSel === String(curPage) ? 'checked' : ''}> Aktuelle Seite (${curPage})</label>
        <label><input type="radio" name="pr-pages" value="custom" ${pgSel === 'custom' ? 'checked' : ''}> Auswahl <input type="text" id="pr-custom" placeholder="z.B. 1-3,5" style="width:120px" value="${esc(k.custom || '')}"></label>
        ${!back && empty ? `<label><input type="checkbox" id="pr-empty" ${k.empty ? 'checked' : ''}> Leere Seiten mit ausgeben (${empty})</label>` : ''}
      </div>
      <label>Kopien</label><input type="number" id="pr-copies" min="1" max="99" value="${k.copies || 1}">
    </div>`;
  modal({
    title: `${back ? 'Rückseiten drucken' : 'Drucken'}: ${S.project.name}`, body,
    onOpen: (bg, close) => {
      // Eingabe in "Auswahl" wählt die Option auch aus (statt still "Alle" zu drucken)
      const custom = $('#pr-custom', bg);
      const pickCustom = () => { $('input[name=pr-pages][value=custom]', bg).checked = true; };
      custom.addEventListener('focus', pickCustom);
      custom.addEventListener('input', pickCustom);
      // Druckprofil wechseln: aktivieren und den Dialog (ggf. mit den Optionen des anderen Druckers) neu öffnen
      $('#pr-pp', bg).addEventListener('change', async (e) => {
        const cur = { pages: $('input[name=pr-pages]:checked', bg).value, custom: custom.value, copies: $('#pr-copies', bg).value, empty: !!$('#pr-empty:checked', bg) };
        close(null);
        await activatePP(e.target.value);
        openPrintDialog(cur);
      });
    },
    buttons: [
      { label: 'Abbrechen' },
      { label: 'Nur PDF erzeugen', onClick: async (bg) => { const p = collect(bg); if (!p) return false; const r = await guard(() => api('POST', `/api/projects/${S.project.id}/pdf`, p)); if (r) window.open(r.url, '_blank'); return !!r; } },
      {
        label: '🖨 Drucken', cls: 'primary', onClick: async (bg) => {
          if (!ready) { toast('Drucker nicht bereit', 'bad'); return false; }
          const p = collect(bg);
          if (!p) return false;
          const r = await guard(() => api('POST', `/api/projects/${S.project.id}/print`, p));
          if (!r) return false;
          toast(`Druckauftrag ${r.job} an ${r.printer_label} gesendet (${r.pages} Seite(n), ${r.cards} ${back ? 'Rückseiten' : 'Karten'})`, 'ok', 7000);
          refreshPrinterTab();
          return true;
        },
      },
    ],
  });
  function collect(bg) {
    let pages = $('input[name=pr-pages]:checked', bg).value;
    if (pages === 'custom') {
      pages = $('#pr-custom', bg).value.trim();
      if (!/^\d*(-\d*)?(\s*,\s*\d*(-\d*)?)*$/.test(pages.replace(/\s+/g, '')) || !/\d/.test(pages)) {
        toast('Bitte eine Seitenauswahl wie „1-3,5“ eingeben', 'bad');
        $('#pr-custom', bg).focus();
        return null;
      }
    }
    // Kalibrierung und Druckoptionen legt das Druckprofil fest (Server)
    return { pages, copies: Number($('#pr-copies', bg).value) || 1, calibrated: true, printer: curPrinter(), side, include_empty: !!$('#pr-empty:checked', bg) };
  }
}

// ------------------------------------------------------------------ Drucker-Ansicht
async function renderPrinter() {
  await renderCalibration();  // lädt auch die Kalibrierprofile des Druckers für die Profil-Karte
  renderPPCard();
  const pr = await guard(() => api('GET', `/api/printer?printer=${curPrinter()}`));
  if (!pr) return;
  S.printer = pr;
  updatePrinterTab(pr);
  const a = pr.attributes;
  let alerts = '';
  if (!pr.configured) alerts += `<div class="alert bad">${esc(pr.label)} ist nicht konfiguriert. In der Datei <code>.env</code> neben der <code>docker-compose.yml</code> z.B. <code>${envVar()}=${isFoil() ? '192.168.2.51' : '192.168.1.130'}</code> setzen und <code>docker compose up -d</code> ausführen.</div>`;
  else if (!pr.cups) alerts += '<div class="alert warn">CUPS ist nicht verfügbar (App läuft außerhalb des Containers?). Drucken ist deaktiviert, PDFs funktionieren.</div>';
  if (pr.error) alerts += `<div class="alert bad">${esc(pr.error)}</div>`;
  if (pr.attributes_error) alerts += `<div class="alert warn">${esc(pr.attributes_error)}</div>`;
  if (a && a.state_reasons.length) alerts += `<div class="alert warn">Drucker meldet: ${a.state_reasons.map(esc).join(', ')}${a.state_message ? ` – ${esc(a.state_message)}` : ''}</div>`;
  const stateTxt = { idle: 'Bereit', processing: 'Druckt', stopped: 'Gestoppt', unknown: 'Unbekannt' };
  $('#printer-status').innerHTML = `<h2>Status – ${esc(pr.label)}${modeTag()}</h2>${alerts}
    <div class="kv">
      <div>Modell</div><div>${esc(a ? a.make_and_model : '–')}</div>
      <div>Adresse</div><div><code>${esc(pr.uri || '–')}</code></div>
      <div>Zustand</div><div>${a ? stateTxt[a.state] || a.state : '–'}</div>
      <div>CUPS-Queue</div><div>${pr.queue_ready ? `<span class="badge ok">bereit</span> <code>${esc(pr.queue)}</code>` : pr.setting_up ? 'wird eingerichtet…' : '<span class="badge bad">nicht bereit</span>'}</div>
      <div>Papier eingelegt</div><div>${a && a.media_ready.length ? esc(a.media_ready.join(', ')) : '–'}</div>
      <div>Formate</div><div class="muted" style="font-size:12px">${a ? esc(a.formats.join(', ')) : '–'}</div>
      <div>Raster-Auflösung</div><div>${pr.raster_dpi ? `${pr.raster_dpi} dpi <span class="muted" style="font-size:12px">(so kommt der Druck beim Drucker an; Bilder werden darauf skaliert)</span>` : '–'}${a && a.resolutions.length ? `<div class="muted" style="font-size:12px">Drucker meldet: ${esc(a.resolutions.join(', '))}</div>` : ''}</div>
      ${a && a.firmware ? `<div>Firmware</div><div>${esc(a.firmware)}</div>` : ''}
    </div>
    <div class="btn-row">
      <button class="btn" data-action="printer-refresh">Aktualisieren</button>
      <button class="btn" data-action="printer-setup" ${pr.configured ? '' : 'disabled'}>Queue neu einrichten</button>
    </div>`;
  const markers = a ? a.markers : [];
  $('#printer-ink').innerHTML = `<h2>${pr.kind === 'laser' ? 'Toner' : 'Tinte'}</h2>${markers.length ? markers.map((m) => {
    const lvl = m.level < 0 ? null : m.level;
    const col = (m.color || '#888').split('#').filter(Boolean)[0];
    return `<div class="ink"><span>${esc(m.name)}</span><div class="bar"><div style="width:${lvl ?? 0}%;background:#${esc(col)}"></div></div><span>${lvl == null ? '?' : `${lvl}%`}</span></div>`;
  }).join('') : '<div class="muted">Keine Daten (Drucker nicht erreichbar?)</div>'}
    ${pr.kind === 'inkjet' ? '<div class="hint">Bei MegaTank-Druckern schätzt der Drucker den Füllstand – nachfüllen nach Sichtprüfung.</div>' : ''}`;

  const MAIN_OPTS = ['MediaType', 'cupsPrintQuality', 'InputSlot', 'ColorModel'];
  const mainOpts = pr.options.filter((o) => MAIN_OPTS.includes(o.key));
  const moreOpts = pr.options.filter((o) => !MAIN_OPTS.includes(o.key));
  const optHTML = (o) => `<label>${esc(o.label)}</label><select data-opt="${o.key}"${o.key === 'ColorModel' && pr.monochrome ? ' disabled' : ''}>
        ${o.choices.map((c) => `<option value="${esc(c.value)}" ${pr.effective[o.key] === c.value || (!(o.key in pr.effective) && o.default === c.value) ? 'selected' : ''}>${esc(c.label)}${pr.recommended[o.key] === c.value ? ' ★' : ''}</option>`).join('')}</select>`;
  const pp = activePP();
  const head = `<h2>Druckoptionen – ${esc(pp.name)}</h2>
    <div class="hint">Gehören zum Druckprofil (${esc(pr.label)}) und gelten für alles, was damit gedruckt wird – Projekte, Kalibrierseite, Probeschnitt. Änderungen werden sofort gespeichert.</div>`;
  const calibChk = `<label class="chk"><input type="checkbox" id="use-calib" ${S.settings.print.use_calibration ? 'checked' : ''}> PDF-Downloads ebenfalls mit Kalibrierung erzeugen</label>`;
  if (!pr.options.length) {
    $('#printer-options').innerHTML = `${head}<div class="muted">Verfügbar, sobald die Queue eingerichtet ist.</div><div style="margin-top:10px">${calibChk}</div>`;
  } else {
    $('#printer-options').innerHTML = `${head}
      ${pr.monochrome ? '<div class="alert info">Nur Schwarz/Graustufen – kein Farbtoner. (Ändern nur über <code>LASER_PRINT_COLOR=color</code> in der <code>.env</code>.)</div>' : ''}
      <div class="form">${mainOpts.map(optHTML).join('')}
        ${moreOpts.length ? `<details class="adv full"><summary>Alle Optionen (${moreOpts.length} weitere)</summary><div class="form">${moreOpts.map(optHTML).join('')}</div></details>` : ''}
        <div class="note">★ = automatisch empfohlen. ${pr.kind === 'inkjet' ? 'Papiertyp passend zu „Photo Paper Plus Glossy II“' : 'Papiertyp bleibt beim Druckerstandard'}, Qualität „Hoch“. Die Seitengröße folgt dem Papier des Druckprofils (hier nur nötig, wenn der Drucker keine passende meldet). Skalierung ist immer aus (1:1).</div>
      </div>
      <div class="btn-row"><button class="btn" data-action="printer-options-reset">Auf Empfehlung zurücksetzen</button></div>
      <div style="margin-top:10px">${calibChk}</div>
      <div class="hint" style="margin-top:10px">Vom Drucker gemeldete Papiertypen (IPP): ${a ? esc(a.media_types.join(', ')) : '–'}</div>`;
  }
  renderJobs();
}

async function renderJobs() {
  const jobs = await api('GET', `/api/printer/jobs?printer=${curPrinter()}`).catch(() => []);
  S.jobs = jobs;
  const badge = (j) => {
    if (j.active) return `<span class="badge warn">${esc(j.state || 'aktiv')}</span>`;
    if (j.ok) return '<span class="badge ok">fertig</span>';
    return `<span class="badge bad">${esc(j.state || '?')}</span>`;
  };
  const reasons = (j) => (j.reasons || []).filter((r) => !['none', 'job-completed-successfully', 'processing-to-stop-point', 'job-printing'].includes(r));
  $('#printer-jobs').innerHTML = `<h2>Druckaufträge – ${esc(printerLabel())}</h2>
    ${jobs.length ? `<table class="jobs"><tr><th>Job</th><th>Name</th><th>Status</th><th></th></tr>
      ${jobs.map((j) => `<tr><td>${esc(j.id)}</td><td>${esc(j.name || '')}<div class="muted" style="font-size:11px">${esc(j.time)}</div></td>
      <td>${badge(j)} <span class="muted" style="font-size:11px">${esc([...reasons(j), j.printer_message].filter(Boolean).join(' · '))}</span></td>
      <td style="white-space:nowrap"><button class="btn small" data-job-detail="${esc(j.id)}">Details</button>
      ${j.active ? `<button class="btn small danger-ghost" data-cancel="${esc(j.id)}">Abbrechen</button>` : ''}</td></tr>`).join('')}</table>
      <div style="margin-top:8px"><button class="btn small danger-ghost" data-action="cancel-all">Alle aktiven abbrechen</button></div>` : '<div class="muted">Keine Aufträge</div>'}
    <div style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
      <b>Fehlersuche</b><div class="hint">Wird eine Seite nur teilweise oder gar nicht gedruckt: Diagnose öffnen, kopieren und mitschicken.</div>
      <button class="btn small" data-action="printer-diagnostics">Diagnose-Bericht anzeigen</button></div>`;
}

function showJobDetail(id) {
  const j = (S.jobs || []).find((x) => x.id === id);
  if (!j) return;
  const rows = [
    ['Status', `${j.state} (${j.state_code ?? '?'})`], ['Gründe', (j.reasons || []).join(', ')],
    ['Meldung Drucker', j.printer_message], ['Drucker-Gründe', (j.printer_reasons || []).join(', ')],
    ['Seiten gedruckt', j.impressions ?? '–'], ['Blätter', j.sheets ?? '–'], ['Größe', `${j.k_octets ?? '?'} kB`],
    ['Format', j.format], ['Zeit', j.time],
  ];
  modal({ title: `Auftrag ${j.id}`, body: `<div class="kv">${rows.map(([k, v]) => `<div>${k}</div><div>${esc(v || '–')}</div>`).join('')}</div>`, buttons: [{ label: 'OK', cls: 'primary' }] });
}

async function showDiagnostics() {
  const d = await guard(() => api('GET', `/api/printer/diagnostics?printer=${curPrinter()}`));
  if (!d) return;
  const text = [
    '== Status ==', JSON.stringify(d.status, null, 1),
    '== Drucker (IPP) ==', d.attributes_error || JSON.stringify(d.attributes, null, 1),
    '== Queue ==', d.queue_state, '== Optionen ==', JSON.stringify(d.effective_options),
    '== Jobs ==', JSON.stringify(d.jobs, null, 1), '== CUPS-Log ==', d.cups_log,
  ].join('\n');
  modal({
    title: `Diagnose-Bericht – ${printerLabel()}`, wide: true,
    body: `<textarea id="diag-text" readonly style="width:100%;height:60vh;font-family:ui-monospace,monospace;font-size:11.5px">${esc(text)}</textarea>`,
    buttons: [{ label: 'Kopieren', onClick: async (bg) => { const t = $('#diag-text', bg); t.select(); try { await navigator.clipboard.writeText(t.value); } catch (_) { document.execCommand('copy'); } toast('Kopiert', 'ok'); return false; } },
      { label: 'Schließen', cls: 'primary' }],
  });
}

// Druckerstatus als Punkt am Reiter "Drucker" (nur wenn etwas nicht stimmt)
function printerState(pr) {
  const name = pr.label || 'Drucker';
  if (!pr.configured) return ['warn', `${name}: nicht konfiguriert`];
  if (!pr.queue_ready) return ['bad', `${name}: nicht bereit`];
  const a = pr.attributes;
  if (!a) return ['bad', `${name}: offline`];
  const low = a.markers.some((m) => m.level >= 0 && m.level < 15);
  const bad = a.state === 'stopped' || a.state_reasons.some((r) => r.endsWith('-error'));
  const txt = `${name}: ${{ idle: 'bereit', processing: 'druckt', stopped: 'gestoppt' }[a.state] || a.state}${low ? (pr.kind === 'laser' ? ' · Toner niedrig' : ' · Tinte niedrig') : ''}`;
  return [bad ? 'bad' : low ? 'warn' : 'ok', txt];
}

function updatePrinterTab(pr) {
  const [cls, txt] = printerState(pr);
  const dot = $('#tab-printer .tab-dot');
  dot.hidden = cls === 'ok';
  dot.className = `tab-dot ${cls}`;
  $('#tab-printer').title = txt;
}

async function refreshPrinterTab() {
  try { const pr = await api('GET', `/api/printer?printer=${curPrinter()}`); S.printer = pr; updatePrinterTab(pr); } catch (_) { /* ignore */ }
}

// ------------------------------------------------------------------ Kalibrierung
async function loadCalibration() {
  S.calib = await api('GET', `/api/calibration?printer=${curPrinter()}`);
}

// Skizze der Kalibrierseite: Linien laufen wie auf dem Ausdruck bis zur Blattkante,
// a/b werden von der linken, c/d von der oberen Kante bis zur Linienmitte gemessen.
const CALIB_SVG = (() => {
  const col = { a: '#6d4aff', b: '#e6005a', c: '#18a058', d: '#d97706' };
  const marker = (k) => `<marker id="cal-ar-${k}" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="5" markerHeight="5"
    markerUnits="userSpaceOnUse" orient="auto-start-reverse"><path d="M0,1 L10,5 L0,9z" fill="${col[k]}"/></marker>`;
  const arrow = (k, x1, y1, x2, y2) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${col[k]}" stroke-width="1.6"
    marker-start="url(#cal-ar-${k})" marker-end="url(#cal-ar-${k})"/>`;
  const lbl = (k, x, y, anchor = 'middle') => `<text x="${x}" y="${y}" fill="${col[k]}" font-weight="700" font-size="11" text-anchor="${anchor}">${k}</text>`;
  // Blatt 10..190 × 10..230, Linien A x=34, B x=166, C y=34, D y=206
  return `<svg class="diagram" viewBox="0 0 200 240" xmlns="http://www.w3.org/2000/svg" font-family="system-ui, sans-serif" role="img"
    aria-label="Skizze: a und b von der linken Kante bis zu den Linien A und B messen, c und d von der oberen Kante bis zu den Linien C und D">
  <defs>${Object.keys(col).map(marker).join('')}</defs>
  <rect x="10" y="10" width="180" height="220" fill="#fff" stroke="#333" stroke-width="1.2"/>
  <g stroke="#000" stroke-width="0.9">
    <line x1="34" y1="10" x2="34" y2="230"/><line x1="166" y1="10" x2="166" y2="230"/>
    <line x1="10" y1="34" x2="190" y2="34"/><line x1="10" y1="206" x2="190" y2="206"/>
  </g>
  <g font-size="11" font-weight="700" fill="#000">
    <text x="38" y="62">A</text><text x="162" y="62" text-anchor="end">B</text>
    <text x="60" y="46">C</text><text x="60" y="200">D</text>
  </g>
  ${arrow('a', 10, 96, 34, 96)}${lbl('a', 22, 90)}
  ${arrow('b', 10, 140, 166, 140)}${lbl('b', 100, 134)}
  ${arrow('c', 110, 10, 110, 34)}${lbl('c', 115, 26, 'start')}
  ${arrow('d', 140, 10, 140, 206)}${lbl('d', 145, 120, 'start')}
  </svg>
  <div class="hint" style="text-align:center">Von der Papierkante bis zur <b>Mitte</b> der Linie messen: a und b von der <b>linken</b>, c und d von der <b>oberen</b> Kante.</div>`;
})();

let calibSelected = null;
let calibPaper = null;  // z.B. "A4", "13x18", "13x18-randlos"
const CALIB_PAPERS = [['A4', 'A4'], ['13x18', '13×18 mit Rand'], ['13x18-randlos', '13×18 randlos']];
const splitPaper = (key) => ({ paper: key.replace('-randlos', ''), borderless: key.endsWith('-randlos') });
const paperLabel = (key) => (CALIB_PAPERS.find(([k]) => k === key) || [key, key])[1];
async function renderCalibration() {
  await loadCalibration();
  const c = S.calib;
  if (!calibSelected || !c.profiles.find((p) => p.id === calibSelected)) calibSelected = c.active;
  const p = c.profiles.find((x) => x.id === calibSelected);
  const m = p.measurements || {};
  if (!calibPaper) calibPaper = p.paper || (S.project ? paperKey(S.project.layout) : 'A4');
  if (!CALIB_PAPERS.some(([k]) => k === calibPaper)) calibPaper = 'A4';
  const ref = c.refs[splitPaper(calibPaper).paper];
  $('#calibration').innerHTML = `
    <div class="card-box">
      <h2>Kalibrierprofile – ${esc(printerLabel())}${modeTag()}</h2>
      <div class="hint">Jeder Drucker hat eigene Profile; welches gedruckt wird, legt das Druckprofil fest. Hier werden die Profile des Druckers aus dem aktiven Druckprofil angezeigt.</div>
      <div class="profile-row">
        <select id="cal-profile">${c.profiles.map((x) => `<option value="${x.id}" ${x.id === p.id ? 'selected' : ''}>${esc(x.name)}${x.id === c.active ? ' (im Druckprofil)' : ''}</option>`).join('')}</select>
        <button class="btn" data-action="cal-activate" ${p.id === c.active ? 'disabled' : ''}>Für dieses Druckprofil verwenden</button>
        <button class="btn" data-action="cal-new">Neues Profil</button>
        <button class="btn" data-action="cal-rename" ${p.id === 'default' ? 'disabled' : ''}>Umbenennen</button>
        <button class="btn danger-ghost" data-action="cal-delete" ${p.id === 'default' ? 'disabled' : ''}>Löschen</button>
      </div>
      <ul class="desc">${p.description.map((d) => `<li>${esc(d)}</li>`).join('')}</ul>
      ${p.id === 'default' ? `<div class="alert info">Das Standardprofil ist unkalibriert. Lege mit „Neues Profil“ ein Profil für den ${esc(printerLabel())} an${isFoil() ? '' : ' (z.B. „Glossy II“)'} – unterschiedliche Papiere können sich unterschiedlich verhalten.</div>` : ''}
    </div>
    <div class="steps">
      <div class="card-box">
        <h2><span class="step-n">1</span>Kalibrierseite drucken</h2>
        <p class="hint">Gleiches Papier wie für die Karten verwenden${isFoil() ? '' : ' (Glossy II)'}. Gedruckt wird auf dem <b>${esc(printerLabel())}</b> mit dem gewählten Profil – so verfeinerst du die Kalibrierung schrittweise.</p>
        <div class="form" style="margin:8px 0"><label>Papier</label><select id="cal-paper">${CALIB_PAPERS.map(([k, l]) => `<option value="${k}" ${k === calibPaper ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
        ${p.paper && p.paper !== calibPaper ? `<div class="alert warn">Dieses Profil wurde für „${esc(paperLabel(p.paper))}“ kalibriert.</div>` : ''}
        <p class="hint"><b>Rand prüfen:</b> Die Messlinien und die vier Skalen „Rand (mm)“ laufen bis zur Blattkante. Wo sie auf dem Ausdruck aufhören, beginnt der nicht bedruckbare Rand des Druckers – an der Skala direkt in mm ablesbar.</p>
        <label class="chk"><input type="checkbox" id="cal-uncal"> Ohne Korrektur drucken (Neustart der Kalibrierung)</label>
        <div class="btn-row" style="margin-top:10px">
          <button class="btn primary" data-action="cal-print">🖨 Drucken</button>
          <button class="btn" data-action="cal-pdf">PDF ansehen</button>
        </div>
      </div>
      <div class="card-box">
        <h2><span class="step-n">2</span>Messen &amp; eintragen</h2>
        ${CALIB_SVG}
        <div class="meas"><b>a</b><span>Linke Kante → Linie A</span><input type="number" step="0.05" id="m-a" placeholder="≈ ${ref.A}" value="${m.a ?? ''}"></div>
        <div class="meas"><b>b</b><span>Linke Kante → Linie B</span><input type="number" step="0.05" id="m-b" placeholder="≈ ${ref.B}" value="${m.b ?? ''}"></div>
        <div class="meas"><b>c</b><span>Obere Kante → Linie C</span><input type="number" step="0.05" id="m-c" placeholder="≈ ${ref.C}" value="${m.c ?? ''}"></div>
        <div class="meas"><b>d</b><span>Obere Kante → Linie D</span><input type="number" step="0.05" id="m-d" placeholder="≈ ${ref.D}" value="${m.d ?? ''}"></div>
        <div id="cal-result"></div>
        <div class="btn-row"><button class="btn" data-action="cal-compute">Berechnen</button><button class="btn primary" data-action="cal-apply" disabled id="cal-apply">In Profil übernehmen</button></div>
      </div>
    </div>
    <div class="steps">
      <div class="card-box">
        <h2><span class="step-n">3</span>Feinjustieren (optional)</h2>
        <p class="hint">Positive Werte = der Drucker setzt zu weit nach rechts / unten bzw. druckt zu groß. Die App gleicht genau das aus.</p>
        ${nudgeRow('offset_x', 'Versatz X', p.offset_x, 'mm', 0.1)}
        ${nudgeRow('offset_y', 'Versatz Y', p.offset_y, 'mm', 0.1)}
        ${nudgeRow('scale_x', 'Maßstab X', (p.scale_x * 100).toFixed(3), '%', 0.05)}
        ${nudgeRow('scale_y', 'Maßstab Y', (p.scale_y * 100).toFixed(3), '%', 0.05)}
        <div class="btn-row" style="margin-top:10px"><button class="btn" data-action="cal-reset" ${p.id === 'default' ? 'disabled' : ''}>Auf 0 zurücksetzen</button><button class="btn primary" data-action="cal-save-manual" ${p.id === 'default' ? 'disabled' : ''}>Speichern</button></div>
        ${p.id === 'default' ? '<div class="hint">Das Standardprofil bleibt unverändert – lege ein eigenes Profil an.</div>' : ''}
      </div>
      <div class="card-box">
        <h2><span class="step-n">4</span>Probeschnitt prüfen</h2>
        <p class="hint">Druckt das aktuelle Raster als farbige Felder mit Schnittmarken. Schneide entlang der Marken (8 Schnitte) und prüfe:</p>
        <ul class="desc">
          <li>Jede Karte misst exakt Soll-Breite × Soll-Höhe (mit einer echten Karte vergleichen).</li>
          <li>Der Innenrahmen ist überall 3 mm vom Rand entfernt.</li>
          <li>Kein Streifen der Nachbarfarbe am Rand.</li>
        </ul>
        <div class="btn-row"><button class="btn primary" data-action="cut-print">🖨 Drucken</button><button class="btn" data-action="cut-pdf">PDF ansehen</button></div>
        <p class="hint" style="margin-top:12px">Tipp: Bleibt nach dem Kalibrieren ein konstanter Fehler auf <i>einer</i> Seite, hilft der Raster-Versatz im Layout. Ist die Karte insgesamt zu groß/klein, die Kartengröße im Layout (z.B. 63,0 × 88,0) prüfen.</p>
      </div>
    </div>`;
}

function nudgeRow(key, label, value, unit, step) {
  return `<div class="nudge"><span>${label}</span><button class="btn small" data-nudge="${key}" data-d="-${step}">−</button>
    <input type="number" step="${step / 10}" id="n-${key}" value="${value}"><button class="btn small" data-nudge="${key}" data-d="${step}">+</button><span>${unit}</span></div>`;
}

let calibComputed = null;
function setupCalibrationEvents() {
  const root = $('#calibration');
  root.addEventListener('change', (e) => {
    if (e.target.id === 'cal-profile') { calibSelected = e.target.value; calibPaper = null; renderCalibration(); }
    if (e.target.id === 'cal-paper') { calibPaper = e.target.value; calibComputed = null; renderCalibration(); }
  });
  root.addEventListener('click', async (e) => {
    const n = e.target.closest('[data-nudge]');
    if (n) {
      const inp = $(`#n-${n.dataset.nudge}`);
      inp.value = (Number(inp.value) + Number(n.dataset.d)).toFixed(n.dataset.nudge.startsWith('scale') ? 3 : 2);
    }
  });
}

async function calibAction(act) {
  const pid = calibSelected;
  const uncal = $('#cal-uncal') && $('#cal-uncal').checked;
  const printer = curPrinter();
  const defName = () => `${isFoil() ? 'Laser' : 'Glossy II'} ${paperLabel(calibPaper || 'A4')}`;
  if (act === 'cal-activate') { if (await guard(() => api('POST', '/api/calibration/active', { id: pid, printer }), 'Kalibrierung im Druckprofil gesetzt')) await reloadPPSettings(); }
  if (act === 'cal-new') {
    const name = await prompt(`Neues Kalibrierprofil (${printerLabel()})`, 'Name', defName());
    if (!name) return;
    const p = await guard(() => api('POST', '/api/calibration/profiles', { name, printer, copy_from: pid !== 'default' ? pid : null }));
    if (p) { calibSelected = p.id; await reloadPPSettings(); toast('Profil angelegt und im Druckprofil gesetzt', 'ok'); }
  }
  if (act === 'cal-rename') {
    const cur = S.calib.profiles.find((x) => x.id === pid);
    const name = await prompt('Profil umbenennen', 'Name', cur.name);
    if (name) { await guard(() => api('PUT', `/api/calibration/profiles/${pid}`, { name })); renderCalibration(); }
  }
  if (act === 'cal-delete') {
    if (await confirmBox('Profil löschen', 'Kalibrierprofil wirklich löschen?', 'Löschen', true)) {
      await guard(() => api('DELETE', `/api/calibration/profiles/${pid}`)); calibSelected = null; await reloadPPSettings();
    }
  }
  if (act === 'cal-print' || act === 'cal-pdf') {
    const r = await guard(() => api('POST', '/api/calibration/page', { action: act === 'cal-print' ? 'print' : 'pdf', profile_id: pid, printer, uncalibrated: uncal, ...splitPaper(calibPaper) }));
    if (r) { if (r.job) toast(`Kalibrierseite an ${printerLabel()} gesendet (${r.job})`, 'ok'); else window.open(r.url, '_blank'); }
  }
  if (act === 'cut-print' || act === 'cut-pdf') {
    const r = await guard(() => api('POST', '/api/calibration/cut-test', { action: act === 'cut-print' ? 'print' : 'pdf', profile_id: pid, printer, project_id: S.project ? S.project.id : null }));
    if (r) { if (r.job) toast(`Probeschnitt an ${printerLabel()} gesendet (${r.job})`, 'ok'); else window.open(r.url, '_blank'); }
  }
  if (act === 'cal-compute') {
    const v = ['a', 'b', 'c', 'd'].map((k) => $(`#m-${k}`).value);
    if (v.some((x) => x === '')) return toast('Bitte alle vier Messwerte eintragen');
    const [a, b, c, d] = v.map(Number);
    const printedWith = !uncal;
    const r = await guard(() => api('POST', '/api/calibration/compute', { a, b, c, d, profile_id: pid, printer, printed_with_profile: printedWith, paper: splitPaper(calibPaper).paper }));
    if (!r) return;
    calibComputed = { ...r.result, measurements: { a, b, c, d }, paper: calibPaper };
    const meas = r.measured;
    const resid = Math.abs(meas.offset_x) < 0.15 && Math.abs(meas.offset_y) < 0.15 && Math.abs(meas.scale_x - 1) < 0.001 && Math.abs(meas.scale_y - 1) < 0.001;
    $('#cal-result').innerHTML = `<div class="alert ${resid ? 'ok' : 'info'}">
      ${resid ? '✓ Die Seite ist bereits sehr genau. ' : ''}Neue Gesamtkorrektur:<ul class="desc">${r.description.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
      <small>Versatz X ${fmt(r.result.offset_x, 2)} mm, Y ${fmt(r.result.offset_y, 2)} mm · Maßstab X ${fmt(r.result.scale_x * 100, 3)} %, Y ${fmt(r.result.scale_y * 100, 3)} %</small></div>`;
    $('#cal-apply').disabled = false;
    if (pid === 'default') $('#cal-result').insertAdjacentHTML('beforeend', '<div class="alert warn">Beim Übernehmen wird automatisch ein neues Profil angelegt.</div>');
  }
  if (act === 'cal-apply' && calibComputed) {
    let target = pid;
    if (pid === 'default') {
      const p = await guard(() => api('POST', '/api/calibration/profiles', { name: defName(), printer }));
      if (!p) return;
      target = p.id;
    }
    const r = await guard(() => api('PUT', `/api/calibration/profiles/${target}`, calibComputed));
    if (r) { calibSelected = target; calibComputed = null; await reloadPPSettings(); toast('Kalibrierung gespeichert. Jetzt den Probeschnitt drucken!', 'ok', 6000); }
  }
  if (act === 'cal-save-manual' || act === 'cal-reset') {
    const reset = act === 'cal-reset';
    const patch = reset ? { offset_x: 0, offset_y: 0, scale_x: 1, scale_y: 1, measurements: null } : {
      offset_x: Number($('#n-offset_x').value), offset_y: Number($('#n-offset_y').value),
      scale_x: Number($('#n-scale_x').value) / 100, scale_y: Number($('#n-scale_y').value) / 100,
    };
    const r = await guard(() => api('PUT', `/api/calibration/profiles/${pid}`, patch), 'Gespeichert');
    if (r) renderCalibration();
  }
}

// ------------------------------------------------------------------ Einstellungen
function renderSettings() {
  const d = S.settings.upload_defaults;
  $('#settings-upload').innerHTML = `<div class="form">
    <label>Padding</label><select id="su-mode">${Object.entries(S.info.bleed_modes).map(([k, v]) => `<option value="${k}" ${k === d.bleed_mode ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
    <label class="chk full"><input type="checkbox" id="su-corners" ${d.fill_corners ? 'checked' : ''}> Transparente Ecken füllen</label>
    <label class="chk full"><input type="checkbox" id="su-rotate" ${d.auto_rotate ? 'checked' : ''}> Querformat automatisch drehen</label>
    <label class="chk full"><input type="checkbox" id="su-wm" ${d.watermark !== 'off' ? 'checked' : ''}> Wasserzeichen im schwarzen Rand automatisch schwärzen</label></div>`;
  $('#settings-info').innerHTML = `<div class="kv">
    <div>Version</div><div>${esc(S.info.version)}</div>
    ${Object.values(S.info.printers).map((pr) => `<div>${esc(pr.label)}</div><div><code>${esc(pr.uri || 'nicht gesetzt')}</code></div>`).join('')}
    <div>MPC-Bleed</div><div>0,12" (3,05 mm) je Seite – Vorlage 2,74" × 3,74"</div>
    <div>Kartenmaß</div><div>${S.info.card_default.join(' × ')} mm</div></div>
    <div class="hint">Drucker-IPs (<code>PRINTER_IP</code> = Inkjet, <code>LASER_PRINTER_IP</code> = Laserdrucker), Queue-Namen, Papiertyp und Qualität werden in der <code>.env</code> festgelegt.</div>`;
}

// ------------------------------------------------------------------ Druckprofile (Navbar + Reiter Drucker)
// Ein Druckprofil bündelt Drucker (Modus), Abstand, Papier, Kalibrierung, Bildqualität und die übrigen Layoutwerte.
const curPrinter = () => (S.info && S.settings ? S.info.modes[S.settings.mode] : 'inkjet') || 'inkjet';
const isFoil = () => curPrinter() === 'laser';
const printerLabel = () => (S.info && S.info.printers[curPrinter()] ? S.info.printers[curPrinter()].label : 'Drucker');
const envVar = () => (isFoil() ? 'LASER_PRINTER_IP' : 'PRINTER_IP');
const modeTag = () => `<span class="mode-tag ${isFoil() ? 'foil' : ''}">${esc(S.info.mode_labels[S.settings.mode] || '')}</span>`;
const spacingLabel = (k = S.settings.spacing) => S.info.spacing_modes[k] || k;
const gapText = (x, y) => (Math.abs(x - y) < 0.05 ? `${fmt(x)} mm` : `${fmt(x)} × ${fmt(y)} mm`);
const ppList = () => (S.settings && S.settings.print_profiles) || [];
const activePP = () => ppList().find((p) => p.id === S.settings.active_print_profile) || null;
const ppPrinterLabel = (p) => S.info.printers[S.info.modes[p.mode]].label;
const ppSummary = (p) => [ppPrinterLabel(p), spacingLabel(p.spacing), S.info.paper_presets[p.paper] || p.paper].join(' · ');
const ppOptions = () => ppList().map((p) => `<option value="${esc(p.id)}" ${p.id === S.settings.active_print_profile ? 'selected' : ''}>${esc(p.name)}</option>`).join('');

// Abstand-Varianten mit mm-Angabe (Max. Abstand hängt vom Papier ab -> Wert vom Server)
function spacingInfo(k) {
  const gl = S.info.spacing_layouts.narrow;
  const mg = S.project && S.project.max_gap;
  const sub = k === 'seamless' ? '0 mm' : k === 'narrow' ? gapText(gl.gap, gl.gap_y) : (mg ? gapText(mg.x, mg.y) : 'gleiche Felder');
  const title = k === 'max' ? 'Blatt in gleich große Felder teilen, jede Karte mittig (Abstand zwischen Karten = 2 × Abstand zum Rand)'
    : k === 'narrow' ? `Für den Die Cutter: ${fmt(gl.bleed_limit)} mm Bleed mit runden Ecken, ${fmt(gl.gap)} mm waagerecht / ${fmt(gl.gap_y)} mm senkrecht zwischen den Karten, keine Schnittmarken`
      : 'Karten stoßen aneinander';
  return { label: k === 'max' ? 'Max. Abstand' : spacingLabel(k), sub, title };
}

function renderPPNav() {
  const sel = $('#pp-select');
  sel.innerHTML = `${ppOptions()}<option disabled>──────────</option><option value="__manage">Druckprofile verwalten…</option>`;
  const p = activePP();
  sel.title = p ? `${p.name}\n${ppSummary(p)}\nKalibrierung und Bildqualität: Reiter „Drucker“` : '';
  document.body.classList.toggle('mode-foil', isFoil());
}

// Nach jeder Profiländerung: Einstellungen übernehmen, Kalibrierung und Projekt (Geometrie, ggf. neu umgebrochen) neu laden
async function applyPPSettings(settings) {
  const oldPrinter = curPrinter();
  S.settings = settings;
  calibPaper = null; calibSelected = null; calibComputed = null;
  if (curPrinter() !== oldPrinter) S.printer = null;
  renderPPNav();
  await Promise.all([loadCalibration(), S.project ? openProject(S.project.id, true) : null]);
  refreshPrinterTab();
  if (S.view !== 'editor') refreshView();
}

async function activatePP(id) {
  if (!id || id === S.settings.active_print_profile) return true;
  await flushSave();  // ungespeicherte Seiten vor dem Umbruch auf das neue Raster sichern
  const r = await guard(() => api('POST', '/api/print-profiles/active', { id }));
  if (!r) { renderPPNav(); return false; }
  await applyPPSettings(r);
  const p = activePP();
  toast(`Druckprofil: ${p.name}`, 'ok');
  return true;
}

async function updatePP(patch) {
  const p = activePP();
  await flushSave();
  const r = await guard(() => api('PUT', `/api/print-profiles/${p.id}`, patch));
  if (!r) { renderPPCard(); return; }
  await applyPPSettings(r);
}

function renderPPCard() {
  const box = $('#print-profile');
  const p = activePP();
  if (!box || !p) return;
  const seg = (field, entries) => `<div class="seg seg-light" role="group">${entries.map(([v, label, sub, title]) => `
    <button type="button" data-pp-set="${field}" data-v="${esc(v)}" class="${p[field] === v ? 'active' : ''}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}${sub ? ` <small>${esc(sub)}</small>` : ''}</button>`).join('')}</div>`;
  const modes = Object.entries(S.info.modes).map(([m, pid]) => [m, S.info.mode_labels[m], S.info.printers[pid].label]);
  const spacings = Object.keys(S.info.spacing_modes).map((k) => { const i = spacingInfo(k); return [k, i.label, i.sub, i.title]; });
  const papers = Object.entries(S.info.paper_presets).map(([k, l]) => [k, l]);
  const cals = S.calib ? S.calib.profiles : [];
  const cal = cals.find((c) => c.id === p.calibration);
  const pk = paperKey(S.project.layout);
  const calWarn = !cal || cal.id === 'default'
    ? '<div class="note">Unkalibriert – unten unter „Kalibrierung“ ein Profil für diesen Drucker und dieses Papier anlegen.</div>'
    : cal.paper && cal.paper !== pk ? `<div class="note warn-text">Dieses Kalibrierprofil wurde für „${esc(paperLabel(cal.paper))}“ angelegt.</div>` : '';
  if (!$('#pp-main', box)) box.innerHTML = '<div id="pp-main"></div><h3 class="pp-sub">Schnitt &amp; Ausgabe</h3><div id="pp-layout"></div>';
  const hide = !!(S.project && S.project.layout.hide_cut_marks);
  const lb = $('#pp-layout', box);
  if (!lb.contains(document.activeElement)) lb.innerHTML = layoutFormHTML(p.layout, 'pp', hide);  // nicht während der Eingabe neu zeichnen
  syncLayoutForm(lb, hide);
  $('#pp-main', box).innerHTML = `
    <div class="pp-head">
      <h2>Druckprofil</h2>
      <select id="pp-edit-select" title="Aktives Druckprofil (auch oben in der Navbar wählbar)">${ppOptions()}</select>
      <button class="btn small" data-pp-act="new">Neu</button>
      <button class="btn small" data-pp-act="rename">Umbenennen</button>
      <button class="btn small danger-ghost" data-pp-act="delete" ${ppList().length < 2 ? 'disabled title="Das letzte Druckprofil kann nicht gelöscht werden"' : ''}>Löschen</button>
    </div>
    <div class="hint">Ein Druckprofil bündelt Drucker, Abstand, Papier, Kalibrierung, Bildqualität sowie Schnitt &amp; Ausgabe und gilt für alle Projekte. Änderungen werden sofort gespeichert.</div>
    <div class="form pp-form">
      <label>Drucker</label>${seg('mode', modes)}
      <label>Abstand</label>${seg('spacing', spacings)}
      <label>Papier</label>${seg('paper', papers)}
      <label>Kalibrierung</label><div><select data-pp-sel="calibration">${cals.map((c) => `<option value="${esc(c.id)}" ${c.id === p.calibration ? 'selected' : ''}>${esc(c.name)}${c.paper ? ` (${esc(paperLabel(c.paper))})` : ''}</option>`).join('')}</select>${calWarn}</div>
      <label>Bildqualität</label><select data-pp-sel="quality">${Object.entries(S.info.qualities).map(([k, l]) => `<option value="${k}" ${k === p.quality ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
    </div>`;
}

async function ppAction(act) {
  const p = activePP();
  if (act === 'new') {
    const name = await prompt('Neues Druckprofil', 'Name (übernimmt die Werte des aktuellen Profils)', `${p.name} (Kopie)`);
    if (!name) return;
    await flushSave();
    const r = await guard(() => api('POST', '/api/print-profiles', { name, copy_from: p.id }));
    if (r) { await applyPPSettings(r); toast('Druckprofil angelegt – jetzt Drucker, Abstand, Papier … wählen', 'ok'); }
  }
  if (act === 'rename') {
    const name = await prompt('Druckprofil umbenennen', 'Name', p.name);
    if (name) await updatePP({ name });
  }
  if (act === 'delete') {
    if (!await confirmBox('Druckprofil löschen', `Druckprofil „${esc(p.name)}“ wirklich löschen? Kalibrierprofile bleiben erhalten.`, 'Löschen', true)) return;
    await flushSave();
    const r = await guard(() => api('DELETE', `/api/print-profiles/${p.id}`));
    if (r) { await applyPPSettings(r); toast(`Gelöscht – aktiv ist jetzt „${activePP().name}“`, 'ok'); }
  }
}

function setupPPEvents() {
  $('#pp-select').addEventListener('change', async (e) => {
    const v = e.target.value;
    if (v === '__manage') { renderPPNav(); showView('printer'); return; }
    await activatePP(v);
  });
  const box = $('#print-profile');
  box.addEventListener('click', async (e) => {
    const a = e.target.closest('[data-pp-act]');
    if (a) return ppAction(a.dataset.ppAct);
    const b = e.target.closest('[data-pp-set]');
    if (b && !b.classList.contains('active')) {
      $$(`[data-pp-set="${b.dataset.ppSet}"]`, box).forEach((x) => x.classList.toggle('active', x === b));
      await updatePP({ [b.dataset.ppSet]: b.dataset.v });
    }
  });
  let layoutTimer = null;
  const onLayout = (e) => {
    const lb = $('#pp-layout', box);
    if (!lb.contains(e.target)) return false;
    syncLayoutForm(lb, !!(S.project && S.project.layout.hide_cut_marks));
    clearTimeout(layoutTimer);
    layoutTimer = setTimeout(() => updatePP({ layout: readLayoutForm(lb) }), 350);
    return true;
  };
  box.addEventListener('input', onLayout);
  box.addEventListener('change', async (e) => {
    if (onLayout(e)) return;
    if (e.target.id === 'pp-edit-select') return activatePP(e.target.value);
    const k = e.target.dataset.ppSel;
    if (k) await updatePP({ [k]: e.target.value });
  });
}

// Kalibrier-Aktionen können die Kalibrierung des Druckprofils ändern -> Einstellungen neu laden
async function reloadPPSettings() {
  S.settings = await api('GET', '/api/settings');
  renderPPNav();
  await renderCalibration();
  renderPPCard();
}

function uiPrefs() {
  return { zoom: S.zoom, view: S.view };
}

async function showConfigExport() {
  const cfg = await guard(() => api('GET', '/api/config/export'));
  if (!cfg) return;
  cfg.ui = { ...(cfg.ui || {}), ...uiPrefs() };
  const text = JSON.stringify(cfg, null, 2);
  modal({
    title: 'Konfiguration exportieren', wide: true,
    body: `<p class="hint">Komplette Konfiguration aus der Oberfläche. Kopieren und an Claude geben, damit sie als Standard in <code>app/mtgprint/defaults.json</code> hinterlegt wird.</p>
      <textarea id="cfg-text" readonly style="width:100%;height:60vh;font-family:ui-monospace,monospace;font-size:11.5px">${esc(text)}</textarea>`,
    buttons: [
      { label: 'Kopieren', onClick: async (bg) => { const t = $('#cfg-text', bg); t.select(); try { await navigator.clipboard.writeText(t.value); } catch (_) { document.execCommand('copy'); } toast('Konfiguration kopiert', 'ok'); return false; } },
      { label: 'Als Datei herunterladen', onClick: () => {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([text], { type: 'application/json' }));
        a.download = `mtg-print-konfiguration-${new Date().toISOString().slice(0, 10)}.json`;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
        return false;
      } },
      { label: 'Schließen', cls: 'primary' },
    ],
  });
}

// ------------------------------------------------------------------ Navigation & globale Aktionen
function showView(v) {
  S.view = v;
  $$('.tabs button').forEach((b) => b.classList.toggle('active', b.dataset.view === v));
  $$('.view').forEach((el) => el.classList.toggle('active', el.id === `view-${v}`));
  lsSet('view', v);
  refreshView();
}

function refreshView() {
  if (S.view === 'editor') renderEditor();
  if (S.view === 'library') renderLibrary();
  if (S.view === 'printer') renderPrinter();
  if (S.view === 'settings') renderSettings();
}

const ACTIONS = {
  'open-upload': () => openUpload(),
  'project-new': async () => {
    const name = await prompt('Neues Projekt', 'Name', `Proxies ${new Date().toLocaleDateString('de-DE')}`);
    if (!name) return;
    await flushSave();
    const p = await guard(() => api('POST', '/api/projects', { name }));
    if (p) { await loadProjects(); setProject(p); S.sel = { p: 0, s: 0 }; S.history = []; S.side = 'front'; renderEditor(); }
  },
  'project-rename': async () => {
    const name = await prompt('Projekt umbenennen', 'Name', S.project.name);
    if (!name) return;
    const p = await guard(() => api('PUT', `/api/projects/${S.project.id}`, { name }));
    if (p) { S.project.name = p.name; await loadProjects(); renderEditor(); }
  },
  'project-duplicate': async () => {
    await flushSave();
    const p = await guard(() => api('POST', '/api/projects', { copy_from: S.project.id }), 'Projekt dupliziert');
    if (p) { await loadProjects(); setProject(p); S.history = []; renderEditor(); }
  },
  'project-delete': async () => {
    if (!await confirmBox('Projekt löschen', `„${esc(S.project.name)}“ wirklich löschen? Die Karten bleiben in der Bibliothek.`, 'Löschen', true)) return;
    clearTimeout(saveTimer); saveTimer = null;
    await guard(() => api('DELETE', `/api/projects/${S.project.id}`));
    await loadProjects();
    await openProject(S.projects[0].id);
  },
  undo, redo,
  'add-page': () => mutate((pg) => { pg.push(Array(S.geo.slots.length).fill(null)); }),
  compact: () => mutate(() => { S.project.pages = fromFlat(flat().filter(Boolean)); }),
  'remove-empty-pages': () => mutate((pg) => { S.project.pages = pg.filter((p) => p.some(Boolean)); }),
  'sort-name': async () => {
    const n = flat().filter(Boolean).length;
    if (!n) return toast('Keine Karten im Projekt');
    if (!await confirmBox('Nach Name sortieren', `Alle ${n} Karten dieses Projekts alphabetisch sortieren? Lücken und leere Seiten werden dabei geschlossen. (Strg+Z macht es rückgängig)`, 'Sortieren')) return;
    mutate(() => {
      const ids = flat().filter(Boolean);
      ids.sort((a, b) => (S.cardMap[frontId(a)]?.name || '').localeCompare(S.cardMap[frontId(b)]?.name || '', 'de', { numeric: true, sensitivity: 'base' }));
      S.project.pages = fromFlat(ids);
    });
    toast('Nach Name sortiert', 'ok');
  },
  // Karten mit eigener Rückseite auf die ersten Seiten, sonst gleiche Reihenfolge
  'sort-double': () => {
    const ids = flat().filter(Boolean);
    const dbl = ids.filter(backId);
    if (!dbl.length) return toast('Keine Karte in diesem Projekt hat eine eigene Rückseite');
    const pages = fromFlat([...dbl, ...ids.filter((x) => !backId(x))]);
    if (JSON.stringify(pages) === snapshot()) return toast('Doppelseitige Karten liegen schon vorne');
    mutate(() => { S.project.pages = pages; });
    toast(`${dbl.length} doppelseitige Karte(n) nach vorne sortiert – Strg+Z macht es rückgängig`, 'ok');
  },
  'clear-all': async () => { if (await confirmBox('Alles leeren', 'Alle Slots dieses Projekts leeren? (Strg+Z macht es rückgängig)', 'Leeren', true)) mutate(() => { S.project.pages = []; }); },
  'import-mpcfill': openMpcImport,
  'print-dialog': openPrintDialog,
  'pdf-preview': () => exportPdf(false),
  'pdf-download': () => exportPdf(true),
  'lib-select-all': () => { filteredCards().forEach((c) => S.libSel.add(c.id)); renderLibrary(); },
  'lib-select-none': () => { S.libSel.clear(); renderLibrary(); },
  'lib-select-warn': () => { S.libSel = new Set(S.cards.filter((c) => cardWarnings(c).length).map((c) => c.id)); renderLibrary(); },
  'lib-bulk-bleed': () => bulkUpdate(() => ({ bleed_mode: $('#bulk-bleed').value })),
  'lib-bulk-wm': () => bulkUpdate(() => ({ watermark: $('#bulk-wm').value })),
  'lib-bulk-rotate': () => bulkUpdate((c) => ({ rotation: ((c.rotation || 0) + 90) % 360 })),
  'lib-delete': () => { if (S.libSel.size) deleteCards([...S.libSel]); else toast('Keine Karten ausgewählt'); },
  'lib-add-project': async () => {
    if (!S.libSel.size) return toast('Keine Karten ausgewählt');
    const n = await prompt('Ins Projekt einfügen', `Anzahl je Karte (Projekt „${S.project.name}“)`, '1');
    const q = parseInt(n, 10);
    if (!q || q < 1) return;
    const ids = filteredCards().filter((c) => S.libSel.has(c.id)).flatMap((c) => Array(q).fill(c.id));
    appendCards(ids);
    toast(`${ids.length} Karten eingefügt`, 'ok');
  },
  'printer-refresh': renderPrinter,
  'printer-setup': async () => { toast(`Queue für ${printerLabel()} wird eingerichtet…`); await guard(() => api('POST', `/api/printer/setup?printer=${curPrinter()}`)); renderPrinter(); },
  'printer-options-reset': async () => { await updatePP({ options: {} }); toast('Druckoptionen auf Empfehlung zurückgesetzt', 'ok'); },
  'printer-diagnostics': showDiagnostics,
  'cancel-all': async () => { await guard(() => api('POST', `/api/printer/jobs/cancel-all?printer=${curPrinter()}`), 'Abgebrochen'); renderJobs(); },
  'config-export': showConfigExport,
  'settings-save-upload': async () => {
    const r = await guard(() => api('PATCH', '/api/settings', { upload_defaults: { bleed_mode: $('#su-mode').value, fill_corners: $('#su-corners').checked, auto_rotate: $('#su-rotate').checked, watermark: $('#su-wm').checked ? 'auto' : 'off' } }), 'Gespeichert');
    if (r) S.settings = r;
  },
};

function setupGlobalEvents() {
  $('.tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-view]'); if (b) showView(b.dataset.view); });
  setupPPEvents();
  // Druckoptionen gehören zum Druckprofil: Änderung sofort speichern
  $('#printer-options').addEventListener('change', async (e) => {
    if (e.target.id === 'use-calib') {
      const r = await guard(() => api('PATCH', '/api/settings', { print: { use_calibration: e.target.checked } }), 'Gespeichert');
      if (r) S.settings = r;
      return;
    }
    if (!e.target.dataset.opt) return;
    const options = { ...(activePP().options || {}) };
    $$('#printer-options [data-opt]').forEach((sel) => { if (!sel.disabled) options[sel.dataset.opt] = sel.value; });
    await updatePP({ options });
    toast('Druckoption gespeichert', 'ok');
  });
  document.addEventListener('click', async (e) => {
    const goto = e.target.closest('[data-goto-printer]');
    if (goto) {
      e.preventDefault();
      const bg = goto.closest('.modal-bg');
      if (bg) $('[data-x]', bg).click();  // z.B. aus dem Druckdialog
      showView('printer');
      return;
    }
    const a = e.target.closest('[data-action]');
    if (a && ACTIONS[a.dataset.action]) { e.preventDefault(); await ACTIONS[a.dataset.action](); return; }
    if (a && a.dataset.action && (a.dataset.action.startsWith('cal-') || a.dataset.action.startsWith('cut-'))) { e.preventDefault(); await calibAction(a.dataset.action); return; }
    const jd = e.target.closest('[data-job-detail]');
    if (jd) { showJobDetail(jd.dataset.jobDetail); return; }
    const c = e.target.closest('[data-cancel]');
    if (c) { await guard(() => api('POST', `/api/printer/jobs/${c.dataset.cancel}/cancel`), 'Abgebrochen'); renderJobs(); }
  });

  // Dateien von außen ins Fenster ziehen -> Upload-Dialog / MPC-Import bzw. in den offenen Dialog.
  // Das Overlay folgt dragover (feuert laufend, solange gezogen wird) statt einem
  // dragenter/dragleave-Zähler, der bei Esc, Kind-Elementen oder Drop außerhalb hängen bleibt.
  const ov = $('#drop-overlay');
  let ovTimer = null;
  const hideOv = () => { clearTimeout(ovTimer); ov.classList.remove('show'); };
  const isFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  const onDragOver = (e) => {
    if (!isFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    if (!$('.modal-bg')) ov.classList.add('show');
    clearTimeout(ovTimer);
    ovTimer = setTimeout(hideOv, 600);
  };
  window.addEventListener('dragenter', onDragOver);
  window.addEventListener('dragover', onDragOver);
  window.addEventListener('dragleave', (e) => {
    if (!isFiles(e) || e.relatedTarget) return;
    clearTimeout(ovTimer);
    ovTimer = setTimeout(hideOv, 80);  // Fenster verlassen (oder Elementwechsel: dragover stellt wieder her)
  });
  window.addEventListener('dragend', hideOv);
  window.addEventListener('drop', async (e) => {
    hideOv();
    if (!isFiles(e)) return;
    e.preventDefault();
    const files = await filesFromDrop(e.dataTransfer);
    handleDroppedFiles(files);
  });
  // Ungespeicherte Änderungen beim Schließen/Neuladen noch sicher absenden
  window.addEventListener('pagehide', () => {
    if (!saveTimer || !S.project) return;
    clearTimeout(saveTimer); saveTimer = null;
    fetch(`/api/projects/${S.project.id}`, { method: 'PUT', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pages: S.project.pages }) });
  });
  // Zustand der "Erweitert"-Bereiche merken (toggle steigt nicht auf -> capture)
  document.addEventListener('toggle', (e) => { const d = e.target; if (d.dataset && d.dataset.adv) lsSet(`layoutAdv-${d.dataset.adv}`, d.open ? '1' : '0'); }, true);
  setInterval(() => { if (S.view === 'printer') renderJobs(); else refreshPrinterTab(); }, 15000);
}

async function init() {
  S.info = await api('GET', '/api/info');
  S.settings = await api('GET', '/api/settings');
  // Browser-Einstellungen: localStorage, sonst die hinterlegten Standardwerte (settings.ui)
  const ui = S.settings.ui || {};
  S.zoom = Number(lsGet('zoom')) || Number(ui.zoom) || 1;
  $('#zoom').value = S.zoom;
  renderPPNav();
  await Promise.all([loadCards(), loadProjects(), loadCalibration()]);
  const last = S.settings.last_project && S.projects.find((p) => p.id === S.settings.last_project) ? S.settings.last_project : S.projects[0].id;
  setupGlobalEvents();
  setupEditorEvents();
  setupLibraryEvents();
  setupCalibrationEvents();
  await openProject(last);
  let v = lsGet('view') || ui.view || 'editor';
  if (v === 'calibration') v = 'printer';  // Kalibrierung ist jetzt Teil des Reiters "Drucker"
  if (!$(`#view-${v}`)) v = 'editor';
  showView(v);
  refreshPrinterTab();
}

init().catch((e) => { console.error(e); toast(`Fehler beim Laden: ${e.message}`, 'bad', 15000); });
