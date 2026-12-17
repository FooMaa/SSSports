#!/bin/sh
# Build one Universal 2 disk image, then test the copy installed from the image.
set -eu
cd "$(dirname "$0")/.."
arch=$(uname -m)
case "$(uname -s)-$arch" in
    Darwin-arm64|Darwin-x86_64) ;;
    *) echo "Build on macOS with a Universal 2 Python installation." >&2; exit 1 ;;
esac
image="$PWD/dist/installers/SSSports-macos-universal2.dmg"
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
python packaging/universal_pdf.py "$work"
PYTHONPATH="$work/universal${PYTHONPATH:+:$PYTHONPATH}" python -m PyInstaller --clean --noconfirm --onedir --windowed --icon packaging/SSSports.icns --name SSSports \
    --osx-bundle-identifier com.github.foomaa.sssports --target-arch universal2 \
    --collect-submodules keyring.backends --add-data "sssports/fonts:sssports/fonts" --add-data "packaging/SSSports.png:packaging" main.py
ditto dist/SSSports.app "$work/content/SSSports.app"
ln -s /Applications "$work/content/Applications"
hdiutil create -ov -format UDZO -volname SSSports -srcfolder "$work/content" "$image"
hdiutil verify "$image"
hdiutil attach -nobrowse -readonly -mountpoint "$work/mount" "$image"
ditto "$work/mount/SSSports.app" "$work/Applications/SSSports.app"
hdiutil detach "$work/mount"
app="$work/Applications/SSSports.app"
# Check the installed executable as well as Python, Tcl/Tk, extensions and libraries.
lipo "$app/Contents/MacOS/SSSports" -verify_arch arm64 x86_64
find "$app/Contents/Frameworks" -type f -exec sh -ec '
    for binary do
        case "$(file -b "$binary")" in
            *Mach-O*)
                lipo "$binary" -verify_arch arm64 x86_64 || {
                    echo "::error::Not a Universal 2 binary: $binary" >&2
                    exit 1
                }
                ;;
        esac
    done
' sh {} +
"$app/Contents/MacOS/SSSports" --smoke-test
