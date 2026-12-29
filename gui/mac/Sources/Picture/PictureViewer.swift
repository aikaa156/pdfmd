import Cocoa
import ImageIO
import UniformTypeIdentifiers

/// True for a file that is a picture macOS can read (PNG, JPEG, GIF, BMP, TIFF, HEIC, WebP and more), by its name. A drawing (SVG) opens as a web page does.
func isPictureFile(_ url: URL) -> Bool {
    guard let type = UTType(filenameExtension: url.pathExtension), type.conforms(to: .image), !type.conforms(to: .svg) else { return false }
    return PictureContents.readable.contains(type.identifier)
}

/// What a picture file holds: one picture, or the pages of a TIFF. A GIF is one picture that moves by itself.
struct PictureContents {
    static let readable = Set(CGImageSourceCopyTypeIdentifiers() as? [String] ?? [])
    private let source: CGImageSource
    private let data: Data
    let pages: Int

    /// Nil for a file that is no picture; with `whole`, also for a PNG or JPEG that is not written to its end yet.
    init?(_ url: URL, whole: Bool = false) {
        guard let data = try? Data(contentsOf: url), !whole || Self.hasEnd(data), let source = CGImageSourceCreateWithData(data as CFData, nil), CGImageSourceGetCount(source) > 0 else { return nil }
        (self.data, self.source) = (data, source)
        pages = CGImageSourceGetType(source).map { $0 as String } == UTType.tiff.identifier ? CGImageSourceGetCount(source) : 1
    }

    /// ImageIO calls half a file complete and draws the rest black (measured for every kind), so the marks at the end are looked for. The other kinds have none:
    /// a half-written one may be seen until the next change is read.
    private static func hasEnd(_ data: Data) -> Bool {
        if data.starts(with: [0x89, 0x50, 0x4e, 0x47]) { return data.range(of: Data("IEND".utf8), options: .backwards) != nil }
        if data.starts(with: [0xff, 0xd8]) { return data.range(of: Data([0xff, 0xd9]), options: .backwards) != nil }
        return true
    }

    struct Page { let image: NSImage, pixels: NSSize, seeThrough: Bool }

    /// A page, turned as the camera held it, in the size its resolution gives (a screenshot of a Retina screen: half its pixels).
    func page(_ index: Int) -> Page? {
        guard let facts = CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any],
              let wide = facts[kCGImagePropertyPixelWidth] as? Double, let high = facts[kCGImagePropertyPixelHeight] as? Double, wide > 0, high > 0 else { return nil }
        let turned = (facts[kCGImagePropertyOrientation] as? Int ?? 1) >= 5
        let pixels = turned ? NSSize(width: high, height: wide) : NSSize(width: wide, height: high)
        func dots(_ key: CFString) -> Double { let d = facts[key] as? Double ?? 72; return d >= 1 ? d : 72 }          // some files say 0
        let across = dots(turned ? kCGImagePropertyDPIHeight : kCGImagePropertyDPIWidth), down = dots(turned ? kCGImagePropertyDPIWidth : kCGImagePropertyDPIHeight)
        let size = NSSize(width: max(1, pixels.width * 72 / across), height: max(1, pixels.height * 72 / down))
        let image: NSImage
        if CGImageSourceGetCount(source) > 1, pages == 1, let moving = NSImage(data: data) {
            image = moving
        } else {
            let whole: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true, kCGImageSourceThumbnailMaxPixelSize: max(wide, high)]
            guard let drawn = CGImageSourceCreateThumbnailAtIndex(source, index, whole as CFDictionary) else { return nil }     // the only call that turns the picture
            image = NSImage(cgImage: drawn, size: size)
        }
        image.size = size
        return Page(image: image, pixels: pixels, seeThrough: facts[kCGImagePropertyHasAlpha] as? Bool ?? false)
    }
}

/// The document behind a picture window: a file that is shown, never changed. It is watched like a PDF: a plot that a script draws again is shown again.
@objc(PictureViewerDocument)
final class PictureViewerDocument: NSDocument {
    static let typeName = "Picture"
    var contents: PictureContents?
    var controller: PictureWindowController?
    private(set) var reloads = 0
    private var shown: FileStamp?
    private var reloadWork: DispatchWorkItem?

    override class var autosavesInPlace: Bool { false }
    override class var readableTypes: [String] { [typeName] + super.readableTypes }   // see EditorDocument
    override class var writableTypes: [String] { [] }
    override class func canConcurrentlyReadDocuments(ofType typeName: String) -> Bool { false }

    override func makeWindowControllers() {
        let c = PictureWindowController(document: self)
        addWindowController(c)
        controller = c
        c.show(page: 0)
    }

