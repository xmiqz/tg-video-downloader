import { strict as assert } from "node:assert";
import { test } from "node:test";
import { editorOrder, labelEditorOrder, nextEditorOrder, bindEditorOrder } from "../../web/js/views/editor-order-control.js";
const a=Object.freeze({ name:"clip 10",date:"2026-12-14",size:20,msg:1 });
const b=Object.freeze({ name:"clip 2",date:"2026-12-13",size:10,msg:2 });
const c=Object.freeze({ name:"",date:"2026-02-30",size:0,msg:3 });
const input=Object.freeze([a,c,b]);
for(const language of ["zh-CN","en","ja"]){
  test(language+" editor modes reorder copies, never task rows",()=>{
    for(const key of ["name","date","size"]){
      assert.deepEqual(editorOrder(input,key+"-asc",language),[b,a,c]);
      assert.deepEqual(editorOrder(input,key+"-desc",language),[a,b,c]);
    }
    assert.deepEqual(editorOrder(input,"original",language),[a,c,b]);
    assert.notEqual(editorOrder(input,"original",language),input);
  });
  test(language+" accessible selector keeps its value",()=>{
    const children=[];
    const s={value:"size-desc", ownerDocument:{createElement:()=>({})},setAttribute(k,v){this[k]=v},appendChild(c){children.push(c)}};
    labelEditorOrder(s,language);
    assert.ok(s["aria-label"]);
    assert.equal(s.value,"size-desc");
    assert.equal(children.length,13);
    assert.equal(children.filter(c=>c.textContent).length,13);
  });
}

const x=Object.freeze({msg:11,text:"beta 10",duration:120,status:"failed"});
const y=Object.freeze({msg:12,text:"alpha 2",duration:30,status:"pending"});
const z=Object.freeze({msg:13,text:"",duration:0,status:""});
const q=Object.freeze({msg:14,text:"",ref_text:"charlie",duration:60,status:"done"});
const rows=Object.freeze([x,z,y,q]);
for (const language of ["zh-CN","en","ja"]) {
  test(language+" editor sorts additional columns and missing values remain at end", () => {
    assert.deepEqual(editorOrder(rows,"message-asc",language),[y,x,q,z]);
    assert.deepEqual(editorOrder(rows,"message-desc",language),[q,x,y,z]);
    assert.deepEqual(editorOrder(rows,"duration-asc",language),[y,q,x,z]);
    assert.deepEqual(editorOrder(rows,"duration-desc",language),[x,q,y,z]);
    assert.deepEqual(editorOrder(rows,"status-asc",language),[q,y,x,z]);
    assert.deepEqual(editorOrder(rows,"status-desc",language),[x,y,q,z]);
    assert.deepEqual(editorOrder(rows,"original",language),[x,z,y,q]);
  });
}
test("desktop header cycle and mobile selector share the same original/ascending/descending state", () => {
  function node() {
    return {value:"original", attrs:{}, events:{}, children:[],ownerDocument:{createElement:()=>({})},
      setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return this.attrs[k]},
      removeAttribute(k){delete this.attrs[k]},appendChild(c){this.children.push(c)},
      addEventListener(k,f){this.events[k]=f},closest(){return this.column}};
  }
  const select=node(), reset=node(), duration=node(), message=node();
  duration.column=node();message.column=node();
  duration.attrs["data-editor-sort-key"]="duration";message.attrs["data-editor-sort-key"]="message";
  const mobile=node(), field=node(), direction=node(), label=node();
  mobile.querySelector=selector=>({"#ed2-order-field":field,"#ed2-order-direction":direction,"#ed2-order-label":label})[selector];
  const root={querySelectorAll:()=>[duration,message],querySelector:selector=>selector==="[data-editor-sort-reset]"?reset:selector==="#ed2-order-mobile"?mobile:null}, changes=[];
  bindEditorOrder(select,root,()=>changes.push(select.value),"en");
  duration.events.click();assert.equal(select.value,"duration-asc");assert.equal(duration.column.attrs["aria-sort"],"ascending");
  duration.events.click();assert.equal(select.value,"duration-desc");assert.equal(duration.column.attrs["aria-sort"],"descending");
  duration.events.click();assert.equal(select.value,"original");assert.equal(reset.disabled,true);assert.equal(duration.column.attrs["aria-sort"],undefined);
  select.value="message-desc";select.events.change();assert.equal(message.column.attrs["aria-sort"],"descending");
  reset.events.click();assert.equal(select.value,"original");
  assert.equal(mobile.hidden,false);assert.equal(field.children.length,7);assert.equal(label.textContent,"Sort");
  assert.equal(direction.disabled,true);assert.equal(direction.textContent,"↕");
  assert.equal(select.hidden,true);
  field.value="size";field.events.change();assert.equal(select.value,"size-asc");assert.equal(direction.textContent,"↑");
  direction.events.click();assert.equal(select.value,"size-desc");assert.equal(direction.textContent,"↓");
  direction.events.click();assert.equal(select.value,"size-asc");assert.equal(field.value,"size");
  field.value="original";field.events.change();assert.equal(select.value,"original");assert.equal(direction.disabled,true);
  assert.deepEqual(changes,["duration-asc","duration-desc","original","message-desc","original","size-asc","size-desc","size-asc","original"]);
  assert.equal(nextEditorOrder("message-desc","size"),"size-asc");
});
