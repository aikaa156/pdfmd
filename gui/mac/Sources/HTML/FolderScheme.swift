import Foundation
import UniformTypeIdentifiers
import WebKit

/// The files of a few folders for a page that may read nothing else: `colophon-preview:` and the file's path is its address. A web view can be given one folder of the
/// disk; the preview's page lies in a folder of its own and shows a document's pictures from another. Nothing comes from the net: every answer carries the policy.
final class FolderScheme: NSObject, WKURLSchemeHandler {
    static let name = "colophon-preview"
    static let policy = "default-src \(name): data: blob: 'unsafe-inline'; script-src 'none'; form-action 'none'"
    /// What may be read: these folders and what is below them, a link that leads out of them excepted.
    var folders: [URL] = []
    private var asked = Set<ObjectIdentifier>()

    static func address(_ file: URL) -> URL { changed(file, "file", to: name) ?? file }
    /// The file that such an address names; nil: it is another kind of address.
    static func file(_ address: URL) -> URL? { changed(address, name, to: "file") }
    private static func changed(_ url: URL, _ from: String, to scheme: String) -> URL? {
        guard url.scheme?.lowercased() == from, var parts = URLComponents(url: url, resolvingAgainstBaseURL: true) else { return nil }
        parts.scheme = scheme
        return parts.url
    }

    /// Where the file really is: links followed, its name as the disk writes it.
    private static func real(_ path: String) -> String? {
        guard let found = realpath(path, nil) else { return nil }
        defer { free(found) }
        return String(cString: found)
    }

    private static func readable(_ file: URL, in folders: [URL]) -> String? {
        guard let path = real(file.path) else { return nil }
        return folders.contains { real($0.path).map { path.hasPrefix($0.hasSuffix("/") ? $0 : $0 + "/") } == true } ? path : nil
    }

    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let id = ObjectIdentifier(task), folders = folders, request = task.request
        asked.insert(id)
        DispatchQueue.global(qos: .userInitiated).async {
            let answer = Self.answer(request, folders)
            DispatchQueue.main.async { [weak self] in
                guard self?.asked.remove(id) != nil else { return }          // a task that was stopped takes no answer
                guard let (response, data) = answer else { task.didFailWithError(URLError(.fileDoesNotExist)); return }
                task.didReceive(response); task.didReceive(data); task.didFinish()
            }
        }
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) { asked.remove(ObjectIdentifier(task)) }

    private static func answer(_ request: URLRequest, _ folders: [URL]) -> (URLResponse, Data)? {
        guard let address = request.url, let file = file(address), let path = readable(file, in: folders), let whole = try? Data(contentsOf: URL(fileURLWithPath: path), options: .mappedIfSafe) else { return nil }
        var type = UTType(filenameExtension: file.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
        if type == "text/html" { type += "; charset=utf-8" }
        var headers = ["Content-Type": type, "Content-Security-Policy": policy, "Cache-Control": "no-store", "Accept-Ranges": "bytes", "X-DNS-Prefetch-Control": "off"]
        var part = whole, status = 200
        // sound and film are asked for in pieces: bytes=FIRST-LAST, the last left out for "to the end"
        if let range = request.value(forHTTPHeaderField: "Range"), range.hasPrefix("bytes="), !range.contains(",") {
            let ends = range.dropFirst(6).split(separator: "-", omittingEmptySubsequences: false).map { Int($0) }
            if ends.count == 2, let first = ends[0], first < whole.count {
                let last = min(ends[1] ?? whole.count - 1, whole.count - 1)
                if last >= first { part = whole.subdata(in: first..<last + 1); status = 206; headers["Content-Range"] = "bytes \(first)-\(last)/\(whole.count)" }
            }
        }
        headers["Content-Length"] = String(part.count)
        return HTTPURLResponse(url: address, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers).map { ($0, part) }
    }
}
