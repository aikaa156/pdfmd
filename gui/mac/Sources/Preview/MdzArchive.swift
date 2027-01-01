import Compression
import Foundation

/// Why an `.mdz` is not shown: pdfmd's name for the reason and the words for the window, which follow "This file cannot be shown:".
struct MdzProblem: Error {
    let code: String, message: String
    init(_ code: String, _ message: String) { self.code = code; self.message = message }
}

/// An `.mdz` for the preview at the space bar, whose sandbox has no Python and no zip program: its list of files, which one is first, and the bytes of one file. A copy in Swift of
/// `lib/pdfmd_mdz/container.py`, `manifest.py` and `entry_of()` of `route.py`, held to the same choice by `tests/fixtures/mdz-first-cases.json`.
/// The file is a stranger's: every offset and size is checked against the file, no stated size is believed or reserved, what comes out is counted, and nothing is written.
final class MdzArchive {
    struct Entry { let name: String, size: Int; fileprivate let raw: ArraySlice<UInt8>, offset: Int, packed: Int, crc: UInt32, method: Int }

    /// Bounds of the format and of the time a hostile file may take, no settings: a list of files this long holds some 150,000 names, more than the ZIP that is read here can (65,535);
    /// pdfmd reads a manifest up to `mdz-max-manifest-mb`, 16 unless it is changed, and the sandbox cannot see that option; nobody nests a manifest five hundred deep;
    /// a name costs memory for each of its folders, and a million of them, some 130 MB, is fifteen for each file of the largest ZIP.
    private static let mostDirectory = 16 << 20, mostManifest = 16 << 20, mostParts = 1_000_000, block = 1 << 16
    fileprivate static let mostDepth = 500

    private(set) var files: [String: Entry] = [:]          // Swift's strings are equal when their NFC is, as `Archive.find` compares them
    /// How many bytes were read or came out so far, whichever is more for each file: what the pictures may cost is counted by it.
    private(set) var work = 0
    private let handle: FileHandle, length: Int

    init(_ url: URL) throws {
        do { handle = try FileHandle(forReadingFrom: url); length = Int(clamping: try handle.seekToEnd()) } catch { throw MdzProblem("ERR_ZIP_INVALID", "it cannot be read") }
        try list()
    }
    deinit { try? handle.close() }

    private static func damaged(_ what: String) -> MdzProblem { MdzProblem("ERR_ZIP_INVALID", what) }
    /// A name for a sentence: not too long, and without signs that do something.
    private static func short(_ name: String) -> String {
        let plain = String(String.UnicodeScalarView(name.unicodeScalars.prefix(80).map { $0.value < 32 || (127..<160).contains($0.value) ? "\u{b7}" : $0 }))
        return "\u{201c}" + plain + (name.unicodeScalars.count > 80 ? "\u{2026}" : "") + "\u{201d}"
    }

    private func bytes(at offset: Int, _ count: Int) throws -> [UInt8] {
        guard offset >= 0, count >= 0, offset <= length, count <= length - offset else { throw Self.damaged("it is damaged: a part of it lies outside the file") }
        var out: [UInt8] = []
        do {
            try handle.seek(toOffset: UInt64(offset))
            while out.count < count, let more = try handle.read(upToCount: count - out.count), !more.isEmpty { out += more }
        } catch { throw Self.damaged("it cannot be read") }
        guard out.count == count else { throw Self.damaged("it is damaged: it ends too early") }
        return out
    }
    private static func number(_ b: [UInt8], _ at: Int, _ size: Int) -> Int { (0..<size).reduce(0) { $0 | Int(b[at + $1]) << (8 * $1) } }

    // ---- the list of files ----------------------------------------------------------------------------------------------------------------------------------------------

