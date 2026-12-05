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

## 界面预览

下图是较早版本的下载中页面，使用示例数据展示不同布局；细节以实际运行版本为准。

<img src="docs/images/hero-dashboard.png" width="880" alt="桌面下载界面：下载舞台和各文件进度">

[平板布局](docs/images/widths/834-active.png) · [手机布局](docs/images/widths/390-active.png)

外观示例：[深色](docs/images/theme-dark.png) · [浅色](docs/images/theme-light.png) · [每日壁纸](docs/images/theme-bing.png) · [液态玻璃](docs/images/theme-liquid.png)

保存目录选择：[桌面](docs/images/task-edit-folder.png) · [手机](docs/images/mobile/task-edit-folder.png)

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
