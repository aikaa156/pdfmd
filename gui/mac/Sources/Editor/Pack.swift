import Cocoa

/// File > Save as .mdz: the document's folder in one file. It runs as an export does (`ExportController`), with pdfmd's `--share-whole`: everything is in until it is left out,
/// and the folder stays as it is. What is in it and how large it is pdfmd says first (`--share-list`); the studio's window has every row of that list, this one the two that
/// make a file large: pictures, and what is kept of old versions.
struct PackPlan: Equatable {
    enum Pictures: Int, CaseIterable {
        case all, used, none
        var title: String { ["All", "Only those in use", "None"][rawValue] }
    }
    static let format = ExportFormat(id: "mdz", title: ".mdz", ext: "mdz", words: ["--share", "--share-whole"], engine: nil, path: [])

    var total = 0, pictures = 0, old = 0

    /// What `--share-list --share-whole --json` printed; nil when it is no such list.
    init?(said: String) {
        let answer = PdfmdTool.json(said)
        guard let rows = answer["rows"] as? [[String: Any]], let total = answer["total_bytes"] as? Int else { return nil }
        func size(_ kinds: Set<String>) -> Int { rows.filter { kinds.contains($0["kind"] as? String ?? "") }.reduce(0) { $0 + ($1["size_bytes"] as? Int ?? 0) } }
        self.total = total; pictures = size(["pictures"]); old = size(["history", "backups"])
    }

    /// The words for pdfmd that leave something out.
    static func words(_ pictures: Pictures, old: Bool) -> [String] {
        (pictures == .all ? [] : ["--share-with", "pictures=" + (pictures == .used ? "used" : "none")]) + (old ? [] : ["--share-without", "history", "--share-without", "backups"])
    }

    /// Asks pdfmd, not on the main thread. The second answer is why there is no plan.
    static func ask(_ source: URL, command: String) -> (plan: PackPlan?, why: String) {
        let said = PdfmdTool.run(#"eval "$PDFMD_CMD \"\$@\"""#, command: command, interactive: true, timeout: Settings.number("buildTimeout"),
                                 arguments: [source.path, "--share-list", "--share-whole", "--json"], folder: source.deletingLastPathComponent())
        let error = PdfmdTool.json(said)["error"] as? [String: Any]
        return (PackPlan(said: said), error?["message"] as? String ?? "pdfmd did not say what is in the folder; it may be too old for this")
    }
}

/// What stands under the name in the Save panel.
final class PackChoice: NSStackView {
    private let pictures = NSPopUpButton(), old = NSButton(checkboxWithTitle: "", target: nil, action: nil)

    init(_ plan: PackPlan, folder: String) {
        super.init(frame: .zero)
        func size(_ bytes: Int) -> String { ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file) }
        let says = NSTextField(wrappingLabelWithString: "The folder “\(folder)” in one file: \(size(plan.total)) before packing. The folder stays as it is.")
        says.preferredMaxLayoutWidth = 400
        pictures.addItems(withTitles: PackPlan.Pictures.allCases.map(\.title))
        pictures.setAccessibilityLabel("Pictures")
        old.title = "Old versions and backups (\(size(plan.old)))"
        old.state = .on
        let row = NSStackView(views: [NSTextField(labelWithString: "Pictures (\(size(plan.pictures))):"), pictures])
        for (view, shown) in [(says, true), (row, plan.pictures > 0), (old, plan.old > 0)] as [(NSView, Bool)] where shown { addArrangedSubview(view) }
        orientation = .vertical
        alignment = .leading
        edgeInsets = NSEdgeInsets(top: 12, left: 20, bottom: 12, right: 20)
        setFrameSize(fittingSize)
    }
    required init?(coder: NSCoder) { fatalError("not from a nib") }

    var words: [String] { PackPlan.words(.allCases[max(0, pictures.indexOfSelectedItem)], old: old.state == .on) }

    /// For the check: chooses as a hand does.
    func choose(_ which: PackPlan.Pictures, old keeps: Bool) { pictures.selectItem(at: which.rawValue); old.state = keeps ? .on : .off }
    var shown: [String] { arrangedSubviews.map { $0 === old ? "old" : $0 is NSStackView ? "pictures" : "says" } }
}
