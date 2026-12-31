export const LANGUAGE_KEY = "tvd.ui-language";
export const LANGUAGE_OPTIONS = Object.freeze(["system", "zh-CN", "en", "ja"]);

const STRINGS = Object.freeze({
  namingToggle: ["智能重命名（高级）", "Smart renaming (advanced)", "スマート名前変更（詳細）"],
  namingRename: ["改名", "Rename", "名前変更"],
  namingWide: ["更宽上下文命名", "Use more context", "追加コンテキストを使用"],
  namingAll: ["命名全选", "Select all for renaming", "名前変更をすべて選択"],
  namingNone: ["命名全不选", "Deselect all for renaming", "名前変更の選択をすべて解除"],
  namingField: ["拟命名", "Proposed name", "変更後の名前"],
  namingPlaceholder: ["留空=保持原名", "Leave blank to keep original", "空欄の場合は元の名前を保持"],
  namingRenamed: ["已改名（已下载）", "Renamed (downloaded)", "名前変更済み（ダウンロード済み）"],
  namingPreview: ["拟用名称", "Proposed name", "変更後の名前（予定）"],
  namingRecorded: ["已登记（未下载）", "Name saved (not downloaded)", "名前登録済み（未ダウンロード）"],
  namingKeep: ["不改名", "Keep original", "元の名前を保持"],
  namingNote: ["勾选=参与命名；取消勾选=使用原文件名；未下载条目下载完成即按此命名", "Select items to rename; deselect to keep original filenames. Pending files use the new name upon download.", "選択した項目の名前を変更し、選択解除した項目は元の名前を保持します。未ダウンロードの項目は完了後に適用されます。"],
  namingStale: ["命名档位已切换：重新搜索后按新档位生成拟命名", "Naming mode changed. Search again to generate new names.", "命名方法が変更されました。もう一度検索して新しい名前を生成してください。"],
  namingAllTitle: ["所有行启用命名（使用拟用新名）", "Use proposed names for all visible items", "表示中の全項目に変更後の名前を使用"],
  namingNoneTitle: ["所有行取消命名（使用并展示原文件名）", "Keep original names for all visible items", "表示中の全項目の元の名前を保持"],
  namingModeAria: ["命名档位", "Naming mode", "命名方法"],
  namingSettingsAria: ["命名设置", "Naming settings", "命名設定"],
  stTpChoose: ["选择要导出的任务", "Choose tasks to export", "エクスポートするタスクを選択"],
  stTpExport: ["导出所选", "Export selected", "選択項目をエクスポート"],
  stTpImport: ["导入任务包", "Import task bundle", "タスクパックをインポート"],
  stTpLoadError: ["读取任务列表失败：{0}", "Could not load task list: {0}", "タスク一覧の読み込みに失敗：{0}"],
  stTpBridge: ["桥接未就绪（请刷新页面）", "Connection not ready (refresh the page)", "接続準備ができていません（ページを更新）"],
  stTpUnknown: ["未知错误", "Unknown error", "不明なエラー"],
  stTpEmpty: ["任务库为空，没有可导出的任务。", "The library is empty; nothing to export.", "タスク一覧が空のため、エクスポートできません。"],
  stTpMeta: ["{0} 条 · 已完成 {1} · {2}", "{0} items · {1} completed · {2}", "{0} 件 · 完了 {1} 件 · {2}"],
  stTpSelectHint: ["勾选后点「导出所选」。", "Select tasks, then click Export selected.", "選択後に「選択項目をエクスポート」を押してください。"],
  stTpSaveDevice: ["请在系统窗口中选择保存位置。保存成功后会收到提示。", "Choose a location in the system dialog. A message will confirm when the file is saved.", "システム画面で保存先を選んでください。保存が完了すると通知が表示されます。"],
  stTpExported: ["已导出 {0} 个任务。", "Exported {0} tasks.", "{0} 件のタスクをエクスポートしました。"],
  stTpImported: ["已导入 {0} 个任务。", "Imported {0} tasks.", "{0} 件のタスクをインポートしました。"],
  stTpPartialTitle: ["部分导入", "Partial import", "一部インポート"],
  scanAlreadySkipped: ["已跳过 {0} 条已在任务", "Skipped {0} items already in tasks", "タスクに追加済みの {0} 件をスキップ"],
  scanNewTaskCreated: ["已创建新任务", "New task created", "新規タスクを作成しました"],
  stTpPartial: ["部分导入：仍有 {0} 个任务保留；重新打开列表可查看。", "Partial import: {0} tasks retained. Reopen the list to view them.", "一部インポート：{0} 件が保存されています。一覧を開き直してください。"],
  stTpImportError: ["导入失败：{0}", "Import failed: {0}", "インポートに失敗：{0}"],
  stWpSaved: ["已保存的壁纸", "Saved wallpapers", "保存済み壁紙"],
  stWpSavedCount: ["已保存的壁纸 · {0} 张", "Saved wallpapers · {0}", "保存済み壁紙 · {0} 枚"],
  stWpSavedLatest: ["已保存的壁纸 · {0} 张（最近 {1}）", "Saved wallpapers · {0} (latest {1})", "保存済み壁紙 · {0} 枚（最新 {1}）"],
  stWpUpload: ["上传背景", "Upload background", "背景をアップロード"],
  stWpSync: ["立即同步", "Sync now", "今すぐ同期"],
  stWpKeep: [" 保存历史壁纸（之后可随时切回）", " Keep wallpaper history (restore anytime)", " 壁紙履歴を保存（いつでも復元可能）"],
  stWpLoadError: ["壁纸状态读取失败", "Could not load wallpaper status", "壁紙の状態を読み込めません"],
  stWpSyncError: ["壁纸同步失败", "Wallpaper sync failed", "壁紙の同期に失敗しました"],
  stWpNone: ["尚未缓存壁纸，点「立即同步」获取今天的图。", "No cached wallpaper. Click Sync now to get today's image.", "壁紙が未保存です。「今すぐ同期」で今日の画像を取得します。"],
  stWpCurrent: ["当前：{0}{1}{2}", "Current: {0}{1}{2}", "現在：{0}{1}{2}"],
  stWpStale: ["（Bing 已更新为 {0}，点「立即同步」换新）", " (Bing updated to {0}; click Sync now)", "（Bing の最新は {0}。「今すぐ同期」で更新）"],
  stAltPhoneLabel: ["小号手机号（含国家区号，不带 +）", "Secondary account phone number (country code, without +)", "サブアカウントの電話番号（国番号を含む、+ は不要）"],
  stAltVerifyLogin: ["验证并登录", "Verify and sign in", "確認してログイン"],
  stAltQrHint: ["用手机 Telegram 的“已登录设备”扫码添加小号；二维码过期后点刷新。", "Scan with Telegram’s Devices screen on your phone to add a secondary account. Refresh after expiry.", "スマートフォンの Telegram の「デバイス」で QR を読み取ってサブアカウントを追加します。有効期限切れの場合は更新してください。"],
  qaUi2_0: ["手机号（含国家区号，不带 +）", "Phone number (country code, without +)", "電話番号（国番号を含む、+ は不要）"],
  qaUi2_1: ["Telegram 登录验证码", "Telegram sign-in code", "Telegram ログイン確認コード"],
  qaUi2_2: ["两步验证密码", "Two-step verification password", "2段階認証パスワード"],
  qaUi2_3: ["手机号", "Phone number", "電話番号"],
  qaUi2_4: ["如 12345", "e.g. 12345", "例：12345"],
  qaUi2_5: ["验证码", "Verification code", "確認コード"],
  qaUi2_6: ["2FA 密码", "2FA password", "2FA パスワード"],
  qaUi2_7: ["发送验证码", "Send code", "確認コードを送信"],
  qaUi2_8: ["扫码登录（推荐）", "Sign in with QR code (recommended)", "QR コードでログイン（推奨）"],
  qaUi2_9: ["刷新二维码", "Refresh QR code", "QR コードを更新"],
  qaUi2_10: ["已收到验证码？直接输入", "Already have a code? Enter it", "確認コードを受け取った場合は入力"],
  qaUi2_11: ["登录", "Sign in", "ログイン"],
  qaUi2_12: ["返回", "Back", "戻る"],
  qaUi2_13: ["收不到验证码？改用扫码登录", "No code? Sign in with QR code", "コードが届かない場合は QR コードでログイン"],
  qaUi2_14: ["确认", "Confirm", "確認"],
  qaUi2_15: ["暂不登录（游客模式）", "Continue as guest", "ゲストとして続行"],
  qaUi2_16: ["登录后开始下载频道视频", "Sign in to download channel videos", "ログインしてチャンネル動画をダウンロード"],
  qaUi2_17: ["退出此浏览器", "Sign out of this browser", "このブラウザーからログアウト"],
  qaUi2_18: ["重试获取资料", "Retry loading account", "アカウント情報を再取得"],
  qaUi2_19: ["去任务库", "Go to task library", "タスク一覧へ"],
  qaUi2_20: ["管理账号", "Manage accounts", "アカウント管理"],
  qaUi2_21: ["添加小号、查看账号状态", "Add a secondary account or view account status", "サブアカウント追加・状態確認"],
  qaUi2_22: ["仅结束网页会话，Telegram 和下载任务不受影响", "Ends only this web session; Telegram and download tasks are unaffected", "Web セッションのみ終了し、Telegram とタスクには影響しません"],
  qaUi2_23: ["已登录", "Signed in", "ログイン済み"],
  qaUi2_24: ["版本信息", "Version information", "バージョン情報"],
  qaUi2_25: ["登录视图加载失败，请稍后重试。", "Could not open sign-in. Try again later.", "ログイン画面を読み込めません。再試行してください。"],
  qaUi2_26: ["获取账号资料中…", "Loading account information…", "アカウント情報を読み込み中…"],
  qaUi2_27: ["全部", "All", "すべて"],
  qaUi2_28: ["未完成", "Incomplete", "未完了"],
  qaUi2_29: ["已完成", "Completed", "完了済み"],
  qaUi2_30: ["有失败", "Has failures", "失敗あり"],
  qaUi2_31: ["自动", "Auto", "自動"],
  qaUi2_32: ["全部完成", "All completed", "すべて完了"],
  qaUi2_33: ["待下 ", "Pending ", "待機 "],
  qaUi2_34: ["失败 ", "Failed ", "失敗 "],
  qaUi2_35: ["跳过 ", "Skipped ", "スキップ "],
  qaUi2_36: ["恢复跳过 ", "Restore skipped ", "スキップ済みを復元 "],
  qaUi2_37: [" 个", " items", " 件"],
  qaUi2_38: [" 任务卡", " task card", " のタスクカード"],
  qaUi2_39: [" 完成", " completed", " 件完了"],
  qaUi2_40: ["删除任务记录？已下载视频不会被删除。", "Delete task record? Downloaded videos are kept.", "タスク記録を削除しますか？ダウンロード済み動画は保持されます。"],
  qaUi2_41: ["确认操作", "Confirm action", "操作を確認"],
  qaUi2_42: ["确定", "Confirm", "確認"],
  qaUi2_43: ["取消", "Cancel", "キャンセル"],
  qaUi2_44: ["删除整个任务记录？已下载视频不会删除。", "Delete the entire task record? Downloaded videos are kept.", "タスク記録全体を削除しますか？ダウンロード済み動画は保持されます。"],
  qaUi2_45: ["从任务移除该条目？本地文件不会删除。", "Remove this item? Local files are kept.", "項目をタスクから削除しますか？ローカルファイルは保持されます。"],
  qaUi2_46: ["搜索中…", "Searching…", "検索中…"],
  qaUi2_47: ["已在任务", "Already in task", "タスクに追加済み"],
  qaUi2_48: ["是否用新名命名（取消勾选=使用并展示原文件名）", "Use new name (uncheck for original name)", "新しい名前を使用（解除で元の名前）"],
  qaUi2_49: ["是否重命名 ", "Rename ", "名前を変更 "],
  qaUi2_50: ["拟用新名（可编辑；任务创建后下载完成即按此命名）", "Proposed name (editable; used on completed downloads)", "新しい名前（編集可能・ダウンロード完了時に適用）"],
  qaUi2_51: ["展开高级详情（完整文件名/正文/引用）", "Expand file name, message and reference details", "ファイル名・本文・引用の詳細を表示"],
  qaUi2_52: ["收起", "Collapse", "閉じる"],
  qaUi2_53: ["详情", "Details", "詳細"],
  qaUi2_54: ["原文件名：", "Original name: ", "元のファイル名："],
  qaUi2_55: ["消息正文：", "Message: ", "本文："],
  qaUi2_56: ["引用文本：", "Quoted text: ", "引用："],
  qaUi2_57: ["正在搜索频道历史消息…", "Searching channel history…", "チャンネル履歴を検索中…"],
  qaUi2_58: ["结果会随着扫描推进持续追加，已到达的条目可立即勾选。", "Results arrive while scanning. You can select items as they appear.", "スキャン中に結果が追加され、表示された項目はすぐ選択できます。"],
  qaUi2_59: ["没有可选择的视频", "No videos to select", "選択できる動画はありません"],
  qaUi2_60: ["返回修改条件", "Edit filters", "条件を変更"],
  qaUi2_61: ["清除搜索词", "Clear search", "検索語をクリア"],
  qaUi2_62: ["正在搜索…", "Searching…", "検索中…"],
  qaUi2_63: ["已扫描 0 条 · 已匹配 0 条", "Scanned 0 · Matched 0", "スキャン 0 件・一致 0 件"],
  qaUi2_64: ["搜索完成 · 共 ", "Search complete · Total ", "検索完了 · 合計 "],
  qaUi2_65: [" 条", " items", " 件"],
  qaUi2_66: ["已停止搜索", "Search stopped", "検索を停止しました"],
  qaUi2_67: ["已到达 ", "Received ", "取得済み "],
  qaUi2_68: [" 条仍可勾选下载", " items can still be selected", " 件は引き続き選択できます"],
  qaUi2_69: ["搜索失败", "Search failed", "検索に失敗しました"],
  qaUi2_70: ["准备下载…", "Preparing download…", "ダウンロードを準備中…"],

  skydiveUi0: ["任务库", "Task library", "タスク一覧"],
  skydiveUi1: ["查看历史任务与已下载视频，继续或编辑任务", "View saved tasks and downloaded videos; resume or edit tasks", "履歴とダウンロード済み動画を確認し、タスクを再開・編集"],
  skydiveUi2: ["搜索频道名…", "Search channel names…", "チャンネル名を検索…"],
  skydiveUi3: ["搜索频道名", "Search channel names", "チャンネル名を検索"],
  skydiveUi4: ["任务列表", "Task list", "タスク一覧"],
  skydiveUi5: ["没有符合条件的任务", "No matching tasks", "条件に一致するタスクはありません"],
  skydiveUi6: ["继续", "Resume", "再開"],
  skydiveUi7: ["重试失败", "Retry failed items", "失敗した項目を再試行"],
  skydiveUi8: ["扫新", "Scan for new items", "新着を検索"],
  skydiveUi9: ["删除", "Delete", "削除"],
  skydiveUi10: ["本任务后续下载使用", "Account for future downloads in this task", "このタスクの今後のダウンロードに使用"],
  skydiveUi11: ["本任务后续下载账号", "Account for future downloads in this task", "このタスクの今後のダウンロード用アカウント"],
  skydiveUi12: ["进行中的条目不受影响", "Active items are unaffected", "進行中の項目には影響しません"],
  skydiveUi13: ["编辑任务", "Edit task", "タスクを編集"],
  skydiveUi14: ["目录", "Folder", "フォルダー"],
  skydiveUi15: ["继续下载", "Resume downloads", "ダウンロードを再開"],
  skydiveUi16: ["恢复跳过", "Restore skipped items", "スキップした項目を復元"],
  skydiveUi17: ["删除任务", "Delete task", "タスクを削除"],
  skydiveUi18: ["新建下载", "New download", "新規ダウンロード"],
  skydiveUi19: ["基础设置 + 搜索引擎级高级筛选", "Basic settings and advanced search filters", "基本設定と高度な検索フィルター"],
  skydiveUi20: ["搜索", "Search", "検索"],
  skydiveUi21: ["选择视频", "Select videos", "動画を選択"],
  skydiveUi22: ["向导步骤", "Setup steps", "ウィザードの手順"],
  skydiveUi23: ["@durov 或 https://t.me/durov", "@durov or https://t.me/durov", "@durov または https://t.me/durov"],
  skydiveUi24: ["如 4K,预告片,-广告", "e.g. 4K,trailer,-ad", "例：4K,予告編,-広告"],
  skydiveUi25: ["最小", "Minimum", "最小"],
  skydiveUi26: ["最大", "Maximum", "最大"],
  skydiveUi27: ["发布日期起点", "Publication date from", "投稿日（開始）"],
  skydiveUi28: ["发布日期终点", "Publication date to", "投稿日（終了）"],
  skydiveUi29: ["最短", "Shortest", "最短"],
  skydiveUi30: ["最长", "Longest", "最長"],
  skydiveUi31: ["视频时长下限（秒）", "Minimum duration (seconds)", "最短再生時間（秒）"],
  skydiveUi32: ["视频时长上限（秒）", "Maximum duration (seconds)", "最長再生時間（秒）"],
  skydiveUi33: ["深度扫描（可突破 5000 条）", "Deep scan (can exceed 5,000 items)", "詳細スキャン（5,000件以上も検索）"],
  skydiveUi34: ["全部词", "All words", "すべての単語"],
  skydiveUi35: ["同时包含所有词", "Contains all words", "すべての単語を含む"],
  skydiveUi36: ["精确短语", "Exact phrase", "完全一致フレーズ"],
  skydiveUi37: ["完整短语连续出现", "Contains the exact phrase", "指定のフレーズと完全一致"],
  skydiveUi38: ["任一词", "Any word", "いずれかの単語"],
  skydiveUi39: ["包含任一词", "Contains any word", "いずれかの単語を含む"],
  skydiveUi40: ["模糊", "Fuzzy", "あいまい"],
  skydiveUi41: ["容错/近似匹配", "Approximate match", "近似一致"],
  skydiveUi42: ["正则", "Regex", "正規表現"],
  skydiveUi43: ["正则表达式", "Regular expression", "正規表現"],
  skydiveUi44: ["匹配模式", "Match mode", "一致方法"],
  skydiveUi45: ["频道消息", "Channel messages", "チャンネル投稿"],
  skydiveUi46: ["评论区", "Comments", "コメント"],
  skydiveUi47: ["频道+评论", "Channel + comments", "チャンネル＋コメント"],
  skydiveUi48: ["搜索范围", "Search scope", "検索範囲"],
  skydiveUi49: ["最新优先", "Newest first", "新しい順"],
  skydiveUi50: ["最大优先", "Largest first", "サイズの大きい順"],
  skydiveUi51: ["排序方式", "Sort by", "並び順"],
  skydiveUi52: ["高级筛选", "Advanced filters", "高度なフィルター"],
  skydiveUi53: ["关键词（逗号分隔，词首 - 排除；模糊/正则模式下直接写完整表达式）", "Keywords (comma-separated, prefix - to exclude; enter a full expression for fuzzy or regex)", "キーワード（カンマ区切り、先頭の - で除外。あいまい・正規表現は式を入力）"],
  skydiveUi54: ["体积区间 (MB，可只填一个)", "Size range (MB, one end optional)", "容量範囲（MB、片方のみ可）"],
  skydiveUi55: ["发布日期区间", "Publication date range", "投稿日範囲"],
  skydiveUi56: ["开始搜索", "Start search", "検索開始"],
  skydiveUi57: ["新建下载条件", "New download filters", "新規ダウンロードの条件"],
  skydiveUi58: ["频道用户名或链接", "Channel username or link", "チャンネル名またはリンク"],
  skydiveUi59: ["结果数量上限", "Maximum results", "最大件数"],
  skydiveUi60: ["同时下载几路（1-8）", "Concurrent downloads (1–8)", "同時ダウンロード数（1〜8）"],
  skydiveUi61: ["停止搜索", "Stop search", "検索を中止"],
  skydiveUi62: ["搜索进度", "Search progress", "検索の進捗"],
  skydiveUi63: ["在结果中筛选名称/消息原文…", "Filter results by name or message…", "結果を名前・本文で絞り込み…"],
  skydiveUi64: ["全选", "Select all", "すべて選択"],
  skydiveUi65: ["清空", "Clear", "クリア"],
  skydiveUi66: ["搜索结果", "Search results", "検索結果"],
  skydiveUi67: ["上一步", "Back", "戻る"],
  skydiveUi68: ["在结果中筛选", "Filter results", "結果を絞り込み"],
  skydiveUi69: ["未登录 · 点此登录", "Not signed in · Click to sign in", "未ログイン · クリックしてログイン"],
  skydiveUi70: ["未登录 · 点此重试", "Not signed in · Click to retry", "未ログイン · クリックして再試行"],
  skydiveUi71: ["正在连接 Telegram…", "Connecting to Telegram…", "Telegram に接続中…"],
  skydiveUi72: ["未登录", "Not signed in", "未ログイン"],
  skydiveUi73: ["主号", "Primary", "メイン"],
  skydiveUi74: ["小号", "Secondary", "サブ"],
  skydiveUi75: ["重试连接", "Retry connection", "接続を再試行"],
  skydiveUi76: ["连接失败", "Connection failed", "接続に失敗しました"],
  skydiveUi77: ["不跟随 DFS（固定安全策略）", "Do not follow DFS referrals (fixed policy)", "DFS 参照をたどらない（固定ポリシー）"],
  skydiveUi78: ["新建下载暂不可用", "New download is unavailable", "新規ダウンロードを利用できません"],
  skydiveUi79: ["视图初始化失败，可刷新页面重试。", "Could not open this view. Refresh to retry.", "画面を開けませんでした。再読み込みして再試行してください。"],

  app: ["TG 视频下载器", "TG Video Downloader", "TG 動画ダウンローダー"],
  brand: ["视频下载器", "Video Downloader", "動画ダウンローダー"],
  phoneMenu: ["菜单", "Menu", "メニュー"],
  phoneTasks: ["任务库", "Tasks", "タスク"],
  phoneActive: ["下载中", "Active", "実行中"],
  active: ["下载中", "Downloads", "ダウンロード中"],
  tasks: ["任务库", "Task library", "タスク一覧"],
  newTaskShort: ["新建任务", "New task", "新規作成"],
  new: ["新建下载", "New download", "新規ダウンロード"],
  settings: ["设置", "Settings", "設定"],
  login: ["登录", "Sign in", "ログイン"],
  editor: ["编辑任务", "Edit task", "タスクを編集"],
  account: ["账号与登录", "Account and sign-in", "アカウントとログイン"],
  telegramAccount: ["Telegram 账号", "Telegram account", "Telegram アカウント"],
  navAccountOnline: ["在线", "Online", "オンライン"],
  navAccountStandby: ["待连接", "Standby", "接続待ち"],
  navAccountCount: ["已登录 · {0} 个账号", "Signed in · {0} accounts", "ログイン済み · {0} アカウント"],
  signedOut: ["未登录", "Not signed in", "未ログイン"],
  // Three separate sign-out scopes: Telegram account, browser session, and
  // the native client window. Never reuse one label for all three.
  logout: ["退出 Telegram", "Sign out of Telegram", "Telegram からサインアウト"],
  logoutAction: ["退出 Telegram", "Sign out", "サインアウト"],
  deviceLogout: ["退出本设备登录", "Sign out on this device", "この端末からログアウト"],
  deviceLogoutNote: ["只退出本设备的管理员登录，服务端 Telegram 账号和下载任务不受影响。", "Only the administrator session on this device ends. Telegram and downloads are unaffected.", "この端末の管理者セッションのみ終了します。Telegram とダウンロードはそのままです。"],
  browserLogout: ["退出此浏览器", "Sign out of browser", "ブラウザーからサインアウト"],
  disconnectAlt: ["断开小号", "Disconnect", "切断"],
  clientExit: ["关闭客户端窗口", "Close the app window", "アプリのウィンドウを閉じる"],
  desktopLogoutScopeNote: [
    "关闭窗口只会退出客户端；断开 Telegram 请使用账号行按钮。断开会清除本地登录授权，重新登录需手机号与验证码；下载中无法断开。",
    "Closing the window only exits the app. Use the account row to disconnect Telegram. Disconnecting clears the local sign-in authorization; signing in again requires a phone number and code. Disconnect is unavailable while downloading.",
    "ウィンドウを閉じるとアプリが終了するだけです。Telegram の切断はアカウント行のボタンを使用します。切断するとローカルのログイン認証が削除され、再ログインには電話番号と認証コードが必要です。ダウンロード中は切断できません。",
  ],
  headlessLogoutScopeNote: [
    "浏览器会话在 Web 服务中单独注销；断开 Telegram 请使用账号行按钮。断开会清除本地登录授权，重新登录需手机号与验证码；下载中无法断开。",
    "Sign out the browser session separately under Web service. Use the account row to disconnect Telegram. Disconnecting clears the local sign-in authorization; signing in again requires a phone number and code. Disconnect is unavailable while downloading.",
    "ブラウザーセッションは Web サービスで別途サインアウトします。Telegram の切断はアカウント行のボタンを使用します。切断するとローカルのログイン認証が削除され、再ログインには電話番号と認証コードが必要です。ダウンロード中は切断できません。",
  ],
  logoutMainTitle: [
    "退出 Telegram 主号？", "Sign out of the main Telegram account?",
    "メインの Telegram アカウントからサインアウトしますか？",
  ],
  logoutMainBody: [
    "登录中的小号将自动成为主号；本地任务与已下载文件不受影响。",
    "A signed-in secondary account will become the main account. Local tasks and downloaded files are unaffected.",
    "サインイン中の追加アカウントが自動的にメインになります。ローカルのタスクとダウンロード済みファイルには影響しません。",
  ],
  promoteConfirm: ["退出并提升小号", "Sign out and promote", "サインアウトして昇格"],
  logoutTitle: ["退出 Telegram 账号？", "Sign out of Telegram?", "Telegram アカウントからサインアウトしますか？"],
  logoutBodyLine1: [
    "本地登录信息将被删除，重新登录需输入手机号与验证码。",
    "The local sign-in will be removed. Signing in again requires a phone number and code.",
    "ローカルのログイン情報は削除されます。再ログインには電話番号と認証コードが必要です。",
  ],
  logoutBodyLine2: [
    "任务清单与已下载视频不受影响。",
    "Tasks and downloaded videos are unaffected.",
    "タスクとダウンロード済み動画には影響しません。",
  ],
  logoutConfirm: ["退出 Telegram", "Sign out", "サインアウト"],
  removeAltTitle: [
    "断开小号？", "Disconnect secondary account?", "追加アカウントを切断しますか？",
  ],
  removeAltBody: [
    "仅移除本地登录授权，不影响已下载任务。",
    "Only the local sign-in authorization is removed; downloaded tasks are unaffected.",
    "ローカルのログイン認証のみを削除します。ダウンロード済みのタスクには影響しません。",
  ],
  removeAltConfirm: ["断开", "Disconnect", "切断"],
  labelSeparator: ["：", ": ", "："],
  recent: ["最近任务", "Recent tasks", "最近のタスク"],
  recentLoading: ["正在读取任务…", "Loading recent tasks…", "最近のタスクを読み込み中…"],
  recentEmpty: ["还没有下载任务", "No download tasks yet", "ダウンロードタスクはまだありません"],
  recentError: ["暂时无法读取最近任务", "Could not load recent tasks", "最近のタスクを読み込めませんでした"],
  recentUnnamed: ["未命名任务", "Untitled task", "名前のないタスク"],
  recentDownloading: ["下载中", "Downloading", "ダウンロード中"],
  recentFailed: ["有失败项", "Some items failed", "失敗した項目あり"],
  recentNoItems: ["暂无条目", "No items yet", "項目はまだありません"],
  recentComplete: ["已完成", "Complete", "完了"],
  recentSkipped: ["含跳过项", "Some items skipped", "スキップした項目あり"],
  recentPending: ["待下载", "Waiting to download", "ダウンロード待ち"],
  toastClose: ["关闭", "Close", "閉じる"],
  toastDetails: ["详情", "Details", "詳細"],
  toastCollapse: ["收起", "Hide details", "詳細を閉じる"],
  taskListError: ["任务列表加载失败", "Could not load the task list", "タスク一覧を読み込めませんでした"],
  taskListInvalid: ["返回数据异常", "The application returned an invalid task list.", "アプリから返されたタスク一覧の形式が正しくありません。"],
  taskListRetryHint: ["请检查应用后重试；上方错误提示可展开查看详情。", "Check the application and try again. Expand the error notification for details.", "アプリを確認して再試行してください。エラー通知から詳細を確認できます。"],
  taskListRetry: ["重试", "Retry", "再試行"],
  openNav: ["打开导航菜单", "Open navigation menu", "ナビゲーションメニューを開く"],
  expandNav: ["展开导航", "Expand navigation", "ナビゲーションを展開"],
  collapseNav: ["收起导航", "Collapse navigation", "ナビゲーションを折りたたむ"],
  closeNav: ["关闭导航", "Close navigation", "ナビゲーションを閉じる"],
  mainNav: ["主导航", "Main navigation", "メインナビゲーション"],
  downloadNav: ["下载导航", "Download navigation", "ダウンロードのナビゲーション"],
  shortNav: ["快捷操作", "Quick actions", "クイック操作"],
  bottomNav: ["底部导航", "Bottom navigation", "下部ナビゲーション"],
  settingsStorage: ["存储", "Storage", "ストレージ"],
  activeSelect: ["选择", "Select", "選択"],
  activeExit: ["退出选择", "Done", "選択終了"],
  activeAll: ["全选", "Select all", "すべて選択"],
  activeNone: ["取消全选", "Deselect all", "選択解除"],
  activeGroup: ["选择整组", "Select group", "グループを選択"],
  settingsAddSmb: ["添加 SMB", "Add SMB", "SMB を追加"],
  settingsSmbHost: ["服务器 IP 或域名", "Server IP or hostname", "サーバーの IP またはホスト名"],
  settingsSmbPath: ["共享名／路径", "Share name / path", "共有名・パス"],
  settingsSmbConnect: ["连接 SMB", "Connect SMB", "SMB に接続"],
  settingsSmbDirectNote: [
    "可粘贴完整共享地址。默认使用 SMB3 / 445，用户名和密码只在受信的本机窗口中输入。",
    "Paste a full share address. Uses SMB3 on port 445 by default. Enter your username and password only in the trusted desktop prompt.",
    "共有アドレスをそのまま貼り付けできます。既定では SMB3 / 445 を使用し、ユーザー名とパスワードは信頼されたデスクトップ画面でのみ入力します。",
  ],
  settingsSmbPolicy: [
    "连接成功后，可在下载时选择此共享。",
    "Once connected, choose this share when downloading.",
    "接続後は、ダウンロード時にこの共有先を選択できます。",
  ],
  settingsSmbAdvanced: ["管理已保存连接", "Manage saved connections", "保存済みの接続を管理"],
  settingsSubtitle: ["外观、下载目录与数据", "Appearance, download folder, and data", "外観、保存先、データ"],
  newCustomSave: ["自定义保存", "Custom save", "保存先を指定"],
  newSaveTitle: ["本批保存目标", "Destination for this batch", "今回の保存先"],
  newSaveLocal: ["本机目录", "Local folder", "ローカルフォルダー"],
  newSaveSmb: ["已验证 SMB", "Verified SMB", "検証済み SMB"],
  newSaveLocalLabel: ["本机目录", "Local folder", "ローカルフォルダー"],
  newSaveBrowse: ["选择目录", "Choose folder", "フォルダーを選択"],
  newSaveLocalHelp: [
    "只作用于本批；TVD 仍会按原规则创建任务子目录。",
    "Applies to this batch only. TVD still creates its normal task subfolder.",
    "今回のバッチのみに適用されます。通常どおりタスク用サブフォルダーを作成します。",
  ],
  newSaveStartAction: ["下载", "Download", "ダウンロード"],
  newSavePreviousStep: ["上一步", "Back", "戻る"],
  newSaveUseLocal: ["保存到本机", "Save locally", "ローカルに保存"],
  newSaveProfile: ["连接", "Connection", "接続"],
  newSaveSubdir: ["共享内的相对目录（可选）", "Folder within the share (optional)", "共有内の相対フォルダー（任意）"],
  newSaveSubdirPlaceholder: [
    "留空表示连接根目录",
    "Leave blank for the connection root",
    "空欄なら接続のルートを使用",
  ],
  newSaveSmbHelp: [
    "只显示已验证连接；子目录必须在该连接的授权范围内。",
    "Only verified connections appear. The folder must remain inside the authorized share.",
    "検証済み接続のみ表示します。フォルダーは許可された共有内である必要があります。",
  ],
  newSaveUseSmb: ["保存到 SMB", "Save to SMB", "SMB に保存"],
  newSaveNoProfiles: [
    "没有可用的已验证 SMB 连接。请先在设置中完成验证。",
    "No verified SMB connection is available. Verify one in Settings first.",
    "利用できる検証済み SMB 接続がありません。先に設定で検証してください。",
  ],
  newSaveSelectFirst: ["请先选择要下载的视频。", "Select videos to download first.", "先にダウンロードする動画を選択してください。"],
  newSaveUseTaskRoot: ["追加扫描沿用原任务的保存位置。", "Additional scans use the original task destination.", "追加スキャンは元のタスクの保存先を使用します。"],
  newSaveLoadFailed: [
    "无法读取已保存的 SMB 连接。",
    "Could not load saved SMB connections.",
    "保存済み SMB 接続を読み込めませんでした。",
  ],
  newSaveInvalidLocal: [
    "请输入绝对的本机目录，不要填写网络共享地址。",
    "Enter an absolute local folder, not a network share.",
    "ローカルの絶対パスを入力してください。ネットワーク共有は使用できません。",
  ],
  newSaveInvalidSubdir: [
    "共享内目录必须是相对路径，且不能包含 ..、盘符或保留字符。",
    "The share folder must be relative and cannot contain .., a drive letter or reserved characters.",
    "共有内フォルダーは相対パスで指定し、..、ドライブ文字、予約文字は使用できません。",
  ],
  newFolderCurrent: ["当前目录", "Current folder", "現在のフォルダー"],
  newSmbFolderCreate: ["＋ 新建文件夹", "+ New folder", "＋ 新しいフォルダー"],
  newSmbFolderName: ["文件夹名称", "Folder name", "フォルダー名"],
  newSmbFolderConfirm: ["创建文件夹", "Create folder", "フォルダーを作成"],
  newSmbFolderCreating: ["正在创建文件夹…", "Creating folder…", "フォルダーを作成中…"],
  newSmbFolderConnection: ["无法连接此 SMB 共享，请检查网络及连接。", "Could not connect to this SMB share. Check the connection.", "SMB 共有に接続できません。接続を確認してください。"],
  newSmbFolderAuth: ["无法验证 SMB 连接，请在设置中重新确认。", "Could not authenticate the SMB connection. Check it in Settings.", "SMB 接続を認証できません。設定を確認してください。"],
  newSmbFolderPermission: ["当前账号没有此目录的访问权限。", "The current account does not have access to this folder.", "このアカウントにはフォルダーへのアクセス権がありません。"],
  newSmbFolderReferral: ["此目录指向其他共享，无法在当前连接中访问。", "This folder points to another share and cannot be accessed through this connection.", "別の共有を指すフォルダーは、この接続からアクセスできません。"],
  newSmbFolderExists: ["该名称已存在，请刷新目录后选择已有文件夹。", "That name already exists. Refresh the folder list.", "同じ名前が存在します。一覧を再読み込みしてください。"],
  newSmbFolderTimeout: ["目录读取超时，请重新打开连接根目录。", "Folder request timed out. Reopen the connection root.", "読み込みがタイムアウトしました。接続のルートを開き直してください。"],
  newSmbFolderUnconfirmed: ["无法确认创建结果，请刷新目录后再操作。", "Could not confirm creation. Refresh the folder before trying again.", "作成結果を確認できません。一覧を再読み込みしてください。"],
  newCustomFolderCreate: ["新建目录", "Create folder", "フォルダーを作成"],
  newCustomFolderName: ["文件夹名称", "Folder name", "フォルダー名"],
  newCustomFolderNamePlaceholder: ["输入目录名称", "Enter a folder name", "フォルダー名を入力"],
  newCustomFolderNameHelp: ["默认频道名称，可修改。取消勾选则直接保存到所选目录。", "Defaults to the channel name. Uncheck to save directly to the selected folder.", "既定はチャンネル名です。チェックを外すと選択したフォルダーに直接保存します。"],
  newCustomFolderInvalid: ["请输入有效的文件夹名称（不能包含路径分隔符）。", "Enter a valid folder name without path separators.", "パス区切り文字を含まない有効なフォルダー名を入力してください。"],
  newSmbFolderAllowed: ["浏览此 SMB 连接中的文件夹。", "Browse folders in this SMB connection.", "この SMB 接続内のフォルダーを参照します。"],
  newSmbFolderRoot: ["连接根目录", "Connection root", "接続のルート"],
  newSmbFolderNotSelectable: ["此目录不能作为保存位置，请选择其他目录。", "Choose a different folder for saving.", "このフォルダーには保存できません。別のフォルダーを選んでください。"],
  newSmbFolderSelectable: ["可以选择当前目录。下载时会再次检查。", "This folder can be selected. It will be checked again when downloading.", "現在のフォルダーを選択できます。ダウンロード時に再確認します。"],
  newSmbFolderTruncated: ["目录较多，仅显示部分文件夹。", "Many entries; only some folders are shown.", "項目が多いため、一部のフォルダーのみ表示しています。"],
  newFolderAllowed: ["仅显示服务器允许目录内的文件夹。", "Only folders inside allowed server directories are shown.", "サーバーの許可ディレクトリ内のフォルダーのみを表示します。"],
  newFolderUp: ["上一级", "Up one level", "上の階層"],
  newFolderCancel: ["取消", "Cancel", "キャンセル"],
  newFolderChoose: ["选择此目录", "Choose this folder", "このフォルダーを選択"],
  newFolderLoading: ["正在读取目录…", "Loading folders…", "フォルダーを読み込み中…"],
  newFolderReadFailed: ["无法读取此目录，请选择其他目录。", "Unable to read this folder. Choose another folder.", "このフォルダーを読み込めません。別のフォルダーを選択してください。"],
  newFolderEmpty: ["此目录下没有子文件夹", "No subfolders", "サブフォルダーはありません"],
  newFolderWritable: ["当前目录可写，可以选择。", "This folder is writable and can be selected.", "このフォルダーは書き込み可能です。選択できます。"],
  newFolderReadonly: ["当前目录不可写，请选择其他目录。", "This folder is not writable. Choose another folder.", "書き込みできません。別のフォルダーを選択してください。"],
  newSavePickerFailed: [
    "无法打开目录选择器。",
    "Could not open the folder picker.",
    "フォルダー選択を開けませんでした。",
  ],
  newSaveInvalidDestination: [
    "所选保存目标已失效，请重新选择。",
    "The selected destination is no longer valid. Choose it again.",
    "選択した保存先は利用できません。もう一度選択してください。",
  ],
  newSaveScanUnavailable: [
    "扫新批次沿用来源任务的存储目标，不能更改保存位置。",
    "Scan-new batches keep the source task destination and cannot change it.",
    "新着スキャンのバッチは元タスクの保存先を引き継ぎ、変更できません。",
  ],
  newSaveBatchChanged: [
    "所选视频批次已变化，请重新选择保存目标。",
    "The selected video batch changed. Choose the destination again.",
    "選択した動画のバッチが変更されました。保存先を選び直してください。",
  ],
  newStartCreating: ["正在创建任务…", "Creating task…", "タスクを作成中…"],
  newStartValidating: ["正在确认保存位置并创建任务…", "Checking destination and creating task…", "保存先を確認してタスクを作成中…"],
  newStartCreated: ["任务已创建", "Task created", "タスクを作成しました"],
  newStartUnconfirmed: ["未确认任务创建结果，请先检查下载中页面，再决定是否重试。", "Task creation was not confirmed. Check Downloads before retrying.", "タスク作成を確認できません。再試行前にダウンロード画面を確認してください。"],
  newSaveStartFailed: [
    "无法创建下载任务，未回退到本机目录。",
    "Could not create the download task. Nothing was redirected to local storage.",
    "ダウンロードタスクを作成できませんでした。ローカル保存先への切り替えは行いません。",
  ],
  language: ["界面语言", "Interface language", "表示言語"],
  system: ["跟随系统", "Use system language", "システムの言語を使用"],
  languageNote: ["仅更改此浏览器或客户端的界面，不修改服务器设置。", "Changes the interface in this browser or app only. Server settings are unchanged.", "このブラウザーまたはアプリの表示言語のみ変更します。サーバー設定は変わりません。"],
  languageApply: ["刷新页面以全部应用", "Reload the page to apply everywhere", "ページを再読み込みしてすべてに適用"],
  languageApplyNote: ["导航已更新。其它页面可能仍显示旧语言，刷新后会全部更新。刷新前请先保存未提交的编辑。", "Navigation was updated. Reload to update any open pages still showing the previous language. Save any unsaved edits before reloading.", "ナビゲーションの言語を更新しました。以前の言語が残っているページには再読み込み後に反映されます。未保存の編集は先に保存してください。"],
  stAccountCard: ["账号", "Accounts", "アカウント"],
  stAccountRegion: ["账号凭据", "Account credentials", "アカウント認証情報"],
  stAddAlt: ["＋ 添加小号", "＋ Add secondary account", "＋ サブアカウントを追加"],
  stAppearanceCard: ["界面外观", "Appearance", "外観"],
  stTaskPortCard: ["任务导入 / 导出", "Import / export tasks", "タスクのインポート / エクスポート"],
  stRootCard: ["下载根目录", "Download root folder", "ダウンロード先ルートフォルダー"],
  stWebCard: ["Web 服务", "Web service", "Web サービス"],
  stAppearanceDark: ["静态暗", "Static dark", "ダーク（静的）"],
  stAppearanceLight: ["静态亮", "Static light", "ライト（静的）"],
  stAppearanceBing: ["每日壁纸", "Daily wallpaper", "毎日の壁紙"],
  stAppearanceLiquid: ["液态玻璃", "Liquid glass", "リキッドガラス"],
  stStageMobile: ["手机", "Phone", "スマートフォン"],
  stStageTablet: ["平板", "Tablet", "タブレット"],
  stStageDesktop: ["桌面", "Desktop", "デスクトップ"],
  stStageReduce: ["减少舞台效果", "Reduce stage effects", "ステージ効果を減らす"],
  stStageScope: ["舞台效果适用布局", "Stage effects layout", "ステージ効果の適用レイアウト"],
  stStageNote: ["各布局独立设置。开启后隐藏连线与弦，进度照常显示。", "Set each layout independently. Hide connecting lines and strings without changing progress display.", "レイアウトごとに設定します。有効にすると接続線が非表示になり、進捗はそのまま表示されます。"],
  stAppearanceNoteLocal: ["静态暗（默认）：经典深色玻璃；静态亮：浅色玻璃；每日壁纸：Bing 每日一图，每天 00:00 自动更新；液态玻璃：实时采样窗口正后方的真实画面（仅 Windows），更耗性能。", "Static dark (default): dark glass; static light: light glass; daily wallpaper: Bing image updated at 00:00; liquid glass: live window backdrop (Windows only), with higher performance cost.", "静的ダーク（既定）：暗いガラス、静的ライト：明るいガラス、毎日の壁紙：Bing の画像を毎日0時に更新、リキッドガラス：背後の画面をリアルタイムに取得（Windows のみ、負荷が高くなります）。"],
  stAppearanceNoteHeadless: ["静态暗（默认）：经典深色玻璃；静态亮：浅色玻璃；每日壁纸：Bing 每日一图，每天 00:00 自动更新。", "Static dark (default): dark glass; static light: light glass; daily wallpaper: Bing image updated at 00:00.", "静的ダーク（既定）：暗いガラス、静的ライト：明るいガラス、毎日の壁紙：Bing の画像を毎日0時に更新。"],
  stTaskPortNote: ["导出的任务包只含条目元数据（名称/大小/日期/状态），不含任何视频文件；导入时会按本机下载根目录重新落位，条目一律回到待下载状态。", "Task exports contain item metadata only (name, size, date, status), not video files. Imports use the local download root and reset items to pending.", "エクスポートには項目のメタデータ（名前、サイズ、日付、状態）のみが含まれ、動画ファイルは含まれません。インポート時はローカルのダウンロード先に再配置し、すべて未ダウンロードに戻します。"],
  stBrowse: ["浏览", "Browse", "参照"],
  stOpen: ["打开", "Open", "開く"],
  stCopy: ["复制", "Copy", "コピー"],
  stSave: ["保存", "Save", "保存"],
  stRootNote: ["账号会话、任务清单与下载内容都保存在程序平级的「TG视频下载器数据」目录，不会上传。", "Account sessions, task lists and downloads are stored locally in the TVD data directory alongside the program; they are not uploaded.", "アカウントセッション、タスク一覧、ダウンロードはプログラムと同階層の TVD データフォルダーにローカル保存され、アップロードされません。"],
  stWebNote: ["只结束浏览器管理员会话；Telegram 登录与下载任务保持不变。", "Only ends the browser administrator session. Telegram sign-in and downloads are unchanged.", "ブラウザーの管理者セッションのみ終了します。Telegram のログインとダウンロードは変更されません。"],
});

