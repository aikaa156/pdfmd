"""Standalone TrueType reader and PDF Type0 / CIDFontType2 font embedder.

Pure Python standard library (`struct`, `zlib`, `pathlib`) with no dependency on
`pdfmd_inkmd` and no reads from `pdfmd_base.core`. Shared by Colophon's PDF text
notes (`lib/pdfmd_serve/reader_text.py`) and PDF page numbering (`lib/pdfmd_trays/`).
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

_SFNT_TRUETYPE_TAGS = (b"\x00\x01\x00\x00", b"true")
_FLATE_LEVEL = 6          # pinned zlib level for deterministic FontFile2 / ToUnicode streams
_DEFAULT_STEM_V = 80      # conventional upright stem weight hint (unused when FontFile2 is embedded)
_FLAG_NONSYMBOLIC = 1 << 5


class TrueTypeFontError(Exception):
    """Raised when a TrueType font is truncated, malformed, or unsupported."""


def default_font_file() -> Path:
    """Bundled DejaVu Sans TrueType font shipped with `pdfmd_pdffont`."""
    return Path(__file__).parent / "assets" / "DejaVuSans.ttf"


class TrueTypeFont:
    """Minimal TrueType parser covering `cmap` (formats 4 and 12), metrics and descriptor bounds."""

    def __init__(self, data: bytes) -> None:
        if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
            raise TrueTypeFontError("font data too short for SFNT header")
        raw = bytes(data)
        sfnt_tag = raw[:4]
        if sfnt_tag not in _SFNT_TRUETYPE_TAGS:
            raise TrueTypeFontError(f"unsupported SFNT flavour {sfnt_tag!r}")
        num_tables = struct.unpack(">H", raw[4:6])[0]
        if num_tables == 0 or 12 + num_tables * 16 > len(raw):
            raise TrueTypeFontError("truncated SFNT table directory")
        tables: dict[str, tuple[int, int]] = {}
        for index in range(num_tables):
            entry = 12 + index * 16
            tag = raw[entry : entry + 4].decode("latin-1")
            offset, length = struct.unpack(">II", raw[entry + 8 : entry + 16])
            if offset + length > len(raw):
                raise TrueTypeFontError(f"table {tag!r} extends past end of font")
            tables[tag] = (offset, length)
        self._data = raw
        self.tables = tables
        self._units_per_em: int | None = None
        self._bbox: tuple[int, int, int, int] | None = None
        self._num_glyphs: int | None = None
        self._ascent: int | None = None
        self._descent: int | None = None
        self._cap_height: int | None = None
        self._advances: list[int] | None = None
        self._cmap: dict[int, int] | None = None

    def _require(self, tag: str, min_length: int) -> tuple[int, int]:
        found = self.tables.get(tag)
        if found is None or found[1] < min_length:
            raise TrueTypeFontError(f"missing or truncated {tag!r} table")
        return found

    def _load_head(self) -> None:
        if self._units_per_em is not None:
            return
        offset, _ = self._require("head", 54)
        units_per_em = struct.unpack(">H", self._data[offset + 18 : offset + 20])[0]
        if units_per_em == 0:
            raise TrueTypeFontError("unitsPerEm is zero")
        x_min, y_min, x_max, y_max = struct.unpack(">hhhh", self._data[offset + 36 : offset + 44])
        self._units_per_em = int(units_per_em)
        self._bbox = (int(x_min), int(y_min), int(x_max), int(y_max))

    @property
    def units_per_em(self) -> int:
        self._load_head()
        assert self._units_per_em is not None
        return self._units_per_em

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        self._load_head()
        assert self._bbox is not None
        return self._bbox

    @property
    def num_glyphs(self) -> int:
        if self._num_glyphs is None:
            offset, _ = self._require("maxp", 6)
            self._num_glyphs = int(struct.unpack(">H", self._data[offset + 4 : offset + 6])[0])
            if self._num_glyphs == 0:
                raise TrueTypeFontError("numGlyphs is zero")
        return self._num_glyphs

    def _load_metrics(self) -> None:
        if self._ascent is not None:
            return
        hhea_off, _ = self._require("hhea", 36)
        ascender, descender = struct.unpack(">hh", self._data[hhea_off + 4 : hhea_off + 8])
        num_hmetrics = struct.unpack(">H", self._data[hhea_off + 34 : hhea_off + 36])[0]
        if num_hmetrics == 0 or num_hmetrics > self.num_glyphs:
            raise TrueTypeFontError("invalid numberOfHMetrics in hhea")
        hmtx_off, hmtx_len = self._require("hmtx", num_hmetrics * 4)
        advances = [
            struct.unpack(">H", self._data[hmtx_off + i * 4 : hmtx_off + i * 4 + 2])[0]
            for i in range(num_hmetrics)
        ]
        if num_hmetrics < self.num_glyphs:
            advances.extend([advances[-1]] * (self.num_glyphs - num_hmetrics))
        cap_height = int(ascender)
        os2 = self.tables.get("OS/2")
        if os2 is not None and os2[1] >= 90:
            version = struct.unpack(">H", self._data[os2[0] : os2[0] + 2])[0]
            if version >= 2:
                cap_height = int(struct.unpack(">h", self._data[os2[0] + 88 : os2[0] + 90])[0])
        self._ascent = int(ascender)
        self._descent = int(descender)
        self._cap_height = cap_height
        self._advances = advances

    @property
    def ascent(self) -> int:
        self._load_metrics()
        assert self._ascent is not None
        return self._ascent

    @property
    def descent(self) -> int:
        self._load_metrics()
        assert self._descent is not None
        return self._descent

    @property
    def cap_height(self) -> int:
        self._load_metrics()
        assert self._cap_height is not None
        return self._cap_height

    def advance_width(self, gid: int) -> int:
        self._load_metrics()
        assert self._advances is not None
        if not 0 <= gid < len(self._advances):
            raise TrueTypeFontError(f"glyph id {gid} out of range")
        return self._advances[gid]

    def _load_cmap(self) -> None:
        if self._cmap is not None:
            return
        cmap_off, cmap_len = self._require("cmap", 4)
        num_subtables = struct.unpack(">H", self._data[cmap_off + 2 : cmap_off + 4])[0]
        if 4 + num_subtables * 8 > cmap_len:
            raise TrueTypeFontError("truncated cmap encoding records")
        preferred_12: int | None = None
        preferred_4: int | None = None
        for index in range(num_subtables):
            rec = cmap_off + 4 + index * 8
            platform_id, encoding_id, sub_rel = struct.unpack(">HHI", self._data[rec : rec + 8])
            if sub_rel + 2 > cmap_len:
                continue
            sub_off = cmap_off + sub_rel
            fmt = struct.unpack(">H", self._data[sub_off : sub_off + 2])[0]
            if fmt == 12 and ((platform_id == 3 and encoding_id == 10) or platform_id == 0):
                if preferred_12 is None or platform_id == 3:
                    preferred_12 = sub_off
            elif fmt == 4 and ((platform_id == 3 and encoding_id == 1) or platform_id == 0):
                if preferred_4 is None or platform_id == 3:
                    preferred_4 = sub_off
        if preferred_12 is not None:
            self._cmap = self._parse_cmap_12(preferred_12)
        elif preferred_4 is not None:
            self._cmap = self._parse_cmap_4(preferred_4)
        else:
            raise TrueTypeFontError("no supported Unicode cmap subtable (format 4 or 12)")

    def _parse_cmap_12(self, offset: int) -> dict[int, int]:
        if offset + 16 > len(self._data):
            raise TrueTypeFontError("truncated cmap format 12 header")
        _, _, length, _, num_groups = struct.unpack(">HHIII", self._data[offset : offset + 16])
        if offset + length > len(self._data) or 16 + num_groups * 12 > length:
            raise TrueTypeFontError("truncated cmap format 12 groups")
        mapping: dict[int, int] = {}
        limit = self.num_glyphs
        for index in range(num_groups):
            pos = offset + 16 + index * 12
            start, end, start_gid = struct.unpack(">III", self._data[pos : pos + 12])
            if end < start or end > 0x10FFFF:
                raise TrueTypeFontError("invalid cmap format 12 range")
            for step in range(end - start + 1):
                gid = start_gid + step
                if 0 < gid < limit:
                    mapping[start + step] = gid
        return mapping

    def _parse_cmap_4(self, offset: int) -> dict[int, int]:
        if offset + 14 > len(self._data):
            raise TrueTypeFontError("truncated cmap format 4 header")
        _, length, _, seg_count_x2 = struct.unpack(">HHHH", self._data[offset : offset + 8])
        if seg_count_x2 % 2 != 0 or seg_count_x2 == 0 or offset + length > len(self._data):
            raise TrueTypeFontError("invalid cmap format 4 header")
        seg_count = seg_count_x2 // 2
        end_off = offset + 14
        start_off = end_off + seg_count_x2 + 2
        delta_off = start_off + seg_count_x2
        range_off = delta_off + seg_count_x2
        if range_off + seg_count_x2 > offset + length:
            raise TrueTypeFontError("truncated cmap format 4 arrays")
        ends = struct.unpack(f">{seg_count}H", self._data[end_off : end_off + seg_count_x2])
        starts = struct.unpack(f">{seg_count}H", self._data[start_off : start_off + seg_count_x2])
        deltas = struct.unpack(f">{seg_count}h", self._data[delta_off : delta_off + seg_count_x2])
        ranges = struct.unpack(f">{seg_count}H", self._data[range_off : range_off + seg_count_x2])
        mapping: dict[int, int] = {}
        limit = self.num_glyphs
        for idx in range(seg_count):
            start, end, delta, roff = starts[idx], ends[idx], deltas[idx], ranges[idx]
            if start == 0xFFFF and end == 0xFFFF:
                break
            if end < start:
                raise TrueTypeFontError("invalid cmap format 4 segment")
            for cp in range(start, end + 1):
                if roff == 0:
                    gid = (cp + delta) & 0xFFFF
                else:
                    word_pos = range_off + idx * 2 + roff + (cp - start) * 2
                    if word_pos + 2 > offset + length:
                        raise TrueTypeFontError("cmap format 4 glyphIdArray out of bounds")
                    raw_gid = struct.unpack(">H", self._data[word_pos : word_pos + 2])[0]
                    gid = ((raw_gid + delta) & 0xFFFF) if raw_gid else 0
                if 0 < gid < limit:
                    mapping[cp] = gid
        return mapping

    def glyph_id(self, codepoint: int) -> int:
        self._load_cmap()
        assert self._cmap is not None
        return self._cmap.get(codepoint, 0)


def _pdf_glyph_width(font: TrueTypeFont, gid: int) -> int:
    return round(font.advance_width(gid) * 1000 / font.units_per_em)


def _width_array(font: TrueTypeFont, gids: list[int]) -> str:
    if not gids:
        return ""
    runs: list[str] = []
    i = 0
    total = len(gids)
    while i < total:
        start = gids[i]
        widths = [_pdf_glyph_width(font, start)]
        j = i + 1
        while j < total and gids[j] == gids[j - 1] + 1:
            widths.append(_pdf_glyph_width(font, gids[j]))
            j += 1
        runs.append(f"{start} [{' '.join(str(int(w)) for w in widths)}]")
        i = j
    return " ".join(runs)


def _utf16be_hex(cp: int) -> str:
    if cp <= 0xFFFF:
        return f"{cp:04X}"
    v = cp - 0x10000
    return f"{0xD800 + (v >> 10):04X}{0xDC00 + (v & 0x3FF):04X}"


def show_text_cid_hex(font: TrueTypeFont, text: str) -> bytes:
    """Encode `text` as an Identity-H `<HHHH...> Tj` PDF show-text operator."""
    out = bytearray()
    for ch in text:
        gid = font.glyph_id(ord(ch))
        if gid > 0xFFFF:
            raise TrueTypeFontError(f"glyph id {gid} exceeds 2-byte Identity-H CID range")
        out += struct.pack(">H", gid)
    return b"<" + out.hex().upper().encode("ascii") + b"> Tj"


def _fontfile2_object(font_bytes: bytes) -> bytes:
    payload = zlib.compress(font_bytes, _FLATE_LEVEL)
    header = f"<< /Length {len(payload)} /Length1 {len(font_bytes)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
    return header + payload + b"\nendstream"


def _descriptor_object(font: TrueTypeFont, base_font: str, fontfile_num: int) -> bytes:
    x0, y0, x1, y1 = font.bbox
    return (
        f"<< /Type /FontDescriptor /FontName /{base_font} "
        f"/Flags {_FLAG_NONSYMBOLIC} "
        f"/FontBBox [{x0} {y0} {x1} {y1}] "
        f"/ItalicAngle 0 "
        f"/Ascent {font.ascent} /Descent {font.descent} /CapHeight {font.cap_height} "
        f"/StemV {_DEFAULT_STEM_V} "
        f"/FontFile2 {fontfile_num} 0 R >>"
    ).encode("ascii")


def _tounicode_object(gids: list[int], cp_by_gid: dict[int, list[int]]) -> bytes:
    entries: list[bytes] = []
    for gid in gids:
        if gid == 0:
            continue
        cps = cp_by_gid.get(gid)
        if not cps:
            continue
        src = struct.pack(">H", gid).hex().upper()
        entries.append(f"<{src}> <{_utf16be_hex(cps[0])}>".encode("ascii"))
    body = bytearray(
        b"/CIDInit /ProcSet findresource begin\n"
        b"12 dict begin\n"
        b"begincmap\n"
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        b"/CMapName /Adobe-Identity-UCS def\n"
        b"/CMapType 2 def\n"
        b"1 begincodespacerange\n"
        b"<0000> <FFFF>\n"
        b"endcodespacerange\n"
    )
    for start in range(0, len(entries), 100):
        batch = entries[start : start + 100]
        body += f"{len(batch)} beginbfchar\n".encode("ascii")
        for entry in batch:
            body += entry + b"\n"
        body += b"endbfchar\n"
    body += b"endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    payload = zlib.compress(bytes(body), _FLATE_LEVEL)
    header = f"<< /Length {len(payload)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
    return header + payload + b"\nendstream"


def _cidfont_object(font: TrueTypeFont, base_font: str, gids: list[int], descriptor_num: int) -> bytes:
    dw = _pdf_glyph_width(font, 0)
    w_body = _width_array(font, gids)
    return (
        f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{base_font} "
        f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        f"/FontDescriptor {descriptor_num} 0 R "
        f"/CIDToGIDMap /Identity "
        f"/DW {dw} /W [{w_body}] >>"
    ).encode("ascii")


def _type0_object(base_font: str, cidfont_num: int, tounicode_num: int) -> bytes:
    return (
        f"<< /Type /Font /Subtype /Type0 /BaseFont /{base_font} "
        f"/Encoding /Identity-H "
        f"/DescendantFonts [{cidfont_num} 0 R] "
        f"/ToUnicode {tounicode_num} 0 R >>"
    ).encode("ascii")


@dataclass(frozen=True)
class EmbeddedFontObjects:
    """Indirect object numbers for an embedded Type0 TrueType font graph."""

    type0: int
    cidfont: int
    descriptor: int
    fontfile2: int
    tounicode: int


def emit_embedded_font(
    writer,
    font: TrueTypeFont,
    font_bytes: bytes,
    codepoints: set[int],
    base_font: str = "DejaVuSans",
) -> EmbeddedFontObjects:
    """Register the five PDF objects for an embedded TrueType font on `writer`."""
    cp_by_gid: dict[int, list[int]] = {}
    for cp in codepoints:
        gid = font.glyph_id(cp)
        cp_by_gid.setdefault(gid, []).append(cp)
    for gid in cp_by_gid:
        cp_by_gid[gid].sort()
    gids = sorted(cp_by_gid)

    fontfile2_n = writer.add_object(_fontfile2_object(font_bytes))
    descriptor_n = writer.add_object(_descriptor_object(font, base_font, fontfile2_n))
    tounicode_n = writer.add_object(_tounicode_object(gids, cp_by_gid))
    cidfont_n = writer.add_object(_cidfont_object(font, base_font, gids, descriptor_n))
    type0_n = writer.add_object(_type0_object(base_font, cidfont_n, tounicode_n))
    return EmbeddedFontObjects(
        type0=type0_n,
        cidfont=cidfont_n,
        descriptor=descriptor_n,
        fontfile2=fontfile2_n,
        tounicode=tounicode_n,
    )
