<div align="center">

<img src="web/assets/xian-icon.svg" width="96" alt="TG 视频下载器标志">

# TG 视频下载器

**先找到想要的视频，一次排好队，中断了还能接着下。**

在自己的电脑或兼容服务器上，批量搜索、下载和整理 Telegram 视频。

[English](README.md) · **简体中文** · [日本語](README.ja.md)

**[下载](https://github.com/xmiqz/tg-video-downloader/releases/latest)** · [容器镜像](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader) · [更新日志](CHANGELOG.md)

</div>

## TVD 能做什么

| | |
| :-- | :-- |
| **找到想要的片段** | 搜索频道或打开 Telegram 链接，按关键词、日期、大小和来源筛选，预览后再加入队列。 |
| **批量下载，中断可接着下** | 并发下载多个文件，从保存的进度续传；单条失败可以单独重试，不用整批重来。 |
| **把文件整理成库** | 扫新时不重复加入已识别的视频；可以预览并应用易读的文件名，也能导入或导出任务元数据。 |
| **按任务选用下载账号** | 指定已配置的 Telegram 账号，或由 TVD 自动选择。 |
| **让下载跑在存文件的设备上** | 可用 Windows 桌面版或终端版，也可在兼容的 Linux 主机或 NAS 上运行服务，用电脑、平板或手机的浏览器访问。 |

## 选择适合你的版本

| 平台 | 发布文件 | 从哪里开始 |
| :-- | :-- | :-- |
| Windows x64 / ARM64 | `TGVideoDownloader.exe`, `TGVideoDownloader_TUI.exe` (x64)<br>`TGVideoDownloader_ARM64.exe`, `TGVideoDownloader_TUI_ARM64.exe` (ARM64) | 在 [Releases](https://github.com/xmiqz/tg-video-downloader/releases/latest) 选择对应架构的图形版或终端版。图形版需要 WebView2 Runtime。 |
| Linux x64 / ARM64 | `TGVideoDownloader_linux_x64`, `TGVideoDownloader_linux_arm64` | 在 Releases 选择对应的 Linux 命令行版，下载后赋予文件执行权限再启动。 |
| macOS Intel / Apple 芯片 | `TGVideoDownloader_mac_x64`（Intel）、`TGVideoDownloader_mac_arm64`（Apple 芯片） | 在 Releases 选择对应的 macOS 命令行版；也提供配套的 `.command` 启动器。 |
| 电脑、平板或手机的浏览器 | 使用服务地址 | 打开已配置好的 TVD 服务。[容器镜像](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader)面向 Linux amd64 / arm64。NAS 和路由器类设备只有在支持对应的容器运行环境和架构、存储和内存都足够时才适用。 |

## 快速开始

1. **启动 TVD。** 打开桌面版、终端版，或在浏览器中访问已配置的服务。
2. **登录 Telegram。** 图形界面和浏览器版支持扫码或手机号登录，终端版按提示使用手机号。若 Telegram 账号开启了两步验证，按提示输入两步验证密码。
3. **创建一批下载。** 在图形界面或浏览器版点 **新建下载**，输入频道或链接，筛选并预览结果，再勾选视频和保存位置。终端版按交互菜单操作。
4. **管理下载队列。** 在 **下载中** 查看进度，在 **任务库** 继续中断的任务或重试失败条目。语言可在 **设置 → 界面语言** 切换，只影响当前浏览器或客户端，不改服务器设置。

## Docker 与 NAS

[官方容器镜像](https://github.com/xmiqz/tg-video-downloader/pkgs/container/tg-video-downloader)提供同一套网页界面，支持 Linux `amd64` 和 `arm64`。家用服务器、NAS 或路由器类设备只要支持对应架构的 Linux 容器与 Docker Compose，并有足够的可写存储，都可以作为候选。不代表每款设备或 32 位 ARM 均受支持。

### 使用 Docker Compose 启动

下载本版的 [compose.yaml](https://github.com/xmiqz/tg-video-downloader/blob/v3.0.2/compose.yaml)，在该文件所在目录执行：

```sh
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

在 Docker 主机上打开 `http://localhost:8787/`，其他设备则用主机的可信网络地址。首次打开网页需设置管理员密码。如果页面需要一次性初始化令牌，请按服务端提示在**本机**读取；不要把令牌、令牌文件或命令输出贴到 Issue 或截图里。网页管理员登录和 Telegram 账号登录是两步。建议只在可信网络访问，或走自己管理的 HTTPS 入口，不要把默认 HTTP 端口直接暴露给公网。

### 存储与配置

| Compose 设置 | 用途 |
| :-- | :-- |
| `TGVD_IMAGE` | 镜像及版本标签，随附文件固定为 `v3.0.2`。建议记录可用的旧标签便于回退，不要假定 `latest` 不变。 |
| `TGDL_PORT` | 主机端口，默认 `8787`，发生端口冲突时可改。 |
| `TGVD_DATA_DIR` | 可选的宿主机绝对目录，映射至 `/data`。不设则使用命名卷。绑定目录需允许容器 UID/GID `10001:10001` 写入。 |

任务、设置和会话持久化在 `/data`，默认下载到 `/data/downloads`。浏览器只负责操作；手机打开网页不会把文件下载到手机。同一个数据位置只允许一个运行实例写入。升级时先停容器，备份卷或绑定目录及额外的媒体目录，再选新标签、拉取镜像，以**相同的数据映射**重建容器。用 `docker compose ps` 和 `/healthz` 检查服务与构建号。需要回退时，恢复旧镜像标签及匹配的备份。日常升级或回退不要用 `docker compose down -v`。

## 常用操作

| 想做什么 | 从哪里开始 |
| :-- | :-- |
| 找到指定视频 | 在**新建下载**组合短语、关键词或正则与日期、大小和来源筛选，预览后再勾选。 |
| 恢复中断的下载 | 在**任务库**继续原任务；在**下载中**看每条进度、暂停或重试。有效断点可用于续传。 |
| 持续更新一个频道 | 扫新可创建独立任务、保留旧任务；也可以进编辑页把扫描结果追加到原任务。 |
| 整理文件名与目录 | 建议先预览建议的文件名再应用，开跑前核对保存位置，目录也可以在任务编辑页修改。 |
| 切换账号或外观 | 在**设置**管理 Telegram 账号、界面语言和外观；每个任务可指定账号或用自动调度。 |

## 3.1 的变化（候选版本）

3.1 聚焦桌面、平板与手机上的下载管理和任务组织。下列为候选范围，不代表最终验收或稳定版发布已完成。

- 任务库与独立任务编辑：列表、搜索筛选、分页与跨页选择、文件详情、排序及三端一致的操作控件。
- 下载中：按任务分组展示逐条进度，各组独立排序，从最近的活动任务直接定位。
- 下载舞台：实时呈现来源、任务及目标存储，可用时展示账号和存储状态，并可降低动效。
- 新建下载：消息日期及视频时长筛选、命名预览与操作，以及默认保存位置和自定义保存位置。服务器存储与本机存储不可混用。
- 界面与登录：英语、简体中文、日语；统一响应式导航及登录、账号选择控件。

Windows 桌面的 SMB 路径使用明确选择的普通 SMB 3.1.1 共享；需在可信的原生窗口确认地址并输入凭据。连接要求签名和加密，不跟随 DFS 重定向，也不降级为 SMB1、匿名或未受保护的连接。已保存连接属于 Windows 当前用户；必须核对目标共享并验证实际读回。详见 [SMB 验证与发版门槛](docs/smb-runtime-gates.md)。

[3.1 候选版发布说明](release-notes/v3.1.0-rc.1.md)。最终发版验收尚未完成；候选与模拟数据结果不等同于独立网络、存储或实机验收。3.1.1 的去重、合并及媒体处理（含补帧），以及 3.2 新增的各平台原生客户端和 NAS 应用包，不属于此次候选范围。

RC 更新任务库、下载界面，并为 Windows 桌面提供可选 SMB3 保存位置。在设置填写服务器、共享地址，在原生窗口确认并连接。新建下载时按需选择已保存的共享。移除连接不会删除共享文件。上方 Docker 稳定版安装说明仍指向上一稳定版；体验 RC 时建议独立测试并使用明确的候选标签。

## 界面预览

以下为 v3.0.2 英文任务库的历史截图，使用合成任务数据，并非 3.1 候选版本截图。

<p align="center"><img src="docs/images/v3.0.2/desktop-downloads.png" width="900" alt="桌面"></p>

<table>
<tr><th>平板</th><th>手机</th></tr>
<tr>
<td><img src="docs/images/v3.0.2/tablet-downloads.png" width="420" alt="平板"></td>
<td><img src="docs/images/v3.0.2/phone-downloads.png" width="240" alt="手机"></td>
</tr>
</table>

[历史版本截图](docs/screenshot-archive.md)

## 3.0.2 修复

任务编辑页点击「文件」不再把整个文件读入内存。慢速 NAS 挂载的路径查找和分块读取不会阻塞网页服务的事件循环。[发布说明](release-notes/v3.0.2.md)

## 3.0.1 有哪些变化

- 网页界面支持英语、简体中文和日语，可以手动选择，也可以跟随系统。
- 从 3.0.0 升级后，普通刷新即可载入新版网页资源，避免混用旧脚本和样式。
- 继续已有任务或重试失败条目时，会保留处理中提示；重试失败会明确提示，并允许再次操作。
- 下载或读取旧任务消息时，如果 Telegram 返回 Premium 限流等待，TVD 会按要求等待，不占用普通网络错误的重试次数。

详见 [3.0.1 发布说明](release-notes/v3.0.1.md)。

## 数据、升级与隐私

- 任务清单和续传进度保存在本地文件中。任务导出只包含元数据，不打包视频，也不等同于完整的下载状态备份。
- 使用浏览器版时，文件写在运行 TVD 的设备上，不一定是打开网页的电脑或手机。请在任务或设置里核对保存位置。
- 从 3.0.0 升级时沿用现有数据目录。备份或跨设备复制前先关闭 TVD，完成后核对下载路径。3.0.1 不需要迁移数据库。
- Telegram 会话文件和登录凭据都应保密。截图、日志和公开 Issue 中也不要带上这些内容或私有部署信息。

详见 [任务数据、备份与迁移指南](docs/json-persistence.md)。

## 开发与反馈

- [桌面构建指南](docs/desktop-build-locks.md) · [容器构建指南](docs/container-build-locks.md) · [质量检查](docs/quality-checks.md)
- [反馈问题](https://github.com/xmiqz/tg-video-downloader/issues)时，请提供 TVD 版本、运行平台和复现步骤，先去掉私人链接、路径和凭据。

## 许可证与使用范围

[MIT](LICENSE)。请只下载你有权访问的内容，并遵守 [Telegram 服务条款](https://telegram.org/tos)和适用法律。
