import {projectDedup, orderDedupProjection, projectSelection, previewIdentity,
  setGroupSelection, splitGroup, restoreGroupMerge} from "./new-dedup.js";

// UI projection only. Every branch is scoped to one loaded preview and exact
// source IDs. No job/network/DOM source is accessed by this module.
export function createDedupState() {
  return {options:{mergeExact:true, mergeSuspected:true,separatedKeys:[],manualGroups:[]},
    sort:"original",open:new Set(),splits:new Map(),manualSplits:new Set()};
}
// Row identities and group membership do not change when a checkbox changes.
// Keep the same policy for a local repaint, a full rebuild and submission.
export function selectionForProjection(projection,selected) {
  const plan=projectSelection(projection,[...selected]);
  return {plan,statuses:new Map(plan.states.map(value=>[value.id,value]))};
}
export function buildDedupView(rows,state,selected,filtered=rows,locale="en",submitted=[]) {
  const projection=orderDedupProjection(rows,projectDedup(rows,state.options),
    {sort:state.sort,locale});
  const {plan,statuses}=selectionForProjection(projection,selected);
  const visibility=new Set(filtered);
  const groups=projection.groups.filter(g=>g.memberIndices.some(i=>visibility.has(rows[i])));
  const groupById=new Map(projection.groups.map(g=>[g.id,g]));
  const clusterById=new Map(projection.clusters.map(c=>[c.id,c]));
  const indexByKey=new Map(),groupByKey=new Map();
  for(const g of projection.groups){
    const keys=new Set(g.memberKeys);
    for(const i of g.memberIndices){
      const key=previewIdentity(rows[i]);
      if(key&&keys.has(key)){indexByKey.set(key,i);groupByKey.set(key,g);}
    }
  }
  const manualChoices=new Map();
  for(const group of groups){
    // With one rule disabled, the other rule may already have folded
    // several sources into one row. Never absorb a filtered-out member.
    if(group.kind==="manual"||group.reasons.some(reason=>reason!==null))continue;
    if(!group.memberIndices.every(i=>visibility.has(rows[i])))continue;
    if(!manualChoices.has(group.clusterId))manualChoices.set(group.clusterId,{first:group.id,keys:[],count:0});
    const choice=manualChoices.get(group.clusterId);
    choice.count++;
    for(const key of group.memberKeys)choice.keys.push(key);
  }
  // A saved split can lose its original group when a fresh search drops a
  // member, or a filtered manual merge supersedes that split. Keep the
  // surviving pins until the user explicitly releases visible singles.
  const resumeAuto=new Map();
  if(state.options.separatedKeys.length&&(state.options.mergeExact||state.options.mergeSuspected)){
    const pinned=new Set(state.options.separatedKeys);
    for(const {keys} of manualChoices.values()){
      const loose=keys.filter(key=>pinned.has(key)&&!state.splits.has(key));
      if(loose.length)resumeAuto.set(loose[0],loose);
    }
  }
  // Submission order survives draft restoration. Only visible members can
  // represent a submitted group. Resolve them once, not once per rendered row.
  const lastSubmitted=new Map();
  for(const key of submitted){
    const group=groupByKey.get(key);
    const index=indexByKey.get(key);
    if(group && group.memberIndices.length>1 && visibility.has(rows[index])){
      lastSubmitted.set(group.id,index);
    }
  }
  return {projection,plan,groups,statuses,visibility,groupById,clusterById,indexByKey,groupByKey,manualChoices,resumeAuto,lastSubmitted};
}
export function groupDisplayRow(rows,view,g) {
  const chosen=view.statuses.get(g.id)?.chosenKey;
  const i=chosen ? view.indexByKey.get(chosen) : view.lastSubmitted?.get(g.id);
  if(i!==undefined)return rows[i];
  return rows[g.memberIndices.find(i=>view.visibility.has(rows[i]))??g.first];
}
export function selectGroupForDisplay(selected,g,primaryKey,checked) {
  return new Set(setGroupSelection([...selected],{...g,primaryKey},checked));
}
export function chooseGroupSource(selected,g,key,chosenKey) {
  if(!g.memberKeys.includes(key)) return selected;
  // An explicit row choice may replace other raw picks in the SAME group only;
  // grouping, sorting, splitting and filtering never mutate raw selection.
  const next=new Set(selected);
  for(const k of g.memberKeys)next.delete(k);
  if(chosenKey!==key)next.add(key);
  return next;
}
export function selectVisibleGroups(rows,view,eligible,alreadySubmitted=()=>false) {
  const next=new Set();
  for(const g of view.groups){
    const chosen=view.statuses.get(g.id)?.chosenKey;
    const chosenRow=chosen ? rows[view.indexByKey.get(chosen)] : null;
    // Keep the displayed choice, including an expressly chosen alternative.
    if(chosenRow && view.visibility.has(chosenRow) && eligible(chosenRow)){
      next.add(chosen);
      continue;
    }
    // A dispatched group needs an explicit new choice or a split. Never
    // silently fall through to the next source just because it is eligible.
    if(g.memberKeys.some(k=>alreadySubmitted(k)))continue;
    const keys=new Set(g.memberKeys);
    const candidate=g.memberIndices.find(i=>keys.has(previewIdentity(rows[i]))&&
      view.visibility.has(rows[i])&&eligible(rows[i]));
    if(candidate!==undefined)next.add(previewIdentity(rows[candidate]));
  }
  return next;
}
export function splitDedupGroup(state,group) {
  state.options=splitGroup(state.options,group);
  state.open.delete(group.id);
  const members=[...group.memberKeys];
  for(const key of members)state.splits.set(key,members);
  if(group.kind==="manual")state.manualSplits.add(members[0]);
}
export function restoreDedupGroup(state,members) {
  const first=members[0];
  if(state.manualSplits.has(first)){
    // Restoring a manual group must work even when both automatic rules are off.
    const original=state.splits.get(first);
    if(!original||original.length!==members.length||members.some((k,i)=>k!==original[i]))return;
    state.manualSplits.delete(first);
    state.options={...state.options,manualGroups:[...state.options.manualGroups,[...original]]};
  }
  state.options=restoreGroupMerge(state.options,members);
  for(const k of members)state.splits.delete(k);
}
export function manualCandidateKeys(rows,view,group) {
  const choice=view.manualChoices.get(group.clusterId);
  return choice&&choice.count>1&&choice.first===group.id?choice.keys:[];
}
export function addManualDedupGroup(state,rows,view,group) {
  if(state.options.mergeExact&&state.options.mergeSuspected)return false;
  const keys=manualCandidateKeys(rows,view,group);
  if(keys.length<2)return false;
  const added=new Set(keys);
  if(state.options.manualGroups.some(g=>g.some(k=>added.has(k))))return false;
  // A later filtered merge supersedes the old split, including any hidden
  // members. They must never offer a restore that overlaps the new group.
  for(const key of keys){
    const previous=state.splits.get(key);
    if(!previous)continue;
    state.manualSplits.delete(previous[0]);
    for(const k of previous)state.splits.delete(k);
  }
  state.options={...state.options,manualGroups:[...state.options.manualGroups,keys]};
  return true;
}
export function submissionDedupPlan(view){
  const chosen=view.plan.chosenKeys;
  const groups=view.projection.groups.filter(g=>view.statuses.get(g.id)?.checked);
  return {ok:view.plan.ok,chosenKeys:[...chosen],
    signature:JSON.stringify(groups.map(g=>[g.id,g.sourceSignatures,view.statuses.get(g.id).chosenKey])),
    acknowledgedCandidates:new Map(groups.map(g=>[view.statuses.get(g.id).chosenKey,g.memberKeys]))};
}


// Wire only explicit source identities and decisions, never browser metadata.
// The server recomputes groups from its own per-job records, independent of
// display ordering; invalid/duplicate loaded identities require a fresh job.
export function buildDedupContract(rows,state,view,jobId){
  if(typeof jobId!=="string"||!jobId||!view.plan.ok)return null;
  const loaded=rows.map(previewIdentity);
  if(loaded.some(key=>!key)||new Set(loaded).size!==loaded.length)return null;
  const groups=view.projection.groups.filter(g=>view.statuses.get(g.id)?.checked)
    .map(g=>({chosen:view.statuses.get(g.id).chosenKey,members:[...g.memberKeys]}));
  return {version:1,job_id:jobId,loaded,selected:[...view.plan.selectedKeys],
    merge_exact:state.options.mergeExact,merge_suspected:state.options.mergeSuspected,
    separated:[...state.options.separatedKeys],manual:state.options.manualGroups.map(g=>[...g]),groups};
}