    override func read(from url: URL, ofType typeName: String) throws {
        shown = FileStamp(url)   // before the read: a write that lands during it is a change to be seen next
        guard FileManager.default.isReadableFile(atPath: url.path) else { throw NSError(domain: NSCocoaErrorDomain, code: NSFileReadNoPermissionError) }
        guard let c = PictureContents(url), c.page(0) != nil else { throw NSError(domain: NSCocoaErrorDomain, code: NSFileReadCorruptFileError) }
        contents = c
    }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        let readOnly = [#selector(NSDocument.save(_:)), #selector(NSDocument.saveAs(_:)), #selector(NSDocument.revertToSaved(_:)), #selector(NSDocument.printDocument(_:))]
        if let action = item.action, readOnly.contains(action) { return false }
        return super.validateUserInterfaceItem(item)
    }

    override func presentedItemDidChange() {
        DispatchQueue.main.async { [weak self] in self?.fileChanged() }
    }

    func fileChanged() {
        if let url = fileURL, let now = FileStamp(url), now == shown { return }   // only the access time moved
        reloadWork?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.reload() }
        reloadWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(max(0, Settings.int("pictureReloadDebounceMs"))), execute: work)
    }

    /// Reads the file again. One that is no whole picture (half written, deleted) leaves the old one on the screen; the next change is looked at again.
    func reload() {
        reloadWork?.cancel()
        guard let url = fileURL else { return }
        shown = FileStamp(url)
        guard let c = PictureContents(url, whole: true), c.page(0) != nil else { controller?.stale = true; return }
        contents = c
        reloads += 1
        controller?.stale = false
        controller?.show(page: min(controller?.page ?? 0, c.pages - 1))
    }

    override func close() {
        reloadWork?.cancel()
        super.close()
    }
}

/// Keeps a picture that is smaller than the window in its middle.
private final class MiddleClipView: NSClipView {
    override func constrainBoundsRect(_ proposed: NSRect) -> NSRect {
        var r = super.constrainBoundsRect(proposed)
        guard let size = documentView?.frame.size else { return r }
        if size.width < r.width { r.origin.x = (size.width - r.width) / 2 }
        if size.height < r.height { r.origin.y = (size.height - r.height) / 2 }
        return r
    }
}

/// The picture; behind one with see-through parts lie light squares, so that black lines are seen in a dark window too.
final class PictureView: NSImageView {
    var seeThrough = false { didSet { needsDisplay = true } }
    private static let squares = NSColor(patternImage: NSImage(size: NSSize(width: 16, height: 16), flipped: false) { r in
        NSColor.white.setFill(); r.fill()
        NSColor(white: 0.9, alpha: 1).setFill()
        NSRect(x: 0, y: 0, width: 8, height: 8).fill(); NSRect(x: 8, y: 8, width: 8, height: 8).fill()
        return true
    })
    override func draw(_ dirtyRect: NSRect) {
        if seeThrough { Self.squares.setFill(); dirtyRect.fill() }
        super.draw(dirtyRect)
    }
}

final class PictureWindowController: NSWindowController, NSToolbarDelegate, NSMenuItemValidation {
    /// How large the picture is shown: as the window allows but never enlarged (when it is opened), as large as the window allows, or as the person chose.
    enum Fit { case opened, window, chosen }
    let scroll = NSScrollView()
    let view = PictureView()
    private(set) var fit = Fit.opened
    private(set) var page = 0
    private var pixels = NSSize.zero
    var stale = false { didSet { describe() } }
    private var watchers: [NSObjectProtocol] = []

