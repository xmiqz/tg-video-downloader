<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG 视频下载器">

# TG 视频下载器

**搜索、批量下载、持续整理 Telegram 视频。**

[English](README.en.md) · **简体中文** · [日本語](README.ja.md)

[稳定版下载](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [3.1 RC](https://github.com/xmiqz/tg-video-downloader/releases/tag/v3.1.0-rc.3) · [容器镜像](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [更新日志](CHANGELOG.md)

</div>

## 3.2 开发版

[本地任务控制台](docs/control-plane.md)通过 `--agent` 提供命令行与三语交互菜单。支持分页、增量记录、并发策略和带回执的续传。任务 JSON 仍是恢复依据，SQLite 存储本地索引、策略和回执。登录后可在本机搜索频道、按序号选择视频并创建下载任务，桌面版可指定已验证的 SMB 目标。

在设置的「服务版本」中点击「检查更新」，服务端会向 GitHub 查询最新正式版，并与当前服务版本比较。检查不会下载或安装程序。

Windows 可从系统菜单最小化到托盘。右键单击托盘图标可查看当前任务数、处理中和已暂停的视频数。便携程序可用[离线校验、更新和回滚](docs/portable-update.md)。[平台说明](docs/platforms.md)涵盖 Linux DEB、macOS 薄客户端、Android 手机、平板与 TV 配对，以及 DSM SPK 和 fnOS FPK。

DSM 7.2 起默认由套件注册同源桌面路径 `/app/TVD/`，复用 DSM 的域名、端口和证书。移动端仍可直连 HTTP 8787。DSM 7.0/7.1 兼容包依赖 Web Station 和额外的 HTTPS 8788 端口。

在「新建下载」中按需加载视频封面，分别控制相似视频和疑似重复的合并。可以手动合并、拆分、恢复与选择实际下载的来源。在结果列表内筛选、排序、预览名称，再选择本机目录或已验证的 Windows SMB3 连接。

返回列表和刷新页面会保留有效的选择。Windows 桌面版还可主动「保留选择」24 小时。重启后点「恢复上次选择」，重新搜索并核对未变化的条目。不会自动下载。下载舞台支持查看最近 30 秒的速度历史。[媒体信息与补帧副本](docs/media.md)适用于本地已完成的视频。

本分支独立开发，安装包尚未正式签名或发布。公开下载链接仍指向已发布版本。

Windows 图形版可用 `--data-dir "本机数据目录的绝对路径"` 打开已有目录。先退出其他实例。登录凭据留在该目录，授权有效时可以继续使用。终端版运行 `--version` 可查看程序版本与构建号。

## 下载舞台

来源账号、任务、目标存储在同一舞台展示。按账号分组查看下载，展开任务查看单条进度；弦随实际传输状态运动，速度和任务状态使用不同颜色。支持降低舞台效果。

**桌面**

<img src="docs/images/v3.2/desktop-stage.gif" width="859" alt="桌面舞台动态示例">

<table>
<tr><th>平板</th><th>手机</th></tr>
<tr><td><img src="docs/images/v3.2/tablet-stage.gif" width="652" alt="平板舞台动态示例"></td><td><img src="docs/images/v3.2/phone-stage.gif" width="346" alt="手机舞台动态示例"></td></tr>
</table>

以上动图使用本版英文界面和示例任务，展示桌面、平板和手机宽度下的下载舞台。[历史版本截图](docs/screenshot-archive.md)

<details>
<summary>对照 3.1 RC3 的下载舞台</summary>

[桌面](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/desktop-stage.gif) · [平板](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/tablet-stage.gif) · [手机](https://raw.githubusercontent.com/xmiqz/tg-video-downloader/0aec2f33a2a2d800c4e9d98b7689c0ab1433f120/docs/images/v3.1/phone-stage.gif)

</details>

## 功能

- **搜索与筛选**：频道、链接、关键词、正则表达式、日期、时长、大小及来源；预览并选择视频。
- **批量下载**：多账号、并发传输、单任务及单条进度、暂停、继续、跳过、取消与重试；断点数据有效时可续传。
- **任务库**：最近任务、搜索与筛选、排序、分页、跨页选择、独立任务编辑、文件及视频详情、元数据导入/导出；对频道扫新或追加。
- **智能命名**：可预览及选择待重命名条目，不选择时保留原文件名。
- **存储**：默认保存或自定义目录；Windows 图形版可添加和管理 SMB3 共享连接，浏览共享目录及按频道名创建可编辑的下载目录。
- **界面与账号**：桌面、平板、手机响应式布局，简体中文、英语、日语；四种外观（液态玻璃实时取景仅 Windows），每日壁纸、主号/小号管理与账号选择。

## 安装与开始

| 平台 | 入口 |
| --- | --- |
| Windows x64 / ARM64 | 图形版 `TGVideoDownloader.exe` / `TGVideoDownloader_ARM64.exe`，需 WebView2 Runtime；终端版 `TGVideoDownloader_TUI.exe` / `TGVideoDownloader_TUI_ARM64.exe`。 |
| Linux x64 / ARM64 | 终端版 `TGVideoDownloader_linux_x64` / `TGVideoDownloader_linux_arm64`，下载后赋予可执行权限。 |
| macOS Intel / Apple silicon | 终端版 `TGVideoDownloader_mac_x64` / `TGVideoDownloader_mac_arm64`，及对应 `.command` 启动器。 |
| 电脑、平板、手机浏览器 | 访问自己部署的 TVD 服务；使用 Linux amd64/arm64 Docker 镜像，可在兼容 NAS 上运行。 |

从 [Releases](https://github.com/xmiqz/tg-video-downloader/releases) 选择稳定版或 RC。启动后登录 Telegram（图形/Web 支持扫码或手机号，当前终端按交互菜单登录），进入新建下载，搜索、选择并添加任务。账号和界面选项位于设置；下载中和任务库分别处理当前任务和历史任务。

## Docker / NAS

使用 [compose.yaml](https://github.com/xmiqz/tg-video-downloader/blob/v3.0.2/compose.yaml)，默认正式版；可通过环境变量选择镜像。

| 标签 | 说明 |
| --- | --- |
| `latest` / `stable` | 正式版跟踪标签 |
| `rc` | 预发布跟踪标签 |
| `v3.1.0-rc.3` | 3.1 固定预发布版本 |
| `v3.0.2` | 3.0.2 固定正式版本 |

~~~sh
# 正式版部署（从 compose.yaml 所在目录）
export TGVD_IMAGE=ghcr.io/xmiqz/tg-video-downloader:latest
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
~~~

预发布体验时，将 `TGVD_IMAGE` 改为 `ghcr.io/xmiqz/tg-video-downloader:rc` 或固定 RC 版本。若与现有实例并行，应使用不同 Compose 项目、容器名称、端口及独立数据目录。

通过可信网络访问宿主机的 8787 端口。首次打开 Web 界面按提示设置管理员密码；Web 登录与 Telegram 登录相互独立。请勿公开设置凭据、会话、访问令牌或把默认 HTTP 端口直接暴露到互联网。

### 存储和 SMB

| 配置 | 说明 |
| --- | --- |
| `TGVD_IMAGE` | 镜像及标签 |
| `TGDL_PORT` | 宿主机端口，默认 8787 |
| `TGVD_DATA_DIR` | 可指定宿主机绝对目录映射到 `/data`；默认使用命名卷。绑定目录须允许容器 UID/GID 10001:10001 写入。 |

Docker 下载写至运行服务的宿主机，不写入正在访问页面的手机。容器版使用 NAS/宿主机已挂载并允许访问的目录；3.1 的直接添加 SMB、连接保存、目录选择器仅 Windows 图形版支持，不提供 Web 跨 NAS 添加 SMB。

Windows 添加 SMB 时在系统原生连接窗口确认目标并输入账号凭据，以已验证的 SMB3 连接作为保存位置；不支持匿名、SMB1 或 DFS 跳转。移除连接不删除共享文件。不要向不信任的服务器提交凭据。

### 数据和升级

任务、配置、会话及断点状态保存于数据目录；容器默认为 `/data`，下载默认为 `/data/downloads`。Windows 便携版在程序旁保存本地数据。一个数据目录只允许一个运行实例使用。升级前停止程序、备份数据及额外下载路径，保留原镜像；升级时沿用同一挂载，并检查 `/healthz`。不要在普通更新或回滚时执行 `docker compose down -v`。任务导出是元数据，不是视频或完整备份。[数据与迁移](docs/json-persistence.md)

## 反馈与开发

[质量检查](docs/quality-checks.md) · [使用说明](docs/使用说明.md) · [桌面构建](docs/desktop-build-locks.md) · [容器构建](docs/container-build-locks.md) · [问题反馈](https://github.com/xmiqz/tg-video-downloader/issues)（请附版本、平台、复现步骤，移除私人路径、链接与账号信息）。

[MIT](LICENSE) · 仅下载你有权访问和保存的内容，遵守 [Telegram 服务条款](https://telegram.org/tos) 与适用法律。
