import Cocoa
import os
import Quartz
import WebKit

/// Finder's preview at the space bar (Quick Look) for Markdown, the first file of an `.mdz` and other sources: one web view with the page of `gui/web/preview`, which has the switch between the text as it will look and
/// its source. Where the page cannot be shown, the text stands there as it is.
@objc(PreviewController) final class PreviewController: NSViewController, QLPreviewingController {
    private let log = Logger(subsystem: PreviewPage.settingsDomain, category: "preview")
    private var loader: PreviewLoader?

    private var folder: URL? { Bundle(for: PreviewController.self).resourceURL?.appendingPathComponent("web") }
    private var settings: UserDefaults? { UserDefaults(suiteName: PreviewPage.settingsDomain) }

    override func loadView() {
        let size = PreviewPage.size(folder: folder, settings: settings)
        view = NSView(frame: NSRect(origin: .zero, size: size)); preferredContentSize = size
    }

    // A page can hang unseen, and its process outlives the window. A window that comes back shows its file again.
    override func viewDidDisappear() { super.viewDidDisappear(); loader?.stop() }
    override func viewWillAppear() { super.viewWillAppear(); if loader?.isStopped == true { loader?.start() } }

    func preparePreviewOfFile(at url: URL, completionHandler: @escaping (Error?) -> Void) {
        loader?.stop()
        loader = PreviewLoader(url, folder: folder, settings: settings, into: view, log: { [log] in log.notice("\($0, privacy: .public)") }, done: completionHandler)
        loader?.start()
    }
}
