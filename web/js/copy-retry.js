// Bind only the copy controls. Refreshing the whole editor would lose unsaved fields.
const running = new WeakMap();

export function renderCopies(button, count, task, tr) {
  if (running.has(button)) return;
  button.hidden = !task.interpolation_retry && !task.interpolation_job;
  button.textContent = tr("重试未完成副本");
  count.textContent = task.interpolation_ready || task.interpolation_incomplete
    ? tr("补帧副本（成功 / 未完成）") + " " + task.interpolation_ready + " / " + task.interpolation_incomplete : "";
}

export async function retryCopies(button, count, id, api, tr, notify, resume = "") {
  const current = running.get(button);
  if (current) {
    if (resume || !current.job) return;
    button.disabled = true;
    try {
      const r = await api.job_cancel(current.job);
      if (r?.ok && running.get(button) === current) button.textContent = tr("正在取消补帧");
      else button.disabled = false;
    } catch { button.disabled = false; }
    return;
  }
  const ticket = {};
  running.set(button, ticket);
  button.disabled = true;
  let task;
  try {
    const result = resume ? {ok: true, job_id: resume} : await api.editor_save(id, {retry_copies: true});
    if (!result?.ok || !result.job_id) throw Error(result?.error || "补帧未完成");
    ticket.job = result.job_id;
    button.textContent = tr("取消补帧");
    button.disabled = false;
    let misses = 0;
    while (button.isConnected) {
      let snap;
      try {
        snap = await api.job_state(ticket.job);
        misses = 0;
      } catch {
        if (++misses === 3) notify("error", tr("无法读取补帧状态"));
        await new Promise(resolve => setTimeout(resolve, Math.min(5000, 800 * misses)));
        continue;
      }
      if (!snap?.ok || !snap.job) throw Error("无法读取补帧状态");
      const job = snap.job;
      if (["done","cancelled","error"].includes(job.state)) {
        const response = await api.editor_data(id, false);
        if (response?.ok) task = response.task;
        if (!button.isConnected) return;
        if (job.state === "error") throw Error(job.error || "补帧未完成");
        notify("ok", tr(job.state === "done" ? "补帧副本已生成" : "已取消补帧"));
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 800));
    }
  } catch (err) {
    if (button.isConnected) notify("error", tr(err.message || "补帧未完成"));
  } finally {
    running.delete(button);
    button.disabled = false;
    button.textContent = tr("重试未完成副本");
    if (task) renderCopies(button, count, task, tr);
  }
}
