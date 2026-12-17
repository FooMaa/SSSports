#!/bin/sh
set -eu

if [ "${1:-}" = "--help" ]; then
    echo "Usage: sh SSSports-linux-x86_64.sh [installation-directory]"
    exit 0
fi
if [ "$(uname -s)" != "Linux" ] || [ "$(uname -m)" != "x86_64" ]; then
    echo "This installer requires x86_64 Linux." >&2
    exit 1
fi

app_dir=${1:-"${XDG_DATA_HOME:-"$HOME/.local/share"}/sssports-app"}
menu_dir=${XDG_DATA_HOME:-"$HOME/.local/share"}/applications
icon_dir=${XDG_DATA_HOME:-"$HOME/.local/share"}/icons/hicolor/256x256/apps
mkdir -p -- "$app_dir" "$menu_dir" "$icon_dir"
app_dir=$(cd -- "$app_dir" && pwd -P)
tmp_app=$(mktemp "$app_dir/.SSSports.XXXXXXXX")
tmp_entry=
trap 'rm -f -- "$tmp_app"; if [ -n "$tmp_entry" ]; then rm -f -- "$tmp_entry"; fi' EXIT
trap 'exit 1' HUP INT TERM
payload_line=$(awk '/^__SSSPORTS_PAYLOAD__$/{print NR + 1; exit}' "$0")
tail -n +"$payload_line" "$0" | gzip -dc > "$tmp_app"
chmod 755 "$tmp_app"

# Desktop Entry fields and the Exec argument each have their own escaping.
case "$app_dir" in
    *'
'*) echo "The installation directory cannot contain a newline." >&2; exit 1 ;;
esac
desktop_exec=$(printf '%s' "$app_dir/SSSports" | sed 's/\\/\\\\\\\\/g; s/["$`]/\\\\&/g; s/%/%%/g')
tmp_entry=$(mktemp "$menu_dir/.sssports.XXXXXXXX")
cat > "$tmp_entry" <<DESKTOP
[Desktop Entry]
Type=Application
Name=SSSports
Icon=sssports
StartupWMClass=Sssports
Comment=Прогноз результата в конькобежном спорте
Exec="$desktop_exec"
Terminal=false
Categories=Sports;Utility;
DESKTOP
chmod 644 "$tmp_entry"
printf '%s' '__SSSPORTS_ICON__' | base64 -d > "$icon_dir/sssports.png"
mv -fT -- "$tmp_app" "$app_dir/SSSports"
mv -fT -- "$tmp_entry" "$menu_dir/sssports.desktop"
printf 'Installed SSSports. Launch it from your applications menu or run:\n  %s/SSSports\n' "$app_dir"
exit 0
__SSSPORTS_PAYLOAD__
