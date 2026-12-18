#!/bin/sh
# CI 模拟器试运行：编译模拟器版 .app、启动 iOS 模拟器、安装运行、深/浅色各截一张。
# 在 App/ 目录下执行（workflow working-directory: App），截图输出到 App/ci-shots/。
set -eu

echo "== runtimes =="
xcrun simctl list runtimes
echo "== device types =="
xcrun simctl list devicetypes | head -30

# 编译模拟器版（Rust 核心由 build-rust.sh 按 PLATFORM_NAME 选模拟器 target）
xcodebuild \
  -project AppHub.xcodeproj \
  -scheme AppHub \
  -configuration Release \
  -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath build-sim \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  build

APP=$(find build-sim -name "AppHub.app" -path "*Release-iphonesimulator*" | head -1)
echo "sim app: $APP"
test -n "$APP"

# 选 iOS 26 运行时（没有就用最高的 iOS 运行时并打印出来）
RUNTIME=$(xcrun simctl list runtimes | grep -E '^iOS 26' | tail -1 | sed -E 's/.* - (com\.apple[^ ]+).*/\1/')
if [ -z "$RUNTIME" ]; then
  RUNTIME=$(xcrun simctl list runtimes | grep -E '^iOS ' | tail -1 | sed -E 's/.* - (com\.apple[^ ]+).*/\1/')
  echo "WARN: no iOS 26 runtime, falling back to $RUNTIME"
fi
echo "runtime: $RUNTIME"
test -n "$RUNTIME"

DEVTYPE=$(xcrun simctl list devicetypes | grep -E '^iPhone 1[6-9]' | tail -1 | sed -E 's/.*\((com\.apple[^)]+)\).*/\1/')
if [ -z "$DEVTYPE" ]; then
  DEVTYPE=$(xcrun simctl list devicetypes | grep -E '^iPhone' | tail -1 | sed -E 's/.*\((com\.apple[^)]+)\).*/\1/')
fi
echo "device type: $DEVTYPE"
test -n "$DEVTYPE"

UDID=$(xcrun simctl create "YuanJi-CI" "$DEVTYPE" "$RUNTIME")
echo "udid: $UDID"
xcrun simctl boot "$UDID"
xcrun simctl bootstatus "$UDID" -b

mkdir -p ci-shots
xcrun simctl ui "$UDID" appearance light
xcrun simctl install "$UDID" "$APP"
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/light.png

xcrun simctl ui "$UDID" appearance dark
sleep 3
xcrun simctl io "$UDID" screenshot ci-shots/dark.png

xcrun simctl terminate "$UDID" com.jrr.apphub || true
xcrun simctl shutdown "$UDID" || true
ls -la ci-shots/
echo "SIM_SCREENSHOT_OK"
