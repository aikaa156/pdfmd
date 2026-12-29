import Cocoa
import Compression
import WebKit

/// The part of `--smoke-preview` for an `.mdz`: the reader (`Preview/MdzArchive.swift`) with good, damaged and hostile archives, which are made here byte by byte, and the page with
/// the pictures of one. With `--cases tests/fixtures/mdz-first-cases.json` the choice of the first file too; tests/test_preview.py holds pdfmd to the same cases.
enum PreviewArchiveSmoke {
    struct Part {
        var name: Data, data: Data, deflated = true, flags: UInt16 = 0x800, method: UInt16?, size: UInt32?, packed: UInt32?, crc: UInt32?, extra = Data(), mode: UInt32 = 0o100644, inner: Data?
        init(_ name: String, _ data: Data) { self.name = Data(name.utf8); self.data = data }
        init(_ name: String, _ text: String = "x") { self.init(name, Data(text.utf8)) }
        func with(_ change: (inout Part) -> Void) -> Part { var p = self; change(&p); return p }
    }

    static func deflate(_ data: Data) -> Data {
        guard !data.isEmpty else { return Data([3, 0]) }
        var out = [UInt8](repeating: 0, count: data.count + 1024)
        let n = data.withUnsafeBytes { compression_encode_buffer(&out, out.count, $0.bindMemory(to: UInt8.self).baseAddress!, data.count, nil, COMPRESSION_ZLIB) }
        return Data(out.prefix(n))
    }
    static func crc(_ data: Data) -> UInt32 {
        var c = ~UInt32(0)
        for b in data { c ^= UInt32(b); for _ in 0..<8 { c = c & 1 == 1 ? (c >> 1) ^ 0xEDB8_8320 : c >> 1 } }
        return ~c
    }

    static func zip(_ parts: [Part], before: Data = Data(), comment: Data = Data()) -> Data {
        var out = before, directory = Data()
        func put(_ d: inout Data, _ values: [(UInt32, Int)]) { for (v, n) in values { for k in 0..<n { d.append(UInt8(v >> (8 * UInt32(k)) & 255)) } } }
        for p in parts {
            let body = p.deflated ? deflate(p.data) : p.data, at = UInt32(out.count - before.count), method = p.method ?? (p.deflated ? 8 : 0)
            let shared: [(UInt32, Int)] = [(UInt32(p.flags), 2), (UInt32(method), 2), (0, 4), (p.crc ?? crc(p.data), 4), (p.packed ?? UInt32(body.count), 4), (p.size ?? UInt32(p.data.count), 4), (UInt32(p.name.count), 2)]
            put(&out, [(0x0403_4b50, 4), (20, 2)] + shared + [(0, 2)]); out += p.inner ?? p.name; out += body
            put(&directory, [(0x0201_4b50, 4), (0x0314, 2), (20, 2)] + shared + [(UInt32(p.extra.count), 2), (0, 2), (0, 2), (0, 2), (p.mode << 16, 4), (at, 4)]); directory += p.name + p.extra
        }
        let at = UInt32(out.count - before.count)
        out += directory; put(&out, [(0x0605_4b50, 4), (0, 4), (UInt32(min(parts.count, 65535)), 2), (UInt32(min(parts.count, 65535)), 2), (UInt32(directory.count), 4), (at, 4), (UInt32(comment.count), 2)])
        return out + comment
    }

