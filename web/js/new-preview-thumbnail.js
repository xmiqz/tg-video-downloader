// 3.1.1 on-demand preview thumbnail state, no prefetch, no media URLs in RPC.
import { previewMessageId } from "./new-dedup.js";
export const THUMB_MAX_BYTES=128*1024;
const TTL=120000,MAX=16;
export class PreviewThumbnailState{
  constructor({request,notify,clock=()=>Date.now(),urls=null,timers=null}){
    this.request=request;this.notify=notify||(()=>{});
    this.clock=clock;
    // Preserve RC3's existing img-src data: CSP rather than broaden it to blob:.
    // Only sanitized, bounded image/jpeg bytes may enter this data URL.
    this.urls=urls||{make:async b=>{
      const bytes=new Uint8Array(await b.arrayBuffer());
      let binary="";
      for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
      return "data:image/jpeg;base64,"+btoa(binary);
    },drop:()=>{}};
    this.timers=timers||{set:(f,ms)=>setTimeout(f,ms),clear:t=>clearTimeout(t)};
    this.job="";this.generation=0;this.entries=new Map();this.pending=null;
  }
  setJob(job){
    const next=typeof job==="string"?job:"";
    if(next!==this.job){this.clear();this.job=next;}
  }
  _drop(key,refresh=false){
    const entry=this.entries.get(key);
    if(!entry)return;
    this.entries.delete(key);
    if(entry.timer!==undefined)this.timers.clear(entry.timer);
    if(entry.url)this.urls.drop(entry.url);
    if(refresh)this.notify(key);
  }
  clear(){
    this.generation++;
    if(this.pending){this.pending.controller.abort();this.pending=null;}
    const keys=[...this.entries.keys()];
    for(const key of keys)this._drop(key);
    this.job="";
    for(const key of keys)this.notify(key);
  }
  peek(key){
    const e=this.entries.get(key);
    if(e?.state==="ready"&&e.expires<=this.clock()){this._drop(key);return {state:"idle"};}
    return e||{state:"idle"};
  }
  _store(key,entry){
    this._drop(key);
    this.entries.set(key,entry);
    while(this.entries.size>MAX){
      const expired=[...this.entries.keys()].find(k=>k!==this.pending?.key);
      if(expired===undefined)break;
      this._drop(expired,true);
    }
  }
  async load(key,src,mid){
    // RPC payloads may carry message IDs as JSON strings. Normalize only
    // canonical positive decimal IDs so the key remains bound to the row.
    const normalizedMid=previewMessageId(mid);
    if(!this.job||!(src==="频道"||src==="评论")||normalizedMid===null||
      key!==src+"|"+normalizedMid)return;
    const old=this.peek(key);
    if(old.state==="ready"||old.state==="loading")return;
    if(this.pending){this._store(key,{state:"busy"});this.notify(key);return;}
    const job=this.job,generation=this.generation,controller=new AbortController();
    const pending={key,controller};this.pending=pending;
    this._store(key,{state:"loading"});this.notify(key);
    let timedOut=false;
    const timeout=this.timers.set(()=>{timedOut=true;controller.abort();},9000);
    const live=()=>this.generation===generation&&this.job===job&&this.pending===pending;
    try{
      const blob=await this.request({job_id:job,src,mid:normalizedMid},controller.signal);
      if(!live())return;
      if(timedOut||controller.signal.aborted||!(blob instanceof Blob)||blob.type!=="image/jpeg"||
         blob.size<1||blob.size>THUMB_MAX_BYTES)throw new Error("invalid_thumbnail");
      const url=await this.urls.make(blob);
      if(!live()){this.urls.drop(url);return;}
      if(controller.signal.aborted){this.urls.drop(url);throw Error("thumbnail_timeout");}
      const entry={state:"ready",url,expires:this.clock()+TTL};
      entry.timer=this.timers.set(()=>{if(this.entries.get(key)===entry)this._drop(key,true);},TTL);
      this._store(key,entry);
    }catch(error){
      if(live()){
        const state=error?.code==="thumbnail_unavailable"?"unavailable":
          error?.code==="thumbnail_busy"?"busy":"error";
        this._store(key,{state});
      }
    }finally{
      this.timers.clear(timeout);
      if(live()){this.pending=null;this.notify(key);}
    }
  }
}
