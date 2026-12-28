import Cocoa
import UniformTypeIdentifiers
import WebKit

/// An `.mdz` in the studio (`pdfmd --serve FILE.mdz`, docs/design/mdz.md, "Colophon and the archive"). pdfmd unpacks it into a folder in its own data folder
/// and the page works there, asks its questions and writes the file; the window goes by the file's name, asks when it closes, and never shows that folder
/// as if it were the person's. The open ones are remembered, so that the next start asks pdfmd what a crash left, and an ordinary start asks nothing.
extension WebStudioController {
    static let archiveEnding = "mdz"
    private static let key = "studioArchives"
    static var rememberedArchives: [String] { Settings.store.stringArray(forKey: key) ?? [] }
    private static func rememberArchive(_ archive: URL) { Settings.store.set(rememberedArchives.filter { $0 != archive.path } + [archive.path], forKey: key) }
    private static func forgetArchive(_ archive: URL) { Settings.store.set(rememberedArchives.filter { $0 != archive.path }, forKey: key) }

    static func isArchive(_ file: URL) -> Bool {
        var folder: ObjCBool = false
        return file.pathExtension.lowercased() == archiveEnding && !(FileManager.default.fileExists(atPath: file.path, isDirectory: &folder) && folder.boolValue)
    }

    /// The same file on the disk, whatever way its path is written.
    static func same(_ a: URL, _ b: URL) -> Bool {
        if a.resolvingSymlinksInPath().standardizedFileURL == b.resolvingSymlinksInPath().standardizedFileURL { return true }
        func identity(_ file: URL) -> NSObjectProtocol? { (try? URL(fileURLWithPath: file.path).resourceValues(forKeys: [.fileResourceIdentifierKey]))?.fileResourceIdentifier }
        guard let one = identity(a), let other = identity(b) else { return false }
        return one.isEqual(other)
    }

    /// The window of an archive: the one that has it already, else a new one.
    @discardableResult
    static func open(archive: URL, serveCommand: String? = nil) -> WebStudioController {
        let known = all.first { $0.archive.map { same($0, archive) } == true }
        let c = known ?? WebStudioController(serveCommand: serveCommand, archive: archive)
        if !Settings.checking { c.showWindow(nil); c.window?.makeKeyAndOrderFront(nil) }
        return c
    }

    /// What the window says by itself, beside the page. The checks read it.
    static var informed: [String] = []
    static func inform(_ title: String, _ text: String, show folder: URL? = nil) {
        if Settings.checking { informed.append(title + "\n" + text); return }
        let a = NSAlert()
        a.messageText = title; a.informativeText = text
        a.addButton(withTitle: "OK")
        if folder != nil { a.addButton(withTitle: "Show in Finder") }
        if a.runModal() == .alertSecondButtonReturn, let folder { NSWorkspace.shared.activateFileViewerSelecting([folder]) }
    }

    /// The server has the archive open.
    func archiveOpened(_ file: URL, in working: URL?) {
        folder = working
        let new = archive != file || !Self.rememberedArchives.contains(file.path)
        archive = file
        nameArchive()
        if new { Self.rememberArchive(file); NSDocumentController.shared.noteNewRecentDocumentURL(file) }
    }

    /// A save that another program's change turned into a second copy: the window goes on with that one, which lies beside the first.
    func follow(_ name: String) {
        guard let old = archive, name != old.lastPathComponent, !name.isEmpty, !name.contains("/") else { return }
        let copy = old.deletingLastPathComponent().appendingPathComponent(name)
        Self.forgetArchive(old)
        archiveOpened(copy, in: folder)
    }

    func nameArchive() {
        guard let archive else { return }
        window?.title = archive.lastPathComponent
        window?.representedURL = archive
    }

    /// pdfmd did not open it: there is nothing to show in the window.
    func refuseArchive(_ why: String) {
        guard let archive else { return }
        window?.close()
        Self.inform("“\(archive.lastPathComponent)” was not opened.", why)
    }

    // MARK: closing

