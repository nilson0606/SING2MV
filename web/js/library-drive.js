// External song libraries: what is connected, the notice while a drive is unplugged, moving songs between
// the built-in library and an external one.
import { api } from './api.js';
import { t, errorText, onLanguageChange } from './i18n.js';
import { $, el, toast, confirmDialog, promptDialog, fmtBytes } from './ui.js';
import { bus, state, goto, reloadSongs } from './app-state.js';

const POLL_MS = 3000;
let lib = { connected: true, path: '', externals: [] };
let move = { active: false };
let first = true;
let originals = {};
const small = new Set();       // notices made small; one stays on screen as long as the drive is missing

export const hasExternal = () => lib.externals.length > 0;
export const externalOf = (song) => lib.externals.find((e) => e.id === (song && song.external)) || null;
const placeName = (id) => (id === 'internal' ? t('ext.internal') : (lib.externals.find((e) => e.id === id) || {}).path || '');
const reasonText = (row) => t(`ext.${row.reason || 'missing'}`);

function moveError(m) {
  return t(`err.${m.error}`) + (m.detail && ['library_move_failed', 'library_move_in_use', 'library_move_mismatch', 'library_move_changed'].includes(m.error) ? `\n${m.detail}` : '');
}

// ---------------- following the state ----------------
function take(status) {
  const before = lib, wasMoving = move;
  lib = status.library || lib;
  move = status.library_move || { active: false };
  const key = (l) => JSON.stringify([l.connected, l.path, l.externals.map((e) => [e.id, e.connected, e.path])]);
  const changed = !first && key(before) !== key(lib);
  for (const e of lib.externals) if (e.connected) small.delete(e.id);
  if (changed) {
    const back = lib.externals.some((e) => e.connected && before.externals.some((b) => b.id === e.id && !b.connected));
    if (back || (lib.connected && !before.connected)) toast(t('ext.back'));
    bus.dispatchEvent(new Event('reload-settings'));
    reloadSongs();
  }
  if (!first && wasMoving.active && !move.active) moveEnded();
  first = false;
  render();
}

function moveEnded() {
  if (move.state === 'done') toast(t('ext.move_done', move.moved), false, 9000);
  else if (move.state === 'cancelled') toast(t('ext.move_cancelled', move.moved || 0), false, 9000);
  else toast(t('ext.move_failed', move.moved || 0, move.title || '', moveError(move)), true, 15000);
  reloadSongs();
  loadOriginals();
}

async function refresh() {
  try { take(await api.get('/api/system/status')); } catch { /* the server may be shutting down */ }
}
bus.addEventListener('status', (e) => take(e.detail));
(async function follow() {
  for (;;) {
    await new Promise((r) => { setTimeout(r, move.active ? 1000 : POLL_MS); });
    if (move.active || !lib.connected || hasExternal()) await refresh();
  }
})();

async function check() {
  try { await api.post('/api/library/check'); } catch (err) { toast(errorText(err), true); }
  await refresh();
}

// ---------------- the notice on every page ----------------
function notice(cls, text, ...buttons) {
  return el('div', { class: `banner ${cls} row` }, el('span', { class: 'grow', style: 'white-space:pre-line' }, text), ...buttons);
}

function render() {
  const box = $('#library-banner');
  const out = [];
  const again = () => el('button', { type: 'button', class: 'btn small', onclick: check }, t('ext.check'));
  if (!lib.connected) {
    out.push(notice('bad', t('ext.main_offline', lib.path, reasonText(lib)), again(),
      el('button', { type: 'button', class: 'btn small', onclick: () => goto('settings') }, t('nav.settings'))));
  }
  for (const e of lib.externals) {
    if (e.connected) continue;
    if (small.has(e.id)) {
      out.push(notice('info small', t('ext.offline_short', e.path, e.songs ?? '?'),
        el('button', { type: 'button', class: 'btn small', onclick: () => { small.delete(e.id); render(); } }, t('ext.more'))));
      continue;
    }
    out.push(notice('info', t('ext.offline', e.path, e.songs ?? '?', reasonText(e)), again(),
      el('button', { type: 'button', class: 'btn small', onclick: () => { small.add(e.id); render(); } }, t('ext.less'))));
  }
  if (move.active) {
    out.push(notice('info', t('ext.moving', move.index || 1, move.total || 1, move.title || '', t(`ext.step_${move.state}`), Math.floor(move.percent || 0)),
      el('button', { type: 'button', class: 'btn small', onclick: () => api.post('/api/library/move/cancel').catch(() => {}) }, t('common.cancel'))));
  }
  // only when something is different: a button being pressed must not be replaced under the pointer
  const sig = JSON.stringify([document.documentElement.lang, out.map((n) => n.textContent)]);
  if (box.dataset.sig !== sig) { box.dataset.sig = sig; box.replaceChildren(...out); }
  renderSettings();
}

