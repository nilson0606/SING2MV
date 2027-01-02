// Per-section Mix Craft (分段混音技巧): opt-in, default collapsed & off, zero change when disabled.
// All time values refer to the rendered recording timeline (after delay alignment, before final trim).

const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

export const FILTER_SWEEPS = ['off', 'open_end', 'open_start'];
export const BACKING_TONES = ['normal', 'soft', 'thin'];

export const MIX_SECTION_DEFAULTS = {
  preset: 'none',
  adt: 0,
  subOctave: 0,
  airOctave: 0,
  duckSpace: 0,
  throwEcho: 0,
  throwMs: 375,
  throwTailSec: 1.5,
  reverseSwell: 0,
  filterSweep: 'off',
  backingDb: 0,
  backingTone: 'normal',
  lift: 0,
};

export const mixCraftPresetOrder = [
  'none',
  'verse_intimate',
  'pre_chorus_swell',
  'chorus_wide',
  'chorus_anthem',
  'bridge_contrast',
  'ending_whisper',
];

export const mixCraftPresets = {
  none: {
    label: '原聲無加工',
    shortLabel: '原聲',
    help: '此區段不套用任何額外混音技巧，維持全曲基礎設定。',
    values: { ...MIX_SECTION_DEFAULTS },
  },
  verse_intimate: {
    label: '主歌貼耳',
    shortLabel: '主歌貼耳',
    help: '開口時微幅閃避空間殘響、伴奏輕退與柔化，讓主歌咬字乾淨貼耳。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'verse_intimate', duckSpace: 45, backingDb: -1, backingTone: 'soft' },
  },
  pre_chorus_swell: {
    label: '導歌推升',
    shortLabel: '導歌推升',
    help: '加入微寬疊音、段尾濾波展開與反向殘響吸氣推升，自然銜接副歌爆發。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'pre_chorus_swell', adt: 20, duckSpace: 30, reverseSwell: 55, filterSweep: 'open_end', backingTone: 'thin', lift: 20 },
  },
  chorus_wide: {
    label: '副歌寬廣',
    shortLabel: '副歌寬廣',
    help: '微音高立體雙軌疊音＋隱藏低／高八度鋪底＋輕推舉，讓副歌變寬變厚不搶主音。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'chorus_wide', adt: 45, subOctave: 20, airOctave: 15, duckSpace: 50, lift: 40 },
  },
  chorus_anthem: {
    label: '副歌爆發',
    shortLabel: '副歌爆發',
    help: '完整大副歌：厚實雙軌、雙八度鋪底、反向推升、句尾飛躍回聲與鮮明動態推舉。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'chorus_anthem', adt: 65, subOctave: 35, airOctave: 30, duckSpace: 65, throwEcho: 35, throwMs: 375, throwTailSec: 1.8, reverseSwell: 60, lift: 70 },
  },
  bridge_contrast: {
    label: '橋段反差',
    shortLabel: '橋段反差',
    help: '段首濾波開啟、伴奏變薄退讓，搭配長尾飛躍回聲營造情緒轉折與空間留白。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'bridge_contrast', adt: 25, duckSpace: 40, throwEcho: 45, throwMs: 500, throwTailSec: 2.2, filterSweep: 'open_start', backingDb: -2.5, backingTone: 'thin' },
  },
  ending_whisper: {
    label: '尾奏餘韻',
    shortLabel: '尾奏餘韻',
    help: '輕柔高八度空氣感鋪底、伴奏柔化退後與綿長句尾乒乓回聲，收尾空靈耐聽。',
    values: { ...MIX_SECTION_DEFAULTS, preset: 'ending_whisper', airOctave: 25, duckSpace: 25, throwEcho: 55, throwMs: 500, throwTailSec: 2.8, backingDb: -2, backingTone: 'soft' },
  },
};

export function isMixSectionActive(sec) {
  if (!sec || typeof sec !== 'object') return false;
  return Boolean(
    (sec.adt ?? 0) > 0 ||
    (sec.subOctave ?? 0) > 0 ||
    (sec.airOctave ?? 0) > 0 ||
    (sec.duckSpace ?? 0) > 0 ||
    (sec.throwEcho ?? 0) > 0 ||
    (sec.reverseSwell ?? 0) > 0 ||
    (sec.lift ?? 0) > 0 ||
    (sec.backingDb ?? 0) !== 0 ||
    (sec.filterSweep ?? 'off') !== 'off' ||
    (sec.backingTone ?? 'normal') !== 'normal'
  );
}

