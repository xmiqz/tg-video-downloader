/** TVD 3.1.1 isolated pure preview projection. No network, persistence or DOM.
 * Identity is the current preview's src|mid (Chinese canonical source spelling).
 * Date is the serialized message calendar day, not a browser-local date.
 * Do not replace RC views/new.js with this module: integration is a separate gate.
 */
const CH = "频道", CM = "评论";
const aliases = new Map([[CH,CH],[CM,CM],["channel",CH],["cmt",CM]]);
const safeMid = n => Number.isSafeInteger(n) && n>0;

// Normalize only canonical decimal IDs. In particular, leading zeros must
// never create a second spelling of an existing message within one preview.
export function previewMessageId(value) {
  if (safeMid(value)) return value;
  if (typeof value !== "string" || value.length > 16 || !/^[1-9]\d*$/.test(value)) return null;
  const number = Number(value);
  return safeMid(number) && String(number) === value ? number : null;
}

export function normalizePreviewRow(row) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return row;
  const mid = previewMessageId(row.mid);
  if (mid === null || !aliases.has(row.src)) return row;
  const src = aliases.get(row.src);
  return mid === row.mid && src === row.src ? row : {...row, src, mid};
}
const safeSize = n => Number.isSafeInteger(n) && n>0;
const safeDuration = n => typeof n==="number" && Number.isFinite(n) && n>0 && n<=Number.MAX_SAFE_INTEGER;
const asKey = (src,mid) => aliases.has(src)&&safeMid(mid) ? aliases.get(src)+"|"+mid : null;

export function previewIdentity(row) {
  return row && typeof row==="object" && !Array.isArray(row) ? asKey(row.src,row.mid) : null;
}
export function normalizePreviewKey(key) {
  if (typeof key!=="string") return null;
  const i=key.indexOf("|");
  if(i<0||key.indexOf("|",i+1)!==-1)return null;
  const mid=key.slice(i+1);
  if(!/^[1-9]\d*$/.test(mid))return null;
  const n=Number(mid);
  return String(n)===mid?asKey(key.slice(0,i),n):null;
}
export function validMessageDay(s) {
  if(typeof s!=="string"||s.length!==10||!/^\d{4}-\d{2}-\d{2}$/.test(s))return false;
  const [y,m,d]=s.split("-").map(Number);
  if(y<1||m<1||m>12||d<1)return false;
  const leap=y%4===0&&(y%100!==0||y%400===0);
  return d<=[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][m-1];
}
const baseKey = row => JSON.stringify([row.size,row.duration]);
function eligibility(row,key,duplicate) {
  if(!key)return "invalid_identity";
  if(duplicate)return "duplicate_identity";
  if(row.in_task===true)return "already_in_task";
  if(row.in_task!==undefined&&row.in_task!==false)return "invalid_in_task";
  if(!safeSize(row.size))return "invalid_size";
  if(!safeDuration(row.duration))return "invalid_duration";
  if(!validMessageDay(row.date))return "invalid_date";
  return null;
}
const fail = (code) => {throw new TypeError(code);};
function bool(value,fallback,name) {
  if(value===undefined)return fallback;
  if(typeof value!=="boolean")fail("invalid_"+name);
  return value;
}
function array(value,name) {
  if(value===undefined)return [];
  if(!Array.isArray(value))fail("invalid_"+name);
  return value;
}
function keySet(values,name) {
  const keys=new Set();
  for(const v of array(values,name)){
    const key=normalizePreviewKey(v);
    if(!key)fail("invalid_"+name+"_member");
    keys.add(key);
  }
  return keys;
}
function idOf(kind, keys, first) {
  // Membership-derived group IDs remain stable across sort/refilter when membership is unchanged.
  return kind==="single"&&!keys.length ? "invalid:"+first : kind+":"+JSON.stringify([...keys].sort());
}
function createGroup(kind, members, known) {
  const order=[...members].sort((a,b)=>a.index-b.index);
  const keys=order.filter(m=>m.selectable).map(m=>m.key);
  const dates=new Set(order.filter(m=>m.reason===null).map(m=>m.row.date));
  const sameClass=kind==="single"?null:dates.size>1?"suspected":"exact";
  const first=order[0].index;
  const id=idOf(kind,keys,first);
  // Keep compatible groups adjacent even after automatic grouping is disabled or split.
  const clusterId=order[0].reason===null?"similar:"+order[0].base:"isolated:"+id;
  return Object.freeze({
    id,clusterId,kind,similarity:sameClass,first,
    primaryKey:keys[0]??null,
    memberKeys:Object.freeze(keys),
    memberIndices:Object.freeze(order.map(m=>m.index)),
    reasons:Object.freeze(order.map(m=>m.reason)),
    sourceSignatures:Object.freeze(order.map(m=>JSON.stringify([m.key,m.reason,m.base,m.reason===null?m.row.date:null]))),
    // Even if automatic suspected grouping is off or manually split, mark that candidate.
    hasSuspected:order.some(m=>m.reason===null&&(known.get(m.base)?.size??0)>1),
    selectable:keys.length>0,
  });
}
/** Project one complete preview (including all loaded pages, NOT just visible page).
 * mergeExact / mergeSuspected independent, true by default.
 * separatedKeys: explicit user split suppresses automatic groups for exactly those source keys.
 * manualGroups: explicit arrays of compatible canonical keys. Manual overrides automation and split,
 *   but invalid/stale/overlapping groups never partly commit; all requested in-scope members
 *   remain individually visible and blocked from automatic grouping for that projection.
 * All original rows are accounted for exactly once. No selection mutation here.
 */
