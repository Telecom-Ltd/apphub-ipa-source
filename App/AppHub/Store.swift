import Foundation
import SwiftUI

@MainActor
final class Store: ObservableObject {
    let core: Core
    @Published var apps: [AppItem] = []
    @Published var categories: [Category] = []
    @Published var news: [NewsItem] = []
    @Published var stats: Stats?
    @Published var favorites: [Favorite] = []
    @Published var updates: [UpdateInfo] = []
    @Published var loading = false
    @Published var errorText: String?
    // 版本更新提示
    @Published var updateInfo: AppVersionInfo?
    @Published var showUpdate = false
    @Published var checkingUpdate = false
    @Published var manualCheckMessage: String?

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
        favorites = core.favorites()
        updates = core.favoriteUpdates()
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
        favorites = core.favorites()
        updates = core.favoriteUpdates()
    }

    func filtered(query: String, category: String, sort: String) -> [AppItem] {
        core.search(query: query, category: category, sort: sort)
    }

    func toggleFavorite(_ app: AppItem) {
        _ = core.toggleFavorite(app: app)
        favorites = core.favorites()
        updates = core.favoriteUpdates()
    }

    func isFavorite(_ app: AppItem) -> Bool {
        favorites.contains { $0.bundleId == app.bundleId }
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
extension Favorite: Identifiable { public var id: String { bundleId } }
extension DownloadRecord: Identifiable { public var id: String { "\(ts)-\(filename)" } }
extension SourceInfo: Identifiable { public var id: String { url } }
extension UpdateInfo: Identifiable { public var id: String { bundleId } }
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
