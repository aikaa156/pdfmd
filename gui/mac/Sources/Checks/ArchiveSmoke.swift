import Cocoa
import WebKit

/// `pdfmdedit --smoke-mdz ../../scripts/pdfmd`: an .mdz in a studio window that is never shown, against the real `pdfmd --serve FILE.mdz`: somebody else's file
/// opens to read only, is edited and saved, another program's change makes a second copy and the window follows it, closing and quitting ask, a server that
/// dies is started again, what a crash left opens at the next start, and a copy for sharing goes where the panel says. It always ends with a line that starts
/// with MDZ SMOKE, also when it is stopped: by a signal, or by itself after `--limit SECONDS` (300).
enum ArchiveSmoke {
    static func run(_ pdfmd: String) -> Never {
        NSApplication.shared.setActivationPolicy(.prohibited)
        WebStudioController.unthrottled = true
        var failures = 0, last = "the start"
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("colophon-mdz-\(getpid())").resolvingSymlinksInPath()
        func finish(_ why: String? = nil) -> Never {
            if let why { print("FAIL \(why), after: \(last)"); failures += 1 }
            print(failures == 0 ? "MDZ SMOKE: all ok" : "MDZ SMOKE: \(failures) failed")
            try? FileManager.default.removeItem(at: dir)
            exit(failures == 0 ? 0 : 1)
        }
        let given = CommandLine.arguments, limit = given.firstIndex(of: "--limit").flatMap { $0 + 1 < given.count ? Double(given[$0 + 1]) : nil } ?? 300
        DispatchQueue.global().asyncAfter(deadline: .now() + limit) { finish("stopped by itself: it took more than \(Int(limit)) s") }
        let stops = [SIGTERM, SIGINT, SIGHUP].map { number -> DispatchSourceSignal in
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .global())
            source.setEventHandler { finish("stopped by signal \(number)") }
            source.resume()
            return source
        }
        defer { _ = stops }
        func check(_ name: String, _ ok: Bool, _ detail: String = "") {
            print("\(ok ? "ok  " : "FAIL") \(name) \(ok ? "" : detail)")
            if !ok { failures += 1 }
            last = name
        }
        let fm = FileManager.default, js = WebSmoke.js, long = Settings.number("studioServerTimeout") + 15
        try! fm.createDirectory(at: dir.appendingPathComponent("made"), withIntermediateDirectories: true)
        for name in ["XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"] { setenv(name, dir.appendingPathComponent(name.lowercased()).path, 1) }          // never the real ones
        let script = URL(fileURLWithPath: pdfmd).standardizedFileURL.path
        guard fm.fileExists(atPath: script) else { finish("no pdfmd at \(script)") }
        Settings.set("pdfmdCommand", "python3 '\(script)'")

