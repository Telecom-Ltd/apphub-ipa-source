import SwiftUI

@main
struct AppHubApp: App {
    @StateObject private var store = Store()

    init() {
        // 图标走 URLCache 磁盘缓存，离线也能显示
        URLCache.shared = URLCache(memoryCapacity: 32 * 1024 * 1024,
                                   diskCapacity: 128 * 1024 * 1024)
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(store)
        }
    }
}