function num(v, fallback, min, max) {
  const x = v === undefined || v === null || v === '' ? fallback : Number(v);
  if (!Number.isFinite(x)) throw new Error('分段混音技巧的數值無效。');
  return clamp(x, min, max);
}

export function normalizeMixSection(raw, duration = 3600) {
  if (!raw || typeof raw !== 'object') throw new Error('分段混音技巧的區段格式無效。');
  const maxDur = Number.isFinite(duration) && duration > 0 ? duration : 3600;
  const start = num(raw.start, 0, 0, maxDur);
  const end = num(raw.end, start, 0, maxDur);
  if (end <= start) throw new Error('分段混音區段的結束時間必須晚於開始時間。');
  const preset = Object.hasOwn(mixCraftPresets, raw.preset) ? raw.preset : 'none';
  const filterSweep = FILTER_SWEEPS.includes(raw.filterSweep) ? raw.filterSweep : 'off';
  const backingTone = BACKING_TONES.includes(raw.backingTone) ? raw.backingTone : 'normal';
  const name = typeof raw.name === 'string' ? raw.name.trim().slice(0, 40) : '';
  return {
    name,
    start: Math.round(start * 1000) / 1000,
    end: Math.round(end * 1000) / 1000,
    preset,
    adt: Math.round(num(raw.adt, 0, 0, 100)),
    subOctave: Math.round(num(raw.subOctave, 0, 0, 100)),
    airOctave: Math.round(num(raw.airOctave, 0, 0, 100)),
    duckSpace: Math.round(num(raw.duckSpace, 0, 0, 100)),
    throwEcho: Math.round(num(raw.throwEcho, 0, 0, 100)),
    throwMs: Math.round(num(raw.throwMs, 375, 100, 1000)),
    throwTailSec: Math.round(num(raw.throwTailSec, 1.5, 0.3, 4.0) * 10) / 10,
    reverseSwell: Math.round(num(raw.reverseSwell, 0, 0, 100)),
    filterSweep,
    backingDb: Math.round(num(raw.backingDb, 0, -12, 3) * 2) / 2,
    backingTone,
    lift: Math.round(num(raw.lift, 0, 0, 100)),
  };
}

export function normalizeMixSections(list, duration = 3600, { stripInactive = true } = {}) {
  if (list === undefined || list === null) return [];
  if (!Array.isArray(list)) throw new Error('分段混音區段資料格式無效。');
  if (list.length > 40) throw new Error('分段混音區段最多 40 段。');
  const items = list.map(s => normalizeMixSection(s, duration)).sort((a, b) => a.start - b.start || a.end - b.end);
  for (let i = 1; i < items.length; i++) {
    const gap = items[i].start - items[i - 1].end;
    if (gap < -0.002) throw new Error('分段混音區段不可重疊，請調整開始／結束時間。');
    if (gap < 0) items[i].start = items[i - 1].end;
    if (items[i].end <= items[i].start) throw new Error('分段混音區段的結束時間必須晚於開始時間。');
  }
  return stripInactive ? items.filter(isMixSectionActive) : items;
}

export function isMixCraftEnabled(recipe) {
  return Boolean(
    recipe?.mixCraftEnabled === true &&
    Array.isArray(recipe?.mixSections) &&
    recipe.mixSections.some(isMixSectionActive)
  );
}

const activeList = recipe => (isMixCraftEnabled(recipe) ? recipe.mixSections.filter(isMixSectionActive) : []);

export const hasAnyMixOctave = recipe => activeList(recipe).some(s => s.subOctave > 0 || s.airOctave > 0);
export const hasAnyMixDry = recipe => activeList(recipe).some(s => s.adt > 0 || s.lift > 0 || s.filterSweep !== 'off');
export const hasAnyMixDuckSpace = recipe => activeList(recipe).some(s => s.duckSpace > 0);
export const hasAnyMixThrow = recipe => activeList(recipe).some(s => s.throwEcho > 0);
export const hasAnyMixSwell = recipe => activeList(recipe).some(s => s.reverseSwell > 0);
export const hasAnyMixBacking = recipe => activeList(recipe).some(s => s.backingDb !== 0 || s.backingTone !== 'normal');

export function mixSectionAt(recipe, time) {
  if (!isMixCraftEnabled(recipe)) return null;
  for (const sec of recipe.mixSections) {
    if (time >= sec.start && time < sec.end && isMixSectionActive(sec)) return sec;
  }
  return null;
}

export function mixCraftExtraTail(recipe) {
  const throws = activeList(recipe).filter(s => s.throwEcho > 0);
  if (!throws.length) return 0;
  return Math.max(...throws.map(s => (s.throwMs / 1000) * 4));
}

