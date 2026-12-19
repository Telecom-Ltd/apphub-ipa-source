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
- 后台管理：应用管理、数据中心、访问探针、工单处理
- Telegram 频道自动同步：新包自动入库，同应用只保留最新版
- 按需缓存：下载时从源头拉取并缓存，LRU 自动清理
- 工单系统（替代私信留言）：选类型（App 问题 / 下载问题 / 功能建议 / 其他）提交，拿到工单号后随时查询处理状态（待处理 / 处理中 / 已回复 / 已关闭）与回复流，可追加回复；网站与 App 共用同一套工单，在一边提交、另一边凭工单号也能查

## 源集 YuanJi（iOS App）

原生 SwiftUI 界面 + Rust 核心（UniFFI 桥接），不嵌套网页。数据与网站实时同步，网站抓到新包、资讯更新，App 刷新即是同一份内容。

<p align="center">
  <img src="docs/images/yuanji-light.jpg" width="260" alt="源集浅色模式">
  <img src="docs/images/yuanji-dark.jpg" width="260" alt="源集深色模式">
  <img src="docs/images/yuanji-en.jpg" width="260" alt="源集英文模式">  
  <img src="docs/images/yuanji-me.jpg" width="260" alt="源集我的页">
</p>

- 五标签：合集 / 分类源 / 搜索 / 资讯 / 我的
- 收藏、最近浏览、下载历史；收藏应用有新版时提示
- 原生下载 IPA 带进度条，下完直接分享 / 存文件
- 一键复制订阅源与分类源
- 繁體中文 · 简体中文 · English 三语切换
- 全局深色模式，跟随系统黑白，也可手动锁定
- 图标本地缓存、数据本地缓存，离线可看
- 3 个可爱备选图标，设置里随意切换
- 工单：「我的」页提交问题 / 建议，查看状态徽章与回复流，追加回复；也能输入工单号添加网站上提交的工单，网站与 App 同一份数据
- 版本更新提示：启动自动检查新版，弹窗显示更新说明，可在 App 内下载新版 IPA 并分享覆盖安装，也可跳浏览器下载；「我的 → 关于源集」可手动检查更新

<p align="center">
  <img src="docs/images/yuanji-icons.jpg" width="640" alt="源集备选图标：大橘抱印、橘子猫、奶油猫爪">
</p>

<p align="center">
  <img src="docs/images/yuanji-home.jpg" width="260" alt="源集主屏幕图标">
</p>

### 2.1.0 新增

- **工单系统**：「我的」页圆形客服入口进入，提交工单、看状态徽章与回复流、追加回复；支持输入工单号添加网站上提交的工单，本机保存工单号，下拉刷新同步最新回复
   <p align="center"><img src="docs/images/yuanji-tickets.jpg" width="260" alt="工单"></p>
- **版本更新提示**：启动自动检查新版，弹窗显示版本号与更新说明；「立即更新」在 App 内下载新版 IPA 带进度条，下完分享覆盖安装；也可跳浏览器下载，或「稍后」延后提醒（同一版本 24 小时内不重复弹）；「我的 → 关于源集」可手动检查更新并显示当前版本
- 关于页版本号改为读取 App 本身，不再写死

### 下载安装

- 最新版：**2.1.0**（未签名 IPA，最低 iOS 26）
- 下载：[AppHub.ipa](https://github.com/Telecom-Ltd/apphub-ipa-source/releases/download/apphub-v2.0.0-38/AppHub.ipa)
- 安装：TrollStore / AltStore / SideStore

### 热更新

应用列表、分类源、资讯、工单状态等数据全部实时从网站同步：网站上新包、资讯更新、工单回复，App 下拉刷新即是最新内容，无需更新 App。App 本身有新版本时，启动会弹窗提示并显示更新说明，可直接在 App 内下载新版 IPA、分享到 TrollStore / AltStore 覆盖安装（iOS 不允许 App 在运行中替换自身程序，覆盖安装即是同类 App 的标准做法），收藏、历史与工单号都会保留。

<p align="center"><img src="docs/images/yuanji-update.jpg" width="260" alt="更新提示"></p>

## 技术

- 网站：Python 标准库实现，无第三方依赖；SQLite 存储应用索引与统计；水墨主题界面（岁寒三友 Winter Trio）
- App：SwiftUI + Rust（UniFFI），XcodeGen 生成工程，GitHub Actions 编译并做模拟器截图验证后发版

## 目录结构

```
├── app.py              # 网站后端
├── front.py            # 前端反代
├── ipasite_plugin.py   # Telegram 同步插件
├── static/             # 网站静态资源
├── App/                # 源集 App（SwiftUI + Rust 核心）
├── docs/images/        # README 效果图
└── .github/workflows/  # CI 编译 / 模拟器截图 / 发版
```

## 致谢

水墨背景灵感 · 岁寒三友 Winter Trio by [@LxinDev](https://t.me/LxinDev/841)（https://github.com/52Lxcloud/monitor-winter-trio）
