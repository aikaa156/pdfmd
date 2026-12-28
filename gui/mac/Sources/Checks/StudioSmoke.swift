import Cocoa
import PDFKit
import WebKit

/// `pdfmdedit --smoke-studio`: the editor window with the preview pane (never shown), against the real pandoc. Checks that the page is made
/// from the text in the window and not from the file (an unsaved edit shows), that typing is coalesced, that math, a picture beside the
/// document and an `#anchor` link work, that a script in the text does not run, that a pandoc error is said and the old page stays, the
/// switch to the PDF of a build, following the scrolling of the text, hiding the pane, and the setting that starts every window as a studio.
enum StudioSmoke {
    static func spin(_ s: Double) { RunLoop.current.run(until: Date().addingTimeInterval(s)) }

    static func js(_ page: HTMLPageView, _ code: String) -> Any? {
        var value: Any?
        var done = false
        page.web.evaluateJavaScript(code) { r, _ in value = r; done = true }
        _ = PDFSmoke.wait(5) { done }
        return value
    }

    /// What the plain page may read: the folder of the document's project, and nothing from the net. A stand-in for the net notes what it is asked for.
    private static func reads(in dir: URL, png: Data, _ check: (String, Bool, String) -> Void) {
        let fm = FileManager.default, project = dir.appendingPathComponent("Мой проект 100% #1"), parts = project.appendingPathComponent("parts")
        for folder in ["parts", "общие рисунки", "parts/деталь"] { try! fm.createDirectory(at: project.appendingPathComponent(folder), withIntermediateDirectories: true) }
        for place in ["parts/рис 1.png", "parts/деталь/b.png", "общие рисунки/два.png", "../outside.png"] { try! png.write(to: project.appendingPathComponent(place)) }
        try! "#in { width: 77px }".write(to: parts.appendingPathComponent("in side.css"), atomically: true, encoding: .utf8)
        try! "#out { width: 77px }".write(to: dir.appendingPathComponent("outside.css"), atomically: true, encoding: .utf8)
        try! fm.createSymbolicLink(at: parts.appendingPathComponent("link.png"), withDestinationURL: dir.appendingPathComponent("outside.png"))
        var tone = Data("RIFF".utf8)          // a tenth of a second of silence, 8000 samples a second, 8 bits
        func number(_ n: UInt32, _ size: Int) { withUnsafeBytes(of: n.littleEndian) { tone.append(contentsOf: $0.prefix(size)) } }
        number(836, 4); tone.append(Data("WAVEfmt ".utf8)); number(16, 4); number(1, 2); number(1, 2); number(8000, 4); number(8000, 4); number(1, 2); number(8, 2); tone.append(Data("data".utf8)); number(800, 4)
        tone.append(Data(repeating: 128, count: 800))
        try! tone.write(to: parts.appendingPathComponent("tone.wav"))

        let standIn = dir.appendingPathComponent("net.py"), log = dir.appendingPathComponent("net.log")
        try! """
        import http.server, os, sys, threading, time
        def watch(app):          # a check that is stopped from outside cannot stop its stand-in
            while os.getppid() == app: time.sleep(0.5)
            os._exit(0)
        threading.Thread(target=watch, args=(int(sys.argv[2]),), daemon=True).start()
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                with open(sys.argv[1], "a", encoding="utf-8") as f: f.write(self.path + "\\n")
                self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
            def log_message(self, *a): pass
        s = http.server.HTTPServer(("127.0.0.1", 0), H); print(s.server_address[1], flush=True); s.serve_forever()
        """.write(to: standIn, atomically: true, encoding: .utf8)
        fm.createFile(atPath: log.path, contents: nil)
        let p = Process(), said = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/env"); p.arguments = ["python3", standIn.path, log.path, String(getpid())]; p.standardOutput = said; p.standardError = FileHandle.nullDevice
        try! p.run()
        defer { p.terminate() }
        let net = "http://127.0.0.1:" + String(decoding: said.fileHandleForReading.availableData, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        _ = try? Data(contentsOf: URL(string: net + "/there")!)
        let outside = dir.appendingPathComponent("outside.png")
        let md = parts.appendingPathComponent("текст.md")
        try! """
        # Reads

        ![beside](<рис 1.png>) ![below](деталь/b.png) ![above](<../общие рисунки/два.png>)

        ![outside](../../outside.png) ![whole](\(outside.path)) ![address](\(outside.absoluteString)) ![link](link.png)

        ![net](\(net)/picture.png) ![inside](\(parts.appendingPathComponent("деталь/b.png").absoluteString))

        [whole link](\(outside.absoluteString))

        <link rel="stylesheet" href="in%20side.css"><link rel="stylesheet" href="../../outside.css"><link rel="stylesheet" href="\(net)/style.css">
        <style>@import url("\(net)/import.css"); #net { background: url("\(net)/background.png") }</style>
        <p id="in">in</p><p id="out">out</p><p id="net">net</p>
        <audio src="tone.wav" controls preload="auto"></audio>
        <iframe src="\(net)/frame"></iframe><object data="\(net)/object"></object><embed src="\(net)/embed">
        <meta http-equiv="refresh" content="0; url=\(net)/refresh">

        [jump](#the-end)

        ## The end
        """.write(to: md, atomically: true, encoding: .utf8)
        guard let doc = Smoke.open(md), let c = doc.controller, let pane = c.studio.pane else { check("the project's document opens", false, ""); return }
        defer { doc.close() }
        _ = PDFSmoke.wait(20) { pane.html.loads >= 1 }
        spin(1.5)
        let page = pane.html
        func width(_ alt: String) -> Double { js(page, "(document.querySelector('img[alt=\"\(alt)\"]') || {naturalWidth: -1}).naturalWidth") as? Double ?? -2 }
        func box(_ id: String) -> Double { js(page, "(document.getElementById('\(id)') || {offsetWidth: -1}).offsetWidth") as? Double ?? -2 }
        check("the plain page is still the document's", (js(page, "document.querySelector('h1')?.innerText") as? String) == "Reads", page.web.url?.absoluteString ?? "nil")
        for (alt, where_) in [("beside", "beside the document"), ("below", "in a folder below it"), ("above", "in the project's folder above it")] { check("a picture \(where_) loads, with spaces, signs and Cyrillic letters", width(alt) > 0, "\(width(alt))") }
        check("... also by its whole address", width("inside") > 0, "\(width("inside"))")
        check("a style sheet beside the document counts", box("in") == 77, "\(box("in"))")
        check("a sound beside the document can be played", PDFSmoke.wait(5) { (js(page, "document.querySelector('audio')?.readyState ?? -1") as? Double ?? -1) >= 1 }, "\(js(page, "document.querySelector('audio')?.error?.message ?? 'no error'") ?? "nil")")
        for alt in ["outside", "whole", "address", "link"] { check("a picture outside the project's folder is not read (\(alt))", width(alt) == 0, "\(width(alt))") }
        check("... nor a style sheet", box("out") > 77, "\(box("out"))")
        let asked = ((try? String(contentsOf: log, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
        check("nothing is loaded from the net", asked == ["/there"], "\(asked)")
        _ = js(page, "window.scrollTo(0, 0); document.querySelector(\"a[href$='#the-end']\").click(); 0")
        spin(0.4)
        check("an anchor is still followed on the page", (js(page, "document.querySelector('h1')?.innerText") as? String) == "Reads" && page.web.url?.path == c.studio.lastOutput?.file?.path, page.web.url?.absoluteString ?? "nil")
        var opened: URL?
        page.onFileLink = { opened = $0 }
        _ = js(page, "{ const a = document.createElement('a'); a.href = '%D0%B4%D1%80%D1%83%D0%B3%D0%BE%D0%B9 1.md'; document.body.append(a); a.click(); } 0")
        check("a link to another file still opens that file", PDFSmoke.wait(3) { opened != nil } && opened?.isFileURL == true && opened?.path == parts.appendingPathComponent("другой 1.md").path, opened?.absoluteString ?? "nil")
        opened = nil
        _ = js(page, "[...document.links].find(a => a.textContent === 'whole link').click(); 0")
        check("... also one with a whole address", PDFSmoke.wait(3) { opened != nil } && opened?.path == outside.path, opened?.absoluteString ?? "nil")
        try! Data(contentsOf: dir.appendingPathComponent("figs/wide.png")).write(to: parts.appendingPathComponent("рис 1.png"))
        let loads = page.loads
        c.studio.reload()
        check("a picture that changed is read again", PDFSmoke.wait(15) { page.loads > loads && width("beside") == 80 }, "\(width("beside"))")
    }

    static func run() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        Settings.store.set(120, forKey: "studioPreviewDelayMs")
        Settings.store.set(60, forKey: "studioScrollDelayMs")

        var failures = 0
        func check(_ name: String, _ ok: Bool, _ detail: String = "") {
            print("\(ok ? "ok  " : "FAIL") \(name) \(detail)")
            if !ok { failures += 1 }
        }
        let fm = FileManager.default
        let dir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("pdfmdedit-smoke-studio-\(getpid())")
        try! fm.createDirectory(at: dir.appendingPathComponent("figs"), withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }

        // a picture beside the document, found through a relative path
        let image = NSImage(size: NSSize(width: 40, height: 30), flipped: false) { r in NSColor.red.setFill(); r.fill(); return true }
        let tiff = image.tiffRepresentation!
        try! NSBitmapImageRep(data: tiff)!.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent("figs/pic.png"))
        let wide = NSImage(size: NSSize(width: 80, height: 30), flipped: false) { r in NSColor.blue.setFill(); r.fill(); return true }
        try! NSBitmapImageRep(data: wide.tiffRepresentation!)!.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent("figs/wide.png"))
        var text = "# Studio test\n\nOn disk only: ON-DISK-TEXT\n\n![a picture](figs/pic.png)\n\nMath: $x^2 + y^2 = z^2$\n\n[jump to the end](#the-end)\n\n"
        text += "<script>document.body.setAttribute('data-ran', '1')</script>\n\n"
        for i in 1...150 { text += "Paragraph \(i): the quick brown fox jumps over the lazy dog, again and again.\n\n" }
        text += "## The end\n\nlast words\n"
        let md = dir.appendingPathComponent("studio doc.md")
        try! text.write(to: md, atomically: true, encoding: .utf8)

        check("pandoc is found", PdfmdTool.pandoc() != nil, PdfmdTool.pandoc() ?? "nil")
        check("shellWords: quotes and backslashes", shellWords("--a 'b c' \"d e\" f\\ g ~") == ["--a", "b c", "d e", "f g", NSHomeDirectory()], "\(shellWords("--a 'b c' \"d e\" f\\ g ~"))")

        guard let doc = Smoke.open(md), let c = doc.controller else { print("FAIL open"); exit(1) }
        let s = c.studio
        check("the window starts without a pane", !s.isShown)
        /// `--png DIR`: the whole window, its bar too, as far as it can be drawn off screen.
        func picture(_ name: String) {
            guard let i = CommandLine.arguments.firstIndex(of: "--png"), i + 1 < CommandLine.arguments.count, let frame = c.window?.contentView?.superview else { return }
            frame.layoutSubtreeIfNeeded()
            guard let rep = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else { return }
            frame.cacheDisplay(in: frame.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: CommandLine.arguments[i + 1]).appendingPathComponent("window-\(name).png"))
        }
        let textView = c.content!, frameBefore = c.window!.frame, textBefore = textView.frame.size
        picture("text")
        check("the text fills the window", textView.frame.width == c.window!.contentLayoutRect.width && textView.frame.height == c.window!.contentLayoutRect.height, "\(textView.frame) \(c.window!.contentLayoutRect)")
        check("the bar's button offers to show the result", c.bar.resultItem?.label == "Show Result")
        c.bar.pressResult(nil)
        check("the bar's button shows the pane beside the text", s.isShown && c.split.splitViewItems.count == 3 && c.bar.resultItem?.label == "Hide Result")
        c.window!.layoutIfNeeded()
        let wanted = CGFloat(Settings.number("studioPaneWidth"))
        check("the pane has the width of the setting", abs(s.pane!.frame.width - wanted) < 2 || textView.frame.width == CGFloat(Settings.number("studioMinEditorWidth")), "\(s.pane!.frame.width) \(wanted), text \(textView.frame.width)")
        let paneWidth = s.pane!.frame.width
        var wider = c.window!.frame; wider.size.width += 100
        c.window!.setFrame(wider, display: false); c.window!.layoutIfNeeded()
        check("a wider window gives the text the room", abs(s.pane!.frame.width - paneWidth) < 2, "\(paneWidth) \(s.pane!.frame.width)")
        wider.size.width -= 100
        c.window!.setFrame(wider, display: false); c.window!.layoutIfNeeded()
        c.bar.pressResult(nil)
        c.window!.layoutIfNeeded()
        check("and hides it again: the window as it was", !s.isShown && c.window!.frame.width == frameBefore.width && textView.frame.size == textBefore, "\(c.window!.frame) \(frameBefore) \(textView.frame.size) \(textBefore)")
        s.show(growWindow: false)
        check("the pane is shown", s.isShown && c.split.splitViewItems.count == 3)
        guard let pane = s.pane else { print("FAIL no pane"); exit(1) }
        func page() -> HTMLPageView { pane.html }
        check("the first page is made", PDFSmoke.wait(20) { s.renders >= 1 && page().loads >= 1 }, "renders \(s.renders) loads \(page().loads) \(s.lastOutput?.error ?? "")")
        print(String(format: "   first render %.2f s", s.lastOutput?.seconds ?? -1))
        check("the page has the heading", (js(page(), "document.querySelector('h1') && document.querySelector('h1').innerText") as? String) == "Studio test")
        check("a script in the text did not run", (js(page(), "document.body.getAttribute('data-ran')") is NSNull) || js(page(), "document.body.getAttribute('data-ran')") == nil)
        check("math became MathML", (js(page(), "document.querySelector('math') !== null") as? Bool) == true)
        check("a picture beside the document loads", PDFSmoke.wait(10) { (js(page(), "document.images.length > 0 && document.images[0].naturalWidth") as? Double ?? 0) > 0 }, "\(js(page(), "document.images.length > 0 ? document.images[0].src : 'none'") ?? "nil")")

