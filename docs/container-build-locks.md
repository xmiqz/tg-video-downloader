# 容器构建依赖锁

这里的锁文件用于开发和 CI 构建，不改变桌面打包和本地 Python 安装方式。

- `Dockerfile` 的两个阶段共用官方 Python 3.12 Slim 多架构索引摘要。更新时验证该索引包含 `linux/amd64` 和 `linux/arm64`，不要记录成某一架构的子摘要。
- `requirements-server.txt` 是直接依赖和支持范围。容器只安装 `requirements-server-lock.txt` 中固定版本和 SHA-256 的运行依赖。锁文件记录发布文件摘要，实际构建只接受目标架构的 wheel；仅 `pyaes` 允许从源包构建。
- `requirements-server-build-lock.txt` 固定 pip 和构建 `pyaes` 的 setuptools 的通用 wheel。构建禁用隔离解析，避免自动拉入未锁定的构建依赖；构建后移除 setuptools 并运行 `pip check`。

变更直接依赖或做有计划的安全更新时，用 **uv 0.13.9 / Python 3.12** 从 PyPI 解析两次并比较结果：

```bash
tmp=$(mktemp -d)
for arch in x86_64 aarch64; do
  cp requirements-server-lock.txt "$tmp/$arch.txt"
  uv pip compile requirements-server.txt --python-version 3.12 \
    --python-platform "$arch-manylinux_2_28" --default-index https://pypi.org/simple \
    --generate-hashes --no-header -o "$tmp/$arch.txt"
done
diff -u "$tmp/x86_64.txt" "$tmp/aarch64.txt"
```

已有锁文件会优先保留满足约束的版本。需要升级特定依赖时，两次解析使用相同的 `--upgrade-package PACKAGE` 参数。比较一致后，用解析结果替换运行锁文件的依赖条目（保留开头说明）。如两架构解析不同，先为各自依赖加正确的环境标记或分别生成锁，不要直接任选其中一份。更新构建工具时从对应 PyPI 版本核对 universal wheel 的 SHA-256。提交前让 PR 流水线重新构建并启动两个架构。

固定这些输入能减少版本漂移，并拒绝摘要不匹配的文件，但不保证镜像逐字节可复现。
