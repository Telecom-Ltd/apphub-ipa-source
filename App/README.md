# 源集 YuanJi — 应用源 AppHub App

应用源（https://ipa.vrrc.ccwu.cc）的原生 iOS App：**SwiftUI 界面 + Rust 核心**（UniFFI 桥接），不嵌套网页。

- **最低支持 iOS 26**，深色模式跟随系统，繁體中文 / 简体中文 / English 切换
- 合集 / 分类源 / 搜索 / 资讯 / 我的 五个标签
- 原生应用列表、分类筛选、排序、搜索、详情；图标与数据本地缓存，离线可看
- 收藏、最近浏览、下载历史；收藏应用有新版时 App 内提示
- 原生下载 IPA 带进度条，完成后分享 / 存文件
- 一键复制全部源与分类订阅源，导入 AltStore / SideStore 自动更新
- 侧载工具直达（TrollStore / AltStore / SideStore / SideInstaller / LiveContainer）

## 架构

- `AppHub/`：SwiftUI 界面
- `rust/apphub-core/`：Rust 核心（API 请求、缓存、收藏/历史、搜索排序、下载、版本比对），`cargo test` 可跑
- `AppHub/Generated/apphub_core.swift` + `Generated/`：UniFFI 生成的 Swift 绑定与 FFI 头文件
- `build-rust.sh`：Xcode 构建前把 Rust 核心交叉编译为 `aarch64-apple-ios` 静态库

## 构建

GitHub Actions 自动构建未签名 IPA（`.github/workflows/build-apphub.yml`），
产物在仓库 Releases 里，用 TrollStore / AltStore / SideStore 安装。

本地构建需要 Xcode 26 + XcodeGen + Rust：

```sh
cd App
base64 -d AppHub/Assets.xcassets/AppIcon.appiconset/icon-1024.png.b64 \
  > AppHub/Assets.xcassets/AppIcon.appiconset/icon-1024.png
xcodegen generate
open AppHub.xcodeproj
```
