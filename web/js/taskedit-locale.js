// Classic script runs before editor startup; UI only, never task content.
(function(root) {
  "use strict";
  const words = {
  "请刷新后重试": ["Refresh and try again", "再読み込みしてからもう一度お試しください"],
  "更多操作": ["More actions", "その他の操作"],
  "任务编辑": [
    "Edit task",
    "タスク編集"
  ],
  "保存目录": [
    "Save directory",
    "保存先"
  ],
  "浏览": [
    "Browse",
    "参照"
  ],
  "复制": [
    "Copy",
    "コピー"
  ],
  "打开": [
    "Open",
    "開く"
  ],
  "并发 (1-8)": [
    "Concurrency (1–8)",
    "同時実行数 (1–8)"
  ],
  "重试次数 (0-8)": [
    "Retries (0–8)",
    "再試行回数 (0–8)"
  ],
  "默认": [
    "Default",
    "既定"
  ],
  "下载后生成补帧副本（保留原件）": ["Create a separate interpolated copy after download", "ダウンロード後に補間したコピーを作成（元の動画を保持）"],
  "重试未完成副本": ["Retry incomplete copies", "未完了のコピーを再試行"],
  "正在取消补帧": ["Cancelling interpolation", "補間をキャンセル中"],
  "取消补帧": ["Cancel interpolation", "補間をキャンセル"],
  "补帧副本已生成": ["Interpolated copies created", "補間コピーを作成しました"],
  "已取消补帧": ["Interpolation cancelled", "補間をキャンセルしました"],
  "补帧未完成": ["Interpolation incomplete", "補間が完了しませんでした"],
  "无法读取补帧状态": ["Cannot read interpolation status", "補間の状態を取得できません"],
  "已有同名文件，未覆盖。请另存副本或更改文件名后重试": ["File already exists. Save a copy elsewhere or rename it before retrying.", "同名ファイルは上書きしません。別名で保存するか、改名後に再試行してください。"],
  "任务正在运行，请稍后重试": ["Task is busy. Try again later.", "タスクの実行中です。後で再試行してください。"],
  "没有需要重试的补帧副本": ["No copies to retry", "再試行するコピーはありません"],
  "原保存目录不可用": ["Original folder unavailable", "元の保存先を利用できません"],
  "无法生成补帧副本，请检查原文件和目录权限": ["Check the source file and folder permissions.", "元動画とフォルダーの権限を確認してください。"],
  "无法保存补帧状态，请检查磁盘空间和写入权限": ["Cannot save progress. Check space and write access.", "進捗を保存できません。空き容量と権限を確認してください。"],
  "无法保存补帧结果，请检查磁盘空间和写入权限": ["Cannot save results. Check space and write access.", "結果を保存できません。空き容量と権限を確認してください。"],
  "补帧副本（成功 / 未完成）": ["Interpolated copies (ready / incomplete)", "補間コピー（成功 / 未完了）"],
  "同时移动已下载文件": [
    "Also move downloaded files",
    "ダウンロード済みファイルも移動"
  ],
  "追加扫描": [
    "Scan for more",
    "追加スキャン"
  ],
  "保存设置": [
    "Save settings",
    "設定を保存"
  ],
  "筛选文件名 / TG 消息原文…": [
    "Filter by filename / Telegram message…",
    "ファイル名／Telegram メッセージを絞り込み…"
  ],
  "全部": [
    "All",
    "すべて"
  ],
  "仅记录": ["History", "履歴のみ"],
  "已完成": [
    "Completed",
    "完了"
  ],
  "未下载": [
    "Pending",
    "未ダウンロード"
  ],
  "失败": [
    "Failed",
    "失敗"
  ],
  "跳过": [
    "Skipped",
    "スキップ"
  ],
  "已存在": [
    "Exists",
    "既存"
  ],
  "条目排序": [
    "Item order",
    "項目の並び順"
  ],
  "排序": [
    "Sort",
    "並び替え"
  ],
  "排序字段": [
    "Sort field",
    "並び替えの項目"
  ],
  "排序方向": [
    "Sort direction",
    "並び替えの方向"
  ],
  "原顺序": [
    "Original order",
    "元の順序"
  ],
  "全选": [
    "Select all",
    "すべて選択"
  ],
  "清空": [
    "Clear selection",
    "選択解除"
  ],
  "智能重命名": [
    "Smart renaming",
    "スマート名前変更"
  ],
  "预览并批量修改文件名": [
    "Preview and batch rename files",
    "プレビューして一括で名前変更"
  ],
  "命名方式": [
    "Naming mode",
    "命名方法"
  ],
  "改名": [
    "Rename",
    "名前変更"
  ],
  "更多上下文": [
    "More context",
    "追加コンテキスト"
  ],
  "预览勾选": [
    "Preview selection",
    "プレビューの選択"
  ],
  "取消全选": [
    "Deselect all",
    "すべて選択解除"
  ],
  "命名操作": [
    "Naming actions",
    "命名操作"
  ],
  "还原命名": [
    "Restore names",
    "元の名前に戻す"
  ],
  "应用命名": [
    "Apply names",
    "名前を適用"
  ],
  "勾选后才能应用新名，未下载的文件会在下载完成后使用新名。": [
    "Select items to apply new names; pending files use the new name upon download.",
    "選択した項目に新しい名前を適用します。未ダウンロードのファイルはダウンロード完了後に適用されます。"
  ],
  "文件名": [
    "Filename",
    "ファイル名"
  ],
  "TG 消息原文": [
    "Telegram message",
    "Telegram メッセージ"
  ],
  "时长": [
    "Duration",
    "再生時間"
  ],
  "日期": [
    "Date",
    "日付"
  ],
  "大小": [
    "Size",
    "サイズ"
  ],
  "状态": [
    "Status",
    "状態"
  ],
  "操作": [
    "Actions",
    "操作"
  ],
  "已选 0": [
    "0 selected",
    "0 件選択"
  ],
  "重新排队": ["Requeue", "再取得"],
  "跳过下载": ["Skip", "スキップ"],
  "标记重新下载": [
    "Mark for redownload",
    "再ダウンロードに設定"
  ],
  "标记跳过": [
    "Mark skipped",
    "スキップに設定"
  ],
  "移除条目": [
    "Remove items",
    "項目を削除"
  ],
  "选择保存目录": [
    "Choose save directory",
    "保存先を選択"
  ],
  "关闭": [
    "Close",
    "閉じる"
  ],
  "仅显示服务器允许目录内的文件夹。": [
    "Only folders in allowed server directories are shown.",
    "サーバーで許可されたフォルダーのみ表示します。"
  ],
  "上一级": [
    "Parent folder",
    "上の階層"
  ],
  "当前目录": [
    "Current directory",
    "現在のフォルダー"
  ],
  "确认操作": ["Confirm action", "操作の確認"],
  "确定": ["Confirm", "確認"],
  "提示": ["Notice", "お知らせ"],
  "取消": [
    "Cancel",
    "キャンセル"
  ],
  "选择此目录": [
    "Use this directory",
    "このフォルダーを使用"
  ],
  "路径已复制": [
    "Path copied",
    "パスをコピーしました"
  ],
  "复制路径失败：": [
    "Could not copy path: ",
    "パスのコピーに失敗："
  ],
  "打开目录失败：": [
    "Could not open directory: ",
    "フォルダーを開けません："
  ],
  "目录不存在或无法打开": [
    "Directory does not exist or cannot be opened",
    "フォルダーが存在しないか開けません"
  ],
  "加载失败：": [
    "Could not load: ",
    "読み込みに失敗："
  ],
  "频道：": [
    "Channel: ",
    "チャンネル："
  ],
  "创建：": [
    "Created: ",
    "作成："
  ],
  "可输入服务器路径，或使用浏览按钮选择目录": [
    "Enter a server path or use Browse to choose a folder",
    "サーバーのパスを入力するか「参照」で選択してください"
  ],
  "输入或浏览本机目录": [
    "Enter or browse for a local folder",
    "ローカルフォルダーを入力または参照"
  ],
  "请选择可写的本机目录。": [
    "Choose a local folder you can write to.",
    "書き込み可能なローカルフォルダーを選択してください。"
  ],
  "输入或浏览服务器目录": [
    "Enter or browse the server directory",
    "サーバーのフォルダーを入力または選択"
  ],
  "引用：": [
    "Quoted: ",
    "引用："
  ],
  "（无消息文本，点击仍可展开）": [
    "(No message text; click to expand)",
    "（メッセージなし、クリックして展開）"
  ],
  "打开本地文件": [
    "Open local file",
    "ローカルファイルを開く"
  ],
  "文件": [
    "File",
    "ファイル"
  ],
  "恢复为未下载": [
    "Restore to pending",
    "未ダウンロードに戻す"
  ],
  "恢复": [
    "Restore",
    "戻す"
  ],
  "从清单移除": [
    "Remove from list",
    "一覧から削除"
  ],
  "移除": [
    "Remove",
    "削除"
  ],
  " · 失败原因：": [
    " · Failure reason: ",
    " · 失敗理由："
  ],
  "（该条目没有保存消息文本）": [
    "(No saved message text for this item)",
    "（保存されたメッセージはありません）"
  ],
  "引用文本": [
    "Quoted text",
    "引用テキスト"
  ],
  "标记失败：": [
    "Could not mark: ",
    "状態変更に失敗："
  ],
  "从任务清单移除该条目？不会删除本地视频文件。": [
    "Remove this item from the task list? The local video will not be deleted.",
    "この項目を一覧から削除しますか？ローカル動画は削除されません。"
  ],
  "移除失败：": [
    "Could not remove: ",
    "削除に失敗："
  ],
  "播放页被浏览器拦截，请允许本站弹出窗口后重试": [
    "Playback pop-up was blocked. Allow pop-ups for this site and try again.",
    "再生ウィンドウがブロックされました。このサイトのポップアップを許可してください。"
  ],
  "打开失败：": [
    "Could not open: ",
    "開けません："
  ],
  "批量标记失败：": [
    "Batch status change failed: ",
    "一括状態変更に失敗："
  ],
  "批量移除失败：": [
    "Batch removal failed: ",
    "一括削除に失敗："
  ],
  "待应用": [
    "To apply",
    "適用待ち"
  ],
  "已改名": [
    "Renamed",
    "名前変更済み"
  ],
  "已登记": [
    "Registered",
    "登録済み"
  ],
  "保留原名": [
    "Keep original name",
    "元の名前を維持"
  ],
  "是否重命名（取消勾选=使用并展示原文件名）": [
    "Rename (unchecked: keep original filename)",
    "名前変更（選択解除で元の名前を使用）"
  ],
  "新文件名": [
    "New filename",
    "新しいファイル名"
  ],
  "留空不改": [
    "Blank: unchanged",
    "空欄は変更なし"
  ],
  "没有可处理的条目": [
    "No items to process",
    "処理する項目がありません"
  ],
  "没有可应用的命名（勾选行并在「→」后填写新名）": [
    "No names to apply. Select rows and fill in new names after the arrow.",
    "適用する名前がありません。項目を選択し矢印の後に新しい名前を入力してください。"
  ],
  "改名中…": [
    "Renaming…",
    "名前変更中…"
  ],
  "任务清单保存失败，请检查写入权限和可用空间，并核对磁盘文件名后再重试。": [
    "Could not save the task. Check write access, available space and file names on disk before retrying.",
    "タスクを保存できません。書き込み権限、空き容量、ディスク上のファイル名を確認してから再試行してください。"
  ],
  "改名失败：": [
    "Rename failed: ",
    "名前変更に失敗："
  ],
  "操作未生效": [
    "Action not applied",
    "操作が反映されませんでした"
  ],
  "请先勾选要还原命名的条目": [
    "Select items to restore first.",
    "元に戻す項目を先に選択してください。"
  ],
  "还原中…": [
    "Restoring…",
    "復元中…"
  ],
  "还原命名失败：": [
    "Could not restore names: ",
    "名前の復元に失敗："
  ],
  "选择目录失败：": [
    "Could not choose directory: ",
    "フォルダーの選択に失敗："
  ],
  "请先确认目录可读取且可写": [
    "Confirm the directory is readable and writable first.",
    "先にフォルダーの読み書きを確認してください。"
  ],
  "目录读取失败，不能选择": [
    "Directory could not be read and cannot be selected.",
    "フォルダーを読み込めないため選択できません。"
  ],
  "无法显示此目录": [
    "Could not display this directory",
    "このフォルダーを表示できません"
  ],
  "此目录下没有子文件夹": [
    "No subfolders in this directory",
    "サブフォルダーがありません"
  ],
  "当前目录不可写，不能选择": [
    "Current directory is not writable and cannot be selected.",
    "現在のフォルダーは書き込めないため選択できません。"
  ],
  "当前目录可写，可以选择。": [
    "Current directory is writable and can be selected.",
    "現在のフォルダーは書き込み可能です。"
  ],
  "当前目录不可写，请选择其它目录。": [
    "Current directory is not writable. Choose another directory.",
    "現在のフォルダーは書き込めません。別のフォルダーを選択してください。"
  ],
  "正在确认目录": [
    "Checking directory",
    "フォルダーを確認中"
  ],
  "正在读取目录…": [
    "Reading directory…",
    "フォルダーを読み込み中…"
  ],
  "目录不存在": [
    "The folder does not exist.",
    "フォルダーが存在しません。"
  ],
  "目录不在允许范围内": [
    "Choose a folder within the allowed locations.",
    "許可された場所のフォルダーを選択してください。"
  ],
  "没有可用的起始目录": [
    "No starting folder is available.",
    "利用可能な開始フォルダーがありません。"
  ],
  "请检查目录权限和设备连接": [
    "Check folder permissions and the device connection.",
    "フォルダーの権限とデバイスの接続を確認してください。"
  ],
  "读取目录失败：": [
    "Could not read directory: ",
    "フォルダーの読み込みに失敗："
  ],
  "未知错误": [
    "Unknown error",
    "不明なエラー"
  ],
  "正在移动文件…": [
    "Moving files…",
    "ファイルを移動中…"
  ],
  "准备移动…": [
    "Preparing move…",
    "移動を準備中…"
  ],
  "可再次执行，已存在文件自动跳过": [
    "You can retry. Existing files are skipped automatically.",
    "再実行できます。既存ファイルは自動的にスキップされます。"
  ],
  "移动记录已失效，请检查任务目录和文件": [
    "Move status is no longer available. Check the task folder and files.",
    "移動状況を取得できなくなりました。タスクの保存先とファイルを確認してください。"
  ],
  "移动失败": [
    "Move failed",
    "移動に失敗"
  ],
  "保存中…": [
    "Saving…",
    "保存中…"
  ],
  "该操作需要 Telegram 登录，请在主窗口登录后重试": [
    "Telegram sign-in is required. Sign in from the main window and try again.",
    "Telegram へのログインが必要です。メインウィンドウでログインして再試行してください。"
  ],
  "保存失败：": [
    "Save failed: ",
    "保存に失敗："
  ],
  "已保存": [
    "Saved",
    "保存しました"
  ],
  "追加扫描失败：": [
    "Scan failed: ",
    "追加スキャンに失敗："
  ],
  "已开始后台追加扫描": [
    "Background scan started",
    "バックグラウンドで追加スキャンを開始しました"
  ],
  "显示 {0} / {1} 条": [
    "Showing {0} / {1} items",
    "{0} / {1} 件表示"
  ],
  "已选 {0}": [
    "{0} selected",
    "{0} 件選択"
  ],
  "从任务清单移除选中的 {0} 个条目？\n不会删除本地视频文件。": [
    "Remove the {0} selected items? \nLocal videos will not be deleted.",
    "選択した {0} 件を一覧から削除しますか？\nローカル動画は削除されません。"
  ],
  "已改名 {0} 条（文件已重命名，请刷新文件夹查看）；": [
    "Renamed {0} files. Refresh the folder to view them. ",
    "{0} 件の名前を変更しました。フォルダーを更新してください。"
  ],
  "已登记 {0} 条（未下载条目，下载完成即按此命名）": [
    "Registered {0} pending names to apply on download.",
    "未ダウンロードの {0} 件を登録しました。ダウンロード後に適用します。"
  ],
  "还原选中 {0} 条为原始命名？": [
    "Restore original names for {0} selected items?",
    "選択した {0} 件を元の名前に戻しますか？"
  ],
  "已还原 {0} 条": [
    "Restored {0} items",
    "{0} 件を復元しました"
  ],
  "，跳过 {0} 条（未改名）": [
    ", skipped {0} unchanged items",
    "、未変更の {0} 件をスキップしました"
  ]
};
  function resolveLanguage(){
    const selected = new URLSearchParams(location.search).get("lang");
    if (["zh-CN","en","ja"].includes(selected)) return selected;
    let stored = "system";
    try { stored = localStorage.getItem("tvd.ui-language") || "system"; } catch (_) {}
    if (["zh-CN","en","ja"].includes(stored)) return stored;
    for (const value of navigator.languages || [navigator.language]) {
      const base=String(value).toLowerCase().split(/[-_]/)[0];
      if (base==="zh") return "zh-CN";
      if (base==="en" || base==="ja") return base;
    }
    return "zh-CN";
  }
  const lang=resolveLanguage();
  function translate(key,...args){
    const value=Object.hasOwn(words,key) && lang!=="zh-CN" ? words[key][lang==="en"?0:1] : key;
    return value.replace(/\{(\d+)\}/g,(m,i)=>args[Number(i)]===undefined?m:String(args[Number(i)]));
  }
  root.edTr=translate;
  root.edEditorLanguage=lang;
  root.edEditorWords=Object.freeze(words);
  document.documentElement.lang=lang;
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  for(let node=walker.nextNode();node;node=walker.nextNode()){
    const original=node.nodeValue, key=original.trim();
    if(Object.hasOwn(words,key)) node.nodeValue=original.replace(key,translate(key));
  }
  for(const node of document.querySelectorAll("[title],[aria-label],[placeholder]")){
    for(const attr of ["title","aria-label","placeholder"]){
      const value=node.getAttribute(attr);
      if(Object.hasOwn(words,value)) node.setAttribute(attr,translate(value));
    }
  }
  document.title=translate("任务编辑");
})(window);
