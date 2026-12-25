import test from "node:test";
import assert from "node:assert/strict";
import {createToaster} from "../../web/js/ui/toast.js";
class Elem {
 constructor(){this.children=[];this.dataset={};this.isConnected=true;this.className="";this._classes=new Set();this.classList={add:x=>this._classes.add(x),contains:x=>this._classes.has(x)}}
 append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n)}}
 appendChild(n){this.append(n)}
 setAttribute(){}
 addEventListener(){}
 querySelectorAll(s){return this.children.flatMap(c=>[...(s===".u-toast"&&c.className.split(" ").includes("u-toast")?[c]:[]),...c.querySelectorAll(s)])}
 remove(){this.isConnected=false;if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this)}
 insertBefore(n,b){this.children.splice(this.children.indexOf(b),0,n);n.parent=this}
}
test("persistent identical error has only one card; distinct errors remain",()=>{
 const x=createToaster({doc:{body:new Elem(),createElement:()=>new Elem()}});
 const id=x.show({type:"error",text:"cannot verify"});
 for(let i=0;i<3;i++)assert.equal(x.show({type:"error",text:"cannot verify"}),id);
 assert.equal(x.size(),1);
 assert.notEqual(x.show({type:"error",text:"other failure"}),id);assert.equal(x.size(),2);
 x.destroy();
});
