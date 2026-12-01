# NAS 部署与测试规范手册（v2.7.2 实战版）

> 适用：TG 视频下载器的群晖 DSM / 飞牛 fnOS / 通用 Docker NAS 部署。
> 目标：让后续会话按同一套顺序完成“发布前核对 → 预拉镜像 → 切换 → 健康检查 → 功能验收 → 回滚演练 → 证据归档”。
> 本文不保存任何真实内网地址、账号口令、`.session`、`auth.json` 或 `.setup-token`。

## 0. 基线事实

本手册以 v2.7.2 的实际部署为基线：

| 项目 | 值 |
| :-- | :-- |
| 发布版本 | `v2.7.2` |
| Git 提交 | `1d04b81` |
| 上一稳定版 | `v2.7.1`，提交 `e83d4ba` |
| 固定镜像 | `ghcr.io/xmiqz/tg-video-downloader:v2.7.2` |
| GHCR 多架构 manifest | `amd64` + `arm64` |
| 容器名 / 端口 | `tg-video-downloader` / `8787` |
| 运行用户 | `10001:10001` |
| 数据根 | 容器内 `/data` |
| 回滚镜像 | 切换前将当前镜像打为 `tgv-rollback:<上一版本>` |

> **后续版本提示**：本文出现的 `v2.7.2`、`1d04b81`、`v2.7.1` 都是 v2.7.2 实战值，只作示例；下一轮必须把全文替换成本轮实际版本、提交短 SHA 与回滚标签。

> v2.7.2 当时两台 NAS 均为 `linux/arm64`，本轮以 `uname -m` 实测为准。不要因为宿主机是 NAS 就假设一定是 amd64；切换前必须用 `docker image inspect` 核对实际架构。

## 1. 适用范围与硬性规则

### 1.1 适用场景

- 正式版本发布后的 NAS 升级与验收。
- 候选镜像在群晖 / 飞牛上的兼容性验证。
- 回滚、迁移部署目录、修复 `.env` 覆盖问题。
- 后续会话接手时快速恢复部署上下文。

### 1.2 不可违反的规则

1. 不删除用户数据卷、不删除 bind mount 数据目录，不用 `docker compose down -v`。
2. 不直接把代码推到 `main`；发布必须走短期分支、PR、CI、Squash 合并、Tag。
3. Tag 创建后不可移动；修复必须发新的 patch 版本。
4. 不把 Token、密码、`.session`、`auth.json`、`.setup-token` 或真实内网地址写进仓库、截图或 Release Notes。
5. 切换镜像前必须保留上一版本镜像和可执行的回滚路径。
6. 容器固定 `10001:10001`；bind mount 必须提前设置属主，不要用 PUID/PGID 绕过。
7. 不以“容器 running”代替健康检查；必须核对 `/healthz` 的 `version` 与 `build`。
8. 不在没有备份的情况下做跨版本升级或数据目录迁移。

## 2. 发布前核对（在任何 NAS 操作之前）

### 2.1 Git 与 CI

```powershell
git status --short --branch
git log -1 --oneline
git rev-parse "refs/tags/<目标版本>^{}"
```

必须确认：

- 当前工作区没有混入 `deploy/`、临时包、个人数据或未跟踪截图。`deploy/` 是本机私有目录，保持未跟踪，不要提交也不要删除。
- 目标 Tag 指向已通过 CI 的 `main` 提交。
- `ci`、桌面 `build-release`、`container` 三条工作流均成功。

### 2.2 Release 与 GHCR

必须核对：

- GitHub Release 非 prerelease、非 draft。
- 桌面资产数量与发布规范一致（当前为 10 个）。
- 资产与 Tag 对应同一个提交。
- GHCR 的目标版本、`stable`、`latest` 指向同一 manifest。
- manifest 同时包含 `linux/amd64` 与 `linux/arm64`。

若 NAS 没有 `buildx` / `manifest` 命令，可在 GitHub 包页面查看 manifest，或在有 Docker 的本机执行 `docker buildx imagetools inspect`；不要把 token 写入文件或聊天记录。

