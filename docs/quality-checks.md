# TVD 3.0 Python 质量检查

- **Ruff** 只拦截明显语法错误和未定义名称；不做格式重写。
- **mypy** 拦截核心数据模型、完整性校验、下载异常、I/O、存储和重试六个模块的类型错误。第三方库缺失的类型声明和其他模块不视为已通过检查。
- **覆盖率** 在 CI 的运行摘要里分别展示后端语句覆盖率、核心分支覆盖率，以及目标 **80% / 90%**。普通 PR 报告差距，不因现有缺口阻止补测试的 PR；手动运行 `python-quality` 时启用 `enforce_release_coverage`，任一指标不足即失败。普通工作流绿灯不能替代该检查或表示达到正式发布标准。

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
