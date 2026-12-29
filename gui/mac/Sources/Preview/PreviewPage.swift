import Cocoa
import WebKit

/// The page of the preview at the space bar (`gui/web/preview`) with a file in it. Compiled into the app, for `--smoke-preview`, and into the extension that Finder asks
/// (`Preview/PreviewController.swift`, built by `preview.sh`); so it uses nothing else of the app but the files beside it.
/// The extension lives in a sandbox: it reads the file it is given, its own bundle, Colophon's settings and the folders with the person's themes, and no more.
enum PreviewPage {
    static let settingsDomain = "io.github.aliperdehan.pdfmdedit"

    /// `folder` is a copy of `gui/web`, or the part of it that the extension carries (preview, syntax, themes, js/colours.js).
    /// `pictures` answers the page when the file is an archive whose pictures are to be shown.
    static func script(for file: URL, folder: URL, settings: UserDefaults?, withPictures: Bool = true) throws -> (script: String, pictures: Pictures?) {
        func json(_ path: String) throws -> Any { try JSONSerialization.jsonObject(with: Data(contentsOf: folder.appendingPathComponent(path))) }
        let defaults = try json("preview/defaults.json") as? [String: String] ?? [:], table = try json("syntax/syntaxes.json")
        let roles = ((table as? [String: Any])?["roles"] as? [[String: Any]] ?? []).compactMap { $0["key"] as? String }
        var own: [String: String] = [:]
        for key in Array(defaults.keys) + roles.flatMap({ ["color.\($0)", "category.\($0)"] }) {
            if let v = settings?.object(forKey: key) { own[key] = (v as? NSNumber)?.stringValue ?? v as? String }
        }
        var themes: [String: Any] = [:]
        for key in ["theme", "themeDark"] { if let name = own[key] ?? defaults[key], !name.isEmpty, let t = theme(name, folder) { themes[name] = t } }
        let least = 1.0, most = max(least, Double(own["previewMaxKB"] ?? "") ?? Double(defaults["previewMaxKB"] ?? "") ?? least) * 1024
        let read = try document(file, most: Int(min(most, Double(Int32.max))))
        var given: [String: Any] = ["name": read.name, "text": read.text, "cut": read.cut, "table": table, "themes": themes, "defaults": defaults, "settings": own]
        if let problem = read.problem { given["problem"] = problem }
        var pictures: Pictures?
        if withPictures, let archive = read.archive, (own["previewPictures"] ?? defaults["previewPictures"]) == "1" {
            let mb = [own["previewPicturesMB"], defaults["previewPicturesMB"]].compactMap { Double($0 ?? "") }.first { $0.isFinite && $0 > 0 } ?? 0
            let pixels = [own["previewPictureMegapixels"], defaults["previewPictureMegapixels"]].compactMap { Double($0 ?? "") }.first { $0.isFinite && $0 >= 0 } ?? 0
            pictures = Pictures(archive, from: read.name, most: Int(min(mb * 1_048_576, Double(Int32.max))), megapixels: pixels); given["pictures"] = true
        }
        let data = try JSONSerialization.data(withJSONObject: given)
        return ("window.PREVIEW = " + String(decoding: data, as: UTF8.self) + ";", pictures)
    }

    struct Document { var name: String, text = "", cut = false, problem: String? = nil, archive: MdzArchive? = nil }

    /// What a file shows: its text; of an `.mdz` that of its first file, or a sentence that says why there is none.
    static func document(_ file: URL, most: Int) throws -> Document {
        guard file.pathExtension.lowercased() == "mdz" else { let read = try text(of: file, most: most); return Document(name: file.lastPathComponent, text: read.text, cut: read.cut) }
        do {
            let archive = try MdzArchive(file), first = try archive.first(), data = try archive.contents(first, most: most).data
            guard !data.contains(0) || data.starts(with: [0xFF, 0xFE]) || data.starts(with: [0xFE, 0xFF]) else { throw MdzProblem("", "its first file, \u{201c}\(first.name)\u{201d}, is no text") }
            let read = text(of: data, most: most)
            return Document(name: first.name, text: read.text, cut: read.cut, archive: archive)
        } catch let problem as MdzProblem { return Document(name: file.lastPathComponent, problem: "This file cannot be shown: \(problem.message).") }
    }

