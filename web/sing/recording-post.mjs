import {stageRecipe,singerOnly} from './recording-stages.mjs';
import {createPackageMenu,createStagePlayer} from './recording-stage-ui.mjs';
import {localizedConfirm} from './i18n.mjs';
import { recordingTuningSuffix } from './recording-tune.mjs';
import { isPostRecording, recordingLineageRoot } from './recording-store.mjs';
import { matchesRecordingReference } from './recording-review.mjs';
import {createMV} from './mv-client.mjs';
import {createMVLibrary} from './mv-library-client.mjs';
import { createRecordingAudition } from './recording-audition.mjs';
import { recordingScenes, defaultRecordingEffects, initialRecordingEffects, matchingRecordingScene, recordingEmotions, matchingRecordingEmotion, studioMasterPresets } from './recording-scenes.mjs';
import { PITCH_DETECTOR_VERSION } from './audio.mjs';
import {
  softeningProfile, recordingSofteningSuffix, recordingEffectsSuffix, vocalEffects,
  reverbProfile, reverbSpacePresets, specialFxPresets, specialFxGroups,
  mixCraftPresets, mixCraftPresetOrder, mixCraftRecommendStyles, recommendMixSections, MIX_SECTION_DEFAULTS, normalizeMixSections,
  bpmToDelayMs, segmentsToMixSections, mergeAllMixSections, summarizeMixCraft,
} from './recording-soften.mjs';
import {recoverSegmentDraft} from './recording-segments.mjs';
import { scoringProfile } from './scoring.mjs';
import { analyseRecordingRmvpe, rescoreRecordingRmvpe } from './rmvpe-score.mjs';
import { recordingVolume } from './recording-mix.mjs';
import {repairSettings,rescueOptions} from './recording-repair.mjs';
import { rescoreRecording, remixRecording, wavBlob, delaySeconds, referenceForRescore, scoringForRescore, recordingDelaySuffix, recordingEdit } from './recording-process.mjs';
const $=id=>document.getElementById(id), BASE='/sr';
async function localRequest(path,body) {
  let response;
  try {
    const session=await fetch(BASE+'/session',{signal:AbortSignal.timeout(8000)});
    if(!session.ok)throw new Error();const info=await session.json();
    if(body&&!info.features?.includes('recording-mp3'))throw new Error('請更新並重新啟動本機工具，才能轉 MP3。');
    response=await fetch(BASE+path,{method:body?'POST':'GET',headers:{'X-Karaoke-Token':info.token,...(body?{'Content-Type':'application/octet-stream'}:{})},body,signal:AbortSignal.timeout(body?180000:30000)});
  }catch(error){throw new Error(error.message.includes('MP3')?error.message:'無法連接本機工具，請啟動後再試。');}
  if(!response.ok){const error=await response.json().catch(()=>({}));throw new Error(error.error||'所需音軌不存在，請還原相同版本的歌曲音軌。');}
  return response;
}
async function recordedAnalysis(blob, progress, pitchShift=0) {
  const context=new AudioContext({sampleRate:16000,sinkId:{type:'none'}});
  let audio,sampleRate;
  try {
    const decoded=await context.decodeAudioData(await blob.arrayBuffer());sampleRate=decoded.sampleRate;
    audio=new Float32Array(decoded.length);
    for(let c=0;c<decoded.numberOfChannels;c++){const channel=decoded.getChannelData(c);for(let i=0;i<audio.length;i++)audio[i]+=channel[i]/decoded.numberOfChannels;}
  } finally {await context.close();}
  return new Promise((resolve,reject)=>{
    const worker=new Worker(new URL('./recording-analysis.mjs',import.meta.url),{type:'module'});
    const timer=setTimeout(()=>{worker.terminate();reject(new Error('歌聲分析逾時，請重試。'));},600000);
    const done=(error,value)=>{clearTimeout(timer);worker.terminate();error?reject(error):resolve(value);};
    worker.onerror=()=>done(new Error('歌聲分析無法啟動，請更新頁面後重試。'));
    worker.onmessage=({data})=>{if(data.error)done(new Error(data.error));else if(data.result)done(null,data.result);else progress(data.progress);};
    worker.postMessage({audio,sampleRate,pitchShift},[audio.buffer]);
  });
}
export function createRecordingPost({store,stop,pause,download,onDelete,reference=()=>null,isRecording=()=>false}) {
  let allRows=[],rows=[],selected=null,busy=false,url=null,statusTarget='post-status',audition=null,previewSources=null,levelMatch=false;
  const userEditedMixFor=new Set(),mergedMixFor=new Set(),mixUiRows=new Map(),mixSegmentCache=new Map(),mixBpmCache=new Map(),tapTimes=[];
  const validBpm=v=>Number.isFinite(v)&&v>=40&&v<=240?Math.round(v):null;
  async function resolveSongBpm(row){
    const fromRow=validBpm(row?.post?.reference?.bpm);
    if(fromRow)return fromRow;
    const cacheId=row?.post?.reference?.cacheId;
    if(!cacheId)return null;
    const cur=reference();
    if(cur?.cacheId===cacheId){
      const fromCur=validBpm(cur.bpm);
      if(fromCur)return fromCur;
    }
    if(mixBpmCache.has(cacheId))return mixBpmCache.get(cacheId);
    try{
      const res=await store.request('/library/'+encodeURIComponent(cacheId)+'/reference');
      if(res.ok){
        const data=await res.json();
        const found=validBpm(data?.bpm);
        mixBpmCache.set(cacheId,found);
        return found;
      }
    }catch{}
    mixBpmCache.set(cacheId,null);
    return null;
  }
  async function syncDefaultMixBpm(row){
    if(!row){$('post-mix-bpm').value=120;$('post-mix-bpm-out').textContent='';return;}
    const bpm=await resolveSongBpm(row);
    if(selected?.id!==row.id)return;
    if(bpm){
      $('post-mix-bpm').value=bpm;
      $('post-mix-bpm-out').textContent=`已自動帶入歌曲 BPM：${bpm}（按拍值套用到回聲）`;
    }else{
      $('post-mix-bpm').value=120;
      $('post-mix-bpm-out').textContent='';
    }
  }
  const mixPreview={rowEl:null,mode:'mix',loop:true,token:0,cacheKey:'',urls:{mix:null,orig:null},start:0,end:0,audio:null};
  function revokeMixPreviewUrls(){
    for(const k of ['mix','orig']){if(mixPreview.urls[k]){try{URL.revokeObjectURL(mixPreview.urls[k]);}catch{}mixPreview.urls[k]=null;}}
    mixPreview.cacheKey='';
  }
  function syncMixRowButtons(rowEl,mode,playing){
    if(!rowEl)return;
    const playBtn=rowEl.querySelector('[data-mix-play]');
    if(playBtn)playBtn.textContent=playing?'⏹ 停止':'▶ 試聽';
    for(const k of ['mix','orig']){
      const b=rowEl.querySelector(`[data-mix-mode="${k}"]`);
      if(b)b.setAttribute('aria-pressed',String(k===mode));
    }
  }
  function clearMixPreview({hide=true}={}){
    mixPreview.token++;
    if(mixPreview.audio){
      try{mixPreview.audio.pause();}catch{}
      if(hide){try{mixPreview.audio.removeAttribute('src');mixPreview.audio.load();}catch{}}
    }
    if(mixPreview.rowEl){
      const bar=mixPreview.rowEl.querySelector('.post-mix-preview-bar');
      if(bar&&hide)bar.hidden=true;
      syncMixRowButtons(mixPreview.rowEl,mixPreview.rowEl.dataset.previewMode||'mix',false);
    }
    if(hide){revokeMixPreviewUrls();mixPreview.rowEl=null;mixPreview.audio=null;}
  }
  function invalidateMixPreview(){
    if(!mixPreview.cacheKey&&!mixPreview.urls.mix&&!mixPreview.urls.orig)return;
    revokeMixPreviewUrls();
    if(mixPreview.rowEl){
      const st=mixPreview.rowEl.querySelector('.post-mix-preview-status');
      if(st)st.textContent='設定已變更，再按「▶ 試聽」或「混音」更新音檔。';
    }
  }
  async function playMixSection(rowEl,requestedMode=null){
    if(!selected)return;
    const s=Number(rowEl.querySelector('[data-field="start"]')?.value);
    const e=Number(rowEl.querySelector('[data-field="end"]')?.value);
    const bar=rowEl.querySelector('.post-mix-preview-bar');
    const statusEl=rowEl.querySelector('.post-mix-preview-status');
    const audio=rowEl.querySelector('.post-mix-preview-audio');
    if(!bar||!statusEl||!audio)return;
    if(!Number.isFinite(s)||!Number.isFinite(e)||e<=s){
      bar.hidden=false;
      statusEl.textContent='區段結束時間需晚於開始時間才能試聽。';
      return;
    }
    const limit=selected.sourceSeconds??selected.seconds??3600;
    const start=Math.max(0,Math.min(s,Math.max(0,limit-0.1)));
    const end=Math.min(limit,e,start+60);
    const mode=requestedMode||rowEl.dataset.previewMode||'mix';
    rowEl.dataset.previewMode=mode;
    if(mixPreview.rowEl&&mixPreview.rowEl!==rowEl)clearMixPreview();
    bar.hidden=false;
    syncMixRowButtons(rowEl,mode,false);

    const fade=Math.min(0.003,(end-start)/4);
    let baseDraft,mixEffects,origEffects;
    try{
      baseDraft=stageRecipe('5',{...draft('5'),edit:{start,end,fadeIn:fade,fadeOut:fade}});
      const domSections=readMixSectionsFromDom({allowEmpty:true});
      mixEffects=vocalEffects({...baseDraft.effects,mixCraftEnabled:true,mixSections:domSections},limit);
      origEffects=vocalEffects({...baseDraft.effects,mixCraftEnabled:false,mixSections:[]},limit);
    }catch(err){
      statusEl.textContent=err.message;
      return;
    }
    const nextKey=JSON.stringify([selected.id,start,end,baseDraft.delayMs,baseDraft.softening,baseDraft.volume,mixEffects,origEffects]);
    if(mixPreview.cacheKey!==nextKey){
      revokeMixPreviewUrls();
      mixPreview.cacheKey=nextKey;
    }
    const token=++mixPreview.token;
    mixPreview.rowEl=rowEl;mixPreview.mode=mode;mixPreview.start=start;mixPreview.end=end;mixPreview.audio=audio;
    audio.loop=mixPreview.loop;
    rowEl.querySelector('[data-mix-loop]')?.setAttribute('aria-pressed',String(mixPreview.loop));

    const startPlayback=async()=>{
      if(token!==mixPreview.token)return;
      const liveTime=(mixPreview.rowEl===rowEl&&audio.getAttribute?.('src')&&!audio.ended&&(!Number.isFinite(audio.duration)||audio.currentTime<audio.duration-0.15))?(audio.currentTime||0):0;
      stagePlayer.clear();audition?.stop();$('post-audio').pause();pause();
      const targetUrl=mixPreview.urls[mode];
      if(!targetUrl)return;
      let seeked=false;
      const applySeek=()=>{
        if(seeked||!(liveTime>0))return;
        if(Number.isFinite(audio.duration)&&audio.duration>0.1){
          seeked=true;
          audio.currentTime=Math.min(liveTime,Math.max(0,audio.duration-0.05));
        }
      };
      if(audio.getAttribute?.('src')!==targetUrl){
        if(liveTime>0)audio.addEventListener('loadedmetadata',applySeek,{once:true});
        audio.src=targetUrl;
        if(audio.readyState>=1)applySeek();
      }else if(liveTime>0){
        applySeek();
      }
      try{await audio.play();}catch(err){if(err?.name==='AbortError')return;statusEl.textContent=err.message;return;}
      if(token!==mixPreview.token)return;
      syncMixRowButtons(rowEl,mode,true);
      statusEl.textContent=mode==='mix'
        ?`🎧 混音（含分段混音）· ${start.toFixed(2)}～${end.toFixed(2)} 秒 · 切換原音／混音從同一秒接著播`
        :`🎤 原音（無分段混音）· ${start.toFixed(2)}～${end.toFixed(2)} 秒 · 切換原音／混音從同一秒接著播`;
    };

    if(mixPreview.urls[mode]){
      await startPlayback();
      return;
    }
    await run(async row=>{
      statusEl.textContent=mode==='mix'?'正在準備混音試聽…':'正在準備原音試聽…';
      const rendered=await renderDraft(row,{...baseDraft,effects:mode==='mix'?mixEffects:origEffects},row.mode==='voice',msg=>{statusEl.textContent=msg;},{start,end});
      if(token!==mixPreview.token)return;
      mixPreview.urls[mode]=URL.createObjectURL(wavBlob(rendered));
      await startPlayback();
    });
  }
  const mixSlotKey=()=>selected?`${selected.id}:${$('post-ab-editor')?.dataset?.slot||'b'}`:'';
  function snapshotMixUi(){
    const key=mixSlotKey();if(!key)return;
    try{mixUiRows.set(key,readMixSectionsFromDom({allowEmpty:true}));}catch{}
  }
  function mergeCachedNeutralSegments(active,cached){
    const merged=[...active];
    for(const c of cached){
      if(!active.some(a=>Math.min(c.end,a.end)-Math.max(c.start,a.start)>=0.05))merged.push(c);
    }
    return merged.sort((a,b)=>a.start-b.start);
  }
  const isScoped=()=>Boolean(reference()&&$('post-filter-current')?.checked);
  const backingRoute=(row,stem)=>`/library/${row.post.reference.cacheId}/${stem}`;
  const mv=createMV({beforePlay:()=>{clearAudio();pause();mvLibrary?.stopPreview();}});
  const mvLibrary=createMVLibrary({beforePlay:()=>{clearAudio();mv.pause();pause();}});
  const status=text=>{$(statusTarget).textContent=text;};
  function clearAudio(){
    clearMixPreview();
    stagePlayer.clear();audition?.stop();
    const a=$('post-audio'),box=$('post-audio-box'),note=$('post-audio-note');
    a.pause();a.removeAttribute('src');a.load();a.hidden=true;
    if(box){box.hidden=true;box.classList.remove('is-fresh','is-playing');}
    if(note){note.hidden=true;note.textContent='';}
    if(url)URL.revokeObjectURL(url);url=null;
  }
  function showPostAudio(blob,{badge='成品試聽',title='',note='',fresh=false,scroll=false}={}){
    url=URL.createObjectURL(blob);
    const a=$('post-audio'),box=$('post-audio-box'),badgeEl=$('post-audio-badge'),titleEl=$('post-audio-title'),noteEl=$('post-audio-note');
    a.src=url;a.hidden=false;
    if(badgeEl)badgeEl.textContent=badge;
    if(titleEl)titleEl.textContent=title;
    if(noteEl){noteEl.textContent=note;noteEl.hidden=!note;}
    if(box){
      box.hidden=false;box.classList.remove('is-playing','is-fresh');
      if(fresh){void box.offsetWidth;box.classList.add('is-fresh');}
    }
    if(scroll){(box||a).scrollIntoView({behavior:'smooth',block:'center'});a.focus?.({preventScroll:true});}
  }
  function draft(step='6'){
    const delayMs=Number($('remix-delay').value);delaySeconds(delayMs);
    return {delayMs,softening:$('post-softening').value,volume:recordingVolume({voice:Number($('post-voice-level').value),backing:Number($('post-backing-level').value)}),effects:readEffects(step)};
  }
  function applyDraft(s){
    $('post-softening').value=s.softening;
    $('remix-delay').value=s.delayMs;$('post-delay').value=s.delayMs;
    $('post-voice-level').value=s.volume.voice;$('post-backing-level').value=s.volume.backing;
    setEffects(s.effects);volumeLabels();
  }
  const stagePlayer=createStagePlayer({
    run,beforePlay:()=>{clearMixPreview();audition?.stop();$('post-audio').pause();pause();},
    settings:step=>stageRecipe(step,{...draft(step),edit:step==='6'?readEdit():{}}),
    render:renderWav,
  });
  const packageMenu=createPackageMenu({read:draft,apply:applyDraft,stop:()=>{clearMixPreview();audition?.stop();stagePlayer.clear();}});
  $('post-audition-reset').addEventListener('click',()=>packageMenu.clear());
  function updateDirtyHint(){
    const hint=$('post-dirty-hint');
    const editable=!!(selected?.complete&&selected.rawBytes&&selected.post?.segments?.length);
    if(!editable){hint.hidden=true;hint.textContent='';return;}
    let dirty=false;
    try{
      const savedDelay=selected.appliedDelayMs??selected.post?.offsetMs??0;
      const savedSoft=selected.vocalSoftening?.strength||'off';
      const savedVol=recordingVolume(selected.postVolume);
      const savedFx=vocalEffects(initialRecordingEffects(selected));
      const savedEdit=recordingEdit(selected.postEdit);
      const curVol=recordingVolume({voice:Number($('post-voice-level').value),backing:Number($('post-backing-level').value)});
      dirty=Number($('remix-delay').value)!==savedDelay
        ||$('post-softening').value!==savedSoft
        ||curVol.voice!==savedVol.voice||curVol.backing!==savedVol.backing
        ||JSON.stringify(readEffects())!==JSON.stringify(savedFx)
        ||JSON.stringify(readEdit())!==JSON.stringify(savedEdit);
    }catch{dirty=true;}
    hint.hidden=!dirty;
    hint.textContent=dirty?'⚠️ 目前參數已修改但尚未重新合成；按下下方「重新合成」才會產生新版成品（可供下載或傳送至 MV）。':'';
  }
  function effectLabels(){
    emotionLabels();
    for(const id of ['noise','deess','breath','pitch-correction','clarity','warmth','deharsh','punch','air','doubler','ducking']){const value=$('post-'+id).value;$('post-'+id+'-value').textContent=value==='0'?'0%（關閉）':value+'%';}
    const lowCut=$('post-hpf');
    if(+lowCut.value>0&&+lowCut.value<50)lowCut.value=Number(lowCut.dataset.previous||0)===0?50:0;
    lowCut.dataset.previous=lowCut.value;
    const hpf=Number(lowCut.value);
    $('post-hpf-value').textContent=hpf?hpf+' Hz':'0 Hz（關閉）';
    const activeRepair=[['noise','降噪'],['deess','齒音'],['breath','呼吸']].filter(([id])=>Number($('post-'+id).value)>0).map(([id,label])=>`${label} ${$('post-'+id).value}%`);
    $('post-repair-summary').textContent=activeRepair.length?activeRepair.join(' · '):'降噪 · 齒音 · 呼吸聲（全部關閉）';
    const activeRescue=rescueOptions.filter(({id})=>id!=='pitch'&&$('post-rescue-'+id).checked).map(({tag})=>tag);
    $('post-rescue-summary').textContent=activeRescue.length?`已勾選 ${activeRescue.length} 項：`+activeRescue.join(' · '):'已關閉（高音消刺 · 爆音壓穩 · 弱音補量 · 動態消悶 · 消低頻噴麥 · 消高頻噴麥 · 去卡痰淨化）';
    $('post-deess-hz-value').textContent=$('post-deess-hz').value+' Hz';$('post-pitch-speed-value').textContent=$('post-pitch-speed').value+' ms';
    $('post-reverb-space-help').textContent=reverbSpacePresets[$('post-reverb-space').value]?.help??'';
    for(const band of ['low','mid','high'])$('post-eq-'+band+'-value').textContent=$('post-eq-'+band).value+' dB';
    $('post-reverb-value').textContent=$('post-reverb').value+'%';
    $('post-reverb-decay-value').textContent=$('post-reverb-decay').value+' 秒';
    $('post-reverb-predelay-value').textContent=$('post-reverb-predelay').value+' ms';
    for(const [id,unit] of [['reverb-brightness',''],['reverb-width','%'],['echo-amount','%'],['echo-time',' ms'],['echo-repeats',' 次'],['echo-feedback','%']])$('post-'+id+'-value').textContent=$('post-'+id).value+unit;
    const spatial=readSpatialEffects(),key=matchingRecordingScene(spatial),r=spatial.reverbOptions,t=spatial.reverbTone,e=spatial.echo;
    $('post-scene').value=key;
    $('post-scene-status').textContent=`${key?recordingScenes[key].label:'自訂空間效果'} · 殘響 ${spatial.reverb}% · ${reverbSpacePresets[r.space]?.label??r.space} · 尾音 ${r.decay} 秒 · 預延遲 ${r.preDelayMs} ms · 明亮 ${t.brightness} · 寬度 ${t.width}% · 回聲 ${e.amount}%${e.amount?`／${e.timeMs} ms／${e.repeats} 次／每次保留 ${e.feedback}%／${e.pingPong?'左右交替':'中央'}`:''}。`;
    const fxType=$('post-special-fx').value,fxAmt=Number($('post-special-fx-amount').value),fxPreset=specialFxPresets[fxType]??specialFxPresets.off;
    $('post-special-fx-amount-value').textContent=fxType==='off'?'關閉':fxAmt+'%';
    $('post-special-fx-help').textContent=fxPreset.help;
    $('post-special-fx-summary').textContent=fxType==='off'||fxAmt===0?'已關閉（共 30 種：電音／變聲 · 復古器材 · 搖滾律動 · 空間氛圍 · 迴音場地 · 調變濾波）':`已開啟：${fxPreset.shortLabel} · ${fxAmt}%`;
    const editable=!!(selected?.complete&&selected.rawBytes&&selected.post?.segments?.length);
    $('post-special-fx-amount').disabled=busy||!editable||fxType==='off';
    const bypass=$('mix-bypass').checked;
    if(bypass)$('post-special-fx-summary').textContent='已暫停全曲及局部創意特效，保留設定。';
    else if($('post-effect-regions').children.length)$('post-special-fx-summary').textContent+=' · 局部設定 '+$('post-effect-regions').children.length+' 段';
    const localFx=Array.from($('post-effect-regions').querySelectorAll('[data-field="specialFx"]')).filter(el=>!['inherit','off'].includes(el.value)).length;
    const globalFx=fxType!=='off'&&fxAmt>0;
    $('mix-fx-state').textContent=bypass?'已暫停全曲及局部創意特效，保留設定。':globalFx||localFx?
      [globalFx?fxPreset.shortLabel+' '+fxAmt+'%':'',localFx?'局部特效 × '+localFx:''].filter(Boolean).join(' · '):'選用 · 全曲或局部 · 可暫停比較';
    if(!bypass&&localFx&&!globalFx)$('post-special-fx-summary').textContent=$('mix-fx-state').textContent;
    $('pitch-note').textContent=+$('post-pitch-correction').value>0?'手動音準優先，自動微調暫停。':$('post-rescue-pitch').checked?'自動微調已啟用，避開電音段落。':'音準修正已關閉。';
    try{
      const rawMix=readMixSectionsFromDom({allowEmpty:true});
      $('post-mix-craft-summary').textContent=summarizeMixCraft({mixCraftEnabled:$('post-mix-craft-enabled').checked,mixSections:rawMix});
    }catch{
      $('post-mix-craft-summary').textContent=summarizeMixCraft({});
    }
    try{packageMenu.describe(readEffects());}catch(error){packageMenu.updateWarnings(null);$('post-master-status').textContent=error.message;}
    updateDirtyHint();
  }
  function readEmotionSettings(){return {softening:$('post-softening').value,effects:{eq:Object.fromEntries(['low','mid','high'].map(b=>[b,Number($('post-eq-'+b).value)])),compression:$('post-compression').value}};}
  function emotionLabels(){
    const settings=readEmotionSettings(),key=matchingRecordingEmotion(settings),preset=recordingEmotions[key];
    $('post-emotion').value=key;
    const strength={off:'關閉',light:'輕度',medium:'中度',strong:'強穩'};
    $('post-emotion-status').textContent=`${preset?.help??'已自行微調音色，可繼續調整或重新選擇情緒。'} EQ 低／中／高：${['low','mid','high'].map(b=>settings.effects.eq[b]).join('／')} dB · 壓縮：${strength[settings.effects.compression]??settings.effects.compression}${settings.softening!=='off'?` · 柔化：${strength[settings.softening]??settings.softening}`:''}。`;
  }
  function readSpatialEffects(){
    return {reverb:Number($('post-reverb').value),reverbOptions:{space:$('post-reverb-space').value,decay:Number($('post-reverb-decay').value),preDelayMs:Number($('post-reverb-predelay').value)},reverbTone:{brightness:Number($('post-reverb-brightness').value),width:Number($('post-reverb-width').value)},echo:{amount:Number($('post-echo-amount').value),timeMs:Number($('post-echo-time').value),repeats:Number($('post-echo-repeats').value),feedback:Number($('post-echo-feedback').value),pingPong:$('post-echo-pingpong').value==='on'}};
  }
  function setSpatialEffects(recipe){
    $('post-reverb').value=recipe.reverb;
    const reverb=reverbProfile(recipe.reverbOptions);
    const spaceSelect=$('post-reverb-space');
    spaceSelect.querySelectorAll('option[data-legacy="1"]').forEach(o=>o.remove());
    if(!Array.from(spaceSelect.options).some(o=>o.value===reverb.space)){
      const opt=document.createElement('option');opt.value=reverb.space;opt.dataset.legacy='1';
      opt.textContent=(reverbSpacePresets[reverb.space]?.label??reverb.space)+'（舊版保存空間）';
      spaceSelect.append(opt);
    }
    spaceSelect.value=reverb.space;$('post-reverb-decay').value=reverb.decay;$('post-reverb-predelay').value=reverb.preDelayMs;
    $('post-reverb-brightness').value=recipe.reverbTone?.brightness??0;$('post-reverb-width').value=recipe.reverbTone?.width??100;
    for(const [id,key,fallback] of [['amount','amount',0],['time','timeMs',300],['repeats','repeats',3],['feedback','feedback',40]])$('post-echo-'+id).value=recipe.echo?.[key]??fallback;
    $('post-echo-pingpong').value=recipe.echo?.pingPong?'on':'off';
    effectLabels();
  }
  for(const [key,preset] of Object.entries(recordingEmotions)){
    const option=document.createElement('option');option.value=key;option.textContent=preset.label+(key==='original'?'（預設，不額外調整音色）':'');$('post-emotion').append(option);
  }
  function addRegion(value){
    const row=document.createElement('div');row.className='post-region-row';
    for(const [key,label,min,max,step] of [['start','開始（秒）',0,3600,.01],['end','結束（秒）',0,3600,.01],['volume','人聲音量（%）',0,300,5]]){
      const field=document.createElement('label'),input=document.createElement('input');field.textContent=label;input.type='number';input.dataset.field=key;input.min=min;input.max=max;input.step=step;input.value=value[key];field.append(input);row.append(field);
    }
    const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='移除區段';remove.addEventListener('click',()=>{row.remove();updateDirtyHint();});row.append(remove);$('post-regions').append(row);
  }
  function addFade(value){
    const row=document.createElement('div');row.className='post-region-row post-fade-row';
    for(const [key,label] of [['start','開始（秒）'],['end','結束（秒）']]){
      const field=document.createElement('label'),input=document.createElement('input');field.textContent=label;input.type='number';input.dataset.field=key;input.min=0;input.max=3600;input.step=.01;input.value=value[key];field.append(input);row.append(field);
    }
    const field=document.createElement('label'),type=document.createElement('select');field.textContent='類型';type.dataset.field='type';
    for(const [key,label] of [['out','淡出至 0'],['in','從 0 淡入']]){const option=document.createElement('option');option.value=key;option.textContent=label;type.append(option);}
    type.value=value.type;field.append(type);row.append(field);
    const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='移除區間';remove.addEventListener('click',()=>{row.remove();updateDirtyHint();});row.append(remove);$('post-fades').append(row);
  }
  const MIX_KNOB_SPECS=[
    ['adt','寬體雙軌疊音（%）','number',0,100,5],
    ['subOctave','隱藏低八度（%）','number',0,100,5],
    ['airOctave','隱藏高八度（%）','number',0,100,5],
    ['duckSpace','空間閃避讓位（%）','number',0,100,5],
    ['throwEcho','句尾飛躍回聲（%）','number',0,100,5],
    ['throwMs','飛躍回聲間隔（ms）','number',100,1000,5],
    ['throwTailSec','句尾擷取長度（秒）','number',0.3,4.0,0.1],
    ['reverseSwell','反向殘響推升（%）','number',0,100,5],
    ['filterSweep','濾波展開','select',[['off','關閉'],['open_end','段尾展開'],['open_start','段首展開']]],
    ['backingDb','伴奏增減（dB）','number',-12,3,0.5],
    ['backingTone','伴奏音色','select',[['normal','原音'],['soft','柔化'],['thin','變薄']]],
    ['lift','副歌推舉（%）','number',0,100,5],
  ];
  function readMixSectionsFromDom({allowEmpty=false}={}){
    const rowsDom=Array.from($('post-mix-sections').children);
    if(!rowsDom.length&&allowEmpty)return [];
    return rowsDom.map(row=>{
      const obj={};
      for(const el of row.querySelectorAll('[data-field]')){
        const k=el.dataset.field;
        obj[k]=el.dataset.type==='text'||el.tagName==='SELECT'?el.value:(el.value===''?NaN:Number(el.value));
      }
      return obj;
    });
  }
  function addMixSectionRow(sec,{expand=false}={}){
    const row=document.createElement('div');row.className='post-mix-section-row';
    const data={name:'',start:0,end:5,...MIX_SECTION_DEFAULTS,...sec};
    const head=document.createElement('div');head.className='post-mix-row-head';
    const makeInput=(key,label,type,val,min,max,step)=>{
      const field=document.createElement('label'),input=document.createElement('input');
      field.textContent=label;input.type=type;input.dataset.field=key;input.dataset.type=type;
      if(type==='number'){input.min=min;input.max=max;input.step=step;}
      else input.maxLength=40;
      input.value=val??'';field.append(input);return field;
    };
    head.append(
      makeInput('name','區段名稱','text',data.name),
      makeInput('start','開始（秒）','number',data.start,0,3600,0.01),
      makeInput('end','結束（秒）','number',data.end,0,3600,0.01),
    );
    const presetField=document.createElement('label'),presetSel=document.createElement('select');
    presetField.textContent='角色預設';presetSel.dataset.field='preset';
    for(const key of mixCraftPresetOrder){
      const opt=document.createElement('option');opt.value=key;opt.textContent=mixCraftPresets[key].label;presetSel.append(opt);
    }
    presetSel.value=Object.hasOwn(mixCraftPresets,data.preset)?data.preset:'none';
    presetField.append(presetSel);head.append(presetField);
    row.dataset.previewMode='mix';
    const previewGroup=document.createElement('div');previewGroup.className='post-mix-preview-group';
    const previewBtn=document.createElement('button');previewBtn.type='button';previewBtn.className='secondary';previewBtn.dataset.mixPlay='1';previewBtn.textContent='▶ 試聽';
    previewBtn.addEventListener('click',()=>{
      if(mixPreview.rowEl===row&&mixPreview.audio&&!mixPreview.audio.paused){
        mixPreview.audio.pause();
        syncMixRowButtons(row,row.dataset.previewMode||'mix',false);
        return;
      }
      void playMixSection(row,row.dataset.previewMode||'mix');
    });
    const toggleGroup=document.createElement('div');toggleGroup.className='post-mix-ab-toggle';toggleGroup.setAttribute('role','group');toggleGroup.setAttribute('aria-label','試聽切換');
    const mixBtn=document.createElement('button');mixBtn.type='button';mixBtn.className='secondary';mixBtn.dataset.mixMode='mix';mixBtn.setAttribute('aria-pressed','true');mixBtn.textContent='混音';
    const origBtn=document.createElement('button');origBtn.type='button';origBtn.className='secondary';origBtn.dataset.mixMode='orig';origBtn.setAttribute('aria-pressed','false');origBtn.textContent='原音';
    mixBtn.addEventListener('click',()=>void playMixSection(row,'mix'));
    origBtn.addEventListener('click',()=>void playMixSection(row,'orig'));
    toggleGroup.append(mixBtn,origBtn);
    previewGroup.append(previewBtn,toggleGroup);
    head.append(previewGroup);
    const removeBtn=document.createElement('button');removeBtn.type='button';removeBtn.className='secondary';removeBtn.textContent='移除區段';
    removeBtn.addEventListener('click',()=>{if(mixPreview.rowEl===row)clearMixPreview();if(selected)userEditedMixFor.add(selected.id);row.remove();snapshotMixUi();effectLabels();});
    head.append(removeBtn);
    row.append(head);

    const previewBar=document.createElement('div');previewBar.className='post-mix-preview-bar';previewBar.hidden=true;
    const previewHead=document.createElement('div');previewHead.className='post-mix-preview-head';
    const previewStatus=document.createElement('span');previewStatus.className='post-mix-preview-status help';previewStatus.setAttribute('role','status');
    const previewActions=document.createElement('div');previewActions.className='post-mix-preview-actions';
    const loopBtn=document.createElement('button');loopBtn.type='button';loopBtn.className='secondary';loopBtn.dataset.mixLoop='1';loopBtn.setAttribute('aria-pressed',String(mixPreview.loop));loopBtn.textContent='🔁 循環';
    const closePreviewBtn=document.createElement('button');closePreviewBtn.type='button';closePreviewBtn.className='secondary';closePreviewBtn.dataset.mixClose='1';closePreviewBtn.textContent='收起';
    closePreviewBtn.addEventListener('click',()=>clearMixPreview());
    previewActions.append(loopBtn,closePreviewBtn);
    previewHead.append(previewStatus,previewActions);
    const previewAudio=document.createElement('audio');previewAudio.controls=true;previewAudio.preload='metadata';previewAudio.className='post-mix-preview-audio';previewAudio.loop=mixPreview.loop;
    loopBtn.addEventListener('click',()=>{
      mixPreview.loop=!mixPreview.loop;
      const pressed=String(mixPreview.loop);
      previewAudio.loop=mixPreview.loop;
      loopBtn.setAttribute('aria-pressed',pressed);
      document.querySelectorAll?.('[data-mix-loop]')?.forEach(b=>b.setAttribute('aria-pressed',pressed));
      document.querySelectorAll?.('.post-mix-preview-audio')?.forEach(a=>{a.loop=mixPreview.loop;});
    });
    previewAudio.addEventListener('pause',()=>{if(mixPreview.rowEl===row)syncMixRowButtons(row,row.dataset.previewMode||'mix',false);});
    previewAudio.addEventListener('ended',()=>{if(mixPreview.rowEl===row)syncMixRowButtons(row,row.dataset.previewMode||'mix',false);});
    previewAudio.addEventListener('play',()=>{if(mixPreview.rowEl===row)syncMixRowButtons(row,row.dataset.previewMode||'mix',true);});
    previewBar.append(previewHead,previewAudio);
    row.append(previewBar);

    const detail=document.createElement('details');detail.className='post-mix-detail';if(expand)detail.open=true;
    const sum=document.createElement('summary');sum.textContent='微調參數（12 項）';detail.append(sum);
    const grid=document.createElement('div');grid.className='post-mix-grid';
    for(const spec of MIX_KNOB_SPECS){
      const [key,label,kind]=spec;
      if(kind==='select'){
        const f=document.createElement('label'),sel=document.createElement('select');
        f.textContent=label;sel.dataset.field=key;
        for(const [v,t] of spec[3]){const opt=document.createElement('option');opt.value=v;opt.textContent=t;sel.append(opt);}
        sel.value=data[key];f.append(sel);grid.append(f);
      }else{
        grid.append(makeInput(key,label,'number',data[key],spec[3],spec[4],spec[5]));
      }
    }
    detail.append(grid);row.append(detail);

    presetSel.addEventListener('change',()=>{
      const p=mixCraftPresets[presetSel.value];if(!p)return;
      if(selected)userEditedMixFor.add(selected.id);
      for(const [k,v] of Object.entries(p.values)){
        if(k==='preset')continue;
        const el=row.querySelector(`[data-field="${k}"]`);
        if(el)el.value=v;
      }
      if(presetSel.value!=='none')$('post-mix-craft-enabled').checked=true;
      invalidateMixPreview();
      snapshotMixUi();
      effectLabels();
    });
    $('post-mix-sections').append(row);
  }
  async function resolveRecordingSegments(row){
    const duration=row?.sourceSeconds??row?.seconds??0;
    const compParts=row?.segmentComposition?.draft?.parts;
    if(Array.isArray(compParts)&&compParts.length){
      return {parts:compParts,source:'composition',duration};
    }
    const cacheId=row?.post?.reference?.cacheId;
    if(cacheId){
      try{
        const res=await store.request('/library/'+encodeURIComponent(cacheId)+'/segments');
        if(res.ok){
          const body=await res.json();
          if(Array.isArray(body?.draft?.parts)&&body.draft.parts.length){
            return {parts:body.draft.parts,source:'saved',duration};
          }
        }
      }catch{}
      try{
        const rec=recoverSegmentDraft(allRows,{version:1,key:cacheId,duration:row.post.reference.duration||duration,baseId:null,parts:[]});
        if(Array.isArray(rec?.parts)&&rec.parts.length){
          return {parts:rec.parts,source:'recovered',duration};
        }
      }catch{}
    }
    return {parts:[],source:'none',duration};
  }
  async function loadDefaultMixSegments(row,{force=false}={}){
    if(!row)return;
    const {parts,duration}=await resolveRecordingSegments(row);
    if(selected?.id!==row.id)return;
    const sections=segmentsToMixSections(parts,row.post?.segments??null,duration||3600);
    if(sections.length)mixSegmentCache.set(row.id,sections);
    if(!force&&(userEditedMixFor.has(row.id)||mergedMixFor.has(row.id)||!sections.length))return;
    if(force)mergedMixFor.delete(row.id);
    $('post-mix-sections').replaceChildren();
    sections.forEach(s=>addMixSectionRow(s));
    snapshotMixUi();
    $('post-mix-source-note').classList.remove('is-locked');
    $('post-mix-source-note').textContent=sections.length
      ?`已自動帶入錄音分段（共 ${sections.length} 段，皆為原聲無加工）。`
      :'找不到錄音分段，可自行新增區間。';
    effectLabels();
  }
  function setEffects(value,{resetMix=false}={}){
    const recipe=vocalEffects(value);
    levelMatch=recipe.levelMatch===true;
    const {cleanup:c,pitchCorrection:p,rescue:r}=repairSettings(recipe);
    for(const [id,key] of [['noise','noise'],['deess','deess'],['deess-hz','deessHz'],['breath','breath']])$('post-'+id).value=c[key];
    for(const {id,key} of rescueOptions)$('post-rescue-'+id).checked=!!r[key];
    $('post-pitch-correction').value=p.amount;$('post-pitch-target').value=p.target;$('post-pitch-speed').value=p.speedMs;$('post-pitch-vibrato').value=p.preserveVibrato?'on':'off';
    $('post-hpf').value=recipe.hpfHz??0;
    $('post-clarity').value=recipe.clarity??0;
    $('post-warmth').value=recipe.warmth??0;
    $('post-deharsh').value=recipe.deharsh??0;
    $('post-punch').value=recipe.punch??0;
    $('post-air').value=recipe.air??0;
    $('post-doubler').value=recipe.doubler??0;
    $('post-ducking').value=recipe.ducking??0;
    $('post-normalize').checked=!!recipe.normalize;
    for(const band of ['low','mid','high'])$('post-eq-'+band).value=recipe.eq[band];
    $('post-compression').value=recipe.compression;setSpatialEffects(recipe);
    $('mix-bypass').checked=!!recipe.specialFxBypass;
    const sfx=recipe.specialFx??{type:'off',amount:75};
    $('post-special-fx').value=sfx.type;
    $('post-special-fx-amount').value=sfx.type==='off'?75:sfx.amount;
    $('post-effect-regions').replaceChildren();(recipe.effectRegions??[]).forEach(addEffectRegion);
    $('post-regions').replaceChildren();recipe.regions.forEach(addRegion);
    $('post-fades').replaceChildren();(recipe.fades??[]).forEach(addFade);
    const key=mixSlotKey();
    if(resetMix&&key)mixUiRows.delete(key);
    $('post-mix-craft-enabled').checked=recipe.mixCraftEnabled===true;
    const active=recipe.mixSections??[];
    let rowsToRender=active;
    if(!resetMix&&key){
      const savedUi=mixUiRows.get(key);
      const cached=selected?mixSegmentCache.get(selected.id):null;
      if(active.length){
        if(savedUi?.length&&active.every(a=>savedUi.some(u=>Math.abs(u.start-a.start)<0.01&&Math.abs(u.end-a.end)<0.01&&u.preset===a.preset))){
          rowsToRender=savedUi;
        }else if(cached?.length&&selected&&!mergedMixFor.has(selected.id)){
          rowsToRender=mergeCachedNeutralSegments(active,cached);
        }
      }else if(savedUi?.length){
        rowsToRender=savedUi;
      }else if(cached?.length&&selected&&!mergedMixFor.has(selected.id)){
        rowsToRender=cached;
      }
    }
    $('post-mix-sections').replaceChildren();
    rowsToRender.forEach(s=>addMixSectionRow(s));
    if(resetMix){
      $('post-mix-source-note').classList.remove('is-locked');
      $('post-mix-source-note').textContent='預設可自動帶入錄音分段（皆為原聲無加工）；若不要，可一鍵合併全部並自行新增區間。';
    }
    effectLabels();
  }
  function addEffectRegion(value){
    const row=document.createElement('div');row.className='post-effect-region-row';
    for(const [key,label,min,max,step] of [['start','開始（秒）',0,3600,.01],['end','結束（秒）',0,3600,.01],['reverb','殘響（%）',0,100,1],['decay','尾音（秒）',.2,10,.1],['echo','回聲（%）',0,100,1]]){
      const field=document.createElement('label'),input=document.createElement('input');field.textContent=label;input.type='number';input.dataset.field=key;input.min=min;input.max=max;input.step=step;input.value=value[key];field.append(input);row.append(field);
    }
    const fxField=document.createElement('label'),fxSelect=document.createElement('select');
    fxField.textContent='特殊效果';fxSelect.dataset.field='specialFx';
    for(const [k,label] of [['inherit','跟隨全曲'],['off',specialFxPresets.off.label]]){
      const opt=document.createElement('option');opt.value=k;opt.textContent=label;fxSelect.append(opt);
    }
    for(const grp of specialFxGroups){
      const og=document.createElement('optgroup');og.label=grp.label;
      for(const id of grp.items){
        const opt=document.createElement('option');opt.value=id;opt.textContent=specialFxPresets[id].label;og.append(opt);
      }
      fxSelect.append(og);
    }
    fxSelect.value=value.specialFx??'inherit';fxField.append(fxSelect);row.append(fxField);
    const amtField=document.createElement('label'),amtInput=document.createElement('input');
    amtField.textContent='特效強度（%）';amtInput.type='number';amtInput.dataset.field='specialFxAmount';amtInput.min=0;amtInput.max=100;amtInput.step=5;amtInput.value=value.specialFxAmount??75;
    const syncAmt=()=>{const active=fxSelect.value!=='inherit'&&fxSelect.value!=='off';amtInput.disabled=!active;if(active&&Number(amtInput.value)===0)amtInput.value=75;};
    syncAmt();fxSelect.addEventListener('change',syncAmt);
    amtField.append(amtInput);row.append(amtField);
    const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='移除區段';remove.addEventListener('click',()=>{row.remove();effectLabels();});row.append(remove);$('post-effect-regions').append(row);
  }
  function readEffects(step='6'){
    const rescue=Object.fromEntries(rescueOptions.map(({id,key})=>[key,$('post-rescue-'+id).checked]));
    const repair=repairSettings({cleanup:{noise:Number($('post-noise').value),deess:Number($('post-deess').value),deessHz:Number($('post-deess-hz').value),breath:Number($('post-breath').value)},pitchCorrection:{amount:Number($('post-pitch-correction').value),target:$('post-pitch-target').value,speedMs:Number($('post-pitch-speed').value),preserveVibrato:$('post-pitch-vibrato').value==='on'},rescue});
    const space=Number(step)>=5;
    const regions=!space?[]:Array.from($('post-regions').children,row=>Object.fromEntries(Array.from(row.querySelectorAll('input'),input=>[input.dataset.field,input.value===''?NaN:Number(input.value)])));
    const fades=!space?[]:Array.from($('post-fades').children,row=>Object.fromEntries(Array.from(row.querySelectorAll('input,select'),input=>[input.dataset.field,input.tagName==='SELECT'?input.value:input.value===''?NaN:Number(input.value)])));
    const effectRegions=!space&&step!=='FX'?[]:Array.from($('post-effect-regions').children,row=>Object.fromEntries(Array.from(row.querySelectorAll('input,select'),input=>[input.dataset.field,input.tagName==='SELECT'?input.value:input.value===''?NaN:Number(input.value)])));
    const echo={amount:Number($('post-echo-amount').value),timeMs:Number($('post-echo-time').value),repeats:Number($('post-echo-repeats').value),feedback:Number($('post-echo-feedback').value),pingPong:$('post-echo-pingpong').value==='on'};
    const customEcho=echo.amount||echo.timeMs!==300||echo.repeats!==3||echo.feedback!==40||echo.pingPong;
    const specialFx={type:$('post-special-fx').value,amount:Number($('post-special-fx-amount').value)};
    const mixCraftEnabled=space&&$('post-mix-craft-enabled').checked;
    const mixSections=!space?[]:readMixSectionsFromDom({allowEmpty:true});
    return vocalEffects({...repair,specialFxBypass:$('mix-bypass').checked,hpfHz:Number($('post-hpf').value),clarity:Number($('post-clarity').value),warmth:Number($('post-warmth').value),deharsh:Number($('post-deharsh').value),punch:Number($('post-punch').value),air:Number($('post-air').value),doubler:Number($('post-doubler').value),ducking:Number($('post-ducking').value),specialFx,normalize:$('post-normalize').checked,...(levelMatch?{levelMatch:true}:{}),eq:Object.fromEntries(['low','mid','high'].map(band=>[band,Number($('post-eq-'+band).value)])),compression:$('post-compression').value,reverb:Number($('post-reverb').value),reverbOptions:{space:$('post-reverb-space').value,decay:Number($('post-reverb-decay').value),preDelayMs:Number($('post-reverb-predelay').value)},reverbTone:{brightness:Number($('post-reverb-brightness').value),width:Number($('post-reverb-width').value)},...(customEcho?{echo}:{}),effectRegions,regions,fades,mixCraftEnabled,mixSections});
  }
  function setEdit(value){
    const edit=recordingEdit(value);
    for(const key of ['start','end','fadeIn','fadeOut'])$('post-edit-'+key).value=edit[key]??'';
  }
  function readEdit(){return recordingEdit(Object.fromEntries(['start','end','fadeIn','fadeOut'].map(key=>{const value=$('post-edit-'+key).value;return [key,value===''?(key==='end'?null:NaN):Number(value)];})));}
  function originalPlayhead(){return Math.round((mixPreview.audio&&!mixPreview.audio.paused?mixPreview.start+(mixPreview.audio.currentTime||0):(audition?.position()??stagePlayer.position()??(($('post-audio').currentTime||0)+(selected?.postEdit?.start||0))))*100)/100;}
  function referenceName(ref) {
    if(!ref)return '尚未載入';
    return `${(ref.pitchMethod||'yin').toUpperCase()} · ${({demucs:'Demucs','bs-roformer':'BS-RoFormer','mel-roformer':'Mel-Band RoFormer'})[ref.separationModel]||'Demucs'} · ${ref.separationMethod==='residual'?'二次分離＋相減':'單次分離'} · ${ref.vocalMode==='lead'?'主唱':'人聲'} · ${Math.round(ref.duration??ref.frames.length*ref.step)} 秒`;
  }
  function controls(){
    audition?.controls(busy);
    const editable=!!(selected?.complete&&selected.rawBytes&&selected.post?.segments?.length);
    $('post-diagnostic').disabled=busy||!editable;
    for(const action of ['preview','download','delete'])$('selected-recording-'+action).disabled=busy||!selected;
    $('selected-recording-mv').disabled=busy||!selected?.complete;
    $('selected-recording-quickmv').disabled=busy||!selected?.complete;
    $('post-delete-all').disabled=busy||!rows.length||isRecording();
    $('selected-recording-edit').disabled=busy||!editable;
    $('selected-recording-voice').disabled=busy||!selected||!(selected.mode==='voice'||editable);
    $('selected-recording-voice').title=selected&&selected.mode!=='voice'&&!editable?'這筆錄音未保留獨立歌聲，無法只聽人聲。':'';
    $('post-recording').disabled=busy;$('score-recording').disabled=busy;
    if($('post-filter-current'))$('post-filter-current').disabled=busy||!reference();
    $('post-delay').disabled=busy||!editable;$('remix-delay').disabled=busy||!editable;
    $('post-reference-source').disabled=busy||!editable;
    $('post-difficulty').disabled=busy||!editable;
    $('post-softening').disabled=busy||!editable;
    packageMenu.controls(!busy&&editable);
    stagePlayer.controls(selected,!busy&&editable);
    for(const id of ['mix-pitch','mix-tone','mix-space','post-effects-reset'])$(id).disabled=busy||!editable;
    for(const id of ['post-mix-craft-enabled','post-mix-recommend-style','post-mix-recommend','post-mix-load-segments','post-mix-merge-all','post-mix-section-add','post-mix-bpm','post-mix-bpm-auto','post-mix-tap','post-mix-div-quarter','post-mix-div-dotted8','post-mix-div-eighth'])$(id).disabled=busy||!editable;
    const mixNote=$('post-mix-source-note');
    if(mixNote){
      if(!selected){
        mixNote.classList.add('is-locked');
        mixNote.textContent='⚠️ 目前尚未選取錄音，無法啟用分段混音技巧；請先在最上方「選擇已保存的錄音」挑選一筆錄音（若清單空白，請取消勾選「只顯示目前歌曲音軌」）。';
      }else if(!editable){
        mixNote.classList.add('is-locked');
        mixNote.textContent='⚠️ 這筆錄音未保留獨立原始歌聲，無法啟用分段混音技巧。';
      }else{
        mixNote.classList.remove('is-locked');
        if(mixNote.textContent.startsWith('⚠️')){
          const count=$('post-mix-sections').children.length;
          mixNote.textContent=count
            ?`已自動帶入錄音分段（共 ${count} 段，皆為原聲無加工）。`
            :'預設可自動帶入錄音分段（皆為原聲無加工）；若不要，可一鍵合併全部並自行新增區間。';
        }
      }
    }
    $('post-rescue-fields').disabled=busy||!editable;
    $('post-effects-fields').disabled=busy||!editable;
    $('post-special-fx-fields').disabled=busy||!editable;
    $('post-special-fx-amount').disabled=busy||!editable||$('post-special-fx').value==='off';
    $('post-edit-fields').disabled=busy||!editable;
    for(const key of ['start','end'])$('post-edit-'+key+'-now').disabled=busy||!editable||(!$('post-audio').getAttribute('src')&&!audition?.playing()&&stagePlayer.position()===null);
    $('post-voice-level').disabled=busy||!editable;
    $('post-backing-level').disabled=busy||!editable||selected?.mode!=='mix';
    const current=reference();let referenceError='';
    if(editable&&$('post-reference-source').value==='current')try{referenceForRescore(selected.post,current);}catch(error){referenceError=error.message;}
    $('post-reference-info').textContent=editable?`錄音原始基準：${referenceName(selected.post.reference)}。目前已載入：${referenceName(current)}。${referenceError||($('post-reference-source').value==='current'?'這次使用目前已載入基準，保留錄音當時的遮罩、八度與評分範圍，難度使用「評分設定」中的重新評分難度。':'這次使用錄音當時的基準；換歌曲庫版本不會自動套用。')}`:'';
    $('post-rescore').disabled=busy||!editable||!!referenceError;$('post-remix').disabled=busy||!editable;$('post-mp3').disabled=busy||!selected;
    $('post-audition-quick').disabled=busy||!editable;
    updateDirtyHint();
  }
  function syncLineageHighlight(){
    const byId=new Map(allRows.map(r=>[r.id,r]));
    const selectedId=selected?.id||'';
    const selectedRoot=selected?recordingLineageRoot(selected,byId):'';
    for(const selectEl of [$('post-recording'),$('score-recording')]){
      if(!selectEl)continue;
      for(const o of selectEl.options){
        if(!o.value){o.classList.remove('lineage-match','lineage-current');continue;}
        const row=byId.get(o.value);
        const inFamily=Boolean(selectedRoot&&row&&recordingLineageRoot(row,byId)===selectedRoot);
        const isCurrent=Boolean(selectedId&&o.value===selectedId);
        o.classList.toggle('lineage-match',inFamily);
        o.classList.toggle('lineage-current',isCurrent);
        const base=o.dataset.baseLabel??o.textContent;
        o.dataset.baseLabel=base;
        o.textContent=inFamily?'● '+base:base;
      }
    }
    window.dispatchEvent(new CustomEvent('recording-post-selected',{detail:{id:selectedId,rootId:selectedRoot}}));
  }
  function choose({preserveComparison=false}={}){
    if(preserveComparison)audition?.remember();
    clearAudio();previewSources=null;selected=rows.find(x=>x.id===$('post-recording').value)||null;
    $('score-recording').value=$('post-recording').value;
    syncLineageHighlight();
    $('rescore-status').textContent=selected?'已選取錄音，可調整設定後重新評分。':'請先保存一段演唱錄音。';
    $('post-reference-source').value='original';
    $('post-softening').value=selected?.vocalSoftening?.strength||'off';
    // Both drafts agree: saved settings, or the dry default.
    const initialFx=initialRecordingEffects(selected);
    setEffects(initialFx);
    setEdit(selected?.postEdit);
    $('post-edit-info').textContent=selected?`原始錄音約 ${(selected.sourceSeconds??selected.seconds).toFixed(2)} 秒；目前成品 ${selected.seconds.toFixed(2)} 秒。剪輯秒數以套用延時後、尚未裁切的完整錄音為準。${selected.postEdit?.start?`目前播放器 0 秒對應原始錄音 ${selected.postEdit.start} 秒。`:''}`:'';
    const volume=recordingVolume(selected?.postVolume);
    $('post-voice-level').value=volume.voice;$('post-backing-level').value=volume.backing;
    volumeLabels();
    $('post-difficulty').value='standard';
    $('post-delay').value=selected?.postResult?.delayMs??selected?.post?.offsetMs??0;
    $('remix-delay').value=$('post-delay').value;
    $('post-info').textContent=selected?(selected.post&&selected.rawBytes?'已保存乾淨歌聲、播放位置與當次基準，可重評／重合成。':'此錄音未保存後處理來源，可轉 MP3 下載。'): '請先保存一段演唱錄音。';
    $('post-location').textContent=selected?._archiveRoot?`這筆錄音存放在：${selected._archiveRoot}`:'';
    stagePlayer.reset(selected);if(!preserveComparison)packageMenu.reset(selected);
    audition?.reset(selected,{preserve:preserveComparison});
    showScore();controls();
    if(selected&&!initialFx?.mixSections?.length&&!userEditedMixFor.has(selected.id)&&!mergedMixFor.has(selected.id))void loadDefaultMixSegments(selected);
    void syncDefaultMixBpm(selected);
  }
  function showScore(){const r=selected?.postResult;$('post-score').textContent=r?`${r.source==='rmvpe-v1'?'音檔重評（RMVPE）':r.source==='decoded-voice-v1'?'音檔重評':'舊版即時資料重評'} · ${r.referenceSource==='current'?'改用已載入基準':'錄音當時基準'} ${(r.reference?.pitchMethod||selected.post?.reference?.pitchMethod||'yin').toUpperCase()} · ${scoringProfile(r.scoring?.difficulty??selected.post?.scoring?.difficulty).label} · 校正 ${r.delayMs} ms · 總分 ${r.score??'—'} · 音準 ${r.pitch} · 進拍 ${r.rhythm} · 完整度 ${r.coverage} · 可計分旋律 ${r.referenceSeconds} 秒${r.baseline ? ` · 同音檔 0 ms 進拍 ${r.baseline.rhythm}` : ''}`:'';}
  function applyFilter({keepSelection=true}={}){
    const ref=reference(),scoped=isScoped();
    rows=scoped?allRows.filter(row=>matchesRecordingReference(row,ref)):[...allRows];
    const scopedCount=ref?allRows.filter(row=>matchesRecordingReference(row,ref)).length:allRows.length;
    if($('post-filter-label'))$('post-filter-label').textContent=ref?`只顯示目前歌曲音軌（${scopedCount}／${allRows.length} 筆）`:`只顯示目前歌曲音軌（未載入歌曲，顯示全部 ${allRows.length} 筆）`;
    $('post-delete-all').textContent=scoped?'清除此音軌全部':'清除全部';
    const old=$('post-recording').value;
    const options=rows.map(row=>{const o=document.createElement('option');o.value=row.id;const labelText=`${row.title}${recordingEffectsSuffix(row)}${recordingSofteningSuffix(row)}${recordingTuningSuffix(row)}${recordingDelaySuffix(row)?" "+recordingDelaySuffix(row):""} · ${new Date(row.created).toLocaleString()}`;o.dataset.baseLabel=labelText;o.textContent=labelText;return o;});
    const emptyText=scoped?'目前歌曲音軌尚無已保存錄音':'尚無錄音';
    const makeEmpty=()=>{const o=document.createElement('option');o.value='';o.textContent=emptyText;return o;};
    $('post-recording').replaceChildren(...(options.length?options:[makeEmpty()]));
    $('score-recording').replaceChildren(...(options.length?options.map(o=>o.cloneNode(true)):[makeEmpty()]));
    if(keepSelection&&rows.some(r=>r.id===old)){
      $('post-recording').value=old;
      if(selected?.id===old){selected=rows.find(r=>r.id===old);$('score-recording').value=old;syncLineageHighlight();controls();return;}
    }
    if(!busy)choose();else controls();
  }
  function refresh(value){allRows=value.filter(isPostRecording);applyFilter({keepSelection:true});}
  function select(id,{scroll=true}={}){
    if(!allRows.some(row=>row.id===id))return;
    if(!rows.some(row=>row.id===id)&&$('post-filter-current')?.checked){
      $('post-filter-current').checked=false;
      applyFilter({keepSelection:false});
      window.dispatchEvent(new Event('recording-post-scope-changed'));
    }
    if(!rows.some(row=>row.id===id))return;
    $('post-recording').value=id;choose();if(scroll){window.dispatchEvent(new CustomEvent('sing-switch-tab',{detail:{tab:'post'}}));$('recording-post').scrollIntoView({block:'start'});}
  }
  function referenceChanged(){if(!busy)applyFilter({keepSelection:true});else controls();}
  async function run(action,target='post-status'){if(busy||!selected)return;statusTarget=target;busy=true;controls();try{const row=selected;await stop();pause();if(row)await action(row);}catch(error){status(error.message);}finally{busy=false;controls();statusTarget='post-status';}}
  $('selected-recording-preview').addEventListener('click',()=>run(async row=>{
    clearAudio();
    showPostAudio(await store.blob(row),{badge:'▶ 成品試聽',title:row.title+recordingEffectsSuffix(row)+recordingSofteningSuffix(row)+recordingDelaySuffix(row)});
    await $('post-audio').play();
    status('正在試聽：'+row.title+recordingEffectsSuffix(row)+recordingSofteningSuffix(row)+recordingDelaySuffix(row));
  }));
  $('selected-recording-voice').addEventListener('click',()=>run(async row=>{
    clearAudio();status('正在準備人聲試聽…');
    let blob;
    if(row.mode==='voice')blob=await store.blob(row);
    else{
      const context=new AudioContext({sinkId:{type:'none'}});
      try{
        const source=await store.blob(row,'voice');
        if(!source.size||source.size!==row.rawBytes)throw new Error('原始歌聲不完整，無法只聽人聲。');
        const raw=await context.decodeAudioData(await source.arrayBuffer());
        // Audition the saved recipe, never pending edits or a re-scoring offset.
        const delayMs=row.appliedDelayMs??(row.parentId?row.delayMs:0)??0;
        // Original-singer replacement belongs to the full mix. Solo needs only
        // the recorded singer; retain the mix mode so saved gain stays identical.
        const singerOnly={...row,post:{...row.post,originalVocals:null,originalAudio:null}};
        blob=wavBlob(await remixRecording(raw,[],singerOnly,delayMs,{softening:row.vocalSoftening?.strength||'off',volume:row.postVolume,effects:row.vocalEffects,progress:status}));
      }finally{await context.close();}
    }
    showPostAudio(blob,{badge:'▶ 純人聲試聽',title:row.title+recordingEffectsSuffix(row)+recordingSofteningSuffix(row)+recordingDelaySuffix(row)});
    await $('post-audio').play();
    status('只聽人聲：'+row.title+recordingEffectsSuffix(row)+recordingSofteningSuffix(row)+recordingDelaySuffix(row)+'（已保存的效果）');
  }));
  $('selected-recording-download').addEventListener('click',()=>run(async row=>{
    download(await store.blob(row),row);status('已開始下載選取的錄音。');
  }));
  // SING2MV: quick MV (audio-reactive card) or full MV (MV workspace); both take the saved result.
  for(const [id,mode] of [['selected-recording-mv','full'],['selected-recording-quickmv','quick']])$(id).addEventListener('click',()=>run(async row=>{
    clearAudio();
    const blob=await store.blob(row);
    if(await mv.open({videoId:row.videoId,recordingId:row.id,title:row.title,blob,mode,label:`${row.title} · 已保存後處理成品 · ${new Date(row.created).toLocaleString()}`}))status('已把選取的成品交給「MV」工作區；使用已保存的音量、效果與剪輯，尚未重新合成的調整不會套用。');
  }));
  $('selected-recording-edit').addEventListener('click',()=>{
    if(busy||!selected)return;
    $('mix-step-1').open=true;
    $('remix-delay').scrollIntoView({block:'center'});$('remix-delay').focus({preventScroll:true});
  });
  $('selected-recording-delete').addEventListener('click',()=>{
    if(busy||!selected)return;
    if(!localizedConfirm('刪除這筆錄音、原始歌聲及其後處理資料？此操作無法復原。\n'+selected.title+' · '+new Date(selected.created).toLocaleString()))return;
    run(async row=>{clearAudio();await store.delete(row.id);await onDelete();choose();status('已刪除選取的錄音。');});
  });
  $('post-delete-all').addEventListener('click',()=>{
    if(busy||!rows.length)return;
    const receipt=$('post-clear-result'),report=text=>{receipt.hidden=false;receipt.textContent=text;};
    if(isRecording()){report('請先結束錄音，再清除後處理清單。');return;}
    const targets=[...rows],scoped=isScoped();
    const prompt=scoped
      ?`清除目前歌曲音軌的全部 ${targets.length} 筆？只會刪除這首歌／目前 Key 的已保存錄音與後製成品，其他歌曲與其他 Key 的錄音保留。\n待確認錄音、分段素材及歌曲庫保留。此操作無法復原。`
      :`清除錄音後處理清單的全部 ${targets.length} 筆？包含所有歌曲的已保存錄音與後製成品，以及各筆附帶的人聲和後處理資料。\n待確認錄音、分段素材及歌曲庫保留。此操作無法復原。`;
    if(!localizedConfirm(prompt))return;
    run(async()=>{
      clearAudio();let deleted=0;const errors=[];
      report(`正在清除：0／${targets.length} 筆…`);
      for(const row of targets){
        try{await store.delete(row.id);deleted++;}catch(error){errors.push(error.message);}
        report(`正在清除：${deleted+errors.length}／${targets.length} 筆，已刪除 ${deleted} 筆${errors.length?`，失敗 ${errors.length} 筆`:''}…`);
      }
      try{await onDelete();choose();report(`已刪除 ${deleted} 筆；${scoped?'目前音軌清單':'後處理清單'}剩餘 ${rows.length} 筆。${errors.length?`${errors.length} 筆未刪除，可重試：${errors[0]}`:'待確認錄音與分段素材保留。'}`);}
      catch(error){report(`已刪除 ${deleted} 筆；清單更新失敗，請重新整理確認：${error.message}`);}
    });
  });
  $('post-filter-current')?.addEventListener('change',()=>{applyFilter({keepSelection:true});window.dispatchEvent(new Event('recording-post-scope-changed'));});
  $('post-audio').addEventListener('play',()=>{clearMixPreview();stagePlayer.clear();audition?.stop();pause();$('post-audio-box')?.classList.remove('is-fresh');$('post-audio-box')?.classList.add('is-playing');});
  for(const ev of ['pause','ended'])$('post-audio').addEventListener(ev,()=>{$('post-audio-box')?.classList.remove('is-playing');});
  $('post-recording').addEventListener('change',choose);
  $('score-recording').addEventListener('change',()=>{$('post-recording').value=$('score-recording').value;choose();});
  $('post-delay').addEventListener('input',()=>{$('remix-delay').value=$('post-delay').value;updateDirtyHint();});
  $('remix-delay').addEventListener('input',()=>{$('post-delay').value=$('remix-delay').value;updateDirtyHint();});
  $('post-reference-source').addEventListener('change',controls);
  function volumeLabels(){
    $('post-voice-value').textContent=$('post-voice-level').value+'%';
    $('post-backing-value').textContent=$('post-backing-level').value+'%';
    try{packageMenu.updateWarnings(readEffects());}catch{packageMenu.updateWarnings(null);}
    updateDirtyHint();
  }
  for(const id of ['post-voice-level','post-backing-level'])$(id).addEventListener('input',volumeLabels);
  for(const id of ['noise','deess','deess-hz','breath','pitch-correction','pitch-speed'])$('post-'+id).addEventListener('input',effectLabels);
  for(const id of ['pitch-target','pitch-vibrato'])$('post-'+id).addEventListener('change',effectLabels);
  for(const id of ['post-hpf','post-clarity','post-warmth','post-deharsh','post-punch','post-air','post-doubler','post-ducking','post-eq-low','post-eq-mid','post-eq-high','post-reverb','post-reverb-decay','post-reverb-predelay','post-reverb-brightness','post-reverb-width','post-echo-amount','post-echo-time','post-echo-repeats','post-echo-feedback'])$(id).addEventListener('input',effectLabels);
  for(const {id} of rescueOptions)$('post-rescue-'+id).addEventListener('change',effectLabels);
  $('post-rescue-reset').addEventListener('click',()=>{for(const {id} of rescueOptions)if(id!=='pitch')$('post-rescue-'+id).checked=false;effectLabels();});
  $('post-normalize').addEventListener('change',effectLabels);
  $('post-effect-regions').addEventListener('change',effectLabels);
  $('mix-bypass').addEventListener('change',effectLabels);
  $('post-reverb-space').addEventListener('change',()=>{
    const preset=reverbSpacePresets[$('post-reverb-space').value];
    if(preset){$('post-reverb-decay').value=preset.decay;$('post-reverb-predelay').value=preset.preDelayMs;}
    effectLabels();
  });
  $('post-echo-pingpong').addEventListener('change',effectLabels);
  for(const id of ['post-softening','post-compression'])$(id).addEventListener('change',effectLabels);
  $('post-emotion').addEventListener('change',()=>{
    const preset=recordingEmotions[$('post-emotion').value];if(!preset)return;
    audition?.stop();
    $('post-softening').value=preset.softening;
    for(const band of ['low','mid','high'])$('post-eq-'+band).value=preset.eq[band];
    $('post-compression').value=preset.compression;effectLabels();
    $('post-audition-status').textContent=`已套用 ${$('post-ab-editor').dataset.slot.toUpperCase()} 組「${preset.label}」音色，空間設定保留；按試聽聽取新效果，滿意後重新合成另存。`;
  });
  $('post-scene').addEventListener('change',()=>{
    const scene=recordingScenes[$('post-scene').value];if(!scene)return;
    audition?.stop();setSpatialEffects(scene.effects);
    $('post-audition-status').textContent=`已套用${$('post-ab-editor').dataset.slot.toUpperCase()} 組「${scene.label}」，按試聽聽取新效果；滿意後重新合成另存。`;
  });
  $('post-special-fx').addEventListener('change',()=>{
    if($('post-special-fx').value!=='off'&&Number($('post-special-fx-amount').value)===0)$('post-special-fx-amount').value=75;
    effectLabels();
  });
  $('post-special-fx-amount').addEventListener('input',effectLabels);
  $('post-special-fx-reset').addEventListener('click',()=>{$('post-special-fx').value='off';$('post-special-fx-amount').value=75;effectLabels();});
  $('post-effects-reset').addEventListener('click',()=>{if(!localizedConfirm('重設目前組別所有效果、局部音量、淡入淡出及特效？'))return;const k=mixSlotKey();if(k)mixUiRows.delete(k);packageMenu.clear();$('post-softening').value='off';setEffects(defaultRecordingEffects());});
  $('post-audition-quick').addEventListener('click',()=>{$('post-audition-panel').open=true;void audition?.playCurrent();$('post-audition-panel').scrollIntoView({block:'start'});});
  $('post-edit-reset').addEventListener('click',()=>{setEdit();updateDirtyHint();});
  for(const id of ['post-edit-start','post-edit-end','post-edit-fadeIn','post-edit-fadeOut'])$(id).addEventListener('input',updateDirtyHint);
  for(const id of ['post-regions','post-fades','post-effect-regions','post-mix-sections']){$(id).addEventListener('input',updateDirtyHint);$(id).addEventListener('change',updateDirtyHint);}
  $('post-mix-craft-enabled').addEventListener('change',()=>{
    if(selected)userEditedMixFor.add(selected.id);
    if($('post-mix-craft-enabled').checked&&$('post-mix-sections').children.length===0){
      const limit=selected?.sourceSeconds??selected?.seconds??3600;
      const starters=recommendMixSections([],limit,'chorus_only',originalPlayhead());
      starters.forEach(s=>addMixSectionRow(s,{expand:true}));
      $('post-mix-source-note').classList.remove('is-locked');
      $('post-mix-source-note').textContent=`已套用「${mixCraftRecommendStyles.chorus_only.label}」推薦配置（共 ${starters.length} 段），可直接按「▶ 試聽」或再微調。`;
    }
    snapshotMixUi();
    effectLabels();
  });
  $('post-mix-sections').addEventListener('input',()=>{if(selected)userEditedMixFor.add(selected.id);invalidateMixPreview();snapshotMixUi();effectLabels();});
  $('post-mix-sections').addEventListener('change',()=>{if(selected)userEditedMixFor.add(selected.id);invalidateMixPreview();snapshotMixUi();effectLabels();});
  $('post-mix-recommend').addEventListener('click',()=>{
    if(!selected)return;
    const style=$('post-mix-recommend-style').value;
    const limit=selected?.sourceSeconds??selected?.seconds??3600;
    let cur=[];
    try{cur=readMixSectionsFromDom({allowEmpty:true}).filter(s=>Number.isFinite(s.start)&&Number.isFinite(s.end)&&s.end>s.start);}catch{}
    const next=recommendMixSections(cur,limit,style,originalPlayhead());
    const bpm=Number($('post-mix-bpm').value);
    if(Number.isFinite(bpm)&&bpm>=40&&bpm<=240){
      const syncedMs=bpmToDelayMs(bpm,'dotted8');
      for(const s of next)if(s.throwEcho>0)s.throwMs=syncedMs;
    }
    userEditedMixFor.add(selected.id);
    $('post-mix-sections').replaceChildren();
    next.forEach(s=>addMixSectionRow(s));
    $('post-mix-craft-enabled').checked=true;
    snapshotMixUi();
    $('post-mix-source-note').classList.remove('is-locked');
    $('post-mix-source-note').textContent=`已套用「${mixCraftRecommendStyles[style]?.label??style}」推薦配置（共 ${next.length} 段），可直接按「▶ 試聽」或再微調。`;
    effectLabels();
  });
  $('post-mix-load-segments').addEventListener('click',()=>{if(!selected)return;userEditedMixFor.add(selected.id);mergedMixFor.delete(selected.id);void loadDefaultMixSegments(selected,{force:true});});
  $('post-mix-merge-all').addEventListener('click',()=>{
    if(selected){userEditedMixFor.add(selected.id);mergedMixFor.add(selected.id);}
    $('post-mix-sections').replaceChildren(...mergeAllMixSections());
    $('post-mix-craft-enabled').checked=false;
    snapshotMixUi();
    $('post-mix-source-note').classList.remove('is-locked');
    $('post-mix-source-note').textContent='已合併全部為自選區間，請按「＋ 新增自訂區間（目前位置）」。';
    effectLabels();
  });
  $('post-mix-section-add').addEventListener('click',()=>{
    if($('post-mix-sections').children.length>=40){status('分段混音區段最多 40 段。');return;}
    if(selected)userEditedMixFor.add(selected.id);
    const limit=selected?.sourceSeconds??selected?.seconds??0,start=Math.min(Math.max(0,limit-.1),originalPlayhead());
    addMixSectionRow({start,end:Math.min(limit,start+15),name:`自訂 ${$('post-mix-sections').children.length+1}`},{expand:true});
    snapshotMixUi();
    effectLabels();
  });
  const applyBpmDivision=div=>{
    const bpm=Number($('post-mix-bpm').value);
    try{
      const ms=bpmToDelayMs(bpm,div);
      const label=div==='quarter'?'1/4 拍':div==='eighth'?'1/8 拍':'附點 1/8 拍';
      $('post-echo-time').value=ms;
      for(const el of $('post-mix-sections').querySelectorAll('[data-field="throwMs"]'))el.value=ms;
      $('post-mix-bpm-out').textContent=`已套用 ${bpm} BPM（${label}）→ ${ms} ms`;
      effectLabels();
    }catch(err){$('post-mix-bpm-out').textContent=err.message;}
  };
  $('post-mix-bpm-auto').addEventListener('click',async()=>{
    if(!selected)return;
    const bpm=await resolveSongBpm(selected);
    if(!bpm){
      $('post-mix-bpm-out').textContent='這首歌尚未測出固定節拍，請手動輸入 BPM 或按「輕點測速」。';
      return;
    }
    $('post-mix-bpm').value=bpm;
    applyBpmDivision('dotted8');
  });
  $('post-mix-tap').addEventListener('click',()=>{
    const now=performance.now();
    if(tapTimes.length&&now-tapTimes.at(-1)<200)return;
    if(tapTimes.length&&now-tapTimes.at(-1)>3000)tapTimes.length=0;
    tapTimes.push(now);
    if(tapTimes.length>5)tapTimes.shift();
    if(tapTimes.length>=2){
      let sum=0;for(let i=1;i<tapTimes.length;i++)sum+=tapTimes[i]-tapTimes[i-1];
      const bpm=Math.max(40,Math.min(240,Math.round(60000/(sum/(tapTimes.length-1)))));
      $('post-mix-bpm').value=bpm;
      applyBpmDivision('dotted8');
    }
  });
  for(const [id,div] of [['post-mix-div-quarter','quarter'],['post-mix-div-dotted8','dotted8'],['post-mix-div-eighth','eighth']])$(id).addEventListener('click',()=>applyBpmDivision(div));
  for(const key of ['start','end'])$('post-edit-'+key+'-now').addEventListener('click',()=>{$('post-edit-'+key).value=originalPlayhead();updateDirtyHint();});
  $('post-region-add').addEventListener('click',()=>{
    if($('post-regions').children.length>=100){status('局部音量最多 100 個區段。');return;}
    const endLimit=selected?.sourceSeconds??selected?.seconds??0;
    const start=Math.min(Math.max(0,endLimit-.1),originalPlayhead());
    addRegion({start,end:Math.min(endLimit,start+5),volume:100});updateDirtyHint();
  });
  $('post-fade-add').addEventListener('click',()=>{
    const endLimit=selected?.sourceSeconds??selected?.seconds??0;
    const start=Math.min(Math.max(0,endLimit-.1),originalPlayhead());
    // alternate with the fade just before this position: after a fade-out comes a fade-in
    const before=Array.from($('post-fades').children,row=>({start:Number(row.querySelector('[data-field="start"]').value),type:row.querySelector('[data-field="type"]').value})).filter(f=>f.start<=start).sort((a,b)=>a.start-b.start).at(-1);
    addFade({start,end:Math.min(endLimit,start+3),type:before?.type==='out'?'in':'out'});updateDirtyHint();
  });
  $('post-effect-region-add').addEventListener('click',()=>{
    if($('post-effect-regions').children.length>=20){status('局部效果最多 20 個區段。');return;}
    const limit=selected?.sourceSeconds??selected?.seconds??0,start=Math.min(Math.max(0,limit-.1),originalPlayhead());
    addEffectRegion({start,end:Math.min(limit,start+5),reverb:Number($('post-reverb').value),decay:Number($('post-reverb-decay').value),echo:Number($('post-echo-amount').value),specialFx:'inherit',specialFxAmount:75});updateDirtyHint();
  });
  $('post-rescore').addEventListener('click',()=>run(async row=>{
    const delayMs=Number($('post-delay').value);delaySeconds(delayMs);
    const referenceSource=$('post-reference-source').value;
    const scoringReference=referenceSource==='current'?referenceForRescore(row.post,reference()):structuredClone(row.post.reference);
    status(`正在以 ${referenceName(scoringReference)} 重新評分…`);
    const scoring={...scoringForRescore(row.post.scoring),difficulty:scoringProfile($('post-difficulty').value).id};
    const scoringPost={...row.post,reference:scoringReference,scoring};
    // [SING2MV] RMVPE on the saved vocal, the same model as the song reference (kept with the take,
    // so changing the delay does not analyse again); the browser detector only if the server cannot
    let rmvpeError='';
    if(row.post.rmvpeAnalysis?.source!=='rmvpe-v1'){
      status('正在用 RMVPE 分析保存的乾淨歌聲…');
      try{row.post.rmvpeAnalysis=await analyseRecordingRmvpe(await store.blob(row,'voice'),percent=>status(`正在用 RMVPE 分析乾淨歌聲 ${percent}%…`));}
      catch(error){rmvpeError=error.message;}
    }
    if(row.post.rmvpeAnalysis?.source==='rmvpe-v1'){
      row.postResult={...rescoreRecordingRmvpe(scoringPost,row.post.rmvpeAnalysis,delayMs),delayMs,scoring,source:'rmvpe-v1',referenceSource,reference:scoringReference,baseline:rescoreRecordingRmvpe(scoringPost,row.post.rmvpeAnalysis,0)};
    } else {
    if(row.post.audioAnalysis?.source!=='decoded-voice-v1'||row.post.audioAnalysis.detectorVersion!==PITCH_DETECTOR_VERSION||(row.post.audioAnalysis.pitchShift||0)!==(row.post.reference.pitchShift||0)) {
      status('正在從保存的乾淨歌聲重新擷取音高…');
      row.post.audioAnalysis=await recordedAnalysis(await store.blob(row,'voice'),percent=>status(`正在分析乾淨歌聲 ${percent}%…`),row.post.reference.pitchShift || 0);
    }
    row.postResult={...rescoreRecording(scoringPost,delayMs),delayMs,scoring,source:'decoded-voice-v1',referenceSource,reference:scoringReference,baseline:rescoreRecording(scoringPost,0)};
    }await store.save(row);showScore();status('重評完成：直接分析保存的歌聲，使用與重混相同的時間軸；結果、難度與所用基準已保存，錄音原始基準及成績紀錄保留。');
  },'rescore-status'));
  $('post-remix').addEventListener('click',()=>run(async row=>{
    const delayMs=Number($('remix-delay').value);delaySeconds(delayMs);
    const softening=softeningProfile($('post-softening').value);
    const effects=readEffects();
    const edit=readEdit();
    const volume=recordingVolume({voice:Number($('post-voice-level').value),backing:Number($('post-backing-level').value)});
    status('正在載入乾淨歌聲與配樂／和音…');
    {
      const rawBlob=await store.blob(row,'voice');
      if(!rawBlob.size||rawBlob.size!==row.rawBytes)throw new Error('原始歌聲不完整，無法另存可繼續後製的成品。');
      const settings=stageRecipe('6',{delayMs,softening:softening.id,volume,effects,edit});
      const audio=stagePlayer.finalOutput(row,settings)??await renderWav(row,settings,row.mode==='voice',status);
      const blob=audio.blob;
      const byId=new Map(allRows.map(r=>[r.id,r]));
      const result={id:crypto.randomUUID(),title:row.title,videoId:row.videoId,mode:row.mode,stems:row.stems,mime:'audio/wav',created:Date.now(),seconds:audio.duration,bytes:blob.size,complete:true,parentId:row.id,rootId:recordingLineageRoot(row,byId),delayMs,appliedDelayMs:delayMs,vocalSoftening:{version:2,strength:softening.id}};
      result.postVolume=volume;
      result.postPackageLocks=packageMenu.protectedSteps();
      result.vocalEffects=effects;
      result.postScene={version:1,id:matchingRecordingScene(effects)||'custom'};
      result.postEmotion={version:1,id:matchingRecordingEmotion({effects,softening:softening.id})};
      result.postEdit=edit;
      result.rawBytes=rawBlob.size;result.rawMime=row.rawMime||rawBlob.type||row.mime;
      result.post=structuredClone(row.post);result.post.offsetMs=delayMs;
      result.balance=structuredClone(row.balance);
      if(row.fixedMixGains)result.fixedMixGains=structuredClone(row.fixedMixGains);
      result.sourceSeconds=row.sourceSeconds??row.seconds;
      const doneText=`已另存校正後錄音${softening.id==='off'?'':`（歌聲柔化：${softening.label}）`} · 歌唱者 ${volume.voice}%${row.mode==='mix'?` · 配樂／和音 ${volume.backing}%`:''}，請按播放器試聽；可轉 MP3。原錄音保留，這筆成品也可繼續後製。`;
      await store.saveRemix(result,blob,rawBlob);refresh(await store.list());$('post-recording').value=result.id;choose({preserveComparison:true});clearAudio();
      showPostAudio(blob,{badge:'✨ 合成完成 · 立即試聽成品',title:result.title+recordingEffectsSuffix(result)+recordingSofteningSuffix(result)+recordingDelaySuffix(result),note:doneText,fresh:true,scroll:true});
      status(doneText);
      window.dispatchEvent(new Event('recording-post-saved'));
    }
  }));
  $('post-diagnostic').addEventListener('click',()=>run(async row=>{
    status('正在打包這筆錄音的本機診斷資料…');
    async function audioPart(track){
      const blob=await store.blob(row,track);
      if(blob.size>128*1024*1024)throw new Error('這筆錄音超過診斷匯出大小限制，請改用較短錄音。');
      const bytes=new Uint8Array(await blob.arrayBuffer()),parts=[];
      for(let i=0;i<bytes.length;i+=32768)parts.push(String.fromCharCode(...bytes.subarray(i,i+32768)));
      return {mime:blob.type,base64:btoa(parts.join(''))};
    }
    const value={format:'karaoke-recording-diagnostic',version:1,exportedAt:new Date().toISOString(),appBuild:document.querySelector('meta[name="app-build"]')?.content,recording:row,audio:{voice:await audioPart('voice'),mix:await audioPart('mix')}};
    const blob=new Blob([JSON.stringify(value)],{type:'application/json'}),href=URL.createObjectURL(blob),a=document.createElement('a');
    a.href=href;a.download=`karaoke-diagnostic-${row.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(href),60000);
    status('診斷檔已下載到本機。這份檔案含本次歌聲，請提供此檔或其本機路徑以檢查，不需重唱。');
  },'rescore-status'));
  $('post-mp3').addEventListener('click',()=>run(async row=>{
    status('正在本機轉成 MP3…');const blob=await store.blob(row),response=await localRequest('/recordings/mp3',blob),mp3=await response.blob();
    let savedPath='',saveError='';try{savedPath=(await store.saveMp3(row,mp3)).path;}catch(error){saveError=error.message;}
    const href=URL.createObjectURL(mp3),a=document.createElement('a');a.href=href;a.download=row.title.replace(/[\\/:*?"<>|]/g,'_').slice(0,100)+recordingEffectsSuffix(row)+recordingSofteningSuffix(row)+recordingTuningSuffix(row)+recordingDelaySuffix(row)+'.mp3';a.click();setTimeout(()=>URL.revokeObjectURL(href),60000);status(savedPath?'MP3 已轉換並開始下載，同時保存至 '+savedPath+'。':'MP3 已轉換並開始下載，但尚未存入錄音目錄：'+saveError);
  }));
  async function renderWav(row,settings,solo,progress){
    const audio=await renderDraft(row,settings,solo,progress);
    return {blob:wavBlob(audio),duration:audio.duration};
  }
  async function renderDraft(row,settings,solo,progress,interval=null){
    if(!previewSources){
      const c=new AudioContext({sinkId:{type:'none'}});
      try{
        const blob=await store.blob(row,'voice');
        if(!blob.size||blob.size!==row.rawBytes)throw Error('原始歌聲不完整，無法比較。');
        previewSources={raw:await c.decodeAudioData(await blob.arrayBuffer()),tracks:null};
      }finally{await c.close();}
    }
    if(!solo&&row.mode==='mix'&&!previewSources.tracks){
      const c=new AudioContext({sampleRate:previewSources.raw.sampleRate,sinkId:{type:'none'}});
      try{
        const tracks=[];
        for(const stem of row.stems){
          const response=await localRequest(backingRoute(row,stem));
          tracks.push(await c.decodeAudioData(await response.arrayBuffer()));
        }
        previewSources.tracks=tracks;
      }finally{await c.close();}
    }
    return remixRecording(previewSources.raw,solo?[]:previewSources.tracks??[],solo?singerOnly(row):row,settings.delayMs,
      {...settings,previewWindow:interval,progress});
  }
  for(const ev of ['input','change'])$('post-ab-editor')?.addEventListener(ev,event=>{if(event?.target?.closest?.('.post-mix-preview-bar'))return;invalidateMixPreview();});
  audition=createRecordingAudition({run,onManualEdit:packageMenu.manualEdit,getPosition:originalPlayhead,beforePlay:()=>{clearMixPreview();stagePlayer.clear();$('post-audio').pause();pause();},
    defaults:row=>({delayMs:Number.isFinite(row?.appliedDelayMs)?row.appliedDelayMs:Number.isFinite(row?.recordingDelayMs)?row.recordingDelayMs:Number($('offset').value)||0,softening:'off',volume:recordingVolume(),effects:vocalEffects(defaultRecordingEffects())}),
    initialB:(row,settings)=>{
      if(!row||row.vocalEffects||(row.vocalSoftening?.strength||'off')!=='off')return settings;
      const preset=studioMasterPresets.intimate_clean;
      return {...settings,softening:preset.softening??'off',effects:vocalEffects({...preset.effects,levelMatch:true})};
    },
    onEditor:name=>{if($('post-ab-editor').dataset.slot!==name)stagePlayer.clear();packageMenu.show(name);const panel=$('post-ab-editor'),label=name.toUpperCase();panel.dataset.slot=name;panel.className='audition-slot-'+name;$('post-ab-editor-heading').textContent=`正在調整 ${label} 組`;$('post-audition-quick').textContent=`片段試聽目前 ${label} 設定`;$('post-remix').textContent=`重新合成 ${label}（音量／延時／音色／剪輯）`;},
    read:draft,apply:applyDraft,
    render:(row,settings,interval,solo)=>{
      const fade=Math.min(.003,(interval.end-interval.start)/4);
      return renderDraft(row,{...settings,edit:{...interval,fadeIn:fade,fadeOut:fade}},solo,status,interval);
    }
  });
  window.addEventListener('pagehide',clearAudio);
  return {refresh,select,controls,clearAudio,referenceChanged};
}
