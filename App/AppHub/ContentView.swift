import SwiftUI
import UIKit

struct ContentView: View {
    @EnvironmentObject var store: Store
    @Environment(\.colorScheme) private var systemScheme
    // CI 截图开关（sim-screenshot.sh 预置 UserDefaults ci_screen=tickets）：
    // 启动直接切到「我的」页并打开工单页验收界面，正常用户不会有这个 default。
    @State private var tab = ["tickets", "me", "about", "downloads"].contains(UserDefaults.standard.string(forKey: "ci_screen") ?? "") ? 4 : 0
    @State private var showTicketSheet = false
    var body: some View {
            TabView(selection: $tab) {
            HomeView()
                .tabItem { Label(L10n.t("tab_home"), systemImage: "square.grid.2x2.fill") }
                .tag(0)
            SourcesView()
                .tabItem { Label(L10n.t("tab_sources"), systemImage: "link.circle.fill") }
                .tag(1)
            SearchView()
                .tabItem { Label(L10n.t("tab_search"), systemImage: "magnifyingglass") }
                .tag(2)
            NewsView()
                .tabItem { Label(L10n.t("tab_news"), systemImage: "newspaper.fill") }
                .tag(3)
            MeView()
                .tabItem { Label(L10n.t("tab_me"), systemImage: "person.crop.circle.fill") }
                .tag(4)
            }
            .tint(accent)
            .environment(\.defaultMinListRowHeight, 40)
            .overlay(alignment: .bottomTrailing) {
                if store.fabHiddenCount == 0 {
                    ticketFab
                        .padding(.trailing, 16)
                        .padding(.bottom, 96)
                }
            }
            .sheet(isPresented: $showTicketSheet) {
                NavigationStack {
                    TicketsView()
                        .toolbar {
                            ToolbarItem(placement: .topBarLeading) {
                                Button(L10n.t("cancel")) { showTicketSheet = false }
                            }
                        }
                }
            }
        .preferredColorScheme(store.mode == .follow ? nil
                              : (store.mode == .dark ? .dark : .light))
        .sheet(isPresented: $store.showUpdate) {
            if let info = store.updateInfo {
                UpdatePromptView(info: info)
            }
        }
        .task {
            // CI 更新弹窗截图用 mock 数据，先弹再刷新，免得等网络
            if UserDefaults.standard.string(forKey: "ci_screen") == "update" {
                await store.checkForUpdate(manual: false)
            }
            await store.refresh()
            // 工单页截图时不弹更新提示，避免遮挡验收画面
            let ci = UserDefaults.standard.string(forKey: "ci_screen")
            if ci != "tickets" && ci != "update" && ci != "about" && ci != "me" && ci != "downloads" && ci != "detail-downloaded" {
                await store.checkForUpdate(manual: false)
            }
        }
    }
}

