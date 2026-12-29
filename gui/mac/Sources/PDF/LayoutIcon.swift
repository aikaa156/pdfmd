import Cocoa

/// The small drawings of the page layouts (View > Page Layout, the right-click menu), by the setting's number. A page that goes on below or beside is left open at that edge.
enum LayoutIcon {
    static let size = NSSize(width: 18, height: 16)

    static func image(_ layout: Int) -> NSImage? {
        guard (0...4).contains(layout) else { return nil }
        let image = NSImage(size: size, flipped: true) { _ in
            let path = NSBezierPath()
            path.lineWidth = 1.2
            path.lineJoinStyle = .round
            path.lineCapStyle = .round
            func page(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat) { path.appendRoundedRect(NSRect(x: x, y: y, width: width, height: height), xRadius: 1, yRadius: 1) }
            func line(_ points: [(CGFloat, CGFloat)]) {
                path.move(to: NSPoint(x: points[0].0, y: points[0].1))
                for p in points.dropFirst() { path.line(to: NSPoint(x: p.0, y: p.1)) }
            }
            switch layout {
            case 0: page(4.5, 2, 9, 12)                                                                                         // one
            case 1: page(4.5, 1, 9, 8.5); line([(4.5, 15), (4.5, 12), (13.5, 12), (13.5, 15)])                                  // one, and the next below it
            case 2: page(1.5, 2.5, 15, 11); line([(9, 2.5), (9, 13.5)])                                                         // two
            case 3: page(1.5, 1, 15, 8.5); line([(9, 1), (9, 9.5)]); line([(1.5, 15), (1.5, 12), (16.5, 12), (16.5, 15)]); line([(9, 12), (9, 15)])
            default: page(1.5, 2.5, 8.5, 11); line([(16.5, 2.5), (12.5, 2.5), (12.5, 13.5), (16.5, 13.5)])                      // one, and the next beside it
            }
            NSColor.black.setStroke()
            path.stroke()
            return true
        }
        image.isTemplate = true         // the menu gives it the colour of its words
        return image
    }
}