    private func list() throws {
        let none = Self.damaged("it is no ZIP archive, which an .mdz is"), wide = Self.damaged("it is a ZIP with 64-bit sizes, which the preview does not read")
        // where the list lies stands in the last 22 bytes, or before a comment; the last such mark counts, as for Python
        let tail = try bytes(at: max(0, length - 65557), min(length, 65557)), mark: [UInt8] = [0x50, 0x4b, 5, 6]
        func marked(_ at: Int) -> Bool { tail[at] == mark[0] && tail[at + 1] == mark[1] && tail[at + 2] == mark[2] && tail[at + 3] == mark[3] }
        guard tail.count >= 22 else { throw none }
        var at = tail.count - 22
        if !(marked(at) && tail[at + 20] == 0 && tail[at + 21] == 0) {
            at = tail.count - 4
            while at >= 0, !marked(at) { at -= 1 }
            guard at >= 0, at + 22 <= tail.count else { throw none }
        }
        let end = length - tail.count + at, size = Self.number(tail, at + 12, 4), stated = Self.number(tail, at + 16, 4)
        if end >= 20, try bytes(at: end - 20, 4) == [0x50, 0x4b, 6, 7] { throw wide }
        let before = end - size - stated          // what stands before the archive proper
        guard before >= 0 else { throw Self.damaged("its list of files is damaged") }
        guard size <= Self.mostDirectory else { throw MdzProblem("ERR_LIMIT_EXCEEDED", "its list of files is too long for the preview") }

        let d = try bytes(at: end - size, size); var i = 0, names = Names()
        while i < size {
            guard i + 46 <= size, d[i] == 0x50, d[i + 1] == 0x4b, d[i + 2] == 1, d[i + 3] == 2 else { throw Self.damaged("its list of files is damaged") }
            let long = Self.number(d, i + 28, 2), next = i + 46 + long + Self.number(d, i + 30, 2) + Self.number(d, i + 32, 2)
            guard next <= size else { throw Self.damaged("its list of files is damaged") }
            // the extra fields, whose stated lengths have to fit, as in Python's zipfile
            var extra = i + 46 + long; let last = extra + Self.number(d, i + 30, 2)
            while last - extra >= 4 { extra += 4 + Self.number(d, extra + 2, 2); guard extra <= last else { throw Self.damaged("its list of files is damaged") } }
            let raw = d[(i + 46)..<(i + 46 + long)], flags = Self.number(d, i + 8, 2), method = Self.number(d, i + 10, 2)
            let packed = Self.number(d, i + 20, 4), full = Self.number(d, i + 24, 4), offset = Self.number(d, i + 42, 4)
            guard let name = Self.name(raw, certain: flags & 0x800 != 0) else { throw Self.damaged("a name in its list of files is no UTF-8 text") }
            guard d[i + 6] <= 63 else { throw Self.damaged("\(Self.short(name)) needs a newer reader of ZIP archives") }
            guard packed != 0xFFFF_FFFF, full != 0xFFFF_FFFF, offset != 0xFFFF_FFFF else { throw wide }
            let folder = raw.last == 47, plain = folder ? String(decoding: Array(name.utf8.dropLast()), as: UTF8.self) : name
            if let why = Self.problem(plain) { throw MdzProblem("ERR_PATH_INVALID", "the name \(Self.short(name)) is not allowed: \(why)") }
            try names.add(plain, folder: folder)
            let kind = d[i + 5] == 3 ? Self.number(d, i + 40, 2) & 0o170000 : 0
            if !folder, kind == 0 || kind == 0o100000 {          // links and other special files are not followed
                if flags & 1 != 0 { throw MdzProblem("ERR_ZIP_ENCRYPTED", "\(Self.short(plain)) is encrypted, which an .mdz may not be") }
                guard [0, 8, 12, 14].contains(method) else { throw Self.damaged("\(Self.short(plain)) is packed by a method that is not read (number \(method))") }      // pdfmd's; 12 and 14 are not unpacked here
                files[plain] = Entry(name: plain, size: full, raw: raw, offset: offset + before, packed: packed, crc: UInt32(Self.number(d, i + 16, 4)), method: method)
            }
            i = next
        }
    }

