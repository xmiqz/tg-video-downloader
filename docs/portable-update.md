# TVD 3.2 便携版更新与回滚

## 在设置中检查服务版本

打开「设置」即可看到当前服务版本。手机和电视连接 NAS 时，此处显示 NAS 服务的版本。客户端安装包请按[平台说明](platforms.md)单独核对。

点击「检查更新」后，运行 TVD 的设备会通过 HTTPS 请求本项目在 GitHub 的最新正式版信息。GitHub 能看到服务端的出口 IP。请求不附带 TVD 登录凭据、账号、任务列表或保存路径。服务端在内存中缓存成功结果 5 分钟，失败后 15 秒可重试。离线或查询失败时保留当前版本，不会将失败显示成已是最新版。

此操作只比较版本，不下载应用、不验证本机安装包，也不更改任务状态。采用下面的离线流程升级便携程序时，仍须先校验对应平台、架构和文件摘要。

## 适用范围

Windows 图形版可以按 Alt+空格，在窗口系统菜单中选「最小化到托盘」。从托盘图标重新打开窗口，或在右键菜单选择退出。普通关闭按钮仍然退出程序。更新前请确认托盘中也已退出。

下列命令适用于 Windows 的便携图形版、终端版和 Linux、macOS 的独立终端程序。DEB、macOS 应用包、SPK、FPK 和 APK 请按[相应平台说明](platforms.md)更新。使用独立的终端程序或源码运行更新命令，避免替换正在执行的程序。

## 先检查，再替换

1. 关闭所有使用相同数据目录的程序，另行备份任务和配置，保留可用的旧程序。终端程序的 `--version` 会输出版本和七位构建号，无需登录。
2. 将待安装程序与 `catalog.json` 放在同一个本地目录。从可信的独立渠道核对清单的 SHA-256，只有来自同一下载位置的摘要无法证明来源。
3. 指定实际安装版本和更新通道。默认 `stable` 只接收正式版，`rc` 同时接受预发布版，`dev` 还接受开发版。只有高于现有版本且符合当前平台、处理器架构和程序类型的条目可以入选。
4. 确认 `check` 选中的文件、版本、构建号和摘要。`stage` 先校验新文件并暂存。`apply` 复核安装文件的摘要后备份原程序，再替换单个程序文件。保存结果中的新旧摘要以便回滚。

以下为 PowerShell 示例。将大写占位符替换为实际值。使用终端包时，将 `python src/tg_video_dl.py` 换成安装目录以外的 TVD 终端程序。终端程序自身更新时设置 `--kind tui`。

~~~powershell
$match = @('--kind', 'gui', '--catalog', 'PACKAGE_DIRECTORY\catalog.json',
           '--catalog-sha256', 'TRUSTED_DIGEST', '--current', 'INSTALLED_VERSION',
           '--channel', 'stable')
python src/tg_video_dl.py --agent update check @match
python src/tg_video_dl.py --agent update stage @match --install-dir 'INSTALL_DIRECTORY'
python src/tg_video_dl.py --agent update apply @match --install-dir 'INSTALL_DIRECTORY' --installed-sha256 'STAGE_INSTALLED_HASH'
~~~

启动新程序后核实版本、任务列表和保存位置。遇到异常时先退出程序，再将上一步返回的两项摘要用于回滚。

~~~powershell
python src/tg_video_dl.py --agent update rollback --kind gui --install-dir 'INSTALL_DIRECTORY' --installed-sha256 'APPLY_INSTALLED_HASH' --backup-sha256 'APPLY_BACKUP_HASH'
~~~

更新器只处理已知文件名，保留原有中文或英文程序名。两个名称同时存在时会拒绝猜测安装目标。备份与暂存位于安装目录的 `.tvd-updates`，不包含登录数据、任务、数据库或下载文件。回滚程序不会撤销新版本写入的数据。如需恢复数据，停机后使用事先保留的同版本完整备份。保持安装目录可写，避免网络路径和重定向目录。

## 生成本地清单

在已安装构建依赖的源码目录执行以下命令。目录中只放同一提交生成的便携程序。生成器核对程序内置的版本与构建短号，Windows 程序还会检查处理器架构以及图形版和终端版类型。清单记录完整提交号、文件名、大小与 SHA-256，已有清单不会被覆盖。

~~~shell
python -m tools.portable_catalog PACKAGE_DIRECTORY --version v3.2.0-dev --build FULL_COMMIT_SHA
~~~

上述便携版离线命令不会访问远端更新服务、发送使用数据或自动启动下载的文件。
