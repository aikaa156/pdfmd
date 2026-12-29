import Cocoa
import WebKit

/// The preview in a view: the page with the file in it, and a watch over it. A stranger's picture can keep the page's only thread busy for ever, and then neither the page's own clock nor
/// the switch works; so the time is kept here (`previewSeconds`, 0 = no limit), from the moment the page gets pictures. One that does not answer is thrown away for one without pictures. That one has
/// all the time it wants, as every other file: its text is bounded (`previewMaxKB`) and drawn by our own page. Where the page does not load, the text stands there as it is.
/// `done` is called once. For the extension (`Preview/PreviewController.swift`) and for `--smoke-preview`.
final class PreviewLoader: NSObject, WKNavigationDelegate {
    private let file: URL, folder: URL?, settings: UserDefaults?, place: NSView, log: (String) -> Void
    private var done: ((Error?) -> Void)?, withPictures = true, turn = 0
    private(set) var web: WKWebView?

    init(_ file: URL, folder: URL?, settings: UserDefaults?, into place: NSView, log: @escaping (String) -> Void = { _ in }, done: @escaping (Error?) -> Void) {
        self.file = file; self.folder = folder; self.settings = settings; self.place = place; self.log = log; self.done = done
        withPictures = file.pathExtension.lowercased() == "mdz"          // no other file has any
    }

    func start() {
        clear()
        do {
            guard let folder else { throw CocoaError(.fileNoSuchFile) }
            let web = try PreviewPage.view(for: file, folder: folder, settings: settings, withPictures: withPictures, frame: place.bounds, delegate: self, given: { [weak self, turn] in self?.watch(turn) })
            self.web = web; place.addSubview(web)
        } catch { plain(because: error) }
    }
    /// The window is closed, or given to another file.
    func stop() { clear(); finish() }
    var isStopped: Bool { web == nil && place.subviews.isEmpty }
    deinit { if let web { Self.end(web) } }

    private func finish(_ error: Error? = nil) { let tell = done; done = nil; tell?(error) }

    private func clear() {
        turn += 1
        if let web { Self.end(web) }
        web = nil; place.subviews.forEach { $0.removeFromSuperview() }
    }

    /// Any page, since one that has answered can hang by now. Its process would live on at full load when the view is gone (measured: a minute and more), and WebKit has no public call that
    /// ends it. This one is asked for by name; a system without it keeps the process until the program ends.
    private static func end(_ web: WKWebView) {
        web.navigationDelegate = nil; web.stopLoading(); web.configuration.userContentController.removeAllScriptMessageHandlers(); web.removeFromSuperview()
        let end = NSSelectorFromString("_killWebContentProcessAndResetState")
        if web.responds(to: end) { web.perform(end) }
    }

    /// A page with pictures has to answer within the time, again and again, since one may come into sight later.
    private func watch(_ now: Int) {
        guard turn == now else { return }
        let seconds = PreviewPage.number("previewSeconds", folder: folder, settings: settings) ?? 0
        guard seconds > 0 else { return }
        var answered = false
        web?.evaluateJavaScript("1") { _, _ in answered = true }
        DispatchQueue.main.asyncAfter(deadline: .now() + min(seconds, 1e9)) { [weak self] in          // a clock that stands still while the Mac sleeps
            guard let self, turn == now else { return }
            if answered { watch(now) } else { less(because: nil) }
        }
    }

    private func less(because reason: Error?) {
        log("the page is not shown \(withPictures ? "with its pictures" : ""): \(reason.map { "\($0)" } ?? "no answer")")
        if withPictures { withPictures = false; start() } else { plain(because: reason) }
    }

    private func plain(because reason: Error?) {
        clear()
        guard let read = try? PreviewPage.document(file, most: 2_000_000) else { return finish(reason ?? CocoaError(.fileReadUnknown)) }
        let scroll = NSTextView.scrollableTextView(); scroll.frame = place.bounds; scroll.autoresizingMask = [.width, .height]
        if let text = scroll.documentView as? NSTextView { text.isEditable = false; text.textContainerInset = NSSize(width: 14, height: 14); text.font = .monospacedSystemFont(ofSize: 12, weight: .regular); text.string = read.problem ?? read.text }
        place.addSubview(scroll); finish()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let now = turn
        PreviewPage.state(of: webView) { [weak self] said in
            guard let self, turn == now else { return }
            guard let said, !said.isEmpty else { return less(because: nil) }
            log("shown \(said)"); finish()
        }
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { less(because: error) }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { less(because: error) }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { less(because: nil) }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.navigationType == .other && action.request.url?.isFileURL == true ? .allow : .cancel)      // the page itself, and nothing after it
    }
}
