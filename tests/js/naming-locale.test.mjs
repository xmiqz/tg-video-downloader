import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { applyTranslations, setLanguage, t } from "../../web/js/i18n.js";
import { createNamingBar, rowNameStateText } from "../../web/js/naming.js";
function el(tag, attrs={}, children=[]) {
  const node={tag, attrs:{...attrs}, children:children.filter(Boolean), checked:attrs.checked, disabled:attrs.disabled, textContent:attrs.text||"",
    handlers:{}, addEventListener(kind,fn){this.handlers[kind]=fn;}, getAttribute(k){return this.attrs[k];},
    setAttribute(k,v){this.attrs[k]=v;},
    querySelectorAll(q){const key=q.slice(1,-1); return this.children.flatMap(c=>[...(Object.hasOwn(c.attrs,key)?[c]:[]),...c.querySelectorAll(q)]);}};
  return node;
}
test("shared new-page naming controls switch all labels, titles and aria without resetting mode",()=>{
  const storage={setItem(){}};
  setLanguage("en",storage);
  const bar=createNamingBar(el,{mode:"wide"});
  const strings=()=>bar.el.querySelectorAll("[data-i18n]").map(n=>n.textContent);
  assert.deepEqual(strings(),["Smart renaming (advanced)","Rename","Use more context","Select all for renaming","Deselect all for renaming"]);
  assert.equal(bar.el.querySelectorAll("[data-i18n-aria]")[0].attrs["aria-label"],"Naming mode");
  setLanguage("ja",storage);applyTranslations(bar.el,"ja");
  assert.deepEqual(strings(),["スマート名前変更（詳細）","名前変更","追加コンテキストを使用","名前変更をすべて選択","名前変更の選択をすべて解除"]);
  assert.equal(bar.el.querySelectorAll("[data-i18n-title]")[0].attrs.title,"表示中の全項目に変更後の名前を使用");
  assert.equal(bar.state(),"wide");
  setLanguage("zh-CN",storage);applyTranslations(bar.el,"zh-CN");
  assert.deepEqual(strings(),["智能重命名（高级）","改名","更宽上下文命名","命名全选","命名全不选"]);
});
test("preview statuses and dynamic naming note use active language; no Chinese literal path remains",()=>{
  for(const [lang,done,pending,keep] of [
    ["en","Renamed (downloaded)","Name saved (not downloaded)","Keep original"],
    ["ja","名前変更済み（ダウンロード済み）","名前登録済み（未ダウンロード）","元の名前を保持"],
    ["zh-CN","已改名（已下载）","已登记（未下载）","不改名"],
  ]) {
    setLanguage(lang,{setItem(){}});
    assert.equal(rowNameStateText({status:"done"}),done);
    assert.equal(rowNameStateText({status:"pending"}),pending);
    assert.equal(t("namingKeep"),keep);
    assert.ok(t("namingStale").length>0);
  }
  const src=readFileSync(new URL("../../web/js/views/new.js",import.meta.url),"utf8");
  assert.doesNotMatch(src,/NAMING_COPY|rowNameStateText\(it\)\s*:\s*"不改名"/);
  assert.match(src,/export function onLanguageChange\(\)[\s\S]*?renderPreview\(\);/);
  assert.match(src,/export function onEnter\(\)[\s\S]*?onLanguageChange\(\);/);
  assert.match(src,/namingBar\.setNote\(t\(stale \? "namingStale" : "namingNote"\)\)/);
});
