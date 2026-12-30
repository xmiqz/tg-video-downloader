#!/bin/sh
set -eu
umask 077
case "$1" in
    start|stop|status) ;;
    *) exit 1 ;;
esac
if [ -n "${SYNOPKG_PKGDEST:-}" ]; then
    app="$SYNOPKG_PKGDEST"
    state="${SYNOPKG_PKGVAR:-/var/packages/TVD/var}/tvd"
else
    source_dir="${TRIM_APPDEST:?missing app root}"
    state="${TRIM_PKGVAR:?missing data root}/tvd"
    cache="${TRIM_PKGTMP:?missing private temporary directory}"
    checksum="$(cut -d ' ' -f 1 "$source_dir/runtime.sha256")"
    case "$checksum" in
        ''|*[!0-9a-f]*) exit 1 ;;
    esac
    [ "${#checksum}" = 64 ] || exit 1
    app="$cache/tvd-$checksum"
    if [ ! -x "$app/python/bin/python3.12" ]; then
        (cd "$source_dir" && sha256sum -c runtime.sha256 >/dev/null)
        pending="$(mktemp -d "$cache/tvd.unpack.XXXXXXXX")"
        tar -xzf "$source_dir/runtime.tgz" -C "$pending"
        mv -T "$pending" "$app" || [ -x "$app/python/bin/python3.12" ]
    fi
fi
export HOME="$state"
exec "$app/python/bin/python3.12" -I -B "$app/launch.py" nas "$1" "$state"
