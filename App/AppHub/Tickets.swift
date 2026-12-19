import SwiftUI
import UIKit

// MARK: - 工单（2.1.0 新增）：列表 / 新建 / 详情回复
// 接口与网站共用：POST /api/tickets、GET /api/tickets/<code>、POST .../reply，
// 本机保存的工单号在 Rust 核心 UserState 里持久化。

func ticketTypeLabel(_ type: String) -> String {
    switch type {
    case "app": return L10n.t("ticket_type_app")
    case "download": return L10n.t("ticket_type_download")
    case "feature": return L10n.t("ticket_type_feature")
    case "other": return L10n.t("ticket_type_other")
    default: return type.isEmpty ? L10n.t("ticket_type_other") : type
    }
}

func ticketStatusLabel(_ status: String) -> String {
    switch status {
    case "pending": return L10n.t("ticket_status_pending")
    case "processing": return L10n.t("ticket_status_processing")
    case "replied": return L10n.t("ticket_status_replied")
    case "closed": return L10n.t("ticket_status_closed")
    default: return status.isEmpty ? L10n.t("ticket_status_pending") : status
    }
}

func ticketStatusColor(_ status: String) -> Color {
    switch status {
    case "processing": return .blue
    case "replied": return .green
    case "closed": return .secondary
    default: return .orange
    }
}

/// 接口时间可能是秒级时间戳字符串，也可能是现成字符串，前者格式化后者原样显示。
func formatTicketTime(_ raw: String) -> String {
    if let ts = Int64(raw), ts > 100_000_000 {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f.string(from: Date(timeIntervalSince1970: TimeInterval(ts)))
    }
    return raw
}

struct TicketStatusBadge: View {
    let status: String
    var body: some View {
        Text(ticketStatusLabel(status))
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 7).padding(.vertical, 2)
            .background(ticketStatusColor(status).opacity(0.14), in: Capsule())
            .foregroundStyle(ticketStatusColor(status))
    }
}

struct TicketsView: View {
    @EnvironmentObject var store: Store
    @State private var tickets: [Ticket] = []
    @State private var failedCodes: [String] = []
    @State private var loading = false
    @State private var loadedOnce = false
    @State private var showNew = false
    @State private var showAddCode = false
    @State private var addCodeText = ""
    @State private var submittedCode: String?

