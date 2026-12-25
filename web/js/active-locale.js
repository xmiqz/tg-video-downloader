import { activeLanguage, subscribeLanguage } from "./i18n.js";

let current;
export function activeLocale() {
  if (!current) current = activeLanguage();
  return current;
}
subscribeLanguage(() => { current = activeLanguage(); });
globalThis.addEventListener?.("storage", () => { current = undefined; });

// Render UI labels only. Task names, server state identifiers and messages
// stay unchanged in data, RPC requests and action routing.
const labels = Object.freeze({
  "下载": ["Active", "実行中"],
  "重试": ["Retry", "再試行"],
  "复制": ["Copy", "コピー"],
  "会话 DC": ["Session DC", "セッション DC"],
  "文件 DC": ["File DC", "ファイル DC"],
  "未知": ["Unknown", "不明"],
  "channel": ["Channel", "チャンネル"],
  "comments": ["Comments", "コメント"],
  "下载中": ["Downloading", "ダウンロード中"],
  "正在下载": ["Downloading", "ダウンロード中"],
  "已完成": ["Completed", "完了済み"],
  "完成": ["Done", "完了"],
  "已存在": ["Already saved", "保存済み"],
  "失败": ["Failed", "失敗"],
  "已跳过": ["Skipped", "スキップ済み"],
  "跳过": ["Skip", "スキップ"],
  "已暂停": ["Paused", "一時停止中"],
  "等待中": ["Queued", "待機中"],
  "等待": ["Waiting", "待機"],
  "暂停": ["Pause", "一時停止"],
  "继续": ["Resume", "再開"],
  "开始": ["Start", "開始"],
  "移除": ["Remove", "削除"],
  "取消": ["Cancel", "キャンセル"],
  "中止任务": ["Stop task", "タスクを中止"],
  "中止": ["Stop", "中止"],
  "移除条目": ["Remove items", "項目を削除"],
  "确认移除条目": ["Confirm removal", "削除の確認"],
  "收起或展开该任务": ["Collapse or expand task", "タスクを開閉"],
  "收起/展开该任务": ["Collapse or expand task", "タスクを開閉"],
  "任务操作": ["Task actions", "タスク操作"],
  "任务": ["Task", "タスク"],
  "批量操作": ["Bulk actions", "一括操作"],
  "取消选择": ["Deselect", "選択を解除"],
  "下载任务分组": ["Download groups", "ダウンロードグループ"],
  "选择": ["Select", "選択"],
  "全选": ["Select all", "すべて選択"],
  "主号": ["Primary", "メイン"],
  "小号": ["Secondary", "サブ"],
  "自动": ["Auto", "自動"],
  "频道": ["Channel", "チャンネル"],
  "评论": ["Comments", "コメント"],
  "技术详情": ["Technical details", "技術情報"],
  "（该消息无文字内容）": ["No text in this message.", "このメッセージに本文はありません。"],
  "实时监控所有下载进度，点击任意任务查看消息详情": ["Track downloads and open a video to see its message.", "動画を開くとメッセージを確認できます。"],
  "勾选卡片可批量操作": ["Select videos for bulk actions", "動画を選択して一括操作"],
  "当前没有进行中的下载": ["No active downloads", "ダウンロード中の動画はありません"],
  "到「新建下载」选择频道与视频开始": ["Choose a channel and videos in New download.", "新規ダウンロードでチャンネルと動画を選択してください。"],
  "去新建": ["New download", "新規ダウンロード"],
  "暂无进行中任务": ["No active tasks", "実行中のタスクはありません"],
  "总体进度": ["Overall", "全体の進捗"],
  "收起舞台": ["Hide stage", "ステージを閉じる"],
  "展开舞台": ["Show stage", "ステージを開く"],
  "收起": ["Hide", "閉じる"],
  "展开": ["Show", "開く"],
  "准备": ["Preparing", "準備"],
  "正在准备下载任务": ["Preparing downloads", "ダウンロードを準備しています"],
  "准备下载": ["Preparing", "準備中"],
  "磁盘检查": ["Checking disk", "ディスク確認"],
  "正在检查保存位置与可用空间": ["Checking destination and free space", "保存先と空き容量を確認しています"],
  "检查磁盘": ["Checking disk", "ディスクを確認中"],
  "对账": ["Reconciling", "照合"],
  "正在核对本地文件与断点": ["Checking local files and resume data", "ローカルファイルと再開情報を照合しています"],
  "核对文件": ["Reconciling files", "ファイルを照合中"],
  "读取清单": ["Reading list", "一覧を読み込み中"],
  "正在读取 Telegram 清单": ["Reading the Telegram list", "Telegram の一覧を読み込んでいます"],
  "刷新引用": ["Refreshing links", "リンクを更新中"],
  "正在刷新文件引用": ["Refreshing file links", "ファイルリンクを更新しています"],
  "限流等待": ["Rate limit wait", "速度制限待ち"],
  "完成但有失败": ["Done with failures", "完了（失敗あり）"],
  "任务结束 · ": ["Finished · ", "終了 · "],
  "全部搬运完成": ["All transfers completed", "すべての転送が完了しました"],
  "任务结束 · 完成 ": ["Finished · Done ", "終了 · 完了 "],
  "已中止": ["Stopped", "中止済み"],
  "任务已中止，可继续未完成条目": ["Task stopped. Unfinished items can be resumed.", "タスクを中止しました。未完了の項目は再開できます。"],
  "任务已中止": ["Task stopped", "タスクを中止しました"],
  "任务失败": ["Task failed", "タスクに失敗しました"],
  "等待下载任务": ["Waiting for downloads", "ダウンロードタスクを待機中"],
  "等待任务": ["Waiting for tasks", "タスクを待機中"],
  "下拉刷新": ["Pull to refresh", "下に引いて更新"],
  "网络连接不可用，正在等待恢复…恢复后将自动刷新": ["Offline. Downloads will refresh when the connection returns.", "オフラインです。再接続後に自動で更新します。"],
  "下载中视图暂不可用": ["Downloads unavailable", "ダウンロード画面を開けません"],
  "视图初始化失败，可刷新页面重试。": ["Refresh to try again.", "再読み込みしてお試しください。"],
  "待处理": ["Pending", "未処理"],
  "并发": ["Slots", "並列"],
  "进行": ["Active", "実行中"],
  "限流": ["Rate limit", "速度制限"],
  "剩余": ["Left", "残り"],
  "连接诊断": ["Connection details", "接続情報"],
  "连接异常": ["Connection issue", "接続異常"],
  "网络连接超时或断开": ["Connection timed out or disconnected", "接続タイムアウトまたは切断"],
  "传输停滞": ["Transfer stalled", "転送が停止"],
  "Telegram 服务暂不稳定": ["Telegram service temporarily unstable", "Telegram サービスが一時的に不安定"],
  "自动重试已达上限": ["Automatic retry limit reached", "自動再試行の上限に達しました"],
  "Telegram 请求限流": ["Telegram rate limit", "Telegram のリクエスト制限"],
  "按账号分组": ["By account", "アカウント別"],
  "暂无已分派来源": ["No sources assigned", "割り当てなし"],
  "暂无来源账号": ["No source accounts", "取得元アカウントなし"],
  "未分派": ["Unassigned", "未割り当て"],
  "在下载列表查看此任务": ["Show this task in the download list", "このタスクをダウンロード一覧で表示"],
  "来源未知": ["Unknown source", "取得元不明"],
  "任务保存位置": ["Destination", "保存先"],
  "存储位置待确认": ["Destination pending", "保存先未確認"],
  "不可用": ["Unavailable", "利用不可"],
  "可写": ["Writable", "書き込み可"],
  "不可写": ["Read only", "書き込み不可"],
  "在线 · 写权限未知": ["Online · permissions unknown", "オンライン・権限不明"],
  "状态未知": ["Unknown", "不明"],
  "已用": ["Used", "使用済み"],
  "可用": ["Free", "空き"],
  "写入": ["Write", "書き込み"],
  "未采集": ["Not measured", "未計測"],
  "文件 DC 来自文件元数据，不代表实际下载端点。实际 CDN、IP、地区：未知。": ["File DC is file metadata, not the actual download endpoint. Actual CDN, IP, region: unknown.", "ファイル DC はメタデータであり、実際のダウンロード先ではありません。実際の CDN、IP、地域：不明。"],
  "暂停中…": ["Pausing…", "一時停止中…"],
  "跳过中…": ["Skipping…", "スキップ中…"],
  "移除中…": ["Removing…", "削除中…"],
  "恢复中…": ["Resuming…", "再開中…"],
  "正在中止…": ["Stopping…", "中止中…"],
  "恢复跳过中…": ["Restoring skipped items…", "スキップした項目を復元中…"],
  "处理中…": ["Working…", "処理中…"],
});

