import Cocoa
import WebKit

/// Download in the page (a result of Convert that is not in the project yet): the system's save panel, then the file at the place chosen. It is
/// fetched into a temporary folder first, because WebKit writes over nothing, and a download that stops leaves the file there as it was.
extension WebStudioController: WKDownloadDelegate {
    struct Fetching { let folder, file, place: URL }

    /// Whether a link of the page is such a result; every other link of the studio's own server stays refused.
    static func isResult(_ action: WKNavigationAction, _ url: URL) -> Bool { action.shouldPerformDownload && url.path == "/api/result" }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard (response as? HTTPURLResponse).map({ $0.statusCode == 200 }) ?? true else {
            completionHandler(nil)
            say("This result is no longer there.", "Convert the file again.")
            return
        }
        func to(_ place: URL?) {
            guard let place else { completionHandler(nil); return }
            do {
                let folder = try FileManager.default.url(for: .itemReplacementDirectory, in: .userDomainMask, appropriateFor: place, create: true)
                let file = folder.appendingPathComponent(place.lastPathComponent)
                fetching[ObjectIdentifier(download)] = Fetching(folder: folder, file: file, place: place)
                completionHandler(file)
            } catch {
                completionHandler(nil)
                say("“\(place.lastPathComponent)” was not saved.", error.localizedDescription)
            }
        }
        if let downloadAnswer { to(downloadAnswer(suggestedFilename)); return }
        guard let window else { completionHandler(nil); return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.isExtensionHidden = false
        panel.beginSheetModal(for: window) { to($0 == .OK ? panel.url : nil) }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let done = fetching.removeValue(forKey: ObjectIdentifier(download)) else { return }
        do {
            if FileManager.default.fileExists(atPath: done.place.path) { _ = try FileManager.default.replaceItemAt(done.place, withItemAt: done.file) }
            else { try FileManager.default.moveItem(at: done.file, to: done.place) }
        } catch { say("“\(done.place.lastPathComponent)” was not saved.", error.localizedDescription) }
        try? FileManager.default.removeItem(at: done.folder)
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        guard let done = fetching.removeValue(forKey: ObjectIdentifier(download)) else { return }      // without one it was cancelled in the panel, or refused above
        try? FileManager.default.removeItem(at: done.folder)
        say("“\(done.place.lastPathComponent)” was not saved.", error.localizedDescription)
    }

    private func say(_ what: String, _ why: String) {
        downloadFailure = what
        guard downloadAnswer == nil, let window else { return }
        let a = NSAlert(); a.messageText = what; a.informativeText = why
        a.beginSheetModal(for: window)
    }
}
