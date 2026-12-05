<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG Video Downloader のロゴ">

# TG Video Downloader

**欲しい動画を見つけて、まとめてダウンロード。中断しても続きから。**

手元のパソコンや対応サーバーで、Telegram の動画をまとめて検索・保存・整理できます。

[English](README.md) · [简体中文](README.zh-CN.md) · **日本語**

**[ダウンロード](https://github.com/xmiqz/tg-video-downloader/releases/latest)** · [コンテナイメージ](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [変更履歴](CHANGELOG.md)

</div>

## TVD でできること

| | |
| :-- | :-- |
| **欲しい動画を絞り込む** | チャンネルを検索するか、Telegram のリンクを開きます。キーワード、日付、サイズ、取得元で絞り込み、プレビューしてからキューに追加できます。 |
| **まとめてダウンロードし、中断後に再開する** | 複数ファイルを並行してダウンロードし、保存済みの進捗から再開できます。失敗した項目だけを再試行できるため、最初からやり直す必要はありません。 |
| **増えていく動画を整理する** | 新着を探すときは既知の動画を重複登録せず、分かりやすいファイル名をプレビューして適用できます。タスクのメタデータもインポート・エクスポートできます。 |
| **タスクごとにアカウントを選ぶ** | 登録済みの Telegram アカウントを指定するか、自動選択に任せられます。 |
| **保存先の機器で動かす** | Windows のデスクトップ版やターミナル版に加え、対応する Linux ホストや NAS でサービスを動かし、パソコン・タブレット・スマートフォンのブラウザーから操作できます。 |

## 使うバージョンを選ぶ

| プラットフォーム | リリースファイル | 入手先と選び方 |
| :-- | :-- | :-- |
| Windows x64 / ARM64 | `TGVideoDownloader.exe`, `TGVideoDownloader_TUI.exe` (x64)<br>`TGVideoDownloader_ARM64.exe`, `TGVideoDownloader_TUI_ARM64.exe` (ARM64) | [Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest) から、アーキテクチャに合う GUI 版またはターミナル版を選びます。GUI 版には WebView2 Runtime が必要です。 |
| Linux x64 / ARM64 | `TGVideoDownloader_linux_x64`, `TGVideoDownloader_linux_arm64` | Releases から対応する Linux コマンドライン版を選び、ダウンロードしたファイルに実行権限を付けて起動します。 |
| macOS Intel / Apple シリコン | `TGVideoDownloader_mac_x64`（Intel）、`TGVideoDownloader_mac_arm64`（Apple シリコン） | Releases から対応する macOS コマンドライン版を選びます。対応する `.command` ランチャーも用意されています。 |
| パソコン・タブレット・スマートフォンのブラウザー | サーバーの URL | 設定済みの TVD サーバーを開きます。[コンテナイメージ](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader)は Linux amd64 / arm64 向けです。NAS やルーターなどの機器では、対応するコンテナ実行環境とアーキテクチャに加え、十分なストレージとメモリーが必要です。 |

## クイックスタート

1. **TVD を開く。** デスクトップ版またはターミナル版を起動するか、ブラウザーで設定済みの TVD を開きます。
2. **Telegram にログインする。** GUI 版とブラウザー版は QR コードまたは電話番号でログインできます。ターミナル版は案内に沿って電話番号を使います。Telegram の二段階認証を有効にしている場合は、求められたときにパスワードを入力します。
3. **ダウンロードする動画を選ぶ。** GUI 版またはブラウザー版の **新規ダウンロード** でチャンネルまたはリンクを入力し、絞り込んでプレビューします。動画と保存先を選んで開始します。ターミナル版では対話メニューを使います。
4. **キューを管理する。** **ダウンロード中** で進捗を確認し、**タスク一覧** から中断したタスクを再開したり、失敗した項目を再試行したりできます。言語は **設定 → 表示言語** から切り替えられます。サーバー設定は変わらず、このブラウザーまたはクライアントにのみ適用されます。

## 画面プレビュー

以前のバージョンのダウンロード画面です。サンプルデータで画面幅ごとの表示を紹介しています。実際の画面はバージョンによって異なります。

<img src="docs/images/hero-dashboard.png" width="880" alt="デスクトップのダウンロード画面。全体の状況とファイルごとの進捗が表示されています">

[タブレットのレイアウト](docs/images/widths/834-active.png) · [スマートフォンのレイアウト](docs/images/widths/390-active.png)

外観の例：[ダーク](docs/images/theme-dark.png) · [ライト](docs/images/theme-light.png) · [日替わり壁紙](docs/images/theme-bing.png) · [Liquid Glass](docs/images/theme-liquid.png)

保存先フォルダーの選択：[デスクトップ](docs/images/task-edit-folder.png) · [スマートフォン](docs/images/mobile/task-edit-folder.png)

## 3.0.1 の変更点

- Web インターフェースが英語・簡体字中国語・日本語に対応しました。手動で選ぶことも、システムの言語に合わせることもできます。
- 3.0.0 から更新した後は、通常の再読み込みで新しい Web リソースを取得でき、古いスクリプトやスタイルが混ざりません。
- 保存済みのタスクを再開したり、失敗した項目を再試行したりするときに処理中と表示されます。再試行に失敗した場合も、その結果が表示され、やり直せます。
- ダウンロード中や保存済みタスクのメッセージ取得中に Telegram から Premium のレート制限による待機時間が返された場合、通常の通信エラーの再試行回数を消費せず、指定された時間だけ待機します。

詳しくは [3.0.1 リリースノート](release-notes/v3.0.1.md)（簡体字中国語）をご覧ください。

## データ・更新・プライバシー

- タスク一覧と再開に必要な進捗はローカルファイルに保存されます。エクスポートに含まれるのはメタデータです。動画やダウンロード状態の完全なバックアップは含まれません。
- ブラウザー版でダウンロードしたファイルは、その画面を表示している端末ではなく、TVD が動いている機器に保存されます。タスクまたは設定で保存先を確認してください。
- 3.0.0 からの更新では既存のデータディレクトリを引き続き使います。バックアップや別の機器へのコピーは TVD を停止してから行い、作業後に保存先を確認してください。3.0.1 ではデータベースの移行は不要です。
- Telegram のセッションファイルやログイン情報は共有しないでください。スクリーンショット、ログ、公開 Issue にも、これらの情報や非公開の運用情報を載せないでください。

詳しくは [データ・バックアップ・移行ガイド](docs/json-persistence.md)（簡体字中国語）をご覧ください。

## 開発とフィードバック

- [デスクトップ版のビルド](docs/desktop-build-locks.md) · [コンテナのビルド](docs/container-build-locks.md) · [品質チェック](docs/quality-checks.md)（簡体字中国語）
- [不具合を報告](https://github.com/xmiqz/tg-video-downloader/issues)するときは、TVD のバージョン、使用環境、再現手順を記載し、非公開のリンク、パス、認証情報を除いてください。

## ライセンスと利用上の注意

[MIT](LICENSE)。アクセスが許可されているコンテンツだけをダウンロードし、[Telegram の利用規約](https://telegram.org/tos)および適用される法律に従ってください。
