# 更新日志（Changelog）

本项目所有显著变更均记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## [3.1.0]

下载舞台整合账号、任务和存储状态。任务库支持独立编辑、分页与跨页选择。Windows 图形版增加 SMB3 连接管理和目录浏览。

[中文](release-notes/v3.1.0.md) · [English](release-notes/v3.1.0.en.md) · [日本語](release-notes/v3.1.0.ja.md)

## [3.1.0-rc.3]

[原始候选说明](https://github.com/xmiqz/tg-video-downloader/releases/tag/v3.1.0-rc.3)

## [3.1.0-rc.2]

已生成各平台候选包，但完整桌面端发布尚未完成。保留原固定候选标签，后续候选为 rc.3。

## [3.1.0-rc.1]

此前候选未完成桌面端打包，不属于完整预发布版本。保留原固定候选标签；后续候选为 rc.2。

## [3.0.2]

- 修复任务编辑页打开文件时整文件进入内存的问题，将 NAS 查找和读取移出事件循环；保留鉴权并复核实际允许目录。详见 [发布说明](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.0.2.md)。

## [3.0.1]

- 网页支持简体中文、英语和日语。
- 修复普通刷新后可能沿用旧网页资源，以及任务继续、重试时进度提示丢失的问题。
- 区分 Telegram Premium 限流和普通网络失败；下载和消息识别分别按服务端要求等待。
- 详见 [v3.0.1 发布说明](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.0.1.md)。

## [3.0.0]

- 改善每日壁纸玻璃适配，统一手机、平板和桌面侧栏，重做后台任务进度与账号面板。
- 将浏览器退出与 Telegram 退出分开；支持恢复已跳过的条目和显示单文件退避。
- 锁定构建依赖，增加故障注入和质量检查，发布经过验证的双架构容器。
- 下载、升级及验证边界见 [v3.0.0 发布说明](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.0.0.md)。

## [2.8.0]

- 改善下载重试、取消与断点续传；隔离耗时的文件操作和媒体整理。
- 保留可读 JSON，强化原子写入、损坏恢复与便携任务包校验，不引入 SQL 迁移。
- 改善会话撤销、WebSocket 重连与消息重同步；补齐 Windows GUI 扫码打包依赖。
- 完整变更、兼容性和实机验证范围见 [v2.8.0 发布说明](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v2.8.0.md)。

## 更早版本

[2.7.2 及以前的完整更新日志](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/CHANGELOG.md) · [历史发布说明](https://github.com/xmiqz/tg-video-downloader/tree/v3.1.0-rc.3/release-notes) · [按版本下载](https://github.com/xmiqz/tg-video-downloader/releases)
