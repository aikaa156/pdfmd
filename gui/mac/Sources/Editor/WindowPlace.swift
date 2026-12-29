import Cocoa

/// Remembers the frame of a window for the next one of its kind. AppKit's own way (`setFrameAutosaveName`) did nothing here: a window controller takes the name away again when it is
/// made, and only one window at a time can have a name.
final class PlaceKeeper: NSObject {
    private weak var window: NSWindow?
    private let key: String
    private static var mark = 0

    fileprivate init(_ window: NSWindow, _ name: String) {
        self.window = window; key = "NSWindow Frame " + name
        super.init()
        objc_setAssociatedObject(window, &Self.mark, self, .OBJC_ASSOCIATION_RETAIN)
        for what in [NSWindow.didMoveNotification, NSWindow.didResizeNotification, NSWindow.didEndLiveResizeNotification] { NotificationCenter.default.addObserver(self, selector: #selector(changed), name: what, object: window) }
    }
    static func of(_ window: NSWindow) -> PlaceKeeper? { objc_getAssociatedObject(window, &mark) as? PlaceKeeper }

    fileprivate func take() { if let window, let kept = Settings.store.string(forKey: key) { window.setFrame(from: kept) } else { window?.center() } }
    @objc private func changed() {          // not while it is dragged larger, nor before it is on the screen
        guard let window, window.isVisible, !window.inLiveResize, !window.isMiniaturized, !window.styleMask.contains(.fullScreen) else { return }
        keep()
    }
    func keep() { if let window { Settings.store.set(window.frameDescriptor, forKey: key) } }
}

extension NSWindow {
    /// The frame that the last window of this kind had, else the middle of the screen, and from now on this window's is remembered. To be called when the window has its toolbar: one that
    /// comes later makes the window taller, each time it is opened.
    func takePlace(named name: String) { PlaceKeeper(self, name).take() }

    /// A window that would open exactly over another one of the app steps aside, down and to the right by the height of a title bar, and starts again at the top or the left where the
    /// screen ends. The controllers have
    /// `shouldCascadeWindows` off: AppKit's own step put a second window made in code exactly over the first. A window that was put among the tabs of another one stays where they are.
    func stepAside(from others: [NSWindow]? = nil, on room: NSRect? = nil) {
        guard (tabbedWindows?.count ?? 1) < 2, let room = room ?? (screen ?? NSScreen.main)?.visibleFrame else { return }
        let taken = (others ?? NSApp.windows.filter { $0.isVisible && !$0.isMiniaturized }).filter { $0 !== self }.map { NSPoint(x: $0.frame.minX, y: $0.frame.maxY) }
        let step = NSWindow.frameRect(forContentRect: .zero, styleMask: .titled).height
        var corner = NSPoint(x: frame.minX, y: frame.maxY)
        for _ in taken {
            guard taken.contains(where: { abs($0.x - corner.x) < 1 && abs($0.y - corner.y) < 1 }) else { break }
            corner = NSPoint(x: corner.x + step, y: corner.y - step)
            if corner.x + frame.width > room.maxX { corner.x = room.minX }
            if corner.y - frame.height < room.minY { corner.y = room.maxY }
        }
        if corner != NSPoint(x: frame.minX, y: frame.maxY) { setFrameTopLeftPoint(corner) }
    }
}
