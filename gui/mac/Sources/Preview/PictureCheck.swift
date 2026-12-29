import Foundation
import ImageIO

/// Whether a stranger's picture may be given to the page. A drawing of 400 bytes can ask for a thousand million shapes, and a PNG of a few KB for gigabytes of pixels; both would block
/// the page's only thread. What is refused stays a box with its name; what slips through is ended by `PreviewLoader`.
enum PictureCheck {
    /// Bounds of the time and the memory that drawing may take, no settings, since nobody can judge them: a drawing may come to 64 MB once every reference in it is written out, each
    /// element counted as 200 bytes more than its source, about what the page needs for one (so 300,000 elements at most); references are followed 50 deep and a million times.
    fileprivate static let mostSource = 64 << 20, element = 200, mostDeep = 50, mostSteps = 1_000_000
    /// Elements that repeat, load or move something, or bring HTML in.
    fileprivate static let refused: Set = ["pattern", "filter", "image", "feimage", "foreignobject", "animate", "animatetransform", "animatemotion", "animatecolor", "set"]
    /// Functions of CSS that fetch a picture, or put something from elsewhere in their place, by how their names end.
    fileprivate static let fetching = ["image-set", "image", "cross-fade", "element", "src", "var", "attr", "env"]
    private static let encodings: Set = ["utf-8", "utf8", "us-ascii", "ascii", "iso-8859-1"]          // each has the signs of XML as single bytes, and nothing that is left out in reading