### 2.3 记录回滚目标

在 NAS 上先读取当前实际镜像，不要只看 `.env`：

```bash
docker inspect tg-video-downloader \
  --format '{{.Config.Image}} {{.Image}} {{.State.Health.Status}}'
```

切换前执行：

```bash
docker tag "<当前镜像>" "tgv-rollback:<上一版本>"
docker image inspect "tgv-rollback:<上一版本>" \
  --format '{{.Id}} {{.Architecture}}'
```

如果当前镜像已被 Docker 清理，先重新拉取上一版本，再打回滚标签；不要在没有回滚镜像的情况下切换。

## 3. 本机口令与私有清单（只在本机使用）

### 3.1 口令原则

本机历史上使用过 `TVG_NAS_PASSWORD` 作为当前 PowerShell 会话的临时环境变量。**口令本身不在仓库中，也不要写进本手册。**

后续会话按以下优先级取得口令：

1. 用户提供的本机私有部署清单或密码管理器。
2. 当前会话已由用户显式设置的 `TVG_NAS_PASSWORD`。
3. 以上都没有时，直接向用户询问；不要从旧日志批量猜测，也不要在聊天中回显候选口令。

不要把口令写进 `.ps1`、`.env`、README、Issue、提交信息、终端历史或截图。推荐只在单个 PowerShell 会话中临时设置：

PowerShell 7：

```powershell
$env:TVG_NAS_PASSWORD = Read-Host "NAS 口令" -AsSecureString |
  ConvertFrom-SecureString -AsPlainText
```

Windows PowerShell 5.1（不支持 `-AsPlainText`，用 `SecureString` 转换，不打印明文）：

```powershell
$secure = Read-Host "NAS 口令" -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
  $env:TVG_NAS_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr)
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
}
```

执行 SSH/Paramiko 脚本时只读取环境变量，不打印变量值。脚本结束后关闭当前终端会话。

### 3.2 本机私有清单模板

真实值只保存在本机私有位置，不提交到仓库。建议使用下面的表结构：

| 角色 | 地址 | SSH 用户 | 数据目录 | Compose 目录 | 端口 | 当前版本 | 回滚标签 |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| 群晖 DSM | `<本机私有地址>` | `<本机私有用户>` | `<本机私有路径>` | `<本机私有路径>` | `8787` | `<版本 / SHA>` | `tgv-rollback:<上一版本>` |
| 飞牛 fnOS | `<本机私有地址>` | `<本机私有用户>` | `<本机私有路径>` | `<本机私有路径>` | `8787` | `<版本 / SHA>` | `tgv-rollback:<上一版本>` |
| 其它 / 临时 | `<本机私有地址>` | `<本机私有用户>` | `<本机私有路径>` | `<本机私有路径>` | `<端口>` | `<版本 / SHA>` | `tgv-rollback:<上一版本>` |

> 地址、用户名、路径都属于本机部署事实；可以写进私有清单，但不要写进仓库文档。本文后续统一用 `NAS_HOST`、`NAS_SSH_USER`、`NAS_DATA_DIR`、`NAS_COMPOSE_DIR` 表示。

## 4. NAS 预检

对每台 NAS 分别执行，不能只检查一台后推断另一台。

### 4.1 基础信息

```bash
hostname
uname -m
id -un
docker version
docker compose version
```

记录：

- CPU 架构：`x86_64` 或 `aarch64`。
- Docker / Compose 版本。
- 是否有 `sudo` 权限。
- 群晖与飞牛的 `docker` 可执行文件路径可能不同，按实际 `command -v docker` 结果执行。

### 4.2 当前容器

```bash
docker ps --format '{{.Names}}|{{.Image}}|{{.Status}}|{{.Ports}}'
docker inspect tg-video-downloader \
  --format '{{json .Config.Env}}'
docker inspect tg-video-downloader \
  --format '{{json .Mounts}}'
docker inspect tg-video-downloader \
  --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}|{{index .Config.Labels "com.docker.compose.project.config_files"}}|{{index .Config.Labels "com.docker.compose.project"}}'
curl -fsS http://127.0.0.1:8787/healthz
```

