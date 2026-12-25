import { strict as assert } from "node:assert";
import { test } from "node:test";
import { editorOrder, labelEditorOrder } from "../../web/js/views/editor-order-control.js";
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
    assert.equal(children.length,7);
    assert.equal(children.filter(c=>c.textContent).length,7);
  });
}
