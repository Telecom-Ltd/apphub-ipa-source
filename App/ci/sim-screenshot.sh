#!/bin/sh
# CI 模拟器试运行：编译模拟器版 .app、启动 iOS 模拟器、安装运行、深/浅色各截一张。
# 在 App/ 目录下执行（workflow working-directory: App），截图输出到 App/ci-shots/。
set -eu

echo "== runtimes =="
xcrun simctl list runtimes
echo "== device types =="
xcrun simctl list devicetypes | head -30

# 编译模拟器版（Rust 核心由 build-rust.sh 按 PLATFORM_NAME 选模拟器 target）
# 只编 runner 本机架构：generic destination 在 Release 下会同时编 arm64+x86_64，
# 而 Rust 静态库只有本机架构一份，另一架构链接必失败（exit 65）。
case "$(uname -m)" in
  arm64) SIM_ARCH=arm64 ;;
  *) SIM_ARCH=x86_64 ;;
esac
echo "sim arch: $SIM_ARCH"
xcodebuild \
  -project AppHub.xcodeproj \
  -scheme AppHub \
  -configuration Release \
  -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath build-sim \
  ARCHS="$SIM_ARCH" \
  ONLY_ACTIVE_ARCH=YES \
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

# 英文模式截图：预置 App 内语言为 en 后重启（验收英文无残留中文）
xcrun simctl terminate "$UDID" com.jrr.apphub || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang en || true
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/en.png

# 「我的」页截图：ci_screen=me 只切标签不打开工单，验收工单入口图标样式
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang hant || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen me || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/me.png

xcrun simctl ui "$UDID" appearance dark
sleep 3
xcrun simctl io "$UDID" screenshot ci-shots/me-dark.png

# 下载历史页截图：ci_screen=downloads 自动打开下载页（无记录时 App 内 mock 两条展示大小/删除入口）
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang hant || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen downloads || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/downloads.png

xcrun simctl ui "$UDID" appearance dark
sleep 3
xcrun simctl io "$UDID" screenshot ci-shots/downloads-dark.png

# 详情已下载态截图：ci_screen=detail-downloaded 自动打开首个应用详情（mock 已下载）
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang hant || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen detail-downloaded || true
xcrun simctl ui "$UDID" appearance dark
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/detail-downloaded.png

# 工单页截图：预置 ci_screen=tickets 后重启，App 自动切到「我的」并打开工单页
# （语言切回繁体；接口未上线时应是空状态/重试，不许白屏）
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang hant || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen tickets || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/tickets.png

xcrun simctl ui "$UDID" appearance dark
sleep 3
xcrun simctl io "$UDID" screenshot ci-shots/tickets-dark.png

# 更新弹窗截图：ci_screen=update 时 App 用 mock 数据（9.9.9）弹版本更新提示
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen update || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/update.png

# 关于页数据来源署名截图：ci_screen=about 时 App 切到「我的」并滚到数据来源区块
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang hant || true
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub ci_screen about || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/about.png

xcrun simctl ui "$UDID" appearance dark
sleep 3
xcrun simctl io "$UDID" screenshot ci-shots/about-dark.png

# 英文关于页：验收署名英文无残留中文
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl spawn "$UDID" defaults write com.jrr.apphub lang en || true
xcrun simctl ui "$UDID" appearance light
xcrun simctl launch "$UDID" com.jrr.apphub
sleep 12
xcrun simctl io "$UDID" screenshot ci-shots/about-en.png

xcrun simctl spawn "$UDID" defaults delete com.jrr.apphub ci_screen || true

# 主屏幕截图：验收桌面图标非空白
xcrun simctl terminate "$UDID" com.jrr.apphub || true
sleep 2
xcrun simctl io "$UDID" screenshot ci-shots/home.png || true
xcrun simctl shutdown "$UDID" || true
ls -la ci-shots/
echo "SIM_SCREENSHOT_OK"
