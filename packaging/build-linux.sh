#!/bin/sh
set -eu

mkdir -p dist/installers
tmp_installer=$(mktemp dist/installers/.SSSports.XXXXXXXX)
trap 'rm -f -- "$tmp_installer"' EXIT
sed "s|__SSSPORTS_ICON__|$(base64 -w0 packaging/SSSports.png)|" packaging/linux-install.sh > "$tmp_installer"
gzip -n -c dist/SSSports >> "$tmp_installer"
chmod 755 "$tmp_installer"
mv -f -- "$tmp_installer" dist/installers/SSSports-linux-x86_64.sh