    var body: some View {
        List {
            if !tickets.isEmpty || !failedCodes.isEmpty {
                Section(L10n.t("my_tickets")) {
                    ForEach(tickets) { ticket in
                        NavigationLink {
                            TicketDetailView(ticket: ticket)
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 8) {
                                    Text(ticket.title.isEmpty ? ticket.code : ticket.title)
                                        .font(.body.weight(.semibold)).lineLimit(1)
                                    Spacer()
                                    TicketStatusBadge(status: ticket.status)
                                }
                                HStack(spacing: 6) {
                                    Text(ticketTypeLabel(ticket.ticketType))
                                        .font(.caption2.weight(.medium))
                                        .padding(.horizontal, 6).padding(.vertical, 2)
                                        .background(accent.opacity(0.12), in: Capsule())
                                        .foregroundStyle(accent)
                                    Text(ticket.code).font(.caption).foregroundStyle(.secondary)
                                    if !ticket.updatedAt.isEmpty {
                                        Text(formatTicketTime(ticket.updatedAt))
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            }
                            .padding(.vertical, 1)
                        }
                    }
                    ForEach(failedCodes, id: \.self) { code in
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundStyle(.orange)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(code).font(.subheadline.weight(.medium))
                                Text(L10n.t("ticket_load_failed"))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button(L10n.t("retry")) { Task { await load() } }
                                .font(.caption)
                        }
                    }
                }
            }
        }
        .listStyle(.plain)
        .listRowSeparatorTint(Color.primary.opacity(0.28))
        .navigationTitle(L10n.t("tickets"))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button {
                        showNew = true
                    } label: {
                        Label(L10n.t("new_ticket"), systemImage: "square.and.pencil")
                    }
                    Button {
                        addCodeText = ""
                        showAddCode = true
                    } label: {
                        Label(L10n.t("add_ticket_code"), systemImage: "ticket")
                    }
                } label: {
                    Image(systemName: "plus.circle.fill")
                }
            }
        }
        .refreshable { await load() }
        .overlay {
            if tickets.isEmpty && failedCodes.isEmpty {
                if loading || !loadedOnce {
                    ProgressView(L10n.t("loading"))
                } else if store.core.ticketCodes().isEmpty {
                    ContentUnavailableView {
                        Label(L10n.t("ticket_empty"), systemImage: "ticket")
                    } description: {
                        Text(L10n.t("ticket_empty_sub"))
                    } actions: {
                        Button(L10n.t("new_ticket")) { showNew = true }
                            .buttonStyle(.borderedProminent)
                            .tint(accent)
                        Button(L10n.t("add_ticket_code")) {
                            addCodeText = ""
                            showAddCode = true
                        }
                        .buttonStyle(.bordered)
                    }
                } else {
                    ContentUnavailableView {
                        Label(L10n.t("ticket_load_failed"), systemImage: "wifi.slash")
                    } actions: {
                        Button(L10n.t("retry")) { Task { await load() } }
                            .buttonStyle(.borderedProminent)
                            .tint(accent)
                    }
                }
            }
        }
        .sheet(isPresented: $showNew) {
            NewTicketView { code in
                submittedCode = code
                Task { await load() }
            }
        }
        .alert(L10n.t("add_ticket_code"), isPresented: $showAddCode) {
            TextField(L10n.t("ticket_code_hint"), text: $addCodeText)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
            Button(L10n.t("cancel"), role: .cancel) {}
            Button(L10n.t("add")) {
                let code = addCodeText.trimmingCharacters(in: .whitespacesAndNewlines)
                if !code.isEmpty {
                    store.core.addTicketCode(code: code)
                    Task { await load() }
                }
            }
        }
        .alert(L10n.t("ticket_submitted"),
               isPresented: Binding(get: { submittedCode != nil },
                                     set: { if !$0 { submittedCode = nil } })) {
            Button(L10n.t("copy")) {
                if let code = submittedCode { UIPasteboard.general.string = code }
            }
            Button("OK", role: .cancel) {}
        } message: {
            Text("\(L10n.t("ticket_code_is"))\n\(submittedCode ?? "")")
        }
        .task { await load() }
        .onAppear {
            store.fabHiddenCount += 1
            store.markTicketsSeen()
        }
        .onDisappear { store.fabHiddenCount -= 1 }
    }

    private func load() async {
        if loading { return }
        loading = true
        defer { loading = false; loadedOnce = true }
        let core = store.core
        let codes = core.ticketCodes()
        if codes.isEmpty {
            tickets = []
            failedCodes = []
            return
        }
        let (ok, failed) = await Task.detached(priority: .userInitiated) {
            var ok: [Ticket] = []
            var failed: [String] = []
            for code in codes {
                if let t = try? core.fetchTicket(code: code) {
                    ok.append(t)
                } else {
                    failed.append(code)
                }
            }
            return (ok, failed)
        }.value
        tickets = ok
        failedCodes = failed
    }
}

