"""Configuration JSON and legacy data-directory migration services."""
import json
import os
import pathlib
import sys

import taskport
from tvd_storage import _read_task_payload


PORTABLE_DATA_NAMES = {
    "zh": "TG视频下载器数据",
    "en": "TG Video Downloader Data",
    "ja": "TG動画ダウンローダーデータ",
}


def application_directory():
    """Keep portable data beside the executable or at the checkout root."""
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    here = pathlib.Path(__file__).resolve().parent
    # Repository modules live in src/. Container and Unix packages install
    # the same modules directly into app/ alongside the web assets.
    return here.parent if here.name == "src" else here


def portable_data_language(language=None):
    """Use the host locale only to name a completely new portable data root."""
    if language is None:
        import locale
        try:
            language = locale.getlocale()[0]
        except (ValueError, TypeError):
            language = None
    key = str(language or "").lower().replace("-", "_")
    if key.startswith(("zh", "chinese")):
        return "zh"
    if key.startswith(("ja", "japanese")):
        return "ja"
    return "en"


def portable_data_directory(app_dir, language=None):
    """Find a single existing portable root without reading or moving data.

    A populated previous location always wins over an empty new-language
    folder; if more than one contains data, use a fixed historical precedence
    independent of locale, and do not merge, rename, or overwrite anything.
    The first element is the directory, the second indicates ambiguity.
    """
    app_dir = pathlib.Path(app_dir)
    paths = [app_dir / name for name in PORTABLE_DATA_NAMES.values()]
    existing = [path for path in paths if path.is_dir()]
    def has_data(path):
        return any((path / name).exists() for name in (
            "tg_config.json", "tg_session.session", "tg_session_alt1.session",
            "tasks", "downloads",
        ))
    populated = [path for path in existing if has_data(path)]
    if populated:
        return populated[0], len(populated) > 1
    if existing:
        return existing[0], len(existing) > 1
    return app_dir / PORTABLE_DATA_NAMES[portable_data_language(language)], False


def load_config(*, config_path):
    if config_path.exists():
        try:
            return json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_config(cfg, *, data_dir, config_path):
    # T56 Bug5：原子写（同目录 tmp + os.replace）——崩溃至多留 .tmp
    # 残文件（由 ensure_dirs_and_migrate 启动清理），cfg 永远是旧值或
    # 新值二选一，杜绝写一半的劈叉文件。同目录 rename 不跨卷。
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = config_path.with_name(config_path.name + ".tmp")
    tmp.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, config_path)


def get_download_root(cfg, *, default_root):
    """下载根目录：配置中可自定义，默认数据目录下 downloads"""
    raw = (cfg or {}).get("download_root")
    root = pathlib.Path(raw) if raw else default_root
    taskport.check_download_root(root)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _copied_smb_spool(task, task_root, download_root):
    """Rebase a copied portable task to its existing private cache only.

    Never open the recorded old folder, create a missing spool, move files,
    or change the destination/profile. The delivery preflight still verifies
    the profile and every item before any network access.
    """
    import re
    from tvd_smb_task_delivery import is_local_folder

    task_id = task.get("id")
    raw = task.get("folder")
    if (not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", task_id)
            or not isinstance(raw, str) or not raw):
        return None
    if raw.startswith(('\\\\', "//")):
        return None
    old = pathlib.PureWindowsPath(raw) if '\\' in raw else pathlib.PurePath(raw)
    if (not old.is_absolute() or ".." in old.parts or len(old.parts) < 4
            or old.name != task_id or old.parent.name != "smb-spool"):
        return None
    data = pathlib.Path(task_root).parent.absolute()
    # Only the known portable data-root layouts, never an arbitrary old path.
    if old.parent.parent.name not in set(PORTABLE_DATA_NAMES.values()) | {data.name}:
        return None
    target = data / "smb-spool" / task_id
    if str(target) == raw or not is_local_folder(target):
        return None
    try:
        target.relative_to(pathlib.Path(download_root).absolute().resolve())
    except ValueError:
        return target
    return None