确认：

- 容器名确实是 `tg-video-downloader`，端口 `8787`。
- 数据挂载路径没有变化。
- 当前 `.env` 是否覆盖了 `TGVD_IMAGE`。
- Compose 标签指向持久目录，而不是 `/tmp` 临时文件。
- `/healthz` 的 `version` 与 `build` 与当前实际镜像一致。

### 4.3 目录与权限

```bash
stat -c '%U:%G %a %n' "$NAS_DATA_DIR"
df -h "$NAS_DATA_DIR"
df -h /tmp
```

要求：

- bind mount 数据目录属主为 `10001:10001`，或至少保证容器内 uid 10001 可读写。
- 数据盘有足够空间。
- 不要把 `.env`、Compose 或数据目录放到会被系统清理的 `/tmp`。

## 5. 预拉镜像与架构确认

在切换容器之前先拉取，失败时旧容器继续运行。

```bash
docker pull "ghcr.io/xmiqz/tg-video-downloader:<目标版本>"
docker image inspect "ghcr.io/xmiqz/tg-video-downloader:<目标版本>" \
  --format '{{.Id}} {{.Architecture}} {{.Os}}'
docker buildx imagetools inspect "ghcr.io/xmiqz/tg-video-downloader:<目标版本>"
```

验收：

- 实际镜像架构与 NAS 架构一致。
- manifest 同时含 `amd64` 与 `arm64`。
- 拉取 digest 与 GitHub Release 对应的 GHCR digest 一致。

若 NAS 没有 `docker buildx`，备选 `docker manifest inspect "ghcr.io/xmiqz/tg-video-downloader:<目标版本>"`；两者都不可用时，用 GitHub 包页面或本机 Docker 核对 manifest，不要跳过架构确认。

GHCR 拉取失败时先按错误类型分流：

1. TLS 握手失败、连接超时、DNS 解析失败：属于网络类，才按下面的顺序重试。
2. `manifest unknown`：目标版本尚未发布或 tag 写错，重试无效，回到 Release/GHCR 页面核对。
3. `unauthorized` / `denied`：包可见性或登录凭据问题，重试无效，先修正权限。

确认是 TLS/网络瞬断后，处理顺序：

1. 重试 `docker pull`，最多 3–5 次，间隔数秒。
2. 检查出口 DNS/TLS 与 NAS 时间。
3. 仍失败时，才考虑从另一台已成功拉取的设备转存；转存后必须校验镜像 ID/digest。
4. 不要把“拉取失败”误判为镜像不存在；先确认 manifest 与网络。

## 6. 持久化部署目录

### 6.1 为什么不能只用 `/tmp`

历史部署曾把临时 Compose 放在 `/tmp`。NAS 重启或系统清理 `/tmp` 后，后续 `docker compose up` 可能找不到原部署文件，或在错误的目录下启动。正式升级必须把 Compose 和 `.env` 放到持久目录。

### 6.2 目录约定

使用本机私有清单中的实际路径。典型结构：

```text
NAS_COMPOSE_DIR/
  compose.yaml       # 与当前发布版本一致
  .env               # TGVD_IMAGE / TGVD_DATA_DIR，权限 600
  data/              # bind mount，属主 10001:10001
```

### 6.3 写入 `.env`

`.env` 只包含部署参数，不包含 SSH 口令或管理员密码：

```dotenv
TGVD_IMAGE=ghcr.io/xmiqz/tg-video-downloader:<目标版本>
TGVD_DATA_DIR=<NAS_DATA_DIR>
```

写入后：

```bash
chmod 600 "$NAS_COMPOSE_DIR/.env"
chmod 644 "$NAS_COMPOSE_DIR/compose.yaml"
```

如通过 SSH 远程写入，使用 `base64` 或 `printf` 传输，避免 shell 引号破坏路径；不要把口令拼进命令行历史。

## 7. 切换与健康检查

