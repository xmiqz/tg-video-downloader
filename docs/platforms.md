# TVD 3.2 桌面与原生包

本页适用于本地开发构建。安装前请确认包来源、版本、处理器架构和独立提供的 SHA-256。开发构建未经过正式签名、公证或应用商店审核。保留上一版安装文件和停机备份，避免在生产设备试装。

| 系统 | 包与入口 | 数据位置 |
| --- | --- | --- |
| Linux 桌面、Ubuntu | DEB，应用菜单中的 TVD，命令行 `tvd` 和 `tvd-agent` | 当前用户的 `$XDG_DATA_HOME/tvd`，默认 `~/.local/share/tvd` |
| macOS | 解压 ZIP 后打开 `TVD.app`，内置 WebKit 窗口 | `~/Library/Application Support/TVD` |
| 群晖 DSM 7 | SPK，套件中心的打开按钮和桌面菜单 | 套件专用 `var/tvd/data` |
| 飞牛 fnOS | FPK，应用中心和桌面菜单 | `$TRIM_PKGVAR/tvd/data` |
| Android 手机、平板、TV | APK，应用列表或 TV 启动器 | 设备保存配对地址和当前应用的网页数据，任务和文件保存在服务端 |

## Linux 与 macOS

选择与系统匹配的 `x86_64` 或 `aarch64`。桌面窗口会按当前用户启动本机服务，监听随机回环端口。服务地址仅供本次窗口使用，退出窗口会关闭服务。每个数据目录同时只能打开一个桌面窗口。下载任务需要后台常驻时请使用服务端包。

- Ubuntu 和 Debian 系统可用 `sudo apt install ./文件名.deb` 安装。需要 Python 3.10 或更新版、GTK 3 和 WebKitGTK 4.1，包管理器负责解析桌面组件。程序内核使用随包的独立 Python。日常启动无需管理员权限。
- macOS 需要 12 或更新版本。系统拒绝未知来源应用时请使用已签名并公证的正式包，保留系统安全设置。
- 从 Linux 启动 `tvd-agent capabilities`、`tvd-agent list` 或 `tvd-agent tui`。macOS 使用 `TVD.app/Contents/MacOS/tvd-agent` 加相同参数。[任务控制与命令说明](control-plane.md)。
- 两种桌面窗口使用浏览器版文件选择方式。Windows 专用的凭据管理和原生 SMB 对话框仅在支持该功能的 Windows 客户端中使用。
- 在任务详情或任务编辑页打开已下载的视频时，播放器会留在当前窗口。关闭播放器即可返回原条目。播放依赖系统 WebKit 支持的音视频格式。
- 在 Linux 和 macOS 桌面窗口中，选择“媒体信息与补帧”后点“生成补帧副本”。副本保留 5 分钟，点“保存副本”才会写入 `~/Downloads/TVD/`。保存后窗口会显示可复制的完整相对路径和文件名。每个副本使用独立的 `TVD-日期-时间-随机编号.2x.mp4` 文件名，原视频和已有同名文件均保留。
- 关闭媒体信息、刷新、丢弃副本、重新生成或退出应用会清除未保存的副本。磁盘忙、空间或权限不足时，解决问题后可以在原来的 5 分钟内重试保存。已经点过保存的副本可能继续写入。关闭或刷新后请先查看 `~/Downloads/TVD/`，避免重复生成。请使用当前用户拥有的本地目录，避免使用符号链接或允许其他用户写入的目录。浏览器和 Windows 继续使用原有的下载方式。

## 媒体处理的系统要求

