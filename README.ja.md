# TG Video Downloader

Telegram の動画をまとめて検索・ダウンロードし、途中から再開して整理できます。

[English](README.md) · [简体中文](README.zh-CN.md) · **日本語**

[ダウンロード](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [コンテナーイメージ](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [変更履歴](CHANGELOG.md)

## 使い方

1. [GitHub Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest) から、お使いの環境に合ったファイルを入手します。Windows には GUI 版とターミナル版、Linux と macOS にはコマンドライン版があります。Linux amd64／arm64 向けコンテナーではブラウザーから操作できます。
2. QR コードまたは電話番号で Telegram にログインします。Telegram の二段階認証を有効にしている場合は、パスワードも入力します。
3. 新規ダウンロード画面でチャンネル名または Telegram リンクを入力し、絞り込み条件を設定します。プレビューから必要な動画を選び、保存先を指定してダウンロードを開始します。
4. ダウンロード画面で進捗を確認できます。タスク一覧では中断したタスクの再開や、失敗した項目だけの再試行ができます。表示言語は設定から変更できます。

## 主な機能

- キーワード、日付、容量、取得元で動画を絞り込み
- 複数ファイルの並行ダウンロード、中断からの再開、失敗項目の再試行
- ファイル名のプレビューと一括変更、タスクごとの Telegram アカウント選択
- Windows デスクトップ、ブラウザー、コマンドラインに対応。互換性のある Linux ホストや NAS でもコンテナーを利用可能

## データとアップグレード

タスク一覧と再開に必要な情報はローカルファイルに保存されます。別の環境へコピーする前に TVD を終了し、バックアップを取ってください。更新後は保存先を確認してください。Telegram のセッションファイルや認証情報を他人と共有しないでください。[データ保存・移行ガイド](docs/json-persistence.md)（簡体字中国語）も参照できます。

## ライセンス

[MIT](LICENSE)