    /// A name without the mark for UTF-8 is read as such all the same when it can be, else in the old DOS character set.
    private static func name(_ raw: ArraySlice<UInt8>, certain: Bool) -> String? {
        if let s = String(bytes: raw, encoding: .utf8) { return s }
        return certain ? nil : String(bytes: raw, encoding: String.Encoding(rawValue: CFStringConvertEncodingToNSStringEncoding(CFStringEncoding(CFStringEncodings.dosLatinUS.rawValue))))
    }
    private static func parts(_ name: String) -> [String] { name.utf8.split(separator: 47, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) } }      // by bytes: a mark after a slash makes one Character with it

    /// Why a name may not stand in an archive (`name_problem()`).
    private static func problem(_ name: String) -> String? {
        if name.isEmpty { return "it is empty" }
        if name.utf8.first == 47 { return "it starts with a slash" }
        if name.unicodeScalars.contains(where: { $0.value < 32 || (127..<160).contains($0.value) }) { return "it holds a control character" }
        let bad = "\"*:<>?\\|".filter { name.utf8.contains($0.asciiValue!) }
        if !bad.isEmpty { return "it holds " + bad.map(String.init).joined(separator: " ") }
        let all = parts(name)
        if all.contains("..") { return "it leads out of the archive (..)" }
        return all.contains("") || all.contains(".") ? "it has an empty part or a single dot" : nil
    }

    /// The names so far as a tree, so that a name of thirty thousand folders costs its length and no more.
    private struct Names {
        private struct Step: Hashable { let parent: Int, part: String }
        private var steps: [Step: Int] = [:], isFile = [false], count = 0
        mutating func add(_ name: String, folder: Bool) throws {
            let all = MdzArchive.parts(name), clash = MdzProblem("ERR_PATH_CONFLICT", "\(MdzArchive.short(name)) is a file and a folder at once"); var at = 0
            count += all.count
            guard count <= MdzArchive.mostParts else { throw MdzProblem("ERR_LIMIT_EXCEEDED", "its files lie in too many folders for the preview") }
            for (n, part) in all.enumerated() {
                let last = n == all.count - 1
                if let known = steps[Step(parent: at, part: part)] {
                    if last, isFile[known], !folder { throw MdzProblem("ERR_DUPLICATE_PATH", "\(MdzArchive.short(name)) is there twice") }
                    if isFile[known] || (last && !folder) { throw clash }
                    at = known
                } else { steps[Step(parent: at, part: part)] = isFile.count; at = isFile.count; isFile.append(last && !folder) }
            }
        }
    }

    // ---- one file ------------------------------------------------------------------------------------------------------------------------------------------------------

    /// The bytes of a file, `most` + 1 at most: one more than asked for says that it goes on (`whole` is false), and then its checksum is not known to be right.
    func contents(_ entry: Entry, most: Int) throws -> (data: Data, whole: Bool) {
        let name = Self.short(entry.name), broken = Self.damaged("\(name) in it is damaged"), stop = min(entry.size, most) + 1
        guard entry.method == 0 || entry.method == 8 else { throw Self.damaged("\(name) is packed by a method that the preview does not read (number \(entry.method))") }
        let head = try bytes(at: entry.offset, 30), long = Self.number(head, 26, 2), start = entry.offset + 30 + long + Self.number(head, 28, 2)
        guard head[0] == 0x50, head[1] == 0x4b, head[2] == 3, head[3] == 4, try bytes(at: entry.offset + 30, long)[...] == entry.raw, entry.packed <= length - start else { throw broken }
        var out = Data(), taken = 0; defer { work += max(taken, out.count) }
        if entry.method == 0 {
            guard entry.packed == entry.size else { throw broken }
            while out.count < min(stop, entry.packed) { out += try bytes(at: start + out.count, min(Self.block, min(stop, entry.packed) - out.count)) }
        } else {
            let source = UnsafeMutablePointer<UInt8>.allocate(capacity: Self.block), target = UnsafeMutablePointer<UInt8>.allocate(capacity: Self.block), stream = UnsafeMutablePointer<compression_stream>.allocate(capacity: 1)
            defer { source.deallocate(); target.deallocate(); stream.deallocate() }
            guard compression_stream_init(stream, COMPRESSION_STREAM_DECODE, COMPRESSION_ZLIB) == COMPRESSION_STATUS_OK else { throw broken }
            defer { compression_stream_destroy(stream) }
            stream.pointee.src_ptr = UnsafePointer(source); stream.pointee.src_size = 0
            while out.count < stop {
                if stream.pointee.src_size == 0, taken < entry.packed {
                    // Deflate hardly makes anything larger: what takes in twice as much as it gives holds blocks with nothing in them, which could go on for ever.
                    guard taken <= 2 * stop + Self.block else { throw broken }
                    let more = try bytes(at: start + taken, min(Self.block, entry.packed - taken))
                    source.update(from: more, count: more.count); stream.pointee.src_ptr = UnsafePointer(source); stream.pointee.src_size = more.count; taken += more.count
                }
                stream.pointee.dst_ptr = target; stream.pointee.dst_size = Self.block
                let had = stream.pointee.src_size, status = compression_stream_process(stream, taken == entry.packed ? Int32(COMPRESSION_STREAM_FINALIZE.rawValue) : 0), got = Self.block - stream.pointee.dst_size
                out.append(target, count: got)
                if status == COMPRESSION_STATUS_END { break }
                guard status == COMPRESSION_STATUS_OK, got > 0 || stream.pointee.src_size < had || taken < entry.packed else { throw broken }
            }
        }
        if out.count > stop { out = out.prefix(stop) }
        guard out.count <= entry.size else { throw Self.damaged("\(name) in it is larger than it says") }
        if out.count > most { return (out, false) }
        guard out.count == entry.size, Self.checksum(out) == entry.crc else { throw broken }
        return (out, true)
    }

    private static let table: [UInt32] = (0..<256).map { n in var c = UInt32(n); for _ in 0..<8 { c = c & 1 == 1 ? (c >> 1) ^ 0xEDB8_8320 : c >> 1 }; return c }
    private static func checksum(_ data: Data) -> UInt32 { var c = ~UInt32(0); for b in data { c = (c >> 8) ^ table[Int((c ^ UInt32(b)) & 255)] }; return ~c }

    // ---- which file is the first ---------------------------------------------------------------------------------------------------------------------------------------

    private static func isMarkdown(_ name: String) -> Bool { let low = Array(name.lowercased().utf8); return low.reversed().starts(with: ".md".utf8.reversed()) || low.reversed().starts(with: ".markdown".utf8.reversed()) }
    /// The name before its last dot, by bytes: Swift can join a dot with the sign before it.
    private static func stem(_ name: String) -> String { let u = name.utf8; return u.lastIndex(of: 46).map { String(decoding: u[..<$0], as: UTF8.self) } ?? name }
    private static func withoutDot(_ name: String) -> String { name.utf8.starts(with: "./".utf8) ? String(decoding: Array(name.utf8.dropFirst(2)), as: UTF8.self) : name }

    /// The file that pdfmd opens when it is asked for none: the main file of an archive that pdfmd wrote, as long as the entry is that file or a page that pdfmd made for it, else the
    /// manifest's entry, which another program has chosen since, else by the specification's rules.
    func first() throws -> Entry {
        var entry: String?
        if let file = files["manifest.json"] {
            let read = try contents(file, most: Self.mostManifest)
            guard read.whole else { throw MdzProblem("ERR_LIMIT_EXCEEDED", "its manifest.json is too long") }
            let manifest = try Self.manifest(read.data); entry = manifest.entry
            if let main = manifest.main, let hit = files[Self.withoutDot(main)], !hit.name.utf8.starts(with: "pdfmd/".utf8), hit.name != "pdfmd",
               entry.map({ manifest.made.contains(Array($0.utf8)) || files[$0]?.name == hit.name }) ?? true { return hit }
        }
        if let entry {
            guard let hit = files[entry] else { throw MdzProblem("ERR_ENTRYPOINT_MISSING", "its manifest.json names \(Self.short(entry)) as the first file, which is not there") }
            return hit
        }
        if let index = files["index.md"] { return index }
        let texts = files.values.filter { Self.isMarkdown($0.name) }, top = texts.filter { !$0.name.utf8.contains(47) }
        let own = top.filter { !["readme", "agents", "license", "changelog", "contributing"].contains(Self.stem($0.name).lowercased()) }
        if own.count == 1 { return own[0] }
        if own.isEmpty, top.count == 1 { return top[0] }
        throw MdzProblem("ERR_ENTRYPOINT_UNRESOLVED", texts.isEmpty ? "it holds no Markdown file" : "it does not say which of its files is the first")
    }

    /// The fields of `manifest.json` that decide (`parse()` in manifest.py); a wrong one refuses the archive there and here.
    private static func manifest(_ data: Data) throws -> (entry: String?, main: String?, made: Set<[UInt8]>) {
        func wrong(_ why: String, _ code: String = "ERR_MANIFEST_INVALID") -> MdzProblem { MdzProblem(code, "its manifest.json \(why)") }
        var raw = [UInt8](data)
        if raw.starts(with: [0xEF, 0xBB, 0xBF]) { raw.removeFirst(3) }
        guard String(bytes: raw, encoding: .utf8) != nil else { throw wrong("is not UTF-8 text") }
        var reader = ManifestReader(raw)
        guard let value = reader.read() else { throw wrong("is not valid JSON") }
        guard case .object(let fields) = value else { throw wrong("is not a JSON object") }
        if let spec = fields["spec"] {
            guard case .object(let inside) = spec else { throw wrong("has a \u{201c}spec\u{201d} that is not an object") }
            if let version = inside["version"] {
                let more = "(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)", number = "(?:0|[1-9][0-9]*)"
                guard case .text(let v) = version, v.range(of: "\\A\(number)\\.\(number)\\.\(number)(?:-\(more)(?:\\.\(more))*)?(?:\\+[0-9A-Za-z-]+(?:\\.[0-9A-Za-z-]+)*)?\\z", options: .regularExpression) != nil else { throw wrong("has a version of the specification that is no version number") }
                guard ["0", "1"].contains(v.prefix { $0 != "." }) else { throw wrong("asks for version \(short(v)) of the MDZip specification; the preview reads 1.x", "ERR_VERSION_UNSUPPORTED") }
            }
        }
        if let mode = fields["mode"] {
            guard case .text(let m) = mode else { throw wrong("has a \u{201c}mode\u{201d} that is not a text") }
            guard ["document", "project"].contains(m) else { throw wrong("has the mode \(short(m)), which is not known", "ERR_MODE_UNSUPPORTED") }
        }
        var entry: String?, main: String?
        if let given = fields["entryPoint"] {
            guard case .text(let e) = given else { throw wrong("names a first file that is not a text", "ERR_ENTRYPOINT_INVALID") }
            let plain = withoutDot(e)
            if let why = problem(plain) ?? (isMarkdown(plain) ? nil : "it names no Markdown file") { throw wrong("names \(short(e)) as the first file, which cannot be: \(why)", "ERR_ENTRYPOINT_INVALID") }
            entry = plain
        }
        var made: Set<[UInt8]> = []          // the pages that pdfmd made for the archive, by bytes as Python compares them: the page of contents and the others
        if case .object(let ours) = fields["pdfmd"] {
            if case .text(let m) = ours["main"] { main = m }
            if case .names(let pages) = ours["generated"] { made = pages }
            if case .text(let page) = ours["contents"] { made.insert(Array(page.utf8)) }
        }
        return (entry, main, made)
    }

    // ---- pictures ------------------------------------------------------------------------------------------------------------------------------------------------------

    static let types = ["png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml", "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff", "heic": "image/heic"]
    static func type(_ name: String) -> String? { types[(name as NSString).pathExtension.lowercased()] }

    /// The picture that an address in the file `from` means, or nil: relative, inside the archive, a type a page can show. `exact` is a file's name and no address (`![[name]]`).
    /// An address is tried as it stands and then with %20 and the like decoded, without and with its "?..." and "#..." cut off, which is how pdfmd reads it.
    func picture(_ address: String, exact: Bool, from: String) -> Entry? {
        if address.range(of: "\\A[A-Za-z][A-Za-z0-9+.-]*:", options: .regularExpression) != nil { return nil }
        func decoded(_ s: some Sequence<UInt8>) -> String {
            let b = Array(s); var out: [UInt8] = [], i = 0
            func hex(_ at: Int) -> UInt8? { at < b.count ? Character(UnicodeScalar(b[at])).hexDigitValue.map { UInt8($0) } : nil }
            while i < b.count { if b[i] == 37, let high = hex(i + 1), let low = hex(i + 2) { out.append(high << 4 | low); i += 3 } else { out.append(b[i]); i += 1 } }
            return String(decoding: out, as: UTF8.self)
        }
        for path in exact ? [address] : [address, decoded(address.utf8), decoded(address.utf8.prefix { $0 != 35 && $0 != 63 })] {
            if let hit = inside(path, from: from), Self.type(hit.name) != nil { return hit }
        }
        return nil
    }
    private func inside(_ path: String, from: String) -> Entry? {
        guard !path.isEmpty, path.utf8.first != 47, !path.utf8.contains(92) else { return nil }
        var at = Self.parts(from).dropLast(), all = Self.parts(path)
        guard let last = all.popLast(), !last.isEmpty, last != ".", last != ".." else { return nil }
        for part in all where part != "" && part != "." {
            if part != ".." { at.append(part) } else if at.popLast() == nil { return nil }
        }
        return files[(at + [last]).joined(separator: "/")]
    }
}