    static func picture(_ type: NSBitmapImageRep.FileType = .png, side: Int = 40) -> Data {
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        for x in 0..<side { for y in 0..<side { rep.setColor(NSColor(deviceRed: 0.2, green: CGFloat(x) / CGFloat(side), blue: 0.7, alpha: 1), atX: x, y: y) } }
        return rep.representation(using: type, properties: [:])!
    }
    static func heic() -> Data? {
        let out = NSMutableData()
        guard let image = NSBitmapImageRep(data: picture())?.cgImage, let to = CGImageDestinationCreateWithData(out, "public.heic" as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(to, image, nil); return CGImageDestinationFinalize(to) ? out as Data : nil
    }

    private static func check(_ name: String, _ ok: Bool, _ detail: String = "") { PreviewSmoke.check(name, ok, detail) }
    private static func js(_ web: WKWebView, _ code: String) -> String { PreviewSmoke.js(web, code) }

    /// Which drawings are given to the page, and which stay a box: those that can multiply themselves, and what cannot be read for sure.
    private static func pictures() {
        func drawing(_ inside: String, _ before: String = "") -> Data { Data((before + "<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" width=\"9\" height=\"9\">" + inside + "</svg>").utf8) }
        func nested(_ levels: Int, _ each: Int, _ one: (Int) -> String) -> String { "<defs><g id=\"a0\"><path d=\"M0 0\"/></g>" + (1..<levels).map { n in "<g id=\"a\(n)\">" + String(repeating: one(n - 1), count: each) + "</g>" }.joined() + "</defs>" + one(levels - 1) }
        let doctype = "<?xml version=\"1.0\" encoding=\"utf-8\" standalone=\"no\"?>\n<!DOCTYPE svg PUBLIC \"-//W3C//DTD SVG 1.1//EN\"\n  \"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd\">\n"
        let glyphs = (0..<60).map { "<path id=\"DejaVuSans-\($0)\" d=\"\(String(repeating: "Q 31 66 26 62 ", count: 40))z\" transform=\"scale(0.015625)\"/>" }.joined()
        let plot = "<metadata><rdf:RDF xmlns:rdf=\"r\"/></metadata><defs><style type=\"text/css\">*{stroke-linejoin: round; stroke-linecap: butt}</style></defs><g id=\"figure_1\"><!-- 0.0 -> <use> --><defs>\(glyphs)<path id=\"m1\" d=\"M 0 3 z\" style=\"stroke: #1f77b4\"/></defs>"
            + "<g clip-path=\"url(#p1)\">" + (0..<3000).map { "<use xlink:href=\"#m1\" x=\"\($0)\" style=\"fill: #1f77b4\"/>" }.joined() + "</g>" + (0..<2000).map { "<use xlink:href=\"#DejaVuSans-\($0 % 60)\"/>" }.joined() + "</g><defs><clipPath id=\"p1\"><rect width=\"3\" height=\"3\"/></clipPath></defs>"
        let ref: (Int) -> String = { "<use href=\"#a\($0)\"/>" }
        for (what, data, good) in [
            ("a plain one", drawing("<path d=\"M0 0 L9 9\" fill='url(#g)'/><linearGradient id=\"h\"/><linearGradient id=\"g\" xlink:href=\"#h\"/><text>a &#62; b &amp; c \\ url(</text>"), true),
            ("one that Matplotlib writes, with its glyphs", drawing(plot, doctype), true),
            ("a few in one another", drawing(nested(3, 3, ref)), true),
            ("nine levels of ten", drawing(nested(9, 10, ref)), false),
            ("... with a prefix and capitals", drawing(nested(9, 10) { "<svg:USE xlink:HREF = '#a\($0)' />" }), false),
            ("... by masks", drawing(nested(9, 10) { "<rect mask=\"url( '#a\($0)' )\"/>" }), false),
            ("... in a style, with quotes written as codes", drawing(nested(9, 10) { "<rect style=\"clip-path:URL(&quot;#a\($0)&quot;)\"/>" }), false),
            ("one large thing many times", drawing("<g id=\"a\">" + String(repeating: "<a/>", count: 3000) + "</g>" + String(repeating: "<use href=\"#a\"/>", count: 3000)), false),
            ("a mark at each of many points", drawing("<marker id=\"a\">" + String(repeating: "<a/>", count: 1000) + "</marker><g marker-mid=\"url(#a)\"><path d=\"M0 0 " + String(repeating: "1 1 ", count: 100_000) + "\"/></g>"), false),
            ("an arrow", drawing("<marker id=\"a\"><path d=\"M0 0 L1 1\"/></marker><path d=\"M0 0 L9 9\" style=\"marker-end:url(#a)\"/>"), true),
            ("sixty arrows on long lines", drawing("<marker id=\"a\"><path d=\"M0 0 L1 1\"/></marker>" + String(repeating: "<path marker-start=\"url(#a)\" style=\"fill:none;marker-end:url(#a)\" d=\"M0 0 " + String(repeating: "1 1 ", count: 500) + "\"/>", count: 60)), true),
            ("no arrow, and a gradient, as Inkscape writes it", drawing("<linearGradient id=\"g1\">" + String(repeating: "<stop/>", count: 1000) + "</linearGradient><path style=\"marker:none;fill:url(#g1)\" d=\"M0 0 " + String(repeating: "1 1 ", count: 100_000) + "\"/>"), true),
            ("an arrow for a group of many lines", drawing("<marker id=\"a\">" + String(repeating: "<a/>", count: 1000) + "</marker><g marker-end=\"url(#a)\">" + String(repeating: "<path/>", count: 3000) + "</g>"), false),
            ("marks in a style, with a comment before", drawing("<marker id=\"a\">" + String(repeating: "<a/>", count: 1000) + "</marker><path style=\"fill:none;/**/Marker : url(#a)\" d=\"M0 0 " + String(repeating: "1 1 ", count: 100_000) + "\"/>"), false),
            ("a tab in a name", drawing("<g id=\"a\t1\"/>"), false), ("a line break in one", drawing("<g id=\"a\n1\"/>"), false), ("a blank in a reference", drawing("<use href=\"#a 1\"/>"), false), ("... in url", drawing("<g mask=\"url(#a 1)\"/>"), false),
            ("a drawing in a style", drawing("<g style=\"background-image:url(data:image/svg+xml;base64,AAAA)\"/>"), false), ("... in capitals and quotes", drawing("<g style='background:URL( \"DATA:x\")'/>"), false), ("one in an address", drawing("<use href=\" Data:image/svg+xml,x\"/>"), false),
            ("... with a code in it", drawing("<use href=\"d&#10;ata:x\"/>"), false), ("a reference to its own page", drawing("<use href=\"about:blank#a\"/>"), false), ("a variable of CSS", drawing("<g style=\"--m:url(#a);mask:var(--m)\"/>"), false), ("a mask taken from above", drawing("<g style=\"mask:inherit\"/>"), false), ("... after a comment and many blanks", drawing("<g style=\"/**/mask:/**/" + String(repeating: " ", count: 50) + "inherit\"/>"), false), ("a colour from above", drawing("<g fill=\"inherit\"/>"), true),
            ("a link to a page", drawing("<a href=\"https://example.org/data/x?a=1&amp;b=2\"/>"), true),
            ("a name with a bracket", drawing("<g fill=\"url(#a(b)\"/>"), false), ("one without its end", drawing("<g fill=\"url(#a\"/>"), false), ("two names of one element", drawing("<g id=\"a\" id=\"b\"/>"), false),
            ("a circle", drawing("<g id=\"a\"><use href=\"#a\"/></g>"), false),
            ("a name written as a code", drawing("<g id=\"&#97;\"/><use href=\"#a\"/>"), false), ("... and in the reference", drawing("<g id=\"a\"/><use href=\"&#35;a\"/>"), false), ("... and with a percent sign", drawing("<g id=\"a\"/><use href=\"#%61\"/>"), false),
            ("url with a CSS escape", drawing("<g id=\"a\"/><g mask=\"u\\72l(#a)\"/>"), false), ("url in a style sheet", drawing("<style>rect { mask: url(#a) }</style>"), false), ("... in CDATA", drawing("<style><![CDATA[rect { mask: u\\72l(#a) }]]></style>"), false),
            ("CSS that moves", drawing("<style>@Keyframes a { }</style>"), false),
            ("entities", drawing("&a;", "<!DOCTYPE svg [<!ENTITY a \"b\">]>"), false), ("an internal subset", drawing("", "<!doctype svg [ ]>"), false), ("a style sheet of its own", drawing("", "<?xml-stylesheet href=\"#a\"?>"), false),
            ("another encoding", drawing("", "<?xml version=\"1.0\" encoding=\"ISO-2022-JP\"?>"), false), ("UTF-16", String(decoding: drawing(""), as: UTF8.self).data(using: .utf16)!, false), ("no UTF-8", drawing("") + [0xFF], false),
            ("a tag that does not end", Data("<svg><g id=\"".utf8), false), ("tags across one another", Data("<svg><g></svg></g>".utf8), false), ("nothing", Data(), false), ("text only", Data("svg".utf8), false),
        ] + ["image-set", "-webkit-image-set", "image", "cross-fade", "element", "src"].flatMap({ f in [("\(f)( in a style", drawing("<g style=\"mask:\(f)('x')\"/>"), false), ("\(f)( in a style sheet", drawing("<style>g { mask: \(f)('x') }</style>"), false)] }) + ["pattern", "filter", "image", "foreignObject", "animate", "animateTransform", "animateMotion", "set", "x:Pattern"].map({ ("<\($0)>", drawing("<\($0)/>"), false) }) as [(String, Data, Bool)] {
            let began = Date(), got = PictureCheck.svg(data)
            check("a drawing: \(what)", got == good && Date().timeIntervalSince(began) < 5, "\(got) \(Date().timeIntervalSince(began))")
        }
        // a million bytes of each shape that could cost more than its length
        func many(_ one: String) -> String { String(repeating: one, count: 1_000_000 / one.utf8.count) }
        let half = 40_000
        for (what, inside) in [
            ("url( in url(", "<g fill=\"" + many("url(#") + "\"/>"), ("url(#a)", "<g fill=\"" + many("url(#a)") + "\"/>"), ("blanks in url(", "<g fill=\"url(" + many(" ") + "\"/>"), ("declarations", "<g style=\"" + many("a:b;") + "\"/>"), ("marks", "<g style=\"" + many("marker:url(#a);") + "\"/>"),
            ("quotes as codes", "<g style=\"" + many("&quot;") + "\"/>"), ("a long name", "<g id=\"" + many("a") + "\"/>"), ("a long name often", "<g id=\"" + String(repeating: "a", count: 500_000) + "\">" + String(repeating: "<use href=\"#a\"/>", count: 30_000) + "</g>"),
            ("attributes", "<g " + many("a='' ") + "/>"), ("prefixes", "<" + many("a:") + "/>"), ("openings", many("<")), ("tags that stay open", many("<g>")), ("elements", many("<g/>")), ("comments", many("<!---->")), ("comments that stay open", many("<!--")),
            ("instructions", many("<?a?>")), ("instructions that stay open", many("<?a")), ("CDATA in a style", "<style>" + many("<![CDATA[a]]>") + "</style>"), ("style sheets", many("<style>a</style>")), ("doctypes", many("<!DOCTYPE a>")),
            ("names in one another, and what they refer to", (0..<half).map { "<g id=\"a\($0)\">" }.joined() + many("<use href=\"#b\"/>").prefix(200_000 / 17 * 17) + String(repeating: "</g>", count: half) + (0..<half).map { "<use href=\"#a\($0)\"/>" }.joined()),
        ] {
            let data = drawing(inside), began = Date(); _ = PictureCheck.svg(data); let took = Date().timeIntervalSince(began)
            check("a drawing of a million bytes, \(what): soon told", took < 2, "\(took) s")
        }
        // two hundred thousand names in one another, each with all the references in it
        let began = Date(); _ = PictureCheck.svg(drawing((0..<100_000).map { "<g id=\"a\($0)\">" }.joined() + (0..<100_000).map { "<use href=\"#a\($0)\"/>" }.joined() + String(repeating: "</g>", count: 100_000)))
        check("a drawing made to take the check long does not", Date().timeIntervalSince(began) < 5, "\(Date().timeIntervalSince(began))")
        let signs = Array("<>\"'/=&#:!-[] \u{0}".utf8); var seed: UInt64 = 3; let whole = drawing(plot.prefix(3000) + "")
        for _ in 0..<3000 { var d = whole; for _ in 0..<3 { seed = seed &* 6364136223846793005 &+ 1442695040888963407; d[Int((seed >> 33) % UInt64(d.count))] = signs[Int((seed >> 20) % UInt64(signs.count))] }; _ = PictureCheck.svg(d) }
        check("damaged drawings are read or refused", true)

        let small = picture(side: 1000)
        check("a picture's pixels are counted", PictureCheck.pixels(small, most: 1) && !PictureCheck.pixels(small, most: 0.9) && PictureCheck.pixels(small, most: 0))
        check("... of every type, and what tells none is refused", [NSBitmapImageRep.FileType.gif, .jpeg, .bmp, .tiff].allSatisfy { PictureCheck.pixels(picture($0), most: 1) && !PictureCheck.pixels(picture($0), most: 0.001) } && !PictureCheck.pixels(Data("no picture".utf8), most: 1) && !PictureCheck.pixels(Data(), most: 1))
        // a header that says 60000 x 60000, with nothing behind it
        var header = small; for at in [16, 20] { header.replaceSubrange(at..<(at + 4), with: [0, 0, 0xEA, 0x60]) }
        var sum = crc(header.subdata(in: 12..<29)).bigEndian; header.replaceSubrange(29..<33, with: Data(bytes: &sum, count: 4))
        check("... from the header alone", !PictureCheck.pixels(header, most: 50))
    }

    /// The page that hangs: a copy of it with a loop in its script, so that nothing in the program is there for this check only.
    private static func loader(_ dir: URL, _ folder: URL, _ settings: UserDefaults, _ file: URL) {
        func hung(_ name: String, _ line: String) -> URL {
            let to = dir.appendingPathComponent(name), script = to.appendingPathComponent("preview/preview.js")
            try? FileManager.default.copyItem(at: folder, to: to)
            if let s = try? String(contentsOf: script, encoding: .utf8) { try? (s + "\n" + line).write(to: script, atomically: true, encoding: .utf8) }
            return to
        }
        func process(_ web: WKWebView?) -> pid_t { autoreleasepool { web?.value(forKey: "_webProcessIdentifier") as? pid_t ?? 0 } }          // a view that a pool of this check held would live on
        func gone(_ p: pid_t) -> Bool { p > 0 && PDFSmoke.wait(30) { kill(p, 0) != 0 } }
        func words(_ l: PreviewLoader) -> String { autoreleasepool { l.web.map { js($0, "[document.querySelector('#preview h1').textContent, document.querySelectorAll('#preview img').length, document.querySelectorAll('#preview .picture').length].join()") } ?? "no page" } }
        let place = NSView(frame: NSRect(x: 0, y: 0, width: 800, height: 700)); var told = 0
        settings.set(1, forKey: "previewSeconds")

        var l = PreviewLoader(file, folder: folder, settings: settings, into: place) { _ in told += 1 }
        autoreleasepool { l.start() }
        check("a page that answers is shown with its picture", PDFSmoke.wait(10) { told == 1 } && words(l) == "Head,1,1", words(l))
        _ = PDFSmoke.wait(2.5) { false }
        check("... and stays", words(l) == "Head,1,1" && told == 1, words(l))
        var old = process(l.web); autoreleasepool { l.web?.evaluateJavaScript("for (;;) {}") }
        check("one that hangs later gives way to one without pictures", PDFSmoke.wait(10) { process(l.web) != old && l.web != nil } && PDFSmoke.wait(5) { words(l) == "Head,0,1" } && told == 1, words(l))
        check("... and its process ends", gone(old))
        l.stop(); check("stopping says nothing a second time", told == 1)

        told = 0; l = PreviewLoader(file, folder: hung("hung", "if (window.PREVIEW.pictures) PreviewPage.stands().then(() => { for (;;) {} });"), settings: settings, into: place) { _ in told += 1 }
        autoreleasepool { l.start() }; _ = PDFSmoke.wait(0.9) { process(l.web) > 0 }; old = process(l.web)
        check("a page that hangs from the start: the text without pictures", PDFSmoke.wait(10) { told > 0 } && words(l) == "Head,0,1", "told \(told) times")
        check("... said once, one view in the window, and the process ended", !PDFSmoke.wait(2) { told != 1 } && place.subviews.count == 1 && gone(old), "\(told) \(place.subviews.count)")
        l.stop()

        told = 0; l = PreviewLoader(file, folder: hung("hung2", "if (window.PREVIEW.pictures) window.webkit.messageHandlers.pictures.postMessage([{ to: 'p.png' }]); for (;;) {}"), settings: settings, into: place) { _ in told += 1 }
        autoreleasepool { l.start() }
        check("the page without pictures has all the time it wants", !PDFSmoke.wait(5) { told > 0 } && place.subviews.first is WKWebView, "told \(told) times")
        l.stop()
        settings.set(0.3, forKey: "previewSeconds"); told = 0
        let slow = hung("slow", "").appendingPathComponent("preview/preview.js"), busy = "{ const until = Date.now() + 2000; while (Date.now() < until); }\n"
        if let s = try? String(contentsOf: slow, encoding: .utf8) { try? (busy + s).write(to: slow, atomically: true, encoding: .utf8) }
        for f in [write(dir, "slow.md", "# Head\n"), file] {
            told = 0; l = PreviewLoader(f, folder: dir.appendingPathComponent("slow"), settings: settings, into: place) { _ in told += 1 }
            autoreleasepool { l.start() }
            check("slow is not hung: \(f.pathExtension)", PDFSmoke.wait(15) { told == 1 } && words(l).hasPrefix(f == file ? "Head,1" : "Head,0"), words(l))
            l.stop()
        }
        settings.set(1, forKey: "previewSeconds")

        // Finder closes the window: the loader is let go, answered or not
        for (what, line) in [("while it hangs", "if (window.PREVIEW.pictures) for (;;) {}"), ("after it was shown", "")] {
            settings.set(0, forKey: "previewSeconds"); var gone1: pid_t = 0
            autoreleasepool {
                var one: PreviewLoader? = PreviewLoader(file, folder: hung("closed\(line.count)", line), settings: settings, into: place) { _ in }
                one?.start(); _ = PDFSmoke.wait(3) { false }; gone1 = process(one?.web); one = nil
            }
            check("a preview that is closed \(what) leaves no process", gone1 > 0 && PDFSmoke.wait(5) { kill(gone1, 0) != 0 })
        }

        settings.set(0, forKey: "previewSeconds"); told = 0
        l = PreviewLoader(file, folder: dir.appendingPathComponent("hung"), settings: settings, into: place) { _ in told += 1 }
        autoreleasepool { l.start() }; _ = PDFSmoke.wait(0.9) { process(l.web) > 0 }; old = process(l.web)
        check("no limit, no end", !PDFSmoke.wait(3) { told > 0 })
        autoreleasepool { l.stop() }; check("... until it is stopped", told == 1 && place.subviews.isEmpty && gone(old), "\(told) \(place.subviews.count)")
        settings.removeObject(forKey: "previewSeconds")
        told = 0; l = PreviewLoader(file, folder: dir.appendingPathComponent("nowhere"), settings: settings, into: place) { _ in told += 1 }
        autoreleasepool { l.start() }; check("without the page the text stands there", told == 1 && place.subviews.first is NSScrollView); l.stop()
    }

    private static func write(_ dir: URL, _ name: String, _ text: String) -> URL { let u = dir.appendingPathComponent(name); try? Data(text.utf8).write(to: u); return u }

    static func run(_ dir: URL, _ folder: URL, _ settings: UserDefaults, cases: String?) {
        var number = 0
        func write(_ data: Data) -> URL { number += 1; let u = dir.appendingPathComponent("z\(number).mdz"); try? data.write(to: u); return u }
        func write(_ parts: [Part]) -> URL { write(zip(parts)) }
        /// The first file's name and text, or the code of what is wrong.
        func first(_ url: URL, most: Int = 1 << 20) -> String {
            do { let z = try MdzArchive(url), e = try z.first(), d = try z.contents(e, most: most); return e.name + ": " + String(decoding: d.data, as: UTF8.self) + (d.whole ? "" : " ...") }
            catch let p as MdzProblem { return p.message.isEmpty ? "no words" : p.code } catch { return "\(error)" }
        }
        func says(_ name: String, _ data: Data, _ expected: String, most: Int = 1 << 20) { let got = first(write(data), most: most); check(name, got == expected, String(got.prefix(200))) }

        // the reader
        let long = String(repeating: "line of text\n", count: 9000)
        says("an .mdz: a deflated and a stored file are read", zip([Part("a.md", long)]), "a.md: " + long)
        says("... stored", zip([Part("a.md", long).with { $0.deflated = false }]), "a.md: " + long)
        says("... an empty one", zip([Part("a.md", "")]), "a.md: ")
        says("... with a comment at its end, and with something before it", zip([Part("a.md")], before: Data("#!/bin/sh\n".utf8), comment: Data("said".utf8)), "a.md: x")
        says("... no more of it than is asked for", zip([Part("a.md", long)]), "a.md: line of te ...", most: 9)
        says("a name in the old character set", zip([Part("a.md"), Part("").with { $0.name = Data([0x82, 0x2e, 0x70, 0x6e, 0x67]); $0.flags = 0 }]), "a.md: x")
        says("... and one that claims to be UTF-8 and is not", zip([Part("a.md"), Part("").with { $0.name = Data([0x82, 0x2e, 0x70, 0x6e, 0x67]) }]), "ERR_ZIP_INVALID")
        says("a wrong checksum", zip([Part("a.md").with { $0.crc = 1 }]), "ERR_ZIP_INVALID")
        says("a size that is too small", zip([Part("a.md", long).with { $0.size = 5 }]), "ERR_ZIP_INVALID")
        says("a size that is too large", zip([Part("a.md", long).with { $0.size = 4_000_000_000 }]), "ERR_ZIP_INVALID")
        says("... stored", zip([Part("a.md", long).with { $0.deflated = false; $0.size = 4_000_000_000; $0.packed = 4_000_000_000 }]), "ERR_ZIP_INVALID")
        says("an encrypted file", zip([Part("a.md"), Part("b.png").with { $0.flags = 0x801 }]), "ERR_ZIP_ENCRYPTED")
        says("a method nobody knows", zip([Part("a.md"), Part("b.png").with { $0.method = 99 }]), "ERR_ZIP_INVALID")
        says("one that pdfmd reads and the preview does not, elsewhere", zip([Part("a.md"), Part("b.png").with { $0.method = 14 }]), "a.md: x")
        says("... and in the first file", zip([Part("a.md").with { $0.method = 14 }]), "ERR_ZIP_INVALID")
        says("sizes of 64 bits", zip([Part("a.md").with { $0.size = 0xFFFF_FFFF }]), "ERR_ZIP_INVALID")
        says("another name before the file than in the list", zip([Part("a.md").with { $0.inner = Data("b.md".utf8) }]), "ERR_ZIP_INVALID")
        says("a first file that is a link", zip([Part("index.md", "/etc/passwd").with { $0.mode = 0o120777 }, Part("a.md")]), "a.md: x")
        says("no archive", Data("%PDF-1.7 and so on, long enough to be a file".utf8), "ERR_ZIP_INVALID")
        says("an empty file", Data(), "ERR_ZIP_INVALID")
        check("a file that is not there", first(dir.appendingPathComponent("none.mdz")) == "ERR_ZIP_INVALID", first(dir.appendingPathComponent("none.mdz")))
        let bomb = zip([Part("a.md", Data(count: 60_000_000))]), began = Date()
        let opened = try? MdzArchive(write(bomb)), some = try? opened.flatMap { z in try z.contents(z.first(), most: 1000) }
        check("a bomb is unpacked as far as is asked for", some?.data.count == 1001 && some?.whole == false && Date().timeIntervalSince(began) < 5 && (opened?.work ?? .max) < 1 << 20, "\(String(describing: some?.data.count)) \(String(describing: opened?.work))")
        // deflate blocks that hold nothing, a great many of them
        says("a file that unpacks to nothing for ever", zip([Part("a.md", Data(repeating: 0, count: 4_000_000)).with { $0.deflated = false; $0.method = 8; $0.size = 10 }]), "ERR_ZIP_INVALID")
        var deep: [Part] = []; for n in 0..<30 { deep.append(Part("\(n)" + String(repeating: "/a", count: 30_000))) }
        let start = Date(), answer = first(write(deep + [Part("a.md")]))
        check("names of 30,000 folders do not take for ever", answer == "a.md: x" && Date().timeIntervalSince(start) < 20, "\(answer.prefix(80)) \(Date().timeIntervalSince(start))")

        says("... and more than a million folders in all are refused", zip((0..<40).map { Part("\($0)" + String(repeating: "/a", count: 30_000)) } + [Part("a.md")]), "ERR_LIMIT_EXCEEDED")
        for (what, extra, good) in [("whole", [0x77, 0x77, 2, 0, 1, 2], true), ("a rest too short for one", [0x77, 0x77, 2, 0, 1, 2, 9, 9, 9], true), ("longer than there is", [0x77, 0x77, 50, 0, 1, 2], false), ("the second of two", [0x77, 0x77, 0, 0, 1, 0, 1, 0], false)] as [(String, [UInt8], Bool)] {
            says("an extra field, \(what)", zip([Part("a.md").with { $0.extra = Data(extra) }]), good ? "a.md: x" : "ERR_ZIP_INVALID")
        }

        pictures()
        loader(dir, folder, settings, write([Part("a.md", "# Head\n\n![](p.png)\n"), Part("p.png", picture())]))

        // damage of every kind: an answer each time, and no crash
        let whole = zip([Part("manifest.json", "{\"entryPoint\": \"a.md\"}"), Part("a.md", String(long.prefix(300))), Part("b/c.png", picture(side: 4))])
        for n in 0..<whole.count { _ = first(damaged(dir, whole.prefix(n))) }
        check("cut short anywhere", first(write(whole.prefix(whole.count - 1))) == "ERR_ZIP_INVALID" && first(write(whole.prefix(60))) == "ERR_ZIP_INVALID")
        var seed: UInt64 = 7; func next(_ n: Int) -> Int { seed = seed &* 6364136223846793005 &+ 1442695040888963407; return Int((seed >> 33) % UInt64(n)) }
        for _ in 0..<6000 { var d = whole; for _ in 0...next(3) { d[next(d.count)] = [0, 255, UInt8(next(256))][next(3)] }; _ = first(damaged(dir, d)) }
        check("6,000 damaged copies are read or refused", true)

        // which file is the first
        if let cases, let list = try? JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: cases))) as? [[String: Any]], !list.isEmpty {
            for c in list {
                let parts = (c["files"] as? [[String]] ?? []).map { Part($0[0], $0[1]) }, got: String?
                do { let z = try MdzArchive(write(parts)); got = try z.first().name } catch { got = nil }
                check("first file: \(c["case"] as? String ?? "?")", got.map { Array($0.utf8) } == (c["first"] as? String).map { Array($0.utf8) }, got ?? "none")
            }
        } else { check("the cases of the first file are there", cases == nil); print("note: the cases of the first file were not given (--cases ../../tests/fixtures/mdz-first-cases.json)") }

        // what a picture's address means
        if let z = try? MdzArchive(write(["t/r.md", "t/p.png", "up.png", "t/a b.png", "t/50%.png", "t/a#1.png", "e\u{301}.png", "t/x.pdf", "t/s.SVG"].map { Part($0) } + [Part("t/l.png").with { $0.mode = 0o120777 }])) {
            for (address, exact, name) in [("p.png", false, "t/p.png"), ("./p.png?v=1#x", false, "t/p.png"), ("../up.png", false, "up.png"), ("../t/../up.png", false, "up.png"), ("a%20b.png", false, "t/a b.png"), ("a b.png", true, "t/a b.png"),
                                           ("50%.png", false, "t/50%.png"), ("a#1.png", false, "t/a#1.png"), ("a%231.png", false, "t/a#1.png"), ("../\u{e9}.png", false, "e\u{301}.png"), ("s.SVG", false, "t/s.SVG"),
                                           ("a%20b.png", true, nil), ("../../up.png", false, nil), ("%2e%2e/%2e%2e/up.png", false, nil), ("/up.png", false, nil), ("/t/p.png", false, nil), ("..\\up.png", false, nil), ("P.png", false, nil), ("https://e.x/p.png", false, nil),
                                           ("//e.x/p.png", false, nil), ("file:p.png", false, nil), ("data:image/png;base64,AA", false, nil), ("x.pdf", false, nil), ("r.md", false, nil), ("l.png", false, nil), ("no.png", false, nil), ("", false, nil), ("..", false, nil), ("p.png/", false, nil)] as [(String, Bool, String?)] {
                let got = z.picture(address, exact: exact, from: "t/r.md")?.name
                check("address \(address)\(exact ? " (a name)" : "")", got == name, got ?? "none")
            }
        } else { check("the archive with addresses opens", false) }

        // the page
        let svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"30\" height=\"20\" onload=\"parent.hit = 1\"><script>parent.hit = 2</script><rect width=\"30\" height=\"20\" fill=\"red\"/></svg>"
        let webp = Data(base64Encoded: "UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")!, pixels = picture()
        func words(_ list: [String]) -> String { "# Head\n\n" + list.joined(separator: "\n\n") + "\n" }
        func shown(_ web: WKWebView, _ count: Int) -> Bool { PDFSmoke.wait(10) { js(web, "document.querySelectorAll('#preview img').length") == "\(count)" } }
        let good = ["![Beside *it*](p.png)", "Text ![in a line](../up.png){width=50%} goes on.", "![](s.svg)", "![[a b.png|20]]", "![](w.webp) ![](g.gif) ![](j.JPG) ![](b.bmp) ![](t.tiff)"]
        let bad = ["![](no.png)", "![](../../out.png)", "![](https://example.org/x.png)", "![Broken](crc.png)", "![](noise.png)", "![](lies.png)", "![](link.png)", "![](use.svg)", "![](wide.png)"]
        var parts = [Part("t/r.md", words(good + bad)), Part("manifest.json", "{\"entryPoint\": \"t/r.md\"}"), Part("t/p.png", pixels), Part("up.png", picture(side: 2000)).with { $0.deflated = false }, Part("t/s.svg", svg), Part("t/a b.png", pixels),
                     Part("t/w.webp", webp), Part("t/g.gif", picture(.gif)), Part("t/j.JPG", picture(.jpeg)), Part("t/b.bmp", picture(.bmp)), Part("t/t.tiff", picture(.tiff)),
                     Part("t/crc.png", pixels).with { $0.crc = 1 }, Part("t/noise.png", "no picture"), Part("t/lies.png", pixels).with { $0.size = 9 }, Part("t/link.png", "p.png").with { $0.mode = 0o120777 }]
        var many = "<svg xmlns=\"http://www.w3.org/2000/svg\"><g id=\"a0\"/>"; for n in 1..<9 { many += "<g id=\"a\(n)\">" + String(repeating: "<use href=\"#a\(n - 1)\"/>", count: 10) + "</g>" }
        parts += [Part("t/use.svg", many + "</svg>"), Part("t/wide.png", picture(side: 2100))]; settings.set(4.2, forKey: "previewPictureMegapixels")
        let file = write(parts)
        if let (_, web) = PreviewSmoke.open(file, folder, settings) {
            check("an .mdz is shown as a Markdown file is", js(web, "[PreviewPage.state().view, PreviewPage.state().switch, document.querySelector('#preview h1').textContent].join()") == "preview,true,Head", js(web, "document.body.innerText.slice(0, 300)"))
            check("with its pictures, of every type", shown(web, 9), js(web, "document.querySelector('#preview').innerHTML.replace(/base64,[^\"]*/g, '').slice(0, 1500)"))
            check("... no wider than the text, or as wide as the text says", js(web, "[...document.querySelectorAll('#preview img')].slice(0, 4).map((i, n) => { const w = i.getBoundingClientRect().width, text = document.querySelector('#preview h1').getBoundingClientRect().width; return n === 1 ? text > 300 && Math.abs(w - text / 2) < 1 : Math.round(w) }).join()") == "40,true,30,20",      // a scroll bar that always stands there takes from the text's width
                  js(web, "[...document.querySelectorAll('#preview img')].map(i => i.getBoundingClientRect().width).join()"))
            check("... with the words under one that stands alone, and in the line none", js(web, "[...document.querySelectorAll('#preview .caption')].map(c => c.innerHTML).join('|')") == "Beside <em>it</em>", js(web, "[...document.querySelectorAll('#preview .caption')].map(c => c.innerHTML).join('|')"))
            check("every other picture is a box with its name", js(web, "[...document.querySelectorAll('#preview .picture:not(.shown)')].map(b => b.innerText.replace(/\\s+/g, ' ')).join('|')") == "Picture no.png|Picture ../../out.png|Picture https://example.org/x.png|Picture crc.png Broken|Picture noise.png|Picture lies.png|Picture link.png|Picture use.svg|Picture wide.png", js(web, "[...document.querySelectorAll('#preview .picture:not(.shown)')].map(b => b.innerText.replace(/\\s+/g, ' ')).join('|')"))
            check("a drawing runs nothing", js(web, "[window.hit === undefined, document.querySelectorAll('#preview svg, #preview script').length].join()") == "true,0")
            check("only data: may be a picture", js(web, "(() => { let n = 0; document.addEventListener('securitypolicyviolation', () => n++); const said = []; document.addEventListener('securitypolicyviolation', e => said.push(e.blockedURI)); window.__v = () => n; window.__w = () => said.join(); for (const a of ['https://example.org/x.png', 'preview.css']) new Image().src = a; return 1; })()") == "1" && PDFSmoke.wait(5) { js(web, "__v()") == "2" }, js(web, "__w()"))
            check("the source is the first file, to the letter", js(web, "(PreviewPage.show('source'), document.querySelector('#source code').textContent)") == words(good + bad))
        } else { check("the page of an .mdz opens", false) }
        settings.set("source", forKey: "previewFirst")
        if let (_, web) = PreviewSmoke.open(file, folder, settings) {
            var said = "", done = false
            web.callAsyncJavaScript("PreviewPage.show('preview'); await PreviewPage.stands(); return PreviewPage.state().pictures", in: nil, in: .page) { said = "\($0)"; done = true }
            check("the page says when its pictures stand, so that the window opens without a jump", PDFSmoke.wait(10) { done } && said.contains("(9)") && PreviewSmoke.state(web).contains("\"pictures\":9"), said)
        } else { check("the page that begins with the source opens", false) }
        settings.removeObject(forKey: "previewFirst"); settings.removeObject(forKey: "previewPictureMegapixels")
        if #available(macOS 14, *), let photo = heic() {
            if let (_, web) = PreviewSmoke.open(write([Part("a.md", "![](p.heic)"), Part("p.heic", photo)]), folder, settings) { check("... and one from a phone (HEIC)", shown(web, 1)) } else { check("the page with a HEIC opens", false) }
        }

        settings.set(0.01, forKey: "previewPicturesMB")
        let big = Part("big.png", Data((0..<20_000).map { UInt8(truncatingIfNeeded: $0 &* 7919 >> 3) })), three = "![](big.png)\n\n" + String(repeating: "![](p.png)\n\n", count: 200)
        let fits = Int(0.01 * 1_048_576) / pixels.count
        if let (_, web) = PreviewSmoke.open(write([Part("a.md", three), big, Part("p.png", pixels)]), folder, settings) {
            check("pictures up to the size in Settings, a repeated one counted each time", shown(web, fits) && !PDFSmoke.wait(1) { js(web, "document.querySelectorAll('#preview img').length") != "\(fits)" }, js(web, "document.querySelectorAll('#preview img').length") + " not \(fits)")
        } else { check("the page with many pictures opens", false) }
        settings.removeObject(forKey: "previewPicturesMB"); settings.set(0, forKey: "previewPictures")
        if let (_, web) = PreviewSmoke.open(file, folder, settings) { check("... and none when Settings say so", !PDFSmoke.wait(1) { js(web, "document.querySelectorAll('#preview img').length") != "0" } && js(web, "document.querySelectorAll('#preview .picture').length") == "18", js(web, "document.querySelectorAll('#preview .picture').length")) } else { check("the page without pictures opens", false) }
        settings.removeObject(forKey: "previewPictures")

        parts[0] = Part("t/r.md", "# <b>x</b>\n\n" + String(repeating: "word\n", count: 1000)); settings.set(1, forKey: "previewMaxKB")
        if let (_, web) = PreviewSmoke.open(write(parts), folder, settings) { check("a long first file is shown up to the size in Settings", js(web, "[document.querySelectorAll('#preview .more').length, document.querySelector('#preview').textContent.length < 1200].join()") == "1,true") } else { check("the page of a long .mdz opens", false) }
        settings.removeObject(forKey: "previewMaxKB")
        if let (_, web) = PreviewSmoke.open(write([Part("main.tex", "\\section{A} % said"), Part("manifest.json", "{\"pdfmd\": {\"main\": \"main.tex\"}}")]), folder, settings) {
            check("a first file that is not Markdown shows its source", js(web, "[PreviewPage.state().view, PreviewPage.state().switch, PreviewPage.state().syntax, document.querySelectorAll('#source .syn-comment').length].join()") == "source,false,tex,1", js(web, "JSON.stringify(PreviewPage.state())"))
        } else { check("the page of a TeX project opens", false) }
        for (name, data, word) in [("no archive", Data("nothing of the kind, a long line of text".utf8), "no ZIP"), ("nothing to choose", zip([Part("<i>a.md"), Part("b.md")]), "holds <"), ("two files", zip([Part("a.md"), Part("b.md")]), "which of its files"),
                                   ("a first file that is no text", zip([Part("a.docx", Data([80, 75, 0, 0, 1])), Part("manifest.json", "{\"pdfmd\": {\"main\": \"a.docx\"}}")]), "a.docx")] {
            if let (_, web) = PreviewSmoke.open(write(data), folder, settings) {
                let text = js(web, "document.body.innerText.trim()")
                check("\(name): the window says so in one sentence", text.hasPrefix("This file cannot be shown: ") && text.contains(word) && text.hasSuffix(".") && !text.contains("\n") && js(web, "[document.querySelectorAll('main i').length, document.querySelector('#switch').hidden].join()") == "0,true", text)
            } else { check("\(name): the page opens", false) }
        }
    }
    private static func damaged(_ dir: URL, _ data: Data) -> URL { let u = dir.appendingPathComponent("damaged.mdz"); try? data.write(to: u); return u }
}
