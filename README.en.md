<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG Video Downloader">

# TG Video Downloader

**Search, batch-download and organize Telegram videos.**

**English** · [简体中文](README.md) · [日本語](README.ja.md)

[Stable download](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [3.1 RC](https://github.com/xmiqz/tg-video-downloader/releases/tag/v3.1.0-rc.3) · [Container images](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [Changelog](CHANGELOG.md)

</div>

## 3.2 development build

The [local control interface](docs/control-plane.md) provides a JSON CLI and an interactive terminal in three languages through `--agent`. Page through tasks, follow changes, adjust concurrency and track resume requests. Task JSON remains authoritative. SQLite holds the local index, policy and receipts. After sign-in, use the local CLI to search channels, select results by position and start downloads. Desktop users can choose a verified SMB destination.

In Settings, choose **Service version → Check for updates**. The server checks GitHub for the latest stable release and compares it with the running service. This does not download or install the application.

Use the Windows system menu to minimize to the tray. Right-click the tray icon to see active task counts and how many videos are processing or paused. Portable binaries support [offline verification, upgrades and rollback](docs/portable-update.md). The [platform guide](docs/platforms.md) covers Linux DEB, a macOS client, Android phone, tablet and TV pairing, DSM SPK and fnOS FPK.

On DSM 7.2 and later the default package registers `/app/TVD/` on the DSM origin, sharing its hostname, port and certificate. Mobile clients can still use HTTP 8787. The DSM 7.0/7.1 compatibility build requires Web Station and an additional HTTPS port 8788.

In New Download, load thumbnails on demand, group matches and suspected duplicates independently, split or restore groups and choose the actual source. Filter and order results, preview names, then select a local folder or a verified Windows SMB3 connection.

Returning or reloading preserves valid choices. On Windows, **Save choices** keeps a draft for 24 hours. **Restore choices** runs a fresh search and restores unchanged items for review. Downloads require confirmation. The stage shows 30 seconds of speed history. [Media details and interpolated copies](docs/media.md) are available for completed local videos.

This development line has no signed public release. Download links point to published versions.

On Windows, launch the GUI with `--data-dir "ABSOLUTE_LOCAL_DIRECTORY"` to reuse an existing profile. Close any other instance first. The login remains in that directory while authorization is valid. Run the terminal binary with `--version` to see the version and build.

## Download stage

See source accounts, tasks and destinations together. Group downloads by account, expand a task to see individual progress, and follow Xian as transfers occur. Speed and task state use separate colors. Stage effects can be reduced.

**Desktop**

<img src="docs/images/v3.2/desktop-stage.gif" width="859" alt="Animated desktop stage">

<table>
<tr><th>Tablet</th><th>Phone</th></tr>
<tr><td><img src="docs/images/v3.2/tablet-stage.gif" width="652" alt="Animated tablet stage"></td><td><img src="docs/images/v3.2/phone-stage.gif" width="346" alt="Animated phone stage"></td></tr>
</table>

These recordings show the current English interface with sample tasks at desktop, tablet and phone widths. [Historical screenshots](docs/screenshot-archive.md)

<details>
<summary>Compare with 3.1 RC3</summary>

[Desktop](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/desktop-stage.gif) · [Tablet](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/tablet-stage.gif) · [Phone](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/phone-stage.gif)

</details>

## Features

- **Search and filter** by channel, link, keywords, regular expression, date, duration, size and source; preview and select videos.
- **Batch downloads** with multiple accounts, parallel transfers, per-task and per-file progress, pause, continue, skip, cancel and retry. Eligible files resume from intact checkpoints.
- **Task library** with recent tasks, search/filter, sorting, pagination, cross-page selection, a standalone editor, file/video details, and metadata import/export. Scan channels for new items or append to a task.
- **Smart naming** with a preview and per-item opt-in; leave original names unchanged when deselected.
- **Storage** with default and custom destinations. Windows GUI provides saved SMB3 share connections, directory browsing and editable channel-named download folders.
- **Interface and accounts** with responsive desktop, tablet and phone layouts, English, Simplified Chinese and Japanese, four appearance modes (live liquid capture on Windows only), daily wallpaper, primary/secondary account management and per-task account selection.

## Install and start

| Platform | Entry point |
| --- | --- |
| Windows x64 / ARM64 | GUI: `TGVideoDownloader.exe` / `TGVideoDownloader_ARM64.exe` (WebView2 Runtime required); terminal: `TGVideoDownloader_TUI.exe` / `TGVideoDownloader_TUI_ARM64.exe`. |
| Linux x64 / ARM64 | Terminal: `TGVideoDownloader_linux_x64` / `TGVideoDownloader_linux_arm64`. Make the binary executable before launching. |
| macOS Intel / Apple silicon | Terminal: `TGVideoDownloader_mac_x64` / `TGVideoDownloader_mac_arm64`, with corresponding `.command` launchers. |
| Desktop, tablet or phone browser | Open your configured TVD server. The Linux amd64/arm64 Docker image can run on compatible NAS devices. |

Choose stable or RC in [Releases](https://github.com/xmiqz/tg-video-downloader/releases). Open TVD and sign in to Telegram (QR or phone number in the GUI/Web, interactive phone login in the current terminal build). Search and select videos in New download. Settings manages accounts and appearance; Downloads and Task library manage active and historical tasks separately.

## Docker / NAS

Use [compose.yaml](https://github.com/xmiqz/tg-video-downloader/blob/v3.0.2/compose.yaml), which defaults to the stable release. Select the desired image with the environment variable.

| Tag | Purpose |
| --- | --- |
| `latest` / `stable` | Tracks stable releases |
| `rc` | Tracks release candidates |
| `v3.1.0-rc.3` | Pinned 3.1 pre-release |
| `v3.0.2` | Pinned stable 3.0.2 |

~~~sh
export TGVD_IMAGE=ghcr.io/xmiqz/tg-video-downloader:latest
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
~~~

For previews, use `ghcr.io/xmiqz/tg-video-downloader:rc` or the pinned RC. When running alongside a stable installation, use a separate Compose project, container name, port and data directory.

Open port 8787 on the host from a trusted network. Set the Web administrator password on first use (separate from your Telegram login). Keep setup credentials, sessions and tokens private; do not expose the default HTTP service directly to the public Internet.

### Storage and SMB

| Setting | Purpose |
| --- | --- |
| `TGVD_IMAGE` | Image and tag |
| `TGDL_PORT` | Host port, default 8787 |
| `TGVD_DATA_DIR` | Optional absolute host directory mapped to `/data`; defaults to a named volume. Bind-mounted storage must be writable by container UID/GID 10001:10001. |

Browser downloads are written on the machine running TVD, not the viewing phone. Docker uses storage mounted and made available by the host. Direct SMB connection setup, saved connections and SMB directory selection in 3.1 are Windows GUI features; the Web version does not directly add cross-NAS SMB shares.

On Windows, confirm the target in the native connection dialog and enter credentials. Choose a verified SMB3 share as a destination. Anonymous access, SMB1 and DFS referrals are not supported. Removing a saved connection does not delete shared files. Never send credentials to an untrusted server.

### Data and updates

TVD stores tasks, settings, sessions and checkpoints in its data directory; Docker uses `/data` and `/data/downloads` by default. The Windows portable app stores data beside the program. Run only one instance per data directory. Close or stop TVD before backing up data and additional media locations; preserve the old image. Keep the same data mount during updates and check `/healthz`. Do not run `docker compose down -v` for a normal update or rollback. Task exports contain metadata, not video files or complete backups. [Data and migration](docs/json-persistence.en.md)

## Feedback and development

[Quality checks](docs/quality-checks.en.md) · [Desktop build](docs/desktop-build-locks.en.md) · [Container build](docs/container-build-locks.en.md) · [Report a problem](https://github.com/xmiqz/tg-video-downloader/issues) (include version, platform and reproduction steps; remove private paths, links and credentials).

[MIT](LICENSE) · Download only content you are authorized to access and save, and follow the [Telegram Terms of Service](https://telegram.org/tos) and applicable law.
