"""Tests for Stage 5 per-section Mix Craft (分段混音技巧)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SING_DIR = ROOT / "web" / "sing"

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not available")


def _run_node(script: str) -> None:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(SING_DIR)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


def test_mix_craft_html_defaults_collapsed_and_off() -> None:
    html = (SING_DIR / "index.html").read_text(encoding="utf-8")
    step5_start = html.index('id="mix-step-5"')
    step6_start = html.index('id="mix-step-6"')
    step5 = html[step5_start:step6_start]

    assert 'id="post-mix-craft-panel"' in step5
    panel_tag = step5[step5.index('id="post-mix-craft-panel"') - 32 : step5.index('id="post-mix-craft-panel"') + 40]
    assert " open" not in panel_tag and "open>" not in panel_tag, f"Panel must start collapsed: {panel_tag}"

    cb_idx = step5.index('id="post-mix-craft-enabled"')
    cb_tag = step5[cb_idx - 8 : cb_idx + 48]
    assert "checked" not in cb_tag, f"Checkbox must start unchecked: {cb_tag}"

    local_idx = step5.index("局部音量與人聲淡入淡出")
    assert step5.index('id="post-mix-craft-panel"') < local_idx

    for elem_id in (
        "post-mix-craft-summary",
        "post-mix-source-note",
        "post-mix-recommend-style",
        "post-mix-recommend",
        "post-mix-load-segments",
        "post-mix-merge-all",
        "post-mix-section-add",
        "post-mix-bpm",
        "post-mix-bpm-auto",
        "post-mix-tap",
        "post-mix-div-quarter",
        "post-mix-div-dotted8",
        "post-mix-div-eighth",
        "post-mix-bpm-out",
        "post-mix-sections",
    ):
        assert f'id="{elem_id}"' in step5, f"Missing #{elem_id} inside #mix-step-5"


def test_mix_craft_mjs_syntax() -> None:
    for path in sorted(SING_DIR.glob("*.mjs")):
        proc = subprocess.run(
            ["node", "--check", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, f"{path.name}: {proc.stderr}"


def test_mix_craft_schema_dsp_stages_and_i18n() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const dir = process.argv[1];
const imp = name => import(pathToFileURL(path.join(dir, name)).href);

const craft = await imp('recording-mix-craft.mjs');
const soften = await imp('recording-soften.mjs');
const repair = await imp('recording-repair.mjs');
const stages = await imp('recording-stages.mjs');
const audition = await imp('recording-audition.mjs');
const i18n = await imp('i18n-catalog.mjs');

// 1. Backward compatibility: neutral/disabled omitted cleanly
const baseRecipe = soften.vocalEffects({});
assert.equal('mixCraftEnabled' in baseRecipe, false);
assert.equal('mixSections' in baseRecipe, false);
assert.equal(craft.isMixCraftEnabled(baseRecipe), false);
assert.equal(craft.hasAnyMixOctave(baseRecipe), false);
assert.equal(craft.hasAnyMixDry(baseRecipe), false);
assert.equal(craft.hasAnyMixDuckSpace(baseRecipe), false);
assert.equal(craft.hasAnyMixThrow(baseRecipe), false);
assert.equal(craft.hasAnyMixSwell(baseRecipe), false);
assert.equal(craft.hasAnyMixBacking(baseRecipe), false);

// Neutral sections stripped
const neutralOnly = soften.vocalEffects({
  mixCraftEnabled: false,
  mixSections: [{ name: 'Verse', start: 0, end: 10, preset: 'none' }],
});
assert.equal('mixCraftEnabled' in neutralOnly, false);
assert.equal('mixSections' in neutralOnly, false);

// 2. Clamping, tiny-float tolerance, overlap rejection
const clamped = craft.normalizeMixSections([
  { name: 'B', start: 10.0, end: 20.0, adt: 150, backingDb: -25, throwMs: 40, throwTailSec: 9 },
  { name: 'A', start: 0.0, end: 10.0005, ...craft.mixCraftPresets.chorus_wide.values },
], 60);
assert.equal(clamped.length, 2);
assert.equal(clamped[0].name, 'A');
assert.equal(clamped[1].start, clamped[0].end);
assert.equal(clamped[1].adt, 100);
assert.equal(clamped[1].backingDb, -12);
assert.equal(clamped[1].throwMs, 100);
assert.equal(clamped[1].throwTailSec, 4);

assert.throws(() => craft.normalizeMixSections([
  { start: 0, end: 10, adt: 20 },
  { start: 8, end: 15, adt: 20 },
], 60));

assert.throws(() => craft.normalizeMixSections([
  { start: 10, end: 10, adt: 20 },
], 60));

// Disabled bypass: even with active sections, gates stay false
const disabledRecipe = soften.vocalEffects({
  mixCraftEnabled: false,
  mixSections: [{ start: 2, end: 8, ...craft.mixCraftPresets.chorus_anthem.values }],
});
assert.equal(craft.isMixCraftEnabled(disabledRecipe), false);
assert.equal(craft.hasAnyMixOctave(disabledRecipe), false);
assert.equal(craft.hasAnyMixThrow(disabledRecipe), false);
assert.equal(craft.mixSectionAt(disabledRecipe, 4), null);
assert.equal(craft.mixCraftExtraTail(disabledRecipe), 0);

// 3. All 7 presets + i18n parity
assert.equal(craft.mixCraftPresetOrder.length, 7);
for (const key of craft.mixCraftPresetOrder) {
  const p = craft.mixCraftPresets[key];
  assert.ok(p, `Missing preset ${key}`);
  assert.ok(i18n.messages[p.label], `Missing i18n label for ${key}: ${p.label}`);
  assert.ok(i18n.messages[p.shortLabel], `Missing i18n shortLabel for ${key}: ${p.shortLabel}`);
  assert.ok(i18n.messages[p.help], `Missing i18n help for ${key}: ${p.help}`);
}

for (const s of [
  '分段混音技巧（疊音／推升／飛躍回聲）',
  '啟用分段混音技巧',
  '↩ 帶入錄音分段',
  '🔀 合併全部（自選區間）',
  '＋ 新增自訂區間（目前位置）',
  '曲速 BPM',
  '輕點測速',
  '1/4 拍',
  '附點 1/8 拍',
  '1/8 拍',
  '寬體雙軌疊音（%）',
  '隱藏低八度（%）',
  '隱藏高八度（%）',
  '空間閃避讓位（%）',
  '句尾飛躍回聲（%）',
  '飛躍回聲間隔（ms）',
  '句尾擷取長度（秒）',
  '反向殘響推升（%）',
  '濾波展開',
  '段尾展開',
  '段首展開',
  '伴奏增減（dB）',
  '伴奏音色',
  '柔化',
  '變薄',
  '副歌推舉（%）',
]) {
  assert.ok(i18n.messages[s], `Missing i18n message: ${s}`);
}

// 4. BPM helper + segment import + merge all
assert.equal(craft.bpmToDelayMs(120, 'quarter'), 500);
assert.equal(craft.bpmToDelayMs(120, 'dotted8'), 375);
assert.equal(craft.bpmToDelayMs(120, 'eighth'), 250);
assert.equal(craft.bpmToDelayMs(300, 'eighth'), 100);
assert.equal(craft.bpmToDelayMs(40, 'quarter'), 1000);

const imported = craft.segmentsToMixSections(
  [
    { name: '主歌', start: 0, end: 15 },
    { name: '副歌', start: 15, end: 32 },
  ],
  [{ songTime: 5, offset: 0, duration: 25 }],
  25
);
assert.equal(imported.length, 2);
assert.equal(imported[0].start, 0);
assert.equal(imported[0].end, 10);
assert.equal(imported[1].start, 10);
assert.equal(imported[1].end, 25);
assert.equal(imported[0].preset, 'none');
assert.equal(craft.isMixSectionActive(imported[0]), false);
assert.deepEqual(craft.mergeAllMixSections(), []);

// 5. Pure-JS DSP: octave beds (finite, active inside, bit-identical outside & when disabled)
const rate = 16000;
const len = rate * 2;
const voice = new Float32Array(len);
for (let i = 0; i < len; i++) voice[i] = 0.25 * Math.sin((2 * Math.PI * 220 * i) / rate);

const offOut = repair.applyMixCraftOctaveChannels([voice], rate, null, disabledRecipe);
assert.equal(offOut[0], voice);

const activeRecipe = soften.vocalEffects({
  mixCraftEnabled: true,
  mixSections: [{
    name: 'Chorus',
    start: 0.5,
    end: 1.5,
    ...craft.mixCraftPresets.chorus_anthem.values,
  }],
});
const octOut = repair.applyMixCraftOctaveChannels([voice], rate, null, activeRecipe);
assert.equal(octOut[0].length, len);
let diffInside = 0, diffOutside = 0;
for (let i = 0; i < len; i++) {
  assert.ok(Number.isFinite(octOut[0][i]), `Non-finite sample at ${i}`);
  const d = Math.abs(octOut[0][i] - voice[i]);
  if (i >= rate * 0.6 && i <= rate * 1.4) diffInside += d;
  if (i < rate * 0.4) diffOutside += d;
}
assert.ok(diffInside > 1.0, `Expected octave bed difference inside active range, got ${diffInside}`);
assert.equal(diffOutside, 0, `Expected bit-identical output outside active range, got ${diffOutside}`);

// 6. Pure-JS DSP: reverse swell (stereo, finite, rising envelope, null on silence)
const swell = craft.buildReverseSwellBuffer(voice, rate, 1.0, 2.0, 70);
assert.ok(swell, 'Expected non-null swell buffer');
assert.equal(swell.left.length, swell.right.length);
assert.ok(swell.left.length > 100);
let firstRms = 0, secondRms = 0;
const half = Math.floor(swell.left.length / 2);
for (let i = 0; i < swell.left.length; i++) {
  assert.ok(Number.isFinite(swell.left[i]) && Number.isFinite(swell.right[i]));
  if (i < half) firstRms += swell.left[i] ** 2;
  else secondRms += swell.left[i] ** 2;
}
assert.ok(secondRms > firstRms * 2, `Expected rising swell energy: ${firstRms} vs ${secondRms}`);
assert.equal(craft.buildReverseSwellBuffer(new Float32Array(len), rate, 1.0, 2.0, 70), null);
assert.equal(craft.buildReverseSwellBuffer(voice, rate, 1.0, 2.0, 0), null);

// 7. Stages, portableSettings, applyPackage, suffix, duration, audition diff
const settings = { effects: activeRecipe, softening: 'off', volume: { voice: 100, backing: 100 } };
const s4 = stages.stageRecipe('4', settings);
const s5 = stages.stageRecipe('5', settings);
assert.equal(s4.effects.mixCraftEnabled, undefined);
assert.equal(s4.effects.mixSections, undefined);
assert.equal(s5.effects.mixCraftEnabled, true);
assert.equal(s5.effects.mixSections.length, 1);

const portable = stages.portableSettings(settings);
assert.equal(portable.effects.mixCraftEnabled, undefined);
assert.equal(portable.effects.mixSections, undefined);

const pkg = stages.applyPackage(settings, { effects: soften.vocalEffects({ clarity: 30 }), softening: 'off' });
assert.equal(pkg.effects.mixCraftEnabled, true);
assert.equal(pkg.effects.mixSections.length, 1);

assert.equal(soften.recordingEffectsSuffix({ mode: 'mix', vocalEffects: baseRecipe }), '');
assert.ok(soften.recordingEffectsSuffix({ mode: 'mix', vocalEffects: activeRecipe }).includes('分段混音1段'));

assert.equal(soften.effectsDuration(baseRecipe), 0);
assert.ok(soften.effectsDuration(activeRecipe) >= 1.5, `Expected delay throw tail, got ${soften.effectsDuration(activeRecipe)}`);

const diffs = audition.settingDifferences(
  { effects: baseRecipe, volume: { voice: 100, backing: 100 } },
  { effects: activeRecipe, volume: { voice: 100, backing: 100 } },
);
assert.ok(diffs.some(d => d.key === 'mixCraftEnabled'));
assert.ok(diffs.some(d => d.key === 'mixSections'));

// 8. summarizeMixCraft 3 states
assert.ok(craft.summarizeMixCraft({ mixCraftEnabled: false }).includes('已關閉'));
assert.ok(craft.summarizeMixCraft({ mixCraftEnabled: true, mixSections: [] }).includes('尚未選取區段效果'));
assert.ok(craft.summarizeMixCraft(activeRecipe).includes('已開啟 · 1 段'));

// 9. recommendMixSections: 3 styles, 0..5 segments, and keyword matching
assert.deepEqual(craft.mixCraftRecommendOrder, ['ballad_arc', 'chorus_only', 'anthem_arc']);
for (const key of craft.mixCraftRecommendOrder) {
  assert.ok(i18n.messages[craft.mixCraftRecommendStyles[key].label], `Missing i18n for recommend style ${key}`);
}
const emptyRec = craft.recommendMixSections([], 120, 'ballad_arc', 10);
assert.equal(emptyRec.length, 1);
assert.equal(emptyRec[0].start, 10);
assert.equal(emptyRec[0].end, 40);
assert.equal(emptyRec[0].preset, 'chorus_wide');
const shortRec = craft.recommendMixSections([], 30, 'anthem_arc', 5);
assert.equal(shortRec[0].start, 0);
assert.equal(shortRec[0].end, 30);
assert.equal(shortRec[0].preset, 'chorus_anthem');

const mkParts = n => Array.from({ length: n }, (_, i) => ({ name: `Part ${i + 1}`, start: i * 10, end: (i + 1) * 10 }));
assert.deepEqual(craft.recommendMixSections(mkParts(1), 60, 'ballad_arc').map(s => s.preset), ['chorus_wide']);
assert.deepEqual(craft.recommendMixSections(mkParts(2), 60, 'ballad_arc').map(s => s.preset), ['verse_intimate', 'chorus_wide']);
assert.deepEqual(craft.recommendMixSections(mkParts(3), 60, 'ballad_arc').map(s => s.preset), ['verse_intimate', 'pre_chorus_swell', 'chorus_wide']);
assert.deepEqual(craft.recommendMixSections(mkParts(4), 60, 'ballad_arc').map(s => s.preset), ['verse_intimate', 'pre_chorus_swell', 'chorus_wide', 'ending_whisper']);
assert.deepEqual(craft.recommendMixSections(mkParts(5), 60, 'ballad_arc').map(s => s.preset), ['verse_intimate', 'pre_chorus_swell', 'chorus_wide', 'bridge_contrast', 'ending_whisper']);
assert.deepEqual(craft.recommendMixSections(mkParts(5), 60, 'anthem_arc').map(s => s.preset), ['verse_intimate', 'pre_chorus_swell', 'chorus_anthem', 'bridge_contrast', 'ending_whisper']);
assert.deepEqual(craft.recommendMixSections(mkParts(5), 60, 'chorus_only').map(s => s.preset), ['none', 'none', 'chorus_wide', 'none', 'none']);

const kw = craft.recommendMixSections([
  { name: '主歌 1', start: 0, end: 15 },
  { name: 'Pre-Chorus', start: 15, end: 25 },
  { name: 'Chorus 1', start: 25, end: 45 },
  { name: '橋段 Bridge', start: 45, end: 60 },
  { name: '尾奏 Outro', start: 60, end: 75 },
], 75, 'anthem_arc');
assert.deepEqual(kw.map(s => s.preset), ['verse_intimate', 'pre_chorus_swell', 'chorus_anthem', 'bridge_contrast', 'ending_whisper']);

for (const s of [
  '分段混音推薦配置',
  '✨ 一鍵套用推薦配置',
  '已啟用 · 尚未選取區段效果（可一鍵套用推薦配置或在各段選角色預設）',
  '⚠️ 目前尚未選取錄音，無法啟用分段混音技巧；請先在最上方「選擇已保存的錄音」挑選一筆錄音（若清單空白，請取消勾選「只顯示目前歌曲音軌」）。',
  '⚠️ 這筆錄音未保留獨立原始歌聲，無法啟用分段混音技巧。',
]) {
  assert.ok(i18n.messages[s], `Missing i18n message: ${s}`);
}
"""
    )


