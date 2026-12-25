import test from "node:test";
import assert from "node:assert/strict";
import { setLanguage } from "../../web/js/i18n.js";

test.beforeEach(() => setLanguage("zh-CN"));
test.afterEach(() => setLanguage("system"));
import { mountDrawerRecent, recentDrawerTasks } from "../../web/js/drawer-recent.js";

test("drawer shows the first three unique real task summaries without counting skips as downloads", () => {
  const rows = [
    {},
    { id: "3", channel_title: "活动任务", total: 1000, finished: 999, active: true },
    { id: "3", channel_title: "重复任务", total: 1, finished: 1 },
    { id: "2", channel: "已归档", total: 3, finished: 2, skipped: 1 },
    { id: "1", total: 3, finished: 1, failed: 2 },
    { id: "0", total: 4, finished: 4 },
  ];
  const tasks = recentDrawerTasks(rows);
  assert.deepEqual(tasks.map(t => [t.id, t.title, t.status, t.percent]), [
    ["3", "活动任务", "下载中", 99],
    ["2", "已归档", "含跳过项", 67],
    ["1", "未命名任务", "有失败项", 33],
  ]);
  assert.equal(recentDrawerTasks([{ id: "x", total: 0 }])[0].percent, null);
  assert.equal(recentDrawerTasks([{ id: "x", total: 4, finished: 9 }])[0].percent, 100);
});

function node() {
  return {
    children: [], attributes: {}, events: {},
    get textContent() {
      return this.children.map(c => typeof c === "string" ? c : c.textContent).join("");
    },
    set textContent(value) { this.children = [value]; },
    append(...children) { this.children.push(...children); },
    appendChild(child) { this.append(child); },
    replaceChildren(...children) { this.children = children; },
    setAttribute(key, value) { this.attributes[key] = value; },
    removeAttribute(key) { delete this.attributes[key]; },
    addEventListener(type, callback) { this.events[type] = callback; },
  };
}

test("stale pending reads do not redraw a closed drawer; real rows select by id", async () => {
  const list = node();
  const note = node();
  let resolveRead;
  const pending = new Promise(resolve => { resolveRead = resolve; });
  const selected = [];
  const recent = mountDrawerRecent({
    doc: { createElement: node }, list, note,
    read: () => pending, select: id => selected.push(id),
  });
  const beforeClose = recent.open();
  assert.equal(list.attributes["aria-busy"], "true");
  recent.close();
  resolveRead([{ id: "demo", channel_title: "<private as text>", total: 4, finished: 2 }]);
  await beforeClose;
  assert.equal(list.children.length, 0);
  await recent.open();
  assert.equal(note.hidden, true);
  assert.equal(list.attributes["aria-busy"], undefined);
  const button = list.children[0].children[0];
  assert.equal(button.children[0].textContent, "<private as text>");
  assert.equal(button.children[1].textContent, "待下载 · 2/4 · 50%");
  button.events.click();
  assert.deepEqual(selected, ["demo"]);
});

test("drawer reports empty and unavailable states without offering fictitious tasks", async () => {
  const list = node(), note = node();
  let fail = false;
  const recent = mountDrawerRecent({
    doc: { createElement: node }, list, note,
    read: async () => { if (fail) throw new Error("unavailable"); return []; },
    select: () => assert.fail("no task should be selectable"),
  });
  await recent.open();
  assert.equal(note.textContent, "还没有下载任务");
  fail = true;
  await recent.open();
  assert.equal(note.textContent, "暂时无法读取最近任务");
  assert.equal(list.children.length, 0);
  assert.equal(list.attributes["aria-busy"], undefined);
});

test("a terminal refresh keeps old rows until a fresh summary replaces them", async () => {
  const list = node(), note = node();
  let finish;
  const events = [];
  const recent = mountDrawerRecent({
    doc: { createElement: node }, list, note, select: () => {},
    read(options) {
      events.push(options);
      if (!options.afterPending) return [{ id: "run", total: 1, active: true }];
      return new Promise(resolve => { finish = resolve; });
    },
  });
  await recent.open();
  const previous = list.children[0];
  const updating = recent.open({ preserve: true });
  assert.equal(list.children[0], previous);
  assert.equal(note.hidden, true);
  finish([{ id: "run", total: 1, finished: 1 }]);
  await updating;
  assert.equal(list.children[0].children[0].children[1].textContent, "已完成 · 1/1 · 100%");
  assert.deepEqual(events, [{ afterPending: false }, { afterPending: true }]);
});
for (const [locale, empty, complete] of [
  ["en", "No download tasks yet", "Complete"],
  ["ja", "ダウンロードタスクはまだありません", "完了"],
]) {
  test("drawer independently follows chosen locale " + locale, async () => {
    setLanguage(locale);
    const list = node(), note = node();
    let rows = [];
    const drawer = mountDrawerRecent({
      doc: { createElement: node }, list, note,
      read: async () => rows, select: () => {},
    });
    await drawer.open();
    assert.equal(note.textContent, empty);
    rows = [{id:"a",total:1,finished:1}];
    await drawer.open();
    assert.equal(list.children[0].children[0].children[1].textContent, complete + " · 1/1 · 100%");
  });
}

test("recent navigation tells the router whether the task is currently downloading", async () => {
  const list = node(), note = node(), selected = [];
  const recent = mountDrawerRecent({
    doc: { createElement: node }, list, note,
    read: async () => [{id:"run", active:true}, {id:"done",total:1,finished:1}],
    select: (...args) => selected.push(args),
  });
  await recent.open();
  const row = list.children[0];
  list.children.forEach(item => item.children[0].events.click());
  assert.deepEqual(selected, [["run",true],["done",false]]);
  await recent.open({preserve:true});
  assert.equal(list.children[0],row, "unchanged summaries must not replace existing rows");
});
