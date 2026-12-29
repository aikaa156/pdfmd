import Cocoa
import ImageIO
import UniformTypeIdentifiers

/// `pdfmdedit --smoke-picture`: pictures opened through the real document path, in windows that are never shown. Checks the kinds of file, the size (resolution,
/// a photo held upright), fit and zoom, the pages of a TIFF, a moving GIF, a file that is written again, a half-written one, and that no file is ever changed.
enum PictureSmoke {
    /// A picture that is red on the left and blue on the right.
    static func drawn(_ width: Int, _ height: Int, clear: Bool = false) -> CGImage {
        let c = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                          bitmapInfo: (clear ? CGImageAlphaInfo.premultipliedLast : .noneSkipLast).rawValue)!
        c.setFillColor(CGColor(srgbRed: 1, green: 0, blue: 0, alpha: 1)); c.fill(CGRect(x: 0, y: 0, width: width / 2, height: height))
        if !clear { c.setFillColor(CGColor(srgbRed: 0, green: 0, blue: 1, alpha: 1)); c.fill(CGRect(x: width / 2, y: 0, width: width - width / 2, height: height)) }
        return c.makeImage()!
    }

    static func bytes(_ type: String, _ images: [CGImage], _ facts: [CFString: Any] = [:]) -> Data? {
        let data = NSMutableData()
        guard let d = CGImageDestinationCreateWithData(data, type as CFString, images.count, nil) else { return nil }
        images.forEach { CGImageDestinationAddImage(d, $0, facts as CFDictionary) }
        return CGImageDestinationFinalize(d) ? data as Data : nil
    }

    static func open(_ url: URL) -> PictureViewerDocument? {
        var result: PictureViewerDocument?, done = false
        NSDocumentController.shared.openDocument(withContentsOf: url, display: false) { doc, _, _ in result = doc as? PictureViewerDocument; done = true }
        _ = PDFSmoke.wait(15) { done }
        if let doc = result, doc.windowControllers.isEmpty { doc.makeWindowControllers() }
        return result
    }

    /// The colour of the shown picture at a place given as shares of its width and height, from the top left.
    static func colour(_ image: NSImage?, _ x: Double, _ y: Double) -> NSColor? {
        guard let cg = image?.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        let rep = NSBitmapImageRep(cgImage: cg)
        return rep.colorAt(x: Int(x * Double(cg.width)), y: Int(y * Double(cg.height)))?.usingColorSpace(.sRGB)
    }
    static func red(_ c: NSColor?) -> Bool { c.map { $0.redComponent > 0.7 && $0.blueComponent < 0.3 } ?? false }
    static func blue(_ c: NSColor?) -> Bool { c.map { $0.blueComponent > 0.7 && $0.redComponent < 0.3 } ?? false }

    static func run() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        Settings.store.set(100, forKey: "pictureReloadDebounceMs")
        var failures = 0
        func check(_ name: String, _ ok: Bool, _ detail: String = "") { print("\(ok ? "ok  " : "FAIL") \(name) \(detail)"); if !ok { failures += 1 } }
        let fm = FileManager.default
        let dir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("pdfmdedit-smoke-picture-\(getpid())").resolvingSymlinksInPath()
        try! fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        func file(_ name: String, _ data: Data) -> URL { let u = dir.appendingPathComponent(name); try! data.write(to: u, options: .atomic); return u }

        // the kinds of file: written here where macOS can write them, by name for the rest
        for (ending, type) in [("png", "public.png"), ("jpg", "public.jpeg"), ("JPEG", "public.jpeg"), ("gif", "com.compuserve.gif"), ("bmp", "com.microsoft.bmp"), ("tiff", "public.tiff"), ("heic", "public.heic")] {
            guard let data = bytes(type, [drawn(120, 80)]) else { print("skip \(ending): this Mac cannot write one"); continue }
            let url = file("kind-\(ending).\(ending)", data)
            let doc = open(url), view = doc?.controller?.view
            check(".\(ending) opens as a picture and shows its two halves", doc?.fileType == PictureViewerDocument.typeName && view?.frame.size == NSSize(width: 120, height: 80) && red(colour(view?.image, 0.2, 0.5)) && blue(colour(view?.image, 0.8, 0.5)),
                  "\(doc?.fileType ?? "nil") \(view?.frame.size ?? .zero)")
            check("... in a window that was not shown, and the file is as it was", doc?.controller?.window?.isVisible == false && (try? Data(contentsOf: url)) == data)
            doc?.close()
        }
        check(".webp and .avif are pictures, .svg, .pdf, .md and a name without an ending are not", ["a.webp", "a.avif"].allSatisfy { isPictureFile(URL(fileURLWithPath: "/" + $0)) }
              && !["a.svg", "a.pdf", "a.md", "a"].contains { isPictureFile(URL(fileURLWithPath: "/" + $0)) })
        let text = file("text.png", Data("not a picture\n".utf8))
        check("a text that is called .png is refused, not shown as one", open(text) == nil)
        let half = file("half.jpg", { $0.prefix($0.count / 2) }(bytes("public.jpeg", [drawn(500, 400)])!)), damaged = open(half)
        check("a damaged photo that a person opens is shown as far as it goes", damaged?.controller?.view.frame.size == NSSize(width: 500, height: 400))
        damaged?.close()
        let plain = file("plain.png", bytes("public.png", [drawn(120, 80)])!)
        check("a click in the list of files opens it here", SidebarController.way(for: plain) == .here)
        Settings.store.set(1, forKey: "pictureOpenAs")
        check("the setting sends it to its own app, and File > Open still shows it", SidebarController.way(for: plain) == .otherApp && (try? DocController().typeForContents(of: plain)) == PictureViewerDocument.typeName)
        Settings.store.removeObject(forKey: "pictureOpenAs")

        // resolution and the way a camera was held
        let sharp = open(file("sharp.png", bytes("public.png", [drawn(400, 200)], [kCGImagePropertyDPIWidth: 144, kCGImagePropertyDPIHeight: 144])!))
        check("a picture of 144 dots per inch is shown in half its pixels", sharp?.controller?.view.frame.size == NSSize(width: 200, height: 100), "\(sharp?.controller?.view.frame.size ?? .zero)")
        check("the window tells the pixels", sharp?.controller?.window?.subtitle == "400 × 200", sharp?.controller?.window?.subtitle ?? "nil")
        sharp?.close()
        let held = open(file("held.jpg", bytes("public.jpeg", [drawn(120, 80)], [kCGImagePropertyOrientation: 6])!)), upright = held?.controller?.view
        check("a photo held upright stands upright", upright?.frame.size == NSSize(width: 80, height: 120) && red(colour(upright?.image, 0.5, 0.2)) && blue(colour(upright?.image, 0.5, 0.8)), "\(upright?.frame.size ?? .zero)")
        held?.close()

        // fit and zoom
        guard let big = open(file("big.png", bytes("public.png", [drawn(4000, 1000)])!)), let c = big.controller, let small = open(plain), let s = small.controller else { print("FAIL open"); exit(1) }
        func near(_ a: CGFloat, _ b: CGFloat) -> Bool { abs(a - b) < 0.01 }
        check("a large picture is shown whole", near(c.scroll.magnification, c.scroll.frame.width / 4000), "\(c.scroll.magnification)")
        check("a small one is not enlarged, and stands in the middle", s.scroll.magnification == 1 && near(s.scroll.documentVisibleRect.midX, 60) && near(s.scroll.documentVisibleRect.midY, 40), "\(s.scroll.magnification) \(s.scroll.documentVisibleRect)")
        s.fitPage(nil)
        check("Zoom to Fit enlarges it", near(s.scroll.magnification, min(s.scroll.frame.width / 120, s.scroll.frame.height / 80)), "\(s.scroll.magnification)")
        c.window!.setContentSize(NSSize(width: 600, height: 500)); c.window!.layoutIfNeeded()
        check("a smaller window shows it whole again", near(c.scroll.magnification, c.scroll.frame.width / 4000), "\(c.scroll.magnification) \(c.scroll.frame.width)")
        c.actualSize(nil)
        check("Actual Size", c.scroll.magnification == 1 && c.fit == .chosen)
        c.zoomIn(nil); let larger = c.scroll.magnification; c.zoomOut(nil); c.zoomOut(nil)
        check("Zoom In and Out go by the step", near(larger, 1.25) && near(c.scroll.magnification, 0.8), "\(larger) \(c.scroll.magnification)")
        c.window!.setContentSize(NSSize(width: 700, height: 500)); c.window!.layoutIfNeeded()
        check("a zoom that was chosen stays when the window changes", near(c.scroll.magnification, 0.8), "\(c.scroll.magnification)")
        for _ in 0..<60 { c.zoomOut(nil) }
        check("the zoom ends at its smallest", near(c.scroll.magnification, 0.01), "\(c.scroll.magnification)")
        let nine = NSMenuItem(title: "Last Tab", action: #selector(PictureWindowController.fitPage(_:)), keyEquivalent: "9")
        check("the menus are a picture's, and command-9 is Zoom to Fit again", CommandTable.kind(of: c.window) == "picture" && c.validateMenuItem(nine) && nine.title == "Zoom to Fit", nine.title)
        let board = NSPasteboard(name: NSPasteboard.Name("pdfmdedit-smoke-picture-\(getpid())"))
        s.put(on: board)
        check("Copy puts the picture on the pasteboard", NSImage(pasteboard: board)?.size == NSSize(width: 120, height: 80))
        board.releaseGlobally()
        big.close()

        // written again by a script
        let url = plain, before = small.reloads
        try! bytes("public.png", [drawn(300, 100)])!.write(to: url)
        check("a rewritten picture is shown again by itself", PDFSmoke.wait(15) { small.reloads > before } && s.view.frame.size == NSSize(width: 300, height: 100), "\(s.view.frame.size)")
        let whole = bytes("public.png", [drawn(500, 400)])!, reads = small.reloads
        try! whole.prefix(whole.count / 2).write(to: url)
        check("a half-written one leaves the old picture, and the window says so", PDFSmoke.wait(15) { s.stale } && s.view.frame.size == NSSize(width: 300, height: 100) && s.window?.subtitle.contains("cannot be read") == true, s.window?.subtitle ?? "")
        try! whole.write(to: url)
        check("... until it is whole", PDFSmoke.wait(15) { small.reloads > reads } && s.view.frame.size == NSSize(width: 500, height: 400) && s.window?.subtitle == "500 × 400", s.window?.subtitle ?? "")
        small.close()

        // more than one picture in a file
        if let pages = open(file("pages.tif", bytes("public.tiff", [drawn(120, 80), drawn(60, 90)])!)), let p = pages.controller {
            check("a TIFF of two pages says so", p.window?.subtitle == "120 × 80, page 1 of 2", p.window?.subtitle ?? "")
            p.goToNextPage(nil); p.goToNextPage(nil)
            check("Next Page shows the last one and stays there", p.page == 1 && p.view.frame.size == NSSize(width: 60, height: 90))
            p.goToPreviousPage(nil)
            check("Previous Page goes back", p.page == 0 && p.view.frame.size == NSSize(width: 120, height: 80))
            pages.close()
        } else { check("a TIFF of two pages opened", false) }
        if let gif = open(file("moving.gif", bytes("com.compuserve.gif", [drawn(120, 80), drawn(120, 80, clear: true)])!)), let g = gif.controller {
            let frames = (g.view.image?.representations.first as? NSBitmapImageRep)?.value(forProperty: .frameCount) as? Int
            check("a moving GIF is one picture with its frames, and it moves", frames == 2 && g.view.animates && g.window?.subtitle == "120 × 80", "\(frames ?? 0) \(g.window?.subtitle ?? "")")
            gif.close()
        } else { check("a moving GIF opened", false) }
        let clear = open(file("clear.png", bytes("public.png", [drawn(120, 80, clear: true)])!))
        check("a see-through picture has light squares behind it, another one none", clear?.controller?.view.seeThrough == true && !s.view.seeThrough)
        clear?.close()
        print(failures == 0 ? "PICTURE SMOKE OK" : "PICTURE SMOKE FAILED (\(failures))")
        exit(failures == 0 ? 0 : 1)
    }
}
