<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG Video Downloader">

# TG ビデオダウンローダー

**Telegram の動画を検索し、まとめてダウンロード・整理。**

[English](README.en.md) · [简体中文](README.md) · **日本語**

[安定版](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [3.1 RC](https://github.com/xmiqz/tg-video-downloader/releases/tag/v3.1.0-rc.3) · [コンテナイメージ](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [変更履歴](CHANGELOG.md)

</div>

## 3.2 開発版

[ローカルタスク管理](docs/control-plane.md)では `--agent` で JSON CLI と三言語の対話メニューを利用できます。タスクのページ表示、変更履歴、同時実行数の調整、再開要求の結果確認に対応します。タスクは JSON を基準に復元し、SQLite には索引、設定と要求の記録を保存します。ログイン後はローカル CLI からチャンネルを検索し、番号で動画を選んでダウンロードを開始できます。デスクトップ版では検証済みの SMB 保存先も選べます。

設定の「サービスのバージョン」で「更新を確認」を選ぶと、サーバーが GitHub の最新の正式版と稼働中のバージョンを比較します。アプリのダウンロードやインストールは行いません。

Windows のシステムメニューからトレイに格納できます。トレイアイコンを右クリックすると、実行中のタスク数と、処理中・一時停止中の動画数を確認できます。ポータブル版は[オフラインでの検証、更新と復元](docs/portable-update.md)に対応します。[プラットフォームガイド](docs/platforms.md)には Linux DEB、macOS クライアント、Android スマートフォン・タブレット・TV のペアリング、DSM SPK、fnOS FPK の説明があります。

DSM 7.2 以降の標準パッケージは DSM と同じホスト、ポート、証明書を使う `/app/TVD/` を登録します。モバイル端末は引き続き HTTP 8787 に接続できます。DSM 7.0/7.1 互換版には Web Station と追加の HTTPS ポート 8788 が必要です。

新規ダウンロード画面で必要なサムネイルを読み込み、同じ動画と重複の可能性がある動画を別々にまとめられます。手動での結合、分割、復元とダウンロード元の選択に対応します。絞り込み、並べ替え、名前の確認後に、ローカルフォルダーまたは Windows で確認済みの SMB3 接続を選びます。

画面に戻ったときと再読み込み時に有効な選択を引き継ぎます。Windows の「選択を保存」は24時間有効です。再起動後に「前回の選択を復元」で再検索し、変更のない項目を復元します。ダウンロードは確認後に開始します。ステージで直近30秒の速度履歴を確認できます。[メディア情報と補間コピー](docs/media.md)は保存済みのローカル動画で利用できます。

開発中のため正式な署名と公開は行っていません。ダウンロードリンクは公開済みのバージョンを参照します。

Windows の GUI は `--data-dir "既存のローカルディレクトリの絶対パス"` で起動できます。先に他のインスタンスを終了してください。認証が有効な間は同じディレクトリでログイン状態を引き継げます。端末版では `--version` でバージョンとビルド番号を確認できます。

## ダウンロードステージ

取得元アカウント、タスク、保存先を一つの画面で表示します。アカウント別に一覧を確認し、タスクを展開するとファイルごとの進捗が表示されます。転送時に弦が動き、速度とタスク状態は別々の色で表現されます。演出を抑える設定もあります。

**デスクトップ**

<img src="docs/images/v3.2/desktop-stage.gif" width="859" alt="デスクトップのステージ">

<table>
<tr><th>タブレット</th><th>スマートフォン</th></tr>
<tr><td><img src="docs/images/v3.2/tablet-stage.gif" width="652" alt="タブレットのステージ"></td><td><img src="docs/images/v3.2/phone-stage.gif" width="346" alt="スマートフォンのステージ"></td></tr>
</table>

本版の英語画面にサンプルタスクを表示し、デスクトップ、タブレット、スマートフォンの各画面幅でステージを録画しました。[過去の画面](docs/screenshot-archive.md)

<details>
<summary>3.1 RC3 の画面と比較</summary>

[デスクトップ](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/desktop-stage.gif) · [タブレット](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/tablet-stage.gif) · [スマートフォン](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/phone-stage.gif)

</details>

## 主な機能

- **検索・絞り込み**：チャンネル、リンク、キーワード、正規表現、日付、長さ、容量、取得元による検索と動画選択。
- **一括ダウンロード**：複数アカウント、並列転送、タスクおよびファイルごとの進捗、一時停止、続行、スキップ、中止、再試行。有効な途中保存データから再開できます。
- **タスクライブラリ**：最近のタスク、検索・フィルター、並べ替え、ページ切替、ページ横断選択、独立した編集画面、ファイル・動画詳細、メタデータの入出力。新着スキャンやタスクへの追加。
- **スマート命名**：名前のプレビューと項目単位の選択。選択を解除した動画の元の名前を保持します。
- **ストレージ**：既定または任意の保存先。Windows GUI では SMB3 接続の追加・保存、共有フォルダーの閲覧、編集可能なチャンネル名の保存フォルダーを指定できます。
- **画面とアカウント**：デスクトップ・タブレット・スマートフォンのレスポンシブ表示、英語・簡体字中国語・日本語、四つの外観（リアルタイムの液体ガラスは Windows のみ）、日替わり壁紙、メイン・サブアカウントの管理と選択。

## インストール

| プラットフォーム | 起動方法 |
| --- | --- |
| Windows x64 / ARM64 | GUI: `TGVideoDownloader.exe` / `TGVideoDownloader_ARM64.exe`（WebView2 Runtime 必須）、端末: `TGVideoDownloader_TUI.exe` / `TGVideoDownloader_TUI_ARM64.exe`。 |
| Linux x64 / ARM64 | 端末: `TGVideoDownloader_linux_x64` / `TGVideoDownloader_linux_arm64`。実行権限を付与して起動。 |
| macOS Intel / Apple silicon | 端末: `TGVideoDownloader_mac_x64` / `TGVideoDownloader_mac_arm64` と対応する `.command`。 |
| PC、タブレット、スマートフォンのブラウザー | 配置済みの TVD サーバーを利用。Linux amd64/arm64 Docker イメージは対応 NAS でも利用可能。 |

[Releases](https://github.com/xmiqz/tg-video-downloader/releases) で安定版または RC を選び、起動して Telegram にログインします（GUI/Web は QR または電話番号、現行端末版は対話式）。新規ダウンロードで検索・選択し、タスクを追加します。設定でアカウントと外観を管理し、ダウンロード画面とタスクライブラリで進行中・履歴を確認します。

## Docker / NAS

[compose.yaml](https://github.com/xmiqz/tg-video-downloader/blob/v3.0.2/compose.yaml) を取得します。既定は安定版で、環境変数でイメージを指定できます。

| タグ | 用途 |
| --- | --- |
| `latest` / `stable` | 安定版の追跡タグ |
| `rc` | リリース候補の追跡タグ |
| `v3.1.0-rc.3` | 3.1 固定のプレリリース |
| `v3.0.2` | 3.0.2 固定の安定版 |

~~~sh
export TGVD_IMAGE=ghcr.io/xmiqz/tg-video-downloader:latest
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
~~~

RC を試す際は `ghcr.io/xmiqz/tg-video-downloader:rc` または固定 RC タグを指定します。安定版と並行して動作させる場合は別の Compose プロジェクト、コンテナ名、ポート、データディレクトリを使用してください。

信頼できるネットワークからホストの 8787 ポートにアクセスし、初回は Web 管理者パスワードを設定します（Telegram のログインとは別です）。認証情報・セッション・トークンは公開せず、既定の HTTP ポートをインターネットに直接公開しないでください。

### ストレージと SMB

| 設定 | 内容 |
| --- | --- |
| `TGVD_IMAGE` | イメージとタグ |
| `TGDL_PORT` | ホストポート（既定 8787） |
| `TGVD_DATA_DIR` | ホストの絶対ディレクトリを `/data` にマウント（既定は名前付きボリューム）。UID/GID 10001:10001 が書き込める必要があります。 |

ブラウザーから操作したダウンロードはスマートフォンではなく、TVD を実行するホストに保存されます。Docker はホスト側でマウント・許可されたストレージを使用します。3.1 での SMB 接続追加・保存・ディレクトリ選択は Windows GUI 専用で、Web から別 NAS の SMB を直接追加する機能は対象外です。

Windows ではネイティブ接続画面で対象を確認し認証情報を入力し、確認済み SMB3 の保存先を選びます。匿名接続、SMB1、DFS リダイレクトには対応していません。接続の削除は共有ファイルを削除しません。信頼できないサーバーへ認証情報を入力しないでください。

### データと更新

データディレクトリにはタスク、設定、セッション、途中経過が保存されます。Docker の既定は `/data`、動画は `/data/downloads`。Windows ポータブル版はプログラムの隣にデータを保存します。一つのデータディレクトリを複数インスタンスで使用しないでください。更新前に停止してデータと追加保存先をバックアップし、旧イメージを保持して同じマウントを使用します。`/healthz` で動作確認し、通常の更新・ロールバック時に `docker compose down -v` を実行しないでください。タスクエクスポートはメタデータであり動画や完全なバックアップではありません。[データと移行](docs/json-persistence.ja.md)

## フィードバックと開発

[品質チェック](docs/quality-checks.ja.md) · [デスクトップビルド](docs/desktop-build-locks.ja.md) · [コンテナビルド](docs/container-build-locks.ja.md) · [問題報告](https://github.com/xmiqz/tg-video-downloader/issues)（バージョン、環境、再現手順を記載し、個人情報や認証情報を除いてください）。

[MIT](LICENSE) · 保存する権限があるコンテンツのみをダウンロードし、[Telegram 利用規約](https://telegram.org/tos) および適用される法令を遵守してください。