def test_mix_craft_worker_forwarding_and_dom_lifecycle() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const dir = process.argv[1];
const imp = name => import(pathToFileURL(path.join(dir, name)).href);

// A. Verify recording-repair-client.mjs forwards mixCraftEnabled & trimmed octave mixSections + shift
const postedMessages = [];
globalThis.Worker = class MockWorker {
  constructor() { this.onmessage = null; this.onerror = null; }
  postMessage(msg) {
    postedMessages.push(msg);
    queueMicrotask(() => this.onmessage?.({ data: { result: { channels: msg.channels, noiseLearned: false } } }));
  }
  terminate() {}
};
globalThis.AudioBuffer = class MockAudioBuffer {
  constructor({ numberOfChannels, length, sampleRate }) {
    this.numberOfChannels = numberOfChannels; this.length = length; this.sampleRate = sampleRate;
    this._ch = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
  }
  getChannelData(c) { return this._ch[c]; }
  copyToChannel(src, c) { this._ch[c].set(src); }
};

const repairClient = await imp('recording-repair-client.mjs');
const rawBuf = new AudioBuffer({ numberOfChannels: 1, length: 1600, sampleRate: 16000 });
rawBuf.getChannelData(0).fill(0.1);
const octaveRecipe = {
  version: 1,
  mixCraftEnabled: true,
  mixSections: [
    { start: 0.1, end: 0.8, subOctave: 35, airOctave: 20, adt: 60 },
    { start: 0.8, end: 1.0, subOctave: 0, airOctave: 0, adt: 40 },
  ],
};
await repairClient.repairAudio(rawBuf, octaveRecipe, { post: {} }, 0.25);
assert.equal(postedMessages.length, 1);
assert.equal(postedMessages[0].settings.mixCraftEnabled, true);
assert.equal(postedMessages[0].shift, 0.25);
assert.deepEqual(postedMessages[0].settings.mixSections, [
  { start: 0.1, end: 0.8, subOctave: 35, airOctave: 20 },
]);