export function bpmToDelayMs(bpm, division = 'dotted8') {
  const tempo = Number(bpm);
  if (!Number.isFinite(tempo) || tempo <= 0) throw new Error('請輸入有效的 BPM。');
  const mult = division === 'quarter' ? 1 : division === 'eighth' ? 0.5 : 0.75;
  const raw = (60000 / tempo) * mult;
  return clamp(Math.round(raw / 5) * 5, 100, 1000);
}

export function segmentsToMixSections(parts, postSegments = null, duration = 3600) {
  if (!Array.isArray(parts) || !parts.length) return [];
  const maxDur = Number.isFinite(duration) && duration > 0 ? duration : 3600;
  const mapTime = songTime => {
    if (!Array.isArray(postSegments) || !postSegments.length) return songTime;
    const seg = postSegments.find(s => songTime >= s.songTime - 1e-6 && songTime <= s.songTime + s.duration + 1e-6);
    if (seg) return seg.offset + clamp(songTime - seg.songTime, 0, seg.duration);
    return null;
  };
  const mapped = [];
  for (let i = 0; i < parts.length && mapped.length < 40; i++) {
    const p = parts[i];
    if (!p || !Number.isFinite(p.start) || !Number.isFinite(p.end) || p.end <= p.start) continue;
    let s = p.start, e = p.end;
    if (Array.isArray(postSegments) && postSegments.length) {
      const overlaps = [];
      for (const seg of postSegments) {
        const os = Math.max(s, seg.songTime);
        const oe = Math.min(e, seg.songTime + seg.duration);
        if (oe - os >= 0.05) overlaps.push({ start: seg.offset + (os - seg.songTime), end: seg.offset + (oe - seg.songTime) });
      }
      if (!overlaps.length) {
        const ms = mapTime(s), me = mapTime(e);
        if (ms === null || me === null) continue;
        s = ms; e = me;
      } else {
        s = Math.min(...overlaps.map(o => o.start));
        e = Math.max(...overlaps.map(o => o.end));
      }
    }
    s = clamp(s, 0, maxDur);
    e = clamp(e, 0, maxDur);
    if (e - s < 0.1) continue;
    mapped.push({
      name: (typeof p.name === 'string' && p.name.trim()) ? p.name.trim().slice(0, 40) : `第 ${i + 1} 段`,
      start: Math.round(s * 1000) / 1000,
      end: Math.round(e * 1000) / 1000,
      ...MIX_SECTION_DEFAULTS,
    });
  }
  mapped.sort((a, b) => a.start - b.start);
  for (let i = 1; i < mapped.length; i++) {
    if (mapped[i].start < mapped[i - 1].end) mapped[i].start = mapped[i - 1].end;
  }
  return mapped.filter(s => s.end - s.start >= 0.1);
}

export function mergeAllMixSections() {
  return [];
}

export const mixCraftRecommendOrder = ['ballad_arc', 'chorus_only', 'anthem_arc'];

export const mixCraftRecommendStyles = {
  ballad_arc: {
    label: '流行抒情起伏（推薦）',
    help: '主歌貼耳 → 導歌推升 → 副歌寬廣 → 橋段反差 → 尾奏餘韻，依段落名稱或順序自動安排。',
  },
  chorus_only: {
    label: '只加副歌疊音（最保守耐聽）',
    help: '保留主歌／橋段原味，只在副歌加入寬體雙軌與隱藏八度鋪底。',
  },
  anthem_arc: {
    label: '大副歌戲劇爆發（含八度與推升）',
    help: '與抒情起伏相同架構，但副歌改用「副歌爆發」配置，厚度與推升更鮮明。',
  },
};

function matchMixRoleKeyword(name, style) {
  const s = String(name || '').trim();
  if (!s) return null;
  const peak = style === 'anthem_arc' ? 'chorus_anthem' : 'chorus_wide';
  if (/尾奏|結尾|收尾|outro|ending/i.test(s)) return style === 'chorus_only' ? 'none' : 'ending_whisper';
  if (/橋段|間奏|轉折|bridge|interlude/i.test(s)) return style === 'chorus_only' ? 'none' : 'bridge_contrast';
  if (/導歌|前副歌|預副歌|pre[\s_-]*chorus|\bpre\b/i.test(s)) return style === 'chorus_only' ? 'none' : 'pre_chorus_swell';
  if (/副歌|高潮|chorus/i.test(s)) return peak;
  if (/主歌|verse/i.test(s)) return style === 'chorus_only' ? 'none' : 'verse_intimate';
  return null;
}

