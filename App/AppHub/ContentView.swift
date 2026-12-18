import SwiftUI
import UIKit

struct ContentView: View {
    @EnvironmentObject var store: Store
    @Environment(\.colorScheme) private var systemScheme
    var body: some View {
        ZStack {
            ThemeBackground()
            TabView {
            HomeView()
                .tabItem { Label(L10n.t("tab_home"), systemImage: "square.grid.2x2.fill") }
            SourcesView()
                .tabItem { Label(L10n.t("tab_sources"), systemImage: "link.circle.fill") }
            SearchView()
                .tabItem { Label(L10n.t("tab_search"), systemImage: "magnifyingglass") }
            NewsView()
                .tabItem { Label(L10n.t("tab_news"), systemImage: "newspaper.fill") }
            MeView()
                .tabItem { Label(L10n.t("tab_me"), systemImage: "person.crop.circle.fill") }
                .badge(store.updates.count)
            }
            .tint(accent)
        }
        .preferredColorScheme(store.mode == .follow ? nil
                              : (store.mode == .dark ? .dark : .light))
        .task { await store.refresh() }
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
            .scrollContentBackground(.hidden)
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
            List(store.core.sources()) { s in
                CopySourceRow(source: s)
            }
            .scrollContentBackground(.hidden)
            .navigationTitle(L10n.t("tab_sources"))
            .navigationBarTitleDisplayMode(.inline)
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
            .scrollContentBackground(.hidden)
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
                .padding(.vertical, 4)
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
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
            List {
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
                Section(L10n.t("theme")) {
                    Picker(L10n.t("theme"), selection: $store.sceneRaw) {
                        ForEach(ThemeScene.allCases, id: \.rawValue) { scene in
                            Text(scene.label).tag(scene.rawValue)
                        }
                    }
                    .pickerStyle(.segmented)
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
                    Text(L10n.t("about_text")).font(.subheadline).foregroundStyle(.secondary)
                    if let s = store.stats {
                        Text("\(s.apps) \(L10n.t("apps_count")) · ↓ \(s.downloads)")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Text("\(L10n.t("brand")) 2.0.2").font(.caption).foregroundStyle(.secondary)
                }
            }
            .scrollContentBackground(.hidden)
            .navigationTitle(L10n.t("tab_me"))
            .navigationBarTitleDisplayMode(.inline)
            .onAppear { currentIcon = UIApplication.shared.alternateIconName }
            .alert(L10n.t("icon_switch_failed"), isPresented: $iconError) {
                Button("OK", role: .cancel) {}
            }
            .refreshable { await store.refresh() }
        }
    }
}
