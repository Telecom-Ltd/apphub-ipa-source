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
    @AppStorage("themeScene") var sceneRaw: String = ThemeScene.bamboo.rawValue {
        didSet { objectWillChange.send() }
    }
    @AppStorage("themeMode") var modeRaw: String = ThemeMode.follow.rawValue {
        didSet { objectWillChange.send() }
    }
    var scene: ThemeScene { ThemeScene(rawValue: sceneRaw) ?? .bamboo }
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
}

extension AppItem: Identifiable {}
extension Category: Identifiable { public var id: String { slug } }
extension NewsItem: Identifiable { public var id: String { date + title } }
extension Favorite: Identifiable { public var id: String { bundleId } }
extension DownloadRecord: Identifiable { public var id: String { "\(ts)-\(filename)" } }
extension SourceInfo: Identifiable { public var id: String { url } }
extension UpdateInfo: Identifiable { public var id: String { bundleId } }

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