struct NewTicketView: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss
    var onSubmitted: (String) -> Void
    @State private var type = "app"
    @State private var title = ""
    @State private var contact = ""
    @State private var bodyText = ""
    @State private var submitting = false
    @State private var errorText: String?

    private var canSubmit: Bool {
        !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !bodyText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !submitting
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker(L10n.t("ticket_type"), selection: $type) {
                        Text(L10n.t("ticket_type_app")).tag("app")
                        Text(L10n.t("ticket_type_download")).tag("download")
                        Text(L10n.t("ticket_type_feature")).tag("feature")
                        Text(L10n.t("ticket_type_other")).tag("other")
                    }
                    TextField(L10n.t("ticket_title_hint"), text: $title)
                    TextField(L10n.t("ticket_contact_hint"), text: $contact)
                        .autocorrectionDisabled()
                        .textInputAutocapitalization(.never)
                } header: {
                    Text(L10n.t("new_ticket"))
                } footer: {
                    Text(L10n.t("ticket_contact"))
                }
                Section(L10n.t("ticket_body")) {
                    TextEditor(text: $bodyText)
                        .frame(minHeight: 130)
                        .overlay(alignment: .topLeading) {
                            if bodyText.isEmpty {
                                Text(L10n.t("ticket_body_hint"))
                                    .foregroundStyle(.secondary)
                                    .padding(.top, 8)
                                    .allowsHitTesting(false)
                            }
                        }
                }
                if let errorText {
                    Text(errorText).font(.caption).foregroundStyle(.red)
                }
                Button {
                    Task { await submit() }
                } label: {
                    if submitting {
                        HStack { ProgressView(); Text(L10n.t("submitting")) }
                            .frame(maxWidth: .infinity)
                    } else {
                        Text(L10n.t("submit")).frame(maxWidth: .infinity)
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(accent)
                .disabled(!canSubmit)
                .listRowBackground(Color.clear)
            }
            .navigationTitle(L10n.t("new_ticket"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button(L10n.t("cancel")) { dismiss() }
                }
            }
        }
    }

    private func submit() async {
        submitting = true
        errorText = nil
        let core = store.core
        let t = type
        let ti = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let b = bodyText.trimmingCharacters(in: .whitespacesAndNewlines)
        let c = contact.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let code = try await Task.detached(priority: .userInitiated) {
                try core.submitTicket(ticketType: t, title: ti, body: b, contact: c)
            }.value
            dismiss()
            onSubmitted(code)
        } catch {
            errorText = L10n.t("ticket_submit_failed")
        }
        submitting = false
    }
}

