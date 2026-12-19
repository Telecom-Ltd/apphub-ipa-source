import SwiftUI
import UIKit

let accent = Color(red: 0.71, green: 0.22, blue: 0.16) // 朱砂 #b5382a

struct AppIconView: View {
    let url: String
    var size: CGFloat = 48
    var body: some View {
        AsyncImage(url: URL(string: url)) { phase in
            switch phase {
            case .success(let image):
                image.resizable().scaledToFill()
            default:
                ZStack {
                    accent.opacity(0.12)
                    Image(systemName: "app.fill").foregroundStyle(accent.opacity(0.5))
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: size * 0.22, style: .continuous))
    }
}

struct AppRow: View {
    @EnvironmentObject var store: Store
    let app: AppItem
    var body: some View {
        HStack(spacing: 10) {
            AppIconView(url: app.iconUrl)
            VStack(alignment: .leading, spacing: 2) {
                Text(app.name).font(.body.weight(.semibold)).lineLimit(2)
                Text("v\(app.version) · iOS \(app.minOs)+ · \(formatSize(app.size))")
                    .font(.caption).foregroundStyle(.secondary)
                HStack(spacing: 6) {
                    Text(L10n.category(app.category))
                        .font(.caption2.weight(.medium))
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(accent.opacity(0.12), in: Capsule())
                        .foregroundStyle(accent)
                    if store.localDownload(for: app) != nil {
                        Label(L10n.t("downloaded"), systemImage: "checkmark.circle.fill")
                            .font(.caption2.weight(.medium)).foregroundStyle(.green)
                    } else if app.cached {
                        Text(L10n.t("cached")).font(.caption2).foregroundStyle(.green)
                    }
                    Text("↓ \(app.downloads)").font(.caption2).foregroundStyle(.secondary)
                }
            }
            Spacer()
        }
        .padding(.vertical, 1)
    }
}

final class ProgressBox: DownloadProgress, ObservableObject {
    @Published var fraction: Double = 0
    func onProgress(downloaded: UInt64, total: UInt64) {
        let f = total > 0 ? Double(downloaded) / Double(total) : 0
        DispatchQueue.main.async { self.fraction = f }
    }
}

struct ShareSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [url], applicationActivities: nil)
    }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}

struct AppDetailView: View {
    @EnvironmentObject var store: Store
    let app: AppItem
    @StateObject private var progress = ProgressBox()
    @State private var downloading = false
    @State private var downloadedURL: URL?
    @State private var shareURL: URL?
    @State private var copied = false
    @State private var errorText: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 14) {
                    AppIconView(url: app.iconUrl, size: 84)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(app.name).font(.title3.weight(.bold))
                        Text(app.bundleId).font(.caption).foregroundStyle(.secondary)
                        Text("v\(app.version) (\(app.build)) · iOS \(app.minOs)+")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                }

                // 主按钮状态：本地已有该版本文件=已下载（点开分享，旁给重新下载小入口）；
                // 本地旧版=更新到新版；无文件=下载 IPA。下方不再另设下载完成条。
                HStack(spacing: 10) {
                    if downloading {
                        Button {} label: {
                            Label("\(L10n.t("downloading")) \(Int(progress.fraction * 100))%",
                                  systemImage: "arrow.down.circle.fill")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(accent)
                        .disabled(true)
                    } else if let url = currentVersionFileURL {
                        Button {
                            shareURL = url
                        } label: {
                            Label("\(L10n.t("downloaded")) · \(L10n.t("share"))",
                                  systemImage: "checkmark.circle.fill")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .tint(.green)
                        Button {
                            Task { await download() }
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                        .buttonStyle(.bordered)
                        .accessibilityLabel(L10n.t("redownload"))
                    } else {
                        Button {
                            Task { await download() }
                        } label: {
                            Label(hasOlderLocalVersion
                                  ? "\(L10n.t("update_to")) v\(app.version)"
                                  : L10n.t("download_ipa"),
                                  systemImage: "arrow.down.circle.fill")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(accent)
                    }
                }
                if downloading {
                    ProgressView(value: progress.fraction).tint(accent)
                }
                if let errorText {
                    Text(errorText).font(.caption).foregroundStyle(.red)
                }

                Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 8) {
                    infoRow(L10n.t("version"), "v\(app.version) (\(app.build))")
                    infoRow(L10n.t("size"), formatSize(app.size))
                    infoRow(L10n.t("min_os"), "iOS \(app.minOs)+")
                    infoRow(L10n.t("category"), L10n.category(app.category))
                    infoRow(L10n.t("downloads"), "\(app.downloads)")
                    infoRow(L10n.t("updated"), formatDate(app.updatedAt))
                }
                .font(.subheadline)

                if !app.description.isEmpty {
                    Text(app.description)
                        .font(.subheadline)
                        .textSelection(.enabled)
                }

                Button {
                    UIPasteboard.general.string = app.categorySourceUrl
                    copied = true
                } label: {
                    Label(copied ? L10n.t("copied") : L10n.t("copy_source"),
                          systemImage: copied ? "checkmark" : "doc.on.doc")
                }
                .buttonStyle(.bordered)

                Text(L10n.t("source_credit"))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding()
        }
        .navigationTitle(app.name)
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $shareURL) { url in ShareSheet(url: url) }
        .onAppear { store.fabHiddenCount += 1 }
        .onDisappear { store.fabHiddenCount -= 1 }
    }

    /// 本地该版本 IPA 文件（记录存在且文件实际在）；CI 截图 mock 已下载态。
    private var currentVersionFileURL: URL? {
        if UserDefaults.standard.string(forKey: "ci_screen") == "detail-downloaded" {
            return Store.documentsDir.appendingPathComponent(app.filename)
        }
        if let downloadedURL { return downloadedURL }
        guard let record = store.localDownload(for: app),
              record.version == app.version else { return nil }
        return store.downloadFileURL(record.filename)
    }

    private var hasOlderLocalVersion: Bool {
        guard let record = store.localDownload(for: app) else { return false }
        return record.version != app.version
    }

    private func infoRow(_ k: String, _ v: String) -> some View {
        GridRow {
            Text(k).foregroundStyle(.secondary)
            Text(v)
        }
    }

    private func download() async {
        downloading = true
        errorText = nil
        progress.fraction = 0
        let core = store.core
        let dest = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        do {
            let path = try await Task.detached(priority: .userInitiated) {
                try core.downloadIpa(app: app, destDir: dest.path, progress: progress)
            }.value
            downloadedURL = URL(fileURLWithPath: path)
            store.downloads = store.core.downloadHistory()
        } catch {
            errorText = L10n.t("download_failed")
        }
        downloading = false
    }
}

struct CopySourceRow: View {
    let source: SourceInfo
    @State private var copied = false
    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(L10n.category(source.name)).font(.body.weight(.semibold))
                Text("\(source.count) \(L10n.t("apps_count"))")
                    .font(.caption).foregroundStyle(.secondary)
                Text(source.url).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            Button {
                UIPasteboard.general.string = source.url
                copied = true
            } label: {
                Label(copied ? L10n.t("copied") : L10n.t("copy_source"),
                      systemImage: copied ? "checkmark" : "doc.on.doc")
                    .font(.caption)
            }
            .buttonStyle(.bordered)
            .tint(accent)
        }
        .padding(.vertical, 1)
    }
}
