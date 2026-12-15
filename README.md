# 应用源 AppHub

iOS IPA 订阅源网站：收集整理 IPA 应用，生成 AltStore / SideStore 格式订阅源，支持在线浏览、搜索、分类与下载。

🌐 在线站点：https://ipa.vrrc.ccwu.cc

## 功能

- 应用列表 / 搜索 / 分类浏览，繁體中文 · 简体中文 · English
- AltStore 格式订阅源（全部源 + 分类源）
- 后台管理：应用管理、数据中心、访问探针、私信留言板
- Telegram 频道自动同步：新包自动入库，同应用只保留最新版
- 按需缓存：下载时从源头拉取并缓存，LRU 自动清理

## 技术

- Python 标准库实现，无第三方依赖
- SQLite 存储应用索引与统计
- 水墨主题界面（岁寒三友 Winter Trio）

## 致谢

水墨背景灵感 · 岁寒三友 Winter Trio by [@LxinDev](https://t.me/LxinDev/841)（https://github.com/52Lxcloud/monitor-winter-trio）