export function projectDedup(rows, options={}) {
  if(!Array.isArray(rows))fail("invalid_rows");
  if(!options||typeof options!=="object"||Array.isArray(options))fail("invalid_options");
  const mergeExact=bool(options.mergeExact,true,"merge_exact");
  const mergeSuspected=bool(options.mergeSuspected,true,"merge_suspected");
  const separated=keySet(options.separatedKeys,"separated_keys");
  const requests=array(options.manualGroups,"manual_groups").map((members,index)=>{
    if(!Array.isArray(members))fail("invalid_manual_group");
    const normalized=members.map(normalizePreviewKey);
    const keys=normalized.filter(Boolean);
    return {index,keys,invalid:normalized.includes(null),duplicate:new Set(keys).size!==keys.length};
  });
  const keys=rows.map(previewIdentity);
  const counts=new Map();
  for(const k of keys)if(k)counts.set(k,(counts.get(k)??0)+1);
  const rowsInfo=rows.map((row,index)=>{
    const key=keys[index], duplicate=key!==null&&counts.get(key)>1;
    const reason=eligibility(row,key,duplicate);
    return {row,index,key,reason,selectable:key!==null&&!duplicate,base:reason===null?baseKey(row):null};
  });
  const byKey=new Map(rowsInfo.filter(m=>m.selectable).map(m=>[m.key,m]));
  const known=new Map();
  for(const m of rowsInfo){
    if(m.reason!==null)continue;
    if(!known.has(m.base))known.set(m.base,new Set());
    known.get(m.base).add(m.row.date);
  }

  const requestsPerKey=new Map();
  const reserved=new Set();
  for(const req of requests){
    for(const k of new Set(req.keys)){
      requestsPerKey.set(k,(requestsPerKey.get(k)??0)+1);
      if(byKey.has(k))reserved.add(k);
    }
  }
  const groups=[], issues=[], used=new Set();
  for(const req of requests){
    const members=req.keys.map(k=>byKey.get(k));
    let code=null;
    if(req.invalid||req.keys.length<2||req.duplicate)code="invalid_manual_members";
    else if(req.keys.some(k=>requestsPerKey.get(k)>1))code="overlapping_manual_groups";
    else if(members.some(m=>!m))code="stale_manual_member";
    else if(members.some(m=>m.reason!==null))code="ineligible_manual_member";
    else if(new Set(members.map(m=>m.base)).size!==1)code="incompatible_manual_members";
    if(code){issues.push(Object.freeze({request:req.index,code}));continue;}
    groups.push(createGroup("manual",members,known));
    for(const m of members)used.add(m.index);
  }

  const pools=new Map();
  for(const m of rowsInfo){
    if(used.has(m.index))continue;
    if(m.reason!==null||separated.has(m.key)||reserved.has(m.key)){
      groups.push(createGroup("single",[m],known));continue;
    }
    if(!pools.has(m.base))pools.set(m.base,new Map());
    const days=pools.get(m.base);
    if(!days.has(m.row.date))days.set(m.row.date,[]);
    days.get(m.row.date).push(m);
  }
  for(const days of pools.values()){
    // Lanes preserve independence: exact=off and suspected=on may pair one row per day,
    // but must never indirectly re-join multiple rows sharing the same day.
    const dayLanes=[...days.values()].map(ms=>mergeExact?[ms]:ms.map(m=>[m]));
    if(!mergeSuspected||dayLanes.length<2){
      for(const lane of dayLanes)for(const ms of lane)groups.push(createGroup(ms.length>1?"exact":"single",ms,known));
      continue;
    }
    // Sparse one-pass distribution (not days x max lane count).
    const lanes=[];
    for(const day of dayLanes){
      for(let i=0;i<day.length;i++){
        if(!lanes[i])lanes[i]=[];
        for(const member of day[i])lanes[i].push(member);
      }
    }
    for(const ms of lanes){
      const d=new Set(ms.map(m=>m.row.date));
      groups.push(createGroup(d.size>1?"suspected":ms.length>1?"exact":"single",ms,known));
    }
  }
  groups.sort((a,b)=>a.first-b.first);
  const ordered=clusterGroups(groups);
  // Singletons without selectable identity keep distinct IDs, indexes and explanations.
  return Object.freeze({
    groups:ordered.groups,clusters:ordered.clusters,
    issues:Object.freeze(issues),
    counts:Object.freeze({sourceRows:rows.length,visibleRows:groups.length,hiddenSourceRows:rows.length-groups.length,
      mergedGroups:groups.filter(g=>g.memberIndices.length>1).length}),
  });
}

