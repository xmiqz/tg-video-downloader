# TVD 3.2 视频图、媒体信息和补帧副本

## 中文

**下载后自动生成副本** 默认关闭。停止本地任务，在任务编辑中勾选并保存。之后新下载成功的视频会在原目录生成同名的 `.2x.mp4` 副本。目标文件系统需支持硬链接，已有文件和本任务其他条目预留的同名文件不会被覆盖。直接写入 SMB 的任务不支持此选项。

中断后仍处于等待状态的副本，会在同一任务下次运行下载时重新处理。即使所有视频都已下载完成，也可在任务编辑中选择 **重试未完成副本**，仅处理本地等待中、已取消或失败的副本。点 **取消补帧** 可停止重试。已有同名文件时请先处理冲突，或从媒体信息手动另存。补帧会从头开始。移动任务或重命名原件不会移动或改名已生成的独立副本，旧位置的结果会从任务计数中移除。

在下载列表、任务详情或独立任务编辑器中，点击文件名旁的视频图或信息按钮，查看编码、画面尺寸、封装、帧率、时长、音轨、大小和比特率。已完成的本地条目进入可视区后，应用从文件解码实际画面。未下载完成的条目需要手动加载 Telegram 封面。此操作依赖创建任务时的预览、当前登录和可用的静态缩略图。预览过期或会话变化后，封面可能不可用。

选择 **生成补帧副本** 后，应用在服务所在设备上混合相邻画面，将输出帧率提高到两倍，保留视频时长和支持的音轨。浏览器和 Windows 用户选择 **另存副本** 即可保存独立的 H.264 MP4。Linux 和 macOS 桌面版会保留生成结果 5 分钟。在此期间点 **保存副本**，文件会写入 `~/Downloads/TVD/`。窗口会显示实际文件名。磁盘忙、空间或权限不足时，可在原来的 5 分钟内重试保存。关闭或刷新会丢弃未保存的副本。如果已点保存，关闭或刷新后请先检查下载目录，避免重复生成。可以随时取消处理，或在保存前丢弃副本。关闭弹窗会丢弃尚未保存的结果。已经保存的副本由用户管理。原任务文件和任务状态保持不变。

本地播放文件必须属于现有任务。半成品和 SMB 直写目标不参与本地解码。支持识别 MP4、MOV、Matroska、WebM 和 AVI，读取上限为 4096 × 2304 的像素总数。补帧限单路偶数尺寸的 8 位 4:2:0 视频，音轨限 AAC 或 MP3，可无声。含额外视频、封面流、字幕或附件时不生成副本。源文件上限为 4 GiB、15 分钟、30 fps 和 2,211,840 像素。一次处理一条，最长 10 分钟，输出上限为 256 MiB。文件发生变化时，请重新打开媒体信息。

Android 上，选择另存补帧副本或导出任务后，在系统文件选择器中确认保存位置和名称。保存完成前请保持页面打开。取消选择不会保存文件。部分电视设备没有文件选择器，可改用浏览器连接同一服务保存。

## English

**Automatic copies after download** are off by default. Stop the local task, enable the option in the task editor and save. Each new successful download gets a separate `.2x.mp4` in its folder. The volume must support hard links. Existing files and names reserved by the task are protected. Direct SMB delivery is excluded.

Pending copies left by an interruption are retried on the next download run for that task. In the task editor, select **Retry incomplete copies** to process pending, cancelled or failed local copies even if no downloads remain. Select **Cancel interpolation** to stop the retry. Resolve name conflicts first or save another copy from media information. Processing restarts from the beginning. Moving the task or renaming a source leaves independent copies in place and clears their old counts.

Select the frame or information button next to a filename in Downloads, task details or the task editor. The panel shows codec, dimensions, container, frame rate, duration, audio tracks, size and bit rate. Completed local videos load a decoded frame when visible. For pending items, request a Telegram thumbnail manually. A valid original preview, current session and available static thumbnail are required.