### 7.1 切换命令

```bash
docker compose \
  -p tg-video-downloader \
  -f "$NAS_COMPOSE_DIR/compose.yaml" \
  --project-directory "$NAS_COMPOSE_DIR" \
  up -d --no-build --no-deps --force-recreate tg-video-downloader
```

说明：

- `--project-directory`：确保 `.env` 从部署目录读取，而不是当前工作目录。
- `--no-build`：使用预拉镜像，不在 NAS 上重新构建。
- `--no-deps`：不牵连其它服务。
- `--force-recreate`：确保 `.env` 中的新镜像真正生效。

### 7.2 等待健康

```bash
for i in $(seq 1 60); do
  curl -fsS http://127.0.0.1:8787/healthz && break
  sleep 5
done
docker inspect tg-video-downloader \
  --format '{{.State.Health.Status}}|{{.Config.Image}}'
```

必须同时满足：

- `ok: true`。
- `version` 等于目标版本。
- `build` 等于目标提交短 SHA。
- 容器 `State.Health.Status` 为 `healthy`。
- 端口映射仍为 `8787`。
- 数据挂载路径未改变。

群晖刚启动时可能短暂显示 `health: starting`，至少等待 90–120 秒再判定；最终以 `docker inspect` 的 `Health.Status` 为准，超时仍不健康则回滚。

### 7.3 切换后记录

记录以下证据到本机私有验收记录，不提交到仓库：

- 两台 NAS 的 `version` / `build` / `health`。
- `docker inspect` 的镜像、挂载、用户、Compose 文件路径。
- 镜像 digest 与 manifest 架构。
- 回滚标签 ID。

## 8. v2.7.2 专项验收清单

### 8.1 通用

- [ ] 两台 NAS 的 `/healthz` 字段为 `version=v2.7.2`、`build=1d04b81`。
- [ ] 容器均为 `healthy`，无重启循环。
- [ ] `TGVD_DATA_DIR=/data` 与 bind mount 正确。
- [ ] 原任务清单、Telegram 登录态、下载目录均保留。
- [ ] `.env` 权限为 `600`，Compose 文件为 `644`。

> 群晖 DSM 的 ACL 可能让 `stat` 结果与预期不同；权限异常时先检查 ACL，再判断是否需要 `chmod`。

### 8.2 下载中页面

- [ ] 舞台顶部/任务舱显示“已下载 / 总大小”。
- [ ] 桌面宽度下状态带显示总大小；390 窄屏状态带隐藏体积，以舞台画布显示为准。
- [ ] 任务组头显示“完成数 + 已下载 / 总大小”。
- [ ] 账号池显示真实“下载中 N 路”，不再在舞台下载时显示“空闲”。
- [ ] 多条任务时，账号池“下载中 N 路”按全部任务快照统计，等于所有任务中状态为“下载中”的条目数，不是当前焦点任务的 worker 数。
- [ ] 切换任务焦点只改变任务舱内容，顶部汇总保持全量。

### 8.3 任务库与设置

- [ ] 任务库卡片显示容量，扫新入口可用。
- [ ] 设置页账号状态显示在线 / 限流 / 下载中。
- [ ] 每日壁纸暗图、亮图下文字仍可读。
- [ ] 删除/中止等危险按钮在壁纸主题下可辨识。

### 8.4 容器重启与持久性

```bash
docker restart tg-video-downloader
```

重启后再次检查 `/healthz`、任务库、登录态与下载目录。不得用 `down -v` 验证。

### 8.5 回滚演练

正式回滚前先备份 `/data`。演练步骤：

1. 备份当前数据与部署文件：

   ```bash
   test -f "$NAS_COMPOSE_DIR/.env" || touch "$NAS_COMPOSE_DIR/.env"
   cp "$NAS_COMPOSE_DIR/.env" "$NAS_COMPOSE_DIR/.env.bak.$(date +%Y%m%d%H%M%S)"
   cp "$NAS_COMPOSE_DIR/compose.yaml" "$NAS_COMPOSE_DIR/compose.yaml.bak.$(date +%Y%m%d%H%M%S)"
   ```