/** Outer similarity clusters (including singletons in the same byte/duration
 * class) stay adjacent. Groups retain source/selection identity; cluster order
 * defaults to first source seen; manual/split semantics are untouched.
 */
function clusterGroups(groups,cmp=null) {
  const clusters=new Map();
  for(const group of groups){
    if(!clusters.has(group.clusterId))clusters.set(group.clusterId,[]);
    clusters.get(group.clusterId).push(group);
  }
  const grouped=[...clusters.values()];
  if(cmp){
    for(const c of grouped)c.sort(cmp);
    grouped.sort((a,b)=>cmp(a[0],b[0]));
  }
  return {
    groups:Object.freeze(grouped.flat()),
    clusters:Object.freeze(grouped.map(c=>Object.freeze({
      id:c[0].clusterId,groupIds:Object.freeze(c.map(g=>g.id)),
      memberCount:c.reduce((n,g)=>n+g.memberIndices.length,0),
      hasSuspected:c.some(g=>g.hasSuspected),
    }))),
  };
}
/** Optional sort of completed/loaded preview ONLY. Never modifies upstream
 * search order, range, parameters, loaded source IDs or selection. Sorts outer
 * clusters then inner groups, with unknown values last and original order as
 * tie-break. Locale is supplied by caller for filename sorting (not labels).
 */
export function orderDedupProjection(rows,projection,{sort="original",locale="en"}={}) {
  if(!Array.isArray(rows)||!projection||!Array.isArray(projection.groups))fail("invalid_projection");
  if(!["original","date","size","duration","name"].includes(sort))fail("invalid_result_sort");
  if(typeof locale!=="string")fail("invalid_sort_locale");
  const original=[...projection.groups].sort((a,b)=>a.first-b.first);
  if(projection.counts?.sourceRows!==rows.length)fail("projection_source_mismatch");
  const keys=rows.map(previewIdentity),counts=new Map();
  for(const key of keys)if(key)counts.set(key,(counts.get(key)??0)+1);
  for(const g of original){
    if(!g.memberIndices.every(i=>Number.isSafeInteger(i)&&i>=0&&i<rows.length))fail("projection_source_mismatch");
    for(let i=0;i<g.memberIndices.length;i++){
      const idx=g.memberIndices[i],key=keys[idx],row=rows[idx];
      const reason=eligibility(row,key,key!==null&&counts.get(key)>1);
      const signature=JSON.stringify([key,reason,reason===null?baseKey(row):null,reason===null?row.date:null]);
      if(signature!==g.sourceSignatures?.[i])fail("projection_source_mismatch");
    }
  }
  let cmp=null;
  if(sort!=="original"){
    const collator=sort==="name"?new Intl.Collator(locale,{numeric:true,sensitivity:"base"}):null;
    const value=r=>r&&typeof r==="object" ? (
      sort==="date" ? (validMessageDay(r.date)?r.date:null) :
      sort==="size" ? (safeSize(r.size)?r.size:null) :
      sort==="duration" ? (safeDuration(r.duration)?r.duration:null) :
      typeof r.name==="string"&&r.name.trim()?r.name:null
    ):null;
    const values=new Map(original.map(g=>[g.id,value(rows[g.first])]));
    cmp=(a,b)=>{
      const x=values.get(a.id),y=values.get(b.id);
      if(x===null&&y!==null)return 1;
      if(y===null&&x!==null)return -1;
      if(x===null&&y===null)return a.first-b.first;
      const n=sort==="name"?collator.compare(x,y):x<y?1:x>y?-1:0;
      return n||a.first-b.first;
    };
  }
  const ordered=clusterGroups(original,cmp);
  return Object.freeze({...projection,groups:ordered.groups,clusters:ordered.clusters});
}

