# 更新日志（Changelog）

本项目所有显著变更均记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## [3.1.1-rc.1]

[三语发布说明](release-notes/v3.1.1-rc.1.md)

- 单独关闭一种自动合并规则后，仍可手动合并同组来源。
- 修复已验证 SMB 位置的扫新追加。中断后可继续下载，重复扫描跳过已入库的视频。
- 修复 Windows 桌面应用在连接重置后退出延迟的问题。

- 新建下载支持按需获取真实封面、独立控制两类合并、手动选择来源和恢复分组。返回及刷新可恢复有效选择，Windows 可保留一份短期草稿。
- 支持自定义本机或已验证的 Windows SMB 目标，改进小屏交互、扫新筛选和下载中状态同步。总进度栏可展开最近 30 秒速度。
- 任务列表和编辑器支持查看本地成片信息、解码画面及生成独立补帧副本。详见[支持范围](docs/media.md)。
- Windows 可直接使用已有独立数据目录，终端程序可用 `--version` 查看构建号。

## [3.1.0]

下载舞台整合账号、任务和存储状态。任务库支持独立编辑、分页与跨页选择。Windows 图形版增加 SMB3 连接管理和目录浏览。

[中文](release-notes/v3.1.0.md) · [English](release-notes/v3.1.0.en.md) · [日本語](release-notes/v3.1.0.ja.md)

## [3.1.0-rc.3]

[简体中文](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.1.0-rc.3.md) · [English](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.1.0-rc.3.en.md) · [日本語](https://github.com/xmiqz/tg-video-downloader/blob/v3.1.0-rc.3/release-notes/v3.1.0-rc.3.ja.md)

### 新增
- 全新下载舞台：来源账号、任务和存储三节点；按账号分组、独立任务进度、Xian 传递动效、速度/状态分色及降低动效开关。
- Windows 图形版 SMB3 保存连接管理、共享目录浏览及频道名默认下载子目录，可自定义名称和是否新建。
- 任务库独立编辑页、最近任务入口、文件与视频详情、组内排序、筛选、分页及跨页选择。
- 新建下载增加日期、时长等高级筛选、智能命名预览和自定义保存流程。

### 改进
- 重做下载中列表和任务分组，统一进度、批量选择、账号选择与任务操作；改善暂停、继续、取消、重试及搜索后的反馈。
- 优化扫新、追加、任务元数据导入导出、长文件名、窄屏与大任务加载；返回新建下载保留搜索及选择。
- 统一桌面、平板、手机布局、玻璃按钮与选择器、弹窗和账号入口；改善三语、多账号状态、每日壁纸和四种外观。
- 改善连接异常提示、保存位置及容量信息（可读取时显示），正常状态不以技术细节干扰操作。

### 修复
- 登录恢复后残留错误、重复刷新壁纸时明暗闪变、保存目标失效、自定义保存及 SMB 目录浏览问题。
- 改善数据目录迁移、已有终端会话识别和任务恢复；保留 3.0.2 的大文件分段读取。
- 完善任务恢复、断点状态、错误隔离、跨平台打包、Windows 安全运行时版本识别及桌面发布流程。

### 预发布
本版本为 RC。Windows 桌面 SMB3 直连已纳入；Docker/Web 使用宿主机挂载的目录。Docker/Web SMB 直连归 3.1.1，去重与媒体处理也属于后续版本；完整 Agent CLI/TUI、终端三语、新原生客户端和 NAS 应用包计划在 3.2。RC 镜像提供固定版本和 `rc` 标签，不替换 `latest` / `stable`。升级前备份数据并保留旧镜像。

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