        let ground = { js(page(), "getComputedStyle(document.documentElement).backgroundColor") as? String ?? "none" }
        func rgb(_ c: NSColor) -> String { let c = c.usingColorSpace(.sRGB)!; return "rgb(\([c.redComponent, c.greenComponent, c.blueComponent].map { String(Int(($0 * 255).rounded())) }.joined(separator: ", ")))" }
        check("the page has the ground of the text, and no time beside the switch", ground() == rgb(Palette.background) && pane.status.stringValue.isEmpty, "\(ground()) \(rgb(Palette.background)) \(pane.status.stringValue)")
        let theme = (key: Palette.systemIsDark ? "themeDark" : "theme", was: Settings.store.string(forKey: Palette.systemIsDark ? "themeDark" : "theme")), before = ground()
        Settings.set(theme.key, "Dendrobates (Dark)")
        check("another theme colours it anew", PDFSmoke.wait(10) { ground() == rgb(Palette.background) && ground() != before }, "\(before) \(ground()) \(rgb(Palette.background))")
        if let was = theme.was { Settings.set(theme.key, was) } else { Settings.remove([theme.key]) }
        check("... and back", PDFSmoke.wait(10) { ground() == before }, "\(ground())")
        spin(0.5)

        picture("result")

        // the text in the window, not the file
        let tv = c.parts.textView
        let r0 = s.renders
        tv.insertText("UNSAVED-WORD\n\n", replacementRange: NSRange(location: 0, length: 0))
        check("the edit is not saved", ((try? String(contentsOf: md, encoding: .utf8)) ?? "").contains("UNSAVED-WORD") == false)
        check("the preview shows an unsaved edit", PDFSmoke.wait(15) { s.renders > r0 && page().loads > 1 })
        spin(0.4)
        check("the page has it", (js(page(), "document.body.innerText.indexOf('UNSAVED-WORD') >= 0") as? Bool) == true)
        print(String(format: "   a later render %.2f s (pandoc found and cached already), warnings: %@", s.lastOutput?.seconds ?? -1, s.lastOutput?.error.isEmpty == false ? "yes" : "none"))
        check("the render is quick once pandoc is found", (s.lastOutput?.seconds ?? 9) < 1.0)
        check("and makes no warning", s.lastOutput?.error.isEmpty == true, s.lastOutput?.error ?? "")