/** A selected raw source ID survives toggles, splits, sort and grouping. Compute one
 * chosen source per selected visible group, preferring the first selected in original
 * preview order; never silently add an alternate. Caller MUST NOT submit a plan if ok=false.
 * Revalidate against server-side authoritative preview records before actual downloading.
 */
export function projectSelection(projection, selectedKeys=[]) {
  const rawSet=new Set(), invalid=[];
  for(const v of array(selectedKeys,"selected_keys")){
    const k=normalizePreviewKey(v);
    if(k)rawSet.add(k);else invalid.push(v);
  }
  const seen=new Set(), picked=[], groupStates=[];
  for(const g of projection.groups){
    const selected=g.memberKeys.filter(k=>{seen.add(k);return rawSet.has(k);});
    const chosen=selected[0]??null;
    if(chosen)picked.push(chosen);
    groupStates.push(Object.freeze({id:g.id,checked:chosen!==null,selectedCount:selected.length,chosenKey:chosen}));
  }
  const stale=[...rawSet].filter(k=>!seen.has(k));
  return Object.freeze({
    ok:invalid.length===0&&stale.length===0&&projection.issues.length===0,
    selectedKeys:Object.freeze([...rawSet]),chosenKeys:Object.freeze(picked),
    checkedGroups:picked.length,invalidCount:invalid.length,staleKeys:Object.freeze(stale),
    states:Object.freeze(groupStates),
  });
}
/** Group checkbox: checking an unchecked collapsed group adds ONLY its visible primary;
 * unchecking the group removes all its raw selected members. Existing hidden member
 * choices survive mode change, but not an explicit group-uncheck.
 */
export function setGroupSelection(selectedKeys,group,checked) {
  const keys=keySet(selectedKeys,"selected_keys");
  if(typeof checked!=="boolean")fail("invalid_checked");
  if(!group || !Array.isArray(group.memberKeys))fail("invalid_group");
  if(checked){
    if(group.primaryKey&&!group.memberKeys.some(k=>keys.has(k)))keys.add(group.primaryKey);
  }else for(const k of group.memberKeys)keys.delete(k);
  return [...keys];
}
/** Bulk selection accepts the explicitly supplied current visible groups; caller defines
 * whether this means a page or whole filtered result (preserve existing RC semantics).
 */
export function setGroupsSelection(selectedKeys,groups,checked) {
  const keys=keySet(selectedKeys,"selected_keys");
  if(!Array.isArray(groups)||typeof checked!=="boolean")fail("invalid_group_selection");
  for(const group of groups){
    if(!group||!Array.isArray(group.memberKeys))fail("invalid_group");
    if(checked){
      if(group.primaryKey&&!group.memberKeys.some(k=>keys.has(k)))keys.add(group.primaryKey);
    }else for(const k of group.memberKeys)keys.delete(k);
  }
  return [...keys];
}
/** Split the selected group (manual or automatic) without touching raw selection.
 * To restore automatic grouping, remove its keys from separatedKeys. Exact explicit
 * manual grouping remains an independent action, rather than a global auto toggle.
 */
export function splitGroup(options,group) {
  if(!options||!group||!Array.isArray(group.memberKeys))fail("invalid_split");
  const keys=keySet(options.separatedKeys,"separated_keys");
  const members=new Set(group.memberKeys);
  for(const k of members)keys.add(k);
  const manualGroups=array(options.manualGroups,"manual_groups")
    .filter(g=>!Array.isArray(g)||!g.some(k=>members.has(normalizePreviewKey(k))))
    .map(g=>Array.isArray(g)?[...g]:g);
  return {...options,separatedKeys:[...keys],manualGroups};
}
export function restoreGroupMerge(options, memberKeys) {
  const keys=keySet(options?.separatedKeys,"separated_keys");
  for(const k of keySet(memberKeys,"member_keys"))keys.delete(k);
  return {...options,separatedKeys:[...keys]};
}
