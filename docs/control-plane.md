# TVD 3.2 本地任务控制台

`--agent` 直接读取本地数据目录，提供任务摘要、增量事件、续传回执和并发设置。普通命令输出一行 UTF-8 JSON，`tui` 打开交互菜单。查询与管理操作不会启动 Telegram 客户端。续传由已登录且使用同一目录的 TVD 桌面或服务进程执行。控制台不使用遥测、远端管理端点或单独的账户凭据。

## 选择数据目录

源码版可执行以下命令。桌面终端包把 `python src/tg_video_dl.py` 换成对应的 TUI 可执行文件。路径指向数据目录本身，目录内的 `tasks/` 存放清单。

```shell
python src/tg_video_dl.py --agent --data-dir ./data capabilities
python src/tg_video_dl.py --agent --data-dir ./data tui --language zh
python src/tg_video_dl.py --agent --data-dir ./data list --limit 20
```

命令行的 `--data-dir` 优先于 `TGDL_DATA_DIR`，两者均省略时沿用程序旁的便携数据目录。检测到多个包含数据的便携目录时，须显式指定数据目录。首次查询会在该目录内建立 `control/index.sqlite3`。使用本机支持 SQLite 文件锁的持久存储。使用 SMB 保存视频时，控制数据库仍应留在本机。

交互菜单支持 `zh`、`en`、`ja`。输入任务编号查看统计，`n` 翻页，`r` 回到最新首页，`p` 调整下一次下载的并发上限，`q` 退出。服务在线时选择任务后可输入 `c` 继续，或输入 `f` 只重试失败项。登录后主菜单初始跟随系统语言，用 `l` 在中文、英文、日文之间循环切换，用 `c` 按当前语言打开任务概览。切换后，新建任务、搜索筛选、预览、任务操作、目录设置、账号管理及下载面板也会使用所选语言。切换仅在本次菜单会话内生效，不改变数据目录、任务内容或 Agent CLI 的 JSON 输出。频道原文、文件名与底层服务返回的诊断信息保留原文。

新建任务时，结果按行编号。翻页后按 `q` 或回车结束浏览，再在排除提示下输入不需要的行号，例如 `1,3,5-8`。此时直接回车表示下载全部，输入 `q` 取消本次选择。编号越界或格式有误会保留当前结果并提示重新输入。设置中的下载目录用于新任务，修改已有任务的目录请进入该任务的设置。若只运行终端版，可从任务菜单继续未完成的下载，也可只重试失败项。

## 查询和跟踪变化

| 命令 | 结果 |
| --- | --- |
| `capabilities` | 本地索引和任务格式版本、回放窗口、服务在线状态 |
| `sync` | 强制重新校验 JSON，返回任务、变化及无效清单数量 |
| `list [--limit N]` | 按任务 ID 升序返回一页摘要，默认 50 条，最多 200 条 |
| `list --after ID --cursor CURSOR` | 接续同一快照，`after` 为空表示该页已到末尾 |
| `show ID` | 重新读取并校验指定任务，返回任务修订、状态计数、总字节和目的地类型 |
| `items ID --if-revision REV [--status STATUS] [--after N] [--limit N]` | 按清单位置读取指定修订的条目，仅给出行号、状态与字节数 |
| `changes CURSOR [--limit N]` | 从给定游标之后的第一条事件开始回放，`more` 为真时用结果中的新游标继续读取 |
| `policy` | 读取并发上限、自适应状态和策略修订 |
| `pending [--task-id ID]` | 查找排队中、派发中或结果待确认的请求 |
| `request REQUEST_ID [--wait SEC]` | 查询一次请求的最新状态，最多等 60 秒 |

以 `list` 返回的 `cursor` 作为增量回放起点。每条事件包含产生时间、修订、事件类型和必要的任务或请求摘要。连续写入可能合并，事件反映已观察到的持久状态，不跟踪每个字节的进度。默认保留最近 4096 条事件。分页中清单发生变化会返回 `snapshot_changed`。游标过旧、来自其他索引或索引已重建时会返回 `snapshot_required`。这两种情况都从首页重新获取快照。

任务控制命令以 `{"ok":true,"result":...}` 或 `{"ok":false,"error":"错误码"}` 返回结果。退出码 0 表示命令成功，2 表示参数或对象无效，3 表示修订或状态冲突，4 表示服务、目录或索引不可用，130 表示中断。续传命令成功只说明取得了回执，实际结果请检查 `result.state`。

