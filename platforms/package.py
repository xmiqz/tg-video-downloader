"""Build local, unsigned Unix packages from one Git commit, never a working copy."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import plistlib
import subprocess
import tarfile
import tempfile
import zipfile

from PIL import Image
from runtime import PYTHON, SITE, runtime_files

ROOT = Path(__file__).resolve().parents[1]
VERSION = "3.2.0"
ENTRY = "TVD.Application"
EXEC = 0o755
FILE = 0o644


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


@dataclass(frozen=True)
class Source:
    commit: str
    sequence: int
    epoch: int
    files: dict
    version: str = VERSION + "-dev"

    @classmethod
    def current(cls, release_tag=None):
        commit = git("rev-parse", "HEAD").decode().strip()
        if git("status", "--porcelain", "--", "platforms",
               ":(exclude)platforms/android/**").strip() or (
                git("rev-parse", "HEAD").decode().strip() != commit):
            raise ValueError("Commit platform inputs before building")
        version = VERSION + "-dev"
        if release_tag is not None:
            from release_version import checked_version
            version = checked_version(git, commit, release_tag)
        paths = ["platforms", "web", "LICENSE", "build/tvg.ico",
                 "requirements/server-lock.txt", "src/gui.py", "src/host.py",
                 "src/tg_video_dl.py", "src/taskport.py", "src/telegram_login.py",
                 "src/wallpaper.py", ":(top,glob)src/server_*.py",
                 ":(top,glob)src/tvd_*.py"]
        archive = git("archive", "--format=tar", commit, "--", *paths)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
            files = {i.name: tree.extractfile(i).read() for i in tree if i.isfile()}
        return cls(commit, int(git("rev-list", "--count", commit)),
                   int(git("show", "-s", "--format=%ct", commit)), files, version)

    def stamp(self, target, arch):
        return dict(version="v" + self.version, commit=self.commit,
                    build=self.commit[:7], sequence=self.sequence,
                    target=target, arch=arch)


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def put(files, name, data, mode=FILE):
    path = PurePosixPath(name)
    if (path.is_absolute() or ".." in path.parts or not path.parts or "\\" in name
            or name != path.as_posix() or ":" in name or name in files):
        raise ValueError(f"Unsafe or duplicate package member {name}")
    files[name] = (data.encode() if isinstance(data, str) else data, mode)


def _dsm_import_cache(files):
    """Avoid parsing large generated Telegram schemas on low-memory NAS units."""
    import py_compile
    import sys

    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build DSM packages with CPython 3.12 to match the bundled runtime")
    # Keep source available. The target interpreter validates both bytecode
    # magic and source hash before loading, including under python -I -B.
    with tempfile.TemporaryDirectory() as temp:
        for name, (source, _) in list(files.items()):
            if not (name.startswith(SITE + "telethon/") and name.endswith(".py")
                    and len(source) >= 160_000):
                continue
            path = Path(temp) / PurePosixPath(name).name
            path.write_bytes(source)
            compiled = py_compile.compile(
                str(path), dfile=name, doraise=True, optimize=0,
                invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
            )
            target = PurePosixPath(name).parent / "__pycache__" / Path(compiled).name
            put(files, str(target), Path(compiled).read_bytes())


def payload(source, target, arch, cache, fetch):
    files = {}
    os_name = "macos" if target == "macos" else "linux"
    for name, data, mode in runtime_files(
            os_name, arch, cache, fetch, source.files["platforms/runtime-lock.json"],
            source.files["requirements/server-lock.txt"].decode()):
        put(files, name, data, mode)
    if PYTHON not in files or files[PYTHON][1] != EXEC:
        raise ValueError("Missing runtime executable")
    for name, data in source.files.items():
        if name.startswith("web/"):
            put(files, "app/" + name, data)
        elif name.startswith("src/") and name.endswith(".py"):
            module = name.removeprefix("src/")
            if module not in ("tvd_tray.py", "tvd_smb_window_qa.py"):
                put(files, "app/" + module, data)
    put(files, "LICENSE", source.files["LICENSE"])
    put(files, "version.json", json_bytes(source.stamp(target, arch)))
    put(files, "launch.py", source.files["platforms/launch.py"])
    script = {"deb": "desktop/gtk.py", "macos": "desktop/macos.py"}.get(
        target, "nas/nas_service.py")
    put(files, script.split("/")[1], source.files["platforms/" + script])
    if target in ("deb", "macos"):
        put(files, "media_copies.py", source.files["platforms/desktop/media_copies.py"])
    if target == "spk":
        _dsm_import_cache(files)
    return files


def tar(files, epoch, compress=True):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.GNU_FORMAT) as archive:
        dirs = {str(p) for name in files for p in PurePosixPath(name).parents if str(p) != "."}
        for name in sorted(dirs | set(files)):
            info = tarfile.TarInfo(name)
            info.uname = info.gname = "root"
            info.mtime = epoch
            if name in dirs:
                info.type = tarfile.DIRTYPE
                info.mode = EXEC
                archive.addfile(info)
            else:
                data, info.mode = files[name]
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return gzip.compress(output.getvalue(), compresslevel=6, mtime=0) if compress else output.getvalue()


def icon(source, size, fmt="PNG"):
    image = Image.open(io.BytesIO(source.files["build/tvg.ico"])).convert("RGBA")
    output = io.BytesIO()
    image.resize((size, size), Image.Resampling.LANCZOS).save(output, format=fmt)
    return output.getvalue()


def deb(source, files, arch):
    machine = {"x86_64": "amd64", "aarch64": "arm64"}[arch]
    upstream = source.version.replace("-", "~", 1)
    version = f"{upstream}+git{source.sequence}.{source.commit[:7]}-1"
    install = {"usr/lib/tvd/" + k: v for k, v in files.items()}
    put(install, "usr/bin/tvd", '#!/bin/sh\nexec /usr/bin/python3 -I -B /usr/lib/tvd/gtk.py\n', EXEC)
    put(install, "usr/bin/tvd-agent", '#!/bin/sh\nexec /usr/lib/tvd/python/bin/python3.12 '
        '-I -B /usr/lib/tvd/launch.py agent "$@"\n', EXEC)
    put(install, "usr/share/icons/hicolor/256x256/apps/tvd.png", icon(source, 256))
    put(install, "usr/share/doc/tvd/copyright", source.files["LICENSE"])
    put(install, "usr/share/applications/tvd.desktop", """[Desktop Entry]