    /// Closing the window, or quitting. `done(true)`: the window is gone. Nothing is ever lost by a page or a server that does not answer: pdfmd keeps what is
    /// not in the file when its server ends, and the archive stays remembered for the next start.
    func settleArchive(_ done: @escaping (Bool) -> Void) {
        guard !closed else { done(true); return }
        guard !settling else { done(false); return }
        guard ready, server != nil else {
            // still starting: nothing was typed here. Or the server ended for good: what the page holds cannot be written any more
            if (state["dirty"] as? Bool) == true {
                switch askQuit() {
                case .discard: break
                case .cancel: done(false); return
                case .save:
                    Self.inform("“\(archive?.lastPathComponent ?? "")” cannot be saved now.", "pdfmd's server has stopped. Copy what you typed last before you close the window.")
                    done(false); return
                }
            }
            window?.close(); done(true); return
        }
        settling = true
        let stay = { [weak self] in self?.settling = false; done(false) }
        askDirty(late: { [weak self] in self?.endUnanswered(); done(true) }) { [weak self] dirty in
            guard let self, !self.closed else { done(true); return }
            switch dirty ? self.askQuit() : nil {
            case .cancel: stay()
            case .discard: self.endArchive(discard: true, stay: stay, done: done)
            case nil: self.endArchive(discard: false, stay: stay, done: done)
            case .save: self.saveAll { [weak self] saved in           // no limit: the page may ask about links, and a big file takes its time
                guard let self, !self.closed else { done(true); return }
                if saved { self.endArchive(discard: false, stay: stay, done: done) } else { stay() }          // the page says why
            }
            }
        }
    }

    private func endUnanswered() {
        guard !closed, let archive else { return }
        window?.close()
        Self.inform("The window of “\(archive.lastPathComponent)” did not answer and was closed.", "Changes that are not in the file yet are kept. They are here again when Colophon starts the next time, or when you open the file.")
    }

