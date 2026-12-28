import Foundation

/// The settings of a check that needs real ones, because another process or the preview reads them too. Such a domain is named by a path, in the check's own temporary
/// folder: macOS keeps the file of any other name in ~/Library/Preferences and writes it anew some seconds after it was emptied or deleted. So nothing has to be
/// removed there, also when a check fails or crashes, and the app's own domain cannot be meant.
enum CheckDomain {
    static func make(_ check: String) -> String {
        let folder = checkFolder.map { String(cString: $0) } ?? NSTemporaryDirectory()          // removed when the check ends (App/main.swift)
        return (folder as NSString).appendingPathComponent("io.github.aliperdehan.pdfmdedit.\(check).\(UUID().uuidString)")
    }

    /// Whether the person's folder of settings has a file of this domain.
    static func isAmongTheirs(_ domain: String) -> Bool {
        let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Preferences")
        let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
        return names.contains { $0.hasPrefix((domain as NSString).lastPathComponent) }
    }
}