// Different shift must NOT reuse cached worker render
await repairClient.repairAudio(rawBuf, octaveRecipe, { post: {} }, 0.5);
assert.equal(postedMessages.length, 2);

// B. Verify recording-post.mjs DOM lifecycle (disabled hints, auto-load, recommend, A/B & preset preservation, merge-all starter)
const html = fs.readFileSync(path.join(dir, 'index.html'), 'utf8');
const byId = new Map();
class Elem {
  constructor(tag, id, attrs = {}) {
    this.tagName = tag.toUpperCase(); this.id = id || ''; this.dataset = {};
    this.attributes = { ...attrs }; this.disabled = 'disabled' in attrs;
    this.checked = 'checked' in attrs; this.hidden = 'hidden' in attrs; this.open = 'open' in attrs;
    this.value = attrs.value ?? ''; this.textContent = ''; this.className = attrs.class ?? '';
    this.children = []; this.options = []; this.selectedOptions = [{ textContent: '' }];
    this.listeners = new Map();
    const cls = new Set((attrs.class ?? '').split(/\s+/).filter(Boolean));
    this.classList = {
      add: (...xs) => xs.forEach(x => cls.add(x)),
      remove: (...xs) => xs.forEach(x => cls.delete(x)),
      toggle: (x, f) => (f === undefined ? (cls.has(x) ? cls.delete(x) : cls.add(x)) : (f ? cls.add(x) : cls.delete(x))),
      contains: x => cls.has(x),
    };
    this.parentElement = { textContent: '', prepend() {} };
  }
  getAttribute(k) { return this.attributes[k] ?? null; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(ev, fn) { if (!this.listeners.has(ev)) this.listeners.set(ev, []); this.listeners.get(ev).push(fn); }
  dispatchEvent(ev) { for (const fn of this.listeners.get(ev.type) ?? []) fn({ target: this }); }
  append(...nodes) { for (const n of nodes) if (n instanceof Elem) { n.parentElement = this; this.children.push(n); if (this.tagName === 'SELECT' && n.tagName === 'OPTION') this.options.push(n); } }
  replaceChildren(...nodes) { this.children = []; this.options = []; this.append(...nodes); if (this.tagName === 'SELECT') this.value = this.options[0]?.value ?? ''; }
  prepend() {} before() {} remove() { if (this.parentElement?.children) this.parentElement.children = this.parentElement.children.filter(c => c !== this); }
  pause() {} load() {} play() { return Promise.resolve(); } scrollIntoView() {} focus() {}
  click() { this.dispatchEvent({ type: 'click' }); }
  matches(sel) { return sel.split(',').some(s => s.trim().toUpperCase() === this.tagName); }
  closest() { return null; }
  cloneNode() { const c = new Elem(this.tagName, this.id, { ...this.attributes }); c.value = this.value; c.textContent = this.textContent; c.dataset = { ...this.dataset }; return c; }
  querySelectorAll(sel) {
    const out = [];
    const walk = el => {
      for (const c of el.children) {
        if (sel.includes('[data-field]') && c.dataset.field) out.push(c);
        else if (sel.includes('input[data-lock]') && c.tagName === 'INPUT' && c.dataset.lock) out.push(c);
        else if (sel.includes('button') && c.tagName === 'BUTTON') out.push(c);
        else if (sel.includes('input') && c.tagName === 'INPUT') out.push(c);
        else if (sel.includes('select') && c.tagName === 'SELECT') out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) {
    if (sel === 'ul') return new Elem('ul');
    if (sel === 'p') return new Elem('p');
    if (sel === 'select') return new Elem('select');
    if (sel === '[data-stage-play]') return new Elem('button');
    if (sel === '[data-stage-wav]') return new Elem('button');
    const m = sel.match(/\[data-field="([^"]+)"\]/);
    if (m) return this.querySelectorAll('[data-field]').find(x => x.dataset.field === m[1]) || null;
    return null;
  }
}
for (const m of html.matchAll(/<([a-z0-9-]+)\b([^>]*)>/gi)) {
  const tag = m[1].toLowerCase(), attrs = {};
  for (const a of m[2].matchAll(/([a-z0-9-]+)(?:="([^"]*)")?/gi)) attrs[a[1]] = a[2] ?? '';
  if (attrs.id) {
    const el = new Elem(tag, attrs.id, attrs);
    for (const [k, v] of Object.entries(attrs)) if (k.startsWith('data-')) el.dataset[k.slice(5)] = v;
    byId.set(attrs.id, el);
  }
}
for (const m of html.matchAll(/<select\b[^>]*\bid="([^"]+)"[^>]*>([\s\S]*?)<\/select>/gi)) {
  const el = byId.get(m[1]); if (!el) continue;
  for (const o of m[2].matchAll(/<option\b([^>]*)>([\s\S]*?)<\/option>/gi)) {
    const oa = {}; for (const a of o[1].matchAll(/([a-z0-9-]+)(?:="([^"]*)")?/gi)) oa[a[1]] = a[2] ?? '';
    const opt = new Elem('option', '', oa); opt.value = oa.value ?? o[2]; opt.textContent = o[2];
    el.options.push(opt); if ('selected' in oa || el.options.length === 1) el.value = opt.value;
  }
}
const locks = byId.get('mix-locks');
for (let i = 1; i <= 6; i++) { const cb = new Elem('input', '', { type: 'checkbox' }); cb.dataset.lock = String(i); locks.append(cb); }

globalThis.document = {
  documentElement: { lang: 'zh-Hant', dataset: {} },
  readyState: 'complete',
  getElementById: id => byId.get(id) ?? null,
  createElement: tag => new Elem(tag),
  querySelectorAll: sel => sel === '.stage-tools' ? ['1','2','3','4','FX','5','6'].map(s => { const d = new Elem('div'); d.dataset.stage = s; return d; }) : [],
  querySelector: () => null,
  createTreeWalker: () => ({ nextNode: () => false }),
  addEventListener() {},
};
globalThis.window = { addEventListener() {}, dispatchEvent() {}, confirm: () => true };
globalThis.Audio = class { pause(){} load(){} removeAttribute(){} addEventListener(){} };
globalThis.Event = class Event { constructor(t) { this.type = t; } };
globalThis.CustomEvent = class CustomEvent { constructor(t, o) { this.type = t; this.detail = o?.detail; } };
globalThis.Option = class Option extends Elem { constructor(t, v) { super('option'); this.textContent = t; this.value = v; } };
globalThis.MutationObserver = class { observe(){} };
globalThis.localStorage = { getItem: () => null, setItem(){} };
globalThis.URL = { createObjectURL: () => 'blob:x', revokeObjectURL(){} };

const { createRecordingPost } = await imp('recording-post.mjs');
const post = createRecordingPost({
  store: {
    async request() {
      return { ok: true, async json() { return { draft: { parts: [
        { name: '主歌', start: 0, end: 20 },
        { name: '導歌', start: 20, end: 35 },
        { name: '副歌', start: 35, end: 60 },
      ] } }; } };
    },
    async list() { return []; },
  },
  stop: async()=>{}, pause: ()=>{}, download: ()=>{}, onDelete: async()=>{},
});

// (a) No recording selected -> disabled + clear amber warning
post.refresh([]);
assert.equal(byId.get('post-mix-craft-enabled').disabled, true);
assert.equal(byId.get('post-mix-recommend').disabled, true);
assert.ok(byId.get('post-mix-source-note').textContent.includes('尚未選取錄音'));
assert.equal(byId.get('post-mix-source-note').classList.contains('is-locked'), true);

// (b) Editable recording selected -> enabled + 3 neutral segments auto-loaded
const fakeRow = {
  id: 'rec-1', title: 'Song', videoId: 'v1', mode: 'mix', stems: ['accompaniment'],
  mime: 'audio/wav', created: Date.now(), seconds: 60, sourceSeconds: 60, bytes: 1000,
  rawBytes: 1000, complete: true,
  post: { offsetMs: 0, reference: { cacheId: 'c1', duration: 60, bpm: 86.4, frames: [220], step: 0.1 }, segments: [{ songTime: 0, offset: 0, duration: 60 }], samples: [] },
};
post.refresh([fakeRow]);
await new Promise(r => setTimeout(r, 40));
assert.equal(String(byId.get('post-mix-bpm').value), '86');
assert.ok(byId.get('post-mix-bpm-out').textContent.includes('已自動帶入歌曲 BPM：86'));
byId.get('post-mix-bpm').value = '240';
byId.get('post-mix-bpm-auto').click();
await new Promise(r => setTimeout(r, 20));
assert.equal(String(byId.get('post-mix-bpm').value), '86');
assert.equal(String(byId.get('post-echo-time').value), '525');
assert.equal(byId.get('post-mix-craft-enabled').disabled, false);
assert.equal(byId.get('post-mix-recommend').disabled, false);
assert.equal(byId.get('post-mix-craft-enabled').checked, false);
assert.equal(byId.get('post-mix-sections').children.length, 3);
assert.equal(byId.get('post-mix-source-note').classList.contains('is-locked'), false);

// (c) Checking enable while all 3 rows are neutral updates summary accurately (NOT "已關閉")
byId.get('post-mix-craft-enabled').checked = true;
byId.get('post-mix-craft-enabled').dispatchEvent(new Event('change'));
assert.ok(byId.get('post-mix-craft-summary').textContent.includes('尚未選取區段效果'));

// (d) A/B switching & Quick Preset must NOT wipe neutral segments!
byId.get('post-audition-a-edit').click();
assert.equal(byId.get('post-mix-sections').children.length, 3);
byId.get('post-audition-b-edit').click();
assert.equal(byId.get('post-mix-sections').children.length, 3);
byId.get('post-master-preset').value = 'studio_pop';
byId.get('post-master-preset').dispatchEvent(new Event('change'));
assert.equal(byId.get('post-mix-sections').children.length, 3);

// (e) Click one-click recommended setup
byId.get('post-mix-recommend-style').value = 'ballad_arc';
byId.get('post-mix-recommend').click();
assert.equal(byId.get('post-mix-craft-enabled').checked, true);
assert.deepEqual(
  byId.get('post-mix-sections').children.map(r => r.querySelector('[data-field="preset"]').value),
  ['verse_intimate', 'pre_chorus_swell', 'chorus_wide'],
);
assert.ok(byId.get('post-mix-craft-summary').textContent.includes('已開啟 · 3 段'));

// (f) Merge all -> check enable automatically creates 1 starter row
byId.get('post-mix-merge-all').click();
assert.equal(byId.get('post-mix-sections').children.length, 0);
assert.equal(byId.get('post-mix-craft-enabled').checked, false);
byId.get('post-mix-craft-enabled').checked = true;
byId.get('post-mix-craft-enabled').dispatchEvent(new Event('change'));
assert.equal(byId.get('post-mix-sections').children.length, 1);
assert.equal(byId.get('post-mix-sections').children[0].querySelector('[data-field="preset"]').value, 'chorus_wide');

// (g) Inline preview + 原音/混音 toggle controls exist on every row and do not touch #post-audition-panel or scrollIntoView
const starterRow = byId.get('post-mix-sections').children[0];
const allBtns = [];
const findAll = el => { for (const c of el.children) { allBtns.push(c); findAll(c); } };
findAll(starterRow);
assert.ok(allBtns.some(el => el.dataset?.mixPlay === '1'), 'Missing [data-mix-play]');
assert.ok(allBtns.some(el => el.dataset?.mixMode === 'mix'), 'Missing [data-mix-mode="mix"]');
assert.ok(allBtns.some(el => el.dataset?.mixMode === 'orig'), 'Missing [data-mix-mode="orig"]');
assert.ok(allBtns.some(el => el.dataset?.mixClose === '1'), 'Missing [data-mix-close]');
const loopBtnEl = allBtns.find(el => el.dataset?.mixLoop === '1');
assert.ok(loopBtnEl, 'Missing [data-mix-loop]');
assert.ok(allBtns.some(el => (el.className || '').includes('post-mix-preview-bar')), 'Missing .post-mix-preview-bar');
const previewAudioEl = allBtns.find(el => (el.className || '').includes('post-mix-preview-audio'));
assert.ok(previewAudioEl, 'Missing .post-mix-preview-audio');
assert.equal(previewAudioEl.loop, true, 'Preview audio must loop by default');
assert.equal(loopBtnEl.getAttribute('aria-pressed'), 'true', 'Loop toggle must default to aria-pressed="true"');
loopBtnEl.click();
assert.equal(previewAudioEl.loop, false, 'Clicking loop toggle must disable audio.loop');
assert.equal(loopBtnEl.getAttribute('aria-pressed'), 'false', 'Clicking loop toggle must set aria-pressed="false"');
loopBtnEl.click();
assert.equal(previewAudioEl.loop, true, 'Clicking loop toggle again must re-enable audio.loop');
assert.equal(loopBtnEl.getAttribute('aria-pressed'), 'true', 'Clicking loop toggle again must restore aria-pressed="true"');

const postSrc = fs.readFileSync(path.join(dir, 'recording-post.mjs'), 'utf8');
const fnStart = postSrc.indexOf('async function playMixSection');
const fnEnd = postSrc.indexOf('const isScoped=');
assert.ok(fnStart >= 0 && fnEnd > fnStart);
const fnBody = postSrc.slice(fnStart, fnEnd);
assert.ok(!fnBody.includes('scrollIntoView'), 'playMixSection must not scroll the page');
assert.ok(!fnBody.includes('post-audition-panel'), 'playMixSection must not open #post-audition-panel');

const i18n = await imp('i18n-catalog.mjs');
for (const k of ['試聽切換', '混音', '原音', '⏹ 停止', '收起', '正在準備混音試聽…', '正在準備原音試聽…', '設定已變更，再按「▶ 試聽」或「混音」更新音檔。', '區段結束時間需晚於開始時間才能試聽。']) {
  assert.ok(i18n.messages[k], `Missing i18n message: ${k}`);
}
assert.ok(i18n.templates.some(([s]) => s.includes('🎧 混音（含分段混音）')));
assert.ok(i18n.templates.some(([s]) => s.includes('🎤 原音（無分段混音）')));
for (const k of ['⚡ 自動帶入', '這首歌尚未測出固定節拍，請手動輸入 BPM 或按「輕點測速」。', '🔁 循環']) {
  assert.ok(i18n.messages[k], `Missing i18n message: ${k}`);
}
assert.ok(i18n.templates.some(([s]) => s.includes('已自動帶入歌曲 BPM')));
"""
    )

