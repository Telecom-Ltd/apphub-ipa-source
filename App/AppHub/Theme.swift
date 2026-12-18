import SwiftUI
import UIKit

/// 岁寒三友主题：竹 / 梅 / 松 × 浅色 / 深色（与站点同图），可跟随系统深浅。
enum ThemeScene: String, CaseIterable {
    case bamboo, plum, pine
    var label: String {
        switch self {
        case .bamboo: return L10n.lang == .en ? "Bamboo" : "竹"
        case .plum: return L10n.lang == .en ? "Plum" : "梅"
        case .pine: return L10n.lang == .en ? "Pine" : "松"
        }
    }
}

enum ThemeMode: String, CaseIterable {
    case follow, light, dark
    var label: String {
        switch (self, L10n.lang) {
        case (.follow, .en): return "System"
        case (.light, .en): return "Light"
        case (.dark, .en): return "Dark"
        case (.follow, .hant): return "跟隨系統"
        case (.light, .hant): return "淺色"
        case (.dark, .hant): return "深色"
        case (.follow, .zh): return "跟随系统"
        case (.light, .zh): return "浅色"
        case (.dark, .zh): return "深色"
        }
    }
}

enum ThemeImage {
    private static var cache: [String: UIImage] = [:]

    static func image(scene: ThemeScene, dark: Bool) -> UIImage? {
        image(named: "bg-\(scene.rawValue)-\(dark ? "dark" : "light")")
    }

    static func image(named name: String) -> UIImage? {
        if let hit = cache[name] { return hit }
        guard let url = Bundle.main.url(forResource: name, withExtension: "txt"),
              let text = try? String(contentsOf: url, encoding: .utf8),
              let data = Data(base64Encoded: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              let image = UIImage(data: data) else { return nil }
        cache[name] = image
        return image
    }
}

struct ThemeBackground: View {
    @EnvironmentObject var store: Store
    @Environment(\.colorScheme) private var systemScheme

    var body: some View {
        let dark = store.isDark(system: systemScheme)
        // 背景图是横图，scaledToFill 在竖屏下报告宽度远超屏幕，
        // 必须用 GeometryReader 钉死尺寸并裁剪，否则会撑宽整个 ZStack，
        // 把 TabView 内容推到屏幕外（2.0.0 真机全黑只剩中间标签即此因）。
        GeometryReader { geo in
            ZStack {
                (dark ? Color.black : Color(red: 0.95, green: 0.93, blue: 0.89))
                if let image = ThemeImage.image(scene: store.scene, dark: dark) {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .frame(width: geo.size.width, height: geo.size.height)
                        .clipped()
                }
                // 遮罩保证小字清晰可读
                (dark ? Color.black.opacity(0.38) : Color.white.opacity(0.52))
            }
            .frame(width: geo.size.width, height: geo.size.height)
            .clipped()
        }
        .ignoresSafeArea()
    }
}