export function recommendMixSections(existingSections, duration = 3600, style = 'ballad_arc', playhead = 0) {
  const chosenStyle = Object.hasOwn(mixCraftRecommendStyles, style) ? style : 'ballad_arc';
  const peak = chosenStyle === 'anthem_arc' ? 'chorus_anthem' : 'chorus_wide';
  const maxDur = Number.isFinite(duration) && duration > 0 ? duration : 3600;
  const valid = Array.isArray(existingSections)
    ? existingSections.filter(s => s && Number.isFinite(s.start) && Number.isFinite(s.end) && s.end > s.start)
    : [];
  if (!valid.length) {
    const start = maxDur <= 45 ? 0 : clamp(Number.isFinite(playhead) ? playhead : 0, 0, Math.max(0, maxDur - 1));
    const end = maxDur <= 45 ? maxDur : Math.min(maxDur, start + 30);
    return [{
      name: '推薦區間 1',
      start: Math.round(start * 1000) / 1000,
      end: Math.round(Math.max(start + 0.1, end) * 1000) / 1000,
      ...mixCraftPresets[peak].values,
    }];
  }
  const n = valid.length;
  return valid.map((sec, i) => {
    let role = matchMixRoleKeyword(sec.name, chosenStyle);
    if (!role) {
      if (chosenStyle === 'chorus_only') {
        if (n === 1) role = 'chorus_wide';
        else if (n === 2) role = i === 1 ? 'chorus_wide' : 'none';
        else if (n === 3 || n === 4) role = i === 2 ? 'chorus_wide' : 'none';
        else role = (i >= 2 && i < n - 2) ? 'chorus_wide' : 'none';
      } else {
        if (n === 1) role = peak;
        else if (n === 2) role = i === 0 ? 'verse_intimate' : peak;
        else if (n === 3) role = ['verse_intimate', 'pre_chorus_swell', peak][i];
        else if (n === 4) role = ['verse_intimate', 'pre_chorus_swell', peak, 'ending_whisper'][i];
        else if (i === 0) role = 'verse_intimate';
        else if (i === 1) role = 'pre_chorus_swell';
        else if (i === n - 1) role = 'ending_whisper';
        else if (i === n - 2) role = 'bridge_contrast';
        else role = peak;
      }
    }
    const preset = mixCraftPresets[role] ?? mixCraftPresets.none;
    return {
      name: typeof sec.name === 'string' ? sec.name.trim().slice(0, 40) : '',
      start: Math.round(clamp(sec.start, 0, maxDur) * 1000) / 1000,
      end: Math.round(clamp(sec.end, 0, maxDur) * 1000) / 1000,
      ...preset.values,
    };
  });
}

export function summarizeMixCraft(recipe) {
  if (!recipe?.mixCraftEnabled) {
    return '已關閉（6 種技法：寬體雙軌 · 隱藏八度 · 空間閃避 · 句尾飛躍回聲 · 反向殘響推升 · 伴奏讓位推舉）';
  }
  const active = activeList(recipe);
  if (!active.length) {
    return '已啟用 · 尚未選取區段效果（可一鍵套用推薦配置或在各段選角色預設）';
  }
  const names = [];
  for (const s of active) {
    const label = s.name || mixCraftPresets[s.preset]?.shortLabel || '自訂';
    if (!names.includes(label)) names.push(label);
    if (names.length >= 4) break;
  }
  const tail = active.length > 4 ? '…' : '';
  return `已開啟 · ${active.length} 段（${names.join('、')}${tail}）`;
}

