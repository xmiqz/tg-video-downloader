<div align="center">
<img src="web/assets/xian-icon.svg" width="112" alt="TVD logo">

# TG Video Downloader

Find, download, resume, and organize Telegram videos in batches.

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

[Download](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [Container images](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [Changelog](CHANGELOG.md)

</div>

## Quick start

1. Choose the build for your platform from [GitHub Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest). Windows has graphical and terminal builds for x64 and ARM64; Linux and macOS have command-line builds. The container provides a browser interface on Linux amd64 and arm64.
2. Sign in to Telegram by QR code or phone number. If two-step verification is enabled, Telegram also asks for your password.
3. Open **New Download**, enter a channel username or Telegram link, then set filters and preview the results. Select the videos, choose a destination, and start the download.
4. Follow progress in **Downloads**. Open the **Task Library** to continue an existing task or retry failed items. Change the interface language under **Settings**.

## Why use TVD?

- Search channel videos and narrow results by keywords, date, size, and source.
- Download multiple files, resume interrupted downloads, and retry failed items without starting the entire task again.
- Preview and apply more readable filenames. Select a Telegram account per task or let TVD choose one.
- Use the Windows desktop interface, a browser connected to a TVD server, or the command line. Run the container on a compatible Linux host or NAS; check architecture and container support before deploying.

## Screenshots

Earlier real-device captures show the desktop and mobile layouts.

- Appearance: [Dark](docs/images/theme-dark.png), [Light](docs/images/theme-light.png), [Daily wallpaper](docs/images/theme-bing.png), and [Liquid Glass](docs/images/theme-liquid.png)
- Task folder picker: [Desktop](docs/images/task-edit-folder.png) and [Mobile](docs/images/mobile/task-edit-folder.png)

## Data and upgrades

Task lists and download checkpoints use local files. Stop the app before copying its data to another instance, keep a backup, and confirm the destination path after an upgrade. Never share Telegram session files or access credentials. See the [data and migration guide](docs/json-persistence.md) (Simplified Chinese).

## License

[MIT](LICENSE)
