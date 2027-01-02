# TVD 质量检查

- **Ruff** 只拦截明显语法错误和未定义名称；不做格式重写。
- **mypy** 拦截核心数据模型、完整性校验、下载异常、I/O、存储和重试六个模块的类型错误。第三方库缺失的类型声明和其他模块不视为已通过检查。

独立验收在同一提交的 Windows 和 Linux 工作区分别运行 Python 3.12、Node 22、依赖检查与覆盖率检查。两端都必须达到后端语句 80% 和核心分支 90%。门槛和统计范围由 `tools/coverage_gate.py` 定义。平台跳过项逐一在另一端核对，缺失项阻止签发。

公开 CI 复核[独立验收签名](repository-sync.md)，并直接执行编译、依赖安全和静态检查。验收环境更新质量工具时，用以下命令生成 Linux x64 锁文件。

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