extension ContentView {
    /// 悬浮工单钮：右下角正圆低饱和深棕半透明 + 白描边气泡（与网站同款），
    /// 悬在标签栏上方；未读回复红点角标，点开清红点进工单页。
    var ticketFab: some View {
        Button {
            store.markTicketsSeen()
            showTicketSheet = true
        } label: {
            ZStack(alignment: .topTrailing) {
                ZStack {
                    Circle()
                        .fill(Color(red: 0.35, green: 0.27, blue: 0.21).opacity(0.92))
                    Circle()
                        .strokeBorder(.white, lineWidth: 1.5)
                    Image(systemName: "bubble.left")
                        .font(.system(size: 20, weight: .semibold))
                        .foregroundStyle(.white)
                }
                .frame(width: 52, height: 52)
                .shadow(color: .black.opacity(0.25), radius: 6, y: 3)
                if store.ticketUnread > 0 {
                    Text(store.ticketUnread > 9 ? "9+" : "\(store.ticketUnread)")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 5).padding(.vertical, 2)
                        .background(.red, in: Capsule())
                        .offset(x: 4, y: -4)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel(L10n.t("tickets"))
    }
}

struct HomeView: View {
    @EnvironmentObject var store: Store
    @State private var category = ""
    @State private var sort = "new"
    // CI 截图开关 ci_screen=detail-downloaded 时自动打开首个应用详情（已下载态 mock）
    @State private var showCIDetail = false

    var body: some View {
        NavigationStack {
            // 分类条放 VStack 顶部，不要用 safeAreaInset 挂在 List 上：
            // 那样大标题区会空占一大片高度且标题不渲染（2.0.1 模拟器截图顶栏留白即此因），
            // 五个标签统一 inline 标题保持顶栏紧凑。
            VStack(spacing: 0) {
                categoryChips
                List {
                Section {
                    ForEach(store.filtered(query: "", category: category, sort: sort)) { app in
                        NavigationLink { AppDetailView(app: app) } label: { AppRow(app: app) }
                    }
                }
            }
            .listStyle(.plain)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .navigationTitle(L10n.t("brand"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button {
                        Task { await store.refresh() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .disabled(store.loading)
                    .accessibilityLabel(L10n.t("refresh"))
                }
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 6) {
                        if let image = ThemeImage.image(named: "icon-Main") {
                            Image(uiImage: image)
                                .resizable()
                                .frame(width: 24, height: 24)
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        }
                        Text(L10n.t("brand")).font(.headline)
                        if !store.apps.isEmpty {
                            Text("\(store.apps.count)")
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(accent.opacity(0.12), in: Capsule())
                                .foregroundStyle(accent)
                        }
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker(L10n.t("sort_new"), selection: $sort) {
                            Text(L10n.t("sort_new")).tag("new")
                            Text(L10n.t("sort_downloads")).tag("downloads")
                            Text(L10n.t("sort_name")).tag("name")
                        }
                    } label: {
                        Image(systemName: "arrow.up.arrow.down")
                    }
                }
            }
            .refreshable { await store.refresh() }
            .navigationDestination(isPresented: $showCIDetail) {
                if let first = store.apps.first {
                    AppDetailView(app: first)
                }
            }
            .onChange(of: store.apps.count) { _, count in
                if count > 0,
                   UserDefaults.standard.string(forKey: "ci_screen") == "detail-downloaded" {
                    showCIDetail = true
                }
            }
            .task {
                if UserDefaults.standard.string(forKey: "ci_screen") == "detail-downloaded" {
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    if !store.apps.isEmpty { showCIDetail = true }
                }
            }
            .overlay {
                if store.apps.isEmpty {
                    if store.loading {
                        ProgressView(L10n.t("loading"))
                    } else if let e = store.errorText {
                        ContentUnavailableView {
                            Label(e, systemImage: "wifi.slash")
                        } actions: {
                            Button(L10n.t("retry")) {
                                Task { await store.refresh() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(accent)
                        }
                    }
                }
                }
            }
        }
    }

    private var categoryChips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                chip(L10n.t("all"), value: "")
                ForEach(store.categories) { c in
                    chip("\(L10n.category(c.name)) \(c.count)", value: c.name)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        }
        .background(.bar)
    }

    private func chip(_ title: String, value: String) -> some View {
        Button(title) { category = value }
            .font(.subheadline.weight(category == value ? .semibold : .regular))
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(category == value ? accent : Color.secondary.opacity(0.15), in: Capsule())
            .foregroundStyle(category == value ? .white : .primary)
    }
}

struct SourcesView: View {
    @EnvironmentObject var store: Store
    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(store.core.sources()) { s in
                        CopySourceRow(source: s)
                    }
                } footer: {
                    Text(L10n.t("source_credit"))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle(L10n.t("tab_sources"))
            .navigationBarTitleDisplayMode(.inline)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .refreshable { await store.refresh() }
        }
    }
}

struct SearchView: View {
    @EnvironmentObject var store: Store
    @State private var query = ""
    var body: some View {
        NavigationStack {
            List(store.filtered(query: query, category: "", sort: "new")) { app in
                NavigationLink { AppDetailView(app: app) } label: { AppRow(app: app) }
            }
            .listStyle(.plain)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .navigationTitle(L10n.t("tab_search"))
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, prompt: L10n.t("search_hint"))
        }
    }
}

struct NewsView: View {
    @EnvironmentObject var store: Store
    var body: some View {
        NavigationStack {
            List(store.news) { item in
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(item.tag)
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(accent.opacity(0.12), in: Capsule())
                            .foregroundStyle(accent)
                        Spacer()
                        Text(item.date).font(.caption).foregroundStyle(.secondary)
                    }
                    Text(item.title).font(.headline)
                    ForEach(item.points, id: \.self) { p in
                        Text("• \(p)").font(.subheadline).foregroundStyle(.secondary)
                    }
                    if let url = URL(string: item.url) {
                        Link("\(item.link) · \(item.source)", destination: url)
                            .font(.caption)
                    }
                }
                .padding(.vertical, 2)
            }
            .listStyle(.plain)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .navigationTitle(L10n.t("tab_news"))
            .navigationBarTitleDisplayMode(.inline)
            .refreshable { await store.refresh() }
            .overlay {
                if store.news.isEmpty {
                    if store.loading {
                        ProgressView(L10n.t("loading"))
                    } else {
                        ContentUnavailableView {
                            Label(store.errorText ?? L10n.t("empty"),
                                  systemImage: "wifi.slash")
                        } actions: {
                            Button(L10n.t("retry")) {
                                Task { await store.refresh() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(accent)
                        }
                    }
                }
            }
        }
    }
}

