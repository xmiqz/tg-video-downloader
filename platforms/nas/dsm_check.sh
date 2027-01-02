#!/bin/sh
set -eu
folder="${wizard_tvd_download_root:-}"
[ -n "$folder" ] || exit 0
reject() {
    echo "TVD: 请选择已有下载目录，检查套件用户读写权限。Check folder and TVD package access." >&2
    exit 1
}
printf '%s\n' "$folder" | grep -Eq '^/volume[1-9][0-9]*/[^/]+(/[^/]+)*$' || reject
case "$folder" in
    */.*|*/@*|*/\#*|*:*|*\\*|*//*|*/|*"/ "*|*" /"*|*" "|*[[:cntrl:]]*) reject ;;
esac
case "$folder/" in
    /volume*/homes/*|/volume*/home/*|/volume*/web/*|/volume*/web_packages/*) reject ;;
esac
[ -d "$folder" ] && [ -r "$folder" ] && [ -w "$folder" ] && [ -x "$folder" ] || reject
[ "$(cd -P "$folder" && pwd -P)" = "$folder" ] || reject
