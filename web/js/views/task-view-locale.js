// Display text shared by the task library and task detail sheet.
// Server status keys remain stable Chinese identifiers; only their rendered
// labels pass through this module.
import { activeLanguage } from "../i18n.js";

const TEXT = Object.freeze({
  "全部": ["All", "すべて"],
  "已完成": ["Completed", "完了済み"],
  "频道": ["Channel", "チャンネル"],
  "评论": ["Comments", "コメント"],
  "评论区": ["Comments", "コメント"],
  " · 创建 ": [" · Created ", " · 作成日 "],
  " 个": [" items", " 件"],
  " 任务卡": [" task card", " のタスクカード"],
  " 失败": [" failed", " 件失敗"],
  " 完成": [" completed", " 件完了"],
  " 未下": [" pending", " 件待機"],
  " 跳过": [" skipped", " 件スキップ"],
  "任务库 - TG 视频下载器": ["Task Library - TG Video Downloader", "タスク一覧 - TG Video Downloader"],
  "任务库暂不可用": ["The task library is unavailable", "タスク一覧を表示できません"],
  "视图初始化失败，可刷新页面重试。": ["Could not open this view. Refresh to try again.", "画面を開けませんでした。再読み込みしてお試しください。"],
  "任务详情": ["Task details", "タスクの詳細"],
  "任务条目": ["Task items", "タスクの項目"],
  "任务条目分页": ["Task item pages", "タスク項目のページ"],
  "任务读取失败": ["Could not read the task", "タスクを読み込めませんでした"],
  "打开任务详情失败": ["Could not open task details", "タスクの詳細を開けませんでした"],
  "条目状态筛选": ["Filter by item status", "項目の状態で絞り込み"],
  "筛选本任务视频名": ["Filter videos in this task", "このタスクの動画名で絞り込み"],
  "筛选本任务视频名/消息…": ["Filter videos or messages in this task…", "このタスクの動画名やメッセージで絞り込み…"],
  "第一页": ["First page", "最初のページ"],
  "上一页": ["Previous page", "前のページ"],
  "下一页": ["Next page", "次のページ"],
  "最后一页": ["Last page", "最後のページ"],
  "没有符合条件的条目": ["No matching items", "条件に一致する項目がありません"],
  "全部 0": ["All 0", "すべて 0"],
  "已完成 0": ["Completed 0", "完了済み 0"],
  "未下载 0": ["Not downloaded 0", "未ダウンロード 0"],
  "失败 0": ["Failed 0", "失敗 0"],
  "跳过 0": ["Skipped 0", "スキップ 0"],
  "继续下载": ["Resume download", "ダウンロードを再開"],
  "重试失败": ["Retry failed items", "失敗した項目を再試行"],
  "恢复跳过 ": ["Restore ", "スキップ済みの "],
  "共 ": ["Total ", "合計 "],
  "完成": ["Completed", "完了"],
  "已存在": ["Already exists", "保存済み"],
  "未下载": ["Not downloaded", "未ダウンロード"],
  "失败": ["Failed", "失敗"],
  "跳过": ["Skipped", "スキップ"],
  "错误：": ["Error: ", "エラー："],
  "该消息无文字内容": ["This message has no text", "このメッセージにテキストはありません"],
  "半成": ["Partial", "一部のみ"],
  "播放/打开文件": ["Play or open file", "ファイルを再生または開く"],
  "标记重新下载": ["Mark for redownload", "再ダウンロードに設定"],
  "标记跳过": ["Mark as skipped", "スキップに設定"],
  "从任务移除": ["Remove from task", "タスクから取り除く"],
  "展开条目详情 ": ["Expand item details: ", "項目の詳細を展開："],
  "读取条目文件状态失败": ["Could not read item file status", "項目のファイル状態を読み込めませんでした"],
  "读取失败": ["Could not read data", "データを読み込めませんでした"],
  "刷新任务详情失败": ["Could not refresh task details", "タスクの詳細を更新できませんでした"],
  "操作未生效": ["The action did not take effect", "操作が反映されませんでした"],
});

function translate(zh, language) {
  if (!Object.hasOwn(TEXT, zh)) return zh;
  const [en, ja] = TEXT[zh];
  if (language === "en") return en;
  if (language === "ja") return ja;
  return zh;
}

export function taskViewText(zh, language = activeLanguage()) {
  return translate(String(zh == null ? "" : zh), language);
}

export function taskStatusText(zh, language = activeLanguage()) {
  return taskViewText(zh, language);
}
