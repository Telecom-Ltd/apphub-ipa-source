import SwiftUI
import UIKit

struct ContentView: View {
    @EnvironmentObject var store: Store
    @Environment(\.colorScheme) private var systemScheme
    // CI 截图开关（sim-screenshot.sh 预置 UserDefaults ci_screen=tickets）：
    // 启动直接切到「我的」页并打开工单页验收界面，正常用户不会有这个 default。
    @State private var tab = ["tickets", "me", "about"].contains(UserDefaults.standard.string(forKey: "ci_screen") ?? "") ? 4 : 0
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
                .badge(store.updates.count)
                .tag(4)
            }
            .tint(accent)
            .environment(\.defaultMinListRowHeight, 40)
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
            if ci != "tickets" && ci != "update" && ci != "about" && ci != "me" {
                await store.checkForUpdate(manual: false)
            }
        }
    }
}

struct HomeView: View {
    @EnvironmentObject var store: Store
    @State private var category = ""
    @State private var sort = "new"

    var body: some View {
        NavigationStack {
            // 分类条放 VStack 顶部，不要用 safeAreaInset 挂在 List 上：
            // 那样大标题区会空占一大片高度且标题不渲染（2.0.1 模拟器截图顶栏留白即此因），
            // 五个标签统一 inline 标题保持顶栏紧凑。
            VStack(spacing: 0) {
                categoryChips
                List {
                if !store.updates.isEmpty {
                    Section(L10n.t("updates_available")) {
                        ForEach(store.updates) { u in
                            if let app = store.appById(u.appId) {
                                NavigationLink {
                                    AppDetailView(app: app)
                                } label: {
                                    HStack {
                                        Image(systemName: "arrow.up.circle.fill")
                                            .foregroundStyle(accent)
                                        Text("\(u.name) v\(u.oldVersion) → v\(u.newVersion)")
                                    }
                                }
                            }
                        }
                    }
                }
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
    @State private var currentIcon: String?
    @State private var iconError = false
    // CI 截图开关 ci_screen=tickets 时自动打开工单页（见 ContentView 注释）
    @State private var showTickets =
        UserDefaults.standard.string(forKey: "ci_screen") == "tickets"

    private func iconRow(name: String?, preview: String, title: String) -> some View {
        Button {
            guard UIApplication.shared.supportsAlternateIcons else {
                iconError = true
                return
            }
            UIApplication.shared.setAlternateIconName(name) { error in
                DispatchQueue.main.async {
                    if error == nil {
                        currentIcon = name
                    } else {
                        iconError = true
                    }
                }
            }
        } label: {
            HStack(spacing: 12) {
                if let image = ThemeImage.image(named: preview) {
                    Image(uiImage: image)
                        .resizable()
                        .frame(width: 44, height: 44)
                        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                Text(title).foregroundStyle(.primary)
                Spacer()
                if currentIcon == name {
                    Image(systemName: "checkmark").foregroundStyle(accent)
                }
            }
        }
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
                            .frame(width: 38, height: 38)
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
                Section(L10n.t("favorites")) {
                    if store.favorites.isEmpty {
                        Text(L10n.t("empty")).foregroundStyle(.secondary)
                    }
                    ForEach(store.favorites) { fav in
                        if let app = store.apps.first(where: { $0.bundleId == fav.bundleId }) {
                            NavigationLink { AppDetailView(app: app) } label: { AppRow(app: app) }
                        } else {
                            HStack(spacing: 12) {
                                AppIconView(url: fav.iconUrl)
                                VStack(alignment: .leading) {
                                    Text(fav.name).font(.body.weight(.semibold))
                                    Text("v\(fav.version)").font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }
                Section(L10n.t("recent")) {
                    let recent = store.core.recentApps()
                    if recent.isEmpty {
                        Text(L10n.t("empty")).foregroundStyle(.secondary)
                    }
                    ForEach(recent) { app in
                        NavigationLink { AppDetailView(app: app) } label: { AppRow(app: app) }
                    }
                }
                Section(L10n.t("history")) {
                    let history = store.core.downloadHistory()
                    if history.isEmpty {
                        Text(L10n.t("empty")).foregroundStyle(.secondary)
                    }
                    ForEach(history) { r in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(r.name) v\(r.version)").font(.subheadline.weight(.medium))
                            Text("\(formatSize(r.size)) · \(formatDate(r.ts))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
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
                Section(L10n.t("theme_mode")) {
                    Picker(L10n.t("theme_mode"), selection: $store.modeRaw) {
                        ForEach(ThemeMode.allCases, id: \.rawValue) { mode in
                            Text(mode.label).tag(mode.rawValue)
                        }
                    }
                    .pickerStyle(.segmented)
                }
                Section(L10n.t("app_icon")) {
                    iconRow(name: nil, preview: "icon-Main", title: L10n.t("icon_main"))
                    iconRow(name: "AppIcon-CatSeal", preview: "icon-CatSeal", title: L10n.t("icon_catseal"))
                    iconRow(name: "AppIcon-OrangeCat", preview: "icon-OrangeCat", title: L10n.t("icon_orangecat"))
                    iconRow(name: "AppIcon-Paw", preview: "icon-Paw", title: L10n.t("icon_paw"))
                }
                Section(L10n.t("language")) {
                    Picker(L10n.t("language"), selection: $store.langRaw) {
                        ForEach(Lang.allCases, id: \.rawValue) { lang in
                            Text(lang.label).tag(lang.rawValue)
                        }
                    }
                    .pickerStyle(.segmented)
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
            }
            .navigationTitle(L10n.t("tab_me"))
            .navigationBarTitleDisplayMode(.inline)
            .listRowSeparatorTint(Color.primary.opacity(0.28))
            .navigationDestination(isPresented: $showTickets) { TicketsView() }
            .onAppear {
                currentIcon = UIApplication.shared.alternateIconName
                // CI 截图开关 ci_screen=about 时滚到「数据来源」区块验收署名
                if UserDefaults.standard.string(forKey: "ci_screen") == "about" {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
                        withAnimation { proxy.scrollTo("data-sources", anchor: .top) }
                    }
                }
            }
            .alert(L10n.t("icon_switch_failed"), isPresented: $iconError) {
                Button("OK", role: .cancel) {}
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
