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
        // a save writes a new file without the mark, but what came with the first one is still from the net
        let found = Self.downloadMark(of: file)
        if case .none = found {} else { mark = found }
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

    /// How a window ends once the person has settled it.
    enum Ending {
        case clean          // nothing is unsaved: the page says so to pdfmd, which takes the folder away
        case discard        // Don't Save: pdfmd takes the folder away with what is in it
        case leave          // nobody can say so now: the server ends, pdfmd keeps what reached it, and the archive stays remembered
        case starting       // nothing was typed, for it was not ready yet: when it has become so before its turn to close, it is asked anew
    }

    /// Closing one window. `done(true)`: it is gone.
    func settleArchive(_ done: @escaping (Bool) -> Void) {
        decideArchive { [weak self] ending in
            guard let self, let ending else { done(self == nil); return }
            self.endArchive(ending, done)
        }
    }

    /// What is to become of the window; nil: it stays. Nothing is closed here, so that quitting can ask every window first. What a page that does not answer held
    /// alone is lost when it is closed, so that is never done without a question unless it last said that nothing was unsaved.
    /// `asked`: pdfmd or the page has just refused to close, so there is something to ask about. `quitting`: a wait asks by itself whether to go on.
    func decideArchive(asked: Bool = false, quitting: Bool = false, _ done: @escaping (Ending?) -> Void) {
        guard !closed else { done(.leave); return }
        if settling {
            // a second Close or Quit while a save is awaited
            guard let since = waitingSince, -since.timeIntervalSinceNow >= Self.saveWait else { sayBusy(quitting); done(nil); return }
            guard askWaiting(), let first = settled, waitingSince != nil else { done(nil); return }
            endWaiting()
            first(.leave); done(.leave)
            return
        }
        settling = true
        silent = false
        settleRound += 1
        settled = done
        let round = settleRound
        func current() -> Bool { settling && settleRound == round }
        func end(_ ending: Ending?) {
            guard current() else { return }
            endWaiting()
            done(closed ? .leave : ending)
        }
        func wait() {
            let since = Date()          // says which wait it is, too: a question belongs to one of them
            waitingSince = since
            guard quitting else { return }
            // a quit that waits gets no second Quit from the system, so the question comes by itself
            func later() {
                DispatchQueue.main.asyncAfter(deadline: .now() + Self.saveWait) { [weak self] in
                    guard let self, current(), self.waitingSince == since else { return }
                    if self.askWaiting() { end(.leave) } else { later() }
                }
            }
            later()
        }
        /// A server that is being started again comes back in a moment, and then everything can be saved, or given up.
        func afterRestart(_ go: @escaping () -> Void) {
            guard restarting, failure == nil else { go(); return }
            wait()
            whenReady { [weak self] _ in
                guard let self, current() else { return }
                self.waitingSince = nil
                go()
            }
        }
        func ask() {
            let answer = askQuit()
            if answer == .cancel { end(nil); return }
            afterRestart { [self] in          // it can have died while the question was there
                if answer == .discard { end(.discard); return }
                guard ready, server != nil else {
                    Self.inform("“\(archive?.lastPathComponent ?? "")” cannot be saved now.", "pdfmd's server has stopped. Copy what you typed last before you close the window.")
                    end(nil); return
                }
                wait()          // no limit on the save itself: the page may ask about links, and a big file takes its time
                saveAll { saved in end(saved ? .clean : nil) }          // when it fails, or may not be done, the page says why
            }
        }
        func look() {
            guard !closed else { end(.leave); return }
            guard ready, server != nil else {
                // still starting, or the server has stopped for good
                if failure == nil { end(.starting) } else if (state["dirty"] as? Bool) == true { ask() } else { end(.leave) }
                return
            }
            if asked { ask(); return }
            askDirty(late: { [weak self] in
                guard let self, current() else { return }
                if (self.state["dirty"] as? Bool) == false { self.silent = true; end(.leave) } else { end(self.askSilent() ? .leave : nil) }
            }) { dirty in
                guard current() else { return }
                if dirty { ask() } else { end(.clean) }
            }
        }
        afterRestart(look)
    }

    private static var saveWait: Double { max(1, Settings.number("studioSaveTimeout")) }

    private func endWaiting() { settling = false; waitingSince = nil; settled = nil }

    private func askStuck(_ title: String, _ text: String, stay: String) -> Bool {
        Self.asked.append(title + "\n" + text + "\n" + stay)
        if Settings.checking { return stuckAnswer?() ?? false }
        showWindow(nil); window?.makeKeyAndOrderFront(nil)
        let a = NSAlert()
        a.messageText = title; a.informativeText = text
        a.addButton(withTitle: stay); a.addButton(withTitle: "Close Anyway")
        return a.runModal() == .alertSecondButtonReturn
    }

    private func askSilent() -> Bool {
        askStuck("The window of “\(archive?.lastPathComponent ?? "")” does not answer.", "It has changes that are not in the file. If you close it, only what has reached pdfmd is kept: that is here again the next time. What you typed last can be lost.", stay: "Keep Open")
    }

    /// Why a second Close, or a Quit, does nothing yet.
    private func sayBusy(_ quitting: Bool) {
        if quitting, !Settings.checking { showWindow(nil); window?.makeKeyAndOrderFront(nil) }
        let name = archive?.lastPathComponent ?? ""
        say((restarting ? "pdfmd's server is being started again" : waitingSince != nil ? "\(name) is still being saved" : "\(name) is still being closed") + ": try again in a moment")
    }

    private func askWaiting() -> Bool {
        if restarting { return askStuck("“\(archive?.lastPathComponent ?? "")” is waiting for pdfmd's server.", "The server stopped and is being started again. If you close the window now, only what has reached pdfmd is kept: that is here again the next time. What you typed last can be lost.", stay: "Keep Waiting") }
        return askStuck("“\(archive?.lastPathComponent ?? "")” is not saved yet.", "pdfmd is still at it. If you close the window now, the file can stay as it was before, and only what has reached pdfmd is kept: that is here again the next time.", stay: "Keep Waiting")
    }

    /// Its first start is under way, so nobody has typed in it.
    var stillStarting: Bool { !ready && !restarting && failure == nil }

    /// While the other windows are asked, nothing more is typed in one that has been settled.
    func holdArchive(_ on: Bool) { if !closed { web.evaluateJavaScript(on ? "document.body.inert = true; 0" : "window.appResume?.(); 0", completionHandler: nil) } }

    /// `again`: gets what the person says when it has to be asked anew, and nothing is closed yet (quitting puts it back among the others); without it that is carried out at once.
    func endArchive(_ ending: Ending, again: ((Ending?) -> Void)? = nil, _ done: @escaping (Bool) -> Void) {
        guard !closed, let archive else { done(true); return }
        func anew(asked: Bool) {
            decideArchive(asked: asked, quitting: again != nil) { [weak self] next in
                if let again { again(next); return }
                guard let self, let next else { done(self == nil); return }
                self.endArchive(next, done)
            }
        }
        if ending == .starting, !stillStarting { anew(asked: false); return }
        guard ending != .leave, ending != .starting else {
            window?.close()
            if silent { Self.inform("The window of “\(archive.lastPathComponent)” did not answer and was closed.", "It had said that all changes are in the file. Should anything more have reached pdfmd, it is here when you open the file again.") }
            done(true); return
        }
        if restarting, failure == nil {
            settling = true
            whenReady { [weak self] _ in self?.settling = false; if let self { self.endArchive(ending, again: again, done) } else { done(true) } }
            return
        }
        settling = true
        func gone(_ answer: [String: Any]) {
            Self.forgetArchive(archive)
            window?.close()
            if let kept = answer["kept"] as? String {
                Self.inform("The working folder of “\(archive.lastPathComponent)” is still there.", "It holds a git repository, which the file does not hold: \(kept)", show: URL(fileURLWithPath: (kept as NSString).expandingTildeInPath))
            }
            done(true)
        }
        guard ready, server != nil else {
            if ending == .discard { giveUp(done) } else { window?.close(); done(true) }          // the server ended meanwhile: nothing is given up that nobody gave up
            return
        }
        func answered(_ answer: [String: Any]?) {
            guard !closed else { done(true); return }
            settling = false
            if let answer, answer["closed"] as? Bool == true || answer["code"] as? String == "closed" { gone(answer); return }
            if ending == .discard { settling = true; giveUp(done); return }
            if ["changed", "gone"].contains(answer?["code"] as? String) { anew(asked: true); return }
            window?.close(); done(true)          // no answer, and nothing unsaved: the server tidies up when it ends
        }
        var waiting: (([String: Any]?) -> Void)? = answered          // let go with the first answer: WebKit keeps what waits for a page that gives none
        let once = { (answer: [String: Any]?) in let go = waiting; waiting = nil; go?(answer) }
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.saveWait) { once(nil) }
        web.callAsyncJavaScript("return await window.appCloseArchive(discard)", arguments: ["discard": ending == .discard], in: nil, in: .page) { r in
            if case .success(let v) = r { once(v as? [String: Any]) } else { once(nil) }
        }
    }

    /// Don't Save where the page cannot say so any more: pdfmd is told directly, by the window's own server or, when that has stopped, by one that is started for
    /// this alone. Only pdfmd takes the folder away.
    private func giveUp(_ done: @escaping (Bool) -> Void) {
        guard let archive else { done(true); return }
        func ended(_ answer: [String: Any]?) {
            let known = answer?["closed"] as? Bool == true || answer?["code"] as? String == "closed"
            Self.forgetArchive(archive)          // not wanted: it does not come back by itself
            window?.close()
            if !known { Self.inform("“\(archive.lastPathComponent)” was closed, but pdfmd still has the text that you did not save.", "It could not be told to give it up. The text is here again when you open the file.") }
            done(true)
        }
        if ready, server != nil, let pageURL { Self.tell(pageURL, "DELETE", "/api/mdz", ["discard": true], ended); return }
        let last = StudioServer(folder: nil, archive: archive)
        last.start(commandOverride: serveCommand, exited: { _ in }) { result in
            guard case .success(let url) = result else { last.stop(); ended(nil); return }
            Self.tell(url, "DELETE", "/api/mdz", ["discard": true]) { last.stop(); ended($0) }
        }
    }

    /// One request to a server of ours, at the address it said; the answer's JSON on the main thread, nil when there is none in time.
    private static func tell(_ server: URL, _ method: String, _ path: String, _ body: [String: Any]? = nil, _ done: @escaping ([String: Any]?) -> Void) {
        guard var request = request(server, path) else { done(nil); return }
        request.httpMethod = method
        request.timeoutInterval = saveWait
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        let session = URLSession(configuration: .ephemeral)
        session.dataTask(with: request) { data, _, _ in
            let answer = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
            DispatchQueue.main.async { done(answer) }
        }.resume()
        session.finishTasksAndInvalidate()
    }

    private static func request(_ server: URL, _ path: String) -> URLRequest? {
        guard var address = URLComponents(url: server, resolvingAgainstBaseURL: false) else { return nil }
        let token = address.queryItems?.first { $0.name == "t" }?.value ?? ""
        address.path = path; address.query = nil; address.fragment = nil
        guard let url = address.url else { return nil }
        var request = URLRequest(url: url)
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        return request
    }

    // MARK: a file of the archive for another app

    /// The system's mark that a file came from the net.
    enum DownloadMark { case none, data(Data), unknown }

    static func downloadMark(of file: URL) -> DownloadMark {
        let name = "com.apple.quarantine", size = getxattr(file.path, name, nil, 0, 0, 0)
        guard size >= 0 else { return errno == ENOATTR ? .none : .unknown }
        var room = [UInt8](repeating: 0, count: size)
        let read = getxattr(file.path, name, &room, size, 0, 0)
        return read == size ? .data(Data(room)) : .unknown
    }

    /// Files whose own app can run what is written in them. The older binary types say nothing about it in their name, so they are all here.
    static func canHoldMacros(_ file: URL) -> Bool {
        ["docm", "dotm", "xlsm", "xltm", "xlsb", "xlam", "pptm", "potm", "ppsm", "ppam", "sldm", "doc", "dot", "xls", "xlt", "xla", "xlw", "ppt", "pot", "pps", "ppa"].contains(file.pathExtension.lowercased())
    }

    /// Hands a file of the working folder over as what it is: a part of a file that may have come from the net. Not while the archive is protected; the server is asked, not the page.
    func handOver(_ file: URL) {
        guard let archive, let pageURL else { return }
        Self.tell(pageURL, "GET", "/api/mdz") { [weak self] answer in
            guard let self, !self.closed else { return }
            guard let held = answer?["protected"] as? Bool else { self.say("pdfmd's server does not answer now, so \(file.lastPathComponent) was not opened"); return }
            guard !held else { self.say("\(archive.lastPathComponent) is open to read only: choose Enable Editing first"); return }
            var opens = Self.isDocument(file) && !Self.canHoldMacros(file)
            switch self.mark {
            case .none: break
            case .unknown: opens = false
            case .data(let mark):
                if mark.withUnsafeBytes({ setxattr(file.path, "com.apple.quarantine", $0.baseAddress, mark.count, 0, 0) }) != 0 { opens = false }
            }
            self.openOutside(file, opens)
        }
    }

    // MARK: the next start

    /// At the start of the app, when it remembers an archive that was open as it ended: what pdfmd still has of it opens again, and the page says that the text is
    /// from last time. What this app did not have open (a browser's studio, another Colophon) is left alone. One that an old server still holds is asked about again.
    /// An answer that does not come leaves all of them for another start.
    static func reopenArchives(serveCommand: String? = nil, again: Int? = nil, _ done: @escaping () -> Void = {}) {
        let known = rememberedArchives
        guard !known.isEmpty else { done(); return }
        // The file that started the app may be one of them. pdfmd takes a folder for a moment to look into it, and the server that starts then would find it in use.
        if let starting = all.first(where: { $0.archive != nil && !$0.ready && $0.failure == nil }) {
            starting.whenReady { _ in reopenArchives(serveCommand: serveCommand, again: again, done) }
            return
        }
        let limit = Settings.number("studioServerTimeout"), more = again ?? Int(Settings.number("studioReopenTries"))
        DispatchQueue.global().async {
            let told = PdfmdTool.tell("--api GET /api/mdz/left", [], command: serveCommand, folder: FileManager.default.temporaryDirectory, timeout: limit > 0 ? limit : nil)
            let answer = PdfmdTool.json(told.said), left = (answer["left"] as? [[String: Any]])?.compactMap { $0["archive"] as? String }
            DispatchQueue.main.async {
                guard told.done, let left else { done(); return }
                let inUse = answer["open"] as? [String] ?? []
                var busy = false
                for path in known where !all.contains(where: { $0.archive?.path == path }) {
                    if left.contains(path) { open(archive: URL(fileURLWithPath: path), serveCommand: serveCommand) }
                    else if inUse.contains(path) { busy = true }
                    else { forgetArchive(URL(fileURLWithPath: path)) }
                }
                guard busy, more > 0 else { done(); return }
                DispatchQueue.main.asyncAfter(deadline: .now() + Settings.number("studioReopenDelaySeconds")) { reopenArchives(serveCommand: serveCommand, again: more - 1, done) }
            }
        }
    }

    // MARK: a copy for sharing

    /// The page has a copy for sharing ready: where it goes is asked here, and only the window can write there.
    func saveShared(_ proposed: String) {
        let name = (proposed as NSString).lastPathComponent
        guard !sharing, !name.isEmpty, let pageURL, var request = Self.request(pageURL, "/api/share") else { return }
        sharing = true
        pickShared(name, in: archive?.deletingLastPathComponent() ?? (unsaved ? nil : folder)) { [weak self] place in
            guard let self, !self.closed, let place else { self?.sharing = false; return }
            let failed = { (why: String) in self.sharing = false; Self.inform("“\(place.lastPathComponent)” was not saved.", why) }
            if Self.all.contains(where: { $0.archive.map { Self.same($0, place) } == true }) {
                failed("This file is open in Colophon, and the copy for sharing does not hold all of it. Choose another name."); return
            }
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
            // the system's download is for this account alone: a copy has the permissions of the file it replaces, else those of any new file here
            let empty = Darwin.open(beside.path, O_CREAT | O_EXCL | O_WRONLY, 0o666)
            guard empty >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            var about = stat()
            var mode: mode_t? = fstat(empty, &about) == 0 ? about.st_mode & 0o777 : nil
            Darwin.close(empty)
            if stat(place.path, &about) == 0 { mode = about.st_mode & 0o777 }
            try fm.removeItem(at: beside)
            try fm.moveItem(at: file, to: beside)
            if let mode { chmod(beside.path, mode) }          // some volumes know no permissions, and the copy is no worse for it
            guard rename(beside.path, place.path) == 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            return nil
        } catch {
            try? fm.removeItem(at: beside)
            return error.localizedDescription
        }
    }
}
