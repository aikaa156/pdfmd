import Cocoa
import WebKit

/// `pdfmdedit --smoke-mdz ../../scripts/pdfmd`: an .mdz in a studio window that is never shown, against the real `pdfmd --serve FILE.mdz`: somebody else's file
/// opens to read only, is edited and saved, another program's change makes a second copy and the window follows it, closing and quitting ask, a server that
/// dies is started again, what a crash left opens at the next start, and a copy for sharing goes where the panel says.
enum ArchiveSmoke {
    static func run(_ pdfmd: String) -> Never {
        NSApplication.shared.setActivationPolicy(.prohibited)
        WebStudioController.unthrottled = true
        var failures = 0
        func check(_ name: String, _ ok: Bool, _ detail: String = "") {
            print("\(ok ? "ok  " : "FAIL") \(name) \(ok ? "" : detail)")
            if !ok { failures += 1 }
        }
        let fm = FileManager.default, js = WebSmoke.js, long = Settings.number("studioServerTimeout") + 15
        let dir = fm.temporaryDirectory.appendingPathComponent("colophon-mdz-\(getpid())").resolvingSymlinksInPath()
        try! fm.createDirectory(at: dir.appendingPathComponent("made"), withIntermediateDirectories: true)
        for name in ["XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"] { setenv(name, dir.appendingPathComponent(name.lowercased()).path, 1) }          // never the real ones
        let script = URL(fileURLWithPath: pdfmd).standardizedFileURL.path
        guard fm.fileExists(atPath: script) else { print("FAIL no pdfmd at \(script)"); exit(2) }
        Settings.set("pdfmdCommand", "python3 '\(script)'")
        defer { try? fm.removeItem(at: dir) }

        @discardableResult func shell(_ words: [String], in folder: URL? = nil) -> String {
            let p = Process(), out = Pipe()
            p.executableURL = URL(fileURLWithPath: words[0]); p.arguments = Array(words.dropFirst()); p.currentDirectoryURL = folder ?? dir
            p.standardOutput = out; p.standardError = FileHandle.nullDevice
            guard (try? p.run()) != nil else { return "" }
            let data = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            return String(decoding: data, as: UTF8.self)
        }
        func pack(_ file: URL, _ text: String) {              // as another program writes it
            try! text.write(to: dir.appendingPathComponent("made/report.md"), atomically: true, encoding: .utf8)
            let new = dir.appendingPathComponent("made/new.zip")
            shell(["/usr/bin/zip", "-q", new.path, "report.md"], in: dir.appendingPathComponent("made"))
            guard rename(new.path, file.path) == 0 else { print("FAIL cannot make \(file.lastPathComponent)"); exit(1) }
        }
        func inside(_ file: URL) -> String { shell(["/usr/bin/unzip", "-p", file.path, "report.md"]) }
        func text(_ c: WebStudioController) -> String { js(c, "window.__app.editor.getText()") as? String ?? "" }
        func bar(_ c: WebStudioController) -> String { js(c, "document.querySelector('#mdzBar').hidden ? '' : document.querySelector('#mdzBar').textContent") as? String ?? "" }
        func press(_ c: WebStudioController, _ label: String) { _ = js(c, "[...document.querySelectorAll('#mdzBar button')].find(b => b.textContent === \(JSONEncoder.quoted(label)))?.click(); 0") }
        func type(_ c: WebStudioController, _ words: String) { _ = js(c, "window.__app.editor.setSelection(0); window.__app.editor.replaceSelection(\(JSONEncoder.quoted(words)), false); 0") }
        let docs = NSDocumentController.shared as! DocController
        var openError: Error?
        /// Through the door that File > Open, Finder, a dropped file, Open Recent and the command line share.
        func opened(_ file: URL) -> WebStudioController? {
            docs.openDocument(withContentsOf: file, display: true) { _, _, error in openError = error }
            guard let c = WebStudioController.all.first(where: { $0.archive.map { WebStudioController.same($0, file) } == true }) else { return nil }
            _ = PDFSmoke.wait(long) { c.ready || c.closed }
            return c
        }
        func edit(_ c: WebStudioController, _ words: String) {
            if bar(c).contains("Enable Editing") { press(c, "Enable Editing"); _ = PDFSmoke.wait(8) { !bar(c).contains("Enable Editing") } }
            type(c, words)
            _ = PDFSmoke.wait(8) { c.window?.isDocumentEdited == true }
        }
        func inFolder(_ c: WebStudioController, _ words: String) -> Bool {
            PDFSmoke.wait(8) { c.folder.flatMap { try? String(contentsOf: $0.appendingPathComponent("report.md"), encoding: .utf8) }?.contains(words) == true }
        }
        func kill9(_ c: WebStudioController) {          // no way out for the server, as in a crash
            guard let top = c.server?.lastPid else { return }
            func below(_ pid: pid_t) -> [pid_t] { shell(["/usr/bin/pgrep", "-P", String(pid)]).split(whereSeparator: \.isNewline).compactMap { pid_t($0) }.flatMap { below($0) + [$0] } }
            for pid in below(top) + [top] { kill(pid, SIGKILL) }
        }
        func folders() -> [String] { ((try? fm.contentsOfDirectory(atPath: dir.appendingPathComponent("xdg_data_home/pdfmd/studio/mdz").path)) ?? []).filter { !$0.hasPrefix(".") } }

        // opening
        let file = dir.appendingPathComponent("report.mdz")
        pack(file, "# Hi\n\ntext\n")
        guard let c = opened(file), c.ready, let working = c.folder else { print("FAIL the archive did not open: \(WebStudioController.informed)"); exit(1) }
        check("an .mdz opens a studio window, and is no document", text(c) == "# Hi\n\ntext\n" && docs.documents.isEmpty && (openError as? CocoaError)?.code == .userCancelled, text(c))
        check("the window has the file's name and icon", c.window?.title == "report.mdz" && c.window?.representedURL == file, "\(c.window?.title ?? "") \(c.window?.representedURL?.path ?? "")")
        check("Open Recent has the file, nothing has its working folder", docs.noted.map(\.path) == [file.path] && working.path.contains("/studio/mdz/") && Settings.store.string(forKey: "studioLastFolder") == nil, "\(docs.noted) \(working.path)")
        check("it is remembered while it is open", WebStudioController.rememberedArchives == [file.path], "\(WebStudioController.rememberedArchives)")
        check("somebody else's file is open to read only", bar(c).contains("Enable Editing") && c.window?.isDocumentEdited == false, bar(c))
        let link = dir.appendingPathComponent("other name.mdz")
        try! fm.createSymbolicLink(at: link, withDestinationURL: file)
        check("the same file again is the same window", opened(link) === c && opened(file) === c && WebStudioController.all.count == 1)
        check("Switch to Plain Text is not for it", !AppDelegate.maySwitch(c.window) && AppDelegate.maySwitch(nil))

        // editing and saving
        edit(c, "Mine. ")
        check("typing makes the window unsaved, and the file stays as it was", inFolder(c, "Mine. ") && c.window?.isDocumentEdited == true && inside(file) == "# Hi\n\ntext\n", bar(c))
        c.saveDocument(nil)
        check("Save writes the file", PDFSmoke.wait(15) { inside(file).hasPrefix("Mine. ") && c.window?.isDocumentEdited == false }, inside(file))
        pack(file, "# Theirs\n")
        edit(c, "More. ")
        c.saveDocument(nil)
        check("after another program's change a save makes a second copy, and the window goes on with it", PDFSmoke.wait(15) { c.archive?.lastPathComponent != "report.mdz" }, "\(c.archive?.path ?? "") \(bar(c))")
        let copy = c.archive ?? file
        check("... beside the first, which stays the other program's", inside(file) == "# Theirs\n" && inside(copy).hasPrefix("More. Mine. ") && copy.deletingLastPathComponent().path == dir.path, copy.path)
        check("... in the title, the icon, Open Recent and what is remembered", c.window?.title == copy.lastPathComponent && c.window?.representedURL?.path == copy.path && docs.noted.last?.path == copy.path && WebStudioController.rememberedArchives == [copy.path],
              "\(c.window?.title ?? "") \(docs.noted) \(WebStudioController.rememberedArchives)")

        // closing
        edit(c, "Again. ")
        c.quitAnswer = .cancel
        check("closing asks, and Cancel keeps the window", !c.windowShouldClose(c.window!) && PDFSmoke.wait(long) { !c.settling } && !c.closed)
        c.quitAnswer = .save
        _ = c.windowShouldClose(c.window!)
        check("Save writes the file and closes", PDFSmoke.wait(long) { c.closed } && inside(copy).hasPrefix("Again. More. "), inside(copy))
        check("... and nothing is left of it", WebStudioController.rememberedArchives.isEmpty && PDFSmoke.wait(8) { folders().isEmpty }, "\(folders())")
        let d = opened(copy)!
        check("a file that was saved here opens for editing", !bar(d).contains("Enable Editing"), bar(d))
        _ = d.windowShouldClose(d.window!)
        check("without a change it closes without a question", PDFSmoke.wait(long) { d.closed } && folders().isEmpty && d.quitAnswer == nil, "\(folders())")
        let e = opened(copy)!
        edit(e, "Not wanted. ")
        e.quitAnswer = .discard
        _ = e.windowShouldClose(e.window!)
        check("Don't Save closes and leaves the file as it was", PDFSmoke.wait(long) { e.closed } && inside(copy).hasPrefix("Again. ") && folders().isEmpty && WebStudioController.rememberedArchives.isEmpty, inside(copy))

        // a git repository in the working folder stays
        let g = opened(copy)!
        shell(["/usr/bin/git", "init", "-q", g.folder!.path])
        _ = g.windowShouldClose(g.window!)
        check("a folder with a git repository stays, and the person is told where", PDFSmoke.wait(long) { g.closed } && WebStudioController.informed.last?.contains("git repository") == true && WebStudioController.informed.last?.contains("/studio/mdz/") == true, "\(WebStudioController.informed)")

        // quitting
        let second = dir.appendingPathComponent("second.mdz")
        pack(second, "# Second\n")
        let h = opened(copy)!, i = opened(second)!
        edit(h, "Kept at the quit. "); edit(i, "Second change. ")
        h.quitAnswer = .save; i.quitAnswer = .cancel
        var leaves: Bool?
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("quitting asks each window, and Cancel keeps Colophon", PDFSmoke.wait(2 * long) { leaves != nil } && leaves == false && h.closed && !i.closed && inside(copy).hasPrefix("Kept at the quit. "))
        i.quitAnswer = .discard; leaves = nil
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("... and Don't Save lets it go", PDFSmoke.wait(long) { leaves != nil } && leaves == true && i.closed && inside(second) == "# Second\n")

        // the server dies while the window is open
        let k = opened(copy)!, page = k.web
        edit(k, "Before the crash. ")
        _ = inFolder(k, "Before the crash. ")
        _ = js(k, "window.__app.settings.autosaveDelayMs = '0'; 0")
        type(k, "Only in the window. ")
        kill9(k)
        check("a server that dies is started again on the file", PDFSmoke.wait(long) { k.ready && k.web !== page || k.failure != nil } && k.failure == nil && k.archive?.path == copy.path, k.failure ?? "")
        check("... with everything that was typed", text(k).hasPrefix("Only in the window. Before the crash. ") && PDFSmoke.wait(8) { k.window?.isDocumentEdited == true }, text(k))
        k.saveDocument(nil)
        check("... and Save writes it", PDFSmoke.wait(15) { inside(copy).hasPrefix("Only in the window. Before the crash. ") }, inside(copy))

        // a page that does not answer
        edit(k, "Hung. ")
        _ = inFolder(k, "Hung. ")
        Settings.set("studioSaveTimeout", 1)
        _ = js(k, "window.appSettle = () => new Promise(() => {}); 0")
        _ = k.windowShouldClose(k.window!)
        check("a page that does not answer: the window closes and the text is kept", PDFSmoke.wait(10) { k.closed } && folders().count == 2 && WebStudioController.rememberedArchives == [copy.path] && WebStudioController.informed.last?.contains("did not answer") == true, "\(folders()) \(WebStudioController.informed)")
        Settings.set("studioSaveTimeout", nil)

        // the next start
        let stop = PDFSmoke.wait(10) { shell(["/usr/bin/pgrep", "-f", copy.path]).isEmpty }
        try! fm.moveItem(at: copy, to: dir.appendingPathComponent("moved.mdz"))
        var asked = false
        WebStudioController.reopenArchives { asked = true }
        let back = { WebStudioController.all.first }
        check("the next start opens what was left, though its file is gone", stop && PDFSmoke.wait(long) { asked } && PDFSmoke.wait(long) { back()?.ready == true } && back().map(text)?.hasPrefix("Hung. ") == true, "\(stop) \(asked) \(WebStudioController.informed.last ?? "")")
        if let m = back() {
            m.quitAnswer = .save
            _ = m.windowShouldClose(m.window!)
            check("... and Save writes the file again", PDFSmoke.wait(long) { m.closed } && inside(copy).hasPrefix("Hung. "), inside(copy))
        }
        let r = opened(second)!
        edit(r, "Left behind. "); _ = inFolder(r, "Left behind. ")
        r.window?.close()                                    // without a question, as when the app ends
        _ = PDFSmoke.wait(10) { shell(["/usr/bin/pgrep", "-f", second.path]).isEmpty }
        asked = false
        let heard = WebStudioController.informed.count, s = WebStudioController.open(archive: second)          // a double click on that file starts the app
        WebStudioController.reopenArchives { asked = true }
        check("a start by a double click on such a file opens it once", PDFSmoke.wait(long) { asked && (s.ready || s.closed) } && WebStudioController.all.count == 1 && text(s).hasPrefix("Left behind. ") && WebStudioController.informed.count == heard, "\(WebStudioController.informed.last ?? "")")
        s.quitAnswer = .discard
        _ = s.windowShouldClose(s.window!); _ = PDFSmoke.wait(long) { s.closed }
        asked = false
        let before = Date()
        WebStudioController.reopenArchives { asked = true }
        check("a start that remembers none asks pdfmd nothing", asked && Date().timeIntervalSince(before) < 0.1)
        Settings.store.set([second.path], forKey: "studioArchives"); asked = false
        WebStudioController.reopenArchives { asked = true }
        check("one that was closed with nothing in it is forgotten", PDFSmoke.wait(long) { asked } && WebStudioController.all.isEmpty && WebStudioController.rememberedArchives.isEmpty)

        // refused
        let broken = dir.appendingPathComponent("broken.mdz")
        try! Data("no archive".utf8).write(to: broken)
        let told = WebStudioController.informed.count
        let n = opened(broken)
        check("a file that is no archive is refused with pdfmd's own sentence, and leaves no window", n?.closed == true && WebStudioController.informed.count == told + 1 && WebStudioController.informed.last?.hasPrefix("“broken.mdz” was not opened.\n") == true
              && WebStudioController.informed.last?.contains("broken.mdz:") == true && WebStudioController.informed.last?.contains("status") == false && WebStudioController.all.isEmpty && docs.noted.last?.lastPathComponent != "broken.mdz", WebStudioController.informed.last ?? "")
        let old = dir.appendingPathComponent("old")
        try! "#!/bin/sh\necho pdfmd 3.36.17\n".write(to: old, atomically: true, encoding: .utf8)
        let o = WebStudioController.open(archive: second, serveCommand: "sh '\(old.path)'")
        check("a pdfmd that is too old is named, with the version that is needed", PDFSmoke.wait(long) { o.closed } && WebStudioController.informed.last?.contains("3.36.17") == true && WebStudioController.informed.last?.contains("3.36.18") == true, WebStudioController.informed.last ?? "")

        // a copy for sharing: a stand-in answers GET /api/share, and only with the token
        let standIn = dir.appendingPathComponent("share.py")
        try! """
        import http.server, sys
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                good = self.path == "/api/share" and self.headers.get("Authorization") == "Bearer secret"
                body = b"the copy" if good else b'{"error": "there is no copy"}'
                self.send_response(200 if good else 404); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass
        s = http.server.HTTPServer(("127.0.0.1", 0), H); print(s.server_address[1], flush=True); s.serve_forever()
        """.write(to: standIn, atomically: true, encoding: .utf8)
        let p = Process(), said = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/env"); p.arguments = ["python3", standIn.path]; p.standardOutput = said
        try! p.run()
        let port = String(decoding: said.fileHandleForReading.availableData, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        let q = opened(second)!, own = q.pageURL
        let post = { _ = js(q, "webkit.messageHandlers.colophon.postMessage({type: 'shared', name: '../second (shared).mdz'}); 0") }
        var proposed = "", first: URL?, place: URL?
        q.shareAnswer = { proposed = $0; first = $1; return place }
        post()
        check("the panel proposes the name, where the .mdz lies", PDFSmoke.wait(5) { !proposed.isEmpty && !q.sharing } && proposed == "second (shared).mdz" && first?.path == dir.path, "\(proposed) \(first?.path ?? "")")
        let shared = dir.appendingPathComponent("made/for you.mdz")
        try! Data("an old one".utf8).write(to: shared)
        place = shared
        q.pageURL = URL(string: "http://127.0.0.1:\(port)/?t=wrong"); post()
        check("a copy that the server does not give is said, and the old file stays", PDFSmoke.wait(8) { WebStudioController.informed.last?.contains("there is no copy") == true } && (try? String(contentsOf: shared, encoding: .utf8)) == "an old one", WebStudioController.informed.last ?? "")
        q.pageURL = URL(string: "http://127.0.0.1:\(port)/?t=secret"); post()
        check("the copy goes to the chosen place", PDFSmoke.wait(8) { (try? String(contentsOf: shared, encoding: .utf8)) == "the copy" })
        check("... the page says so, and nothing else is left there", PDFSmoke.wait(5) { q.window?.subtitle == "Saved for you.mdz" } && (try? fm.contentsOfDirectory(atPath: shared.deletingLastPathComponent().path))?.contains { $0.hasPrefix(".colophon") } == false)
        place = second; post()
        check("never over a file that is open", PDFSmoke.wait(5) { WebStudioController.informed.last?.contains("is open in Colophon") == true } && inside(second) == "# Second\n")
        place = dir.appendingPathComponent("no such folder/x.mdz"); post()
        check("a place that cannot be written is said", PDFSmoke.wait(8) { WebStudioController.informed.last?.contains("“x.mdz” was not saved.") == true }, WebStudioController.informed.last ?? "")
        p.terminate()
        q.pageURL = own
        check("no window was shown", !NSApp.windows.contains(where: \.isVisible))
        _ = q.windowShouldClose(q.window!)
        _ = PDFSmoke.wait(long) { q.closed }
        WebSmoke.spin(0.5)
        print(failures == 0 ? "MDZ SMOKE: all ok" : "MDZ SMOKE: \(failures) failed")
        try? fm.removeItem(at: dir)
        exit(failures == 0 ? 0 : 1)
    }
}
