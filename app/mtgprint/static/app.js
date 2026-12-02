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
  history: [], future: [],
  view: 'editor',
  filter: '',
  libSel: new Set(),
  showCuts: true, showBleed: true, zoom: 1,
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
function modal({ title, body, buttons = [], wide = false, onOpen }) {
  return new Promise((resolve) => {
    const bg = document.createElement('div');
    bg.className = 'modal-bg';
    bg.innerHTML = `<div class="modal ${wide ? 'wide' : ''}">
      <header><h2>${esc(title)}</h2><button class="x" data-x>×</button></header>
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
    $('[data-x]', bg).onclick = () => close(null);
    bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(null); });
    const onKey = (e) => {
      if (e.key === 'Escape') close(null);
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
  return n;
}

// ------------------------------------------------------------------ Daten laden
async function loadCards() {
  S.cards = await api('GET', '/api/cards');
  S.cardMap = Object.fromEntries(S.cards.map((c) => [c.id, c]));
}

async function loadProjects() {
  S.projects = await api('GET', '/api/projects');
}

async function openProject(id, keepHistory = false) {
  const p = await api('GET', `/api/projects/${id}`);
  setProject(p);
  if (!keepHistory) { S.history = []; S.future = []; }
  if (!S.sel || S.sel.p >= p.pages.length) S.sel = { p: 0, s: 0 };
  renderEditor();
}

function setProject(p) {
  S.project = p;
  S.geo = p.geometry;
  if (S.info && S.settings) renderSwitches();  // Abstand im Umschalter hängt vom Papier ab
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
  renderSideLib();
  renderPages();
  renderSummary();
  renderSlotPanel();
  renderProjectLayout();
}

function renderProjectSelect() {
  const sel = $('#project-select');
  sel.innerHTML = S.projects.map((p) => `<option value="${p.id}" ${p.id === S.project.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
  if (!S.projects.find((p) => p.id === S.project.id)) sel.insertAdjacentHTML('afterbegin', `<option value="${S.project.id}" selected>${esc(S.project.name)}</option>`);
}

function usageCounts() {
  const counts = {};
  flat().forEach((id) => { if (id) counts[id] = (counts[id] || 0) + 1; });
  return counts;
}

function filteredCards() {
  const f = S.filter.toLowerCase();
  return S.cards.filter((c) => !f || c.name.toLowerCase().includes(f) || (c.original_name || '').toLowerCase().includes(f));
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
  const b = S.showBleed ? slot.bleed : { l: 0, r: 0, t: 0, b: 0 };
  const l = Math.min(b.l, ax), r = Math.min(b.r, ax), t = Math.min(b.t, ay), bt = Math.min(b.b, ay);
  const v = { x: slot.x - l, y: slot.y - t, w: slot.w + l + r, h: slot.h + t + bt, iw: imgW, ih: imgH, rot };
  // runde Ecken (Modus „Schmal“): Kartenradius + Bleed, konzentrisch zur Kartenecke
  v.rad = slot.corner_radius > 0 ? slot.corner_radius + Math.min(l, r, t, bt) : 0;
  // Bild so platzieren, dass sein Mittelpunkt auf der Slotmitte liegt (dann ggf. drehen)
  v.ix = slot.x + slot.w / 2 - v.x - imgW / 2;
  v.iy = slot.y + slot.h / 2 - v.y - imgH / 2;
  return v;
}

function renderPages() {
  const k = pxPerMm();
  const g = S.geo;
  const lay = S.project.layout;
  const W = g.page_w * k, H = g.page_h * k;
  const html = S.project.pages.map((page, pi) => {
    const filled = page.filter(Boolean).length;
    let inner = '';
    g.slots.forEach((slot, si) => {
      const id = page[si];
      const card = id ? S.cardMap[id] : null;
      if (card) {
        const v = visRect(slot, card);
        inner += `<div class="slot-img" style="left:${v.x * k}px;top:${v.y * k}px;width:${v.w * k}px;height:${v.h * k}px;border-radius:${v.rad * k}px">
          <img src="${card.thumb}" draggable="false" style="left:${v.ix * k}px;top:${v.iy * k}px;width:${v.iw * k}px;height:${v.ih * k}px${v.rot ? ';transform:rotate(-90deg)' : ''}"></div>`;
      }
      const sel = S.sel && S.sel.p === pi && S.sel.s === si ? 'sel' : '';
      const low = card && card.dpi < 300 ? `<span class="lowdpi" title="Effektive Auflösung">${card.dpi} DPI</span>` : '';
      inner += `<div class="slot-hit ${card ? '' : 'empty'} ${sel}" data-p="${pi}" data-s="${si}" draggable="${card ? 'true' : 'false'}"
        style="left:${slot.x * k}px;top:${slot.y * k}px;width:${slot.w * k}px;height:${slot.h * k}px">
        ${card ? `<div class="lbl">${si + 1} · ${esc(card.name)}</div>${low}` : (id ? '<small>fehlt</small>' : si + 1)}</div>`;
    });
    // Schnittmarken (wie im PDF) und optionale Schnittlinien
    if (lay.cut_marks && !lay.hide_cut_marks) {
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
    if (S.showCuts) {
      g.cuts_x.forEach((x) => { inner += `<div class="cutline v" style="left:${x * k}px;top:0;height:${H}px"></div>`; });
      g.cuts_y.forEach((y) => { inner += `<div class="cutline h" style="top:${y * k}px;left:0;width:${W}px"></div>`; });
    }
    return `<div class="page-wrap">
      <div class="page-head"><b>Seite ${pi + 1}</b><span class="muted">${filled}/${page.length}</span>
        <button class="btn" data-page-act="up" data-p="${pi}" title="Nach vorne">↑</button>
        <button class="btn" data-page-act="down" data-p="${pi}" title="Nach hinten">↓</button>
        <button class="btn" data-page-act="dup" data-p="${pi}" title="Seite duplizieren">⧉</button>
        <button class="btn" data-page-act="clear" data-p="${pi}" title="Seite leeren">⌫</button>
        <button class="btn" data-page-act="del" data-p="${pi}" title="Seite löschen">🗑</button></div>
      <div class="page ${S.sel && S.sel.p === pi ? 'current' : ''}" style="width:${W}px;height:${H}px" data-page="${pi}">${inner}</div></div>`;
  }).join('');
  $('#pages').innerHTML = html + `<div class="page-wrap"><div class="page-head"><b>&nbsp;</b></div>
    <button class="btn" data-action="add-page" style="width:${W}px;height:${H}px;border-style:dashed;font-size:16px;color:var(--muted)">+ Seite hinzufügen</button></div>`;
}

function renderSummary() {
  const n = flat().filter(Boolean).length;
  const g = S.geo;
  const lay = S.project.layout;
  let warn = g.fits ? '' : '<div class="alert warn wide">Raster + Bleed passt nicht aufs Papier!</div>';
  if (g.fits && !g.printable) warn += '<div class="alert warn wide">Karten reichen in den nicht bedruckbaren Rand (oben 3, unten 5, seitlich 3,4 mm). Randlos drucken oder Karten quer stellen.</div>';
  const paperTxt = `${esc(S.info.paper_labels[lay.paper] || lay.paper)}${lay.borderless ? ' · randlos' : ''}${lay.rotate_cards ? ' · quer' : ''}`;
  $('#project-summary').innerHTML = `
    <div class="k"><b>${n}</b><span>Karten</span></div>
    <div class="k"><b>${S.project.pages.length}</b><span>Seiten</span></div>
    <div class="k"><b>${g.cols}×${g.rows}</b><span>Raster</span></div>
    <div class="k"><b>${g.num_cuts}</b><span>Schnitte / Bogen</span></div>
    <div class="k wide"><span>Papier</span> <b style="font-size:14px">${paperTxt}</b></div>
    <div class="k wide"><span>Kartengröße</span> <b style="font-size:14px">${fmt(lay.card_w)} × ${fmt(lay.card_h)} mm</b></div>${warn}`;
}

function renderSlotPanel() {
  const box = $('#slot-panel');
  if (!S.sel || !S.project.pages[S.sel.p]) { box.innerHTML = '<div class="muted">Kein Slot gewählt</div>'; return; }
  const id = S.project.pages[S.sel.p][S.sel.s];
  const card = id ? S.cardMap[id] : null;
  const head = `<div class="muted" style="margin-bottom:6px">Seite ${S.sel.p + 1} · Slot ${S.sel.s + 1}</div>`;
  if (!card) {
    box.innerHTML = head + '<div class="hint">Leerer Slot. Karte links anklicken, um sie hier einzusetzen (danach springt die Auswahl automatisch weiter).</div>';
    return;
  }
  const warns = [...cardWarnings(card), ...cardNotes(card)].map((w) => `<span class="badge ${w.cls}">${esc(w.text)}</span>`).join(' ');
  box.innerHTML = head + `<div class="slotinfo">${thumbHTML(card)}<div class="meta"><b>${esc(card.name)}</b>
      ${card.w}×${card.h}px · ${card.dpi} DPI<br>Padding: ${esc(S.info.bleed_modes[card.bleed_mode] || card.bleed_mode)}<br>${warns}</div></div>
    <div class="btn-col" style="margin-top:8px">
      <div class="btn-row"><button class="btn small" data-slot-act="dup">Duplizieren</button><button class="btn small" data-slot-act="fill">Seite füllen</button></div>
      <div class="btn-row"><button class="btn small" data-slot-act="edit">Bild-Einstellungen</button><button class="btn small danger-ghost" data-slot-act="clear">Leeren</button></div>
    </div>`;
}

// ------------------------------------------------------------------ Layout-Formular (Projekt & Standard)
function layoutFormHTML(l, prefix) {
  const num = (key, label, step = 0.1, unit = 'mm', note = '') => `
    <label for="${prefix}-${key}">${label}</label>
    <div class="unit"><input type="number" id="${prefix}-${key}" data-key="${key}" step="${step}" value="${l[key]}"> ${unit}</div>
    ${note ? `<div class="note">${note}</div>` : ''}`;
  const chk = (key, label) => `<label class="chk full"><input type="checkbox" data-key="${key}" ${l[key] ? 'checked' : ''}> ${label}</label>`;
  return `<div class="form" data-layout-form="${prefix}">
    <h4>Papier & Karten</h4>
    <div class="full btn-row" style="flex-wrap:wrap">${Object.entries(S.info.presets).map(([k, p]) => `<button type="button" class="btn small" data-preset="${k}">${esc(p.label)}</button>`).join('')}</div>
    <label>Papier</label><select data-key="paper">${S.info.papers.map((p) => `<option value="${p}" ${p === l.paper ? 'selected' : ''}>${esc(S.info.paper_labels[p] || p)}</option>`).join('')}</select>
    ${chk('borderless', 'Randlos drucken')}
    <div class="note">Randlos nur für Fotopapier sinnvoll (13×18: 2×2 Karten). Dafür ein eigenes Kalibrierprofil anlegen – randlos kann der Drucker minimal vergrößern.</div>
    ${chk('rotate_cards', 'Karten quer (90° gedreht) platzieren')}
    ${num('card_w', 'Kartenbreite')}
    ${num('card_h', 'Kartenhöhe', 0.1, 'mm', 'Original Magic: 63 × 88 mm')}
    ${num('cols', 'Spalten', 1, '', '')}
    ${num('rows', 'Zeilen', 1, '', '0 = automatisch (A4 → 3 × 3)')}
    <label>Abstand</label><div><b>${esc(spacingLabel())}</b>${S.geo ? ` <span class="muted">(${gapText(S.geo.gap_x, S.geo.gap_y)})</span>` : ''}</div>
    <div class="note">Wird oben in der Navbar umgeschaltet und gilt für alle Projekte. Nahtlos = Karten stoßen aneinander (8 Schnitte). Maximaler Abstand = Blatt in gleich große Felder geteilt, jede Karte mittig – zwischen den Karten doppelt so viel Platz wie zum Blattrand. Schmal = 2,4 mm waagerecht (1,6 mm weiß zwischen den Bildern) / 9,6 mm senkrecht, nur 0,4 mm Bleed (auch außen, um die runden Ecken herum), ohne Schnittmarken, A4: 3 × 3 Karten.</div>
    <h4>Bleed & Position</h4>
    ${num('outer_bleed', 'Außen-Bleed', 0.1, 'mm', 'Bild ragt an den Außenkanten so weit über die Schnittlinie.')}
    ${num('synthetic_bleed', 'Künstl. Bleed', 0.1, 'mm', 'Für Bilder ohne Padding (Randpixel werden verlängert).')}
    ${num('offset_x', 'Raster-Versatz X')}
    ${num('offset_y', 'Raster-Versatz Y', 0.1, 'mm', 'Bewusste Verschiebung. Druckerfehler bitte über „Kalibrierung“ ausgleichen.')}
    <h4>Schnittmarken & Ausgabe</h4>
    ${chk('cut_marks', 'Schnittmarken im Rand drucken')}
    ${l.hide_cut_marks ? '<div class="note">Im Abstand-Modus „Schmal“ werden keine Schnittmarken gedruckt.</div>' : ''}
    ${num('cut_mark_len', 'Markenlänge', 0.5, 'mm', '0 = bis zum Blattrand (ideal für Schneidemaschinen)')}
    ${num('cut_mark_width', 'Linienstärke', 0.05)}
    ${num('cut_mark_gap', 'Abstand z. Bild', 0.1)}
    ${chk('page_label', 'Projektname/Seitenzahl in den Rand drucken')}
    <label>Bildqualität</label><select data-key="quality">
      <option value="high" ${l.quality === 'high' ? 'selected' : ''}>Hoch (max. 1200 DPI, JPEG 95)</option>
      <option value="original" ${l.quality === 'original' ? 'selected' : ''}>Original (verlustfrei, große PDFs)</option>
      <option value="standard" ${l.quality === 'standard' ? 'selected' : ''}>Standard (max. 600 DPI, kleiner)</option>
    </select></div>`;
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

function renderProjectLayout() {
  const box = $('#project-layout');
  if (box.contains(document.activeElement)) return; // nicht während der Eingabe neu zeichnen
  box.innerHTML = layoutFormHTML(S.project.layout, 'pl');
}

let layoutTimer = null;
function onProjectLayoutChange() {
  clearTimeout(layoutTimer);
  layoutTimer = setTimeout(async () => {
    const layout = readLayoutForm($('#project-layout'));
    await flushSave();
    const p = await guard(() => api('PUT', `/api/projects/${S.project.id}`, { layout }));
    if (p) {
      setProject(p);
      if (S.sel && S.sel.s >= S.geo.slots.length) S.sel = { p: 0, s: 0 };
      renderPages(); renderSummary(); renderSlotPanel();
    }
  }, 350);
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
    if (s) { S.sel = s; renderPages(); renderSlotPanel(); }
  });
  pages.addEventListener('dblclick', (e) => {
    const s = slotFromEl(e.target);
    if (s) { const id = S.project.pages[s.p][s.s]; if (id) openCardDetail(id); }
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
      mutate((pg) => { pg[to.p][to.s] = cardId; });
    } else {
      const [fp, fs] = from.split(':').map(Number);
      if (fp === to.p && fs === to.s) return;
      mutate((pg) => {
        const a = pg[fp][fs];
        if (e.altKey || e.ctrlKey) pg[to.p][to.s] = a;
        else { pg[fp][fs] = pg[to.p][to.s]; pg[to.p][to.s] = a; }
      });
    }
    S.sel = to;
    renderPages(); renderSlotPanel();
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
    mutate((pg) => { pg[fp][fs] = null; });
  });

  $('#slot-panel').addEventListener('click', (e) => {
    const b = e.target.closest('[data-slot-act]');
    if (!b || !S.sel) return;
    const { p, s } = S.sel;
    const id = S.project.pages[p][s];
    if (b.dataset.slotAct === 'clear') mutate((pg) => { pg[p][s] = null; });
    if (b.dataset.slotAct === 'dup') duplicateSlot(p, s);
    if (b.dataset.slotAct === 'fill') mutate((pg) => { pg[p] = pg[p].map(() => id); });
    if (b.dataset.slotAct === 'edit') openCardDetail(id);
  });

  $('#project-layout').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-preset]');
    if (!b) return;
    await flushSave();
    const preset = S.info.presets[b.dataset.preset];
    const p = await guard(() => api('PUT', `/api/projects/${S.project.id}`, { layout: preset.layout }));
    if (p) { b.blur(); setProject(p); S.sel = { p: 0, s: 0 }; renderEditor(); toast(`Layout: ${preset.label}`, 'ok'); }
  });
  $('#project-layout').addEventListener('input', onProjectLayoutChange);
  $('#project-layout').addEventListener('change', onProjectLayoutChange);
  $('#project-select').addEventListener('change', async (e) => { await flushSave(); openProject(e.target.value); });
  $('#lib-search').addEventListener('input', (e) => { S.filter = e.target.value; renderSideLib(); });
  $('#toggle-cuts').addEventListener('change', (e) => { S.showCuts = e.target.checked; lsSet('showCuts', S.showCuts ? '1' : '0'); renderPages(); });
  $('#toggle-bleed').addEventListener('change', (e) => { S.showBleed = e.target.checked; lsSet('showBleed', S.showBleed ? '1' : '0'); renderPages(); });
  $('#zoom').addEventListener('input', (e) => { S.zoom = +e.target.value; lsSet('zoom', S.zoom); renderPages(); });

  document.addEventListener('keydown', (e) => {
    if (S.view !== 'editor' || $('.modal-bg')) return;
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    const ctrl = e.ctrlKey || e.metaKey;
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
      renderPages(); renderSlotPanel();
      const el = $(`.slot-hit[data-p="${S.sel.p}"][data-s="${S.sel.s}"]`);
      if (el) el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      return;
    }
    const { p, s } = S.sel;
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); mutate((pg) => { pg[p][s] = null; }); }
    if (ctrl && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicateSlot(p, s); }
    if (ctrl && e.key.toLowerCase() === 'c') { S.clipboard = S.project.pages[p][s]; if (S.clipboard) toast('Karte kopiert'); }
    if (ctrl && e.key.toLowerCase() === 'v' && S.clipboard) { e.preventDefault(); placeInSelected(S.clipboard); }
  });
}

