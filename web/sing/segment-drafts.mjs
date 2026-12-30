// The boundaries of segment recording are kept in one place only: a file in the song's folder
// (sing/.segments/<cacheId>.json), written by the local server. Nothing is kept in the browser.
export const LEGACY_DRAFT='karaoke.segment-draft.v1.',LEGACY_SELECTION='karaoke.segment-selection.v1.';

export class SegmentDrafts {
  // request: RecordingStore.request; onState(id,{state:'saved'|'waiting'|'conflict',error})
  constructor({request,onState=()=>{},storage=globalThis.localStorage,retryMs=3000}){
    this.request=request;this.onState=onState;this.storage=storage;this.retryMs=retryMs;
    this.known=new Map();this.waiting=new Map();this.running=null;this.moved=null;
  }
  route(id){return '/library/'+encodeURIComponent(id)+'/segments';}
  async read(id){return (await this.request(this.route(id))).json();}
  async write(id,draft,base){
    const r=await this.request(this.route(id)+'?base='+base,{method:'POST',body:new Blob([JSON.stringify(draft)])});
    return r.json();
  }
  // Drafts of earlier versions are in the browser: each goes to its song's file once and is then removed here.
  // One whose song is not there now (its drive is unplugged) stays until it is.
  async moveLegacy(only=null){
    const ids=[];
    for(let i=0;i<this.storage.length;i++){const name=this.storage.key(i);if(name?.startsWith(LEGACY_DRAFT))ids.push(name.slice(LEGACY_DRAFT.length));}
    for(const id of ids){
      if(only&&id!==only)continue;
      try{
        const mine=JSON.parse(this.storage.getItem(LEGACY_DRAFT+id)),{draft:kept}=await this.read(id);
        if(!kept||(mine.savedAt||0)>(kept.savedAt||0)){
          const selectedId=this.storage.getItem(LEGACY_SELECTION+id)||undefined;
          const res=await this.write(id,{...mine,selectedId,savedAt:mine.savedAt||1},kept?.savedAt||0);
          if(res.saved!==true)continue;
        }
        this.storage.removeItem(LEGACY_DRAFT+id);this.storage.removeItem(LEGACY_SELECTION+id);
      }catch{}
    }
  }
  // -> {draft,siblings}: the saved draft or null, and then those of the song's other keys
  async load(id){
    if(this.waiting.has(id)){await this.flush();if(this.waiting.has(id))return {draft:this.waiting.get(id),siblings:[]};}
    this.moved??=this.moveLegacy();await this.moved;
    if(this.storage.getItem(LEGACY_DRAFT+id))await this.moveLegacy(id);
    const res=await this.read(id);
    this.known.set(id,res.draft?.savedAt||0);
    return {draft:res.draft||null,siblings:res.siblings||[]};
  }
  // Only the newest state of a song has to reach the file. One that cannot be written is tried again.
  save(id,draft){this.waiting.set(id,draft);this.flush();}
  get unsaved(){return this.waiting.size>0;}
  flush(){return this.running??=this.run().finally(()=>{this.running=null;});}
  async run(){
    for(const [id,draft] of [...this.waiting]){
      const base=this.known.get(id)||0,savedAt=Math.max(Date.now(),base+1);
      let res;
      try{res=await this.write(id,{...draft,savedAt},base);}
      catch(error){this.onState(id,{state:'waiting',error});clearTimeout(this.timer);this.timer=setTimeout(()=>this.flush(),this.retryMs);return;}
      if(res.conflict){this.waiting.delete(id);this.onState(id,{state:'conflict'});continue;}
      this.known.set(id,savedAt);
      if(this.waiting.get(id)===draft){this.waiting.delete(id);this.onState(id,{state:'saved'});}
    }
    if(this.waiting.size)return this.run();
  }
}