const COLUMN = Object.freeze({ "zh-CN": 0, en: 1, ja: 2 });
let sessionPreference = null;
const subscribers = new Set();
const autonyms = Object.freeze({ "zh-CN": "简体中文", en: "English", ja: "日本語" });

export function languagePreference(storage) {
  if (sessionPreference !== null) return sessionPreference;
  try {
    const saved = (storage ?? globalThis.localStorage)?.getItem(LANGUAGE_KEY);
    return LANGUAGE_OPTIONS.includes(saved) ? saved : "system";
  } catch (_) {
    return "system";
  }
}

export function resolveLanguage(preference, languages = []) {
  if (Object.hasOwn(COLUMN, preference)) return preference;
  for (const language of languages) {
    const base = String(language).toLowerCase().split(/[-_]/, 1)[0];
    if (base === "zh") return "zh-CN";
    if (base === "en" || base === "ja") return base;
  }
  return "zh-CN";
}

export function activeLanguage() {
  const navigator = globalThis.window?.navigator;
  return resolveLanguage(languagePreference(), navigator?.languages ?? [navigator?.language]);
}

// Translate application-owned text only; keep user values in the surrounding expression.
export function tr(zh, en, ja, language = activeLanguage()) {
  return language === "en" ? en : language === "ja" ? ja : zh;
}

