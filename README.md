<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG Video Downloader logo">

# TG Video Downloader

**Find the videos you want. Queue them once. Pick up where you left off.**

Search, download, and organize Telegram videos in batches, on your own computer or a compatible server.

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

**[Download](https://github.com/xmiqz/tg-video-downloader/releases/latest)** · [Container images](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [Changelog](CHANGELOG.md)

</div>

## What TVD does

| | |
| :-- | :-- |
| **Find the right clips** | Search a channel or open a Telegram link. Narrow results by keyword, date, size, and source; preview them before adding to the queue. |
| **Queue, pause, and resume** | Download files in parallel, resume interrupted downloads from saved progress, and retry individual failures without restarting the entire batch. |
| **Keep a growing library organized** | Scan for new items without re-adding known videos, preview and apply readable filenames, and import or export task metadata. |
| **Choose the account for each task** | Select a configured Telegram account or leave account selection on automatic. |
| **Run it where your files live** | Use the Windows desktop app or the terminal. Run the browser interface on a compatible Linux host or NAS and reach it from a desktop, tablet, or phone. |

## Choose your version

| Platform | Release file | Where to start |
| :-- | :-- | :-- |
| Windows x64 / ARM64 | `TGVideoDownloader.exe`, `TGVideoDownloader_TUI.exe` (x64)<br>`TGVideoDownloader_ARM64.exe`, `TGVideoDownloader_TUI_ARM64.exe` (ARM64) | In [Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest), choose the graphical app or the terminal build for your architecture. The graphical app requires WebView2 Runtime. |
| Linux x64 / ARM64 | `TGVideoDownloader_linux_x64`, `TGVideoDownloader_linux_arm64` | Choose the Linux command-line build in Releases. On Linux, make the downloaded file executable before running it. |
| macOS Intel / Apple silicon | `TGVideoDownloader_mac_x64` (Intel), `TGVideoDownloader_mac_arm64` (Apple silicon) | Choose the matching macOS command-line build in Releases; a matching `.command` launcher is also provided. |
| Browser on desktop, tablet, or phone | Use the server URL | Open your configured TVD server. The [container image](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) targets Linux amd64 / arm64. NAS and router-class devices are only options if the device supports that container runtime and architecture and has enough storage and memory. |

## Quick start

1. **Open TVD.** Launch the desktop or terminal build, or open your configured browser instance.
2. **Sign in to Telegram.** The graphical and browser interfaces offer QR or phone-number sign-in; the terminal guides you through phone-number sign-in. If your account has Telegram two-step verification, enter its password when prompted.
3. **Set up a batch.** In the graphical or browser interface, open **New download**, enter a channel or link, filter and preview the results, then select videos and a destination. In the terminal, follow the interactive menu.
4. **Manage the queue.** Watch progress in **Downloads**. In **Task library**, continue an interrupted task or retry failed items. To change the interface language, go to **Settings → Interface language**. The choice applies to this browser or client, not the server.

## Interface previews

Earlier screenshots illustrate the responsive Downloads view with sample data; the exact interface can vary by version.

<img src="docs/images/hero-dashboard.png" width="880" alt="Desktop Downloads view with the download stage and per-file progress">

[Tablet layout](docs/images/widths/834-active.png) · [Phone layout](docs/images/widths/390-active.png)

Appearance examples: [Dark](docs/images/theme-dark.png) · [Light](docs/images/theme-light.png) · [Daily wallpaper](docs/images/theme-bing.png) · [Liquid Glass](docs/images/theme-liquid.png)

Folder picker: [Desktop](docs/images/task-edit-folder.png) · [Phone](docs/images/mobile/task-edit-folder.png)

## What changed in 3.0.1

- The web interface offers English, Simplified Chinese, and Japanese, with an option to follow the system language.
- An ordinary refresh after upgrading from 3.0.0 loads the new web assets instead of mixing them with the old scripts and styles.
- Continuing a saved task or retrying a failed item shows that work is in progress; if the retry fails, the app says so and lets you try again.
- If Telegram returns a Premium rate-limit wait while downloading or loading messages for a saved task, TVD respects that wait without using up ordinary network retries.

See the [3.0.1 release notes](release-notes/v3.0.1.md) (Simplified Chinese).

## Data, upgrades, and privacy

- Task lists and resume checkpoints are stored locally as files. A task export contains metadata, not the videos or a full copy of their download state.
- When using the browser version, downloads are written on the machine running TVD, not the phone or computer displaying the page. Check the save destination in the task or settings.
- When upgrading from 3.0.0, keep your existing data directory. Shut down TVD before backing it up or copying it to another machine, and confirm the download paths afterward. No database migration is needed for 3.0.1.
- Treat Telegram session files and sign-in credentials as private. Leave them, along with private deployment details, out of screenshots, logs, and public issue reports.

See the [data, backup, and migration guide](docs/json-persistence.md) (Simplified Chinese).

## Development and feedback

- [Desktop build guide](docs/desktop-build-locks.md) · [Container build guide](docs/container-build-locks.md) · [Quality checks](docs/quality-checks.md) (Simplified Chinese)
- [Report a problem](https://github.com/xmiqz/tg-video-downloader/issues) with the TVD version, platform, and steps to reproduce it. Remove private links, paths, and credentials first.

## License and responsible use

[MIT](LICENSE). Download only content you are authorized to access, and follow the [Telegram Terms of Service](https://telegram.org/tos) and applicable law.
