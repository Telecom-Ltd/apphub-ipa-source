#!/bin/sh
# 编译 Rust 核心为 iOS 静态库，供 SwiftUI 链接（UniFFI 绑定已随源码提交）。
set -e
# 解码全部图标含主图标（仓库里以 base64 存，connector 只推 UTF-8；
# glob 必须用 *.appiconset，写 AppIcon-* 会漏掉主图标 AppIcon.appiconset 导致桌面图标空白）
python3 - <<'PYEOF'
import base64, pathlib
root = pathlib.Path(__import__('os').environ['SRCROOT']) / 'AppHub/Assets.xcassets'
for b64 in root.glob('*.appiconset/icon-1024.png.b64'):
    (b64.parent / 'icon-1024.png').write_bytes(base64.b64decode(b64.read_text()))
PYEOF
export PATH="$HOME/.cargo/bin:$PATH"
if ! command -v cargo >/dev/null 2>&1; then
  curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
  export PATH="$HOME/.cargo/bin:$PATH"
fi
# 真机 aarch64-apple-ios；模拟器按 runner 架构选 sim target（CI 截图验证用）
if [ "${PLATFORM_NAME:-iphoneos}" = "iphonesimulator" ]; then
  if [ "$(uname -m)" = "arm64" ]; then TARGET=aarch64-apple-ios-sim; else TARGET=x86_64-apple-ios; fi
else
  TARGET=aarch64-apple-ios
fi
echo "rust target: $TARGET (platform ${PLATFORM_NAME:-iphoneos})"
rustup target add "$TARGET"
cd "$SRCROOT/rust/apphub-core"
cargo build --release --lib --target "$TARGET"
mkdir -p "$SRCROOT/Generated"
cp "target/$TARGET/release/libapphub_core.a" "$SRCROOT/Generated/"
