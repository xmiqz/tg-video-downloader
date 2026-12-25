import { activeLanguage } from "../i18n.js";
// Only translate app-owned phrases. Paths, user values and unknown backend diagnostics are unchanged.
const M = Object.freeze({
 "扫新准备失败":["Could not prepare the incremental scan","新着スキャンを準備できませんでした"],
 "请先登录 Telegram 账号":["Sign in to Telegram first","先に Telegram にログインしてください"],
 "该频道已有扫新流程正在进行":["An incremental scan is already running for this channel","このチャンネルの新着スキャンは既に実行中です"],
 "删除任务失败":["Could not delete the task","タスクを削除できませんでした"], "删除未生效":["Deletion did not take effect","削除が反映されませんでした"],
 "恢复跳过失败":["Could not restore skipped items","スキップ済み項目を復元できませんでした"],
 "无法确认下载是否启动":["Could not confirm whether downloading started","ダウンロードが開始されたか確認できませんでした"],
 "打开目录失败":["Could not open the folder","フォルダーを開けませんでした"], "目录不存在或无法打开":["The folder does not exist or cannot be opened","フォルダーが存在しないか、開けません"],
 "打开文件失败":["Could not open the file","ファイルを開けませんでした"], "播放页被浏览器拦截":["The browser blocked the player window","ブラウザーが再生画面をブロックしました"], "请允许本站弹出窗口后重试":["Allow pop-ups for this site and try again","このサイトのポップアップを許可して再試行してください"],
 "文件不存在或无法打开":["The file does not exist or cannot be opened","ファイルが存在しないか、開けません"], "标记条目状态失败":["Could not update item status","項目の状態を変更できませんでした"], "操作未生效":["The action did not take effect","操作が反映されませんでした"], "移除条目失败":["Could not remove the item","項目を取り除けませんでした"],
 "标记失败：":["Could not mark item: ","項目を更新できませんでした："], "移除失败：":["Could not remove item: ","項目を取り除けませんでした："], "打开失败：":["Could not open: ","開けませんでした："], "批量标记失败：":["Could not update selected items: ","選択した項目を更新できませんでした："], "批量移除失败：":["Could not remove selected items: ","選択した項目を取り除けませんでした："], "选择目录失败：":["Could not select folder: ","フォルダーを選択できませんでした："], "追加扫描失败：":["Could not start the append scan: ","追加スキャンを開始できませんでした："], "保存失败：":["Could not save: ","保存できませんでした："],
 "该功能需要登录，请在主窗口登录后重试":["Sign in in the main window and try again","メイン画面でログインしてから再試行してください"], "已开始后台追加扫描":["Background append scan started","バックグラウンド追加スキャンを開始しました"], "已保存":["Saved","保存しました"],
 "开始下载失败":["Could not start downloading","ダウンロードを開始できませんでした"], "已创建新任务":["New task created","タスクを作成しました"],
 "退出此浏览器失败":["Could not sign out of this browser","このブラウザーからログアウトできませんでした"], "请重试。":["Please try again.","再試行してください。"],
 "没有可导出的任务":["No exportable tasks","エクスポート可能なタスクがありません"], "没有选择任务":["No tasks selected","タスクが選択されていません"], "任务库为空，或尚未加载完成":["The task library is empty or still loading","タスク一覧が空であるか、読み込み中です"], "请先勾选要导出的任务":["Select the tasks to export first","エクスポートするタスクを選択してください"], "导出失败":["Export failed","エクスポートに失敗しました"], "桥接未就绪（请刷新页面）":["The local service is not ready. Refresh the page.","ローカルサービスの準備ができていません。再読み込みしてください。"], "未知错误":["Unknown error","不明なエラー"], "任务包无法解析":["Could not parse the task bundle","タスクパッケージを解析できませんでした"], "不是有效的 JSON 文件":["Not a valid JSON file","有効な JSON ファイルではありません"], "导入失败":["Import failed","インポートに失敗しました"], "部分导入":["Partial import","一部インポート"], "导入完成":["Import completed","インポートが完了しました"], "任务包超过 1 MiB 请求上限；请分批导出或使用停机数据目录迁移。":["The task bundle exceeds 1 MiB. Export in batches or migrate the data folder while stopped.","タスクパッケージは 1 MiB を超えています。分割エクスポートするか、停止中にデータフォルダーを移行してください。"],
 "切换壁纸失败":["Could not change the wallpaper","壁紙を変更できませんでした"], "删除失败":["Delete failed","削除に失敗しました"], "保存设置失败":["Could not save settings","設定を保存できませんでした"], "上传失败":["Upload failed","アップロードに失敗しました"], "路径已复制":["Path copied","パスをコピーしました"], "复制路径失败":["Could not copy the path","パスをコピーできませんでした"], "选择目录失败":["Could not choose the folder","フォルダーを選択できませんでした"], "保存下载目录失败":["Could not save the download folder","ダウンロードフォルダーを保存できませんでした"], "退出登录失败":["Sign-out failed","ログアウトに失敗しました"], "小号已提升为主号":["Secondary account promoted to primary","サブアカウントをメインに切り替えました"]
});
// Exact app-owned SMB error strings also need Chinese and Japanese display.
// Do not translate arbitrary server responses or expose additional details.
const SMB_ERRORS=Object.freeze({
 "Could not prepare the SMB download folder.":["无法创建或访问 SMB 下载文件夹，请检查保存位置。","Could not prepare the SMB download folder. Check the selected location.","SMB のダウンロードフォルダーを準備できません。保存先を確認してください。"],
 "Invalid custom folder name.":["自定义文件夹名称无效。","Invalid custom folder name.","指定したフォルダー名が無効です。"],
 "Could not verify the download destination.":["无法确认下载保存位置，请检查保存位置后重试。","Could not verify the download location. Check it and try again.","保存先を確認できません。保存先を確認して再試行してください。"],
 "Selected SMB destination is unavailable.":["SMB 保存位置不可用，请检查已保存的连接。","The selected SMB location is unavailable. Check the saved connection.","SMB の保存先を利用できません。保存済みの接続を確認してください。"],
 "SMB source tasks cannot be used for scan-new batches.":["当前版本暂不支持对 SMB 保存的任务执行扫新下载。","Incremental downloads from SMB tasks are not supported in this version.","このバージョンでは SMB 保存タスクの新着ダウンロードに対応していません。"],
 "SMB destination is not available for scan-new batches.":["追加扫描暂不支持自定义 SMB 保存位置。","Custom SMB destinations are not supported for incremental scans.","新着スキャンでは SMB の保存先を指定できません。"],
 "SMB destination is unavailable.":["SMB 保存位置不可用，请检查已保存的连接。","SMB destination is unavailable. Check the saved connection.","SMB 保存先を利用できません。保存済みの接続を確認してください。"],
 "Local folder and SMB destination cannot be combined.":["不能同时选择本机目录和 SMB 保存位置。","Select either a local directory or an SMB destination.","ローカルフォルダーと SMB 保存先は同時に指定できません。"],
});
export function actionToastText(value, language=activeLanguage()) {
 if (typeof value !== "string") return value;
 if (Object.hasOwn(SMB_ERRORS,value)) return SMB_ERRORS[value][language==="ja"?2:language==="en"?1:0];
 if (language === "zh" || !(language === "en" || language === "ja")) return value;
 const col = language === "en" ? 0 : 1;
 if (Object.hasOwn(M,value)) return M[value][col];
 for (const key of Object.keys(M)) if(key.endsWith("：") && value.startsWith(key)) return M[key][col] + value.slice(key.length);
 const match = /^已创建新任务，跳过 (\d+) 条已在任务$/.exec(value);
 if(match) return col===0 ? `New task created; ${match[1]} existing items skipped` : `タスクを作成しました。登録済みの ${match[1]} 件をスキップしました`;
 return value;
}