struct MeView: View {
    @EnvironmentObject var store: Store
    // CI 截图开关 ci_screen=tickets 时自动打开工单页（见 ContentView 注释）
    @State private var showTickets =
        UserDefaults.standard.string(forKey: "ci_screen") == "tickets"
    // CI 截图开关 ci_screen=downloads 时自动打开下载历史页
    @State private var showDownloads =
        UserDefaults.standard.string(forKey: "ci_screen") == "downloads"
    @State private var confirmClearCache = false

    /// 小胶囊选项（外观/语言统一小规格，不用大分段控件）
    private func capsule(_ title: String, selected: Bool,
                         action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.caption.weight(selected ? .semibold : .regular))
                .padding(.horizontal, 10).padding(.vertical, 5)
                .background(selected ? accent : Color.secondary.opacity(0.15), in: Capsule())
                .foregroundStyle(selected ? .white : .primary)
        }
        .buttonStyle(.plain)
    }

    private let tools: [(String, String)] = [
        ("TrollStore", "https://github.com/opa334/TrollStore"),
        ("AltStore", "https://altstore.io"),
        ("SideStore", "https://sidestore.io"),
        ("SideInstaller", "https://sideinstaller.net"),
        ("LiveContainer", "https://github.com/khanhduytran0/LiveContainer"),
    ]

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
            List {
                Section {
                    Button {
                        showTickets = true
                    } label: {
                        HStack(spacing: 12) {
                            // 工单入口图标：正圆低饱和深棕墨色底 + 白色描边聊天气泡（客服入口风，低调不抢眼）
                            ZStack {
                                Circle().fill(Color(red: 0.35, green: 0.27, blue: 0.21))
                                Image(systemName: "bubble.left")
                                    .font(.system(size: 17, weight: .semibold))
                                    .foregroundStyle(.white)
                            }
                            .frame(width: 34, height: 34)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(L10n.t("tickets"))
                                    .font(.body.weight(.semibold))
                                    .foregroundStyle(.primary)
                                Text(L10n.t("tickets_sub"))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: "chevron.right")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 2)
                    }
                    .buttonStyle(.plain)
                }
                Section(L10n.t("storage")) {
                    NavigationLink {
                        DownloadsView()
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "arrow.down.circle.fill")
                                .font(.system(size: 20))
                                .foregroundStyle(accent)
                                .frame(width: 34)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(L10n.t("history"))
                                    .foregroundStyle(.primary)
                                Text("\(store.downloads.count) · \(formatSize(store.downloadsTotalBytes))")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        .padding(.vertical, 2)
                    }
                    Button {
                        confirmClearCache = true
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "trash.circle.fill")
                                .font(.system(size: 20))
                                .foregroundStyle(.red.opacity(0.85))
                                .frame(width: 34)
                            Text(L10n.t("clear_cache")).foregroundStyle(.primary)
                            Spacer()
                            Text(formatSize(store.cacheBytes))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 2)
                    }
                    .buttonStyle(.plain)
                }
                Section {
                    HStack(spacing: 8) {
                        Text(L10n.t("theme_mode")).font(.subheadline)
                        Spacer()
                        ForEach(ThemeMode.allCases, id: \.rawValue) { mode in
                            capsule(mode.label, selected: store.modeRaw == mode.rawValue) {
                                store.modeRaw = mode.rawValue
                            }
                        }
                    }
                    .padding(.vertical, 1)
                    HStack(spacing: 8) {
                        Text(L10n.t("language")).font(.subheadline)
                        Spacer()
                        ForEach(Lang.allCases, id: \.rawValue) { lang in
                            capsule(lang.label, selected: store.langRaw == lang.rawValue) {
                                store.langRaw = lang.rawValue
                            }
                        }
                    }
                    .padding(.vertical, 1)
                }
                Section(L10n.t("data_sources")) {
                    Text(L10n.t("data_sources_intro"))
                        .font(.subheadline).foregroundStyle(.secondary)
                        .id("data-sources")
                    ForEach([("iOS_TrollStore", "https://t.me/iOS_TrollStore"),
                             ("ae86_ios", "https://t.me/ae86_ios"),
                             ("huamidev", "https://t.me/huamidev")], id: \.0) { channel in
                        if let url = URL(string: channel.1) {
                            Link(destination: url) {
                                HStack(spacing: 10) {
                                    Image(systemName: "paperplane.fill")
                                        .foregroundStyle(accent)
                                    Text("@\(channel.0)").foregroundStyle(.primary)
                                    Spacer()
                                    Image(systemName: "arrow.up.right")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                    if let url = URL(string: "https://ipa.vrrc.ccwu.cc") {
                        Link(destination: url) {
                            HStack(spacing: 10) {
                                Image(systemName: "globe")
                                    .foregroundStyle(accent)
                                Text(L10n.t("source_website")).foregroundStyle(.primary)
                                Spacer()
                                Text("ipa.vrrc.ccwu.cc")
                                    .font(.caption).foregroundStyle(.secondary)
                                Image(systemName: "arrow.up.right")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    Text(L10n.t("disclaimer"))
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section(L10n.t("tools")) {
                    ForEach(tools, id: \.0) { tool in
                        if let url = URL(string: tool.1) {
                            Link(destination: url) {
                                HStack {
                                    Text(tool.0).foregroundStyle(.primary)
                                    Spacer()
                                    Image(systemName: "arrow.up.right")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }
                Section(L10n.t("about")) {
                    Button {
                        Task { await store.checkForUpdate(manual: true) }
                    } label: {
                        HStack {
                            Text(L10n.t("check_update")).foregroundStyle(.primary)
                            Spacer()
                            if store.checkingUpdate {
                                ProgressView()
                            }
                            Text("v\(Store.currentVersion) (\(Store.currentBuild))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .disabled(store.checkingUpdate)
                    Text(L10n.t("about_text")).font(.subheadline).foregroundStyle(.secondary)
                    if let s = store.stats {
                        Text("\(s.apps) \(L10n.t("apps_count")) · ↓ \(s.downloads)")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Text("\(L10n.t("brand")) \(Store.currentVersion)")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .listStyle(.insetGrouped)
            .listSectionSpacing(10)
            .environment(\.defaultMinListRowHeight, 30)
            .navigationTitle(L10n.t("tab_me"))
            .navigationBarTitleDisplayMode(.inline)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .navigationDestination(isPresented: $showTickets) { TicketsView() }
            .navigationDestination(isPresented: $showDownloads) { DownloadsView() }
            .confirmationDialog(L10n.t("clear_cache"), isPresented: $confirmClearCache,
                                titleVisibility: .visible) {
                Button(L10n.t("clear_cache"), role: .destructive) { store.clearCache() }
                Button(L10n.t("cancel"), role: .cancel) {}
            } message: {
                Text(L10n.t("clear_cache_confirm"))
            }
            .onAppear {
                store.refreshCacheBytes()
                // CI 截图开关 ci_screen=about 时滚到「数据来源」区块验收署名
                if UserDefaults.standard.string(forKey: "ci_screen") == "about" {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
                        withAnimation { proxy.scrollTo("data-sources", anchor: .top) }
                    }
                }
            }
            .alert(store.manualCheckMessage ?? "",
                   isPresented: Binding(get: { store.manualCheckMessage != nil },
                                         set: { if !$0 { store.manualCheckMessage = nil } })) {
                Button("OK", role: .cancel) {}
            }
            .refreshable { await store.refresh() }
            }
        }
    }
}

/// 下载历史页：每条可左滑/编辑模式/长按删除（本地 IPA 文件 + 记录一并删），
/// 顶部显示总占用，底部一键清空全部下载文件。
struct DownloadsView: View {
    @EnvironmentObject var store: Store
    @State private var confirmClearAll = false
    @State private var shareURL: URL?
    // CI 截图用 mock 记录（ci_screen=downloads 且无真实记录时展示删除入口/大小，
    // 只存在内存里，不写核心数据，正常用户不会有这个 default）
    @State private var mockRecords: [DownloadRecord] = []

    private var isMock: Bool { !mockRecords.isEmpty }
    private var records: [DownloadRecord] { isMock ? mockRecords : store.downloads }
    private var totalBytes: Int64 {
        isMock ? mockRecords.reduce(0) { $0 + $1.size } : store.downloadsTotalBytes
    }

    var body: some View {
        List {
            if records.isEmpty {
                ContentUnavailableView {
                    Label(L10n.t("downloads_empty"), systemImage: "arrow.down.circle")
                } description: {
                    Text(L10n.t("downloads_empty_sub"))
                }
                .listRowSeparator(.hidden)
            } else {
                Section {
                    ForEach(records) { r in
                        row(r)
                    }
                    .onDelete { offsets in
                        for i in offsets { delete(records[i]) }
                    }
                } header: {
                    Text("\(L10n.t("downloads_total")) \(formatSize(totalBytes))")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(Color.primary.opacity(0.7))
                } footer: {
                    Text(L10n.t("swipe_delete_hint"))
                        .font(.caption).foregroundStyle(Color.primary.opacity(0.7))
                }
                Section {
                    Button(role: .destructive) {
                        confirmClearAll = true
                    } label: {
                        HStack {
                            Image(systemName: "trash")
                            Text(L10n.t("clear_all_downloads"))
                            Spacer()
                            Text(formatSize(totalBytes))
                                .font(.caption).foregroundStyle(Color.primary.opacity(0.7))
                        }
                    }
                }
            }
        }
        .listSectionSpacing(.compact)
        .navigationTitle(L10n.t("history"))
        .navigationBarTitleDisplayMode(.inline)
        .listRowSeparatorTint(Color.primary.opacity(0.28))
        .toolbar {
            if !records.isEmpty { EditButton() }
        }
        .confirmationDialog(L10n.t("clear_all_downloads"), isPresented: $confirmClearAll,
                            titleVisibility: .visible) {
            Button(L10n.t("clear_all_downloads"), role: .destructive) { clearAll() }
            Button(L10n.t("cancel"), role: .cancel) {}
        } message: {
            Text(L10n.t("clear_all_confirm"))
        }
        .sheet(item: $shareURL) { url in ShareSheet(url: url) }
        .onDisappear { store.fabHiddenCount -= 1 }
        .onAppear {
            store.fabHiddenCount += 1
            if store.downloads.isEmpty,
               UserDefaults.standard.string(forKey: "ci_screen") == "downloads" {
                let now = Int64(Date().timeIntervalSince1970)
                mockRecords = [
                    DownloadRecord(appId: 1, name: "TrollStore", version: "2.1",
                                   filename: "TrollStore_2.1.ipa",
                                   size: 18 * 1_048_576, ts: now - 3600),
                    DownloadRecord(appId: 2, name: "AltStore", version: "2.0",
                                   filename: "AltStore_2.0.ipa",
                                   size: 42 * 1_048_576 + 524_288, ts: now - 86400),
                ]
            }
        }
    }

    private func row(_ r: DownloadRecord) -> some View {
        let exists = isMock || store.downloadFileExists(r)
        return HStack(spacing: 12) {
            Image(systemName: "doc.zipper")
                .font(.system(size: 22))
                .foregroundStyle(exists ? accent : .secondary)
                .frame(width: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(r.name) v\(r.version)")
                    .font(.subheadline.weight(.semibold)).lineLimit(1)
                Text(r.filename)
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                HStack(spacing: 6) {
                    Text("\(formatSize(r.size)) · \(formatDateTime(r.ts))")
                        .font(.caption).foregroundStyle(.secondary)
                    if !exists {
                        Text(L10n.t("file_missing"))
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(Color.red.opacity(0.12), in: Capsule())
                            .foregroundStyle(.red)
                    }
                }
            }
            Spacer()
        }
        .padding(.vertical, 2)
        .swipeActions(edge: .trailing) {
            Button(role: .destructive) { delete(r) } label: {
                Label(L10n.t("delete"), systemImage: "trash")
            }
        }
        .contextMenu {
            if exists, !isMock, let url = store.downloadFileURL(r.filename) {
                Button {
                    shareURL = url
                } label: {
                    Label(L10n.t("share"), systemImage: "square.and.arrow.up")
                }
            }
            Button(role: .destructive) { delete(r) } label: {
                Label(L10n.t("delete"), systemImage: "trash")
            }
        }
    }

    private func delete(_ r: DownloadRecord) {
        if isMock {
            mockRecords.removeAll { $0.id == r.id }
        } else {
            store.deleteDownload(r)
        }
    }

    private func clearAll() {
        if isMock {
            mockRecords = []
        } else {
            store.clearAllDownloads()
        }
    }
}

extension URL: @retroactive Identifiable {
    public var id: String { absoluteString }
}
