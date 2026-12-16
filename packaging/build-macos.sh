#!/bin/sh
# Build a native disk image, then test the copy installed from the image.
set -eu
cd "$(dirname "$0")/.."
arch=$(uname -m)
case "$(uname -s)-$arch" in
    Darwin-arm64|Darwin-x86_64) ;;
    *) echo "Build on macOS with a native Python installation." >&2; exit 1 ;;
esac
image="$PWD/dist/installers/SSSports-macos-$arch.dmg"
mkdir -p dist/installers
work=$(mktemp -d)
cleanup() {
    if [ -e "$work/mount/SSSports.app" ]; then
        hdiutil detach "$work/mount" || return 1
    fi
    rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/content" "$work/mount" "$work/Applications"
python -m PyInstaller --clean --noconfirm --onedir --windowed --icon packaging/SSSports.icns --name SSSports \
    --osx-bundle-identifier com.github.foomaa.sssports --target-arch "$arch" \
    --collect-submodules keyring.backends main.py
ditto dist/SSSports.app "$work/content/SSSports.app"
ln -s /Applications "$work/content/Applications"
hdiutil create -ov -format UDZO -volname SSSports -srcfolder "$work/content" "$image"
hdiutil verify "$image"
hdiutil attach -nobrowse -readonly -mountpoint "$work/mount" "$image"
ditto "$work/mount/SSSports.app" "$work/Applications/SSSports.app"
hdiutil detach "$work/mount"
"$work/Applications/SSSports.app/Contents/MacOS/SSSports" --smoke-test
