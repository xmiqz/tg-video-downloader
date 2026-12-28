<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG 视频下载器">

# TG 视频下载器

**搜索、批量下载、持续整理 Telegram 视频。**

[English](README.en.md) · **简体中文** · [日本語](README.ja.md)

[稳定版下载](https://github.com/xmiqz/tg-video-downloader/releases/latest) · [3.1 RC](https://github.com/xmiqz/tg-video-downloader/releases/tag/v3.1.0-rc.3) · [容器镜像](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [更新日志](CHANGELOG.md)

</div>

## 下载舞台

来源账号、任务、目标存储在同一舞台展示。按账号分组查看下载，展开任务查看单条进度；弦随实际传输状态运动，速度和任务状态使用不同颜色。支持降低舞台效果。

**桌面**

<img src="docs/images/v3.1/desktop-stage.gif" width="859" alt="桌面舞台动态示例">

<table>
<tr><th>平板</th><th>手机</th></tr>
<tr><td><img src="docs/images/v3.1/tablet-stage.gif" width="652" alt="平板舞台动态示例"></td><td><img src="docs/images/v3.1/phone-stage.gif" width="346" alt="手机舞台动态示例"></td></tr>
</table>

以上动图为应用界面的示例任务。[历史版本截图](docs/screenshot-archive.md)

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

## 版本规划

- **3.1**：新一代任务库、舞台、三端交互与 Windows SMB。
- **3.1.1**：Docker/Web SMB 直连、去重和媒体处理等改进。
- **3.2**：完整智能体 CLI/TUI 控制、终端三语、多平台客户端、原生 NAS 应用封装。

3.1 的当前预发布候选为 v3.1.0-rc.3，此前 rc.1 与 rc.2 均未完成完整桌面端发布。后续版本功能不属于当前 RC，预发布不替代稳定版。

## 反馈与开发

[使用说明](docs/使用说明.md) · [桌面构建](docs/desktop-build-locks.md) · [容器构建](docs/container-build-locks.md) · [问题反馈](https://github.com/xmiqz/tg-video-downloader/issues)（请附版本、平台、复现步骤，移除私人路径、链接与账号信息）。

[MIT](LICENSE) · 仅下载你有权访问和保存的内容，遵守 [Telegram 服务条款](https://telegram.org/tos) 与适用法律。

## 工作原理

TVD 由三层组成：

1. **下载引擎与服务端**：负责 Telegram 登录、频道搜索、媒体读取、任务状态、断点续传和存储写入。
2. **Web 界面**：位于 `web/`，是桌面 WebView、NAS 浏览器、平板和手机共用的响应式界面。
3. **桌面壳与终端入口**：`gui.py` / `wv2_*.py` 提供 Windows 图形版，`tg_video_dl.py` 提供 Linux、macOS 和 Windows TUI/CLI。

同一数据目录只能由一个实例使用。浏览器、桌面壳和容器只是不同的入口，不会自动共享登录状态或下载目录。

## 项目目录

公开仓库只保留可运行产品所需的源码、资源、构建入口、依赖锁、CI、正式文档和许可证：

| 路径 | 内容 |
| --- | --- |
| `web/` | Web 界面、响应式布局、主题、舞台和交互逻辑 |
| `docs/` | 当前使用说明、部署、迁移、构建锁和脱敏演示图 |
| `build/`、`lib/` | 桌面打包资源与平台运行库 |
| `release-notes/` | 各版本正式发布说明 |
| `.github/workflows/` | CI、质量门禁、桌面构建和容器发布 |
| 根目录 Python 入口 | 服务、桌面壳、TUI 和下载引擎的运行入口，不能当作测试脚本删除 |
| `requirements-*.txt` | 与构建/运行入口绑定的依赖声明和锁文件 |

测试执行记录、夹具、截图原件、日志、私有 NAS 手册和 QA 归档不进入公开 Git 历史。

## 分支与版本

长期分支固定为：

- `main`：稳定正式版。
- `release/3.1`：3.1 RC 和冻结修复。
- `develop/3.1.1`：3.1.1 开发。
- `develop/3.2`：3.2 开发。

短期功能分支只通过 PR 合并，合并后清理。RC 不直接进入 `main`；只有同一 Git SHA 通过本版全部门禁后才创建正式 Tag。

## 从源码开发

```bash
# 后端测试
python -m pytest -q

# 前端测试
node --test "tests/js/*.test.mjs"

# Windows 桌面包
python build.py dist

# 检查容器配置
docker compose config
```

正式候选还必须绑定源码 SHA、构建号、依赖锁和发布说明。Docker 候选需要分别核对 `linux/amd64` 与 `linux/arm64`，不能把 QEMU 结果写成原生硬件验证。

## 更新、备份与回滚

1. 记录当前版本、镜像 Tag、源码 SHA 和数据目录。
2. 停止旧实例，备份数据目录和额外下载路径。
3. 使用同一挂载启动新版本，检查 `/healthz`、版本号、任务列表和写入权限。
4. 失败时保留旧镜像和备份，恢复原 Tag 与原挂载。
5. 普通升级或回滚不要执行 `docker compose down -v`，不要删除数据卷。

任务导出只包含任务元数据，不等于视频备份或完整数据备份。

## 常见问题

- **页面能打开但下载目录不可写**：检查宿主目录是否允许容器 UID/GID `10001:10001` 写入。
- **Windows 看不到 SMB 目录**：先在可信网络中验证 SMB3 共享、凭据和路径；不使用匿名、SMB1 或 DFS 跳转。
- **手机上点下载但文件不在手机**：文件写入运行 TVD 的主机或 NAS，不写入浏览器所在设备。
- **升级后任务消失**：先确认是否更换了数据挂载或 Compose 项目，不要先删除旧卷。
- **需要报告问题**：提供版本、平台、复现步骤和脱敏日志，不要上传账号、会话、二维码、内网地址或真实任务文件。

## 安全边界

只下载你有权访问和保存的内容。不要公开 Telegram 会话、密码、Token、二维码、真实任务、NAS 内网信息或用户目录。SMB 凭据只提交给你信任的目标服务器。