/// JSON as Python reads it, for the fields that decide: macOS's own reader takes a comma too many and the first of two equal names, where pdfmd refuses the one and takes the second of the
/// other, and a preview that shows another file than pdfmd opens would mislead. Only the names that count are kept, and of `generated` no more than its names, so a manifest of 16 MB costs no more memory.
private struct ManifestReader {
    enum Value { case object([String: Value]), names(Set<[UInt8]>), text(String), other }
    private static let kept: Set = ["spec", "version", "mode", "entryPoint", "pdfmd", "main", "contents", "generated"]
    private let b: [UInt8]; private var i = 0
    init(_ bytes: [UInt8]) { b = bytes }

    mutating func read() -> Value? { guard let v = value(0) else { return nil }; space(); return i == b.count ? v : nil }

    private mutating func space() { while i < b.count, [32, 9, 10, 13].contains(b[i]) { i += 1 } }
    private mutating func take(_ c: UInt8) -> Bool { space(); guard i < b.count, b[i] == c else { return false }; i += 1; return true }

    /// `listed`: of an object here only the names of its fields are wanted.
    private mutating func value(_ depth: Int, listed: Bool = false) -> Value? {
        space(); guard i < b.count, depth < MdzArchive.mostDepth else { return nil }
        switch b[i] {
        case UInt8(ascii: "\""): return string().map { .text($0) }
        case UInt8(ascii: "{"):
            i += 1; var fields: [String: Value] = [:], names: Set<[UInt8]> = []
            if take(UInt8(ascii: "}")) { return listed ? .names([]) : .object([:]) }
            repeat {
                space(); guard i < b.count, b[i] == UInt8(ascii: "\""), let name = string(), take(UInt8(ascii: ":")), let v = value(depth + 1, listed: depth == 1 && name == "generated") else { return nil }
                if listed { names.insert(Array(name.utf8)) } else if depth < 2, Self.kept.contains(name) { fields[name] = v }
            } while take(UInt8(ascii: ","))
            return take(UInt8(ascii: "}")) ? (listed ? .names(names) : .object(fields)) : nil
        case UInt8(ascii: "["):
            i += 1; if take(UInt8(ascii: "]")) { return .other }
            repeat { guard value(depth + 1) != nil else { return nil } } while take(UInt8(ascii: ","))
            return take(UInt8(ascii: "]")) ? .other : nil
        case UInt8(ascii: "t"): return word("true")
        case UInt8(ascii: "f"): return word("false")
        case UInt8(ascii: "n"): return word("null")
        default: return number()
        }
    }
    private mutating func word(_ w: String) -> Value? { guard b[i...].starts(with: w.utf8) else { return nil }; i += w.utf8.count; return .other }
    private mutating func digits() -> Bool { let from = i; while i < b.count, (48...57).contains(b[i]) { i += 1 }; return i > from }
    private mutating func number() -> Value? {
        if b[i] == UInt8(ascii: "-") { i += 1 }
        if i < b.count, b[i] == 48 { i += 1 } else if !digits() { return nil }
        if i < b.count, b[i] == UInt8(ascii: ".") { i += 1; if !digits() { return nil } }
        if i < b.count, b[i] | 32 == UInt8(ascii: "e") { i += 1; if i < b.count, b[i] == UInt8(ascii: "+") || b[i] == UInt8(ascii: "-") { i += 1 }; if !digits() { return nil } }
        return .other
    }
    private mutating func code() -> UInt32? {
        guard i + 4 <= b.count else { return nil }
        var n: UInt32 = 0
        for _ in 0..<4 { guard let d = Character(UnicodeScalar(b[i])).hexDigitValue else { return nil }; n = n << 4 | UInt32(d); i += 1 }
        return n
    }
    private mutating func string() -> String? {
        i += 1; var out: [UInt8] = []
        while i < b.count {
            let c = b[i]; i += 1
            if c == UInt8(ascii: "\"") { return String(decoding: out, as: UTF8.self) }
            if c < 32 { return nil }
            if c != UInt8(ascii: "\\") { out.append(c); continue }
            guard i < b.count else { return nil }
            let e = b[i]; i += 1
            switch e {
            case UInt8(ascii: "\""), UInt8(ascii: "\\"), UInt8(ascii: "/"): out.append(e)
            case UInt8(ascii: "b"): out.append(8)
            case UInt8(ascii: "f"): out.append(12)
            case UInt8(ascii: "n"): out.append(10)
            case UInt8(ascii: "r"): out.append(13)
            case UInt8(ascii: "t"): out.append(9)
            case UInt8(ascii: "u"):
                guard var n = code() else { return nil }
                if (0xD800..<0xDC00).contains(n), i + 1 < b.count, b[i] == UInt8(ascii: "\\"), b[i + 1] == UInt8(ascii: "u") {
                    let back = i; i += 2
                    guard let low = code() else { return nil }
                    if (0xDC00..<0xE000).contains(low) { n = 0x10000 + (n - 0xD800) << 10 + (low - 0xDC00) } else { i = back }
                }
                out += Array(String(UnicodeScalar(n).map(Character.init) ?? "\u{fffd}").utf8)
            default: return nil
            }
        }
        return nil
    }
}