def relocate_imported_tasks(*, task_root, load_config, get_download_root,
                            save_task, schema_version=1):
    """Repair task folders after a data directory is copied to another machine.

    Task JSON stores absolute paths, so a copied ``tasks`` directory can point
    at a path that only existed on the source machine (for example
    ``C:\\Users\\old\\...\\TG视频下载器数据\\downloads``). For every task whose
    folder is missing, re-anchor it under this instance's current download
    root while preserving the trailing channel folder when possible.

    This is intentionally startup-only, conservative, and idempotent:
    existing folders are never rewritten, and a missing task folder with no
    recognizable name falls back to the current root instead of creating a
    path from another machine.
    """
    # Native NAS tasks use explicit volume mappings. A missing share must
    # never redirect an existing task into an unrelated default directory.
    if taskport.nas_scope_active():
        return []
    cfg = load_config()
    try:
        root = get_download_root(cfg)
    except (OSError, RuntimeError):
        # Leave tasks untouched until the user restores directory access.
        return []
    changed = []
    if not task_root.exists():
        return changed
    for path in task_root.glob("*.json"):
        try:
            if taskport.is_reparse_point(path):
                continue
            task, _, _, _ = _read_task_payload(
                path, path.stem, schema_version=schema_version)
        except (OSError, ValueError):
            continue
        if task is None:
            continue
        raw = str(task.get("folder") or "").strip()
        if not raw:
            continue
        if "smb_destination" in task:
            # SMB folders are private local cache paths, never ordinary
            # destination folders. Do not apply generic relocation to them.
            target = _copied_smb_spool(task, task_root, root)
            if target is not None:
                try:
                    task["folder"] = str(target)
                    if save_task(task, force=True):
                        changed.append((task["id"], raw, str(target)))
                except OSError:
                    pass
            continue
        old = pathlib.Path(raw).expanduser()
        # Keep a migrated channel's full path even if its directory was
        # intentionally removed. Never flatten it into a same-name sibling.
        if task.get("preserve_folder") is True or old.exists():
            continue
        # Keep the last path component (usually the channel folder) when it
        # is safe; otherwise use the current root. Parse both separators so a
        # Windows task copied into a Linux/NAS data volume (and vice versa)
        # does not turn the whole foreign path into one directory name.
        leaf = raw.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        try:
            target = taskport.resolve_folder(leaf or ".", root)
        except ValueError:
            print(f"[task] relocation_reject id={task['id']} reason=unsafe_folder")
            continue
        # If the copied task still has an old folder on this machine, the
        # leaf may already be a valid but unrelated sibling. Do not overwrite
        # it: leave that task untouched so the user can choose the correct
        # destination explicitly in the editor.
        if target.exists():
            continue
        try:
            target.mkdir(parents=True, exist_ok=True)
            task["folder"] = str(target)
            # force=True bypasses the startup write coalescer. A plain
            # save_task here could leave the repaired path only in memory
            # until the process exits, so a copied-data user would see the
            # same bad folder on the next launch.
            if save_task(task, force=True):
                changed.append((task["id"], raw, str(target)))
        except OSError:
            continue
    if changed:
        print(f"[task] 已自动重定位 {len(changed)} 个迁移任务的保存目录")
    return changed


def ensure_dirs_and_migrate(*, app_dir, data_dir, data_dir_name, config_path,
                            default_root, task_root, reconcile_session_promotion,
                            reconcile_phones, load_config, relocate_imported_tasks):
    """生成数据目录及子目录；旧版本（数据散在程序目录）配置自动迁入。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    default_root.mkdir(parents=True, exist_ok=True)
    task_root.mkdir(parents=True, exist_ok=True)

    # 旧版布局：tg_config.json / tg_session.session 在程序目录
    # Only the default portable profile inherits legacy files beside the app.
    # An explicitly chosen data directory must never import another login.
    portable = (app_dir / data_dir_name).resolve() == data_dir.resolve()
    if portable and not config_path.exists():
        old_cfg = app_dir / "tg_config.json"
        if old_cfg.exists():
            try:
                config_path.write_bytes(old_cfg.read_bytes())
                old_sess = app_dir / "tg_session.session"
                new_sess = data_dir / "tg_session.session"
                if old_sess.exists() and not new_sess.exists():
                    new_sess.write_bytes(old_sess.read_bytes())
                print(f"（已把原有配置和登录信息迁移到 {data_dir_name}\\））")
            except Exception:
                pass

    # T56 Bug5：原子写崩溃残留的 .tmp 清理（tmp 只可能来自 save_config
    # 中途崩溃，此时 cfg 本体仍是完整旧值，残文件无保留意义）
    tmp_cfg = config_path.with_name(config_path.name + ".tmp")
    if tmp_cfg.exists():
        try:
            tmp_cfg.unlink()
            print("[acct] 已清理上次崩溃残留的配置临时文件")
        except OSError:
            pass

    # T56 Bug5：提升流程中断对账（零网络；正常态零动作）
    reconcile_session_promotion()

    # T59：异常手机号启动对账（只标记不删除；零网络；正常态零写盘）
    reconcile_phones(load_config())

    # T21：tasks 目录原子写残留 .*.json.tmp 清理（只清 tmp，绝不碰 bak）
    try:
        candidates = list(task_root.glob("*.json.tmp"))
        candidates.extend(task_root.glob(".*.json.*.tmp"))
        candidates.extend(task_root.glob(".*.json.*.restore.tmp"))
        for tmp_task in candidates:
            try:
                tmp_task.unlink()
            except OSError:
                pass
    except OSError:
        pass

    # Copied data directories retain absolute task folders from the source
    # machine. Repair those once at startup so the task library/editor do not
    # show unusable paths after moving the data directory between devices.
    relocate_imported_tasks()