Linux、macOS 和 NAS 包内含 [PyAV 19.1.0 官方二进制包](https://pypi.org/project/av/19.1.0/#files)。读取媒体信息、提取本地视频缩略图和生成补帧副本时才加载此组件。请按运行 TVD 服务的设备核对下表。

| 服务设备 | 使用上述媒体处理功能所需环境 |
| --- | --- |
| Linux、Ubuntu、DSM、fnOS，x86_64 或 ARM64 | glibc 2.28 或更新版本，以及对应架构的 libstdc++.so.6、libgcc_s.so.1 和 libz.so.1 |
| macOS，Intel | 桌面应用支持的 macOS 12 或更新版本 |
| macOS，Apple Silicon 原生包 | macOS 14 或更新版本 |

主程序的最低系统要求保持不变。若服务提示媒体组件不可用（`media_unavailable`），可继续管理任务或尝试用当前窗口播放原视频。请勿替换 NAS 的系统库。升级前应在测试设备上检查媒体信息、缩略图和补帧副本。

## NAS

NAS 包随附 Linux 运行时，支持的处理器为 x86_64 和 ARM64。基础图像库 Pillow 的部分组件需要 glibc 2.27，视频处理还需满足上表的要求。仅凭 DSM 或 fnOS 的系统版本无法确定具体机型兼容性，请在隔离设备上验证安装和首次启动。

先确认系统与包管理器允许安装该目标格式，TCP 8787 未被其他服务占用。使用已经运行的 Docker 版时，切勿将两套程序同时指向同一数据目录。原生包不会自动导入容器卷或已有账号。

1. 先限制网络访问范围，仅在可信局域网安装测试。服务以套件专用非特权用户运行，固定监听 TCP 8787，开启 TVD 管理员认证。包不创建公网映射。
2. 启动包后，使用管理员可见的原生入口打开网页。DSM 的 HTTPS 管理页会先提示内置服务使用 HTTP，再由用户选择是否打开。系统管理员需要能从套件私有数据目录的 `.setup-token` 读取首次初始化令牌。只在受信任的 TVD 初始化页输入，勿将令牌写入日志、链接或截图。
3. 首次设置管理员密码后，在 TVD 界面完成 Telegram 登录。若需跨网络访问或使用 HTTPS，请配置独立 HTTPS 域名的反向代理，支持 WebSocket，并限制后端端口可见范围。使用既有服务的 `cookie_secure` 和受信代理设置。请勿把未启用 TLS 的后端端口暴露到公网。
4. 首次启动可能比后续启动更慢。启动脚本最多等待约 90 秒，只有本套件的服务已就绪并返回匹配的版本和构建号，才会报告成功。如果启动失败，请先核对端口、套件用户的数据目录权限和系统库版本。
5. 停止或升级前暂停任务，并确认应用中心的服务已停止。停止组件通过私有控制套接字通知服务退出。fnOS 会将随包运行时校验后解压至专用临时目录，任务和设置保留在独立持久目录中。

套件的原生打开入口遵循 [DSM 桌面应用配置](https://help.synology.com/developer-guide/integrate_dsm/config.html) 和 [fnOS 应用入口](https://developer.fnnas.com/docs/core-concepts/app-entry/)。服务仍有独立的管理员登录，NAS 菜单权限不代替 TVD 认证。

## Android

Android 仅连接 3.2 系列服务。此分支从源码启动服务或手工构建镜像时默认标识为 `v3.2.0-dev`。自定义版本号和发布构建沿用显式标识。

支持 Android 8.0 及更新系统。设备需启用受支持的 Android 系统 WebView。在手机、平板或电视上输入 TVD 3.2 服务的 IP 或域名，可带端口。只填根地址，去掉子路径、用户名、密码、参数和片段。

- **可信局域网 HTTP**。输入 `192.0.2.10:8787` 或 `nas.local:8787`，替换成实际地址，保持“使用 HTTPS”未勾选。首次连接该地址时确认明文风险。HTTP 无法防止网络中的其他人读取或篡改管理员密码、会话、登录码和消息。请勿在公共网络使用或开放公网转发。
- **HTTPS**。勾选“使用 HTTPS”，例如连接 `tvd.example.org`。证书须与域名匹配且受设备信任。连接失败时请检查端口与证书，应用不会自动切换到 HTTP。
- 粘贴含 `http://` 或 `https://` 的完整地址时，勾选状态随之更新。更改勾选只切换协议，保留手填端口。地址未指定端口时 HTTP 使用 80，HTTPS 使用 443。上次成功连接的地址会保留协议。

连接前会读取同一站点的 `/healthz` 并检查服务标识和版本。该检查用于判断兼容性，仍需自行确认地址属于可信服务器。连接成功后在网页内登录。手机上下边缘均采用沉浸式布局，不显示常驻服务栏。系统返回键先返回应用内上一页，无可返回页面时将应用置于后台。要更换服务，在设置的 Web 服务卡片中选择“退出本设备登录”。管理员会话退出成功后回到连接页，服务端 Telegram 账号和任务不受影响。管理员登录页底部也可选择“服务”。平板和电视使用顶部“服务”返回连接页。“忘记此服务”会清除本应用在当前设备保存的连接地址、Cookie 和网站数据，不删除服务端文件或任务。切换共用设备前，请先登出网页会话，再清除本机数据。

客户端只申请网络权限，不含统计上传、广告 SDK、文件读取权限或原生 JavaScript 登录桥。程序不导入 Telegram 会话文件。服务器本身的 Telegram 访问、用户启用的外部内容和系统组件的网络行为分别由对应服务和系统控制。

## 升级与回滚

- 记录旧包的版本、架构、来源和哈希。保留私有数据目录的完整停机备份，包括任务、配置和控制索引。备份与安装包分开保存，严格限制访问权限。
- DEB 使用包管理器升级，macOS 在退出后替换应用，NAS 使用原套件的升级入口。Android 覆盖安装须保持应用标识和签名一致，并使用更高的版本号。便携二进制的 `--agent update` 命令不替代系统包管理器。
- 启动后检查版本和构建号，核对原有任务、配置和保存路径，再恢复下载。服务端 `/healthz` 的 `build` 应与包清单中源码提交的前七位相同。
- 回滚前停止新版本并单独保存新增数据。按系统支持的方式恢复上一个兼容包和对应的停机备份。系统禁止降级时，优先在隔离目录或备用测试设备恢复，确认数据可读后再切换。不要通过删除数据卷或清空配置解决版本不匹配。

## 从本地源码构建

使用完整 Git 历史，并提交所有待打包改动。Python 3.12 构建环境需含 Pillow。Unix 包使用项目锁定的 CPython、依赖和应用源码，目标设备无需执行在线 pip 安装。缓存和输出目录放在源码树外。下列命令分别生成一个示例目标。

```sh
python platforms/package.py --target deb --arch x86_64 --cache ../cache --fetch --out ../artifacts
python platforms/package.py --target macos --arch aarch64 --cache ../cache --fetch --out ../artifacts
python platforms/package.py --target spk --arch x86_64 --cache ../cache --out ../artifacts
python platforms/package.py --target fpk --arch x86_64 --cache ../cache --out ../artifacts --fnpack /path/to/fnpack
```

只在构建机需要补齐缓存时添加 `--fetch`。构建器会根据 `platforms/runtime-lock.json` 逐项验证输入，并与服务端依赖锁核对。fnOS 构建调用[官方 fnpack](https://developer.fnnas.com/docs/cli/fnpack/) 的本地调试模式。开发包不得提交上架。

Android 构建使用 JDK、SDK Platform 35 和 Build Tools 35.0.0。工具路径从调用参数传入。以下命令默认生成未签名 APK。

```sh
python platforms/android/build.py --jdk "$JAVA_HOME" \
  --platform "$ANDROID_HOME/platforms/android-35" \
  --tools "$ANDROID_HOME/build-tools/35.0.0" \
  --out ../artifacts
```

仅在独立测试设备需要本地安装时添加 `--debug-sign`。该模式使用一次性调试密钥，构建结束即清除。另一次构建签名不同，无法覆盖上一次的调试包。请使用单独的测试配置，不要卸载持有重要设置的客户端。

每个产物旁保留 JSON 文件，包含完整源码提交、构建号、架构或目标、版本、大小及 SHA-256。开发修订序号取完整历史的提交计数，发布前需单独检查各平台的版本递增约束。归档哈希用于传输完整性校验，不提供发布者身份认证。
