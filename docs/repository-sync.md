# 仓库结构与同步规则

## 分支

| 分支 | 用途 |
| --- | --- |
| `main` | 稳定正式版，只经评审合入 |
| `release/3.1` | 3.1 候选与修复 |
| `develop/3.1.1` | 下载、媒体与兼容性 |
| `develop/3.2` | 独立的控制、桌面与平台能力 |

每条开发线使用独立工作树。临时工作通过评审合入，核对完成后清理。
按模块提交，每次只同步明确授权的里程碑。推送前核对目标、完整提交范围、
暂存内容、私有信息、正式文档、构建和同一提交的验收记录。
独立评审通过后只允许快进。不得直接推送主线或改写已公开历史。

## 目录

- `web/` 放浏览器客户端，`web/js/views/` 管理各视图，`web/css/` 管理样式。
- `src/` 是 Python 运行模块的导入根目录。服务使用 `server_*.py`，桌面使用 `gui.py`、`wv2_*.py`、`folderpicker.cs` 和 `lib/`，终端使用 `tg_video_dl.py`，共用逻辑使用 `tvd_*.py`。
- `build/desktop.py` 和 `build/tvg.ico` 用于桌面打包。`Dockerfile` 与 `compose.yaml` 是容器入口。源码运行时仍在仓库根目录查找原有便携数据，打包后仍在可执行文件旁查找。无需移动已有数据。
- `requirements/` 集中管理服务端、Windows 桌面、终端、CI 与质量工具的依赖。带 `-lock.txt` 后缀的文件固定版本和摘要。原 `requirements-名称.txt` 对应 `requirements/名称.txt`。
- `tools/` 与 `.github/workflows/` 保留构建、覆盖率、依赖安全和发布校验。
- `docs/` 保留现行手册。`release-notes/` 在创建候选或发布时存放该版的正式说明。[历史版本](screenshot-archive.md)可由固定标签追溯。

## 独立验收

维护者在隔离的 Windows 和 Linux 工作区检出同一提交，校验私有套件清单，
运行完整 Python 与 Node 测试、[质量检查](quality-checks.md)和依赖安全门禁。
核对每个用例和跨平台跳过原因。空集、丢失用例、失败、覆盖不足或证据过期均阻止签发。
中间文件、测试源码、报告和录屏只留在私有验收环境。

公开仓库通过 `refs/notes/tvd-qa-v1` 保存最小签名结果。它不创建分支或标签。
签名覆盖门禁版本、通过状态、完整提交号、私有清单的 SHA-256 和签发时间。
验证密钥固定在 `tools/verify_qa.py` 中。私有签发密钥只由授权环境保管。
密钥轮换和门禁变更均需独立审查并重跑私有回归。

在对应提交的干净检出目录中运行 `python -I tools/verify_qa.py <完整提交号>`。
`npm test` 直接验证当前提交的结果，需要在命令行可用的 `python`。完整测试和专项回归从独立验收环境运行。
检查需要可读取 `origin` 的 Git 和支持签名验证的 OpenSSH。
签名最长有效七天。缺失、取回失败、密钥不符、未来时间或提交变化都会阻止放行。
PR 校验实际检出的合并提交，变基或重新合并后需要重新验收。
提交与验收记录一并同步，随后核对远端分支和签名。
桌面手动验收保留编译和启动检查，只有通过预检的指定版本才能上传发布文件。开发提交不创建公开预发布。
正式发布还需独立通过版本、构建、镜像、实机和发布门禁。

## Verification · 検証

Run `python -I tools/verify_qa.py <commit>` at the exact checkout with Git and OpenSSH.
Use `npm test` to verify HEAD with Python on the command line. Run individual tests in the private QA checkout.
The signed Windows and Linux result expires after seven days.
[Quality checks](quality-checks.en.md) apply to both platforms.

Git と OpenSSH を使い、対象コミットで `python -I tools/verify_qa.py <commit>` を実行します。
`npm test` は現在のコミットに対する結果を検証します。個別テストは独立環境で実行します。
Windows と Linux の署名付き結果の有効期間は最長 7 日です。
両環境に[品質基準](quality-checks.ja.md)を適用します。
