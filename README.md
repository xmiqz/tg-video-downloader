<div align="center">

<img src="web/assets/xian-icon.svg" width="112" alt="TG 视频下载器">

# TG 视频下载器

### 把 Telegram 频道视频，整理成你自己的本地媒体库。

批量搜索、筛选、下载、续传和命名，一套界面完成。<br>
v2.7：扫新逻辑库跨分片去重 · 每日壁纸透明玻璃舞台 · TUI 登录修复。<br>
Windows 原生桌面、浏览器 / NAS 与命令行，使用同一套任务数据。

[![Release](https://img.shields.io/github/v/release/xmiqz/tg-video-downloader?label=release&color=111111)](https://github.com/xmiqz/tg-video-downloader/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/xmiqz/tg-video-downloader/total?label=downloads&color=111111)](https://github.com/xmiqz/tg-video-downloader/releases)
[![Stars](https://img.shields.io/github/stars/xmiqz/tg-video-downloader?style=flat&color=111111)](https://github.com/xmiqz/tg-video-downloader/stargazers)
[![License](https://img.shields.io/badge/license-MIT-111111)](LICENSE)<br>
![Windows](https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-FCC624?logo=linux&logoColor=black)
![macOS](https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

**[下载](https://github.com/xmiqz/tg-video-downloader/releases/latest)** · **[快速开始](#快速开始)** · **[Docker 部署](#docker--nas)** · **[NAS 部署](./docs/docker-nas.md)** · **[常见问题](#常见问题)**

<br>

> **v2.7.2 下载舞台更新**
> - 账号池“空闲”按任务快照实时统计，与任务实际下载状态保持一致。
> - 下载中舞台任务舱、状态带与任务组头显示“已下载 / 总大小”。
> - 窄屏状态带隐藏体积项，舞台画布仍保留大小显示。

<img src="docs/images/v2.7/wallpaper/desktop/active-dark.png" width="920" alt="TG 视频下载器 v2.7.0：每日壁纸下的下载中舞台">

> **v2.7.1 稳定性更新**
> - 分片停滞采用 1 / 3 / 6 秒退避与抖动，收到字节后计数清零。
> - 120 秒内 3 次可重试失败触发任务级自动恢复，最多 3 轮。
> - 错误提示统一为友好文案，下载页可查看任务健康条与技术细节。
> - 扫新 / 搜索部分失败时保留已找到的结果。

</div>

> **v2.7.0 重点**
> - 扫新按频道逻辑库跨分片去重，预填独立新任务，旧任务保持不变。
> - 每日壁纸舞台改为透明玻璃，亮度统一判定，无滤镜时回退实底。
> - TUI 登录修复：已有授权会话直接复用，不再误触发发送验证码。

<br>

## 它解决什么问题

Telegram 频道的视频通常散落在消息、相册和转发内容里。临时下载一两条不难；真正麻烦的是从一个频道里找出想要的内容、排好队列、处理失败、重启后续传，并把文件按可读的名字放好。

它不是“把链接丢进去”的单次下载器，而是把 **找素材 → 排队 → 下载 → 命名归档** 做成一条可恢复的流水线：

- **搜得到，才下得准**：频道内搜索支持精确短语、全部词 / 任一词、模糊与正则，叠加日期、体积、评论区与引用文本命中；先把范围缩小再勾选，不用翻几千条消息碰运气。
- **一次选，批量跑**：1–8 路任务并发，单视频按 8 MB 分片并行；暂停、继续、跳过、重试都按条目生效，单条失败不会拖垮整批。
- **断了能接上**：任务与断点落盘，关机、断网、重启后从已完成分片继续；失败条目可单独重试，不必整批重来。
- **下完就是能用的文件名**：从命中的那句话生成可读文件名，提供窄 / 宽上下文两档，逐条预览、批量应用，也能一键还原原名。
- **多账号会自己分流**：主号与小号统一管理，任务可选主号、小号或自动；遇到限流按账号切换或等待，不把整批卡死。
- **一套数据，三端共用**：Windows 原生、浏览器 / NAS、命令行使用同一任务 JSON 格式；单实例写入，换机须停机复制并核对下载目录，见 [JSON 查看、备份与迁移](./docs/json-persistence.md)。

## 功能

| | |
| :-- | :-- |
| **频道批量扫描** | 输入频道名或 `t.me` 链接，按关键词与条件筛选后勾选视频。支持超过 1 GB 的大文件。 |
| **高级筛选** | 精确短语、全部词、任一词、模糊匹配、正则；体积上下限、日期范围、频道 / 评论区范围、排序与结果上限。 |
| **多路并发** | 1–8 路任务并发；单视频内部按 8 MB 分片并行下载。 |
| **断点续传** | 关机、关窗口或网络中断后继续未完成任务，已完成分片不重下。 |
| **失败可恢复** | 按错误类型自动重试，FloodWait 倒计时，单条失败可重试或移除；任务级熔断可自动恢复。 |
| **智能重命名** | 从搜索命中句生成可读文件名，下载完成即命名；编辑页可预览、批量应用或还原原名。 |
| **扫新（跨分片去重）** | 按频道逻辑库跨分片去重；整组水位预填新任务，旧任务不变。 |
| **追加扫描 / 追加视频** | 编辑页“追加扫描”按水位并入本任务；TUI“追加视频”去重并推进水位。 |
| **任务整理** | 暂停 / 继续、任务折叠、编辑保存目录、导入导出任务元数据。 |
| **壁纸玻璃舞台** | 每日壁纸下舞台透明玻璃，亮度统一判定，无滤镜回退实底。 |
| **每日壁纸** | Bing 每日一图缓存到本地；可保存历史、选择旧图或上传自己的背景。 |
| **多账号** | 主号与小号统一管理，任务可选择主号、小号或自动调度。 |
| **桌面与 Web** | Windows 原生 WebView2 界面；Linux / NAS 通过浏览器访问同一套 UI。 |

## 界面

### 桌面端（v2.7.0 每日壁纸矩阵）

桌面 1440×900，暗 / 亮壁纸各一档；任务库、下载中、设置三页保持同一套玻璃语言。

<table>
<tr>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/tasks-dark.png" alt="任务库 · 暗色壁纸"></td>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/tasks-bright.png" alt="任务库 · 亮色壁纸"></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/active-dark.png" alt="下载中 · 暗色壁纸"></td>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/active-bright.png" alt="下载中 · 亮色壁纸"></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/settings-dark.png" alt="设置 · 暗色壁纸"></td>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/settings-bright.png" alt="设置 · 亮色壁纸"></td>
</tr>
</table>

### 任务编辑

<table>
<tr>
<td width="50%"><img src="docs/images/task-edit.png" alt="任务编辑"></td>
<td width="50%"><img src="docs/images/task-edit-folder.png" alt="任务编辑 · 目录选择"></td>
</tr>
</table>

<p align="center">
<img src="docs/images/login.png" width="920" alt="登录弹层">
</p>

### 四种外观

以下为外观对照：静态暗、静态亮与液态玻璃沿用既有参考图；每日壁纸使用 v2.7.0 实机截图。
液态玻璃取「新建下载 · 选择视频」页，
以便看清实时采样窗口后方画面形成的磨砂玻璃效果。每日壁纸跟随 Bing 每日一图，也可保存历史壁纸或上传自己的背景。

<table>
<tr>
<td width="50%"><img src="docs/images/theme-dark.png" alt="静态暗"></td>
<td width="50%"><img src="docs/images/theme-light.png" alt="静态亮"></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/v2.7/wallpaper/desktop/active-dark.png" alt="每日壁纸 · v2.7 透明玻璃舞台"></td>
<td width="50%"><img src="docs/images/theme-liquid.png" alt="液态玻璃（新建下载 · 选择视频页）"></td>
</tr>
</table>

### 移动端

同一套界面会在窄屏自动切换为底部导航，下载、任务库、设置和编辑功能保持一致。

<table>
<tr>
<td width="25%"><img src="docs/images/mobile/task-library.png" alt="移动端任务库"></td>
<td width="25%"><img src="docs/images/mobile/settings.png" alt="移动端设置"></td>
<td width="25%"><img src="docs/images/mobile/new-download.png" alt="移动端新建下载"></td>
<td width="25%"><img src="docs/images/mobile/new-download-results.png" alt="移动端选择视频"></td>
</tr>
<tr>
<td width="25%"><img src="docs/images/mobile/hero-dashboard.png" alt="移动端下载中"></td>
<td width="25%"><img src="docs/images/mobile/login.png" alt="移动端登录"></td>
<td width="25%"><img src="docs/images/mobile/task-edit.png" alt="移动端任务编辑"></td>
<td width="25%"><img src="docs/images/mobile/task-edit-folder.png" alt="移动端编辑任务 · 目录选择"></td>
</tr>
</table>

> 移动端原有布局截图保留；v2.7.0 每日壁纸暗 / 亮矩阵（390×844）见 [使用说明 · 截图规格](./docs/使用说明.md#10-截图规格与来源)。

## 快速开始

### 1 · 下载

到 **[Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest)** 选择对应平台。GitHub 资产名使用英文，中文说明见文件标签。

| 平台 | 文件 | 形态 |
| :-- | :-- | :-- |
| Windows x64 | `TGVideoDownloader.exe` | 图形界面 |
| Windows x64 | `TGVideoDownloader_TUI.exe` | 终端界面 |
| Windows ARM64 | `TGVideoDownloader_ARM64.exe` | 图形界面 |
| Windows ARM64 | `TGVideoDownloader_TUI_ARM64.exe` | 终端界面 |
| Linux x64 / ARM64 | `TGVideoDownloader_linux_*` | 命令行 |
| macOS Intel / Apple Silicon | `TGVideoDownloader_mac_*` | 命令行，附 `.command` 启动器 |
| Docker | `ghcr.io/xmiqz/tg-video-downloader` | 浏览器界面，amd64 / arm64 |

Windows 图形界面需要 WebView2 Runtime；Windows 11 已预装，Windows 10 多数设备已随更新安装。程序未做代码签名，SmartScreen 可能提示“未知发布者”。

### 2 · 登录 Telegram

首次连接 Telegram 推荐使用**扫码登录**：在手机 Telegram 的“已登录设备”中扫码确认，无需等待短信或 App 推送。若账号启用了两步验证，扫码后仍需输入两步密码。也可以改用手机号验证码；Telegram 会决定验证码投递渠道，登录界面会显示本次渠道，不再写死为 Telegram App。

程序内置 Telegram 公开客户端凭证，通常无需自己申请。若内置凭证不可用，可按提示到 [my.telegram.org/apps](https://my.telegram.org/apps) 创建自己的 `api_id` / `api_hash`。

### 3 · 新建下载

进入 **新建下载**，输入频道用户名或链接，设置关键词、数量与筛选条件。预览结果后勾选需要的视频，设置保存目录与并发数，开始下载。

下载中的任务会出现在 **下载中**：可以查看总体进度、每条视频速度、剩余时间、并发槽位，也可以暂停、重试、取消或打开已完成文件。

### 4 · 数据保存在哪里

桌面与命令行版本默认在程序同级的 `TG视频下载器数据/` 中保存：

```text
TG视频下载器数据/
├── tg_config.json       # 下载目录、外观、账号偏好
├── auth.json            # Web 管理员密码哈希
├── tg_session.session   # Telegram 登录会话
├── tasks/               # 任务清单与断点信息
└── downloads/           # 默认下载目录
```

把整个目录随程序一起迁移，就能保留任务、设置和登录状态。`.session` 等同于登录凭证，不要分享给他人。

## Docker / NAS

镜像地址为 `ghcr.io/xmiqz/tg-video-downloader`，支持 `linux/amd64` 与 `linux/arm64`。
镜像内已写入版本号与 7 位构建 SHA，`/healthz` 可直接核对；Compose 不再用空环境变量覆盖它们。

| 标签 | 用途 |
| :-- | :-- |
| `v2.7.2` | 固定版本，生产推荐 |
| `stable` | 稳定通道移动标签，后续发布更新 |
| `latest` | 最新正式版别名 |

> `stable` / `latest` 由正式发布工作流维护，始终指向最近一个非 prerelease 版本。

### 在线 Compose

优先使用 jsDelivr（部分网络无法访问 `raw.githubusercontent.com`）：

```bash
mkdir -p /volume1/docker/tg-video-downloader/data
sudo chown -R 10001:10001 /volume1/docker/tg-video-downloader/data
TGVD_DATA_DIR=/volume1/docker/tg-video-downloader/data \
  docker compose -p tg-video-downloader -f https://cdn.jsdelivr.net/gh/xmiqz/tg-video-downloader@v2.7.2/compose.yaml up -d
docker compose -p tg-video-downloader -f https://cdn.jsdelivr.net/gh/xmiqz/tg-video-downloader@v2.7.2/compose.yaml ps
```

群晖 / 飞牛的目录、GUI 项目、SSH compose、权限修正、反代与常见错误见 [Docker / NAS 部署手册](./docs/docker-nas.md)。发布后升级与验收见 [NAS 部署与测试规范手册](./docs/nas-deploy-test-runbook.md)。

### 首次启动与健康检查

```bash
docker exec tg-video-downloader cat /data/.setup-token
curl -fsS http://127.0.0.1:8787/healthz
```

浏览器打开 `http://主机地址:8787`，输入令牌并设置管理员密码。令牌设置成功后自动删除；内置 HTTP 不提供 TLS。

### 备份、升级与回滚

```bash
# 手动升级：固定 tag 不会自行变化
docker compose pull && docker compose up -d
curl -fsS http://127.0.0.1:8787/healthz

# 回滚到上一版（数据目录不变；<上一版本> 替换为实际 tag）
TGVD_IMAGE='ghcr.io/xmiqz/tg-video-downloader:<上一版本>' docker compose up -d
```

正式升级前先备份 `/data`：命名卷或 bind mount 的具体命令见 [备份 / 升级 / 回滚手册](./docs/nas-backup-restore.md)。

> **GHCR 本身不是更新器。** GHCR 只保存镜像；容器不会自动切换到新版本。自动更新要么手动执行 `docker compose pull && docker compose up -d`，要么使用 Watchtower 等更新器；固定 `v2.7.2` 标签不会自动变化，需改用 `stable` 或手动修改 Tag。

> 内置 HTTP 不提供 TLS。仅在本机或可信局域网直接使用 HTTP；跨网络访问时请置于 HTTPS 反向代理之后，并设置 `TGDL_COOKIE_SECURE=1`。

反向代理示例：[docs/nas-reverse-proxy.md](./docs/nas-reverse-proxy.md)

### 常用环境变量

| 变量 | 默认值 | 说明 |
| :-- | :-- | :-- |
| `TGDL_DATA_DIR` | 桌面为程序同级数据目录，容器为 `/data` | 数据目录 |
| `TGDL_HOST` | `127.0.0.1` | 监听地址；远程访问设为 `0.0.0.0` |
| `TGDL_PORT` | `8787` | 服务端口 |
| `TGDL_ALLOWED_ROOTS` | 数据目录 | 允许写入的下载根目录 |
| `TGDL_COOKIE_SECURE` | `0` | HTTPS 反向代理后设为 `1` |
| `TGDL_TRUST_PROXY` | `0` | 可信反向代理后设为 `1` |
| `TGDL_TRUSTED_PROXIES` | 空 | `TGDL_TRUST_PROXY=1` 时的可信反代 IP / CIDR 白名单 |

正式 `compose.yaml` 固定使用 `10001:10001`，不提供 `PUID` / `PGID` 覆盖；这样可避免只读容器因无法 chown 而启动失败。配置优先级：命令行参数 > `TGDL_*` 环境变量 > `tg_config.json` / `server.json` > 默认值。

## 命令行

不带参数运行进入交互菜单：

```bash
python tg_video_dl.py
```

也可以直接指定频道和数量：

```bash
python tg_video_dl.py @频道名 20 50 "4K,预告片" 2
```

下载中常用快捷键：

| 按键 | 功能 |
| :-- | :-- |
| `I` | 简洁 / 详细视图 |
| `P` | 暂停当前视频并释放槽位 |
| `R` | 恢复一个暂停的视频 |
| `S` | 跳过当前视频 |
| `X` | 从任务移除，保留已下载文件 |
| `Q` | 中止全部下载，可在任务中继续 |

## 从源码运行

需要 Python 3.10+。

命令行：

```bash
python -m pip install telethon
python tg_video_dl.py
```

Windows 图形界面：

```bash
python -m pip install -r requirements-server.txt Pillow
python gui.py
```

浏览器 / Docker 版：

```bash
python -m pip install -r requirements-server.txt
python -m server_app --host 127.0.0.1 --port 8787 --data-dir ./data
```

## 自行打包

```bash
python -m pip install pyinstaller
python build.py [输出目录]
```

Windows 会生成 GUI 与 TUI；Linux / macOS 生成命令行程序，macOS 另附 `.command` 启动器。PyInstaller 不支持交叉编译，每个平台需在对应系统构建。

GitHub Actions 会构建 Windows x64 / ARM64、Linux x64 / ARM64、macOS Intel / Apple Silicon，并推送 GHCR 多架构镜像。构建号统一使用提交短 SHA。

## 常见问题

**收不到验证码？**
先看登录界面显示的投递渠道。Telegram 可能把验证码发到已登录的 App、短信、电话或登录邮箱；按提示检查对应渠道，并使用最新一条验证码。如果显示的是未知渠道，可查看应用日志中的投递类型。

**Windows 提示未知发布者？**
程序未购买代码签名证书。点击“更多信息” → “仍要运行”。这不改变程序功能。

**Linux 提示权限不足？**
执行 `chmod +x TGVideoDownloader_linux_x64` 后再运行。

**下载完成后文件在哪？**
默认在 `TG视频下载器数据/downloads/`，按频道名建立子目录；可在设置或任务编辑页修改。

**换电脑怎么迁移？**
关闭程序，把整个 `TG视频下载器数据/` 目录随程序复制到新设备。任务路径若失效，启动时会自动重定位到新的下载根目录。

**浏览器版能打开服务器上的文件吗？**
浏览器不能直接打开服务器文件，已完成视频会通过同源链接在浏览器内播放或下载。桌面版可直接调用系统文件管理器。

## 隐私与安全

- 登录会话、配置、任务和下载内容都保存在本地数据目录，不上传到项目服务器。
- 网络通信由 Telethon 直接连接 Telegram 官方服务器，用于登录和下载。
- 程序不包含统计、广告或第三方数据上报。
- Web / Docker 版使用管理员密码和会话 Cookie；首次设置需要 `/data/.setup-token`。
- `.session`、`auth.json` 和 `.setup-token` 都属于敏感文件，不要提交到仓库或分享给他人。

## 从源码构建与回归

本项目的测试分为三层：

- `python -m pytest -q`：后端与桌面壳契约。
- `node --test "tests/js/*.test.mjs"`：前端纯逻辑、结构与降级断言。
- 真实打包程序的浏览器级 smoke：以隔离数据目录启动，验证登录、任务库、编辑、导入导出与每日壁纸。

前端不依赖框架、构建链或外部 CDN；所有资源随包分发。

## 合规

本工具仅用于下载你有权访问的内容。请遵守当地法律法规与 [Telegram 服务条款](https://telegram.org/tos)，自行承担使用责任。

## License

[MIT License](LICENSE)，Copyright (c) 2026 xmiqz

## 致谢

- [Telethon](https://github.com/LonamiWebs/Telethon)：asyncio MTProto 客户端
- [FastAPI](https://fastapi.tiangolo.com/) / [Uvicorn](https://www.uvicorn.org/)：浏览器服务
- [Microsoft Edge WebView2](https://developer.microsoft.com/microsoft-edge/webview2/)：Windows 原生界面
