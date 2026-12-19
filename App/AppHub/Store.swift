import Foundation
import SwiftUI

@MainActor
final class Store: ObservableObject {
    let core: Core
    @Published var apps: [AppItem] = []
    @Published var categories: [Category] = []
    @Published var news: [NewsItem] = []
    @Published var stats: Stats?
    @Published var downloads: [DownloadRecord] = []
    /// 可清缓存大小（图标 URLCache 磁盘 + 数据 cache.json）
    @Published var cacheBytes: Int64 = 0
    @Published var loading = false
    @Published var errorText: String?
    // 版本更新提示
    @Published var updateInfo: AppVersionInfo?
    @Published var showUpdate = false
    @Published var checkingUpdate = false
    @Published var manualCheckMessage: String?
    /// 工单未读回复数（悬浮钮红点）；>0 显示角标
    @Published var ticketUnread = 0
    /// 详情/工单等子页打开时隐藏悬浮工单钮（计数防嵌套进出失衡）
    @Published var fabHiddenCount = 0
    private var lastAdminReplyCounts: [String: Int] = [:]

    /// 当前 App 版本（读 Bundle，不再写死）
    static var currentVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0"
    }
    static var currentBuild: String {
        Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "0"
    }
    @AppStorage("themeMode") var modeRaw: String = ThemeMode.follow.rawValue {
        didSet { objectWillChange.send() }
    }
    var mode: ThemeMode { ThemeMode(rawValue: modeRaw) ?? .follow }
    func isDark(system: ColorScheme) -> Bool {
        switch mode {
        case .follow: return system == .dark
        case .light: return false
        case .dark: return true
        }
    }
    @AppStorage("lang") var langRaw: String = Lang.hant.rawValue {
        didSet {
            L10n.lang = Lang(rawValue: langRaw) ?? .hant
            objectWillChange.send()
            // 资讯按语言拉取，切换语言后重新拉一份对应语言的资讯
            Task { await refresh() }
        }
    }

    init() {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("YuanJi", isDirectory: true)
        core = Core(dataDir: dir.path)
        L10n.lang = Lang(rawValue: langRaw) ?? .hant
        apps = core.cachedApps()
        downloads = core.downloadHistory()
        refreshCacheBytes()
    }

    func refresh() async {
        if loading { return }
        loading = true
        defer { loading = false }
        let core = self.core
        do {
            let lang = langRaw
            let (apps, cats, news, stats) = try await Task.detached(priority: .userInitiated) {
                (try core.refreshApps(), try core.refreshCategories(),
                 try core.refreshNews(lang: lang), try core.refreshStats())
            }.value
            self.apps = apps
            self.categories = cats
            self.news = news
            self.stats = stats
            self.errorText = nil
        } catch {
            if apps.isEmpty { errorText = L10n.t("load_failed") }
        }
        downloads = core.downloadHistory()
        refreshCacheBytes()
        await refreshTicketUnread()
    }

    /// 查本地工单的客服回复数，与上次已读记录比对算未读。
    func refreshTicketUnread() async {
        let core = self.core
        let codes = Array(core.ticketCodes().prefix(20))
        if codes.isEmpty { ticketUnread = 0; return }
        let counts = await Task.detached(priority: .utility) {
            var out: [String: Int] = [:]
            for code in codes {
                if let t = try? core.fetchTicket(code: code) {
                    out[code] = t.replies.filter { $0.author == "admin" }.count
                }
            }
            return out
        }.value
        if counts.isEmpty { return }
        lastAdminReplyCounts = counts
        let seen = UserDefaults.standard.dictionary(forKey: "ticketSeenReplies") as? [String: Int] ?? [:]
        ticketUnread = counts.reduce(0) { $0 + max(0, $1.value - (seen[$1.key] ?? 0)) }
    }

    /// 点开工单入口即清红点（与网站一致）：把当前客服回复数记为已读。
    func markTicketsSeen() {
        if !lastAdminReplyCounts.isEmpty {
            var seen = UserDefaults.standard.dictionary(forKey: "ticketSeenReplies") as? [String: Int] ?? [:]
            for (k, v) in lastAdminReplyCounts { seen[k] = v }
            UserDefaults.standard.set(seen, forKey: "ticketSeenReplies")
        }
        ticketUnread = 0
    }

    func filtered(query: String, category: String, sort: String) -> [AppItem] {
        core.search(query: query, category: category, sort: sort)
    }

    // ----- 下载文件管理 -----
    // IPA 文件都在 Documents 根目录（详情页下载与更新包同处），记录在核心 state.json。

    static var documentsDir: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    /// 记录对应的本地文件 URL；文件名只取最后一截并校验仍在 Documents 内，防路径穿越。
    func downloadFileURL(_ filename: String) -> URL? {
        let name = (filename as NSString).lastPathComponent
        guard !name.isEmpty, name != ".", name != ".." else { return nil }
        let url = Store.documentsDir.appendingPathComponent(name).standardizedFileURL
        let root = Store.documentsDir.standardizedFileURL.path
        guard url.path.hasPrefix(root + "/") else { return nil }
        return url
    }

    /// 本地已有该应用（任意版本）且文件实际存在的下载记录，最新一条。
    func localDownload(for app: AppItem) -> DownloadRecord? {
        downloads.first { $0.appId == app.id && downloadFileExists($0) }
    }

    func downloadFileExists(_ record: DownloadRecord) -> Bool {
        guard let url = downloadFileURL(record.filename) else { return false }
        return FileManager.default.fileExists(atPath: url.path)
    }

    /// Documents 里全部 .ipa 的实际占用（含更新包等无记录文件）。
    var downloadsTotalBytes: Int64 {
        let fm = FileManager.default
        guard let names = try? fm.contentsOfDirectory(atPath: Store.documentsDir.path)
        else { return 0 }
        var total: Int64 = 0
        for name in names where name.lowercased().hasSuffix(".ipa") {
            if let attrs = try? fm.attributesOfItem(
                atPath: Store.documentsDir.appendingPathComponent(name).path),
               let size = attrs[.size] as? NSNumber {
                total += size.int64Value
            }
        }
        return total
    }

    /// 删除一条下载：删记录；同名文件无其他记录引用时一并删本地 IPA。
    func deleteDownload(_ record: DownloadRecord) {
        _ = core.deleteDownload(filename: record.filename, ts: record.ts)
        downloads = core.downloadHistory()
        if !downloads.contains(where: { $0.filename == record.filename }),
           let url = downloadFileURL(record.filename) {
            try? FileManager.default.removeItem(at: url)
        }
        objectWillChange.send()
    }

    /// 清空全部下载：记录全清，Documents 里全部 .ipa（含更新包）一并删除。
    func clearAllDownloads() {
        _ = core.clearDownloads()
        downloads = []
        let fm = FileManager.default
        if let names = try? fm.contentsOfDirectory(atPath: Store.documentsDir.path) {
            for name in names where name.lowercased().hasSuffix(".ipa") {
                if let url = downloadFileURL(name) {
                    try? fm.removeItem(at: url)
                }
            }
        }
        objectWillChange.send()
    }

    // ----- 清除缓存 -----

    func refreshCacheBytes() {
        cacheBytes = Int64(URLCache.shared.currentDiskUsage) + core.cacheSize()
    }

    /// 清图标缓存（URLCache）+ 数据缓存（cache.json）。
    /// 不动工单号、语言/外观等设置与下载历史/文件。
    func clearCache() {
        URLCache.shared.removeAllCachedResponses()
        core.clearCache()
        refreshCacheBytes()
    }

    func appById(_ id: Int64) -> AppItem? { apps.first { $0.id == id } }

    /// 检查 App 新版：启动时自动查（失败静默、同一版本点过「稍后」24 小时内不重复弹），
    /// 「我的」页手动查则无新版/失败都给提示。
    func checkForUpdate(manual: Bool) async {
        // CI 截图开关（sim-screenshot.sh 预置 UserDefaults ci_screen=update）：
        // 用 mock 数据弹更新提示验收界面，正常用户不会有这个 default。
        if UserDefaults.standard.string(forKey: "ci_screen") == "update" {
            updateInfo = AppVersionInfo(version: "9.9.9", build: "99",
                                        url: "https://ipa.vrrc.ccwu.cc",
                                        notes: L10n.t("ci_mock_notes"))
            showUpdate = true
            return
        }
        if checkingUpdate { return }
        checkingUpdate = true
        defer { checkingUpdate = false }
        let core = self.core
        do {
            let info = try await Task.detached(priority: .userInitiated) {
                try core.checkAppVersion()
            }.value
            if versionIsNewer(info.version, than: Store.currentVersion) {
                updateInfo = info
                if manual || !isUpdateSnoozed(version: info.version) {
                    showUpdate = true
                }
            } else if manual {
                manualCheckMessage = L10n.t("up_to_date")
            }
        } catch {
            if manual { manualCheckMessage = L10n.t("load_failed") }
        }
    }

    private func isUpdateSnoozed(version: String) -> Bool {
        let d = UserDefaults.standard
        guard d.string(forKey: "updateSnoozeVersion") == version else { return false }
        return Date().timeIntervalSince1970 < d.double(forKey: "updateSnoozeUntil")
    }

    /// 「稍后」：同一版本 24 小时内不再自动弹。
    func snoozeUpdate() {
        guard let info = updateInfo else { return }
        let d = UserDefaults.standard
        d.set(info.version, forKey: "updateSnoozeVersion")
        d.set(Date().timeIntervalSince1970 + 24 * 3600, forKey: "updateSnoozeUntil")
        showUpdate = false
    }
}

extension AppItem: Identifiable {}
extension Category: Identifiable { public var id: String { slug } }
extension NewsItem: Identifiable { public var id: String { date + title } }
extension DownloadRecord: Identifiable { public var id: String { "\(ts)-\(filename)" } }
extension SourceInfo: Identifiable { public var id: String { url } }
extension Ticket: Identifiable { public var id: String { code } }

func formatSize(_ bytes: Int64) -> String {
    let mb = Double(bytes) / 1_048_576
    if mb >= 1024 { return String(format: "%.2f GB", mb / 1024) }
    if mb >= 1 { return String(format: "%.1f MB", mb) }
    return String(format: "%.0f KB", Double(bytes) / 1024)
}

func formatDate(_ ts: Int64) -> String {
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd"
    return f.string(from: Date(timeIntervalSince1970: TimeInterval(ts)))
}

func formatDateTime(_ ts: Int64) -> String {
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd HH:mm"
    return f.string(from: Date(timeIntervalSince1970: TimeInterval(ts)))
}
