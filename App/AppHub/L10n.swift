import Foundation

enum Lang: String, CaseIterable {
    case hant, zh, en
    var label: String {
        switch self {
        case .hant: return "繁體中文"
        case .zh: return "简体中文"
        case .en: return "English"
        }
    }
}

/// 界面文案三语表：key -> [繁, 简, 英]
enum L10n {
    static var lang: Lang = .hant

    private static let table: [String: [String]] = [
        "brand": ["源集", "源集", "YuanJi"],
        "refresh": ["重新整理", "刷新", "Refresh"],
        "load_failed": ["載入失敗，請檢查網絡後重試", "加载失败，请检查网络后重试", "Failed to load. Check your connection and retry."],
        "download_failed": ["下載失敗，請稍後重試", "下载失败，请稍后重试", "Download failed. Please try again later."],
        "tab_home": ["合集", "合集", "Apps"],
        "tab_sources": ["分類源", "分类源", "Sources"],
        "tab_search": ["搜尋", "搜索", "Search"],
        "tab_news": ["資訊", "资讯", "News"],
        "tab_me": ["我的", "我的", "Me"],
        "all": ["全部", "全部", "All"],
        "sort_new": ["最新", "最新", "Newest"],
        "sort_downloads": ["下載量", "下载量", "Downloads"],
        "sort_name": ["名稱", "名称", "Name"],
        "search_hint": ["搜尋應用名稱或 Bundle ID", "搜索应用名称或 Bundle ID", "Search name or Bundle ID"],
        "download_ipa": ["下載 IPA", "下载 IPA", "Download IPA"],
        "downloading": ["下載中", "下载中", "Downloading"],
        "copy_source": ["複製訂閱源", "复制订阅源", "Copy Source URL"],
        "copied": ["已複製", "已复制", "Copied"],
        "favorite": ["收藏", "收藏", "Favorite"],
        "favorited": ["已收藏", "已收藏", "Favorited"],
        "version": ["版本", "版本", "Version"],
        "size": ["大小", "大小", "Size"],
        "min_os": ["最低系統", "最低系统", "Requires"],
        "downloads": ["下載次數", "下载次数", "Downloads"],
        "category": ["分類", "分类", "Category"],
        "updated": ["更新時間", "更新时间", "Updated"],
        "cached": ["已緩存", "已缓存", "Cached"],
        "favorites": ["我的收藏", "我的收藏", "Favorites"],
        "recent": ["最近瀏覽", "最近浏览", "Recently Viewed"],
        "history": ["下載歷史", "下载历史", "Download History"],
        "tools": ["側載工具", "侧载工具", "Sideload Tools"],
        "language": ["語言", "语言", "Language"],
        "theme": ["主題 · 歲寒三友", "主题 · 岁寒三友", "Theme · Winter Trio"],
        "theme_mode": ["深淺", "深浅", "Appearance"],
        "app_icon": ["App 圖標", "App 图标", "App Icon"],
        "icon_main": ["朱紅印章", "朱红印章", "Vermilion Seal"],
        "icon_catseal": ["大橘抱印", "大橘抱印", "Cat & Seal"],
        "icon_orangecat": ["橘子貓", "橘子猫", "Orange Cat"],
        "icon_paw": ["奶油貓爪", "奶油猫爪", "Cream Paw"],
        "icon_switch_failed": ["圖標切換失敗，請重試", "图标切换失败，请重试", "Could not switch icon. Please try again."],
        "empty": ["暫無內容", "暂无内容", "Nothing here yet"],
        "updates_available": ["收藏應用有新版", "收藏应用有新版", "Favorite updates"],
        "share": ["分享 / 存檔案", "分享 / 存文件", "Share / Save"],
        "download_done": ["下載完成", "下载完成", "Download complete"],
        "loading": ["載入中…", "加载中…", "Loading…"],
        "retry": ["重試", "重试", "Retry"],
        "source_all": ["全部應用", "全部应用", "All Apps"],
        "apps_count": ["個應用", "个应用", "apps"],
        "read_more": ["查看原文", "查看原文", "Read source"],
        "about": ["關於源集", "关于源集", "About YuanJi"],
        "about_text": [
            "源集是應用源 AppHub 的原生 App：瀏覽、搜尋與下載 IPA，訂閱源可匯入 AltStore / SideStore 自動更新。內容來自網絡，僅供學習交流。",
            "源集是应用源 AppHub 的原生 App：浏览、搜索与下载 IPA，订阅源可导入 AltStore / SideStore 自动更新。内容来自网络，仅供学习交流。",
            "YuanJi is the native app for AppHub: browse, search and download IPAs, or import the source into AltStore / SideStore for auto-updates.",
        ],
    ]

    static func t(_ key: String) -> String {
        guard let row = table[key] else { return key }
        switch lang {
        case .hant: return row[0]
        case .zh: return row[1]
        case .en: return row[2]
        }
    }

    /// 站点分类名（简体）-> 当前语言
    static func category(_ name: String) -> String {
        let map: [String: [String]] = [
            "工具与巨魔": ["工具與巨魔", "工具与巨魔", "Tools"],
            "影音娱乐": ["影音娛樂", "影音娱乐", "Media"],
            "社交聊天": ["社交聊天", "社交聊天", "Social"],
            "生活办公": ["生活辦公", "生活办公", "Life"],
            "其他": ["其他", "其他", "Other"],
            "全部应用": ["全部應用", "全部应用", "All Apps"],
        ]
        guard let row = map[name] else { return name }
        switch lang {
        case .hant: return row[0]
        case .zh: return row[1]
        case .en: return row[2]
        }
    }
}