        // a burst of typing is one or two renders, not ten
        let r1 = s.renders
        for ch in "abcdefgh" { tv.insertText(String(ch), replacementRange: NSRange(location: 0, length: 0)); spin(0.02) }
        _ = PDFSmoke.wait(15) { s.renders > r1 && !(s.pane == nil) }
        spin(1.0)
        check("a burst of 8 key presses makes at most 2 renders", s.renders - r1 >= 1 && s.renders - r1 <= 2, "renders \(s.renders - r1)")

        // an anchor link stays on the page
        _ = js(page(), "window.scrollTo(0, 0)")
        _ = js(page(), "document.querySelector(\"a[href$='#the-end']\").click()")
        spin(0.6)
        check("an anchor link scrolls the preview", ((js(page(), "window.scrollY") as? Double) ?? 0) > 1000)
        check("and it is still the same page", page().web.url?.path == s.lastOutput?.file?.path, page().web.url?.absoluteString ?? "nil")

        // following the text's scrolling
        _ = js(page(), "window.scrollTo(0, 0)")
        spin(0.2)
        let scroll = c.parts.scroll
        let room = scroll.documentView!.frame.height - scroll.contentView.bounds.height
        scroll.contentView.scroll(to: NSPoint(x: 0, y: room * 0.5))
        scroll.reflectScrolledClipView(scroll.contentView)
        spin(0.6)
        let total = (js(page(), "document.documentElement.scrollHeight - window.innerHeight") as? Double) ?? 1
        let y = (js(page(), "window.scrollY") as? Double) ?? -1
        check("the preview follows the text to the middle", abs(y / max(1, total) - 0.5) < 0.1, String(format: "%.2f of the page", y / max(1, total)))

