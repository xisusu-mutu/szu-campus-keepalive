#!/bin/sh
# Build "SZU 校园网保活.app" (native SwiftUI window + menu bar, bundled Python backend).
# Needs Xcode or Command Line Tools (xcode-select --install). Output: dist/SZU 校园网保活.app
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(dirname "$here")
dist="$root/dist"
app="$dist/SZU 校园网保活.app"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

command -v swiftc >/dev/null 2>&1 || { echo "缺少 swiftc：请先运行 xcode-select --install" >&2; exit 1; }

echo "编译原生界面…"
for arch in arm64 x86_64; do
    swiftc -parse-as-library -O -swift-version 5 \
        -target "$arch-apple-macos13.0" \
        -o "$work/app-$arch" "$here"/app/*.swift
done
lipo -create "$work/app-arm64" "$work/app-x86_64" -output "$work/app"

echo "组装应用…"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources/backend"
cp "$work/app" "$app/Contents/MacOS/SZUCampusKeepalive"
cp "$here/assets/AppIcon.icns" "$app/Contents/Resources/AppIcon.icns"
cp "$here/campus_macos.py" "$here/platform_macos.py" "$here/desktop_macos.py" \
   "$root/outputs/campus_core.py" "$root/outputs/campus_network.py" "$app/Contents/Resources/backend/"
cp -R "$here/web" "$app/Contents/Resources/backend/web"

cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>SZU 校园网保活</string>
    <key>CFBundleDisplayName</key><string>SZU 校园网保活</string>
    <key>CFBundleIdentifier</key><string>io.github.xisusu-mutu.szu-campus-keepalive.app</string>
    <key>CFBundleExecutable</key><string>SZUCampusKeepalive</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSHumanReadableCopyright</key><string>深圳大学校园网保活</string>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$app" >/dev/null
echo "完成：$app"
