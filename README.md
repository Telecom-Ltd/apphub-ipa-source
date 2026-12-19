# 应用源 AppHub

AppHub 是一个收集整理 iOS IPA 应用的订阅源网站，并配有原生 App「源集」。你可以在网站或 App 里浏览、搜索、按分类查看应用并下载 IPA，也可以把订阅源地址添加到 AltStore / SideStore 里使用。

🌐 在线站点：https://ipa.vrrc.ccwu.cc

## 订阅源地址

把下面的地址复制到 AltStore / SideStore 的订阅源添加处即可；只想看某个分类时，用分类源页面里对应分类的地址。

| 订阅源 | 地址 |
| --- | --- |
| 全部应用 | https://ipa.vrrc.ccwu.cc/source.json |
| 分类源 | https://ipa.vrrc.ccwu.cc/sources |

## 网站功能

- **浏览与搜索**：查看应用列表，按分类浏览，或直接搜索应用名；界面支持繁體中文、简体中文和 English。
- **订阅源**：提供 AltStore 格式的全部应用源和分类源，地址见上表。
- **资讯**：汇总 iOS 侧载、越狱与安全方面的动态，每日更新。
- **工单**：有问题或建议时提交工单，凭工单号查询处理进度，详见下方「工单」。
- **自动同步**：Telegram 频道有新包时自动入库，同一个应用只保留最新版。
- **按需缓存**：下载时才从源头拉取文件并缓存，之后下载更快；缓存空间不足时自动清理较旧的缓存。
- **后台管理**：管理员用来维护应用、查看数据与访问情况、处理工单。

## 源集 YuanJi（iOS App）

「源集」是 AppHub 的 iOS 原生 App，不嵌套网页。它和网站共用同一份数据：网站上了新包、资讯更新后，在 App 里下拉刷新就能看到最新内容。

<p align="center">
  <img src="docs/images/yuanji-light.jpg" width="200" alt="源集浅色模式">
  <img src="docs/images/yuanji-dark.jpg" width="200" alt="源集深色模式">
  <img src="docs/images/yuanji-en.jpg" width="200" alt="源集英文模式">
  <img src="docs/images/yuanji-me.jpg" width="200" alt="源集我的页">
</p>

- **五个标签**：底部依次是合集、分类源、搜索、资讯、我的，点标签切换页面。
- **收藏与历史**：收藏常用应用，查看最近浏览和下载历史；收藏的应用有新版时会提示。
- **下载 IPA**：在 App 内下载并显示进度，下完可以直接分享或存到文件。
- **复制订阅源**：一键复制全部源或分类源地址，粘贴到 AltStore / SideStore 使用。
- **三语切换**：繁體中文、简体中文、English，在设置里切换。
- **深色模式**：跟随系统黑白自动切换，也可以手动锁定浅色或深色。
- **本地缓存**：应用图标和数据缓存在本机，离线时也能看已缓存的内容。
- **备选图标**：内置 3 个备选图标，在设置里切换主屏幕图标。

<p align="center">
  <img src="docs/images/yuanji-icons.jpg" width="420" alt="源集备选图标：大橘抱印、橘子猫、奶油猫爪">
  <img src="docs/images/yuanji-home.jpg" width="180" alt="源集主屏幕图标">
</p>

### 2.1.0 新增

- **工单系统**：从「我的」页的圆形客服入口进入，可以提交工单、看处理状态和回复、追加回复；也可以输入工单号，把网站上提交的工单加进来，工单号保存在本机，下拉刷新同步最新回复。
- **版本更新提示**：启动时自动检查新版，有新版会弹窗显示版本号和更新说明；点「立即更新」在 App 内下载新版 IPA（带进度条），下完分享覆盖安装，也可以跳到浏览器下载；点「稍后」会延后提醒，同一版本 24 小时内不重复弹。在「我的 → 关于源集」可以手动检查更新，并看到当前版本。
- **关于页版本号**：改为读取 App 本身的版本号，不再写死。

<p align="center">
  <img src="docs/images/yuanji-tickets.jpg" width="200" alt="工单">
  <img src="docs/images/yuanji-update.jpg" width="200" alt="更新提示">
</p>

## 工单

遇到 App 问题、下载问题，或有功能建议时，可以提交工单，不用再私信留言。

- **怎么提交**：在网站或 App「我的」页的客服入口，选择类型（App 问题 / 下载问题 / 功能建议 / 其他），填写内容后提交。
- **怎么查询**：提交后会拿到一个工单号，请保存好；之后凭工单号随时查询处理状态（待处理 / 处理中 / 已回复 / 已关闭）和全部回复，也可以追加回复。
- **两边通用**：网站和 App 共用同一套工单，在一边提交的工单，在另一边输入工单号也能查。

## 热更新

这里的热更新分两部分：

- **内容更新不用装新版**：应用列表、分类源、资讯、工单状态等数据都从网站实时同步。网站上了新包、资讯更新或工单有了回复，在 App 里下拉刷新就是最新内容，不需要更新 App。
- **App 本身有新版时**：启动会弹窗提示并显示更新说明，可以直接在 App 内下载新版 IPA，再分享到 TrollStore / AltStore 覆盖安装。iOS 不允许 App 在运行中替换自己的程序，覆盖安装是同类 App 的标准做法；覆盖安装后，收藏、历史和工单号都会保留。

## 下载安装

- 最新版：**2.1.1**（未签名 IPA，最低 iOS 26）
- 下载：[AppHub.ipa](https://github.com/Telecom-Ltd/apphub-ipa-source/releases/download/apphub-v2.0.0-40/AppHub.ipa)
- 安装：下载后用 TrollStore / AltStore / SideStore 安装。

## 技术栈

- **网站**：Python 标准库实现，无第三方依赖；SQLite 存储应用索引与统计；水墨主题界面（岁寒三友 Winter Trio）。
- **App**：SwiftUI 界面 + Rust 核心（UniFFI 桥接），XcodeGen 生成工程；GitHub Actions 编译并做模拟器截图验证后发版。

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

## 免责声明

本项目只做 IPA 应用信息的收集整理和订阅源格式生成，应用本身的版权归其原作者所有。IPA 为未签名文件，下载和安装前请自行判断来源与风险；因下载、安装或使用这些应用造成的问题，本项目不承担责任。如有侵权内容，请通过工单联系处理。

## 致谢

水墨背景灵感 · 岁寒三友 Winter Trio by [@LxinDev](https://t.me/LxinDev/841)（https://github.com/52Lxcloud/monitor-winter-trio）