// ---------------- settings ----------------
function renderSettings() {
  const list = $('#ext-list');
  if (!list) return;
  const kept = (id) => (originals[id] ? el('div', { class: 'row small' },
    el('span', { class: 'muted grow' }, t('ext.originals', fmtBytes(originals[id]))),
    el('button', { type: 'button', class: 'btn small danger', onclick: () => deleteOriginals(id) }, t('ext.originals_delete'))) : null);
  const rows = lib.externals.map((e) => el('div', { class: 'item' },
    el('div', { class: 'grow' },
      el('div', {}, el('b', { class: 'mono' }, e.path), ' ',
        el('span', { class: `badge ${e.connected ? 'succeeded' : 'cancelled'}` }, e.connected ? t('ext.connected') : reasonText(e))),
      el('div', { class: 'muted small' }, t('ext.songs', e.songs ?? '?')),
      kept(e.id)),
    el('button', { type: 'button', class: 'btn small', onclick: () => remove(e) }, t('ext.remove'))));
  const inner = kept('internal');
  if (inner) rows.unshift(el('div', { class: 'item' }, el('div', { class: 'grow' }, el('b', {}, t('ext.internal')), inner)));
  const sig = JSON.stringify([document.documentElement.lang, rows.map((r) => r.textContent)]);
  if (list.dataset.sig !== sig) { list.dataset.sig = sig; list.replaceChildren(...rows); }
  $('#lib-move').disabled = move.active;
  $('#ext-move').disabled = move.active || !lib.externals.some((e) => e.connected);
}

async function loadOriginals() {
  try { originals = await api.get('/api/library/originals') || {}; } catch { originals = {}; }
  renderSettings();
}
bus.addEventListener('settings', loadOriginals);

async function deleteOriginals(id) {
  if (!(await confirmDialog(t('ext.originals_confirm', placeName(id), fmtBytes(originals[id])), t('common.delete')))) return;
  try { await api.post('/api/library/originals/delete', { library: id }); toast(t('ext.originals_deleted')); }
  catch (err) { toast(errorText(err), true); }
  await loadOriginals();
}

async function remove(e) {
  if (!(await confirmDialog(t('ext.remove_confirm', e.path), t('ext.remove')))) return;
  try { await api.post('/api/library/external/remove', { id: e.id }); } catch (err) { toast(errorText(err), true); }
  await refresh();
}

// A drive, or a folder with other files: the library is a folder in there, and the user names it.
async function addLibrary(dir) {
  let found = '';
  try { return await api.post('/api/library/external', { dir }); }
  catch (err) { if (err.code !== 'library_name_needed') throw err; found = err.data.detail; }
  let name = found || t('ext.name_default');
  for (let problem = ''; ;) {
    const question = found ? t('ext.name_found', dir, found) : t('ext.name_ask', dir);
    name = await promptDialog(problem ? `${problem}\n\n${question}` : question, name, t('ext.add'));
    if (name === null) return null;
    try { return await api.post('/api/library/external', { dir, name }); }
    catch (err) {
      if (!['library_name_invalid', 'library_not_empty'].includes(err.code)) throw err;
      problem = errorText(err);
    }
  }
}

$('#ext-add').addEventListener('click', async () => {
  const btn = $('#ext-add');
  btn.disabled = true;
  try {
    const res = await addLibrary($('#ext-dir').value);
    if (!res) { btn.disabled = false; return; }
    const added = res.externals.find((e) => e.id === res.added);
    $('#ext-dir').value = '';
    toast(t('ext.added', added.path), false, 8000);
    await refresh();
  } catch (err) { toast(errorText(err), true, 8000); }
  btn.disabled = false;
});
$('#ext-move').addEventListener('click', () => moveDialog());
$('#lib-move').addEventListener('click', () => moveDialog());