// Pure-JS stereo reverse reverb swell generator (testable directly in Node.js).
// Returns { start, duration, left, right } ending at sectionStart, or null when silent.
export function buildReverseSwellBuffer(rawVoiceChannel, rate, sectionStart, sectionEnd, strength) {
  if (!rawVoiceChannel?.length || !Number.isFinite(rate) || rate < 8000) return null;
  const amt = clamp(Number(strength) || 0, 0, 100) / 100;
  if (amt <= 0 || !Number.isFinite(sectionStart) || !Number.isFinite(sectionEnd) || sectionEnd <= sectionStart) return null;
  const secLen = sectionEnd - sectionStart;
  const swellSec = Math.min(2.2, Math.max(0.5, secLen * 0.5));
  const captureSec = Math.min(1.6, Math.max(0.35, secLen));
  const outLen = Math.floor(Math.min(swellSec, Math.max(0, sectionStart)) * rate);
  if (outLen < 16) return null;

  const capStart = clamp(Math.floor(sectionStart * rate), 0, rawVoiceChannel.length - 1);
  const capEnd = clamp(Math.floor((sectionStart + captureSec) * rate), capStart + 1, rawVoiceChannel.length);
  const capLen = capEnd - capStart;
  if (capLen < 16) return null;

  let energy = 0;
  for (let i = capStart; i < capEnd; i++) energy += rawVoiceChannel[i] * rawVoiceChannel[i];
  const rms = Math.sqrt(energy / capLen);
  if (!Number.isFinite(rms) || rms < 1e-4) return null;

  // Build band-limited diffuse impulse in forward time, then reverse so energy blossoms into onset.
  const src = new Float32Array(outLen);
  const hpA = Math.exp(-2 * Math.PI * 260 / rate);
  const lpA = 1 - Math.exp(-2 * Math.PI * 4800 / rate);
  let hp = 0, prevX = 0, lp = 0;
  const copyLen = Math.min(outLen, capLen);
  for (let i = 0; i < copyLen; i++) {
    const x = rawVoiceChannel[capStart + i];
    hp = hpA * (hp + x - prevX);
    prevX = x;
    lp += lpA * (hp - lp);
    src[i] = lp;
  }

  const renderCh = (tapMs, tapGains, feedback) => {
    const lens = tapMs.map(ms => Math.max(1, Math.round((ms / 1000) * rate)));
    const maxD = lens[lens.length - 1] + 1;
    const ring = new Float32Array(maxD);
    const rev = new Float32Array(outLen);
    let pos = 0;
    for (let i = 0; i < outLen; i++) {
      let d = 0;
      for (let t = 0; t < lens.length; t++) {
        d += ring[(pos - lens[t] + maxD) % maxD] * tapGains[t];
      }
      const val = src[i] + d * feedback;
      ring[pos] = val;
      pos = (pos + 1) % maxD;
      rev[i] = d + src[i] * 0.35;
    }
    const out = new Float32Array(outLen);
    let peak = 0;
    const tailFade = Math.max(4, Math.min(Math.floor(rate * 0.015), Math.floor(outLen * 0.15)));
    for (let i = 0; i < outLen; i++) {
      const rIdx = outLen - 1 - i;
      const frac = i / Math.max(1, outLen - 1);
      const rise = frac ** 2.2;
      const edge = i >= outLen - tailFade ? (outLen - 1 - i) / Math.max(1, tailFade - 1) : 1;
      const v = rev[rIdx] * rise * edge;
      out[i] = v;
      if (Math.abs(v) > peak) peak = Math.abs(v);
    }
    if (peak > 1e-6) {
      const targetPeak = clamp(rms * 3.2, 0.05, 0.45) * amt;
      const scale = targetPeak / peak;
      for (let i = 0; i < outLen; i++) out[i] *= scale;
    }
    return out;
  };

  const left = renderCh([19, 37, 61, 97, 139], [0.46, -0.34, 0.28, -0.21, 0.15], 0.56);
  const right = renderCh([23, 43, 67, 103, 149], [0.44, 0.33, -0.26, 0.20, -0.14], 0.56);
  return {
    start: Math.max(0, sectionStart - outLen / rate),
    duration: outLen / rate,
    left,
    right,
  };
}

