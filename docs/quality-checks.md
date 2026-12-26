# TVD 3.1 Python 质量检查

- **Ruff** 只拦截明显语法错误和未定义名称；不做格式重写。
- **mypy** 拦截核心数据模型、完整性校验、下载异常、I/O、存储和重试六个模块的类型错误。第三方库缺失的类型声明和其他模块不视为已通过检查。
- **覆盖率**：CI 分别检查后端语句覆盖率和核心分支覆盖率，目标仍为 **80% / 90%**。普通 PR 报告差距；`release/<version>` 合入 `main` 的 PR 自动强制核心分支 90% 目标，同时报告后端覆盖率。手动运行 `python-quality` 时启用 `enforce_release_coverage`，则两项任一不足即失败。普通工作流绿灯不能替代完整的正式发布验收。
- **依赖安全**：CI 及桌面、容器的正式发布流程针对准确的源码提交执行 `tools/dependency_security_gate.py`。未获有效例外的高危、严重及未知严重度漏洞会阻止放行；例外必须与具体依赖、版本和漏洞匹配且未过期。检查出错或安全结果缺失不视为通过。

覆盖率的文件范围由 `tools/coverage_gate.py` 定义，未执行的范围内文件必须计入，不能因为结果中缺失而漏算。局部验证可用：

```bash
python -m coverage run --branch --source=. -m pytest -q
python -m coverage json -o coverage.json
python -m tools.coverage_gate coverage.json --enforce
```

质量工具依赖更新时，用 uv 在 CPython 3.12 / Linux x64 解析并与 CI 的通用锁保持兼容：

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
