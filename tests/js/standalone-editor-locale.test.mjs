import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
const file=n=>readFileSync(new URL("../../web/"+n, import.meta.url),"utf8");
const raw=file("taskedit.html").replace(/<!--[\s\S]*?-->/g,"");
const labels=[...raw.matchAll(/>\s*([^<>]*[\u4e00-\u9fff][^<>]*)\s*</g)].map(m=>m[1].trim());
const attr=[...raw.matchAll(/(?:title|placeholder|aria-label)="([^"]*[\u4e00-\u9fff][^"]*)"/g)].map(m=>m[1]);
for(const lang of ["zh-CN","en","ja"]){
  test("standalone editor "+lang+" static labels and dynamic row",()=>{
    const texts=labels.map(v=>({nodeValue:v}));
    const attrs=attr.map(v=>({value:v,getAttribute:k=>k==="title"?v:null,setAttribute(k,s){this.value=s;}}));
    const elements=new Map();
    const pageChildren=new Map();
    elements.set("ed2-paging",{hidden:true,setAttribute(){},querySelector(key){if(!pageChildren.has(key))pageChildren.set(key,{});return pageChildren.get(key);}});
    const document={title:"任务编辑",documentElement:{},body:{},
      createTreeWalker(){let i=0;return {nextNode:()=>texts[i++]||null};},
      querySelectorAll:()=>attrs,
      getElementById(key){if(!elements.has(key))elements.set(key,{value:"",classList:{toggle(){}}});return elements.get(key);},
      addEventListener(){},createElement(){return {};}
    };
    const window={addEventListener(){},pywebview:{api:{}}};
    const c=vm.createContext({window,document,location:{search:"?id=fixture&lang="+lang},URLSearchParams,
      navigator:{languages:["zh-CN"]},localStorage:{getItem:()=> "zh-CN"},NodeFilter:{SHOW_TEXT:4}});
    vm.runInContext(file("js/taskedit-locale.js"),c);
    assert.equal(document.documentElement.lang,lang);
    for(const label of [...labels,...attr]) assert.ok(Object.hasOwn(window.edEditorWords,label),label);
    if(lang==="en") assert.ok(texts.some(x=>x.nodeValue==="Save directory"));
    if(lang==="ja") assert.ok(texts.some(x=>x.nodeValue==="保存先"));
    vm.runInContext(file("js/taskedit.js"),c);
    c.items=[{msg:42,src:"channel",name:"原始文件名.mp4",status:"skipped",duration:5,text:"原始中文消息"}];
    vm.runInContext("state.items=items;edRender();",c);
    const html=document.getElementById("ed2-rows").innerHTML;
    const expected=lang==="en"?["Skipped","Restore to pending","Restore"]:lang==="ja"?["スキップ","未ダウンロードに戻す","戻す"]:["跳过","恢复为未下载","恢复"];
    for(const item of expected)assert.ok(html.includes(item),item);
    assert.ok(html.includes("原始文件名.mp4") && html.includes("原始中文消息"));
    assert.ok(html.includes("channel:42"));
    c.items=Array.from({length:5000},(_,i)=>({msg:i+1,src:"channel",name:"fixture-"+(i+1)+".mp4",status:"pending",duration:5,text:"synthetic"}));
    vm.runInContext("state.items=items;edRender();",c);
    const rowCount=()=>[...document.getElementById("ed2-rows").innerHTML.matchAll(/data-k=/g)].length;
    assert.equal(rowCount(),80);
    vm.runInContext("edSelectAll(true);edMovePage(62);",c);
    assert.equal(vm.runInContext("state.selected.size",c),5000);
    assert.equal(rowCount(),40);
    assert.ok(document.getElementById("ed2-rows").innerHTML.includes("channel:5000"));
    document.getElementById("ed2-q").value="fixture-5000.mp4";
    vm.runInContext("edRender();",c);
    assert.equal(rowCount(),1);assert.equal(vm.runInContext("edPage",c),0);
    assert.equal(vm.runInContext("state.selected.size",c),5000);
    if(lang==="en")assert.ok(document.getElementById("ed2-rows").innerHTML.includes(">Skip</button>"));
    vm.runInContext("edSelectAll(false);",c);
    assert.equal(vm.runInContext("state.selected.size",c),0);

    assert.equal(window.edTr("已选 {0}",3),lang==="en"?"3 selected":lang==="ja"?"3 件選択":"已选 3");
  });
}