便携版离线更新由独立命令 `--agent update` 提供。通过 `--agent update --help` 查看 `check`、`stage`、`apply` 和 `rollback`。该命令使用独立的目录、清单摘要、结果和退出码，不读取控制台的 `--data-dir` 参数。

### 查看条目

先用 `show` 或 `list` 取得任务的 `revision`，再将下例中的 `TASK_ID` 和 `REVISION` 替换为实际值。此查询不需要在线服务或 Telegram 登录。它以只读方式打开已有控制索引，不创建或迁移索引，不修复或改写任务，不触发下载。

```shell
python src/tg_video_dl.py --agent --data-dir ./data show TASK_ID
python src/tg_video_dl.py --agent --data-dir ./data items TASK_ID --if-revision REVISION --status failed --limit 20
```

`items` 数组中的 `position` 从 1 开始，始终是原清单中的位置。它不代表消息 ID，也不会因筛选而重新编号。每项只含 `position`、`status` 和以字节为单位的 `size`，不含文件名、路径、频道、消息正文和错误描述。省略 `--status` 时显示所有条目。可选状态为 `pending`、`done`、`exists`、`failed`、`skipped`、`downloading` 和 `cancelled`。这里显示的是已保存的清单状态，不能作为实时下载进度。

每页默认 50 项，最多 200 项。首屏省略 `--after`。若结果中的 `after` 为数字，保持任务、修订和筛选条件不变，把该数字传给下一次查询的 `--after`。值为 `null` 表示已到末页。每次读取都会重新核对整份任务清单。任务内容、修订或索引版本发生变化后，先用 `show` 更新修订，再从首页开始。没有索引时返回 `snapshot_required`，修订不符时返回 `revision_conflict`。

交互任务概览中，输入 `i1` 可查看本页第一个任务的条目。输入界面列出的数字切换状态筛选，`0` 查看全部，`n` 下一页，`p` 上一页，`q` 返回任务概览。筛选变化时从第一项重新显示。

## 续传与崩溃恢复

先读取目标任务，再传入该任务的 `revision`。以下示例中的大写标记由调用方换成真实返回值。建议调用方生成并保留一个新的 32 位小写十六进制 UUID。同一请求重试时复用它，避免重复派发。

```shell
python src/tg_video_dl.py --agent --data-dir ./data show TASK_ID
python src/tg_video_dl.py --agent --data-dir ./data resume TASK_ID --if-revision REVISION --request-id REQUEST_ID --wait 5
python src/tg_video_dl.py --agent --data-dir ./data request REQUEST_ID
```

只重试失败项可在 `resume` 后加 `--failed-only`。未打开服务或没有已登录客户端时会返回 `service_unavailable`。命令不会自行登录、指定其他保存目录、修改 SMB 配置或调用任意 RPC。

| 回执状态 | 含义及处理 |
| --- | --- |
| `queued` | 服务尚未认领，可用 `cancel REQUEST_ID` 撤销 |
| `dispatching` | 正在调用原续传流程，等待回执，勿重复提交 |
| `accepted` | 原服务确认已接收，通过下载页或任务状态继续查看完成情况 |
| `rejected` | 检查登录、保存位置和任务状态。发生 `revision_conflict` 时重新读取任务 |
| `expired`、`cancelled` | 未派发。切换账户、服务重启或超时后不会自动转交 |
| `unknown` | 进程退出或回执丢失，先核实任务是否已开始。核实后用 `acknowledge REQUEST_ID` 解除保护 |
| `acknowledged` | 已人工核实过不确定结果。此动作不会重新派发任务 |

同目录仅一个服务持有 15 秒的派发租约，正常每 5 秒续租。排队时限为 45 秒，单次派发认领时限为 120 秒。服务认领前和加载实际任务后会分别校验来源。每个任务最多一条未决请求，队列最多容纳 32 条，收到 `queue_full` 时稍后再试。丢失请求 ID 时用 `pending` 找回。网络、权限、另一个正在下载的会话等错误仍由原应用处理。

## 调度与资源限制

先执行 `policy` 读取策略的 `revision`。任务修订与策略修订各自独立。

```shell
python src/tg_video_dl.py --agent --data-dir ./data policy
python src/tg_video_dl.py --agent --data-dir ./data policy --max-parallel 3 --adaptive on --if-revision POLICY_REVISION
```