export function t(key, language = activeLanguage()) {
  if (globalThis.navigator?.userAgent?.includes(" TVDPhone/3.2")) {
    if (key === "browserLogout" || key === "qaUi2_17") key = "deviceLogout";
    if (key === "stWebNote") key = "deviceLogoutNote";
  }
  if (!Object.hasOwn(STRINGS, key)) throw new Error("Unknown locale key: " + key);
  return STRINGS[key][COLUMN[language] ?? 0];
}

export function setLanguage(preference, storage) {
  if (!LANGUAGE_OPTIONS.includes(preference)) return false;
  sessionPreference = preference;
  try {
    (storage ?? globalThis.localStorage)?.setItem(LANGUAGE_KEY, preference);
  } catch (_) {
    // A blocked storage policy must not prevent switching the current page.
  }
  for (const subscriber of subscribers) subscriber();
  return true;
}

export function subscribeLanguage(callback) {
  subscribers.add(callback);
  return () => subscribers.delete(callback);
}

export function applyTranslations(root, language = activeLanguage()) {
  for (const [dataAttr, attribute] of [
    ["data-i18n", null], ["data-i18n-aria", "aria-label"], ["data-i18n-title", "title"], ["data-i18n-placeholder", "placeholder"],
  ]) {
    for (const node of root.querySelectorAll("[" + dataAttr + "]")) {
      const translated = t(node.getAttribute(dataAttr), language);
      if (attribute) node.setAttribute(attribute, translated);
      else node.textContent = translated;
    }
  }
}

export function languageOptions(language = activeLanguage()) {
  return LANGUAGE_OPTIONS.map(value => ({
    value,
    label: value === "system" ? t("system", language) : autonyms[value],
  }));
}
