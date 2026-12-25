import test from 'node:test';
import assert from 'node:assert/strict';
import { actionToastText as tr } from '../../web/js/views/action-toast-locale.js';
import { readFile } from 'node:fs/promises';
test('task actions, settings and editor known messages fully covered in en/ja; unknown diagnostics and user paths unchanged',()=>{
 for (const v of ['扫新准备失败','删除任务失败','导出失败','部分导入','导入完成','切换壁纸失败','已保存','开始下载失败']) {
  assert.equal(tr(v,'zh'),v);for(const l of ['en','ja'])assert.notEqual(tr(v,l),v);
 }
 assert.equal(tr('标记失败：E110','en'),'Could not mark item: E110');
 assert.equal(tr('已创建新任务，跳过 3 条已在任务','en'),'New task created; 3 existing items skipped');
 assert.equal(tr('Z:/我的文件','en'),'Z:/我的文件');assert.equal(tr('NEW_ERROR','ja'),'NEW_ERROR');
});
test('four actual views route toast text via existing i18n-aware helper; imported counts use locale template',async()=>{
 for(const f of ['tasks','settings','new','editor']){
  const s=await readFile(new URL(`../../web/js/views/${f}.js`,import.meta.url),'utf8');
  assert.match(s,/toaster\.show\(\{ type: type, text: actionToastText\(text\)/);
 }
 const s=await readFile(new URL('../../web/js/views/settings.js', import.meta.url),'utf8');assert.match(s,/panelText\("stTpPartial", \[r.count\]\)/);assert.match(s,/panelText\("stTpImported", \[r.count\]\)/);
});

test("SMB scan source restriction is clear in all three interface languages",()=>{
 const error="SMB source tasks cannot be used for scan-new batches.";
 assert.match(tr(error,"zh-CN"),/暂不支持.*扫新/);
 assert.match(tr(error,"en"),/not supported/);
 assert.match(tr(error,"ja"),/対応していません/);
 assert.equal(tr("other raw diagnostic","zh-CN"),"other raw diagnostic");
});

test("download destination failures are localized",()=>{
 for(const error of ["Could not verify the download destination.","Selected SMB destination is unavailable."]){
  assert.notEqual(tr(error,"zh"),error);
  assert.notEqual(tr(error,"ja"),error);
  assert.match(tr(error,"en"),/location/);
 }
});
