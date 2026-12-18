#!/bin/sh
# 编译 Rust 核心为 iOS 静态库，供 SwiftUI 链接（UniFFI 绑定已随源码提交）。
set -e
# 解码备选图标（仓库里以 base64 存，connector 只推 UTF-8）
python3 - <<'PYEOF'
import base64, pathlib
root = pathlib.Path(__import__('os').environ['SRCROOT']) / 'AppHub/Assets.xcassets'
for b64 in root.glob('AppIcon-*.appiconset/icon-1024.png.b64'):
    (b64.parent / 'icon-1024.png').write_bytes(base64.b64decode(b64.read_text()))
PYEOF
export PATH="$HOME/.cargo/bin:$PATH"
if ! command -v cargo >/dev/null 2>&1; then
  curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
  export PATH="$HOME/.cargo/bin:$PATH"
fi
rustup target add aarch64-apple-ios
cd "$SRCROOT/rust/apphub-core"
cargo build --release --lib --target aarch64-apple-ios
mkdir -p "$SRCROOT/Generated"
cp target/aarch64-apple-ios/release/libapphub_core.a "$SRCROOT/Generated/"
