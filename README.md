# 应用源 AppHub

iOS IPA 订阅源网站 + 原生 App「源集」：收集整理 IPA 应用，生成 AltStore / SideStore 格式订阅源，支持在线浏览、搜索、分类与下载。

🌐 在线站点：https://ipa.vrrc.ccwu.cc

| 订阅源 | 地址 |
| --- | --- |
| 全部应用 | https://ipa.vrrc.ccwu.cc/source.json |
| 分类源 | https://ipa.vrrc.ccwu.cc/sources |

## 网站功能

- 应用列表 / 搜索 / 分类浏览，繁體中文 · 简体中文 · English
- AltStore 格式订阅源（全部源 + 分类源）
- 资讯板块：iOS 侧载 / 越狱 / 安全动态，每日更新
- 后台管理：应用管理、数据中心、访问探针、私信留言板
- Telegram 频道自动同步：新包自动入库，同应用只保留最新版
- 按需缓存：下载时从源头拉取并缓存，LRU 自动清理
- PWA：可添加到主屏幕

## 源集 YuanJi（iOS App）

原生 SwiftUI 界面 + Rust 核心（UniFFI 桥接），不嵌套网页。数据与网站实时同步，网站抓到新包、资讯更新，App 刷新即是同一份内容。

<p align="center">
  <img src="docs/images/yuanji-light.jpg" width="260" alt="源集浅色模式">
  <img src="docs/images/yuanji-dark.jpg" width="260" alt="源集深色模式">
  <img src="docs/images/yuanji-en.jpg" width="260" alt="源集英文模式">
</p>

- 五标签：合集 / 分类源 / 搜索 / 资讯 / 我的
- 收藏、最近浏览、下载历史；收藏应用有新版时提示
- 原生下载 IPA 带进度条，下完直接分享 / 存文件
- 一键复制订阅源与分类源
- 繁體中文 · 简体中文 · English 三语切换
- 全局深色模式，跟随系统黑白，也可手动锁定
- 图标本地缓存、数据本地缓存，离线可看
- 3 个可爱备选图标，设置里随意切换

<p align="center">
  <img src="docs/images/yuanji-icons.jpg" width="640" alt="源集备选图标：大橘抱印、橘子猫、奶油猫爪">
</p>

<p align="center">
  <img src="docs/images/yuanji-home.jpg" width="260" alt="源集主屏幕图标">
</p>

### 下载安装

- 最新版：**2.0.2**（未签名 IPA，最低 iOS 26）
- 下载：[AppHub.ipa](https://github.com/Telecom-Ltd/apphub-ipa-source/releases/download/apphub-v2.0.0-27/AppHub.ipa)
- 安装：TrollStore / AltStore / SideStore

## 技术

- 网站：Python 标准库实现，无第三方依赖；SQLite 存储应用索引与统计；水墨主题界面（岁寒三友 Winter Trio）
- App：SwiftUI + Rust（UniFFI），XcodeGen 生成工程，GitHub Actions 编译并做模拟器截图验证后发版

## 目录结构

```
├── app.py              # 网站后端（脱敏版）
├── front.py            # 前端反代（脱敏版）
├── ipasite_plugin.py   # Telegram 同步插件（脱敏版）
├── static/             # 网站静态资源
├── App/                # 源集 App（SwiftUI + Rust 核心）
├── docs/images/        # README 效果图
└── .github/workflows/  # CI 编译 / 模拟器截图 / 发版
```

## 致谢

水墨背景灵感 · 岁寒三友 Winter Trio by [@LxinDev](https://t.me/LxinDev/841)（https://github.com/52Lxcloud/monitor-winter-trio）
