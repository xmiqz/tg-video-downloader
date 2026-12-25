# TG 動画ダウンローダー

[简体中文](README.md) · [English](README.en.md)

Telegram のチャンネルから動画を検索し、プレビューで選んだ動画を保存できます。ダウンロードの許可を得たコンテンツのみを扱ってください。

## デスクトップ版

[リリース一覧](https://github.com/xmiqz/tg-video-downloader/releases)から CPU に合った Windows 用 GUI 版またはターミナル版を選びます。Telegram にログインして新規ダウンロード画面を開き、チャンネル名またはリンクを入力します。検索結果を絞り込み、動画と書き込み可能な保存先を選んで開始します。ダウンロード一覧で進捗を確認し、一時停止や再試行ができます。

移行時はデータディレクトリ全体を保存してください。セッションファイルがあればアカウントにアクセスできるため、問い合わせやスクリーンショットに含めないでください。

## Docker

amd64 と arm64 用の[公開イメージ](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader)を利用できます。初めて試す場合は別のプロジェクトディレクトリと空のボリュームを用意し、[compose.yaml](compose.yaml) を配置します。`.env` の `TGVD_IMAGE` に公開済みのタグまたはダイジェストを含む完全なイメージ名を指定し、ローカル接続用に `TGDL_PORT=127.0.0.1:8787` を設定します。

```sh
docker compose config -q
docker compose pull
docker compose up -d
docker compose ps
```

[ローカル画面](http://127.0.0.1:8787/)を開きます。コンテナ内の `/data/.setup-token` を第三者に見せずに確認し、画面に従って管理者パスワードを設定してから Telegram にログインします。

既定のボリューム `tgvd-data` に `/data` 全体が保存されます。`TGVD_DATA_DIR` でホスト側のディレクトリを指定する場合は所有者を `10001:10001` にします。更新前にサービスを停止し、ボリューム全体をバックアップします。ロールバック時は以前のイメージと対応するバックアップを一緒に復元します。`down -v` は使わないでください。