2. 确认 `.env` 同时保留 `TGVD_DATA_DIR`，并记录当前挂载：

   ```bash
   grep '^TGVD_DATA_DIR=' "$NAS_COMPOSE_DIR/.env"
   docker inspect tg-video-downloader --format '{{json .Mounts}}'
   ```

3. 只替换 `TGVD_IMAGE` 键为 `tgv-rollback:<上一版本>`，不要整文件覆盖：

   ```bash
   sed -i '/^TGVD_IMAGE=/d' "$NAS_COMPOSE_DIR/.env"
   printf 'TGVD_IMAGE=%s\n' 'tgv-rollback:<上一版本>' >> "$NAS_COMPOSE_DIR/.env"
   if ! grep -q '^TGVD_DATA_DIR=' "$NAS_COMPOSE_DIR/.env"; then
     echo '提示：.env 未设置 TGVD_DATA_DIR；如使用 bind mount，请先补上，否则会落到命名卷。'
   fi
   ```

4. 用完整参数重建并核对健康：

   ```bash
   docker compose \
     -p tg-video-downloader \
     -f "$NAS_COMPOSE_DIR/compose.yaml" \
     --project-directory "$NAS_COMPOSE_DIR" \
     up -d --no-build --no-deps --force-recreate tg-video-downloader
   curl -fsS http://127.0.0.1:8787/healthz
   docker inspect tg-video-downloader \
     --format '{{.State.Health.Status}}|{{.Config.Image}}'
   ```

5. 核对任务库、登录态、下载目录仍在，`/healthz` 的 `version` 与 `build` 为上一版本。
6. 把 `TGVD_IMAGE` 换回目标镜像，复用第 4 步的完整命令重建，再确认 `version`、`build`、健康状态与挂载均恢复。

如果回滚镜像不存在，先拉取上一版本并重新打 `tgv-rollback`，不要删除数据或重建卷。

## 9. 失败处理

| 症状 | 优先检查 | 处理 |
| :-- | :-- | :-- |
| 拉取超时 / TLS 瞬断 | 出口网络、DNS、NAS 时间 | 重试 3–5 次；仍失败再考虑转存 |
| 容器 `unhealthy` | `docker logs`、端口、数据权限 | 等待启动窗口；仍失败则回滚 |
| `version` 仍是旧版本 | `.env` 是否覆盖 `TGVD_IMAGE`、Compose 文件是否旧 | 修正 `.env`，`--force-recreate` |
| `Permission denied` | bind mount 属主 | `chown -R 10001:10001 <data>`；不要改 PUID |
| 找不到 Compose 文件 | 是否仍在 `/tmp` | 迁到持久目录，更新标签来源 |
| 任务/登录态丢失 | 是否误用了新卷或空目录 | 立即停止，核对挂载路径；不要继续写入 |

## 10. 交付证据模板

以下内容写入本机私有验收记录，提交到仓库前必须脱敏：

```text
版本：<目标版本>
提交：<7位SHA>
镜像：<目标镜像>
GHCR digest：<填写>
manifest 架构：amd64, arm64

群晖：
  当前镜像：<填写>
  数据目录：<本机私有路径>
  Compose：<本机私有路径>
  health：<version/build/status>
  回滚：<回滚标签>

飞牛：
  当前镜像：<填写>
  数据目录：<本机私有路径>
  Compose：<本机私有路径>
  health：<version/build/status>
  回滚：<回滚标签>

后端：已执行 / 未执行；结果：<填写>
前端：已执行 / 未执行；结果：<填写>
```

## 11. 相关文档

- [Docker / NAS 部署手册](./docker-nas.md)
- [NAS 备份 / 升级 / 回滚手册](./nas-backup-restore.md)
- [NAS 反向代理部署手册](./nas-reverse-proxy.md)
- [README · Docker / NAS](https://github.com/xmiqz/tg-video-downloader#docker--nas)
- [使用说明 · Docker / NAS](./使用说明.md)