function pageAction(act, pi) {
  const per = S.geo.slots.length;
  if (act === 'up' && pi > 0) mutate((pg) => { [pg[pi - 1], pg[pi]] = [pg[pi], pg[pi - 1]]; });
  if (act === 'down' && pi < S.project.pages.length - 1) mutate((pg) => { [pg[pi + 1], pg[pi]] = [pg[pi], pg[pi + 1]]; });
  if (act === 'dup') mutate((pg) => { pg.splice(pi + 1, 0, [...pg[pi]]); });
  if (act === 'clear') mutate((pg) => { pg[pi] = Array(per).fill(null); });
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
      <label>Eigene Breite</label><div class="unit"><input type="number" id="cd-mm" step="0.05" value="${c.bleed_mm ?? 3}"> mm pro Seite</div>
      <label>Drehung</label><select id="cd-rot">${[0, 90, 180, 270].map((r) => `<option value="${r}" ${r === c.rotation ? 'selected' : ''}>${r}°</option>`).join('')}</select>
      <label class="chk full"><input type="checkbox" id="cd-corners" ${c.fill_corners ? 'checked' : ''}> Transparente (runde) Ecken mit Randfarbe füllen</label>
      <label>Künstl. Bleed</label><select id="cd-fill"><option value="edge" ${c.bleed_fill !== 'mirror' ? 'selected' : ''}>Randpixel verlängern</option><option value="mirror" ${c.bleed_fill === 'mirror' ? 'selected' : ''}>Spiegeln</option></select>
      <div class="note">Gilt nur für Bilder ohne Padding.</div>
      <label>Wasserzeichen</label><select id="cd-wm">${Object.entries(S.info.watermark_modes).map(([k, v]) => `<option value="${k}" ${k === (c.watermark || 'auto') ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
      <div class="note">Schrift/Logos im schwarzen Rand unten rechts (z.B. „mpcautofill.com“, „Playtest Card – Not For Sale“).
        ${c.watermark_box ? '<b>Erkannt und geschwärzt</b> (rot markiert).' : (c.watermark === 'off' ? 'Aus.' : 'Nichts erkannt.')}</div>
      <div class="full muted" style="font-size:12px;line-height:1.6">
        Datei: ${esc(c.original_name)}<br>${c.w} × ${c.h} px · effektiv <b>${c.dpi} DPI</b><br>
        Seitenverhältnis spricht für: <b>${c.suggested_mode === 'none' ? 'ohne Padding' : 'mit Padding (MPC)'}</b><br>
        Erkannte Konvention: <b>${esc(c.detected_convention || '–')}</b> · ${c.detected_dpi || '?'} DPI (Achsen-Abweichung ${fmt(c.detected_mismatch_pct ?? 0, 3)} %)<br>
        Die gestrichelte Linie zeigt die spätere Schnittkante.</div>
    </div></div>`;
  modal({
    title: 'Bild-Einstellungen', body, wide: true,
    onOpen: (bg) => {
      const cut = $('#cd-cut', bg);
      const fx = c.fx || 0, fy = c.fy || 0;
      cut.style.left = `${fx * 100}%`; cut.style.right = `${fx * 100}%`;
      cut.style.top = `${fy * 100}%`; cut.style.bottom = `${fy * 100}%`;
      if (c.watermark_box) {
        const [x0, y0, x1, y1] = c.watermark_box;
        const m = document.createElement('div');
        m.className = 'wm-box';
        Object.assign(m.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
        $('#cd-prev', bg).appendChild(m);
      }
      const toggleMm = () => { $('#cd-mm', bg).disabled = $('#cd-mode', bg).value !== 'custom'; };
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
  const used = ids.filter((id) => flat().includes(id)).length;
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

function openUpload(preFiles = null) {
  const d = S.settings.upload_defaults;
  let files = preFiles ? [...preFiles] : [];
  const body = `
    <div class="dropzone" id="up-drop"><b>Dateien hierher ziehen</b> oder klicken<br><small>PNG, JPG, WEBP … oder ZIP-Archiv · auch ganze Ordner</small></div>
    <div style="display:flex;gap:8px;margin-top:8px">
      <button class="btn small" id="up-pick">Dateien wählen</button><button class="btn small" id="up-pick-dir">Ordner wählen</button>
      <span id="up-count" class="muted" style="margin-left:auto"></span></div>
    <input type="file" id="up-files" multiple accept="image/*,.zip" hidden>
    <input type="file" id="up-dir" webkitdirectory multiple hidden>
    <h4 style="margin:16px 0 4px">Haben die Bilder ein Padding (Bleed)?</h4>
    ${bleedRadioHTML(d.bleed_mode)}
    <div class="form" style="margin-top:12px">
      <label class="chk full"><input type="checkbox" id="up-corners" ${d.fill_corners ? 'checked' : ''}> Runde/transparente Ecken mit Randfarbe füllen</label>
      <label class="chk full"><input type="checkbox" id="up-rotate" ${d.auto_rotate ? 'checked' : ''}> Querformat-Bilder automatisch hochkant drehen</label>
      <label class="chk full"><input type="checkbox" id="up-wm" ${d.watermark !== 'off' ? 'checked' : ''}> Wasserzeichen im schwarzen Rand (unten rechts) automatisch schwärzen</label>
      <label class="chk full"><input type="checkbox" id="up-place" ${S.project ? 'checked' : ''}> Direkt ins Projekt „${esc(S.project ? S.project.name : '')}“ einfügen</label>
      <label>Anzahl je Karte</label><input type="number" id="up-qty" min="1" max="99" value="1">
    </div>
    <div class="progress" hidden id="up-prog"><div></div></div>`;
  modal({
    title: 'Karten hochladen', body,
    onOpen: (bg) => {
      const count = () => { $('#up-count', bg).textContent = files.length ? `${files.length} Datei(en) bereit` : ''; };
      count();
      const add = (list) => { files.push(...[...list].filter((f) => /\.(png|jpe?g|webp|bmp|tiff?|gif|zip)$/i.test(f.name))); count(); };
      const drop = $('#up-drop', bg);
      drop.onclick = () => $('#up-files', bg).click();
      $('#up-pick', bg).onclick = () => $('#up-files', bg).click();
      $('#up-pick-dir', bg).onclick = () => $('#up-dir', bg).click();
      $('#up-files', bg).onchange = (e) => add(e.target.files);
      $('#up-mm', bg).addEventListener('focus', () => { $('input[name=bleed][value=custom]', bg).checked = true; });
      $('#up-dir', bg).onchange = (e) => add(e.target.files);
      drop.addEventListener('dragover', (e) => { e.preventDefault(); e.stopPropagation(); drop.classList.add('over'); });
      drop.addEventListener('dragleave', () => drop.classList.remove('over'));
      drop.addEventListener('drop', async (e) => { e.preventDefault(); e.stopPropagation(); drop.classList.remove('over'); add(await filesFromDrop(e.dataTransfer)); });
    },
    buttons: [
      { label: 'Abbrechen' },
      {
        label: 'Hochladen', cls: 'primary', onClick: async (bg) => {
          if (!files.length) { toast('Keine Dateien ausgewählt'); return false; }
          const opts = {
            bleed_mode: $('input[name=bleed]:checked', bg).value,
            bleed_mm: $('#up-mm', bg).value,
            fill_corners: $('#up-corners', bg).checked,
            auto_rotate: $('#up-rotate', bg).checked,
            watermark: $('#up-wm', bg).checked ? 'auto' : 'off',
            project_id: $('#up-place', bg).checked && S.project ? S.project.id : '',
            quantity: $('#up-qty', bg).value || 1,
          };
          await uploadFiles(files, opts, $('#up-prog', bg));
          return true;
        },
      },
    ],
  });
}

async function filesFromDrop(dt) {
  // Unterstützt auch gezogene Ordner (webkitGetAsEntry)
  const items = [...(dt.items || [])].map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!items.length) return [...dt.files];
  const out = [];
  const walk = async (entry) => {
    if (entry.isFile) out.push(await new Promise((res, rej) => entry.file(res, rej)));
    else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do {
        batch = await new Promise((res) => reader.readEntries(res));
        for (const e of batch) await walk(e);
      } while (batch.length);
    }
  };
  for (const e of items) await walk(e);
  out.sort((a, b) => a.name.localeCompare(b.name, 'de', { numeric: true }));
  return out;
}

async function uploadFiles(files, opts, progEl) {
  await flushSave();
  const chunks = [];
  let cur = [], size = 0;
  for (const f of files) {
    if (cur.length && (cur.length >= 12 || size + f.size > 80e6)) { chunks.push(cur); cur = []; size = 0; }
    cur.push(f); size += f.size;
  }
  if (cur.length) chunks.push(cur);
  if (progEl) progEl.hidden = false;
  let added = 0, existing = 0, updated = 0, placed = 0;
  const errors = [];
  for (let i = 0; i < chunks.length; i++) {
    const fd = new FormData();
    chunks[i].forEach((f) => fd.append('files', f, f.webkitRelativePath || f.name));
    Object.entries(opts).forEach(([k, v]) => fd.append(k, v));
    try {
      const r = await api('POST', '/api/cards/upload', fd, true);
      added += r.added.length; existing += r.existing.length; updated += (r.updated || []).length; placed += r.placed; errors.push(...r.errors);
    } catch (e) { errors.push(e.message); }
    if (progEl) $('div', progEl).style.width = `${((i + 1) / chunks.length) * 100}%`;
  }
  await loadCards();
  if (S.project) await openProject(S.project.id, true);
  refreshView();
  toast(`${added} neu, ${existing} bereits vorhanden${updated ? ` (davon ${updated} mit neuen Padding-Einstellungen)` : ''}${placed ? `, ${placed} ins Projekt eingefügt` : ''}`, errors.length ? '' : 'ok', 6000);
  if (errors.length) toast(`Fehler: ${errors.slice(0, 3).join(' | ')}${errors.length > 3 ? ' …' : ''}`, 'bad', 10000);
}

// ------------------------------------------------------------------ MPC-Fill-Import
function openMpcImport() {
  modal({
    title: 'MPC-Fill-Bestellung importieren',
    body: `<p class="hint">Die XML-Datei aus MPC-Fill enthält Reihenfolge und Anzahl jeder Karte. Bilder werden über ihre Drive-ID im Dateinamen oder über den Namen zugeordnet – lade die Bilder also am besten vorher hoch.</p>
      <div class="form">
        <label>XML-Datei</label><input type="file" id="mx-file" accept=".xml,text/xml">
        <label class="chk full"><input type="checkbox" id="mx-replace" checked> Projektinhalt ersetzen (sonst anhängen)</label>
        <label class="chk full"><input type="checkbox" id="mx-dl"> Fehlende Bilder von Google Drive laden (benötigt Internet)</label>
        <label class="chk full"><input type="checkbox" id="mx-backs"> Individuelle Rückseiten (doppelseitige Karten) als eigene Karten anhängen</label>
      </div>`,
    buttons: [{ label: 'Abbrechen' }, {
      label: 'Importieren', cls: 'primary', onClick: async (bg) => {
        const f = $('#mx-file', bg).files[0];
        if (!f) { toast('Bitte XML-Datei wählen'); return false; }
        await flushSave();
        const fd = new FormData();
        fd.append('file', f);
        fd.append('replace', $('#mx-replace', bg).checked);
        fd.append('download_missing', $('#mx-dl', bg).checked);
        fd.append('include_backs', $('#mx-backs', bg).checked);
        const r = await guard(() => api('POST', `/api/projects/${S.project.id}/import-mpcfill`, fd, true));
        if (!r) return false;
        await loadCards();
        setProject(r.project);
        S.history = []; S.future = [];
        renderEditor();
        toast(`${r.placed} Karten platziert${r.downloaded.length ? `, ${r.downloaded.length} heruntergeladen` : ''}`, 'ok');
        if (r.missing.length) {
          modal({ title: 'Nicht gefundene Karten', body: `<p>Diese Karten aus der XML konnten keinem Bild zugeordnet werden:</p><ul>${r.missing.map((m) => `<li>${esc(m)}</li>`).join('')}</ul>`, buttons: [{ label: 'OK', cls: 'primary' }] });
        }
        return true;
      },
    }],
  });
}

// ------------------------------------------------------------------ PDF & Druck
function paperKey(lay) { return lay.paper + (lay.borderless ? '-randlos' : ''); }

function profileOptions(selected) {
  const profs = S.calib ? S.calib.profiles : [];
  return profs.map((p) => `<option value="${p.id}" ${p.id === selected ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
}

async function exportPdf(download) {
  await flushSave();
  const r = await guard(() => api('POST', `/api/projects/${S.project.id}/pdf`, { calibrated: S.settings.print.use_calibration, color_adjust: S.settings.print.color_in_pdf !== false, printer: curPrinter() }));
  if (!r) return;
  if (r.missing.length) toast(`${r.missing.length} Bild(er) fehlen`, 'bad');
  if (download) {
    const a = document.createElement('a');
    a.href = `${r.url}?download=1`; a.download = r.file; document.body.appendChild(a); a.click(); a.remove();
  } else window.open(r.url, '_blank');
  toast(`PDF erstellt: ${r.pages} Seite(n), ${r.cards} Karten${S.settings.print.use_calibration ? ' (kalibriert)' : ''}${r.color_profile ? ` · Farbprofil ${r.color_profile}` : ''}`, 'ok');
}

async function openPrintDialog() {
  await flushSave();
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
  const optSel = (key) => {
    const o = pr.options.find((x) => x.key === key);
    if (!o) return '';
    const none = key === 'PageSize' && !pr.effective[key] ? '<option value="" selected>– bitte wählen –</option>' : '';
    const lock = key === 'ColorModel' && pr.monochrome ? ' disabled title="Laserdrucker: nur Schwarz (kein Farbtoner)"' : '';
    return `<label>${esc(o.label)}</label><select data-opt="${key}"${lock}>${none}${o.choices.map((c) => `<option value="${esc(c.value)}" ${pr.effective[key] === c.value ? 'selected' : ''}>${esc(c.label)}${pr.recommended[key] === c.value ? ' ★' : ''}</option>`).join('')}</select>`;
  };
  // Kalibrierprofil passend zum Papier vorwählen (z.B. "13x18-randlos"), sonst das aktive
  const matching = S.calib ? S.calib.profiles.find((p) => p.paper === pkey) : null;
  const profActive = matching ? matching.id : (S.calib ? S.calib.active : 'default');
  if (ready && !pr.effective.PageSize) warn += `<div class="alert bad">Der Drucker meldet keine Seitengröße für ${esc(S.info.paper_labels[lay.paper] || lay.paper)}${lay.borderless ? ' randlos' : ''}. Bitte unten manuell wählen.</div>`;
  const pc = pr.paper_check;
  const paperName = esc(S.info.paper_labels[lay.paper] || lay.paper);
  if (pc && pc.known && !pc.match) {
    warn += `<div class="alert bad"><b>Papier passt nicht:</b> Der Drucker meldet als eingelegt <b>${pc.loaded.map((m) => `${esc(m.name)} (${fmt(m.w)} × ${fmt(m.h)} mm)`).join(', ')}</b>, das Layout braucht ${paperName}.
      Beim Einlegen am Drucker-Display Papiergröße passend einstellen (13×18 = „2L/5x7“) – sonst meldet der Drucker „falsches Papierformat“.</div>`;
  } else if (pc && pc.known) {
    warn += `<div class="alert ok">Laut Drucker eingelegt: ${pc.loaded.map((m) => esc(m.name)).join(', ')} ✓</div>`;
  }
  if (!matching && pkey !== 'A4') warn += `<div class="alert info">Noch kein Kalibrierprofil für „${esc(pkey)}“. Tipp: unter Kalibrierung eins für dieses Papier anlegen.</div>`;
  const body = `${warn}
    <div class="form">
      <label>Seiten</label>
      <div class="radio-list" style="margin:0">
        <label><input type="radio" name="pr-pages" value="" checked> Alle (${S.project.pages.length})</label>
        <label><input type="radio" name="pr-pages" value="${curPage}"> Aktuelle Seite (${curPage})</label>
        <label><input type="radio" name="pr-pages" value="custom"> Auswahl <input type="text" id="pr-custom" placeholder="z.B. 1-3,5" style="width:120px"></label>
      </div>
      <label>Kopien</label><input type="number" id="pr-copies" min="1" max="99" value="1">
      <label>Kalibrierung</label><select id="pr-profile">${profileOptions(profActive)}</select>
      ${optSel('MediaType')}${optSel('cupsPrintQuality')}${optSel('InputSlot')}${optSel('ColorModel')}${optSel('PageSize')}
      ${pr.monochrome ? '<div class="alert info">Laserdrucker: Druck <b>nur in Schwarz/Graustufen</b> – es wird kein Farbtoner verwendet.</div>' : ''}
      ${(pr.color_profiles || []).length > 1 ? `<label>Farbprofil</label><select id="pr-color">${pr.color_profiles.map((cp) => `<option value="${esc(cp.id)}" ${cp.id === pr.color_active ? 'selected' : ''}>${esc(cp.name)}${colorDesc(cp.values) ? ` (${esc(colorDesc(cp.values))})` : ''}</option>`).join('')}</select>` : ''}
      <div class="note">★ = empfohlen: ${isFoil() ? 'Papiertyp wie am Drucker eingestellt' : 'Glossy II'}, hohe Qualität, Seitengröße passend zum Layout (${esc(S.info.paper_labels[lay.paper] || lay.paper)}${lay.borderless ? ', <b>randlos</b>' : ', mit Rand'}). Gedruckt wird immer 1:1 ohne Skalierung.</div>
      <label class="chk full"><input type="checkbox" id="pr-remember"> Papier-/Qualitätsoptionen als Standard merken</label>
    </div>`;
  modal({
    title: `Drucken: ${S.project.name} → ${printerLabel()}${isFoil() ? ' (Folieren)' : ''}`, body,
    buttons: [
      { label: 'Abbrechen' },
      { label: 'Nur PDF erzeugen', onClick: async (bg) => { const p = collect(bg); const r = await guard(() => api('POST', `/api/projects/${S.project.id}/pdf`, p)); if (r) window.open(r.url, '_blank'); return !!r; } },
      {
        label: '🖨 Drucken', cls: 'primary', onClick: async (bg) => {
          if (!ready) { toast('Drucker nicht bereit', 'bad'); return false; }
          const p = collect(bg);
          if ($('#pr-remember', bg).checked) await api('POST', '/api/printer/options', { options: p.options, printer: curPrinter() });
          const r = await guard(() => api('POST', `/api/projects/${S.project.id}/print`, p));
          if (!r) return false;
          toast(`Druckauftrag ${r.job} an ${r.printer_label} gesendet (${r.pages} Seite(n), ${r.cards} Karten${r.color_profile ? `, Farbprofil ${r.color_profile}` : ''})`, 'ok', 7000);
          refreshPrinterPill();
          return true;
        },
      },
    ],
  });
  function collect(bg) {
    let pages = $('input[name=pr-pages]:checked', bg).value;
    if (pages === 'custom') pages = $('#pr-custom', bg).value;
    const options = {};
    $$('[data-opt]', bg).forEach((s) => { if (s.value) options[s.dataset.opt] = s.value; });
    const prof = $('#pr-profile', bg).value;
    const col = $('#pr-color', bg);
    return { pages, copies: Number($('#pr-copies', bg).value) || 1, profile_id: prof, calibrated: true, options, printer: curPrinter(), color_profile_id: col ? col.value : undefined };
  }
}

// ------------------------------------------------------------------ Drucker-Ansicht
async function renderPrinter() {
  const pr = await guard(() => api('GET', `/api/printer?printer=${curPrinter()}`));
  if (!pr) return;
  S.printer = pr;
  updatePrinterPill(pr);
  const a = pr.attributes;
  let alerts = '';
  if (!pr.configured) alerts += `<div class="alert bad">${esc(pr.label)} ist nicht konfiguriert. In der Datei <code>.env</code> neben der <code>docker-compose.yml</code> z.B. <code>${envVar()}=${isFoil() ? '192.168.2.51' : '192.168.1.130'}</code> setzen und <code>docker compose up -d</code> ausführen.</div>`;
  else if (!pr.cups) alerts += '<div class="alert warn">CUPS ist nicht verfügbar (App läuft außerhalb des Containers?). Drucken ist deaktiviert, PDFs funktionieren.</div>';
  if (pr.error) alerts += `<div class="alert bad">${esc(pr.error)}</div>`;
  if (pr.attributes_error) alerts += `<div class="alert warn">${esc(pr.attributes_error)}</div>`;
  if (a && a.state_reasons.length) alerts += `<div class="alert warn">Drucker meldet: ${a.state_reasons.map(esc).join(', ')}${a.state_message ? ` – ${esc(a.state_message)}` : ''}</div>`;
  const stateTxt = { idle: 'Bereit', processing: 'Druckt', stopped: 'Gestoppt', unknown: 'Unbekannt' };
  $('#printer-status').innerHTML = `<h2>Drucker: ${esc(pr.label)}${modeTag()}</h2>
    <div class="hint">Welcher Drucker hier gezeigt wird, bestimmt der Druckmodus oben in der Navbar (Normal = Inkjet, Folieren = Laserdrucker).</div>${alerts}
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
  const markers = a ? a.markers.filter((m) => m.type !== 'waste-ink' || true) : [];
  $('#printer-ink').innerHTML = `<h2>${pr.kind === 'laser' ? 'Toner' : 'Tinte'}</h2>${markers.length ? markers.map((m) => {
    const lvl = m.level < 0 ? null : m.level;
    const col = (m.color || '#888').split('#').filter(Boolean)[0];
    return `<div class="ink"><span>${esc(m.name)}</span><div class="bar"><div style="width:${lvl ?? 0}%;background:#${esc(col)}"></div></div><span>${lvl == null ? '?' : `${lvl}%`}</span></div>`;
  }).join('') : '<div class="muted">Keine Daten (Drucker nicht erreichbar?)</div>'}
    ${pr.kind === 'inkjet' ? '<div class="hint">Bei MegaTank-Druckern schätzt der Drucker den Füllstand – nachfüllen nach Sichtprüfung.</div>' : ''}`;
  renderColor(pr);

  if (!pr.options.length) {
    $('#printer-options').innerHTML = '<h2>Druckoptionen</h2><div class="muted">Verfügbar, sobald die Queue eingerichtet ist.</div>';
  } else {
    $('#printer-options').innerHTML = `<h2>Druckoptionen (Standard) – ${esc(pr.label)}</h2>
      ${pr.monochrome ? '<div class="alert info">Nur Schwarz/Graustufen – kein Farbtoner. (Ändern nur über <code>LASER_PRINT_COLOR=color</code> in der <code>.env</code>.)</div>' : ''}
      <div class="form">${pr.options.map((o) => `<label>${esc(o.label)}</label><select data-opt="${o.key}"${o.key === 'ColorModel' && pr.monochrome ? ' disabled' : ''}>
        ${o.choices.map((c) => `<option value="${esc(c.value)}" ${pr.effective[o.key] === c.value || (!(o.key in pr.effective) && o.default === c.value) ? 'selected' : ''}>${esc(c.label)}${pr.recommended[o.key] === c.value ? ' ★' : ''}</option>`).join('')}</select>`).join('')}
        <div class="note">★ = automatisch empfohlen. ${pr.kind === 'inkjet' ? 'Papiertyp passend zu „Photo Paper Plus Glossy II“' : 'Papiertyp bleibt beim Druckerstandard'}, Qualität „Hoch“. Skalierung ist immer aus (1:1).</div>
        <label class="chk full"><input type="checkbox" id="use-calib" ${S.settings.print.use_calibration ? 'checked' : ''}> PDF-Downloads ebenfalls mit Kalibrierung erzeugen</label>
      </div>
      <div class="btn-row"><button class="btn" data-action="printer-options-reset">Auf Empfehlung zurücksetzen</button><button class="btn primary" data-action="printer-options-save">Speichern</button></div>
      <div class="hint" style="margin-top:10px">Vom Drucker gemeldete Papiertypen (IPP): ${a ? esc(a.media_types.join(', ')) : '–'}</div>`;
  }
  renderJobs();
}

// ------------------------------------------------------------------ Farbanpassung (pro Drucker)
// Farbprofile je Drucker. Live-Vorschau: das Ausgangsbild kommt unverändert vom Server (gleiche
// Aufbereitung wie beim Druck), die Anpassung rechnet static/color.js – exakt dieselbe Formel.
const COLOR_SHORT = { cyan: 'C', magenta: 'M', yellow: 'Y', black: 'K', contrast_color: 'Kontrast Farbe', contrast_black: 'Kontrast K', shadows: 'Tiefen', saturation: 'Sättigung' };
const COLOR_SWATCH = {
  cyan: '#00a6d6', magenta: '#d6007e', yellow: '#f2d100', black: '#222',
  contrast_color: 'linear-gradient(135deg,#00a6d6,#d6007e,#f2d100)', contrast_black: 'linear-gradient(135deg,#fff,#222)',
  shadows: 'linear-gradient(90deg,#000,#777 60%,#fff)', saturation: 'linear-gradient(90deg,#999,#e33,#3b3,#33e)',
};
const COLOR_CROPS = { text: 'Textfeld (Lesbarkeit)', art: 'Artwork', center: 'Kartenmitte' };
const CP = { src: null, key: '', frame: 0, original: false, loading: 0 };

function colorDesc(c) {
  return Object.entries(c || {}).filter(([, v]) => v).map(([k, v]) => `${COLOR_SHORT[k] || k} ${v > 0 ? '+' : ''}${v} %`).join(', ');
}

function colorActive() {
  const pr = S.printer || {};
  return (pr.color_profiles || []).find((p) => p.id === pr.color_active) || { id: 'original', name: 'Original', values: {} };
}

// Antwort von /api/printer/color in den Druckerzustand übernehmen
function applyColorState(r) {
  if (!r || !S.printer) return;
  ['color', 'color_active', 'color_profiles', 'color_params', 'color_groups', 'color_test'].forEach((k) => { if (k in r) S.printer[k] = r[k]; });
}

function readColorForm() {
  const c = { ...((S.printer && S.printer.color) || {}) };
  $$('#printer-color [data-color]').forEach((el) => { c[el.dataset.color] = Number(el.value) || 0; });
  return c;
}

function colorDirty() {
  const c = readColorForm();
  const saved = (S.printer && S.printer.color) || {};
  return Object.keys(c).some((k) => (saved[k] || 0) !== (c[k] || 0));
}

function updateColorUi() {
  const box = $('#printer-color');
  if (!box || !$('#color-dirty', box)) return;
  const c = readColorForm();
  $$('[data-color-val]', box).forEach((el) => { const v = c[el.dataset.colorVal] || 0; el.textContent = `${v > 0 ? '+' : ''}${v} %`; });
  const dirty = colorDirty();
  const badge = $('#color-dirty', box);
  badge.textContent = dirty ? 'nicht gespeichert' : 'gespeichert';
  badge.className = `badge ${dirty ? 'warn' : 'ok'}`;
  scheduleColorDraw();
}

function scheduleColorDraw() {
  if (CP.frame) return;
  CP.frame = requestAnimationFrame(() => { CP.frame = 0; drawColorPreview(); });
}

function drawColorPreview() {
  const cv = $('#color-canvas');
  if (!cv || !CP.src) return;
  const { width, height, data } = CP.src;
  if (cv.width !== width || cv.height !== height) { cv.width = width; cv.height = height; }
  const ctx = cv.getContext('2d');
  const out = ctx.createImageData(width, height);
  const adj = CP.original ? {} : readColorForm();
  window.ColorAdjust.applyImageData(data, out.data, adj, !!(S.printer && S.printer.monochrome));
  ctx.putImageData(out, 0, 0);
  $('#color-cmp-label').textContent = CP.original ? 'Original (ohne Anpassung)' : 'Mit Anpassung';
}

// Ausgangsbild in Bildschirmauflösung laden (Breite × devicePixelRatio, damit es scharf ist)
function loadColorSource() {
  const cv = $('#color-canvas');
  if (!cv) return;
  const card = $('#color-src').value;
  const width = Math.min(1600, Math.max(240, Math.round(cv.parentElement.clientWidth * (window.devicePixelRatio || 1))));
  const key = `${card}|${width}`;
  if (key === CP.key && CP.src) { scheduleColorDraw(); return; }
  CP.key = key;
  const token = ++CP.loading;
  $('#color-cmp-label').textContent = 'lädt…';
  const img = new Image();
  img.onload = () => {
    if (token !== CP.loading) return;
    const off = document.createElement('canvas');
    off.width = img.naturalWidth; off.height = img.naturalHeight;
    const octx = off.getContext('2d', { willReadFrequently: true });
    octx.drawImage(img, 0, 0);
    CP.src = octx.getImageData(0, 0, off.width, off.height);
    drawColorPreview();
  };
  img.onerror = () => { if (token === CP.loading) $('#color-cmp-label').textContent = 'Vorschau konnte nicht geladen werden'; };
  img.src = `/api/printer/color/source?width=${width}${card ? `&card=${encodeURIComponent(card)}` : ''}`;
}

function colorSlider(pr, k) {
  const p = pr.color_params[k];
  return `<label for="col-${k}" title="Doppelklick auf den Regler setzt auf 0"><span class="swatch" style="background:${COLOR_SWATCH[k] || '#888'}"></span>${esc(p.label)}</label>
      <input type="range" id="col-${k}" data-color="${k}" min="${p.min}" max="${p.max}" step="1" value="${pr.color[k] || 0}">
      <span class="color-val" data-color-val="${k}"></span>`;
}

const COLOR_GROUP_HINT = {
  tone: '(Tiefen: nur Dunkles dunkler, Helles bleibt – Sättigung: kräftigere Farben, ohne dunkler zu werden)',
  strength: '(einzelne Farbbestandteile, wirkt vor allem auf helle und mittlere Töne)',
  contrast: '(S-Kurve um 50 %: + = Helles heller, Dunkles dunkler)',
};

function renderColor(pr) {
  const box = $('#printer-color');
  if (!box || !pr.color_params) return;
  const keys = Object.keys(pr.color_params);
  const groups = Object.entries(pr.color_groups || {}).map(([g, label]) => ({ g, label, keys: keys.filter((k) => pr.color_params[k].group === g) })).filter((x) => x.keys.length);
  const ids = S.project ? [...new Set(S.project.pages.flat().filter((id) => id && S.cardMap && S.cardMap[id]))] : [];
  const prev = $('#color-src') ? $('#color-src').value : null;
  const sel = prev !== null && (prev === '' || ids.includes(prev)) ? prev : (ids[0] || '');
  const pdf = S.settings.print.color_in_pdf !== false;
  const act = colorActive();
  const orig = act.id === 'original';
  const lt = pr.color_test;
  box.innerHTML = `<h2>Farbprofile – ${esc(pr.label)} <span id="color-dirty" class="badge"></span></h2>
    <div class="color-prof-row">
      <label for="color-prof">Aktives Profil</label>
      <select id="color-prof">${(pr.color_profiles || []).map((p) => `<option value="${esc(p.id)}" ${p.id === act.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>
      <button class="btn small" data-action="printer-color-new" title="Neues Profil mit den aktuellen Reglerwerten">Neu…</button>
      <button class="btn small" data-action="printer-color-rename" ${orig ? 'disabled' : ''}>Umbenennen</button>
      <button class="btn small danger-ghost" data-action="printer-color-delete" ${orig ? 'disabled' : ''}>Löschen</button>
    </div>
    <div class="hint">Das aktive Profil gilt für alle Drucke auf <b>${esc(pr.label)}</b>; im Druckdialog lässt sich pro Auftrag ein anderes wählen.
      Die Anpassung wird auf die Kartenbilder angewendet, Papierweiß und volles Schwarz bleiben unverändert.
      ${pr.monochrome ? 'Laserdrucker: nur Schwarz – mehr <b>Schwarz</b> = mehr Toner.' : ''}
      ${orig ? '<br><b>„Original“</b> ist fest eingebaut: Regler zum Ausprobieren verschieben, dann <i>Als neues Profil…</i> speichern.' : ''}</div>
    ${groups.map(({ g, label, keys: ks }) => `<div class="color-group">${esc(label)} <span class="muted">${COLOR_GROUP_HINT[g] || ''}</span></div>
      <div class="color-sliders">${ks.map((k) => colorSlider(pr, k)).join('')}</div>`).join('')}
    <div class="color-test-box">
      <b>Testblatt A6</b> <span class="muted">– 3 × 3 Varianten einer Karte in Originalgröße plus Farbkeile, z.B. für Holo-/Foilpapier.</span>
      <div class="btn-row" style="margin-top:6px"><button class="btn small" data-action="printer-color-test">Testblatt erstellen…</button></div>
      ${lt ? `<div class="color-test-last">Letzter Test: <b>${esc(lt.title)}</b> <span class="muted">(${esc(lt.time)})</span><br>
        Testergebnis übernehmen: Variante <input type="text" id="color-test-code" maxlength="2" placeholder="B2" style="width:52px">
        <button class="btn small" data-action="printer-color-apply-test">Übernehmen</button>
        <span class="muted">setzt die Regler – danach speichern</span></div>` : ''}
    </div>
    <div class="color-preview-bar">
      <select id="color-src">
        <option value="" ${sel === '' ? 'selected' : ''}>Farbtafel (C, M, Y, K, R, G, B, Farbkreis)</option>
        ${ids.map((id) => `<option value="${esc(id)}" ${id === sel ? 'selected' : ''}>${esc(S.cardMap[id].name || id)}</option>`).join('')}
      </select>
      <button class="btn small" id="color-hold" title="Gedrückt halten: Original anzeigen">Vorher (halten)</button>
    </div>
    <div class="color-stage"><canvas id="color-canvas"></canvas><div id="color-cmp-label" class="color-cmp-label"></div></div>
    <label class="chk"><input type="checkbox" id="color-pdf" ${pdf ? 'checked' : ''}> PDF-Downloads ebenfalls mit dem aktiven Farbprofil erzeugen</label>
    <div class="note">Die Vorschau rechnet exakt wie der Druck (gleiches Ausgangsbild, gleiche Formel)${pr.monochrome ? ', in Graustufen wie der Laserdrucker' : ''}.
      Wie Tinte auf dem Papier wirkt, zeigt nur ein Testdruck. Das Profil steht in der Seitenbeschriftung.</div>
    <div class="btn-row">
      <button class="btn" data-action="printer-color-reset">Alle auf 0</button>
      <button class="btn" data-action="printer-color-new">Als neues Profil…</button>
      <button class="btn primary" data-action="printer-color-save">${orig ? 'Als neues Profil speichern…' : 'Profil speichern'}</button>
    </div>`;
  box.oninput = (e) => { if (e.target.matches('[data-color]')) updateColorUi(); };
  box.ondblclick = (e) => { if (e.target.matches('[data-color]')) { e.target.value = 0; updateColorUi(); } };
  $('#color-src', box).onchange = loadColorSource;
  $('#color-prof', box).onchange = async (e) => {
    if (colorDirty() && !(await confirmBox('Profil wechseln', 'Die Regler haben ungespeicherte Änderungen. Verwerfen und Profil wechseln?', 'Verwerfen'))) {
      e.target.value = colorActive().id;
      return;
    }
    const r = await guard(() => api('POST', '/api/printer/color/active', { printer: curPrinter(), profile_id: e.target.value }));
    applyColorState(r);
    renderColor(S.printer);
  };
  const code = $('#color-test-code', box);
  if (code) code.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); ACTIONS['printer-color-apply-test'](); } };
  const hold = $('#color-hold', box);
  const show = (v) => (e) => { e.preventDefault(); CP.original = v; scheduleColorDraw(); };
  hold.onpointerdown = show(true);
  hold.onpointerup = show(false);
  hold.onpointerleave = show(false);
  hold.onkeydown = (e) => { if (e.key === ' ' || e.key === 'Enter') show(true)(e); };
  hold.onkeyup = (e) => { if (e.key === ' ' || e.key === 'Enter') show(false)(e); };
  CP.key = '';
  updateColorUi();
  loadColorSource();
}

async function saveColorAsNew() {
  const name = await prompt('Neues Farbprofil', `Name (Drucker ${printerLabel()})`, colorActive().id === 'original' ? 'Holo-Papier' : `${colorActive().name} (Kopie)`);
  if (!name) return;
  const r = await guard(() => api('POST', '/api/printer/color/profiles', { printer: curPrinter(), name, color: readColorForm() }));
  if (!r) return;
  applyColorState(r);
  toast(`Farbprofil „${name}“ angelegt und aktiviert`, 'ok');
  renderColor(S.printer);
}

// ---- Testblatt-Dialog
function colorTestDefaults(pr) {
  const lt = pr.color_test;
  const keys = Object.keys(pr.color_params);
  const rowsP = keys.includes('shadows') ? 'shadows' : keys[0];
  const colsP = keys.includes('saturation') ? 'saturation' : keys.find((k) => k !== rowsP);
  const stored = lsGet(`colorTest:${curPrinter()}`);
  let saved = null;
  try { saved = stored ? JSON.parse(stored) : null; } catch (_) { saved = null; }
  return {
    title: '', card: (lt && lt.card) || '', crop: (lt && lt.crop) || 'text', base: pr.color_active,
    rows: (lt && lt.rows) || { param: rowsP, center: 40, step: 40 },
    cols: (lt && lt.cols) || { param: colsP, center: 30, step: 30 },
    options: (lt && lt.options) || {},
    ...(saved || {}),
  };
}

function axisValues(pr, ax) {
  const p = pr.color_params[ax.param];
  if (!p) return [];
  return [-1, 0, 1].map((i) => Math.min(p.max, Math.max(p.min, Math.round(ax.center + i * ax.step))));
}

async function openColorTestDialog() {
  const pr = S.printer;
  const d = colorTestDefaults(pr);
  const cards = [...(S.cards || [])].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
  const projIds = S.project ? [...new Set(S.project.pages.flat().filter(Boolean))] : [];
  const card = d.card && S.cardMap[d.card] ? d.card : (projIds.find((id) => S.cardMap[id]) || '');
  const paramSel = (id, cur) => `<select id="${id}">${Object.entries(pr.color_params).map(([k, p]) => `<option value="${k}" ${k === cur ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select>`;
  const optSel = (key) => {
    const o = (pr.options || []).find((x) => x.key === key);
    if (!o) return '';
    const cur = d.options[key] || pr.effective[key];
    return `<label>${esc(o.label)}</label><select data-topt="${key}">${o.choices.map((c) => `<option value="${esc(c.value)}" ${cur === c.value ? 'selected' : ''}>${esc(c.label)}${pr.recommended[key] === c.value ? ' ★' : ''}</option>`).join('')}</select>`;
  };
  const lt = pr.color_test;
  const body = `<div class="form">
      <label>Bezeichnung</label><input type="text" id="ct-title" value="${esc(d.title)}" placeholder="z.B. Runde 1 · Blatt 1 (sonst Datum)">
      <label>Karte</label><select id="ct-card"><option value="">Farbtafel (keine Karte)</option>
        ${cards.map((c) => `<option value="${esc(c.id)}" ${c.id === card ? 'selected' : ''}>${esc(c.name || c.id)}${projIds.includes(c.id) ? ' ·' : ''}</option>`).join('')}</select>
      <label>Ausschnitt</label><select id="ct-crop">${Object.entries(COLOR_CROPS).map(([k, l]) => `<option value="${k}" ${k === d.crop ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
      <label>Basisprofil</label><select id="ct-base">${(pr.color_profiles || []).map((p) => `<option value="${esc(p.id)}" ${p.id === d.base ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>
      <div class="note">Alle übrigen Regler kommen aus dem Basisprofil; variiert werden nur die zwei gewählten.</div>
      <label>Zeilen A–C</label><div class="ct-axis">${paramSel('ct-rp', d.rows.param)} Mitte <input type="number" id="ct-rc" value="${d.rows.center}"> Schritt <input type="number" id="ct-rs" min="0" value="${d.rows.step}"></div>
      <label>Spalten 1–3</label><div class="ct-axis">${paramSel('ct-cp', d.cols.param)} Mitte <input type="number" id="ct-cc" value="${d.cols.center}"> Schritt <input type="number" id="ct-cs" min="0" value="${d.cols.step}"></div>
      <div class="note full" id="ct-summary"></div>
      ${lt ? `<label>Verfeinern</label><div class="ct-axis">um Variante <input type="text" id="ct-refine" maxlength="2" placeholder="B2" style="width:52px"> aus „${esc(lt.title)}“
        <button class="btn small" id="ct-refine-btn" type="button">Mitte setzen, Schritt halbieren</button></div>` : ''}
      ${optSel('MediaType')}${optSel('cupsPrintQuality')}
      <div class="note full">Gedruckt wird auf <b>A6 (105 × 148 mm)</b>, mit Rand, 1:1. Der <b>Papiertyp</b> bestimmt, wie viel Tinte der Drucker aufträgt –
        auf jedem Blatt einen anderen Papiertyp zu probieren, bringt die meiste Information. Tipp: Runde 1 grob, dann mit „Verfeinern“ um den Gewinner.</div>
    </div>`;
  const collect = (bg) => {
    const options = {};
    $$('[data-topt]', bg).forEach((s) => { options[s.dataset.topt] = s.value; });
    return {
      printer: curPrinter(), title: $('#ct-title', bg).value.trim(), card: $('#ct-card', bg).value, crop: $('#ct-crop', bg).value,
      base_profile_id: $('#ct-base', bg).value,
      rows: { param: $('#ct-rp', bg).value, center: Number($('#ct-rc', bg).value) || 0, step: Math.abs(Number($('#ct-rs', bg).value) || 0) },
      cols: { param: $('#ct-cp', bg).value, center: Number($('#ct-cc', bg).value) || 0, step: Math.abs(Number($('#ct-cs', bg).value) || 0) },
      options,
    };
  };
  const remember = (p) => lsSet(`colorTest:${curPrinter()}`, JSON.stringify({ title: p.title, card: p.card, crop: p.crop, base: p.base_profile_id, rows: p.rows, cols: p.cols, options: p.options }));
  const run = async (bg, action) => {
    const p = collect(bg);
    if (p.rows.param === p.cols.param) { toast('Zeilen und Spalten brauchen zwei verschiedene Regler', 'bad'); return false; }
    remember(p);
    if (action === 'print') toast('Testblatt wird erstellt und gedruckt…');
    const r = await guard(() => api('POST', '/api/printer/color/test', { ...p, action }));
    if (!r) return false;
    if (action === 'print') toast(`Testblatt „${r.title}“ an ${printerLabel()} gesendet (Job ${r.job}) – A6 einlegen!`, 'ok', 8000);
    else window.open(r.url, '_blank');
    const st = await api('GET', `/api/printer/color?printer=${curPrinter()}`).catch(() => null);
    applyColorState(st);
    renderColor(S.printer);
    return true;
  };
  modal({
    title: `Farb-Testblatt A6 – ${printerLabel()}`, body, wide: true,
    buttons: [
      { label: 'Abbrechen' },
      { label: 'PDF ansehen', onClick: async (bg) => { await run(bg, 'pdf'); return false; } },  // Dialog bleibt offen
      { label: '🖨 Testblatt drucken (A6)', cls: 'primary', onClick: (bg) => run(bg, 'print') },
    ],
    onOpen: (bg) => {
      const summary = () => {
        const p = collect(bg);
        const lab = (ax) => `${esc(pr.color_params[ax.param].label)}: ${axisValues(pr, ax).map((v) => `${v > 0 ? '+' : ''}${v}`).join(' / ')}`;
        $('#ct-summary', bg).innerHTML = `Zeilen A / B / C = ${lab(p.rows)} &nbsp;·&nbsp; Spalten 1 / 2 / 3 = ${lab(p.cols)}`;
      };
      bg.addEventListener('input', summary);
      bg.addEventListener('change', summary);
      summary();
      const rb = $('#ct-refine-btn', bg);
      if (rb) rb.onclick = () => {
        const code = ($('#ct-refine', bg).value || '').trim().toUpperCase();
        const m = /^([ABC])([123])$/.exec(code);
        if (!m || !lt.variants[code]) { toast('Variante wie „B2“ eingeben (A–C, 1–3)', 'bad'); return; }
        const v = lt.variants[code];
        $('#ct-rp', bg).value = lt.rows.param; $('#ct-cp', bg).value = lt.cols.param;
        if ($(`#ct-base option[value="${lt.base_profile_id}"]`, bg)) $('#ct-base', bg).value = lt.base_profile_id;
        $('#ct-rc', bg).value = v[lt.rows.param]; $('#ct-cc', bg).value = v[lt.cols.param];
        $('#ct-rs', bg).value = Math.max(1, Math.round(lt.rows.step / 2));
        $('#ct-cs', bg).value = Math.max(1, Math.round(lt.cols.step / 2));
        summary();
        toast(`Mitte = ${code}, Schritte halbiert`, 'ok');
      };
    },
  });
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

function updatePrinterPill(pr) {
  const el = $('#pill-printer');
  const name = pr.label || 'Drucker';
  if (!pr.configured) { el.className = 'pill warn'; el.textContent = `${name}: nicht konfiguriert`; return; }
  if (!pr.queue_ready) { el.className = 'pill bad'; el.textContent = `${name}: nicht bereit`; return; }
  const a = pr.attributes;
  if (!a) { el.className = 'pill bad'; el.textContent = `${name}: offline`; return; }
  const low = a.markers.some((m) => m.level >= 0 && m.level < 15);
  el.className = `pill ${a.state === 'stopped' || a.state_reasons.some((r) => r.endsWith('-error')) ? 'bad' : low ? 'warn' : 'ok'}`;
  el.title = `${name}${a.make_and_model ? ` – ${a.make_and_model}` : ''}`;
  el.textContent = `${name}: ${{ idle: 'bereit', processing: 'druckt', stopped: 'gestoppt' }[a.state] || a.state}${low ? (pr.kind === 'laser' ? ' · Toner niedrig' : ' · Tinte niedrig') : ''}`;
}

async function refreshPrinterPill() {
  try { const pr = await api('GET', `/api/printer?printer=${curPrinter()}`); S.printer = pr; updatePrinterPill(pr); } catch (_) { /* ignore */ }
}

// ------------------------------------------------------------------ Kalibrierung
async function loadCalibration() {
  S.calib = await api('GET', `/api/calibration?printer=${curPrinter()}`);
  const act = S.calib.profiles.find((p) => p.id === S.calib.active);
  const pill = $('#pill-calib');
  pill.textContent = `Kalibrierung: ${act ? act.name : '–'}`;
  pill.title = `Aktives Kalibrierprofil für ${printerLabel()}`;
  pill.className = `pill ${act && act.id !== 'default' ? 'ok' : 'warn'}`;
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
      <h2>Kalibrierprofil – ${esc(printerLabel())}${modeTag()}</h2>
      <div class="hint">Jeder Drucker hat eigene Profile. Umschalten über den Druckmodus oben in der Navbar.</div>
      <div class="profile-row">
        <select id="cal-profile">${c.profiles.map((x) => `<option value="${x.id}" ${x.id === p.id ? 'selected' : ''}>${esc(x.name)}${x.id === c.active ? ' (aktiv)' : ''}</option>`).join('')}</select>
        <button class="btn" data-action="cal-activate" ${p.id === c.active ? 'disabled' : ''}>Als aktiv setzen</button>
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
  if (act === 'cal-activate') { await guard(() => api('POST', '/api/calibration/active', { id: pid, printer }), 'Profil aktiviert'); renderCalibration(); }
  if (act === 'cal-new') {
    const name = await prompt(`Neues Kalibrierprofil (${printerLabel()})`, 'Name', defName());
    if (!name) return;
    const p = await guard(() => api('POST', '/api/calibration/profiles', { name, printer, copy_from: pid !== 'default' ? pid : null }));
    if (p) { calibSelected = p.id; renderCalibration(); toast('Profil angelegt und aktiviert', 'ok'); }
  }
  if (act === 'cal-rename') {
    const cur = S.calib.profiles.find((x) => x.id === pid);
    const name = await prompt('Profil umbenennen', 'Name', cur.name);
    if (name) { await guard(() => api('PUT', `/api/calibration/profiles/${pid}`, { name })); renderCalibration(); }
  }
  if (act === 'cal-delete') {
    if (await confirmBox('Profil löschen', 'Kalibrierprofil wirklich löschen?', 'Löschen', true)) {
      await guard(() => api('DELETE', `/api/calibration/profiles/${pid}`)); calibSelected = null; renderCalibration();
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
    if (r) { calibSelected = target; calibComputed = null; await renderCalibration(); toast('Kalibrierung gespeichert. Jetzt den Probeschnitt drucken!', 'ok', 6000); }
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
  $('#settings-layout').innerHTML = layoutFormHTML(S.settings.default_layout, 'sl');
  const d = S.settings.upload_defaults;
  $('#settings-upload').innerHTML = `<div class="form">
    <label>Padding</label><select id="su-mode">${Object.entries(S.info.bleed_modes).map(([k, v]) => `<option value="${k}" ${k === d.bleed_mode ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
    <label class="chk full"><input type="checkbox" id="su-corners" ${d.fill_corners ? 'checked' : ''}> Transparente Ecken füllen</label>
    <label class="chk full"><input type="checkbox" id="su-rotate" ${d.auto_rotate ? 'checked' : ''}> Querformat automatisch drehen</label>
    <label class="chk full"><input type="checkbox" id="su-wm" ${d.watermark !== 'off' ? 'checked' : ''}> Wasserzeichen im schwarzen Rand automatisch schwärzen</label></div>`;
  $('#settings-info').innerHTML = `<h2>System</h2><div class="kv">
    <div>Version</div><div>${esc(S.info.version)}</div>
    ${Object.values(S.info.printers).map((pr) => `<div>${esc(pr.label)}</div><div><code>${esc(pr.uri || 'nicht gesetzt')}</code></div>`).join('')}
    <div>MPC-Bleed</div><div>0,12" (3,05 mm) je Seite – Vorlage 2,74" × 3,74"</div>
    <div>Kartenmaß</div><div>${S.info.card_default.join(' × ')} mm</div></div>
    <div class="hint">Drucker-IPs (<code>PRINTER_IP</code> = Inkjet, <code>LASER_PRINTER_IP</code> = Laserdrucker), Queue-Namen, Papiertyp und Qualität werden in der <code>.env</code> festgelegt.</div>`;
}

// ------------------------------------------------------------------ Druckmodus & Abstand (Navbar)
const curPrinter = () => (S.info && S.settings ? S.info.modes[S.settings.mode] : 'inkjet') || 'inkjet';
const isFoil = () => curPrinter() === 'laser';
const printerLabel = () => (S.info && S.info.printers[curPrinter()] ? S.info.printers[curPrinter()].label : 'Drucker');
const envVar = () => (isFoil() ? 'LASER_PRINTER_IP' : 'PRINTER_IP');
const modeTag = () => `<span class="mode-tag ${isFoil() ? 'foil' : ''}">${esc(S.info.mode_labels[S.settings.mode] || '')}</span>`;
const spacingLabel = () => S.info.spacing_modes[S.settings.spacing] || S.settings.spacing;
const gapText = (x, y) => (Math.abs(x - y) < 0.05 ? `${fmt(x)} mm` : `${fmt(x)} × ${fmt(y)} mm`);

function renderSwitches() {
  $$('#seg-mode [data-mode]').forEach((b) => b.classList.toggle('active', b.dataset.mode === S.settings.mode));
  const mg = S.project && S.project.max_gap;
  $$('#seg-spacing [data-spacing]').forEach((b) => {
    const k = b.dataset.spacing;
    const gl = S.info.spacing_layouts.narrow;
    const sub = k === 'seamless' ? '0 mm' : k === 'narrow' ? gapText(gl.gap, gl.gap_y)
      : (mg ? gapText(mg.x, mg.y) : 'gleiche Felder');
    b.innerHTML = `${k === 'max' ? 'Max. Abstand' : esc(S.info.spacing_modes[k])} <small>${sub}</small>`;
    b.title = k === 'max' ? 'Blatt in gleich große Felder teilen, jede Karte mittig (Abstand zwischen Karten = 2 × Abstand zum Rand)'
      : k === 'narrow' ? `${fmt(gl.bleed_limit)} mm Bleed mit runden Ecken, ${fmt(gl.gap)} mm waagerecht / ${fmt(gl.gap_y)} mm senkrecht zwischen den Karten`
      : 'Karten stoßen aneinander';
    b.classList.toggle('active', k === S.settings.spacing);
  });
  document.body.classList.toggle('mode-foil', isFoil());
}

async function setMode(mode) {
  if (mode === S.settings.mode) return;
  const r = await guard(() => api('PATCH', '/api/settings', { mode }));
  if (!r) return;
  S.settings = r;
  renderSwitches();
  S.printer = null;
  await Promise.all([loadCalibration(), refreshPrinterPill()]);
  if (['printer', 'calibration'].includes(S.view)) refreshView();
  toast(`Druckmodus: ${S.info.mode_labels[mode]} → ${printerLabel()}`, 'ok');
}

async function setSpacing(key) {
  if (key === S.settings.spacing) return;
  await flushSave();
  const r = await guard(() => api('PATCH', '/api/settings', { spacing: key }));
  if (!r) return;
  S.settings = r;
  renderSwitches();
  await openProject(S.project.id, true);  // neue Geometrie (ggf. neu umgebrochen)
  if (S.view !== 'editor') refreshView();
  toast(`Abstand: ${spacingLabel()} (${gapText(S.geo.gap_x, S.geo.gap_y)})`, 'ok');
}

function uiPrefs() {
  return { zoom: S.zoom, showCuts: S.showCuts, showBleed: S.showBleed, view: S.view };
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
  if (S.view === 'calibration') renderCalibration();
  if (S.view === 'settings') renderSettings();
}

const ACTIONS = {
  'open-upload': () => openUpload(),
  'project-new': async () => {
    const name = await prompt('Neues Projekt', 'Name', `Proxies ${new Date().toLocaleDateString('de-DE')}`);
    if (!name) return;
    await flushSave();
    const p = await guard(() => api('POST', '/api/projects', { name }));
    if (p) { await loadProjects(); setProject(p); S.sel = { p: 0, s: 0 }; S.history = []; renderEditor(); }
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
  'sort-name': () => mutate(() => {
    const ids = flat().filter(Boolean);
    ids.sort((a, b) => (S.cardMap[a]?.name || '').localeCompare(S.cardMap[b]?.name || '', 'de'));
    S.project.pages = fromFlat(ids);
  }),
  'clear-all': async () => { if (await confirmBox('Alles leeren', 'Alle Slots dieses Projekts leeren? (Strg+Z macht es rückgängig)', 'Leeren', true)) mutate(() => { S.project.pages = []; }); },
  'import-mpcfill': openMpcImport,
  'layout-as-default': async () => {
    S.settings = await guard(() => api('PATCH', '/api/settings', { default_layout: S.project.layout }), 'Als Standard gespeichert') || S.settings;
  },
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
  'printer-options-save': async () => {
    const options = {};
    $$('#printer-options [data-opt]').forEach((s) => { options[s.dataset.opt] = s.value; });
    await guard(() => api('POST', '/api/printer/options', { options, printer: curPrinter() }));
    S.settings = await api('PATCH', '/api/settings', { print: { use_calibration: $('#use-calib').checked } });
    toast('Druckoptionen gespeichert', 'ok');
    renderPrinter();
  },
  'printer-color-reset': () => { $$('#printer-color [data-color]').forEach((el) => { el.value = 0; }); updateColorUi(); },
  'printer-color-save': async () => {
    S.settings = await api('PATCH', '/api/settings', { print: { color_in_pdf: $('#color-pdf').checked } });
    const act = colorActive();
    if (act.id === 'original') { await saveColorAsNew(); return; }
    const r = await guard(() => api('PUT', `/api/printer/color/profiles/${encodeURIComponent(act.id)}`, { color: readColorForm() }));
    if (!r) return;
    applyColorState(r);
    toast(`Farbprofil „${act.name}“ gespeichert${r.description ? `: ${r.description}` : ''}`, 'ok');
    updateColorUi();
  },
  'printer-color-new': saveColorAsNew,
  'printer-color-rename': async () => {
    const act = colorActive();
    const name = await prompt('Farbprofil umbenennen', 'Neuer Name', act.name);
    if (!name || name === act.name) return;
    const r = await guard(() => api('PUT', `/api/printer/color/profiles/${encodeURIComponent(act.id)}`, { name }), 'Umbenannt');
    if (r) { applyColorState(r); renderColor(S.printer); }
  },
  'printer-color-delete': async () => {
    const act = colorActive();
    if (!(await confirmBox('Farbprofil löschen', `Farbprofil „${esc(act.name)}“ löschen? Danach ist „Original“ aktiv.`, 'Löschen', true))) return;
    const r = await guard(() => api('DELETE', `/api/printer/color/profiles/${encodeURIComponent(act.id)}`), 'Gelöscht');
    if (r) { applyColorState(r); renderColor(S.printer); }
  },
  'printer-color-test': openColorTestDialog,
  'printer-color-apply-test': () => {
    const lt = S.printer && S.printer.color_test;
    const code = (($('#color-test-code') || {}).value || '').trim().toUpperCase();
    const v = lt && lt.variants[code];
    if (!v) { toast('Variante wie „B2“ eingeben (Zeile A–C, Spalte 1–3)', 'bad'); return; }
    $$('#printer-color [data-color]').forEach((el) => { el.value = v[el.dataset.color] || 0; });
    updateColorUi();
    toast(`Werte von ${code} übernommen: ${colorDesc(v) || 'keine Anpassung'} – jetzt speichern`, 'ok', 6000);
  },
  'printer-options-reset': async () => { await guard(() => api('POST', '/api/printer/options', { options: {}, printer: curPrinter() }), 'Zurückgesetzt'); renderPrinter(); },
  'printer-diagnostics': showDiagnostics,
  'cancel-all': async () => { await guard(() => api('POST', `/api/printer/jobs/cancel-all?printer=${curPrinter()}`), 'Abgebrochen'); renderJobs(); },
  'config-export': showConfigExport,
  'settings-save-layout': async () => {
    const r = await guard(() => api('PATCH', '/api/settings', { default_layout: readLayoutForm($('#settings-layout')) }), 'Gespeichert');
    if (r) { S.settings = r; renderSettings(); }
  },
  'settings-save-upload': async () => {
    const r = await guard(() => api('PATCH', '/api/settings', { upload_defaults: { bleed_mode: $('#su-mode').value, fill_corners: $('#su-corners').checked, auto_rotate: $('#su-rotate').checked, watermark: $('#su-wm').checked ? 'auto' : 'off' } }), 'Gespeichert');
    if (r) S.settings = r;
  },
};

function setupGlobalEvents() {
  $('.tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-view]'); if (b) showView(b.dataset.view); });
  $('#pill-printer').onclick = () => showView('printer');
  $('#seg-mode').addEventListener('click', (e) => { const b = e.target.closest('[data-mode]'); if (b) setMode(b.dataset.mode); });
  $('#seg-spacing').addEventListener('click', (e) => { const b = e.target.closest('[data-spacing]'); if (b) setSpacing(b.dataset.spacing); });
  $('#pill-calib').onclick = () => showView('calibration');
  document.addEventListener('click', async (e) => {
    const a = e.target.closest('[data-action]');
    if (a && ACTIONS[a.dataset.action]) { e.preventDefault(); await ACTIONS[a.dataset.action](); return; }
    if (a && a.dataset.action && (a.dataset.action.startsWith('cal-') || a.dataset.action.startsWith('cut-'))) { e.preventDefault(); await calibAction(a.dataset.action); return; }
    const jd = e.target.closest('[data-job-detail]');
    if (jd) { showJobDetail(jd.dataset.jobDetail); return; }
    const c = e.target.closest('[data-cancel]');
    if (c) { await guard(() => api('POST', `/api/printer/jobs/${c.dataset.cancel}/cancel`), 'Abgebrochen'); renderJobs(); }
  });

  // Dateien von außen ins Fenster ziehen -> Upload-Dialog
  const ov = $('#drop-overlay');
  let depth = 0;
  const isFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  window.addEventListener('dragenter', (e) => { if (isFiles(e) && !$('.modal-bg')) { depth++; ov.classList.add('show'); } });
  window.addEventListener('dragleave', (e) => { if (isFiles(e)) { depth = Math.max(0, depth - 1); if (!depth) ov.classList.remove('show'); } });
  window.addEventListener('dragover', (e) => { if (isFiles(e)) e.preventDefault(); });
  window.addEventListener('drop', async (e) => {
    if (!isFiles(e)) return;
    e.preventDefault();
    depth = 0; ov.classList.remove('show');
    if ($('.modal-bg')) return;
    const files = await filesFromDrop(e.dataTransfer);
    if (files.length) openUpload(files);
  });
  window.addEventListener('beforeunload', () => { if (saveTimer) saveNow(); });
  setInterval(() => { if (S.view === 'printer') renderJobs(); else refreshPrinterPill(); }, 15000);
}

async function init() {
  S.info = await api('GET', '/api/info');
  S.settings = await api('GET', '/api/settings');
  // Browser-Einstellungen: localStorage, sonst die hinterlegten Standardwerte (settings.ui)
  const ui = S.settings.ui || {};
  const bool = (k, d) => { const v = lsGet(k); return v === null ? (k in ui ? !!ui[k] : d) : v === '1'; };
  S.zoom = Number(lsGet('zoom')) || Number(ui.zoom) || 1;
  S.showCuts = bool('showCuts', true);
  S.showBleed = bool('showBleed', true);
  $('#zoom').value = S.zoom;
  $('#toggle-cuts').checked = S.showCuts;
  $('#toggle-bleed').checked = S.showBleed;
  renderSwitches();
  await Promise.all([loadCards(), loadProjects(), loadCalibration()]);
  const last = S.settings.last_project && S.projects.find((p) => p.id === S.settings.last_project) ? S.settings.last_project : S.projects[0].id;
  setupGlobalEvents();
  setupEditorEvents();
  setupLibraryEvents();
  setupCalibrationEvents();
  await openProject(last);
  let v = 'editor';
  v = lsGet('view') || ui.view || 'editor';
  showView(v);
  refreshPrinterPill();
}

init().catch((e) => { console.error(e); toast(`Fehler beim Laden: ${e.message}`, 'bad', 15000); });