    /// The pixels of a picture as its header tells them, against `most` million; 0 is no limit. One that does not tell them is refused.
    static func pixels(_ data: Data, most: Double) -> Bool {
        guard most > 0 else { return true }
        guard let source = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary) else { return false }
        return Set([0, CGImageSourceGetPrimaryImageIndex(source)]).allSatisfy { index in
            guard let said = CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any], let w = (said[kCGImagePropertyPixelWidth] as? NSNumber)?.doubleValue, let h = (said[kCGImagePropertyPixelHeight] as? NSNumber)?.doubleValue else { return false }
            return w > 0 && h > 0 && w * h <= most * 1_000_000
        }
    }

    /// Whether an SVG stays small when it is drawn. It is read by bytes, and whatever is not plain (another encoding, a code where a name should stand, tags that do not match) refuses it.
    static func svg(_ data: Data) -> Bool {
        guard !data.contains(0), String(data: data, encoding: .utf8) != nil else { return false }
        var drawing = Drawing([UInt8](data))
        return drawing.read() && (drawing.cost() ?? .max) <= mostSource
    }

    private struct Drawing {
        /// A part of the source: its bytes, and which elements and references lie in it.
        struct Part { var bytes: Int, elements: Int, references: Range<Int> }
        struct Open { let name: Range<Int>, at: Int, elements: Int, references: Int, isStyle: Bool; var id: String?, markers: [(Int, Times)] = [] }
        /// How often a reference counts: once, for each element inside (the ends of a line), or for each point of each line.
        enum Times { case once, element, point }
        private let b: [UInt8]
        private var elements = 0, open: [Open] = [], parts: [Part] = [], numbers: [String: Int] = [:], targets: [[Int]] = [], references: [(name: Int, times: Int)] = [], style: [UInt8] = [], isStyle = false
        private var known: [Int: Int] = [:], following: Set<Int> = [], steps = 0

        init(_ bytes: [UInt8]) { b = bytes }

        private func at(_ i: Int, _ s: StaticString) -> Bool {          // `s` in small letters
            let n = s.utf8CodeUnitCount; guard i + n <= b.count else { return false }
            for k in 0..<n where Self.small(b[i + k]) != s.utf8Start[k] { return false }
            return true
        }
        private func find(_ s: StaticString, from: Int) -> Int? { var i = from; while i < b.count { if at(i, s) { return i }; i += 1 }; return nil }
        private static func small(_ c: UInt8) -> UInt8 { (65...90).contains(c) ? c | 32 : c }
        private static func text(_ s: some Sequence<UInt8>) -> String { String(decoding: Array(s.map(small)), as: UTF8.self) }
        private static func blank(_ c: UInt8) -> Bool { c == 32 || (9...13).contains(c) }
        private func local(_ r: Range<Int>) -> String { Self.text(b[r].split(separator: 58, omittingEmptySubsequences: false).last ?? []) }          // without its prefix

        /// The elements, their names and what refers to them; false when the drawing is refused.
        mutating func read() -> Bool {
            var i = b.starts(with: [0xEF, 0xBB, 0xBF]) ? 3 : 0
            while i < b.count {
                guard b[i] == 60 else { if isStyle { style.append(b[i]) }; i += 1; continue }
                if at(i, "<!--") { guard let end = find("-->", from: i + 4) else { return false }; i = end + 3; continue }
                if at(i, "<![cdata[") {
                    guard let end = find("]]>", from: i + 9) else { return false }
                    if isStyle { style += b[(i + 9)..<end] }
                    i = end + 3; continue
                }
                if at(i, "<?") {
                    guard let end = find("?>", from: i + 2) else { return false }
                    let said = Self.text(b[i..<end]); i = end + 2
                    if said.hasPrefix("<?xml-stylesheet") { return false }
                    if let word = said.range(of: "encoding") {
                        let value = said[word.upperBound...].split(omittingEmptySubsequences: false) { $0 == "\"" || $0 == "'" }
                        guard value.count > 1, encodings.contains(String(value[1])) else { return false }
                    }
                    continue
                }
                if at(i, "<!doctype") { guard let end = find(">", from: i) else { return false }; if b[i..<end].contains(91) { return false }; i = end + 1; continue }
                guard !at(i, "<!"), let next = tag(i) else { return false }          // "<!ENTITY" and its like
                i = next
            }
            let sheet = Self.text(style)
            return open.isEmpty && elements > 0 && !(["url", "\\", "&", "@import", "keyframes", "inherit", "--"] + PictureCheck.fetching.map { $0 + "(" }).contains { sheet.contains($0) }
        }

        /// One tag; where it ends, or nil.
        private mutating func tag(_ start: Int) -> Int? {
            var i = start + 1; let closing = i < b.count && b[i] == 47; if closing { i += 1 }
            func word(_ i: inout Int) -> Range<Int> { let from = i; while i < b.count, !Self.blank(b[i]), ![47, 60, 61, 62, 34, 39].contains(b[i]) { i += 1 }; return from..<i }
            func space(_ i: inout Int) { while i < b.count, Self.blank(b[i]) { i += 1 } }
            let name = word(&i); guard !name.isEmpty else { return nil }
            if closing {
                space(&i); guard i < b.count, b[i] == 62, let last = open.last, b[last.name] == b[name] else { return nil }
                close(at: i + 1); return i + 1
            }
            let kind = local(name); if PictureCheck.refused.contains(kind) { return nil }
            var one = Open(name: name, at: start, elements: elements, references: references.count, isStyle: kind == "style"); elements += 1
            guard elements <= PictureCheck.mostSource / PictureCheck.element else { return nil }
            while true {
                space(&i); guard i < b.count else { return nil }
                if b[i] == 62 { open.append(one); isStyle = one.isStyle; return i + 1 }
                if b[i] == 47 { guard i + 1 < b.count, b[i + 1] == 62 else { return nil }; open.append(one); close(at: i + 2); return i + 2 }
                let key = word(&i); space(&i); guard !key.isEmpty, i < b.count, b[i] == 61 else { return nil }
                i += 1; space(&i); guard i < b.count, b[i] == 34 || b[i] == 39 else { return nil }
                let quote = b[i], from = i + 1; i = from
                while i < b.count, b[i] != quote { if b[i] == 60 { return nil }; i += 1 }
                guard i < b.count else { return nil }
                guard attribute(local(key), b[from..<i], &one) else { return nil }
                i += 1
            }
        }

        private mutating func attribute(_ key: String, _ value: ArraySlice<UInt8>, _ one: inout Open) -> Bool {
            if key == "id" {          // a raw tab or line break is a blank to the page: no name with one, and no codes
                guard one.id == nil, !value.contains(where: { $0 == 38 || Self.blank($0) }) else { return false }
                one.id = String(decoding: value, as: UTF8.self); return true
            }
            if key == "href" {        // a place in the drawing itself, or a link to a page, of which nothing is loaded; any other address could be a drawing, or this one again
                let trimmed = value.drop(while: Self.blank)
                if trimmed.first == 35 { return refer(trimmed.dropFirst(), .once, &one) }
                let start = Self.text(trimmed.prefix(8)); return start == "https://" || start.hasPrefix("http://")
            }
            guard key == "style" || ["mask", "clip", "fill", "stroke", "marker", "cursor", "filter", "-webkit"].contains(where: { key.hasPrefix($0) }) else { return styled(key, Array(value), &one) }
            let plain = Array(String(decoding: value, as: UTF8.self).replacingOccurrences(of: "&quot;", with: "\"").replacingOccurrences(of: "&apos;", with: "'").utf8)
            guard !plain.contains(92), !plain.contains(38) else { return false }          // a word written in codes
            guard key == "style" else { return styled(key, plain, &one) }
            for part in plain.split(separator: 59) {
                let colon = part.firstIndex(of: 58) ?? part.endIndex
                guard styled(Self.text(part[..<colon].drop(while: Self.blank)), Array(part[colon...]), &one) else { return false }
            }
            return true
        }

        /// The value of one property: what it refers to inside the drawing. Everything else that CSS can fetch or repeat refuses the drawing.
        private mutating func styled(_ property: String, _ value: [UInt8], _ one: inout Open) -> Bool {
            var times = Times.once
            if property.contains("marker") { times = property.hasPrefix("marker-start") || property.hasPrefix("marker-end") ? .element : .point }
            if property.contains("--") { return false }
            let small = value.map(Self.small)
            if !["fill", "stroke", "color", "font", "text"].contains(where: { property.hasPrefix($0) }), Self.text(small).contains("inherit") { return false }          // a mask of the element above once more
            var i = 0
            while let bracket = small[i...].firstIndex(of: 40) {
                let word = small[i..<bracket]; i = bracket + 1
                if PictureCheck.fetching.contains(where: { word.ends($0) }) { return false }
                guard word.ends("url") else { continue }
                func skip() { while i < value.count, Self.blank(value[i]) || value[i] == 34 || value[i] == 39 { i += 1 } }
                skip(); guard i < value.count, value[i] == 35 else { return false }
                let from = i + 1; i = from
                while i < value.count, !Self.blank(value[i]), ![34, 39, 40, 41].contains(value[i]) { i += 1 }
                let to = i; skip()
                guard i < value.count, value[i] == 41, refer(value[from..<to], times, &one) else { return false }
            }
            return true
        }

        private mutating func refer(_ name: ArraySlice<UInt8>, _ times: Times, _ one: inout Open) -> Bool {
            guard references.count < PictureCheck.mostSteps, !name.contains(where: { $0 == 37 || $0 == 38 || Self.blank($0) }) else { return false }
            if times != .once { one.markers.append((references.count, times)) }
            references.append((number(String(decoding: name, as: UTF8.self)), 1)); return true
        }
        private mutating func number(_ name: String) -> Int { if let n = numbers[name] { return n }; let n = targets.count; numbers[name] = n; targets.append([]); return n }

        private mutating func close(at end: Int) {
            guard let last = open.popLast() else { return }
            isStyle = open.last?.isStyle ?? false
            for (r, times) in last.markers { references[r].times = times == .point ? end - last.at : elements - last.elements }          // both go down to the elements inside; points are no more than bytes
            if let id = last.id { targets[number(id)].append(parts.count); parts.append(Part(bytes: end - last.at, elements: elements - last.elements, references: last.references..<references.count)) }
        }

        /// What the drawing comes to with every reference written out, or nil when it is too much, goes in a circle or takes too long to tell.
        mutating func cost() -> Int? { cost(Part(bytes: b.count, elements: elements, references: 0..<references.count), 0) }

        private mutating func cost(_ part: Part, _ deep: Int) -> Int? {
            guard deep < PictureCheck.mostDeep else { return nil }
            var sum = part.bytes + PictureCheck.element * part.elements
            for r in part.references {
                steps += 1; guard steps <= PictureCheck.mostSteps else { return nil }
                for n in targets[references[r].name] {
                    steps += 1; guard steps <= PictureCheck.mostSteps, !following.contains(n) else { return nil }
                    if known[n] == nil { following.insert(n); guard let c = cost(parts[n], deep + 1) else { return nil }; following.remove(n); known[n] = c }
                    let (more, over) = (known[n] ?? 0).multipliedReportingOverflow(by: references[r].times)
                    guard !over, more <= PictureCheck.mostSource else { return nil }
                    sum += more
                }
                guard sum <= PictureCheck.mostSource else { return nil }
            }
            return sum
        }
    }
}

private extension ArraySlice<UInt8> {
    func ends(_ s: String) -> Bool { suffix(s.utf8.count).elementsEqual(s.utf8) }
}
