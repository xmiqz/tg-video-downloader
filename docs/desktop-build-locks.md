# 桌面构建与 CI 依赖锁

3.1 Windows GUI/TUI 正式构建使用 CPython 3.14.11，并要求 OpenSSL 3.5.10 或更新版本；Linux/macOS CLI 和仓库 CI 测试使用 CPython 3.12。现有 Windows 通用依赖锁仍以 CPython 3.12 为解析基线，实际 Windows 构建须按锁校验安装。锁文件分开，避免把测试工具或 GUI 依赖装入不需要它们的打包环境：

- Windows GUI/TUI（x64、ARM64）：`requirements-desktop-windows.txt`，复用服务依赖，再加 PyInstaller。
- Linux/macOS CLI（各 x64、ARM64）：`requirements-desktop-cli.txt`。
- 仓库测试（Ubuntu/Windows x64）：`requirements-dev.txt`，供生成 `requirements-ci-lock.txt`。

用 uv 0.13.9 重新生成对应锁。下例复现现有 Windows 锁的 Python 3.12 解析基线，不代表 Windows 打包时的 Python 版本；其他锁使用对应输入和输出文件：

```bash
uv pip compile requirements-desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements-desktop-windows-lock.txt
```

保留文件头说明。解析默认保留已锁定且符合约束的版本；只在需要升级时加入 `--upgrade-package PACKAGE`。核对 Win32/macOS 的环境标记，提交后用 PR 打包覆盖六个目标，并核对 Windows 扫码入口。不要用无哈希安装绕过锁。构建工具锁固定了 pip 和 setuptools 的通用 wheel；后者用于唯一允许从源包构建的依赖 `pyaes`，也是运行 PyInstaller 打包工具的依赖。

锁文件由实际构建的源码提交提供。旧提交没有锁时，新工作流明确停止，不会回退到未锁定安装。锁定 Python 依赖不等于冻结整个 runner、签名工具或输出时间戳，也不承诺产物逐字节一致。
