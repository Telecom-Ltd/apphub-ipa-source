# 源集 YuanJi — 应用源 AppHub App

应用源（https://ipa.vrrc.ccwu.cc）的原生 iOS App 壳，SwiftUI + WKWebView。

- **最低支持 iOS 26**
- Liquid Glass 底部导航：合集 / 分类源 / 搜索 / 工具
- 下拉刷新、左右滑返回
- IPA 下载走系统下载通道，完成后弹出分享菜单，可直接用侧载工具打开
- 外部链接（Telegram / GitHub 等）跳系统浏览器

## 构建

GitHub Actions 自动构建未签名 IPA（`.github/workflows/build-apphub.yml`），
产物在仓库 Releases 里，用 TrollStore / AltStore / SideStore 安装。

本地构建需要 Xcode 26 + XcodeGen：

```sh
cd App
base64 -d AppHub/Assets.xcassets/AppIcon.appiconset/icon-1024.png.b64 \
  > AppHub/Assets.xcassets/AppIcon.appiconset/icon-1024.png
xcodegen generate
open AppHub.xcodeproj
```
