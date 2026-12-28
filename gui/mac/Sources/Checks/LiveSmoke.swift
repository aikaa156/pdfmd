import Cocoa
import PDFKit
import WebKit

/// `pdfmdedit --smoke-live PDFMD`: the live view beside a text (never shown on the screen), against a real `pdfmd --serve` (PDFMD is the program, scripts/pdfmd of a checkout) and the real
/// pandoc: what is typed is in it before it is saved, the matching lines are marked on both sides, a double click and a link go where they should, it follows the scrolling, the PDF's
/// age is said, and without a server pandoc's own page takes its place.
enum LiveSmoke {
    static func run(_ program: String) {
        NSApplication.shared.setActivationPolicy(.prohibited)
        Settings.store.set(120, forKey: "studioPreviewDelayMs")
        var failures = 0
        func check(_ name: String, _ ok: Bool, _ detail: String = "") {
            print("\(ok ? "ok  " : "FAIL") \(name) \(detail)")
            if !ok { failures += 1 }
        }
        func wait(_ t: Double, _ cond: () -> Bool) -> Bool { PDFSmoke.wait(t, cond) }
        let own = "python3 '\(URL(fileURLWithPath: program).standardizedFileURL.path)'"
        FolderServer.commandOverride = own
        StudioController.servesInChecks = true

        let fm = FileManager.default, dir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("colophon smoke live \(getpid())")
        try! fm.createDirectory(at: dir.appendingPathComponent("parts"), withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        var text = "---\ntitle: A title\n---\n\n# Start\n\nThe first paragraph\nhas two lines.\n\nMath $x^2$ and [a part](parts/10-one.md).\n\n| Bird | Count |\n|---|---|\n| heron | 3 |\n| egret | 1 |\n\n- first thing\n- second thing\n\n<script>document.body.dataset.ran = 1</script>\n\n"
        for i in 1...120 { text += "Paragraph \(i): the quick brown fox jumps over the lazy dog, again and again and again.\n\n" }
        text += "## The end\n\nlast words\n"
        let file = dir.appendingPathComponent("a text.md"), part = dir.appendingPathComponent("parts/10-one.md")
        try! text.write(to: file, atomically: true, encoding: .utf8); try! "# One\n\nof the parts\n".write(to: part, atomically: true, encoding: .utf8)

        guard let c = Smoke.open(file)?.controller else { print("FAIL open"); exit(1) }
        let s = c.studio, tv = c.parts.textView
        func js(_ code: String) -> Any? {
            var value: Any?, done = false
            s.pane?.live?.web.evaluateJavaScript(code) { r, _ in value = r; done = true }
            _ = wait(5) { done }
            return value
        }
        func line(of needle: String) -> Int { (tv.string as NSString).substring(to: (tv.string as NSString).range(of: needle).location).components(separatedBy: "\n").count }
        c.window!.setFrame(NSRect(x: 0, y: 0, width: 900, height: 600), display: false)
        s.show(growWindow: true)
        c.window!.layoutIfNeeded()
        check("the live view is drawn by pdfmd's server", wait(30) { s.pane?.live?.drawings ?? 0 >= 1 }, "\(s.pane?.status.stringValue ?? "no pane")")
        check("it has the text, the maths too", (js("document.querySelector('#live h1:last-of-type, #live h1').innerText") as? String)?.isEmpty == false && js("!!document.querySelector('#live math')") as? Bool == true)
        check("nothing but the view is on the page", js("['#topbar', '#rail', '#side', '#status', '#editorPane'].every(q => !document.querySelector(q).getClientRects().length) && document.querySelector('#liveView').getClientRects().length === 1") as? Bool == true)
        check("it fills the pane, pandoc's page is hidden", s.pane!.live!.frame.width == s.pane!.bounds.width && s.pane!.html.isHidden && js("document.querySelector('#liveView').clientWidth > innerWidth - 30") as? Bool == true)
        check("the page's own header is not there, and its ground is the text's", js("document.querySelector('#previewHead').getClientRects().length === 0 && document.querySelector('#previewBody').getBoundingClientRect().top === 0") as? Bool == true
            && { let rgb = (js("getComputedStyle(document.querySelector('#previewBody')).backgroundColor") as? String ?? "").components(separatedBy: CharacterSet(charactersIn: "0123456789").inverted).compactMap(Int.init)
                 let own = tv.backgroundColor.usingColorSpace(.sRGB)!; return rgb.count >= 3 && zip(rgb, [own.redComponent, own.greenComponent, own.blueComponent]).allSatisfy { abs(Double($0) - Double($1) * 255) <= 1.5 } }(),
              "\(js("getComputedStyle(document.querySelector('#previewBody')).backgroundColor") ?? "nil") \(tv.backgroundColor)")
        check("a script in the text does not run", js("document.body.dataset.ran === undefined") as? Bool == true)
        check("one server for the folder", FolderServer.running == 1)

        // typing
        let before = s.pane!.live!.drawings
        for word in ["NOT", "-", "SAVED "] { tv.insertText(word, replacementRange: NSRange(location: (tv.string as NSString).range(of: "The first paragraph").location, length: 0)); _ = wait(0.03) { false } }
        check("typing is in it after a pause, before it is saved", wait(15) { js("document.querySelector('#live').innerText.includes('SAVED ')") as? Bool == true } && !(try! String(contentsOf: file, encoding: .utf8)).contains("SAVED"))
        check("... in one drawing or two, not one per key", s.pane!.live!.drawings - before <= 2, "\(s.pane!.live!.drawings - before)")

        // matching lines, both ways
        let whole = tv.string as NSString
        tv.setSelectedRange(whole.range(of: "has two"))
        check("a selection marks its paragraph in the view", wait(5) { (js("[...document.querySelectorAll('#live .mirror')].map(n => n.innerText).join('|')") as? String ?? "").contains("has two lines") }, "\(js("[...document.querySelectorAll('#live .mirror')].map(n => n.innerText).join('|')") ?? "nil")")
        for (words, tag) in [("egret", "TR"), ("second thing", "LI")] {
            tv.setSelectedRange(whole.range(of: words))
            check("a selection in a \(tag == "TR" ? "table" : "list") marks that one \(tag == "TR" ? "row" : "item")", wait(5) { js("[...document.querySelectorAll('#live .mirror')].map(n => n.tagName + n.innerText.replace(/\\s+/g, ' ')).join('|')") as? String == (tag == "TR" ? "TRegret 1" : "LIsecond thing") },
                  "\(js("[...document.querySelectorAll('#live .mirror')].map(n => n.tagName + n.innerText).join('|')") ?? "nil")")
        }
        tv.setSelectedRange(NSRange(location: 0, length: 0))
        let over = "(t => { const n = [...document.querySelectorAll('#live p[data-pos], #live h2[data-pos], #live h1[data-pos]')].find(n => n.innerText.includes(t)); n.dispatchEvent(new MouseEvent('EVENT', {bubbles: true})); return n.dataset.pos })('WORDS')"
        _ = js(over.replacingOccurrences(of: "EVENT", with: "mouseover").replacingOccurrences(of: "WORDS", with: "has two lines"))
        let expected = whole.lineRange(for: whole.range(of: "has two"))
        let lines = NSRange(location: whole.lineRange(for: whole.range(of: "The first paragraph")).location, length: NSMaxRange(expected) - 1 - whole.lineRange(for: whole.range(of: "The first paragraph")).location)
        check("the pointer over a paragraph marks its lines in the text", wait(5) { s.marked == [lines] }, "\(s.marked) \(lines)")
        _ = js("document.documentElement.dispatchEvent(new MouseEvent('mouseout', {bubbles: true}))")
        check("the marks go when the pointer leaves the view", wait(5) { s.marked.isEmpty })
        _ = js(over.replacingOccurrences(of: "EVENT", with: "mouseover").replacingOccurrences(of: "WORDS", with: "has two lines"))
        _ = wait(5) { !s.marked.isEmpty }
        tv.insertText(" ", replacementRange: NSRange(location: whole.length, length: 0))
        check("typing takes the marks away", s.marked.isEmpty)
        let drawn = s.pane!.live!.drawings
        _ = wait(15) { s.pane!.live!.drawings > drawn }
        _ = js(over.replacingOccurrences(of: "EVENT", with: "mouseover").replacingOccurrences(of: "WORDS", with: "has two lines"))
        check("... and the same paragraph marks them again once it is drawn", wait(5) { s.marked == [lines] }, "\(s.marked)")
        _ = js(over.replacingOccurrences(of: "EVENT", with: "dblclick").replacingOccurrences(of: "WORDS", with: "The end"))
        check("a double click puts the caret at that block", wait(5) { tv.selectedRange().location == (tv.string as NSString).range(of: "## The end").location }, "\(tv.selectedRange())")

        // scrolling
        c.goTo(line: line(of: "Paragraph 60:"))
        let clip = c.parts.scroll.contentView
        clip.scroll(to: NSPoint(x: 0, y: clip.bounds.minY + 5)); c.parts.scroll.reflectScrolledClipView(clip)
        let topBlock = "(() => { const v = document.querySelector('#liveView'), t = v.getBoundingClientRect().top; const n = [...document.querySelectorAll('#live p[data-pos]')].find(n => n.getBoundingClientRect().bottom > t + 2); return +(/Paragraph (\\d+)/.exec(n.innerText) || [0, 0])[1] })()"
        func topParagraph() -> Int {        // of the text's window
            guard let at = c.parts.highlighter?.visibleCharacters()?.location else { return -1 }
            let rest = (tv.string as NSString).substring(from: at)
            return rest.range(of: #"Paragraph \d+"#, options: .regularExpression).flatMap { Int(rest[$0].dropFirst(10)) } ?? -1
        }
        check("the view follows the text's first line", wait(5) { abs((js(topBlock) as? Int ?? -99) - topParagraph()) <= 1 && topParagraph() > 30 }, "view \(js(topBlock) ?? "nil"), text \(topParagraph())")
        clip.scroll(to: .zero); c.parts.scroll.reflectScrolledClipView(clip)
        check("... and back to the top", wait(5) { js("document.querySelector('#liveView').scrollTop") as? Int == 0 })

        // the other way: the wheel over the view
        let wheel = "(y => { const v = document.querySelector('#liveView'); v.dispatchEvent(new WheelEvent('wheel', {bubbles: true})); v.scrollTop = y < 0 ? v.scrollHeight : y; v.dispatchEvent(new Event('scroll')); return v.scrollTop })(Y)"
        let half = (js("document.querySelector('#liveView').scrollHeight") as? Double ?? 0) / 2, caretWas = tv.selectedRange()
        let stood = js(wheel.replacingOccurrences(of: "Y", with: "\(Int(half))")) as? Double ?? -1
        check("the text follows the view", wait(5) { topParagraph() > 10 && abs((js(topBlock) as? Int ?? -99) - topParagraph()) <= 1 }, "view \(js(topBlock) ?? "nil"), text \(topParagraph())")
        _ = wait(1) { false }
        check("... which stays where it was put, and the caret too", abs((js("document.querySelector('#liveView').scrollTop") as? Double ?? -9) - stood) < 1 && tv.selectedRange() == caretWas && stood > 0, "\(stood)")
        _ = js(wheel.replacingOccurrences(of: "Y", with: "-1"))
        check("... to the end", wait(5) { clip.bounds.maxY >= tv.frame.maxY - 2 }, "\(clip.bounds) of \(tv.frame)")
        _ = js(wheel.replacingOccurrences(of: "Y", with: "0"))
        check("... and to the top", wait(5) { c.parts.highlighter?.visibleCharacters()?.location == 0 })
        c.toggleScrollTogether(nil)
        _ = js(wheel.replacingOccurrences(of: "Y", with: "\(Int(half))")); _ = wait(1) { false }
        check("Scroll Together off: the text stays", c.parts.highlighter?.visibleCharacters()?.location == 0 && !Settings.flag("studioFollow"))
        c.toggleScrollTogether(nil)
        check("... on again: the view is where the text is", wait(5) { js("document.querySelector('#liveView').scrollTop") as? Int == 0 })

        // moved without a pause, as a hand does it: the other side goes along, evenly, and nobody leads back
        func spread(_ v: [Double]) -> (places: Int, back: Double) {        // how many places it stood at, and the most it went back by
            (Set(v.map { $0.rounded() }).count, zip(v, v.dropFirst()).map { $0 - $1 }.max() ?? 0)
        }
        func moveText(from y: Double, steps: Int, by step: Double, each: () -> Void) {
            for i in 1...steps { clip.scroll(to: NSPoint(x: 0, y: y + Double(i) * step)); c.parts.scroll.reflectScrolledClipView(clip); each(); _ = wait(0.016) { false } }
        }
        c.goTo(line: line(of: "Paragraph 30:")); _ = wait(1) { false }
        var seen: [Double] = []
        moveText(from: clip.bounds.minY, steps: 60, by: 9) { s.pane!.live!.web.evaluateJavaScript("document.querySelector('#liveView').scrollTop") { r, _ in if let y = r as? Double { seen.append(y) } } }
        let along = spread(seen)
        check("the view goes along while the text is being scrolled", along.places >= 30 && along.back < 2, "\(along.places) places in \(seen.count) looks, back by \(along.back)")
        _ = wait(1) { false }
        _ = js("(() => { const v = document.querySelector('#liveView'); v.dispatchEvent(new WheelEvent('wheel', {bubbles: true})); window.put = v.scrollTop; window.pushed = 0; return 0 })()")
        var stands: [Double] = []
        for _ in 1...60 {          // timers of a page that nobody sees are slow, so the steps come from here
            s.pane!.live!.web.evaluateJavaScript("(() => { const v = document.querySelector('#liveView'); window.pushed = Math.max(window.pushed, Math.abs(v.scrollTop - window.put)); v.scrollTop += 9; window.put = v.scrollTop; v.dispatchEvent(new Event('scroll')); return 0 })()", completionHandler: nil)
            _ = wait(0.016) { false }
            stands.append(clip.bounds.minY)
        }
        let went = spread(stands), pushed = js("window.pushed") as? Double ?? 999
        check("the text goes along while the view is being scrolled", went.places >= 30 && went.back < 2, "\(went.places) places, back by \(went.back)")
        check("... and never moves the view", pushed < 1.5, "by \(pushed)")
        for tail in [2000.0, 4000.0] {              // far: the rows down there get their real heights only now
            _ = js(wheel.replacingOccurrences(of: "Y", with: "\(Int(tail))")); _ = wait(0.7) { false }
            check("a jump to \(Int(tail)) stays where it was put", abs((js("document.querySelector('#liveView').scrollTop") as? Double ?? -9) - tail) < 1.5, "\(js("document.querySelector('#liveView').scrollTop") ?? "nil")")
        }

        // a link, the window's colours, the PDF's age
        _ = js("document.querySelector('#live a[href=\"parts/10-one.md\"]').click()")
        check("a link opens the file in a tab of this window", wait(10) { NSDocumentController.shared.documents.contains { $0.fileURL?.lastPathComponent == "10-one.md" } })
        Settings.set("theme", "Lakritz"); Settings.set("themeDark", "Lakritz")
        check("a dark theme makes the view dark too", wait(5) { js("document.documentElement.dataset.look") as? String == "dark" })
        Settings.set("theme", nil); Settings.set("themeDark", nil)
        let pdf = dir.appendingPathComponent("a text.pdf")
        let made = PDFDocument(); for i in 0..<2 { made.insert(PDFPage(), at: i) }
        made.write(to: pdf)
        s.showBuilt(pdf)
        check("a PDF of a text that is not saved is called older", s.showsPDF && s.pane!.live!.isHidden && s.pane!.status.stringValue == "a text.pdf is older than the text", s.pane!.status.stringValue)
        c.document?.updateChangeCount(.changeCleared)
        try! fm.setAttributes([.modificationDate: Date().addingTimeInterval(-60)], ofItemAtPath: file.path)
        s.sayPDF()
        check("one made after the text is not", s.pane!.status.stringValue == "a text.pdf", s.pane!.status.stringValue)
        s.setMode(pdf: false)
        check("back to the live view", !s.pane!.live!.isHidden && s.pane!.pdf.isHidden)

        // a page as people write them: settings at the top, a long comment, a table, a long line, and a text whose end is no neighbour of the view's
        var mixed = "---\ntitle: Mixed\n" + (1...30).map { "key-\($0): value\n" }.joined() + "---\n\n"
        for i in 1...12 { mixed += "## Part \(i)\n\n" + String(repeating: "A line that is a good deal longer than the window is wide. ", count: 8) + "\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\n- one\n- two\n\n" }
        mixed += "<!--\n" + (1...40).map { "a remark, line \($0)\n" }.joined() + "-->\n\n"
        for i in 13...20 { mixed += "## Part \(i)\n\nSome words.\n\n```\ncode\n\nmore\n```\n\n" }
        let other = dir.appendingPathComponent("mixed.md")
        try! mixed.write(to: other, atomically: true, encoding: .utf8)
        if let m = Smoke.open(other)?.controller {
            m.window!.setFrame(NSRect(x: 0, y: 0, width: 900, height: 600), display: false)
            if !m.studio.isShown { m.studio.show(growWindow: true) }
            m.window!.layoutIfNeeded()
            _ = wait(30) { m.studio.pane?.live?.drawings ?? 0 >= 1 }
            func page(_ code: String) -> Any? { var value: Any?, done = false; m.studio.pane?.live?.web.evaluateJavaScript(code) { r, _ in value = r; done = true }; _ = wait(5) { done }; return value }
            let box = m.parts.scroll.contentView, most = page("(() => { const v = document.querySelector('#liveView'); v.dispatchEvent(new WheelEvent('wheel', {bubbles: true})); window.put = 0; window.pushed = 0; return v.scrollHeight - v.clientHeight })()") as? Double ?? 0
            var places: [Double] = [box.bounds.minY]
            let step = 12.0
            for _ in 0...Int(most / step) + 1 {
                m.studio.pane!.live!.web.evaluateJavaScript("(() => { const v = document.querySelector('#liveView'); window.pushed = Math.max(window.pushed, Math.abs(v.scrollTop - window.put)); v.scrollTop += \(step); window.put = v.scrollTop; v.dispatchEvent(new Event('scroll')); return 0 })()", completionHandler: nil)
                _ = wait(0.016) { false }
                places.append(box.bounds.minY)
            }
            _ = wait(0.5) { false }
            places.append(box.bounds.minY)
            // the comment is passed in one step, as the view has nothing of it; no other step comes near a window's height, and none goes back
            let steps = zip(places, places.dropFirst()).map { $1 - $0 }, long = steps.sorted(by: >), window = Double(box.bounds.height)
            check("the view scrolls: the text leaps over what the view does not have, and nowhere else", long[0] < 42 * 22 && long[1] < window / 2 && steps.min()! > -2, "\(long.prefix(4).map { Int($0) }), back by \(-steps.min()!), a window is \(Int(window))")
            check("... at the top neither, where the settings are", steps.prefix(20).max()! < window / 4, "\(Int(steps.prefix(20).max()!))")
            check("... and both are at their end together", box.bounds.maxY >= m.parts.textView.frame.maxY - 2 && (page("window.pushed") as? Double ?? 99) < 1.5, "\(box.bounds.maxY) of \(m.parts.textView.frame.maxY), pushed by \(page("window.pushed") ?? "nil")")

            // the text's colours keep up while it is scrolled without a pause
            Settings.store.set(0, forKey: "highlightMarginLines")
            var plain = 0
            for i in 1...60 { box.scroll(to: NSPoint(x: box.bounds.minX, y: CGFloat(i * 60))); m.parts.scroll.reflectScrolledClipView(box); RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.008)); if m.parts.highlighter?.isUpToDate != true { plain += 1 } }
            check("the colours come while the text is being scrolled", plain < 45, "\(plain) of 60 looks without")
            _ = wait(0.2) { false }
            check("... and are all there when it stands", m.parts.highlighter?.isUpToDate == true)
            Settings.set("highlightMarginLines", nil)
            print("     one look at 5000 blocks: \(page("(() => { const v = document.querySelector('#liveView'), n = [...document.querySelectorAll('#live [data-pos]')], b = Array.from({length: 5000}, (_, i) => ({lines: [i + 1, i + 1], node: n[i % n.length]})), t = (v.scrollTop = 900, performance.now()); for (let i = 0; i < 20; i++) AppTogether.placeOf(v, b); return (performance.now() - t) / 20 })()") ?? "nil") ms")
            // nothing is marked while the view moves under a pointer that rests; when it stands, what is under it then
            _ = page("(() => { const v = document.querySelector('#liveView'), r = v.getBoundingClientRect(); v.scrollTop = 400; window.at = {bubbles: true, clientX: r.left + 120, clientY: r.top + 200}; return 0 })()")
            _ = wait(3) { false }
            let hover = "(() => { const n = document.elementFromPoint(at.clientX, at.clientY); n.dispatchEvent(new MouseEvent('mouseover', at)); return n.tagName })()"
            _ = page(hover)
            check("the pointer marks the source here too", wait(5) { !m.studio.marked.isEmpty })
            let first = m.studio.marked
            _ = page("(() => { const v = document.querySelector('#liveView'); const was = document.elementFromPoint(at.clientX, at.clientY).closest('[data-pos]'); for (let i = 0; i < 60; i++) { v.scrollTop += 20; const n = document.elementFromPoint(at.clientX, at.clientY).closest('#live [data-pos]'); if (i > 9 && n && n !== was) break; } v.dispatchEvent(new Event('scroll')); " + hover + "; return 0 })()")
            check("while the view scrolls nothing is marked", wait(1) { m.studio.marked.isEmpty })
            check("... and when it rests, what is under the pointer now", wait(5) { !m.studio.marked.isEmpty && m.studio.marked != first }, "\(first) \(m.studio.marked)")
            // the quiet button
            let rows = m.studio.pane!.options.items
            for row in rows { row.target = m; _ = m.validateMenuItem(row) }
            check("one button has both, ticked", rows.map(\.title) == ["Scroll Together", "Highlight the Source"] && rows.allSatisfy { $0.state == .on } && !m.studio.pane!.more.isHidden, "\(rows.map(\.title))")
            m.toggleMarkSource(nil)
            check("Highlight the Source off: the marks go, and none come", wait(5) { m.studio.marked.isEmpty } && page(hover) != nil && !wait(0.5) { !m.studio.marked.isEmpty })
            m.toggleMarkSource(nil)
            _ = page(hover)
            check("... on again", wait(5) { !m.studio.marked.isEmpty })
            m.studio.setMode(pdf: true)
            check("beside a PDF the button is not there", m.studio.pane!.more.isHidden)
            m.studio.setMode(pdf: false)
            m.studio.toggle()
            check("hiding the result is remembered for the next window", Settings.int("startupWindow") == 0 && !m.studio.isShown)
            m.studio.toggle()
            check("... and showing it", Settings.int("startupWindow") == 1 && m.studio.isShown)
            Settings.set("startupWindow", nil)
            m.studio.hide()
            (m.document as? NSDocument)?.close()
        } else { check("the mixed text opens", false) }

        // a part, by its own name in the folder; then no server
        if let p = NSDocumentController.shared.documents.first(where: { $0.fileURL?.lastPathComponent == "10-one.md" }) as? EditorDocument, let pc = p.controller {
            pc.studio.show(growWindow: true)
            check("a part has its live view, by the same server", wait(20) { pc.studio.pane?.live?.drawings ?? 0 >= 1 } && FolderServer.running == 1, pc.studio.pane?.status.stringValue ?? "")
            pc.studio.hide()
        } else { check("the part is an editor's document", false) }
        s.hide()
        check("the pane shut: the server ends with it", wait(5) { FolderServer.running == 0 })
        FolderServer.commandOverride = "/usr/bin/false"
        s.show(growWindow: true)
        check("without a server pandoc's own page is there", wait(20) { s.pane!.live == nil && !s.pane!.html.isHidden && s.pane!.html.loads >= 1 }, s.pane!.status.stringValue)
        FolderServer.commandOverride = own
        s.reload()
        check("Reload tries the server again", wait(20) { s.pane!.live?.drawings ?? 0 >= 1 && s.pane!.html.isHidden }, s.pane!.status.stringValue)
        s.close(); FolderServer.stopAll()
        print(failures == 0 ? "LIVE SMOKE OK" : "LIVE SMOKE FAILED (\(failures))")
        exit(failures == 0 ? 0 : 1)
    }
}