    init(document: PictureViewerDocument) {
        let screenHeight = NSScreen.main?.visibleFrame.height ?? 900
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: min(700, screenHeight - 90)),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.tabbingIdentifier = AppDelegate.tabGroup
        super.init(window: window)
        shouldCascadeWindows = false            // `stepAside` does it
        view.imageScaling = .scaleAxesIndependently
        view.animates = true
        view.isEditable = false
        scroll.contentView = MiddleClipView()
        scroll.documentView = view
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = true
        scroll.autohidesScrollers = true
        scroll.allowsMagnification = true
        scroll.minMagnification = CGFloat(Settings.number("pictureZoomMinPercent") / 100)
        scroll.maxMagnification = max(scroll.minMagnification, CGFloat(Settings.number("pictureZoomMaxPercent") / 100))
        scroll.backgroundColor = Palette.desk
        scroll.contentView.backgroundColor = Palette.desk
        scroll.frame = window.contentLayoutRect
        scroll.autoresizingMask = [.width, .height]
        scroll.postsFrameChangedNotifications = true
        window.contentView = scroll
        let toolbar = NSToolbar(identifier: "pdfmdedit.picture")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        window.toolbar = toolbar
        window.takePlace(named: "pdfmdedit.picturewindow")
        let centre = NotificationCenter.default
        watchers.append(centre.addObserver(forName: NSView.frameDidChangeNotification, object: scroll, queue: nil) { [weak self] _ in self?.fitAgain() })
        watchers.append(centre.addObserver(forName: NSScrollView.didEndLiveMagnifyNotification, object: scroll, queue: nil) { [weak self] _ in self?.fit = .chosen })
    }

    deinit { watchers.forEach(NotificationCenter.default.removeObserver) }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func showWindow(_ sender: Any?) {
        if window?.isVisible == false { window?.stepAside() }
        super.showWindow(sender)
    }

    private var contents: PictureContents? { (document as? PictureViewerDocument)?.contents }

    /// Shows a page of the file. A picture of the same size keeps its zoom and its place (a plot drawn again); any other is fitted, unless the person chose a zoom.
    func show(page index: Int) {
        guard let p = contents?.page(index) else { return }
        page = index
        pixels = p.pixels
        view.image = p.image
        view.seeThrough = p.seeThrough
        if view.frame.size != p.image.size { view.setFrameSize(p.image.size); fitAgain() }
        describe()
    }

    private func describe() {
        let pages = contents?.pages ?? 1
        let size = "\(Int(pixels.width)) × \(Int(pixels.height))"
        window?.subtitle = (pages > 1 ? "\(size), page \(page + 1) of \(pages)" : size) + (stale ? ", the file cannot be read now" : "")
    }

    // MARK: zoom

    private func fitAgain() {
        let size = view.frame.size, room = scroll.frame.size
        guard fit != .chosen, size.width > 0, size.height > 0, room.width > 0, room.height > 0 else { return }
        let scale = min(room.width / size.width, room.height / size.height)
        scroll.magnification = fit == .opened ? min(1, scale) : scale
    }

    private func zoom(to scale: CGFloat) {
        fit = .chosen
        let seen = scroll.documentVisibleRect
        scroll.setMagnification(min(max(scale, scroll.minMagnification), scroll.maxMagnification), centeredAt: NSPoint(x: seen.midX, y: seen.midY))
    }

    private var step: CGFloat { 1 + CGFloat(Settings.number("pictureZoomStepPercent") / 100) }
    @objc func zoomIn(_ sender: Any?) { zoom(to: scroll.magnification * step) }
    @objc func zoomOut(_ sender: Any?) { zoom(to: scroll.magnification / step) }
    @objc func actualSize(_ sender: Any?) { zoom(to: 1) }
    @objc func fitPage(_ sender: Any?) { fit = .window; fitAgain() }

    // MARK: the rest

    @objc func goToNextPage(_ sender: Any?) { if page + 1 < contents?.pages ?? 1 { show(page: page + 1) } }
    @objc func goToPreviousPage(_ sender: Any?) { if page > 0 { show(page: page - 1) } }
    @objc func reloadFile(_ sender: Any?) { (document as? PictureViewerDocument)?.reload() }
    @objc func copy(_ sender: Any?) { put(on: .general) }

    func put(on board: NSPasteboard) {
        guard let image = view.image else { return }
        board.clearContents()
        board.writeObjects([image])
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        switch item.action {
        case #selector(reloadFile(_:)): item.title = "Reload"
        case #selector(fitPage(_:)): item.title = "Zoom to Fit"         // the other windows call this item Last Tab (App.swift)
        case #selector(goToNextPage(_:)): return page + 1 < contents?.pages ?? 1
        case #selector(goToPreviousPage(_:)): return page > 0
        default: break
        }
        return true
    }

    // MARK: toolbar

    private static let zoomOutID = NSToolbarItem.Identifier("picture.zoomOut")
    private static let zoomInID = NSToolbarItem.Identifier("picture.zoomIn")
    private static let fitID = NSToolbarItem.Identifier("picture.fit")

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [Self.zoomOutID, Self.zoomInID, Self.fitID] }
    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { toolbarDefaultItemIdentifiers(toolbar) }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier, willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let looks: [NSToolbarItem.Identifier: (String, String, Selector)] = [
            Self.zoomOutID: ("minus.magnifyingglass", "Zoom Out", #selector(zoomOut(_:))), Self.zoomInID: ("plus.magnifyingglass", "Zoom In", #selector(zoomIn(_:))),
            Self.fitID: ("arrow.up.left.and.arrow.down.right", "Zoom to Fit", #selector(fitPage(_:)))]
        guard let (symbol, label, action) = looks[id] else { return nil }
        let item = NSToolbarItem(itemIdentifier: id)
        item.label = label
        item.toolTip = label
        item.image = NSImage(systemSymbolName: symbol, accessibilityDescription: label)
        item.target = self
        item.action = action
        return item
    }
}