        // an error is said, the old page stays
        Settings.store.set("--no-such-option", forKey: "htmlPreviewArguments")
        let r2 = s.renders
        tv.insertText("x", replacementRange: NSRange(location: 0, length: 0))
        check("a pandoc error is reported", PDFSmoke.wait(15) { s.renders > r2 } && s.lastOutput?.file == nil && s.lastOutput?.error.isEmpty == false, s.lastOutput?.error ?? "")
        check("the status line says error", pane.status.stringValue.hasPrefix("error"), pane.status.stringValue)
        check("the old page is still there", (js(page(), "document.body.innerText.indexOf('UNSAVED-WORD') >= 0") as? Bool) == true)
        Settings.store.removeObject(forKey: "htmlPreviewArguments")
        let r3 = s.renders
        tv.insertText("y", replacementRange: NSRange(location: 0, length: 0))
        check("it recovers when the option is gone", PDFSmoke.wait(15) { s.renders > r3 } && s.lastOutput?.file != nil)

        // the PDF of a build
        let pdfFile = dir.appendingPathComponent("studio doc.pdf")
        let pdf = PDFDocument()
        for _ in 0..<3 { pdf.insert(PDFPage(image: NSImage(size: NSSize(width: 200, height: 260), flipped: false) { r in NSColor.white.setFill(); r.fill(); return true })!, at: pdf.pageCount) }
        pdf.write(to: pdfFile)
        s.setMode(pdf: true)
        check("without a PDF the pane names the key that makes one, and nothing else", !pane.noPDF.isHidden && pane.noPDF.stringValue == "No PDF yet. ⌘↩ builds it." && pane.status.stringValue.isEmpty, pane.noPDF.stringValue + " | " + pane.status.stringValue)
        s.showBuilt(pdfFile)
        func place() -> (Int, CGFloat) { let at = pane.pdf.currentDestination; return (at?.page.flatMap { pane.pdf.document?.index(for: $0) } ?? -1, at?.point.y ?? -1) }
        spin(0.3)
        check("it begins at the top of its first page", place().0 == 0 && place().1 > 250, "\(place())")
        if let p = pane.pdf.document?.page(at: 1) { pane.pdf.go(to: PDFDestination(page: p, at: CGPoint(x: 0, y: 200))) }
        spin(0.2)
        let left = place()
        s.showBuilt(pdfFile)
        spin(0.3)
        check("built again, it stays at its place", place().0 == left.0 && abs(place().1 - left.1) < 3, "\(left) \(place())")
        let other = dir.appendingPathComponent("another.pdf")
        pdf.write(to: other)
        s.showBuilt(other)
        spin(0.3)
        check("another PDF begins at its top", place().0 == 0 && place().1 > 250, "\(place())")
        s.showBuilt(pdfFile)
        check("a build's PDF is shown in the pane", pane.pdf.document?.pageCount == 3 && !pane.pdf.isHidden && pane.html.isHidden && s.showsPDF)
        let r4 = s.renders
        tv.insertText("z", replacementRange: NSRange(location: 0, length: 0))
        spin(0.8)
        check("no rendering while the PDF is shown", s.renders == r4)
        s.setMode(pdf: false)
        check("back to the HTML page", !pane.html.isHidden && pane.pdf.isHidden && !s.showsPDF)
        check("and it renders the typing it missed", PDFSmoke.wait(15) { s.renders > r4 })

