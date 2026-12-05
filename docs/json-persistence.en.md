# JSON task persistence and recovery

## Write contract (introduced in v2.8.0)

Tasks still use formatted UTF-8 JSON and schema v1. A missing `schema_version` is treated as v1. Only one running instance may write to a data directory; do not edit task files while TVD is running.

Updates write to an exclusively created temporary file in the same directory, flush it with `fsync`, and publish it with `os.replace`. The primary file contains the old or the new value, not a partial write. The old primary is staged as `<id>.json.previous-<uuid>`. The `.bak1` / `.bak2` / `.bak3` rotation happens only after replacement succeeds. If replacement fails, backups are not rotated. If post-replacement rotation fails, TVD preserves the staged copy and records `rotate_error`. Backup rotation is not a multi-file atomic transaction: a power failure or process termination can leave staged copies. Linux directory `fsync` is best-effort; these steps do not guarantee power-loss durability on Windows, NAS devices, or network filesystems.

Ordinary updates do not overwrite a corrupt primary, an ID mismatch, or a newer unsupported schema. Startup migration uses the same version and structural checks. Read recovery can select a valid backup from `.bak1` through `.bak3` while preserving a corrupt primary; newer schemas are not downgraded. `previous-*` files are candidates for manual recovery and are not loaded or cleaned up automatically.

## Manual recovery

Stop every TVD instance and background service, then copy the entire data directory to a separate safe location. In a plain-text editor, check the IDs, schema versions, and `items` in the primary file, backups, and staged copies. Keep the originals. In your working copy, restore only a version you have verified to the primary JSON of the same ID. Do not judge validity from the filename or modification time alone. Restart TVD and check the tasks and files. Deleting a task does not delete its historical backups. Do not import backups as new tasks.

A missing primary is not recovered automatically because it may have been deleted intentionally. Inspect historical backups manually with TVD stopped. Unknown message sources are preserved verbatim; their items are rejected for download rather than guessed. An empty source in legacy data is interpreted as a channel.

## Write queue and multi-task operations

Within one process, a shared I/O lock serializes writes, deletions, and recovery. Successful deletion cancels queued snapshots and retires the ID within the process and data directory. A late snapshot cannot recreate it, and a read does not restore a missing primary from backup. Historical backups remain available for manual recovery with TVD stopped. Failed deletion does not cancel existing queued writes.

Background errors are isolated to individual write requests. A snapshot receives at most three attempts; a newer snapshot supersedes an older one. A `False` return from `force` means persistence was not confirmed, not that the write has been rolled back. A retry may succeed later. On exit TVD stops accepting new writes and attempts to drain the queue without starting a competing writer. Writes beyond the shutdown deadline are not guaranteed to complete.

When a GUI or TUI operation splits a selection into several tasks, it creates files individually without overwriting existing ones. On failure it tries to remove tasks already created by that batch in reverse order and reports the IDs it could not roll back. Import uses the same compensation. Creation and rollback are not atomic across a power failure and can leave some tasks visible. Empty folders already created and media files are not removed. After an interruption, check the Task Library before retrying.

## Task export versus a full backup

In **Settings → Task import / export**, select one or more tasks to create a formatted UTF-8 JSON bundle. The v1 bundle remains compatible and supports optional `item_count` validation. The exporter no longer truncates item counts, message bodies, or quoted text. Old bundles without `item_count` can still be imported, but previously truncated data cannot be recovered. Empty tasks are preserved. Missing `items`, mismatched counts, or unknown sources invalidate the entire bundle. Upgrade the receiving instance to v2.8.0 or newer first: older importers may skip empty tasks, change numeric channel IDs, or truncate quoted text.

Bundles carry portable task metadata, not lossless backups of the original task JSON. Import assigns a new ID and creation time and sets all items to `pending`. Historical errors, pending renames, original names, download status, unknown extension fields, and media bytes are not carried over. Repeated imports create new records rather than overwrite tasks. Destination path components are validated. Parent traversal, absolute paths, drive letters, reserved device names, symbolic links, and reparse points are rejected. Only the last folder name is exported from an external source directory. Imports do not copy media. A same-named finished file can be recognized under the existing size check, but size alone does not prove its contents match. Verify the channel, files, and folders after import.

The HTTP RPC request limit is 1 MiB including the JSON envelope. If an export exceeds the limit, it fails explicitly and produces no truncated bundle. Export smaller batches; if one task alone is too large, migrate the full directory offline. The formatted JSON file can be larger than the compact request body.

For a full backup, stop downloads and shut down all instances normally. Copy the original task JSON, historical backups, configuration, and media you want to keep. Custom download folders can be outside the data directory. To preserve resumable data, keep matching-generation `.dl`, `.dl.meta`, and `.dl.partN.done` files. The resume identity includes the original task ID, channel, source, message ID, and filename; file size, part size and count, and `generation` must also match. Bundle imports assign new IDs, so they cannot guarantee reuse of old parts. Do not edit manifests to force reuse. Full-directory migration retains original IDs and can resume valid parts if paths and the other identity checks still match. Keep configuration and Telegram credentials private. Task bundles can contain private channels or message text.

## Inspect, verify, and migrate safely

The desktop/TUI data directory defaults to `TG视频下载器数据` next to the executable. Override it with `TGDL_DATA_DIR` or the relevant startup option. Containers default to `/data`; consult the Compose configuration for the actual host path or volume. Under `tasks`, each `<id>.json` is a separate task. The configuration file is `tg_config.json`. Use UTF-8 when viewing JSON in a text editor. You can inspect `id`, `items`, `folder`, and `schema_version` (default 1) without saving changes.

1. Stop downloads and close the desktop/TUI app or stop the container normally. Check that no other instance is using the directory.
2. Copy the entire data directory and any additional download folders to a separate location. Keep the originals, hidden files, and backups. Never unpack an untrusted archive into live data.
3. With the source and Python, run the read-only check `python tools/inspect_task_json.py --data-dir "DATA_DIRECTORY"`. It reports SHA-256 for each task or historical file, counts of primary files and items, and validation results. It does not print message text, configuration, or credentials, or restore anything automatically. Exit code **0** means primary-file structure and source checks passed; **1** means an invalid primary was found; **2** means a directory or execution error. Review any historical-file problems manually. Compare reports with both instances stopped. This is not a media-integrity check.
4. Restore to a new empty directory. Keep the source directory and original backup. Check permissions, download roots, absolute task paths, custom directories, and available disk space. Existing target subdirectories are not moved automatically; select the actual destination in the task editor.
5. Start the destination instance. Check task and item counts, names, destinations, finished files, and resume status. If a corrupt file, unsupported schema, or invalid source appears, stop downloads and retain the originals for inspection. Do not delete the data directory to fix it.
6. Consider cleaning up the source directory only after confirming the destination works. Restrict access to full backups, which may contain Telegram sessions, API credentials, `auth.json`, and first-run tokens. Never upload them to a public repository. Task exports can also contain private messages.

## Performance and consistency limits

A read by task ID opens only that task JSON; listing reads each file individually and keeps no global index. A task update serializes the full manifest, so its cost grows with the number of items and amount of text. Write coalescing reduces frequent progress writes. Three generations of backup, plus retained recovery files, use extra space. Stop TVD and make a separate backup before cleaning them up. Very large lists or batch imports and exports can use significant memory. Arbitrary scale and cross-process concurrent consistency are not guaranteed. There is no SQL, task schema upgrade, or bulk conversion in v2.8.0; keep backups before upgrades and rollbacks to avoid older importers truncating bundles again.