Type=Application
Name=TVD
Name[zh_CN]=TG 视频下载器
Name[ja]=TG 動画ダウンローダー
Exec=tvd
Icon=tvd
Terminal=false
Categories=Network;FileTransfer;
Actions=Tasks;

[Desktop Action Tasks]
Name=Task dashboard
Name[zh_CN]=任务面板
Name[ja]=タスク一覧
Exec=x-terminal-emulator -e tvd-agent tui
""")
    control = f"""Package: tvd
Version: {version}
Section: net
Priority: optional
Architecture: {machine}
Maintainer: TVD contributors <maintainers@example.invalid>
Installed-Size: {sum((len(data) + 1023) // 1024 for data, _ in install.values())}
Depends: libc6 (>= 2.27), ca-certificates, python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, x-terminal-emulator
Description: TVD local download manager and task dashboard
 Native GTK window with a private local application service.
"""
    # Debian format 2.0 uses an ar container with these three members in order.
    result = bytearray(b"!<arch>\n")
    for name, data in (("debian-binary", b"2.0\n"),
                       ("control.tar.gz", tar({"control": (control.encode(), FILE)}, source.epoch)),
                       ("data.tar.gz", tar(install, source.epoch))):
        result.extend(f"{name + '/':16}{source.epoch:<12}{0:<6}{0:<6}100644  {len(data):<10}\x60\n".encode())
        result.extend(data)
        if len(data) % 2:
            result.extend(b"\n")
    return bytes(result)


def macos(source, files):
    bundle = "TVD.app/Contents/"
    entries = {bundle + "Resources/" + k: v for k, v in files.items()}
    put(entries, bundle + "Resources/TVD.icns", icon(source, 256, "ICNS"))
    put(entries, bundle + "Info.plist", plistlib.dumps(dict(
        CFBundleIdentifier="org.tvd.desktop", CFBundlePackageType="APPL",
        CFBundleName="TVD", CFBundleIconFile="TVD.icns", CFBundleExecutable="TVD",
        CFBundleShortVersionString=VERSION, CFBundleVersion=str(source.sequence),
        LSMinimumSystemVersion="12.0", NSHighResolutionCapable=True,
        NSAppTransportSecurity={"NSAllowsLocalNetworking": True})))
    for name, mode in [("TVD", "macos"), ("tvd-agent", "agent")]:
        put(entries, bundle + "MacOS/" + name, '#!/bin/sh\nset -eu\n'
            'root="$(dirname "$0")/../Resources"\n'
            f'exec "$root/python/bin/python3.12" -I -B "$root/launch.py" {mode} "$@"\n', EXEC)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name in sorted(entries):
            data, mode = entries[name]
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = (0o100000 | mode) << 16
            archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
    return output.getvalue()


def dsm_folder_wizard(wrapper):
    translations = {
        "chs": ("已有下载目录（可选）", "请填已有目录的完整路径，如 /volume1/video/TVD。先为系统内部用户 TVD 授予该目录读写权限。留空保留设置。只添加目录入口，不移动文件或更改原任务。"),
        "enu": ("Existing download folder (optional)", "Enter an existing path such as /volume1/video/TVD. Grant the TVD system internal user read/write access first. Leave blank to keep settings. Adds a shortcut without moving files or changing tasks."),
        "jpn": ("既存のダウンロード先（任意）", "例 /volume1/video/TVD。先にシステム内部ユーザー TVD に読み書きを許可してください。空欄で設定を保持します。ファイルやタスクは変更しません。"),
    }
    for lang, (title, hint) in translations.items():
        field = dict(key="wizard_tvd_download_root", desc=title, defaultValue="",
                     validator=dict(allowBlank=True))
        page = dict(step_title=title, items=[dict(type="textfield", desc=hint, subitems=[field])])
        for operation in ("install", "upgrade"):
            name = "WIZARD_UIFILES/" + operation + "_uifile"
            put(wrapper, name + "_" + lang, json_bytes([page]))
            if lang == "chs":
                put(wrapper, name, json_bytes([page]))


def nas(source, files, arch, target, fnpack, *, dsm_webstation=False):
    put(files, "nas_storage.py", source.files["platforms/nas/nas_storage.py"])
    dsm = target == "spk"
    menu = {"title": "TVD", "icon": "images/icon_{0}.png", "allUsers": False}
    entry = "SYNO.SDS.App.TVD.Instance" if dsm else ENTRY
    if dsm:
        put(files, "dsm_folder.py", source.files["platforms/nas/dsm_folder.py"])
        port = 8787
        menu.update(type="app", appWindow=entry, allowMultiInstance=False, hidden=False)
        script = source.files["platforms/nas/desktop.js"]
        if dsm_webstation:
            script = script.replace(b"@PORT@", str(port).encode())
        else:
            script = script.replace(b"@PORT@", b"")
            put(files, "dsm/tvd.conf", source.files["platforms/nas/tvd.conf"])
        put(files, "ui/TVD.js", script)
    else:
        menu.update(type="iframe", protocol="", gatewayPrefix="/app/TVD",
                    gatewaySocket="app.sock", url="/app/TVD/")
    put(files, "ui/config", json_bytes({("TVD.js" if dsm else ".url"): {entry: menu}}))
    for size in (16, 24, 32, 48, 64, 72, 256):
        put(files, f"ui/images/icon_{size}.png", icon(source, size))
    privilege = json_bytes({"defaults": {"run-as": "package"}})
    command = source.files["platforms/nas/service.sh"]
    stub = "#!/bin/sh\nexit 0\n"
    wrapper = {}
    if dsm:
        info = dict(package="TVD", displayname="TVD", description="TVD download manager",
                    version=f"{VERSION}-{source.sequence}", thirdparty="yes",
                    maintainer="TVD contributors", os_min_ver="7.0-40000",
                    arch="x86_64" if arch == "x86_64" else "armv8",
                    dsmuidir="ui", dsmappname=entry, dsmapplaunchname=entry,
                    install_dep_packages="WebStation>=3.1.0",
                    adminport=str(port), adminprotocol="http", checkport="yes")
        if not dsm_webstation:
            info.pop("install_dep_packages")
            info.update(os_min_ver="7.2-64570", instuninst_restart_services="nginx.service")
            resource = {"web-config": {"nginx-static-config": {
                "enable": [{"type": "dsm", "relpath": "dsm/tvd.conf"}]}}}
            resource["data-share"] = {"shares": [
                {"name": "TVD-Downloads", "permission": {"rw": ["TVD"]}, "once": True}]}
            put(wrapper, "conf/resource", json_bytes(resource))
        else:
            # Web Station owns the TLS listener and removes it with the package.
            headers = {"Host": "$http_host", "Upgrade": "$http_upgrade",
                       "Connection": "$connection_upgrade", "X-Forwarded-Proto": "https",
                       "X-Forwarded-For": "$remote_addr"}
            service = dict(service="tvd", display_name="TVD", type="reverse_proxy",
                           support_alias=False, support_server=True, icon="ui/images/icon_{0}.png",
                           proxy_target=f"http://127.0.0.1:{port}", read_timeout=3600,
                           proxy_headers=[dict(name=k, value=v) for k, v in headers.items()])
            portal = dict(service="tvd", name="tvd", type="server", https_port=[port + 1])
            put(wrapper, "conf/resource", json_bytes({"webservice": {
                "services": [service], "portals": [portal], "pkg_dir_prepare": []}}))
        put(wrapper, "INFO", "".join(f'{k}="{v}"\n' for k, v in info.items()))
        put(wrapper, "conf/privilege", privilege)
        put(wrapper, "PACKAGE_ICON.PNG", icon(source, 64))
        put(wrapper, "PACKAGE_ICON_256.PNG", icon(source, 256))
        put(wrapper, "scripts/start-stop-status", command, EXEC)
        dsm_folder_wizard(wrapper)
        register = """#!/bin/sh
set -eu
[ -n "${wizard_tvd_download_root:-}" ] || exit 0
exec "$SYNOPKG_PKGDEST/python/bin/python3.12" -I -B "$SYNOPKG_PKGDEST/dsm_folder.py"
"""
        for command_name in ("postinst", "postupgrade"):
            put(wrapper, "scripts/" + command_name, register, EXEC)
        for command_name in ("preinst", "preupgrade"):
            put(wrapper, "scripts/" + command_name, source.files["platforms/nas/dsm_check.sh"], EXEC)
        for command_name in ("preuninst", "postuninst"):
            put(wrapper, "scripts/" + command_name, stub, EXEC)
        put(wrapper, "package.tgz", tar(files, source.epoch))
        return tar(wrapper, source.epoch, compress=False)

    # fnpack enforces a numeric x.y.z-r, including for unsigned debug builds.
    manifest = dict(appname="TVD", version=f"{VERSION}-{source.sequence}",
                    display_name="TVD", desc="TVD download manager", source="thirdparty",
                    platform="x86" if arch == "x86_64" else "arm",
                    maintainer="TVD contributors", distributor="TVD contributors",
                    desktop_uidir="ui", desktop_applaunchname=ENTRY, ctl_stop="true",
                    service_port="8787", checkport="true")
    put(wrapper, "manifest", "".join(f"{k}={v}\n" for k, v in manifest.items()))
    put(wrapper, "config/privilege", privilege)
    put(wrapper, "config/resource", json_bytes({
        "data-share": {"shares": [{"name": "TVD/downloads"}]}}))
    put(wrapper, "ICON.PNG", icon(source, 64))
    put(wrapper, "ICON_256.PNG", icon(source, 256))
    put(wrapper, "cmd/main", command, EXEC)
    for stage in ("install", "upgrade", "uninstall", "config"):
        for event in ("init", "callback"):
            put(wrapper, f"cmd/{stage}_{event}", stub, EXEC)

    # fnOS supplies saved configuration fields on subsequent starts.
    origin_rule = {
        "pattern": (r"^(?:https?://[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
                    r"(?::(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|"
                    r"65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5]))?/?|)$"),
        "message": "请填写飞牛桌面的协议、域名或 IPv4 和端口，不含路径、账号或密码。",
    }
    fields = [
        {"type": "text", "field": "tvd_desktop_" + key, "label": label,
         "initValue": "", "rules": [origin_rule]}
        for key, label in (("primary", "飞牛桌面地址（可选）"), ("alternate", "备用桌面地址（可选）"))
    ]
    hint = {"type": "tips", "helpText": (
        "仅在桌面窗口加载不完整时填写你信任的飞牛桌面地址，例如 https://nas.example.org。"
        "请列出所有常用入口，留空使用默认同源检查。保存后重启 TVD。")}
    put(wrapper, "wizard/config", json_bytes([{"stepTitle": "TVD 桌面连接", "items": [hint, *fields]}]))

    # fnpack on Windows assigns 0666 to every regular file. Keep executable
    # bits in a Unix tarball inside the official package; never rewrite the
    # vendor's manifest or checksum after packing.
    assets = {name: entry for name, entry in files.items() if name.startswith("ui/")}
    runtime = tar({name: value for name, value in files.items()
                   if name not in assets}, source.epoch)
    put(assets, "runtime.tgz", runtime)
    put(assets, "runtime.sha256", hashlib.sha256(runtime).hexdigest() + "  runtime.tgz\n")
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        (stage / "wizard").mkdir()
        for group, root in [(assets, stage / "app"), (wrapper, stage)]:
            for name, (data, mode) in group.items():
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)
                path.chmod(mode)
        subprocess.run([fnpack, "build", "--nosign"], cwd=stage, check=True)
        result = (stage / "TVD.fpk").read_bytes()
        with tarfile.open(fileobj=io.BytesIO(result), mode="r:gz") as package:
            app_data = package.extractfile("app.tgz").read()
            for name, (data, _) in wrapper.items():
                if name == "manifest":
                    lines = package.extractfile(name).read().decode().splitlines()
                    parsed = dict(tuple(word.strip() for word in line.split("=", 1))
                                  for line in lines if line.strip())
                    # The fnOS archive format stores a legacy MD5 identifier.
                    # Our build provenance and input locks use SHA-256.
                    checksum = hashlib.md5(app_data, usedforsecurity=False).hexdigest()
                    if parsed != dict(manifest, checksum=checksum):
                        raise ValueError("Unexpected fnpack manifest")
                    continue
                if package.extractfile(name).read() != data:
                    raise ValueError(f"fnpack metadata mismatch: {name}")
            with tarfile.open(fileobj=io.BytesIO(app_data), mode="r:gz") as app:
                # fnpack includes the permission and resource declarations
                # inside app.tgz as well as at package level.
                expected = {**assets, **{k: v for k, v in wrapper.items()
                                         if k.startswith("config/")}}
                remaining = set(expected)
                for entry in app:
                    if entry.isdir():
                        continue
                    remaining.remove(entry.name)
                    if app.extractfile(entry).read() != expected[entry.name][0]:
                        raise ValueError(f"fnpack content mismatch: {entry.name}")
                if remaining:
                    raise ValueError("Incomplete fnpack archive")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("deb", "spk", "fpk", "macos"), required=True)
    parser.add_argument("--arch", choices=("x86_64", "aarch64"), required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true", help="Download missing, hash-pinned inputs")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fnpack", type=Path, help="Official fnpack executable for FPK validation")
    parser.add_argument("--release-tag", help="Existing 3.2 tag at HEAD, unsigned output only")
    parser.add_argument("--dsm-webstation", action="store_true",
                        help="Build the legacy DSM 7.0/7.1 Web Station variant")
    args = parser.parse_args()
    if args.dsm_webstation and args.target != "spk":
        parser.error("--dsm-webstation requires --target spk")
    if args.target == "fpk" and not args.fnpack:
        parser.error("Pass --fnpack for FPK builds")
    source = Source.current(args.release_tag)
    files = payload(source, args.target, args.arch, args.cache, args.fetch)
    if args.target == "deb":
        data = deb(source, files, args.arch)
    elif args.target == "macos":
        data = macos(source, files)
    else:
        data = nas(source, files, args.arch, args.target,
                   args.fnpack.resolve() if args.fnpack else None, dsm_webstation=args.dsm_webstation)
    ext = "zip" if args.target == "macos" else args.target
    args.out.mkdir(parents=True, exist_ok=True)
    variant = "spk-webstation" if args.dsm_webstation else args.target
    dest = args.out / f"TVD-{source.version}-{source.commit[:7]}-{variant}-{args.arch}.{ext}"
    dest.write_bytes(data)
    metadata = source.stamp(args.target, args.arch)
    metadata.update(name=dest.name, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                    signed=False)
    dest.with_name(dest.name + ".json").write_bytes(json_bytes(metadata))
    print(json.dumps(metadata))


if __name__ == "__main__":
    main()