// ---------------- choosing songs to move ----------------
export async function moveDialog(song = null) {
  const at = (s) => s.external || 'internal';
  const chosen = new Set(song ? [song.song_id] : []);
  let sizes = {}, disks = {};
  const to = el('select', { 'aria-label': t('ext.move_to') });
  const other = el('button', { type: 'button', class: 'btn' }, t('ext.move_other'));
  function fillPlaces(want) {
    const ids = lib.externals.filter((e) => e.connected).map((e) => e.id);
    // without an external library there is nowhere to move to until a place is chosen
    to.replaceChildren(...(ids.length ? [] : [el('option', { value: '' }, t('ext.move_choose'))]),
      ...['internal', ...ids].map((p) => el('option', { value: p }, placeName(p))));
    to.value = want || (song && song.external ? 'internal' : ids[0] || '');
  }
  fillPlaces();
  const list = el('div', { class: 'list ext-move-list' });
  const all = el('input', { type: 'checkbox' });
  const sum = el('span', { class: 'muted small grow' });
  const go = el('button', { type: 'button', class: 'btn primary' }, t('ext.move_start'));
  const here = () => state.songs.filter((s) => at(s) !== to.value);
  function totals() {
    const picked = here().filter((s) => chosen.has(s.song_id));
    const bytes = picked.reduce((n, s) => n + (sizes[s.song_id] || 0), 0);
    const free = disks[to.value] ? disks[to.value].free : null;
    sum.textContent = t('ext.move_sum', picked.length, fmtBytes(bytes)) + (free === null ? '' : ` · ${t('ext.move_free', fmtBytes(free))}`);
    go.disabled = !to.value || !picked.length || (free !== null && bytes > free);
    all.checked = picked.length > 0 && picked.length === here().length;
  }
  function draw() {
    const songs = here();
    list.replaceChildren(...(songs.length ? songs.map((s) => {
      const box = el('input', { type: 'checkbox', onchange: () => { if (box.checked) chosen.add(s.song_id); else chosen.delete(s.song_id); totals(); } });
      box.checked = chosen.has(s.song_id);
      return el('label', { class: 'item' }, box, el('span', { class: 'grow' }, s.title),
        el('span', { class: 'muted small' }, sizes[s.song_id] ? fmtBytes(sizes[s.song_id]) : ''));
    }) : [el('div', { class: 'empty' }, t('ext.move_none'))]));
    totals();
  }
  all.addEventListener('change', () => { here().forEach((s) => (all.checked ? chosen.add(s.song_id) : chosen.delete(s.song_id))); draw(); });
  to.addEventListener('change', draw);
  let picking = false;
  other.addEventListener('click', async () => {        // any drive or folder: it becomes an external library
    other.disabled = picking = true;
    try {
      const { path } = await api.post('/api/settings/pick-library');
      picking = false;
      const res = path && dlg.open ? await addLibrary(path) : null;
      if (res) { await refresh(); fillPlaces(res.added); draw(); await loadSizes(); }
    } catch (err) { toast(errorText(err), true, 8000); }
    other.disabled = picking = false;
  });
  const dlg = el('dialog', { class: 'ext-move-dialog', 'aria-label': t('ext.move_title') },
    el('h2', {}, t('ext.move_title')),
    el('div', { class: 'row' }, el('span', {}, t('ext.move_to')), to, other),
    el('label', { class: 'row small' }, all, t('ext.move_all')),
    list,
    el('p', { class: 'muted small' }, t('ext.move_hint')),
    el('div', { class: 'row' }, sum, el('button', { type: 'button', class: 'btn', onclick: () => dlg.close() }, t('common.cancel')), go));
  go.addEventListener('click', async () => {
    go.disabled = true;
    const songs = here().filter((s) => chosen.has(s.song_id)).map((s) => s.song_id);
    try { await api.post('/api/library/move', { songs, to: to.value }); dlg.close(); await refresh(); }
    catch (err) { toast(errorText(err), true, 8000); go.disabled = false; }
  });
  dlg.addEventListener('close', () => {
    if (picking) api.post('/api/settings/pick-library/cancel').catch(() => {});
    dlg.remove();
  });
  document.body.append(dlg);
  draw();
  dlg.showModal();
  await loadSizes();

  async function loadSizes() {
    try {
      const res = await api.get('/api/storage');
      sizes = res.songs || {};
      disks = { ...(res.external_disks || {}), internal: res.disk };
      draw();
    } catch { /* sizes are optional */ }
  }
}

onLanguageChange(render);
refresh();
