import SwiftUI
import WebKit

struct ShareItem: Identifiable {
    let id = UUID()
    let url: URL
}

@MainActor
final class WebModel: NSObject, ObservableObject {
    @Published var isLoading = true
    @Published var shareItem: ShareItem?

    let webView: WKWebView
    private var downloadDestination: URL?

    override init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.allowsInlineMediaPlayback = true
        webView = WKWebView(frame: .zero, configuration: config)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        let refresh = UIRefreshControl()
        refresh.addTarget(self, action: #selector(reload), for: .valueChanged)
        webView.scrollView.refreshControl = refresh
        load(URL(string: "https://ipa.vrrc.ccwu.cc/")!)
    }

    func load(_ url: URL) {
        // Same-page anchors (search / tools) don't reload in WKWebView;
        // scroll to the element directly when already on the homepage.
        if let fragment = url.fragment, !fragment.isEmpty,
           webView.url?.host == url.host, webView.url?.path == url.path {
            webView.evaluateJavaScript(
                "document.getElementById('\(fragment)')?.scrollIntoView({behavior:'smooth'})")
            return
        }
        webView.load(URLRequest(url: url))
    }

    @objc private func reload() {
        webView.reload()
    }

    private func finishLoading() {
        isLoading = false
        webView.scrollView.refreshControl?.endRefreshing()
    }
}

extension WebModel: WKNavigationDelegate {
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        isLoading = true
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        finishLoading()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        finishLoading()
    }

    func webView(_ webView: WKWebView,
                 didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        finishLoading()
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        // IPA downloads go through WKDownload so they can be shared to
        // sideloading tools instead of rendering as a blank page.
        if url.path.hasPrefix("/download/") {
            decisionHandler(.download)
            return
        }
        // External destinations (Telegram, GitHub, tool sites) open in
        // the system browser / app.
        if let host = url.host, host != "ipa.vrrc.ccwu.cc",
           navigationAction.navigationType == .linkActivated {
            UIApplication.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView,
                 navigationAction: WKNavigationAction,
                 didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView,
                 navigationResponse: WKNavigationResponse,
                 didBecome download: WKDownload) {
        download.delegate = self
    }
}

extension WebModel: WKDownloadDelegate {
    func download(_ download: WKDownload,
                  decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let name = suggestedFilename.isEmpty ? "app.ipa" : suggestedFilename
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent(name)
        try? FileManager.default.removeItem(at: dest)
        downloadDestination = dest
        completionHandler(dest)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let url = downloadDestination {
            shareItem = ShareItem(url: url)
        }
        downloadDestination = nil
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadDestination = nil
    }
}

extension WebModel: WKUIDelegate {
    func webView(_ webView: WKWebView,
                 createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if url.host == "ipa.vrrc.ccwu.cc" {
                webView.load(URLRequest(url: url))
            } else {
                UIApplication.shared.open(url)
            }
        }
        return nil
    }
}

struct WebView: UIViewRepresentable {
    @ObservedObject var model: WebModel

    func makeUIView(context: Context) -> WKWebView {
        model.webView
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}
}
