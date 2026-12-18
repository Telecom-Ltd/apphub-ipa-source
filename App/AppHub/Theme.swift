import SwiftUI
import UIKit

/// 外观：默认跟随系统黑白，可手动锁定浅色/深色。无主题背景图。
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

/// 图标预览图（base64 存仓库，运行时解码）
enum ThemeImage {
    private static var cache: [String: UIImage] = [:]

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