Select **Create interpolated copy** to blend adjacent frames at twice the frame rate on the device running the service. The copy retains playback duration and supported audio. Choose **Save copy** for a separate H.264 MP4. On the Linux and macOS desktop apps, the copy is held for five minutes. Save it within that time to write it to `~/Downloads/TVD/` and see its filename. If the disk is busy, full or not writable, retry within the original five minutes. Closing or reloading discards unsaved copies. If you already selected **Save copy**, check the folder first to avoid creating a duplicate. Cancel during processing or discard an unsaved copy by closing the panel. Saved copies stay under your control. The original and task status remain unchanged.

Only registered local videos are eligible. Partial downloads and direct SMB destinations are excluded. MP4, MOV, Matroska, WebM and AVI inspection supports up to 4096 × 2304 pixels in total. Interpolation requires a single even-sized 8-bit 4:2:0 video with AAC, MP3 or no audio. Extra video, artwork streams, subtitles and attachments prevent export. Input limits are 4 GiB, 15 minutes, 30 fps and 2,211,840 pixels. The device handles one copy at a time, with a 10-minute processing limit and 256 MiB output limit. Reopen the panel if the file changes.

On Android, choose the destination and name in the system document picker when saving an interpolated copy or exporting tasks. Keep the page open until saving finishes. Cancelling the picker saves nothing. If a TV has no document picker, connect to the same service in a browser to save the file.

## 日本語

**ダウンロード後の自動補間** は初期設定でオフです。ローカルタスクを停止し、タスク編集で有効にして保存します。以降、新たに取得した動画と同じフォルダーに `.2x.mp4` を作成します。ハードリンク対応のボリュームが必要です。既存のファイルやタスクで予約された名前は上書きしません。SMB への直接保存は対象外です。

中断時に保留中だった処理は同じタスクの次回ダウンロード時に再試行します。ダウンロードがすべて完了した後でも、タスク編集の **未完了のコピーを再試行** で保留、キャンセル、失敗したローカルコピーを再作成できます。停止するには **補間をキャンセル** を押します。同名のファイルがある場合は先に競合を解消するか、メディア情報から別名で保存してください。処理は最初から行います。タスクの移動や元動画の改名後もコピーは元の場所に残り、以前の件数はリセットされます。

ダウンロード一覧、タスク詳細、タスク編集画面でファイル名の横の画像または情報ボタンを選ぶと、コーデック、画面サイズ、コンテナ、フレームレート、再生時間、音声、容量、ビットレートを確認できます。保存済みのローカル動画は画面に表示されたときに実際のフレームを読み込みます。未完了の項目では Telegram のサムネイルを手動で取得できます。タスク作成時のプレビューと現在のセッションが有効で、静止画がある場合に限ります。

**補間したコピーを作成** を選ぶと、サービスを実行している機器で隣接するフレームを合成し、フレームレートを2倍にします。再生時間と対応する音声は維持されます。**コピーを保存** で別の H.264 MP4 を保存できます。Linux と macOS のデスクトップ版では、生成されたコピーは5分間保持されます。その間に保存すると `~/Downloads/TVD/` に書き込まれ、ファイル名が表示されます。書き込み中の競合、空き容量不足、権限の問題が解消したら、当初の5分以内に保存を再試行できます。画面を閉じたり再読み込みすると未保存のコピーは破棄されます。保存を開始していた場合は、再度作成する前に保存先を確認してください。処理中は中止できます。保存前に画面を閉じるとコピーは破棄されます。保存したコピーは利用者が管理します。元のファイルとタスクの状態は変わりません。

登録済みのローカル動画が対象です。未完了ファイルと SMB 直接保存先は対象外です。MP4、MOV、Matroska、WebM、AVI を認識し、読み込みは合計 4096 × 2304 画素までです。補間対象は縦横が偶数の 8 ビット 4:2:0 映像1本で、音声は AAC、MP3 または無音に対応します。追加の映像、カバー画像ストリーム、字幕、添付ファイルがある場合は書き出せません。入力上限は 4 GiB、15 分、30 fps、2,211,840 画素です。同時に1件を処理し、処理時間は10分、出力は 256 MiB までです。ファイルが変わった場合はメディア情報を開き直してください。

Android で補間コピーを保存したりタスクを書き出したりするときは、システムのファイル選択画面で保存先と名前を指定します。完了までページを開いたままにしてください。選択をキャンセルするとファイルは保存されません。選択画面のないテレビでは、ブラウザーから同じサービスに接続して保存できます。
