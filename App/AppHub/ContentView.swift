import SwiftUI
import WebKit

/// 应用源 AppHub native shell (iOS 26+).
/// The content is the live website; the shell adds native navigation,
/// pull-to-refresh, IPA download handling and a Liquid Glass tab bar.
struct ContentView: View {
    @StateObject private var model = WebModel()
    @State private var tab: Tab = .home

    enum Tab: String, CaseIterable {
        case home, sources, search, tools
        var title: String {
            switch self {
            case .home: return "合集"
            case .sources: return "分类源"
            case .search: return "搜索"
            case .tools: return "工具"
            }
        }
        var icon: String {
            switch self {
            case .home: return "house.fill"
            case .sources: return "folder.fill"
            case .search: return "magnifyingglass"
            case .tools: return "wrench.and.screwdriver.fill"
            }
        }
        var url: URL {
            switch self {
            case .home: return URL(string: "https://ipa.vrrc.ccwu.cc/")!
            case .sources: return URL(string: "https://ipa.vrrc.ccwu.cc/sources")!
            case .search: return URL(string: "https://ipa.vrrc.ccwu.cc/#live-search")!
            case .tools: return URL(string: "https://ipa.vrrc.ccwu.cc/#sideload-tools")!
            }
        }
    }

    var body: some View {
        ZStack(alignment: .bottom) {
            WebView(model: model)
                .ignoresSafeArea(edges: .bottom)

            if model.isLoading {
                VStack {
                    ProgressView()
                        .controlSize(.large)
                        .tint(Color(red: 0.71, green: 0.22, blue: 0.16))
                    Spacer()
                }
                .padding(.top, 90)
            }

            tabBar
                .padding(.horizontal, 18)
                .padding(.bottom, 10)
        }
        .background(Color(red: 0.953, green: 0.929, blue: 0.886))
        .sheet(item: $model.shareItem) { item in
            ShareSheet(items: [item.url])
        }
    }

    private var tabBar: some View {
        HStack(spacing: 6) {
            ForEach(Tab.allCases, id: \.self) { item in
                Button {
                    tab = item
                    model.load(item.url)
                } label: {
                    VStack(spacing: 2) {
                        Image(systemName: item.icon)
                            .font(.system(size: 19, weight: .semibold))
                        Text(item.title)
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .foregroundStyle(tab == item ? Color.white : Color.primary.opacity(0.72))
                    .background {
                        if tab == item {
                            Capsule()
                                .fill(Color(red: 0.71, green: 0.22, blue: 0.16))
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(6)
        .glassEffect(.regular, in: Capsule())
    }
}

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController {
        let vc = UIActivityViewController(activityItems: items,
                                          applicationActivities: nil)
        // iPad presents as a popover and crashes without an anchor.
        if let pop = vc.popoverPresentationController,
           let window = UIApplication.shared.connectedScenes
               .compactMap({ $0 as? UIWindowScene }).first?.keyWindow {
            pop.sourceView = window
            pop.sourceRect = CGRect(x: window.bounds.midX,
                                    y: window.bounds.midY,
                                    width: 0, height: 0)
            pop.permittedArrowDirections = []
        }
        return vc
    }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}