    private func endArchive(discard: Bool, stay: @escaping () -> Void, done: @escaping (Bool) -> Void) {
        guard let archive else { window?.close(); done(true); return }
        let page = web
        var open = true
        func answered(_ answer: [String: Any]?) {
            guard open else { return }
            open = false
            guard !closed else { done(true); return }
            if answer?["closed"] as? Bool == true {
                Self.forgetArchive(archive)
                window?.close()
                if let kept = answer?["kept"] as? String {
                    Self.inform("The working folder of “\(archive.lastPathComponent)” is still there.", "It holds a git repository, which the file does not hold: \(kept)", show: URL(fileURLWithPath: (kept as NSString).expandingTildeInPath))
                }
                done(true)
            } else if discard {          // not wanted: it does not come back by itself, only when the file is opened again
                Self.forgetArchive(archive); window?.close(); done(true)
            } else {                     // something was typed meanwhile: the window stays, and asks the next time
                askDirty { [weak self] dirty in
                    guard let self, !self.closed else { done(true); return }
                    if dirty { page.evaluateJavaScript("window.appResume?.()", completionHandler: nil); stay() } else { self.window?.close(); done(true) }
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + max(1, Settings.number("studioSaveTimeout"))) { answered(nil) }
        page.callAsyncJavaScript("document.body.inert = true; return await window.appCloseArchive(discard)", arguments: ["discard": discard], in: nil, in: .page) { r in
            if case .success(let v) = r { answered(v as? [String: Any]) } else { answered(nil) }
        }
    }

    // MARK: the next start

    /// At the start of the app, when it remembers an archive that was open as it ended: what pdfmd still has of any opens again. The page says that the text is
    /// from last time. An answer that does not come leaves them for another start.
    static func reopenArchives(serveCommand: String? = nil, _ done: @escaping () -> Void = {}) {
        let known = rememberedArchives
        guard !known.isEmpty else { done(); return }
        // The file that started the app may be one of them. pdfmd takes a folder for a moment to look into it, and the server that starts then would find it in use.
        if let starting = all.first(where: { $0.archive != nil && !$0.ready && $0.failure == nil }) {
            starting.whenReady { _ in reopenArchives(serveCommand: serveCommand, done) }
            return
        }
        let limit = Settings.number("studioServerTimeout")
        DispatchQueue.global().async {
            let told = PdfmdTool.tell("--api GET /api/mdz/left", [], command: serveCommand, folder: FileManager.default.temporaryDirectory, timeout: limit > 0 ? limit : nil)
            let left = (PdfmdTool.json(told.said)["left"] as? [[String: Any]])?.compactMap { $0["archive"] as? String }
            DispatchQueue.main.async {
                if told.done, let left {
                    for path in known where !left.contains(path) && !all.contains(where: { $0.archive?.path == path }) { forgetArchive(URL(fileURLWithPath: path)) }
                    for path in left { open(archive: URL(fileURLWithPath: path), serveCommand: serveCommand) }
                }
                done()
            }
        }
    }

    // MARK: a copy for sharing

    /// The page has a copy for sharing ready: where it goes is asked here, and only the window can write there.
    func saveShared(_ proposed: String) {
        guard !sharing, let pageURL, var address = URLComponents(url: pageURL, resolvingAgainstBaseURL: false) else { return }
        let token = address.queryItems?.first { $0.name == "t" }?.value ?? "", name = (proposed as NSString).lastPathComponent
        address.path = "/api/share"; address.query = nil; address.fragment = nil
        guard let source = address.url, !name.isEmpty else { return }
        sharing = true
        pickShared(name, in: archive?.deletingLastPathComponent() ?? (unsaved ? nil : folder)) { [weak self] place in
            guard let self, !self.closed, let place else { self?.sharing = false; return }
            let failed = { (why: String) in self.sharing = false; Self.inform("“\(place.lastPathComponent)” was not saved.", why) }
            if Self.all.contains(where: { $0.archive.map { Self.same($0, place) } == true }) {
                failed("This file is open in Colophon, and the copy for sharing does not hold all of it. Choose another name."); return
            }
            var request = URLRequest(url: source)
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            let limit = Settings.number("studioServerTimeout")
            if limit > 0 { request.timeoutInterval = limit }
            let session = URLSession(configuration: .ephemeral)
            session.downloadTask(with: request) { file, response, error in
                let why = Self.keepShared(file, status: (response as? HTTPURLResponse)?.statusCode, error: error, at: place)
                DispatchQueue.main.async {
                    if let why { failed(why); return }
                    self.sharing = false
                    if !self.closed { self.say("Saved \(place.lastPathComponent)") }
                }
            }.resume()
            session.finishTasksAndInvalidate()
        }
    }

    private func pickShared(_ name: String, in first: URL?, _ done: @escaping (URL?) -> Void) {
        if let shareAnswer { done(shareAnswer(name, first)); return }
        guard let window else { done(nil); return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        panel.isExtensionHidden = false
        if let type = UTType(filenameExtension: (name as NSString).pathExtension) { panel.allowedContentTypes = [type] }
        if let first { panel.directoryURL = first }
        panel.beginSheetModal(for: window) { done($0 == .OK ? panel.url : nil) }
    }

    /// Beside the place first and then moved into it in one step, so that a disk that is full leaves no half file and the old one stays. The answer: why not.
    private static func keepShared(_ file: URL?, status: Int?, error: Error?, at place: URL) -> String? {
        guard let file, error == nil else { return error?.localizedDescription ?? "pdfmd's server gave no answer." }
        guard status == 200 else {
            let said = (try? Data(contentsOf: file)).map { PdfmdTool.json(String(decoding: $0, as: UTF8.self)) }
            return said?["error"] as? String ?? "pdfmd's server gave no copy (\(status ?? 0))."
        }
        let fm = FileManager.default, beside = place.deletingLastPathComponent().appendingPathComponent(".colophon-\(UUID().uuidString)")
        do {
            try fm.moveItem(at: file, to: beside)
            try fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: beside.path)          // the system's download is for this account alone
            guard rename(beside.path, place.path) == 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            return nil
        } catch {
            try? fm.removeItem(at: beside)
            return error.localizedDescription
        }
    }
}