        // hiding
        s.hide()
        c.window!.layoutIfNeeded()
        check("hidden: the plain editor is back", !s.isShown && c.split.splitViewItems.count == 2 && textView.frame.width == c.window!.contentLayoutRect.width)

        // every window a studio
        Settings.store.set(1, forKey: "startupWindow")
        let second = dir.appendingPathComponent("second.md")
        try! "# Second\n".write(to: second, atomically: true, encoding: .utf8)
        guard let doc2 = Smoke.open(second), let c2 = doc2.controller else { print("FAIL open 2"); exit(1) }
        check("startupWindow = 1 opens the studio", c2.studio.isShown)
        check("and it renders", PDFSmoke.wait(20) { c2.studio.renders >= 1 && c2.studio.pane?.html.loads ?? 0 >= 1 })
        let firstCache = s.previewCache.directory.path
        let secondCache = c2.studio.previewCache.directory.path
        check("each editor owns a separate preview directory", firstCache != secondCache && fm.fileExists(atPath: firstCache) && fm.fileExists(atPath: secondCache))
        c2.studio.render()
        check("a render is in flight at close", c2.studio.rendering)
        doc2.close()
        check("closing one editor clears only its preview directory", !fm.fileExists(atPath: secondCache) && fm.fileExists(atPath: firstCache))
        check("a late render cannot recreate the closed editor's preview directory",
              PDFSmoke.wait(20) { !c2.studio.rendering } && !fm.fileExists(atPath: secondCache))
        doc.close()
        check("closing the other editor clears its preview directory", !fm.fileExists(atPath: firstCache))
        reads(in: dir, png: try! Data(contentsOf: dir.appendingPathComponent("figs/pic.png")), check)
        print(failures == 0 ? "STUDIO SMOKE OK" : "STUDIO SMOKE FAILED (\(failures))")
        exit(failures == 0 ? 0 : 1)
    }
}
