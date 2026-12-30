// The score history is kept with the songs by the local server (sing/.scores.json), not in the browser.
import {savedResult} from './scoring.mjs';
export const LEGACY_SCORES='karaoke.scores.v1';

export class ScoreHistory {
  // request(route,{method,body}) -> parsed answer
  constructor({request,onChange=()=>{},storage=globalThis.localStorage,retryMs=5000}){
    this.request=request;this.onChange=onChange;this.storage=storage;this.retryMs=retryMs;this.rows=[];this.pending=[];this.running=null;
  }
  list(){return [...this.rows,...this.pending];}
  post(route,value){return this.request(route,{method:'POST',body:JSON.stringify(value)});}
  // The scores earlier versions kept in the browser go to their songs once.
  async moveLegacy(){
    const text=this.storage.getItem(LEGACY_SCORES);if(text===null)return;
    let values;try{values=JSON.parse(text);}catch{values=[];}
    const scores=[];
    (Array.isArray(values)?values:[]).forEach((x,i)=>{try{const r=savedResult(x.title,x.score);scores.push({...r,id:`browser-${i}-${r.score}-${r.title}`,at:i+1});}catch{}});
    if(scores.length)await this.post('/scores',{scores});
    if(this.storage.getItem(LEGACY_SCORES)===text)this.storage.removeItem(LEGACY_SCORES);
  }
  async load(){
    try{await this.moveLegacy();}catch{}
    const {scores}=await this.request('/scores'),waiting=new Set(this.pending.map(x=>x.id));
    this.rows=scores.filter(x=>!waiting.has(x.id));this.onChange();
  }
  // true when the score is in its file; otherwise it stays in the list here and is sent again
  add(title,score,videoId){
    this.pending.push({...savedResult(title,score),id:crypto.randomUUID(),at:Date.now(),videoId});this.onChange();
    return this.flush();
  }
  async flush(){
    while(this.pending.length){
      this.running??=this.send().finally(()=>{this.running=null;});
      if(!await this.running)return false;
    }
    return true;
  }
  async send(){
    const scores=[...this.pending];
    try{await this.post('/scores',{scores});}
    catch{clearTimeout(this.timer);this.timer=setTimeout(()=>this.flush(),this.retryMs);return false;}
    this.pending=this.pending.filter(x=>!scores.includes(x));this.rows.push(...scores);this.onChange();return true;
  }
  async remove(ids){await this.flush();await this.post('/scores/delete',{ids});await this.load();}
}