        @discardableResult func shell(_ words: [String], in folder: URL? = nil) -> String {
            let p = Process(), out = Pipe()
            p.executableURL = URL(fileURLWithPath: words[0]); p.arguments = Array(words.dropFirst()); p.currentDirectoryURL = folder ?? dir
            p.standardOutput = out; p.standardError = FileHandle.nullDevice; p.standardInput = FileHandle.nullDevice
            guard (try? p.run()) != nil else { return "" }
            let data = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            return String(decoding: data, as: UTF8.self)
        }
        func pack(_ file: URL, _ text: String, more: [String] = []) {              // as another program writes it
            try! text.write(to: dir.appendingPathComponent("made/report.md"), atomically: true, encoding: .utf8)
            for name in more { try! Data("PK\u{0}\(name)".utf8).write(to: dir.appendingPathComponent("made/" + name)) }
            let new = dir.appendingPathComponent("made/new.zip")
            shell(["/usr/bin/zip", "-q", new.path, "report.md"] + more, in: dir.appendingPathComponent("made"))
            guard rename(new.path, file.path) == 0 else { finish("cannot make \(file.lastPathComponent)") }
        }
        func inside(_ file: URL) -> String { shell(["/usr/bin/unzip", "-p", file.path, "report.md"]) }
        func text(_ c: WebStudioController) -> String { js(c, "window.__app.editor.getText()") as? String ?? "" }
        func bar(_ c: WebStudioController) -> String { js(c, "document.querySelector('#mdzBar').hidden ? '' : document.querySelector('#mdzBar').textContent") as? String ?? "" }
        func press(_ c: WebStudioController, _ label: String) { _ = js(c, "[...document.querySelectorAll('#mdzBar button')].find(b => b.textContent === \(JSONEncoder.quoted(label)))?.click(); 0") }
        func type(_ c: WebStudioController, _ words: String) { _ = js(c, "window.__app.editor.setSelection(0); window.__app.editor.replaceSelection(\(JSONEncoder.quoted(words)), false); 0") }
        let docs = NSDocumentController.shared as! DocController
        var openError: Error?
        /// Through the door that File > Open, Finder, a dropped file, Open Recent and the command line share.
        func opened(_ file: URL) -> WebStudioController {
            docs.openDocument(withContentsOf: file, display: true) { _, _, error in openError = error }
            guard let c = WebStudioController.all.first(where: { $0.archive.map { WebStudioController.same($0, file) } == true }) else { finish("no window for \(file.lastPathComponent)") }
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
        let c = opened(file)
        guard c.ready, let working = c.folder else { finish("the archive did not open: \(WebStudioController.informed)") }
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
        let d = opened(copy)
        check("a file that was saved here opens for editing", !bar(d).contains("Enable Editing"), bar(d))
        _ = d.windowShouldClose(d.window!)
        check("without a change it closes without a question", PDFSmoke.wait(long) { d.closed } && folders().isEmpty && d.quitAnswer == nil, "\(folders())")
        let e = opened(copy)
        edit(e, "Not wanted. ")
        e.quitAnswer = .discard
        _ = e.windowShouldClose(e.window!)
        check("Don't Save closes and leaves the file as it was", PDFSmoke.wait(long) { e.closed } && inside(copy).hasPrefix("Again. ") && folders().isEmpty && WebStudioController.rememberedArchives.isEmpty, inside(copy))

        // a git repository in the working folder stays
        let g = opened(copy)
        shell(["/usr/bin/git", "init", "-q", g.folder!.path])
        _ = g.windowShouldClose(g.window!)
        check("a folder with a git repository stays, and the person is told where", PDFSmoke.wait(long) { g.closed } && WebStudioController.informed.last?.contains("git repository") == true && WebStudioController.informed.last?.contains("/studio/mdz/") == true, "\(WebStudioController.informed)")

        // quitting
        let second = dir.appendingPathComponent("second.mdz")
        pack(second, "# Second\n")
        var h = opened(copy), i = opened(second)
        edit(h, "Kept at the quit. "); edit(i, "Second change. ")
        var leaves: Bool?
        for (one, words) in [(h, "Kept at the quit. "), (i, "Second change. ")] {          // whichever is asked first
            h.quitAnswer = .discard; i.quitAnswer = .discard; one.quitAnswer = .cancel; leaves = nil
            WebStudioController.reviewBeforeQuit { leaves = $0 }
            check("quitting: a Cancel at one window leaves every window as it was", PDFSmoke.wait(2 * long) { leaves != nil } && leaves == false && !h.closed && !i.closed && text(one).hasPrefix(words)
                  && js(h, "document.body.inert") as? Bool == false && js(i, "document.body.inert") as? Bool == false && folders().count == 3, "\(h.closed) \(i.closed) \(folders().count)")
        }
        if h.closed { h = opened(copy); edit(h, "Kept at the quit. ") }
        if i.closed { i = opened(second); edit(i, "Second change. ") }
        h.quitAnswer = .save; i.quitAnswer = .discard; leaves = nil
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("... and when each lets it go, Save has written and Don't Save has not", PDFSmoke.wait(long) { leaves != nil } && leaves == true && h.closed && i.closed && inside(copy).hasPrefix("Kept at the quit. ") && inside(second) == "# Second\n")

        // the server dies while the window is open
        let k = opened(copy), page = k.web
        edit(k, "Before the crash. ")
        _ = inFolder(k, "Before the crash. ")
        _ = js(k, "window.__app.settings.autosaveDelayMs = '0'; 0")
        type(k, "Only in the window. ")
        kill9(k)
        check("a server that dies is started again on the file", PDFSmoke.wait(long) { k.ready && k.web !== page || k.failure != nil } && k.failure == nil && k.archive?.path == copy.path, k.failure ?? "")
        check("... with everything that was typed", text(k).hasPrefix("Only in the window. Before the crash. ") && PDFSmoke.wait(8) { k.window?.isDocumentEdited == true }, text(k))
        k.saveDocument(nil)
        check("... and Save writes it", PDFSmoke.wait(15) { inside(copy).hasPrefix("Only in the window. Before the crash. ") }, inside(copy))

        // a page that does not answer (the stand-in keeps its promise in reach: WebKit answers with an error for one that is collected)
        edit(k, "Hung. ")
        _ = inFolder(k, "Hung. ")
        Settings.set("studioSaveTimeout", 1)
        _ = js(k, "window.appSettle = () => new Promise(r => { (window.never ||= []).push(r); }); 0")
        var stuck = 0
        k.stuckAnswer = { stuck += 1; return false }
        _ = k.windowShouldClose(k.window!)
        check("a page that does not answer and had changes: the person is asked, and Keep Open keeps the window", PDFSmoke.wait(5) { stuck == 1 && !k.settling } && !k.closed && WebStudioController.asked.last?.contains("does not answer") == true, "\(stuck) \(k.closed)")
        if !k.closed {
            k.stuckAnswer = { true }
            _ = k.windowShouldClose(k.window!)
        }
        check("... Close Anyway closes it, and what reached pdfmd is kept", PDFSmoke.wait(10) { k.closed } && folders().count == 2 && WebStudioController.rememberedArchives == [copy.path], "\(folders())")
        let quiet = opened(second)
        _ = js(quiet, "window.appSettle = () => new Promise(r => { (window.never ||= []).push(r); }); 0")
        _ = quiet.windowShouldClose(quiet.window!)
        check("... and one without changes closes without a question", PDFSmoke.wait(10) { quiet.closed } && quiet.stuckAnswer == nil && WebStudioController.informed.last?.contains("did not answer") == true)
        WebStudioController.reopenArchives()          // forgets that one, which pdfmd has taken away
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
        let r = opened(second)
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

        // what the page did not know when it said that there is nothing to save
        func mine(_ name: String, _ words: String, more: [String] = []) -> (WebStudioController, URL) {
            let file = dir.appendingPathComponent(name)
            pack(file, "# \(name)\n", more: more)
            let c = opened(file)
            edit(c, words); _ = inFolder(c, words)
            return (c, file)
        }
        let (t1, late) = mine("late.mdz", "First. ")
        t1.saveDocument(nil); _ = PDFSmoke.wait(15) { inside(late).hasPrefix("First. ") && t1.window?.isDocumentEdited == false }
        _ = js(t1, "window.appSettle = async () => { await 0; window.__app.settings.autosaveDelayMs = '0'; window.__app.editor.setSelection(0); setTimeout(() => window.__app.editor.replaceSelection('Late. ', false)); return false; }; 0")
        WebStudioController.asked = []; t1.quitAnswer = .cancel
        // the words arrive between the question whether anything is unsaved and the closing
        _ = js(t1, "{ const close = window.appCloseArchive; window.appCloseArchive = async d => { await new Promise(r => setTimeout(r, 200)); return close(d); } } 0")
        _ = t1.windowShouldClose(t1.window!)
        check("words typed at the last moment: the usual question comes, and Cancel keeps them", PDFSmoke.wait(10) { !WebStudioController.asked.isEmpty && !t1.settling || t1.closed } && !t1.closed && text(t1).hasPrefix("Late. ") && js(t1, "document.body.inert") as? Bool == false, "\(t1.closed) \(WebStudioController.asked)")
        t1.window?.close()
        let (t2, gone) = mine("gone.mdz", "Mine. ")
        t2.saveDocument(nil); _ = PDFSmoke.wait(15) { inside(gone).hasPrefix("Mine. ") && t2.window?.isDocumentEdited == false }
        _ = js(t2, "window.appSettle = async () => false; window.appDirty = () => false; 0")
        try! fm.removeItem(at: gone)
        WebStudioController.asked = []; t2.quitAnswer = .save
        _ = t2.windowShouldClose(t2.window!)
        check("a file that is gone: the question says so, and its Write It Again writes it", PDFSmoke.wait(15) { t2.closed } && inside(gone).hasPrefix("Mine. ") && WebStudioController.asked.first?.contains("not on the disk") == true && WebStudioController.asked.first?.contains("Write It Again") == true, "\(t2.closed) \(WebStudioController.asked)")

        // a save that never answers
        Settings.set("studioSaveTimeout", 1)
        let (t3, _) = mine("slow.mdz", "Slow. ")
        _ = js(t3, "window.appSaveAll = () => new Promise(r => { (window.never ||= []).push(r); }); 0")
        t3.quitAnswer = .save; stuck = 0
        t3.stuckAnswer = { stuck += 1; return stuck > 1 }
        _ = t3.windowShouldClose(t3.window!); WebSmoke.spin(1.5)
        let first3 = stuck
        _ = t3.windowShouldClose(t3.window!); WebSmoke.spin(0.3)
        let kept3 = !t3.closed && t3.settling
        if !t3.closed { _ = t3.windowShouldClose(t3.window!) }
        check("a save that never answers: a second close asks, Keep Waiting waits, Close Anyway closes", first3 == 0 && kept3 && stuck == 2 && PDFSmoke.wait(3) { t3.closed }, "\(first3) \(kept3) \(stuck) \(t3.closed)")
        t3.window?.close()
        let (t4, _) = mine("slower.mdz", "Slow. ")
        _ = js(t4, "window.appSaveAll = () => new Promise(r => { (window.never ||= []).push(r); }); 0")
        t4.quitAnswer = .save; stuck = 0; leaves = nil
        t4.stuckAnswer = { stuck += 1; return stuck > 1 }
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("... and quitting asks by itself, so Colophon can always be left", PDFSmoke.wait(8) { leaves != nil } && leaves == true && stuck == 2 && t4.closed, "\(stuck) \(leaves.map(String.init) ?? "nil")")
        t4.window?.close()
        Settings.set("studioSaveTimeout", nil)

        // a closed window is let go, also when the page still owes an answer
        func letGo(_ hung: String?) -> Bool {
            weak var gone: WebStudioController?
            autoreleasepool {
                let (c, _) = mine("held by \(hung ?? "nothing").mdz", "Slow. ")
                gone = c
                if let hung { _ = js(c, "window.\(hung) = () => new Promise(r => { (window.never ||= []).push(r); }); 0") }
                c.quitAnswer = hung == "appSaveAll" ? .save : .discard
                c.stuckAnswer = { true }
                _ = c.windowShouldClose(c.window!); WebSmoke.spin(1.3)
                if !c.closed { _ = c.windowShouldClose(c.window!) }
                _ = PDFSmoke.wait(5) { c.closed }
            }
            return PDFSmoke.wait(5) { gone == nil }
        }
        Settings.set("studioSaveTimeout", 1)
        let freed = letGo(nil), kept = ["appSettle", "appSaveAll", "appCloseArchive"].filter { !letGo($0) }
        Settings.set("studioSaveTimeout", nil)
        check("a window closed over a page that never answers is let go like any other", freed && kept.isEmpty, "\(freed) \(kept)")

        // a server that has stopped
        let (t5, again) = mine("again.mdz", "Before. ")
        kill9(t5)
        let restarts = PDFSmoke.wait(5) { t5.restarting }
        t5.quitAnswer = .save
        _ = t5.windowShouldClose(t5.window!)
        check("closing while the server is started again waits for it, and Save saves", restarts && PDFSmoke.wait(long) { t5.closed } && inside(again).hasPrefix("Before. "), "\(restarts) \(t5.closed) \(WebStudioController.informed.last ?? "")")
        t5.window?.close()
        Settings.set("studioRestartLimit", 0)
        /// Whether pdfmd still has unsaved text of the file; nil: it gave no list, which says nothing.
        func waits(_ file: URL) -> Bool? {
            let told = PdfmdTool.tell("--api GET /api/mdz/left", [])
            guard told.done, let left = PdfmdTool.json(told.said)["left"] as? [[String: Any]] else { return nil }
            return left.contains { ($0["archive"] as? String).map { URL(fileURLWithPath: $0).lastPathComponent } == file.lastPathComponent }
        }
        for fails in [false, true] {
            let (t6, dead) = mine(fails ? "kept.mdz" : "dead.mdz", "Unwanted. ")
            kill9(t6)
            _ = PDFSmoke.wait(8) { t6.failure != nil }
            if fails { Settings.set("pdfmdCommand", "false") }
            let heard = WebStudioController.informed.count
            t6.quitAnswer = .discard
            _ = t6.windowShouldClose(t6.window!)
            let closed = PDFSmoke.wait(long) { t6.closed }
            Settings.set("pdfmdCommand", "python3 '\(script)'")
            if fails { check("... and where pdfmd cannot do it the person is told that the text is still there", closed && waits(dead) == true && WebStudioController.informed.count == heard + 1 && WebStudioController.informed.last?.contains("kept.mdz") == true, "\(WebStudioController.informed.last ?? "")") }
            else { check("Don't Save after the server has stopped for good really gives the text up", closed && waits(dead) == false && inside(dead) == "# dead.mdz\n" && WebStudioController.informed.count == heard && !WebStudioController.rememberedArchives.contains(dead.path), "\(closed) \(String(describing: waits(dead)))") }
        }
        Settings.set("studioRestartLimit", nil)

        // ... while the question is on the screen
        for choice in [WebStudioController.QuitChoice.save, .discard] {
            let (c, file) = mine(choice == .save ? "asked.mdz" : "asked too.mdz", "Asked. ")
            var died = false
            c.quitAnswer = choice
            c.duringQuestion = { kill9(c); died = PDFSmoke.wait(8) { c.restarting } }
            let heard = WebStudioController.informed.count
            _ = c.windowShouldClose(c.window!)
            let closed = PDFSmoke.wait(long) { c.closed }
            check("a server that dies while the question is there is waited for: \(choice == .save ? "Save saves" : "Don't Save gives the text up")", died && closed && inside(file).hasPrefix("Asked. ") == (choice == .save) && waits(file) == false
                  && WebStudioController.informed.count == heard, "\(died) \(closed) \(inside(file)) \(String(describing: waits(file))) \(WebStudioController.informed.dropFirst(heard))")
            c.window?.close()
        }

        // a pdfmd that starts only when the gate is open
        let gate = dir.appendingPathComponent("gate"), gated = dir.appendingPathComponent("gated")
        try! "#!/bin/sh\nif [ \"$1\" != --version ]; then while [ ! -e '\(gate.path)' ]; do sleep 0.05; done; fi\nexec python3 '\(script)' \"$@\"\n".write(to: gated, atomically: true, encoding: .utf8)
        func openGate() { fm.createFile(atPath: gate.path, contents: nil) }
        func shutGate() { try? fm.removeItem(at: gate) }
        func behindGate(_ name: String) -> (WebStudioController, URL) {
            let file = dir.appendingPathComponent(name)
            pack(file, "# \(name)\n")
            return (WebStudioController.open(archive: file, serveCommand: "sh '\(gated.path)'"), file)
        }

        // a second Close, or a Quit, while the window is busy: never without a word, and never with an untrue one
        openGate()
        let (t10, _) = behindGate("busy closing.mdz")
        _ = PDFSmoke.wait(long) { t10.ready }
        edit(t10, "Busy. "); _ = inFolder(t10, "Busy. ")
        _ = js(t10, "{ const save = window.appSaveAll; window.appSaveAll = async () => { await new Promise(r => { window.go = r; }); return { dirty: true }; }; } 0")
        t10.quitAnswer = .save; leaves = nil
        _ = t10.windowShouldClose(t10.window!)
        _ = PDFSmoke.wait(8) { js(t10, "!!window.go") as? Bool == true }
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("a Quit while a Close is still saving says why Colophon stays", PDFSmoke.wait(3) { leaves != nil } && leaves == false && t10.window?.subtitle.contains("still being saved") == true, t10.window?.subtitle ?? "")
        _ = js(t10, "window.go(); 0"); _ = PDFSmoke.wait(5) { !t10.settling }
        Settings.set("studioSaveTimeout", 1)
        shutGate(); kill9(t10); _ = PDFSmoke.wait(8) { t10.restarting }
        WebStudioController.asked = []; t10.stuckAnswer = { true }
        _ = t10.windowShouldClose(t10.window!); WebSmoke.spin(1.3)
        _ = t10.windowShouldClose(t10.window!)
        check("a wait for the server is not called a save", PDFSmoke.wait(3) { t10.closed } && WebStudioController.asked.last?.contains("started again") == true && WebStudioController.asked.last?.contains("still at it") == false, "\(WebStudioController.asked)")
        t10.window?.close()
        Settings.set("studioSaveTimeout", nil)

        // each wait counts from its own beginning
        openGate()
        let (t9, _) = behindGate("twice.mdz")
        _ = PDFSmoke.wait(long) { t9.ready }
        edit(t9, "Twice. "); _ = inFolder(t9, "Twice. ")
        Settings.set("studioSaveTimeout", 4)
        shutGate(); kill9(t9)
        let halted = PDFSmoke.wait(8) { t9.restarting }
        var began: Date?, questions: [Double] = []
        t9.quitAnswer = .save
        t9.duringQuestion = { _ = js(t9, "window.appSaveAll = () => new Promise(r => { (window.never ||= []).push(r); }); 0"); began = Date() }
        t9.stuckAnswer = { questions.append(began.map { Date().timeIntervalSince($0) } ?? -1); return questions.count > 1 }
        leaves = nil
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        WebSmoke.spin(1); openGate()
        let left = PDFSmoke.wait(20) { leaves != nil }
        check("a save after a restart gets its whole time before the question, and is asked about once at a time", halted && left && questions.count == 2 && questions.allSatisfy { $0 > 3.9 } && (questions.last ?? 0) > 7.9, "\(halted) \(left) \(questions)")
        t9.window?.close()
        Settings.set("studioSaveTimeout", nil)

        // quitting while one is still starting: what is typed in it before the others are done is asked about
        shutGate()
        let (starting, _) = behindGate("starting.mdz"), (other, others) = mine("other.mdz", "Other. ")
        _ = js(other, "{ const save = window.appSaveAll; window.appSaveAll = async () => { await new Promise(r => { window.go = r; }); return save(); }; } 0")
        other.quitAnswer = .save; starting.quitAnswer = .cancel; leaves = nil
        let begun = !starting.ready
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        _ = PDFSmoke.wait(8) { js(other, "!!window.go") as? Bool == true }
        openGate()
        _ = PDFSmoke.wait(long) { starting.ready }
        edit(starting, "Typed late. ")
        _ = js(other, "window.go(); 0")
        check("quitting: words typed in a window that was still starting are asked about, and Cancel keeps every window", PDFSmoke.wait(long) { leaves != nil } && begun && leaves == false && !starting.closed && !other.closed && text(starting).hasPrefix("Typed late. ")
              && js(other, "document.body.inert") as? Bool == false && js(starting, "document.body.inert") as? Bool == false && inside(others).hasPrefix("Other. "), "\(begun) \(leaves.map(String.init) ?? "nil") \(starting.closed) \(other.closed)")
        starting.window?.close(); other.window?.close()

        // nothing is given up for one while another can still say no
        let (giving, _) = mine("giving.mdz", "Given up. "), (refusing, _) = mine("refusing.mdz", "Known. ")
        refusing.saveDocument(nil); _ = PDFSmoke.wait(15) { refusing.window?.isDocumentEdited == false }
        _ = js(refusing, "{ window.appSettle = async () => false; const close = window.appCloseArchive; window.appCloseArchive = async d => { window.__app.settings.autosaveDelayMs = '0'; window.__app.editor.setSelection(0); window.__app.editor.replaceSelection('Late. ', false); return close(d); }; } 0")
        giving.quitAnswer = .discard; refusing.quitAnswer = .cancel; leaves = nil
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("quitting: a Cancel at a question that comes late still leaves the text that was given up", PDFSmoke.wait(long) { leaves != nil } && leaves == false && !giving.closed && !refusing.closed && text(giving).hasPrefix("Given up. ")
              && js(giving, "document.body.inert") as? Bool == false, "\(leaves.map(String.init) ?? "nil") \(giving.closed) \(refusing.closed)")
        giving.window?.close(); refusing.window?.close()

        // a folder's window that has answered is not typed in while another one is asked, and goes on after a Cancel
        let plain = dir.appendingPathComponent("plain folder")
        try! fm.createDirectory(at: plain, withIntermediateDirectories: true)
        try! "# Plain\n".write(to: plain.appendingPathComponent("report.md"), atomically: true, encoding: .utf8)
        let f = WebStudioController.open(folder: plain), (asks, _) = mine("asks.mdz", "Asked. ")
        _ = PDFSmoke.wait(long) { f.ready }
        var still: Bool?
        asks.quitAnswer = .cancel; asks.duringQuestion = { still = js(f, "document.body.inert") as? Bool }; leaves = nil
        WebStudioController.reviewBeforeQuit { leaves = $0 }
        check("quitting: a folder's window takes no more words once it has answered, and goes on after a Cancel", PDFSmoke.wait(long) { leaves != nil } && leaves == false && still == true
              && PDFSmoke.wait(3) { js(f, "document.body.inert") as? Bool == false }, "\(still.map(String.init) ?? "nil") \(leaves.map(String.init) ?? "nil")")
        f.window?.close(); asks.window?.close()

        // the next start, while the old server still has the file; and a file that some other window left
        let (t7, busy) = mine("busy.mdz", "Still open. "), (t8, foreign) = mine("not ours.mdz", "Not ours. ")
        t7.window?.close(); t8.window?.close()
        _ = PDFSmoke.wait(10) { waits(busy) == true && waits(foreign) == true }
        let holder = Process(), line = Pipe()
        holder.executableURL = URL(fileURLWithPath: "/usr/bin/env"); holder.arguments = ["python3", script, "--serve", busy.path]; holder.standardOutput = line; holder.standardError = FileHandle.nullDevice
        try! holder.run()
        _ = line.fileHandleForReading.availableData
        Settings.store.set([busy.path], forKey: "studioArchives"); asked = false
        Settings.set("studioReopenDelaySeconds", 0.5); Settings.set("studioReopenTries", 40)
        WebStudioController.reopenArchives { asked = true }
        WebSmoke.spin(2)
        let early = !asked && WebStudioController.rememberedArchives == [busy.path] && WebStudioController.all.isEmpty
        holder.terminate()
        check("an archive that an old server still has is not forgotten, and opens when it is free", early && PDFSmoke.wait(long) { asked && WebStudioController.all.first?.ready == true } && WebStudioController.all.first.map(text)?.hasPrefix("Still open. ") == true, "\(early) \(WebStudioController.rememberedArchives)")
        check("... and what this app did not have open is left alone", WebStudioController.all.count == 1 && !WebStudioController.all.contains { $0.archive?.path == foreign.path } && waits(foreign) == true)
        for one in WebStudioController.all { one.window?.close() }
        Settings.set("studioReopenDelaySeconds", nil); Settings.set("studioReopenTries", nil)

        // a file of the archive for another app
        let marked = dir.appendingPathComponent("marked.mdz"), mark = "0081;00000000;Safari;"
        pack(marked, "# Marked\n", more: ["letter.docx", "locked.docx", "old.xls", "old.xlw"])
        _ = setxattr(marked.path, "com.apple.quarantine", mark, mark.utf8.count, 0, 0)
        let v = opened(marked)
        var handed: [String] = []
        func markOf(_ file: URL) -> String { var room = [UInt8](repeating: 0, count: 200); let n = getxattr(file.path, "com.apple.quarantine", &room, room.count, 0, 0); return n < 0 ? "none" : String(decoding: room.prefix(n), as: UTF8.self) }
        v.openOutside = { handed.append("\($0.lastPathComponent) \($1 ? "opens" : "in the Finder") \(markOf($0))") }
        func hand(_ name: String) { _ = js(v, "webkit.messageHandlers.colophon.postMessage({type: 'openFile', path: '\(name)'}); 0"); _ = PDFSmoke.wait(3) { !handed.isEmpty } }
        hand("letter.docx")
        check("no file of a protected archive is handed to another app, whatever the page says", handed.isEmpty, "\(handed)")
        check("... with the reason", v.window?.subtitle.contains("Enable Editing first") == true, v.window?.subtitle ?? "")
        if let folder = v.folder { try! "written by another program\n".write(to: folder.appendingPathComponent("report.md"), atomically: true, encoding: .utf8) }
        _ = js(v, "document.querySelector('#toast').textContent = ''; 0")          // the sentence above is the same
        v.quitAnswer = .save
        _ = v.windowShouldClose(v.window!)
        check("Save of a protected archive whose folder another program changed says why it does nothing", PDFSmoke.wait(long) { !v.settling } && !v.closed && WebStudioController.asked.last?.contains("marked.mdz") == true
              && (js(v, "document.querySelector('#toast').hidden ? '' : document.querySelector('#toast').textContent") as? String)?.contains("Enable Editing first") == true, "\(v.closed) \(js(v, "document.querySelector('#toast').textContent") ?? "")")
        press(v, "Enable Editing"); _ = PDFSmoke.wait(8) { !bar(v).contains("Enable Editing") }
        let known = v.pageURL
        handed = []; v.pageURL = URL(string: "http://127.0.0.1:9/?t=x"); v.window?.subtitle = ""; hand("letter.docx")
        check("without an answer of the server nothing is handed over, and it is not blamed on the archive", handed.isEmpty && v.window?.subtitle.contains("does not answer") == true && v.window?.subtitle.contains("read only") == false, "\(handed) \(v.window?.subtitle ?? "")")
        v.pageURL = known
        handed = []; hand("letter.docx")
        check("a file handed over carries the archive's download mark", handed.count == 1 && handed[0].hasPrefix("letter.docx opens 0081;"), "\(handed)")
        if let locked = v.folder?.appendingPathComponent("locked.docx") { removexattr(locked.path, "com.apple.quarantine", 0); chmod(locked.path, 0o444) }
        handed = []; hand("locked.docx")
        check("... and one that cannot be marked is only shown", handed.count == 1 && handed[0].hasPrefix("locked.docx in the Finder"), "\(handed)")
        for old in ["old.xls", "old.xlw"] {          // the system calls both a document
            handed = []; hand(old)
            check("... as is one that can hold macros: \(old)", WebStudioController.isDocument(URL(fileURLWithPath: old)) && handed.count == 1 && handed[0].hasPrefix("\(old) in the Finder"), "\(handed)")
        }
        // whether the system calls these documents depends on the apps that are installed, so the list itself is asked
        let holders = ["docm", "xlsm", "pptm", "xlsb", "DOCM"].filter { !WebStudioController.canHoldMacros(URL(fileURLWithPath: "a." + $0)) }
        check("... and the newer ones that say so in their name", holders.isEmpty && !WebStudioController.canHoldMacros(URL(fileURLWithPath: "a.docx")), "\(holders)")
        v.window?.close()

        // refused
        let broken = dir.appendingPathComponent("broken.mdz")
        try! Data("no archive".utf8).write(to: broken)
        let told = WebStudioController.informed.count
        let n = opened(broken)
        check("a file that is no archive is refused with pdfmd's own sentence, and leaves no window", n.closed == true && WebStudioController.informed.count == told + 1 && WebStudioController.informed.last?.hasPrefix("“broken.mdz” was not opened.\n") == true
              && WebStudioController.informed.last?.contains("broken.mdz:") == true && WebStudioController.informed.last?.contains("status") == false && WebStudioController.all.isEmpty && docs.noted.last?.lastPathComponent != "broken.mdz", WebStudioController.informed.last ?? "")
        let old = dir.appendingPathComponent("old")
        try! "#!/bin/sh\necho pdfmd 3.36.19\n".write(to: old, atomically: true, encoding: .utf8)
        let o = WebStudioController.open(archive: second, serveCommand: "sh '\(old.path)'")
        check("a pdfmd that is too old is named, with the version that is needed", PDFSmoke.wait(long) { o.closed } && WebStudioController.informed.last?.contains("3.36.19") == true && WebStudioController.informed.last?.contains("3.36.20") == true, WebStudioController.informed.last ?? "")

        let sleepy = dir.appendingPathComponent("sleepy")
        try! "#!/bin/sh\n[ \"$1\" = --version ] && echo pdfmd 99.0.0 && exit\nexec sleep 30\n".write(to: sleepy, atomically: true, encoding: .utf8)
        Settings.set("studioServerTimeout", 2)
        let w = WebStudioController.open(archive: second, serveCommand: "sh '\(sleepy.path)'")
        let toldLate = PDFSmoke.wait(10) { w.closed }, lateWords = WebStudioController.informed.last ?? ""
        check("one that takes too long to unpack is said to, and not to be too old", toldLate && lateWords.contains("within 2 s") && lateWords.contains("big") && !lateWords.contains("older"), lateWords)
        Settings.set("studioServerTimeout", nil)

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
        let q = opened(second), own = q.pageURL
        let post = { _ = js(q, "webkit.messageHandlers.colophon.postMessage({type: 'shared', name: '../second (shared).mdz'}); 0") }
        var proposed = "", first: URL?, place: URL?
        q.shareAnswer = { proposed = $0; first = $1; return place }
        post()
        check("the panel proposes the name, where the .mdz lies", PDFSmoke.wait(5) { !proposed.isEmpty && !q.sharing } && proposed == "second (shared).mdz" && first?.path == dir.path, "\(proposed) \(first?.path ?? "")")
        let shared = dir.appendingPathComponent("made/for you.mdz")
        try! Data("an old one".utf8).write(to: shared)
        chmod(shared.path, 0o640)
        func mode(_ file: URL) -> Int { (try? fm.attributesOfItem(atPath: file.path)[.posixPermissions] as? Int) ?? 0 }
        place = shared
        q.pageURL = URL(string: "http://127.0.0.1:\(port)/?t=wrong"); post()
        check("a copy that the server does not give is said, and the old file stays", PDFSmoke.wait(8) { WebStudioController.informed.last?.contains("there is no copy") == true } && (try? String(contentsOf: shared, encoding: .utf8)) == "an old one", WebStudioController.informed.last ?? "")
        q.pageURL = URL(string: "http://127.0.0.1:\(port)/?t=secret"); post()
        check("the copy goes to the chosen place", PDFSmoke.wait(8) { (try? String(contentsOf: shared, encoding: .utf8)) == "the copy" })
        check("... the page says so, and nothing else is left there", PDFSmoke.wait(5) { q.window?.subtitle == "Saved for you.mdz" } && (try? fm.contentsOfDirectory(atPath: shared.deletingLastPathComponent().path))?.contains { $0.hasPrefix(".colophon") } == false)
        check("... with the permissions of the file it replaced", mode(shared) == 0o640, String(mode(shared), radix: 8))
        let usual = umask(0o027), newer = dir.appendingPathComponent("made/new one.mdz")
        place = newer; post()
        check("... and a new file with the usual ones", PDFSmoke.wait(8) { fm.fileExists(atPath: newer.path) && !q.sharing } && mode(newer) == 0o640, String(mode(newer), radix: 8))
        umask(usual)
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
        finish()
    }
}