export function activeText(text, lang = activeLocale()) {
  if (!Object.hasOwn(labels, text)) return text;
  return lang === "en" ? labels[text][0] : lang === "ja" ? labels[text][1] : text;
}

// Only the structured download prefix belongs to the UI. Preserve the filename verbatim.
export function activePhaseDetail(phase, detail, lang = activeLocale()) {
  if (phase !== "downloading" || lang === "zh-CN") return detail;
  return detail.replace(
    /^(?:(?<leading>\d+\/\d+ (?:完成|完了) · )?(?:正在下载|下载中)(?=\s+\d+\/\d+(?:\s|$)))/,
    (match, leading) => (leading || "") + activeText("下载中", lang),
  );
}

export function activeCount(kind, n, lang = activeLocale()) {
  const variants = {
    tasks: [n + " 个任务下载中，按任务分组显示", n === 1 ? "1 active task" : n + " active tasks", "実行中のタスク " + n + " 件"],
    selected: ["已选 " + n, n + " selected", n + " 件選択"],
    restore: ["恢复 " + n, "Restore " + n, n + " 件復元"],
    skipped: ["恢复跳过 " + n + " 个", "Restore " + n + " skipped", n + " 件を復元"],
    sources: [n + " 个来源账号", n === 1 ? "1 source account" : n + " source accounts", "取得元 " + n + " アカウント"],
    downloads: [n + " 条下载任务", n === 1 ? "1 download task" : n + " download tasks", "ダウンロード " + n + " 件"],
    more: ["另有 " + n + " 条", n + " more", "ほか " + n + " 件"],
    destinations: [n + " 个存储位置", n === 1 ? "1 destination" : n + " destinations", "保存先 " + n + " 件"],
    hiddenFailures: ["（含 " + n + " 条失败）", " (including " + n + " failed)", "（" + n + " 件失敗を含む）"],
    hiddenTasks: ["另有 " + n + " 个", n + " more", "ほか " + n + " 件"],
  };
  return variants[kind][lang === "en" ? 1 : lang === "ja" ? 2 : 0];
}