struct TicketDetailView: View {
    @EnvironmentObject var store: Store
    @State var ticket: Ticket
    @State private var replyText = ""
    @State private var sending = false
    @State private var errorText: String?
    @State private var copied = false

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(ticket.title.isEmpty ? ticket.code : ticket.title)
                        .font(.headline)
                    HStack(spacing: 6) {
                        TicketStatusBadge(status: ticket.status)
                        Text(ticketTypeLabel(ticket.ticketType))
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(accent.opacity(0.12), in: Capsule())
                            .foregroundStyle(accent)
                        Spacer()
                        Button {
                            UIPasteboard.general.string = ticket.code
                            copied = true
                        } label: {
                            Label(copied ? L10n.t("copied") : ticket.code,
                                  systemImage: copied ? "checkmark" : "doc.on.doc")
                                .font(.caption)
                        }
                    }
                    if !ticket.createdAt.isEmpty {
                        Text("\(L10n.t("ticket_created")) \(formatTicketTime(ticket.createdAt))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if !ticket.contact.isEmpty {
                        Text(ticket.contact)
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 2)
            }
            Section {
                if ticket.replies.isEmpty {
                    Text(L10n.t("ticket_no_replies"))
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                ForEach(Array(ticket.replies.enumerated()), id: \.offset) { _, reply in
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            Text(reply.author == "admin"
                                 ? L10n.t("ticket_author_admin")
                                 : L10n.t("ticket_author_me"))
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(reply.author == "admin" ? accent : .primary)
                            if !reply.ts.isEmpty {
                                Text(formatTicketTime(reply.ts))
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                        Text(reply.body)
                            .font(.subheadline)
                            .textSelection(.enabled)
                    }
                    .padding(.vertical, 1)
                    .listRowBackground(reply.author == "admin"
                                       ? accent.opacity(0.06) : Color.clear)
                }
            }
            if let errorText {
                Text(errorText).font(.caption).foregroundStyle(.red)
            }
        }
        .listStyle(.plain)
        .listRowSeparatorTint(Color.primary.opacity(0.28))
        .navigationTitle(ticket.code)
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await reload() }
        .safeAreaInset(edge: .bottom) {
            if ticket.status == "closed" {
                Text(L10n.t("ticket_closed_hint"))
                    .font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(.bar)
            } else {
                HStack(alignment: .bottom, spacing: 8) {
                    TextField(L10n.t("ticket_reply_hint"), text: $replyText, axis: .vertical)
                        .lineLimit(1...4)
                        .textFieldStyle(.roundedBorder)
                    Button {
                        Task { await send() }
                    } label: {
                        if sending {
                            ProgressView()
                        } else {
                            Text(L10n.t("send"))
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(accent)
                    .disabled(sending
                              || replyText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
                .background(.bar)
            }
        }
        .task { await reload() }
    }

    private func reload() async {
        let core = store.core
        let code = ticket.code
        if let fresh = try? await Task.detached(priority: .userInitiated, operation: {
            try core.fetchTicket(code: code)
        }).value {
            ticket = fresh
        }
    }

    private func send() async {
        sending = true
        errorText = nil
        let core = store.core
        let code = ticket.code
        let text = replyText.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            try await Task.detached(priority: .userInitiated) {
                try core.replyTicket(code: code, body: text)
            }.value
            replyText = ""
            await reload()
        } catch {
            errorText = L10n.t("ticket_reply_failed")
        }
        sending = false
    }
}

// MARK: - 版本更新提示（2.1.0 新增）

/// 版本号比较：按数字段逐段比（与 Rust 核心 version_cmp 同思路）。
func versionIsNewer(_ candidate: String, than current: String) -> Bool {
    func parts(_ v: String) -> [Int] {
        v.split(whereSeparator: { !$0.isNumber }).map { Int($0) ?? 0 }
    }
    let a = parts(candidate)
    let b = parts(current)
    for i in 0..<max(a.count, b.count) {
        let x = i < a.count ? a[i] : 0
        let y = i < b.count ? b[i] : 0
        if x != y { return x > y }
    }
    return false
}

struct UpdatePromptView: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    let info: AppVersionInfo
    @StateObject private var progress = ProgressBox()
    @State private var downloading = false
    @State private var downloadedURL: URL?
    @State private var showShare = false
    @State private var errorText: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 12) {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.system(size: 40))
                        .foregroundStyle(accent)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.t("update_available_title"))
                            .font(.title3.weight(.bold))
                        Text("\(L10n.t("brand")) v\(info.version)"
                             + (info.build.isEmpty ? "" : " (\(info.build))")
                             + " · \(L10n.t("current_version")) v\(Store.currentVersion)")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                }
                if !info.notes.isEmpty {
                    Text(info.notes)
                        .font(.subheadline)
                        .textSelection(.enabled)
                }
                if downloading {
                    VStack(alignment: .leading, spacing: 6) {
                        ProgressView(value: progress.fraction).tint(accent)
                        Text("\(L10n.t("downloading")) \(Int(progress.fraction * 100))%")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                if downloadedURL != nil {
                    Text(L10n.t("update_install_hint"))
                        .font(.subheadline).foregroundStyle(.green)
                }
                if let errorText {
                    Text(errorText).font(.caption).foregroundStyle(.red)
                }
                VStack(spacing: 10) {
                    if let downloadedURL {
                        Button {
                            showShare = true
                        } label: {
                            Label("\(L10n.t("download_done")) · \(L10n.t("share"))",
                                  systemImage: "square.and.arrow.up")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(accent)
                        .sheet(isPresented: $showShare) { ShareSheet(url: downloadedURL) }
                    } else {
                        Button {
                            Task { await download() }
                        } label: {
                            Label(L10n.t("update_now"), systemImage: "arrow.down.circle.fill")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(accent)
                        .disabled(downloading || info.url.isEmpty)
                    }
                    HStack(spacing: 10) {
                        Button {
                            if let url = URL(string: info.url) { openURL(url) }
                        } label: {
                            Text(L10n.t("update_browser")).frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .disabled(info.url.isEmpty)
                        Button {
                            store.snoozeUpdate()
                            dismiss()
                        } label: {
                            Text(L10n.t("update_later")).frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                    }
                }
            }
            .padding()
        }
        .presentationDetents([.height(340), .large])
    }

    private func download() async {
        downloading = true
        errorText = nil
        progress.fraction = 0
        let core = store.core
        let dest = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        do {
            let path = try await Task.detached(priority: .userInitiated) {
                try core.downloadFile(url: info.url,
                                      filename: "AppHub-\(info.version).ipa",
                                      destDir: dest.path,
                                      progress: progress)
            }.value
            downloadedURL = URL(fileURLWithPath: path)
            showShare = true
        } catch {
            errorText = L10n.t("download_failed")
        }
        downloading = false
    }
}