并发上限范围为 1–8。每次下载开始时取任务原定路数与当前策略上限中的较小值，运行中修改策略留给下一次下载。开启自适应时，连续带宽下降或短窗口多次失败会减少新条目的准入。出现健康传输且队列仍有足够压力时逐路恢复。启动时磁盘余量接近本批所需容量则降至一路。已有的磁盘检查、熔断、暂停、取消和失败重试仍然有效。执行器分别限制磁盘、网络、计算、外部服务、控制查询和紧急操作的在途与排队数量。队列饱和时返回 HTTP 503 和重试提示。

## 数据兼容与排障

- 任务 JSON 和既有备份仍由下载器负责。索引重建不会重写任务、媒体、登录状态或配置。损坏、格式超前、身份不符或路径不安全的清单会标记无效，禁止提交续传。
- 快照可复用文件身份、大小和修改时间均一致的摘要。手工复制或恢复一批文件后执行 `sync` 进行完整复查。
- `rebuild` 从现有 JSON 重建可读索引，保留并发策略与回执，旧游标失效。若存在未决请求，先用 `pending` 核对并处理。
- 数据库本身无法读取时，先停止使用该目录的所有 TVD 进程，完整备份数据目录并保留原 `control/`。遇到更新版本的索引先使用兼容版本。确实损坏且无法恢复时，可在停机状态下将整个 `control/` 改名留存，再运行 `sync` 创建新库。新库无法恢复旧策略、回执和事件，先核实未决下载再继续。
- 控制数据库只存必要的本地调度信息、任务 ID、计数、校验摘要和事件。目录访问权限同时决定本地控制权限。请保护数据目录，避免公开原始索引、回执和任务清单。

## 已认证服务的读取接口

现有客户端可用与 RPC 相同的认证方式向 `/control/v1/{operation}` 发送 POST 请求，正文为 JSON 对象，最多 4096 字节。支持 `capabilities`、`snapshot`、`show`、`changes`、`policy`、`pending` 和 `request`。无参数时传 `{}`，其余参数名与 CLI 对齐，`show` 使用 `task_id`，`request` 使用 `request_id`。成功时直接返回相应结果对象。该接口只读，访客模式不可用，续传和策略变更仅通过本地控制台发起。

## 从本机搜索并开始下载

先在同一数据目录的桌面或服务进程完成登录。以下示例中的频道和请求编号需要替换，执行 create 会开始实际下载。每项新操作生成一个独立的 32 位小写十六进制 UUID。网络延迟或终端中断时保留原编号。

```shell
python src/tg_video_dl.py --agent --data-dir ./data search --channel @example --query demo --limit 10 --request-id aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --wait 10
python src/tg_video_dl.py --agent --data-dir ./data result aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --wait 30
python src/tg_video_dl.py --agent --data-dir ./data destinations --request-id bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb --wait 5
python src/tg_video_dl.py --agent --data-dir ./data create --search-id aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --positions 1,3 --request-id cccccccccccccccccccccccccccccccc --wait 10
```

- 先检查外层 ok，再看 result.state。queued 和 dispatching 表示仍在处理，用 result 加原请求编号继续查。每次等待上限 60 秒。搜索最多返回 100 项，默认 30 项，只搜索公开频道用户名下的频道视频。请勿把秘密写入命令行或查询词。
- 搜索 done 后，按 items 中从 1 开始的 position 选择。可用 mid、size（字节）和 duration（秒，可能为空）筛选。更换账号、重启服务或预览被清理后需重新搜索。重复序号和越界选择会被拒绝。
- create 默认沿用应用下载目录。桌面版可追加 `--smb-id <destinations 返回的完整编号> --subdir clips`。仅列出可用于交付的已验证目标。子目录相对该目标，不能传入主机、共享路径或凭据。验证失败时不改投本地目录。
- 创建操作 done 表示任务已提交。用返回的 task_id 调用 show 或 items 检查下载结果。同编号同参数只读原回执，变更参数会返回 request_id_conflict。failed 查看 reason。expired 表示未派发，服务恢复后该请求仍保持过期。unknown 表示派发结果不确定，应先核对任务和文件，避免重复创建。
- 如果返回 task_saved，任务已落盘，但下载未能启动。保留回执中的 task_id，用 show 核对任务和 revision，确认账号与保存位置后使用 resume 恢复。不要换请求编号重新 create。派发中或 unknown 返回的 task_id 是预先登记的查询编号，任务可能尚未写入。先用 show 核对，等待执行状态明确后再操作。SMB 交付后本地暂存副本仍会占用空间。
- 这些命令只在本机使用。请限制数据目录访问权限。排队期间数据库暂存搜索条件或所选位置，领取后清空请求正文。回执保留请求摘要、结果元数据或任务编号。远程只读接口的可用操作保持不变。
