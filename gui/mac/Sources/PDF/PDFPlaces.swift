import CryptoKit
import Foundation

/// What is remembered of each PDF: the page being read and the zoom that was chosen by hand. The files are named by a fingerprint of their path, so the settings hold no list of what was read.
enum PDFPlaces {
    struct Place { var fit: PDFWindowController.Fit?, page: Int, point: CGPoint }
    private static let key = "pdfPlaces"
    private static func name(_ url: URL) -> String { SHA256.hash(data: Data(url.standardizedFileURL.path.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined() }
    private static var all: [String: [Double]] { Settings.store.dictionary(forKey: key) as? [String: [Double]] ?? [:] }

    static func of(_ url: URL) -> Place? {
        guard Settings.int("pdfRememberFiles") > 0, let v = all[name(url)], v.count == 6, v.allSatisfy(\.isFinite), (0...1e9).contains(v[1]) else { return nil }
        let fit: [Int: PDFWindowController.Fit] = [0: .automatic, 1: .width, 2: .page, 3: .scale(CGFloat(v[5]))]
        return Place(fit: (0...3).contains(v[4]) ? fit[Int(v[4])] : nil, page: Int(v[1]), point: CGPoint(x: v[2], y: v[3]))
    }

    /// The latest `pdfRememberFiles` files stay.
    static func keep(_ url: URL, _ place: Place) {
        let most = Settings.int("pdfRememberFiles")
        var kind = -1.0, scale = 0.0
        switch place.fit { case nil: break; case .automatic: kind = 0; case .width: kind = 1; case .page: kind = 2; case .scale(let s): kind = 3; scale = Double(s) }
        let far = abs(place.point.x) > 1e6 || abs(place.point.y) > 1e6          // PDFKit's "no such value"
        var kept = all
        kept[name(url)] = [Date().timeIntervalSince1970, Double(place.page), far ? 0 : Double(place.point.x), far ? 1e5 : Double(place.point.y), kind, scale]
        while kept.count > max(0, most), let oldest = kept.min(by: { ($0.value.first ?? 0) < ($1.value.first ?? 0) }) { kept[oldest.key] = nil }
        Settings.store.set(kept, forKey: key)
    }
}