    /// The pictures of an archive, for the page: it sends the addresses in the order of the text and gets a `data:` address or nothing for each. A picture counts as often as it stands there,
    /// and what a damaged one cost counts too, so the setting bounds the time and the memory of any file.
    final class Pictures: NSObject, WKScriptMessageHandlerWithReply {
        private let archive: MdzArchive, from: String, megapixels: Double
        /// Called when the page has got pictures.
        var given: (() -> Void)?
        private var left: Int, made: [String: (address: String, size: Int)?] = [:]
        init(_ archive: MdzArchive, from: String, most: Int, megapixels: Double) { self.archive = archive; self.from = from; left = most; self.megapixels = megapixels }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
            let got = (message.body as? [[String: Any]] ?? []).map { one($0["to"] as? String ?? "", exact: $0["exact"] as? Bool ?? false) }
            replyHandler(got.map { $0 ?? NSNull() as Any }, nil)
            if got.contains(where: { $0 != nil }) { given?() }
        }
        private func one(_ to: String, exact: Bool) -> String? {
            guard let entry = archive.picture(to, exact: exact, from: from), let type = MdzArchive.type(entry.name) else { return nil }
            if made[entry.name] == nil {                         // each one is unpacked once
                guard entry.size <= left else { return nil }
                let before = archive.work
                if let read = try? archive.contents(entry, most: left), read.whole, type == "image/svg+xml" ? PictureCheck.svg(read.data) : PictureCheck.pixels(read.data, most: megapixels) { made[entry.name] = ("data:\(type);base64," + read.data.base64EncodedString(), read.data.count) } else { made[entry.name] = .some(nil); left = max(0, left - (archive.work - before)) }
            }
            guard let picture = made[entry.name] ?? nil, picture.size <= left else { return nil }
            left -= picture.size; return picture.address
        }
    }

    /// How large a window the preview asks for: Finder keeps it to the screen.
    static func size(folder: URL?, settings: UserDefaults?) -> NSSize {
        func side(_ key: String) -> CGFloat? { number(key, folder: folder, settings: settings, zero: false).map { CGFloat($0) } }
        return NSSize(width: side("previewWindowWidth") ?? 800, height: side("previewWindowHeight") ?? 700)      // the numbers here only where the page is missing too
    }

    /// A number of the settings, or its default where it makes no sense; `zero` is whether 0 does.
    static func number(_ key: String, folder: URL?, settings: UserDefaults?, zero: Bool = true) -> Double? {
        let defaults = folder.flatMap { try? Data(contentsOf: $0.appendingPathComponent("preview/defaults.json")) }.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: String] } ?? [:]
        let own = settings?.object(forKey: key).flatMap { ($0 as? NSNumber)?.doubleValue ?? Double("\($0)") }
        return [own, Double(defaults[key] ?? "")].compactMap { $0 }.first { $0.isFinite && ($0 > 0 || zero && $0 == 0) }
    }

    private static func theme(_ name: String, _ folder: URL) -> Any? {
        guard !name.contains("/") else { return nil }
        // the real home: in the sandbox NSHomeDirectory() is the extension's own folder
        let home = URL(fileURLWithPath: getpwuid(getuid()).map { String(cString: $0.pointee.pw_dir) } ?? NSHomeDirectory()), support = home.appendingPathComponent("Library/Application Support")
        for place in [support.appendingPathComponent("pdfmdedit/Themes"), support.appendingPathComponent("CotEditor/Themes"), folder.appendingPathComponent("themes")] {
            if let d = try? Data(contentsOf: place.appendingPathComponent(name + ".cottheme")), let t = try? JSONSerialization.jsonObject(with: d) { return t }
        }
        return nil
    }

    /// The beginning of a file, in whatever encoding it is.
    static func text(of file: URL, most: Int) throws -> (text: String, cut: Bool) {
        let handle = try FileHandle(forReadingFrom: file); defer { try? handle.close() }
        return text(of: try handle.read(upToCount: most + 1) ?? Data(), most: most)
    }
    /// The same for the bytes of one, of which there is one more than `most` when it goes on.
    private static func text(of bytes: Data, most: Int) -> (text: String, cut: Bool) {
        var data = bytes
        let cut = data.count > most
        if cut { data = data.prefix(data.lastIndex(of: 10).map { $0 + 1 } ?? most) }      // whole lines
        if let s = String(data: data, encoding: .utf8) { return (s, cut) }
        var found: NSString?
        let encoding = NSString.stringEncoding(for: data, encodingOptions: [.allowLossyKey: false], convertedString: &found, usedLossyConversion: nil)
        return (encoding != 0 ? found as String? ?? "" : String(decoding: data, as: UTF8.self), cut)
    }

    /// What the page shows once its pictures stand, so that the text does not jump in an open window; nil where the page does not run.
    static func state(of web: WKWebView, _ done: @escaping (String?) -> Void) {
        web.callAsyncJavaScript("await PreviewPage.stands(); return JSON.stringify(PreviewPage.state())", in: nil, in: .page) { done((try? $0.get()) as? String) }
    }

    /// A web view that shows the file; the document's links lead nowhere, and nothing is stored.
    static func view(for file: URL, folder: URL, settings: UserDefaults?, withPictures: Bool = true, frame: NSRect, delegate: WKNavigationDelegate, given: (() -> Void)? = nil) throws -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let page = try script(for: file, folder: folder, settings: settings, withPictures: withPictures)
        configuration.userContentController.addUserScript(WKUserScript(source: page.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        if let pictures = page.pictures { pictures.given = given; configuration.userContentController.addScriptMessageHandler(pictures, contentWorld: .page, name: "pictures") }
        let web = WKWebView(frame: frame, configuration: configuration)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = delegate
        web.loadFileURL(folder.appendingPathComponent("preview/index.html"), allowingReadAccessTo: folder)
        return web
    }
}
