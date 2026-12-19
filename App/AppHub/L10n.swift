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
        "version": ["版本", "版本", "Version"],
        "size": ["大小", "大小", "Size"],
        "min_os": ["最低系統", "最低系统", "Requires"],
        "downloads": ["下載次數", "下载次数", "Downloads"],
        "category": ["分類", "分类", "Category"],
        "updated": ["更新時間", "更新时间", "Updated"],
        "cached": ["已緩存", "已缓存", "Cached"],
        "history": ["下載歷史", "下载历史", "Download History"],
        "tools": ["側載工具", "侧载工具", "Sideload Tools"],
        "language": ["語言", "语言", "Language"],
        "theme": ["外觀", "外观", "Appearance"],
        "theme_mode": ["深淺", "深浅", "Appearance"],
        "empty": ["暫無內容", "暂无内容", "Nothing here yet"],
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
        // 数据来源署名
        "data_sources": ["資料來源", "数据来源", "Data Sources"],
        "data_sources_intro": [
            "應用數據來自以下 Telegram 頻道，經應用源 AppHub 整理同步：",
            "应用数据来自以下 Telegram 频道，经应用源 AppHub 整理同步：",
            "App data comes from the following Telegram channels, curated and synced via AppHub:",
        ],
        "source_website": ["官方網站", "官方网站", "Website"],
        "disclaimer": [
            "本站僅供學習交流 · 內容來自網絡，如有侵權請聯繫刪除",
            "本站仅供学习交流 · 内容来自网络，如有侵权请联系删除",
            "For learning and discussion only · Content comes from the internet; contact us for removal if it infringes your rights.",
        ],
        "source_credit": [
            "數據來源：@iOS_TrollStore · @ae86_ios · @huamidev",
            "数据来源：@iOS_TrollStore · @ae86_ios · @huamidev",
            "Source: @iOS_TrollStore · @ae86_ios · @huamidev",
        ],

        "downloaded": ["已下載", "已下载", "Downloaded"],
        "redownload": ["重新下載", "重新下载", "Re-download"],
        "update_to": ["更新到", "更新到", "Update to"],
        // 下载管理 / 清除缓存
        "storage": ["儲存空間", "存储空间", "Storage"],
        "clear_cache": ["清除緩存", "清除缓存", "Clear Cache"],
        "clear_cache_confirm": ["清除圖標與數據緩存？工單號、設定與下載檔案不受影響。", "清除图标与数据缓存？工单号、设置与下载文件不受影响。", "Clear icon and data cache? Tickets, settings and downloads are kept."],
        "downloads_total": ["下載檔案共佔用", "下载文件共占用", "Downloads use"],
        "clear_all_downloads": ["清空全部下載檔案", "清空全部下载文件", "Delete All Downloads"],
        "clear_all_confirm": ["刪除全部已下載的 IPA 檔案與下載記錄？此操作不可恢復。", "删除全部已下载的 IPA 文件与下载记录？此操作不可恢复。", "Delete all downloaded IPA files and records? This cannot be undone."],
        "delete": ["刪除", "删除", "Delete"],
        "file_missing": ["檔案已不存在", "文件已不存在", "File missing"],
        "downloads_empty": ["還沒有下載記錄", "还没有下载记录", "No downloads yet"],
        "downloads_empty_sub": ["下載過的 IPA 會出現在這裡，可在此刪除釋放空間", "下载过的 IPA 会出现在这里，可在此删除释放空间", "Downloaded IPAs appear here; delete them to free up space."],
        "swipe_delete_hint": ["左滑可刪除單條，下載檔案一併移除", "左滑可删除单条，下载文件一并移除", "Swipe left to delete an item and its file."],
        // 工单
        "tickets": ["工單", "工单", "Tickets"],
        "tickets_sub": ["問題反饋與進度查詢", "问题反馈与进度查询", "Report issues & track progress"],
        "my_tickets": ["我的工單", "我的工单", "My Tickets"],
        "new_ticket": ["新建工單", "新建工单", "New Ticket"],
        "add_ticket_code": ["輸入工單號", "输入工单号", "Enter Ticket Code"],
        "ticket_code_hint": ["工單號", "工单号", "Ticket code"],
        "add": ["添加", "添加", "Add"],
        "cancel": ["取消", "取消", "Cancel"],
        "submit": ["提交", "提交", "Submit"],
        "submitting": ["提交中…", "提交中…", "Submitting…"],
        "ticket_type": ["類型", "类型", "Type"],
        "ticket_type_app": ["App 問題", "App 问题", "App Issue"],
        "ticket_type_download": ["下載問題", "下载问题", "Download Issue"],
        "ticket_type_feature": ["功能建議", "功能建议", "Feature Request"],
        "ticket_type_other": ["其他", "其他", "Other"],
        "ticket_title": ["標題", "标题", "Title"],
        "ticket_title_hint": ["一句話說清問題", "一句话说清问题", "Summarize the issue"],
        "ticket_contact": ["聯繫方式（選填）", "联系方式（选填）", "Contact (optional)"],
        "ticket_contact_hint": ["郵箱 / Telegram 等", "邮箱 / Telegram 等", "Email / Telegram, etc."],
        "ticket_body": ["詳細描述", "详细描述", "Details"],
        "ticket_body_hint": ["發生了什麼？怎麼復現？", "发生了什么？怎么复现？", "What happened? How to reproduce?"],
        "ticket_status_pending": ["待處理", "待处理", "Pending"],
        "ticket_status_processing": ["處理中", "处理中", "In Progress"],
        "ticket_status_replied": ["已回覆", "已回复", "Replied"],
        "ticket_status_closed": ["已關閉", "已关闭", "Closed"],
        "ticket_empty": ["還沒有工單", "还没有工单", "No tickets yet"],
        "ticket_empty_sub": ["遇到問題或有建議，提交工單告訴我們", "遇到问题或有建议，提交工单告诉我们", "Hit a problem or have an idea? Send us a ticket."],
        "ticket_load_failed": ["工單載入失敗", "工单加载失败", "Could not load tickets"],
        "ticket_submit_failed": ["提交失敗，請稍後重試", "提交失败，请稍后重试", "Submission failed. Please try again later."],
        "ticket_submitted": ["工單已提交", "工单已提交", "Ticket submitted"],
        "ticket_code_is": ["你的工單號（請保存，可在網站查詢）", "你的工单号（请保存，可在网站查询）", "Your ticket code (save it to check on the website)"],
        "copy": ["複製", "复制", "Copy"],
        "ticket_author_me": ["我", "我", "Me"],
        "ticket_author_admin": ["客服", "客服", "Support"],
        "ticket_no_replies": ["暫無回覆，請耐心等待", "暂无回复，请耐心等待", "No replies yet. Please hang tight."],
        "ticket_reply_hint": ["追加回覆…", "追加回复…", "Add a reply…"],
        "send": ["發送", "发送", "Send"],
        "ticket_closed_hint": ["工單已關閉，不能再回覆", "工单已关闭，不能再回复", "This ticket is closed and can no longer be replied to."],
        "ticket_reply_failed": ["回覆失敗，請稍後重試", "回复失败，请稍后重试", "Reply failed. Please try again later."],
        "ticket_created": ["提交於", "提交于", "Submitted"],
        // 版本更新
        "check_update": ["檢查更新", "检查更新", "Check for Updates"],
        "current_version": ["目前版本", "当前版本", "Current version"],
        "checking_update": ["檢查中…", "检查中…", "Checking…"],
        "up_to_date": ["已是最新版本", "已是最新版本", "You are up to date"],
        "update_available_title": ["有新版本", "有新版本", "Update Available"],
        "update_now": ["立即更新", "立即更新", "Update Now"],
        "update_browser": ["瀏覽器下載", "浏览器下载", "Download in Browser"],
        "update_later": ["稍後", "稍后", "Later"],
        "update_install_hint": ["下載完成，點分享用 TrollStore / AltStore 覆蓋安裝即可", "下载完成，点分享用 TrollStore / AltStore 覆盖安装即可", "Downloaded. Tap Share and install over the current app with TrollStore / AltStore."],
        "ci_mock_notes": ["新增工單功能：提交問題、查詢進度、追加回覆。\n版本更新提示與 App 內下載。", "新增工单功能：提交问题、查询进度、追加回复。\n版本更新提示与 App 内下载。", "New: support tickets to report issues and track replies.\nUpdate prompts with in-app download."],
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
