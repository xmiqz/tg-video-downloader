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

## Docker and NAS

The [official image](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) provides the same web interface for Linux `amd64` and `arm64`. A home server, NAS, or router-class device can host it if it supports the matching Linux containers, Docker Compose, and writable storage with enough free space. This does not imply support for every device or for 32-bit ARM.

### Start with Docker Compose

Download [compose.yaml](https://github.com/xmiqz/tg-video-downloader/blob/v3.0.2/compose.yaml) for this version. From the directory containing it, run:

```sh
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

Open `http://localhost:8787/` on the Docker host, or use its trusted network address from a different device. On first use, the web app asks you to set an administrator password. If prompted for a one-time setup token, read it **locally** as the server directs; never paste the token, its file, or the output into an issue or screenshot. The web administrator login and the Telegram account login are separate. Prefer a trusted network or an HTTPS endpoint that you administer rather than exposing the default HTTP port to the Internet.

### Storage and configuration

| Compose setting | What it controls |
| :-- | :-- |
| `TGVD_IMAGE` | Image and tag; the supplied file pins `v3.0.2`. Keep a known-good tag for rollback rather than assuming `latest` is unchanged. |
| `TGDL_PORT` | Host port (default `8787`); change this if the host port is already in use. |
| `TGVD_DATA_DIR` | Optional absolute host directory mapped to `/data`. Leave it unset to use the named volume. A bind-mounted directory must be writable by container UID/GID `10001:10001`. |

Tasks, settings and sessions persist in `/data`, with downloads under `/data/downloads` by default. The browser controls the host; opening it on a phone does not move the download to that phone. Use one running instance per data location. To update, stop the current container, back up the volume or bind mount and any separate media locations, select the new image tag, pull and recreate it with the **same** data mapping. Check `docker compose ps` and `/healthz` for health and the expected build. If necessary, restore the prior image tag and its matching backup. Do not use `docker compose down -v` for an ordinary upgrade or rollback.

## Everyday workflows

| Goal | Where to do it |
| :-- | :-- |
| Find specific videos | In **New download**, combine a phrase, keywords, or a regular expression with date, size, and source filters; preview before adding. |
| Recover an interrupted batch | In **Task library**, continue the existing task; use **Downloads** to see per-file progress, pause, or retry a failure. An intact checkpoint allows eligible files to resume from saved progress. |
| Keep a channel current | Scan for new items to create a new task without altering the originals, or append to an existing task from its editor. |
| Organize filenames and folders | Preview suggested names before applying them; check the destination before starting and use the task editor to change it. |
| Switch accounts or appearance | Manage Telegram accounts and set the interface language or appearance in **Settings**. Choose an account per task or leave it on automatic. |

## 3.1 changes (release candidate)

3.1 focuses on organizing and monitoring downloads across desktop, tablet, and phone. The following is the candidate scope, not a statement that final acceptance or stable release has been completed.

- Task library and standalone task editor: lists and search/filter controls, pagination and cross-page selection, file details, sorting, and consistent controls across screen sizes.
- Downloads: grouped per-task progress, independent sorting within groups, and direct navigation from recently active tasks.
- Download overview (Stage): live source–task–destination information, account and storage status where available, and a setting to reduce visual effects.
- New download: date and duration filters, naming preview and controls, default and custom-save destinations. Server-side and desktop storage are separate.
- Presentation and sign-in: English, Simplified Chinese and Japanese; responsive shared navigation and consistent login/account-selection controls.

The Windows desktop SMB path uses an explicitly selected ordinary SMB 3.1.1 share, with address confirmation and credentials entered in a trusted native dialog. The connection requires signing and encryption, and does not follow DFS referrals or downgrade to SMB1, anonymous or unprotected access. Saved connections belong to the Windows user; the intended destination and actual read-back must be verified. See the [SMB validation and release gates](docs/smb-runtime-gates.md).

[3.1 candidate release notes](release-notes/v3.1.0-rc.1.en.md). Final release acceptance is incomplete; independent network/storage and real-device acceptance must not be inferred from candidate or fixture results. 3.1.1 duplicate/merge and media-processing features (including frame interpolation), and 3.2 new native platform clients and NAS application packages, are not included in this candidate.

The RC introduces a redesigned task and download experience plus an optional Windows desktop SMB3 destination. In Settings, enter the server and share, confirm the address in the native dialog and connect. Select a saved share for a new download only when you intend to write to it. Removing a saved connection does not remove shared files. The stable Docker instructions above remain on the last stable release; use a separate test installation and an explicit RC tag for previews.

## Interface previews

Historical screenshots of the v3.0.2 task library in English, using synthetic task records. These are not screenshots of the 3.1 candidate.

<p align="center"><img src="docs/images/v3.0.2/desktop-downloads.png" width="900" alt="Desktop"></p>

<table>
<tr><th>Tablet</th><th>Phone</th></tr>
<tr>
<td><img src="docs/images/v3.0.2/tablet-downloads.png" width="420" alt="Tablet"></td>
<td><img src="docs/images/v3.0.2/phone-downloads.png" width="240" alt="Phone"></td>
</tr>
</table>

[Historical screenshots](docs/screenshot-archive.md)

## What changed in 3.0.2

Opening an existing file from the task editor streams only the requested bytes. Slow NAS mounts no longer block the web event loop during lookup and reads. [Release notes](release-notes/v3.0.2.en.md)

## What changed in 3.0.1

- The web interface offers English, Simplified Chinese, and Japanese, with an option to follow the system language.
- An ordinary refresh after upgrading from 3.0.0 loads the new web assets instead of mixing them with the old scripts and styles.
- Continuing a saved task or retrying a failed item shows that work is in progress; if the retry fails, the app says so and lets you try again.
- If Telegram returns a Premium rate-limit wait while downloading or loading messages for a saved task, TVD respects that wait without using up ordinary network retries.

See the [3.0.1 release notes](release-notes/v3.0.1.en.md).

## Data, upgrades, and privacy

- Task lists and resume checkpoints are stored locally as files. A task export contains metadata, not the videos or a full copy of their download state.
- When using the browser version, downloads are written on the machine running TVD, not the phone or computer displaying the page. Check the save destination in the task or settings.
- When upgrading from 3.0.0, keep your existing data directory. Shut down TVD before backing it up or copying it to another machine, and confirm the download paths afterward. No database migration is needed for 3.0.1.
- Treat Telegram session files and sign-in credentials as private. Leave them, along with private deployment details, out of screenshots, logs, and public issue reports.

See the [data, backup, and migration guide](docs/json-persistence.en.md).

## Development and feedback

- [Desktop build guide](docs/desktop-build-locks.en.md) · [Container build guide](docs/container-build-locks.en.md) · [Quality checks](docs/quality-checks.en.md)
- [Report a problem](https://github.com/xmiqz/tg-video-downloader/issues) with the TVD version, platform, and steps to reproduce it. Remove private links, paths, and credentials first.

## License and responsible use

[MIT](LICENSE). Download only content you are authorized to access, and follow the [Telegram Terms of Service](https://telegram.org/tos) and applicable law.