// Stage dry processor: Filter Sweep + 4-line LFO-modulated ADT + Chorus Lift.
export function attachMixCraftDryStage(context, source, recipe, { timeOffset = 0, endLimit = Infinity } = {}) {
  const sections = activeList(recipe);
  if (!sections.length || !hasAnyMixDry(recipe)) {
    return { output: source, disconnect() {} };
  }
  const nodes = [];
  const nyq = context.sampleRate * 0.45;
  const maxLp = Math.min(18000, nyq);

  // 1. Filter Sweep (HPF + LPF kept completely transparent outside sweep windows)
  const sweepHp = context.createBiquadFilter();
  sweepHp.type = 'highpass';
  sweepHp.Q.value = Math.SQRT1_2;
  sweepHp.frequency.setValueAtTime(20, 0);

  const sweepLp = context.createBiquadFilter();
  sweepLp.type = 'lowpass';
  sweepLp.Q.value = 0.85;
  sweepLp.frequency.setValueAtTime(maxLp, 0);

  source.connect(sweepHp);
  sweepHp.connect(sweepLp);
  nodes.push(sweepHp, sweepLp);

  let lastSweepEnd = 0;
  for (const s of sections) {
    if (s.filterSweep === 'off' || s.end <= timeOffset || s.start >= endLimit) continue;
    const len = s.end - s.start;
    if (s.filterSweep === 'open_end') {
      const dur = Math.min(2.5, len * 0.45);
      const swStart = s.end - dur;
      if (swStart < endLimit && s.end > timeOffset) {
        const t0 = Math.max(0, swStart - timeOffset);
        const t1 = Math.max(t0 + 0.02, Math.min(endLimit, s.end) - timeOffset);
        const frac0 = swStart < timeOffset ? clamp((timeOffset - swStart) / dur, 0, 1) : 0;
        const frac1 = s.end > endLimit ? clamp((endLimit - swStart) / dur, 0, 1) : 1;
        const lp0 = Math.max(20, 650 * (maxLp / 650) ** frac0);
        const lp1 = Math.max(20, 650 * (maxLp / 650) ** frac1);
        const hp0 = Math.max(20, 240 * (20 / 240) ** frac0);
        const hp1 = Math.max(20, 240 * (20 / 240) ** frac1);
        if (t0 - lastSweepEnd > 0.04) {
          sweepLp.frequency.setValueAtTime(maxLp, t0 - 0.04);
          sweepLp.frequency.exponentialRampToValueAtTime(lp0, t0);
          sweepHp.frequency.setValueAtTime(20, t0 - 0.04);
          sweepHp.frequency.exponentialRampToValueAtTime(hp0, t0);
        } else {
          sweepLp.frequency.setValueAtTime(lp0, t0);
          sweepHp.frequency.setValueAtTime(hp0, t0);
        }
        sweepLp.frequency.exponentialRampToValueAtTime(lp1, t1);
        sweepHp.frequency.exponentialRampToValueAtTime(hp1, t1);
        if (s.end < endLimit) {
          sweepLp.frequency.setValueAtTime(lp1, t1);
          sweepLp.frequency.exponentialRampToValueAtTime(maxLp, t1 + 0.04);
          sweepHp.frequency.setValueAtTime(hp1, t1);
          sweepHp.frequency.exponentialRampToValueAtTime(20, t1 + 0.04);
          lastSweepEnd = t1 + 0.04;
        } else {
          lastSweepEnd = t1;
        }
      }
    } else if (s.filterSweep === 'open_start') {
      const dur = Math.min(2.0, len * 0.45);
      const swEnd = s.start + dur;
      if (s.start < endLimit && swEnd > timeOffset) {
        const t0 = Math.max(0, s.start - timeOffset);
        const t1 = Math.max(t0 + 0.02, Math.min(endLimit, swEnd) - timeOffset);
        const frac0 = s.start < timeOffset ? clamp((timeOffset - s.start) / dur, 0, 1) : 0;
        const frac1 = swEnd > endLimit ? clamp((endLimit - s.start) / dur, 0, 1) : 1;
        const lp0 = Math.max(20, 600 * (maxLp / 600) ** frac0);
        const lp1 = Math.max(20, 600 * (maxLp / 600) ** frac1);
        const hp0 = Math.max(20, 260 * (20 / 260) ** frac0);
        const hp1 = Math.max(20, 260 * (20 / 260) ** frac1);
        if (t0 - lastSweepEnd > 0.04) {
          sweepLp.frequency.setValueAtTime(maxLp, t0 - 0.04);
          sweepLp.frequency.exponentialRampToValueAtTime(lp0, t0);
          sweepHp.frequency.setValueAtTime(20, t0 - 0.04);
          sweepHp.frequency.exponentialRampToValueAtTime(hp0, t0);
        } else {
          sweepLp.frequency.setValueAtTime(lp0, t0);
          sweepHp.frequency.setValueAtTime(hp0, t0);
        }
        sweepLp.frequency.exponentialRampToValueAtTime(lp1, t1);
        sweepHp.frequency.exponentialRampToValueAtTime(hp1, t1);
        if (swEnd < endLimit) {
          sweepLp.frequency.setValueAtTime(lp1, t1);
          sweepLp.frequency.exponentialRampToValueAtTime(maxLp, t1 + 0.04);
          sweepHp.frequency.setValueAtTime(hp1, t1);
          sweepHp.frequency.exponentialRampToValueAtTime(20, t1 + 0.04);
          lastSweepEnd = t1 + 0.04;
        } else {
          lastSweepEnd = t1;
        }
      }
    }
  }

  let output = sweepLp;

  // 2. ADT Micro-Pitch Stereo Doubler (4 LFO-modulated delay lines, 250 Hz–5.5 kHz)
  if (sections.some(s => s.adt > 0)) {
    const adtSum = context.createGain();
    const adtHp = context.createBiquadFilter();
    const adtLp = context.createBiquadFilter();
    const adtWetBus = context.createGain();
    adtHp.type = 'highpass';
    adtHp.frequency.value = 250;
    adtLp.type = 'lowpass';
    adtLp.frequency.value = Math.min(5500, nyq);

    const initSec = sections.find(s => timeOffset >= s.start && timeOffset < s.end);
    adtWetBus.gain.setValueAtTime(initSec ? (initSec.adt / 100) * 0.36 : 0, 0);

    output.connect(adtSum);
    output.connect(adtHp);
    adtHp.connect(adtLp);
    nodes.push(adtSum, adtHp, adtLp, adtWetBus);

    const lines = [
      [0.017, -0.85, 0.63],
      [0.023, 0.85, 0.89],
      [0.031, -0.45, 1.17],
      [0.041, 0.45, 1.43],
    ];
    for (const [baseSec, panVal, lfoHz] of lines) {
      const del = context.createDelay(0.12);
      const osc = context.createOscillator();
      const depth = context.createGain();
      const tapGain = context.createGain();
      const pan = context.createStereoPanner();
      del.delayTime.value = baseSec;
      osc.type = 'sine';
      osc.frequency.value = lfoHz;
      depth.gain.value = 0.0022;
      tapGain.gain.value = 0.35;
      pan.pan.value = panVal;
      osc.connect(depth);
      depth.connect(del.delayTime);
      osc.start(0);
      adtLp.connect(del);
      del.connect(tapGain);
      tapGain.connect(pan);
      pan.connect(adtWetBus);
      nodes.push(del, osc, depth, tapGain, pan);
    }
    adtWetBus.connect(adtSum);

    for (let i = 0; i < sections.length; i++) {
      const s = sections[i];
      if (s.adt <= 0 || s.end <= timeOffset || s.start >= endLimit) continue;
      const target = (s.adt / 100) * 0.36;
      const ramp = Math.min(0.06, (s.end - s.start) / 3);
      const prev = sections[i - 1];
      const touchedPrev = prev && prev.adt > 0 && Math.abs(s.start - prev.end) < 0.002;
      if (s.start > timeOffset && !touchedPrev) {
        const ts = s.start - timeOffset;
        adtWetBus.gain.setValueAtTime(0, ts);
        adtWetBus.gain.linearRampToValueAtTime(target, ts + ramp);
      }
      if (s.end < endLimit) {
        const next = sections[i + 1];
        const touchedNext = next && next.adt > 0 && Math.abs(next.start - s.end) < 0.002;
        const nextTarget = touchedNext ? (next.adt / 100) * 0.36 : 0;
        const te = s.end - timeOffset;
        adtWetBus.gain.setValueAtTime(target, Math.max(0, te - ramp));
        adtWetBus.gain.linearRampToValueAtTime(nextTarget, te);
      }
    }
    output = adtSum;
  }

  // 3. Chorus Lift (smooth level + gentle 3.2 kHz presence push)
  if (sections.some(s => s.lift > 0)) {
    const liftGain = context.createGain();
    const liftEq = context.createBiquadFilter();
    liftEq.type = 'peaking';
    liftEq.frequency.value = Math.min(3200, nyq);
    liftEq.Q.value = 0.8;

    const initSec = sections.find(s => timeOffset >= s.start && timeOffset < s.end);
    const initAmt = initSec ? initSec.lift / 100 : 0;
    liftGain.gain.setValueAtTime(10 ** ((2.2 * initAmt) / 20), 0);
    liftEq.gain.setValueAtTime(1.8 * initAmt, 0);

    for (let i = 0; i < sections.length; i++) {
      const s = sections[i];
      if (s.lift <= 0 || s.end <= timeOffset || s.start >= endLimit) continue;
      const amt = s.lift / 100;
      const targetGain = 10 ** ((2.2 * amt) / 20);
      const targetDb = 1.8 * amt;
      const ramp = Math.min(0.06, (s.end - s.start) / 3);
      const prev = sections[i - 1];
      const touchedPrev = prev && prev.lift > 0 && Math.abs(s.start - prev.end) < 0.002;
      if (s.start > timeOffset && !touchedPrev) {
        const ts = s.start - timeOffset;
        liftGain.gain.setValueAtTime(1, ts);
        liftGain.gain.linearRampToValueAtTime(targetGain, ts + ramp);
        liftEq.gain.setValueAtTime(0, ts);
        liftEq.gain.linearRampToValueAtTime(targetDb, ts + ramp);
      }
      if (s.end < endLimit) {
        const next = sections[i + 1];
        const touchedNext = next && next.lift > 0 && Math.abs(next.start - s.end) < 0.002;
        const nextAmt = touchedNext ? next.lift / 100 : 0;
        const te = s.end - timeOffset;
        liftGain.gain.setValueAtTime(targetGain, Math.max(0, te - ramp));
        liftGain.gain.linearRampToValueAtTime(10 ** ((2.2 * nextAmt) / 20), te);
        liftEq.gain.setValueAtTime(targetDb, Math.max(0, te - ramp));
        liftEq.gain.linearRampToValueAtTime(1.8 * nextAmt, te);
      }
    }
    output.connect(liftGain);
    liftGain.connect(liftEq);
    nodes.push(liftGain, liftEq);
    output = liftEq;
  }

  return {
    output,
    disconnect() {
      for (const n of nodes) {
        try { n.stop?.(); } catch {}
        try { n.disconnect(); } catch {}
      }
    },
  };
}

