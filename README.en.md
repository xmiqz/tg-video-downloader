# TG Video Downloader

[简体中文](README.md) · [日本語](README.ja.md)

Search Telegram channels, preview videos and save selected files to your media library. Use only content you have permission to download.

## Desktop

Choose the Windows GUI or terminal build for your processor from [Releases](https://github.com/xmiqz/tg-video-downloader/releases). Sign in to Telegram, open **New download**, enter a channel or link, filter the preview and select the videos you want. Choose a writable folder and start the task. Monitor progress, pause or retry from the downloads list.

Keep the entire data directory when moving installations. Session files grant account access. Keep them out of support requests and screenshots.

## Docker

Use the [published image](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) for amd64 or arm64. For a first trial, use a separate project directory and an empty volume. Place [compose.yaml](compose.yaml) there. In `.env`, set `TGVD_IMAGE` to a full published image reference with a fixed tag or digest and set `TGDL_PORT=127.0.0.1:8787` for local access.

```sh
docker compose config -q
docker compose pull
docker compose up -d
docker compose ps
```

Open the [local interface](http://127.0.0.1:8787/). Read `/data/.setup-token` privately inside the container and follow the setup screen to create an administrator password. Then sign in to Telegram.

The default `tgvd-data` volume holds all of `/data`. A host directory specified by `TGVD_DATA_DIR` must be owned by `10001:10001`. Before upgrading, stop the service and back up the entire volume. To roll back, restore the matching volume backup and previous image together. Avoid `down -v`.
