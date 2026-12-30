# 桌面构建与 CI 依赖锁

CI 与 Linux、macOS 终端构建使用 CPython 3.12。下方示例也以 3.12 解析依赖。Windows 发布构建固定 CPython 3.14.11，并在打包前检查架构和实际加载的 OpenSSL 版本。各环境独立锁定依赖。

- Windows GUI/TUI（x64、ARM64）：`requirements/desktop-windows.txt`，复用服务依赖，再加 PyInstaller。
- Linux/macOS CLI（各 x64、ARM64）：`requirements/desktop-cli.txt`。
- 仓库测试（Ubuntu/Windows x64）：`requirements/dev.txt`，供生成 `requirements/ci-lock.txt`。

用 uv 0.13.9 重新生成对应锁。下例以 Windows 构建为例；其他锁将输入和输出文件名换成上面对应的文件：

```bash
uv pip compile requirements/desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements/desktop-windows-lock.txt
```

保留文件头说明。解析默认保留已锁定且符合约束的版本；只在需要升级时加入 `--upgrade-package PACKAGE`。核对 Win32/macOS 的环境标记，提交后用 PR 打包覆盖六个目标，并核对 Windows 扫码入口。不要用无哈希安装绕过锁。构建工具锁固定了 pip 和 setuptools 的通用 wheel；后者用于唯一允许从源包构建的依赖 `pyaes`，也是运行 PyInstaller 打包工具的依赖。

锁文件由实际构建的源码提交提供。旧提交没有锁时，新工作流明确停止，不会回退到未锁定安装。锁定 Python 依赖不等于冻结整个 runner、签名工具或输出时间戳，也不承诺产物逐字节一致。

在安装了对应依赖的环境中，从仓库根目录执行以下命令。源码启动时仍使用根目录已有的便携数据。

- Windows 图形界面 · `python src/gui.py`
- 终端 · `python src/tg_video_dl.py`
- 服务器参数 · `python src/server_app.py --help`
- 打包桌面程序 · `python build/desktop.py dist`