// Stage spatial processor: band-passed ping-pong Delay Throw on phrase ends + Reverse Reverb Swell.
export function attachMixCraftSpatialStage(
  context,
  source,
  destination,
  rawVoiceChannel,
  rate,
  recipe,
  { timeOffset = 0, endLimit = Infinity } = {}
) {
  const sections = activeList(recipe);
  if (!sections.length || (!hasAnyMixThrow(recipe) && !hasAnyMixSwell(recipe))) {
    return { disconnect() {} };
  }
  const nodes = [];
  const nyq = context.sampleRate * 0.45;

  // 1. Delay Throw (final throwTailSec of each section -> 4-tap ping-pong band-passed echo)
  for (const s of sections) {
    if (s.throwEcho <= 0 || s.end <= timeOffset || s.start >= endLimit) continue;
    const gateStart = Math.max(s.start, s.end - s.throwTailSec);
    if (gateStart >= endLimit) continue;

    const gate = context.createGain();
    const hp = context.createBiquadFilter();
    const lp = context.createBiquadFilter();
    hp.type = 'highpass';
    hp.frequency.value = 350;
    lp.type = 'lowpass';
    lp.frequency.value = Math.min(4200, nyq);

    const amt = (s.throwEcho / 100) * 0.5;
    const fade = Math.min(0.03, Math.max(0.005, (s.end - gateStart) / 4));
    const inside = timeOffset >= gateStart && timeOffset < s.end;
    gate.gain.setValueAtTime(inside ? amt : 0, 0);
    if (gateStart >= timeOffset) {
      const ts = gateStart - timeOffset;
      gate.gain.setValueAtTime(0, Math.max(0, ts));
      gate.gain.linearRampToValueAtTime(amt, ts + fade);
    }
    if (s.end < endLimit) {
      const te = s.end - timeOffset;
      gate.gain.setValueAtTime(amt, Math.max(0, te - fade));
      gate.gain.linearRampToValueAtTime(0, te);
    }

    source.connect(gate);
    gate.connect(hp);
    hp.connect(lp);
    nodes.push(gate, hp, lp);

    const pans = [-0.85, 0.85, -0.65, 0.65];
    for (let k = 1; k <= 4; k++) {
      const del = context.createDelay(5);
      const tapGain = context.createGain();
      const pan = context.createStereoPanner();
      del.delayTime.value = (k * s.throwMs) / 1000;
      tapGain.gain.value = 0.58 ** (k - 1);
      pan.pan.value = pans[k - 1];
      lp.connect(del);
      del.connect(tapGain);
      tapGain.connect(pan);
      pan.connect(destination);
      nodes.push(del, tapGain, pan);
    }
  }

  // 2. Reverse Reverb Swell (pre-onset stereo rising bloom)
  if (rawVoiceChannel?.length && Number.isFinite(rate)) {
    for (const s of sections) {
      if (s.reverseSwell <= 0) continue;
      const swell = buildReverseSwellBuffer(rawVoiceChannel, rate, s.start, s.end, s.reverseSwell);
      if (!swell) continue;
      const swEnd = swell.start + swell.duration;
      if (swEnd <= timeOffset || swell.start >= endLimit) continue;

      const buf = context.createBuffer(2, swell.left.length, rate);
      buf.copyToChannel(swell.left, 0);
      buf.copyToChannel(swell.right, 1);

      const src = context.createBufferSource();
      const gain = context.createGain();
      src.buffer = buf;
      gain.gain.value = 0.55;
      src.connect(gain);
      gain.connect(destination);
      nodes.push(src, gain);

      const clipStart = Math.max(swell.start, timeOffset);
      const clipEnd = Math.min(swEnd, endLimit);
      const playDur = clipEnd - clipStart;
      if (playDur > 0.005) {
        src.start(clipStart - timeOffset, clipStart - swell.start, playDur);
      }
    }
  }

  return {
    disconnect() {
      for (const n of nodes) {
        try { n.stop?.(); } catch {}
        try { n.disconnect(); } catch {}
      }
    },
  };
}
