r"""LaTeX that came in somebody else's `.mdz` waits for the reader's word, like the filters (docs/design/mdz.md, "LaTeX from somebody else").

A LaTeX command can read any file of the computer and, in LuaLaTeX, run a program of its own; no setting of TeX prevents that. So until the reader allows it
only commands that are known to do neither reach an engine: formulas, text, spacing, tables and pictures of the archive. They are listed, not the dangerous
ones: the list for formulas is the one of files from anywhere (`pdfmd_routing.formula_names`), and `TEXT` adds what a text needs.

`checked` reads a piece as TeX would, sign by sign, and gives it back, or says what in it is not known. `pdfmd_lua/held_tex.lua` is the same rule for what
Pandoc reads: change both (`tests/test_mdz_hold.py` holds them together). A macro that the document defines out of known commands goes on under a name of its
own, since `\providecommand{\input}{x}` defines nothing and `\input` would pass for a known one."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from pdfmd_routing.formula_names import COMMANDS, ENVIRONMENTS, UNITS

# None of these reads a file by a name from the text, runs one, defines a command, changes what a sign means or builds the name of a command.
TEXT = frozenset("""
text textit textbf emph underline textsc texttt textsf textrm textmd textup textsl textnormal textsuperscript textsubscript uline uuline sout st hl ul so
em it bf sl sc tt sf rm itshape bfseries mdseries upshape slshape scshape ttfamily sffamily rmfamily normalfont boldmath unboldmath
tiny scriptsize footnotesize small normalsize large Large LARGE huge Huge fontsize selectfont linespread setstretch onehalfspacing doublespacing singlespacing
newpage pagebreak nopagebreak clearpage cleardoublepage linebreak nolinebreak newline par noindent indent centering raggedright raggedleft centerline leftline
rightline flushbottom raggedbottom sloppy fussy vspace hspace smallskip medskip bigskip addvspace hfill vfill hfil vfil hss vss vskip hskip kern smallbreak medbreak bigbreak
hrule vrule hrulefill dotfill rule strut vphantom hphantom phantom smash leavevmode ignorespaces unskip relax begingroup endgroup bgroup egroup protect allowbreak
footnote footnotemark footnotetext marginpar thanks caption captionof captionsetup subcaption subcaptionbox subfloat label ref pageref eqref autoref nameref cref Cref
hyperref hyperlink hypertarget phantomsection cite citep citet citeauthor citeyear citealp parencite textcite autocite footcite nocite bibitem
part chapter section subsection subsubsection paragraph subparagraph appendix addcontentsline tableofcontents listoffigures listoftables maketitle title author date
subtitle institute today thepage thesection thefigure thetable theequation item footnoterule
multicolumn multirow cline hline toprule midrule bottomrule cmidrule addlinespace specialrule morecmidrules tabularnewline arraybackslash endhead endfirsthead
endfoot endlastfoot rowcolor cellcolor columncolor rowcolors makecell thead rotatebox resizebox scalebox reflectbox makebox mbox fbox framebox parbox raisebox
hbox vbox vtop colorbox fcolorbox textcolor color definecolor colorlet pagecolor floatplacement FloatBarrier
parindent parskip textwidth linewidth columnwidth textheight paperwidth paperheight hsize vsize baselineskip lineskip tabcolsep arraycolsep arrayrulewidth doublerulesep
extrarowheight aboverulesep belowrulesep heavyrulewidth lightrulewidth cmidrulewidth fboxsep fboxrule abovecaptionskip belowcaptionskip textfloatsep floatsep
intextsep itemsep parsep topsep partopsep leftmargin rightmargin labelsep labelwidth footnotesep columnsep marginparwidth marginparsep headheight headsep footskip
topmargin oddsidemargin evensidemargin parfillskip abovedisplayskip belowdisplayskip abovedisplayshortskip belowdisplayshortskip jot emergencystretch tolerance
hyphenpenalty exhyphenpenalty widowpenalty clubpenalty interlinepenalty looseness mathsurround
setlength addtolength setcounter addtocounter stepcounter refstepcounter value arabic roman Roman alph Alph fnsymbol numberwithin allowdisplaybreaks
pagestyle thispagestyle fancyhf fancyhead fancyfoot lhead chead rhead lfoot cfoot rfoot leftmark rightmark markboth markright titlespacing titleformat
geometry hypersetup sisetup setlist newcolumntype DeclareUnicodeCharacter linenumbers modulolinenumbers
LaTeX TeX LaTeXe enquote textquote MakeUppercase MakeLowercase textbackslash textasciitilde textasciicircum textbar textless textgreater textbraceleft textbraceright
textdollar textunderscore textendash textemdash textquoteleft textquoteright textquotedblleft textquotedblright textquotesingle textdegree textmu texteuro textohm
textcelsius textperthousand textregistered texttrademark textcopyright textbullet textperiodcentered textellipsis textonehalf textonequarter textthreequarters
textordfeminine textordmasculine copyright pounds dots ldots ss AE ae OE oe AA aa O o L l i j SS quad qquad enspace thinspace negthinspace nobreakspace slash
ce cee cf pu SI si num ang qty unit numlist numrange numproduct SIrange SIlist qtyrange qtylist tablenum per square cubic squared cubed tothe raiseto of isotope
chemfig chemname chemnameinit schemestart schemestop arrow charge chemabove chembelow lewis bond theoremstyle qedhere qedsymbol
molar Molar dalton angstrom setchemfig columnseprule raggedcolumns flushcolumns dimexpr numexpr settowidth settoheight settodepth
left right middle frac sqrt intertext shortintertext tag notag nonumber operatorname mathrm mathbf mathit mathsf mathtt mathcal mathbb mathfrak mathscr
frametitle framesubtitle pause alert structure usebeamercolor usebeamerfont columnbreak onslide only uncover visible insertframenumber inserttotalframenumber
setbeamertemplate setbeamercolor setbeamerfont setbeamersize beamertemplatenavigationsymbolsempty usetheme usecolortheme usefonttheme
""".split())
BLOCKS = frozenset("""
center flushleft flushright quote quotation verse abstract itemize enumerate description compactitem compactenum figure figure* table table* tabular tabular* tabularx
tabulary longtable longtabu threeparttable tablenotes minipage titlepage landscape multicols multicols* wrapfigure wraptable subfigure subtable sidewaystable sidewaysfigure
small footnotesize scriptsize large Large spacing singlespace singlespace* onehalfspace doublespace samepage adjustwidth SCfigure
frame columns column block exampleblock alertblock theorem lemma proof corollary definition proposition remark example tcolorbox mdframed thebibliography
""".split())
# They define commands and run nothing when they are loaded; TeX takes them from its own folders (`confine.only_pictures`), never from the archive.
PACKAGES = frozenset("""
amsmath amssymb amsfonts amsthm amstext amsbsy amsopn mathtools bm cancel physics siunitx mhchem chemformula chemfig chemmacros chemnum units nicefrac xfrac braket esint wasysym
stmaryrd textcomp gensymb upgreek mathrsfs dsfont bbm bbold euscript eucal latexsym commath derivative tensor
graphicx graphics xcolor color colortbl array booktabs longtable tabularx tabulary multirow multicol makecell threeparttable threeparttablex caption subcaption
subfig float placeins wrapfig rotating pdflscape lscape rotfloat floatrow sidecap dcolumn arydshln hhline diagbox ltablex tabu xltabular
geometry setspace parskip indentfirst enumitem paralist microtype ragged2e fancyhdr lastpage titlesec titling tocloft tocbibind appendix footmisc footnote
changepage lineno soul ulem xspace hyperref bookmark cleveref nameref url csquotes etoolbox calc ifthen relsize adjustbox tcolorbox mdframed framed
lmodern helvet times mathptmx palatino libertine newtxtext newtxmath charter courier fontenc inputenc babel unicode-math tikz pgfplots
""".split())
RENEWED = frozenset("""
arraystretch baselinestretch thesection thesubsection thesubsubsection thefigure thetable theequation thepage thefootnote thechapter figurename tablename contentsname
abstractname refname bibname listfigurename listtablename appendixname partname chaptername proofname headrulewidth footrulewidth labelitemi labelitemii labelitemiii
labelenumi labelenumii labelenumiii figureautorefname tableautorefname equationautorefname sectionautorefname
""".split())
SIGNS = frozenset(" \t\n,;:!>|{}%#&$_-/()[]\\'\"`^~=.+*<")          # \@ is not here: LaTeX writes it to a file without a space after it, and reads `\@input` there
DEFINES = frozenset({"newcommand", "renewcommand", "providecommand", "DeclareMathOperator", "DeclareRobustCommand", "DeclareSIUnit", "def"})
LOADS = frozenset({"usepackage", "RequirePackage"})
PAGES = frozenset({"arabic", "roman", "Roman", "alph", "Alph", "gobble"})
PICTURE_KEYS = frozenset("width height totalheight scale angle origin keepaspectratio page trim clip viewport draft natwidth natheight alt".split())
PICTURES = frozenset({".png", ".jpg", ".jpeg", ".jpe", ".pdf", ".bmp", ".eps", ".jb2", ".jbig2"})       # TeX reads an .mps as TeX, and a name without an ending may be one
BOXES = frozenset({"tcolorbox", "mdframed"})         # their options can name a file
KNOWN = COMMANDS | UNITS | TEXT
KNOWN_BLOCKS = ENVIRONMENTS | BLOCKS
OWN = "mdzown"                                      # what the name of a document's own macro begins with

WORD = re.compile(r"[A-Za-z@]+")
DEFINED = re.compile(r"\\(" + "|".join(sorted(DEFINES, key=len, reverse=True)) + r")(?![A-Za-z@])\*?\s*(?:\{\s*\\([A-Za-z]+)\s*\}|\\([A-Za-z]+))")
OPTIONS = r"\s*(?:\[([^\[\]\\]*)\])?\s*"
NEXT = {"block": re.compile(r"[ \t]*\{([A-Za-z]+\*?)\}"), "theorem": re.compile(r"\*?\{([A-Za-z]+)\}"), "name": re.compile(r"\*?\s*(?:\{\s*\\([A-Za-z]+)\s*\}|\\([A-Za-z]+))(?![A-Za-z@])"),
        "packages": re.compile(OPTIONS.replace("\\]\\\\]", "\\]\\\\/]") + r"\{([A-Za-z0-9,\s-]+)\}"), "picture": re.compile(r"\*?\s*(?:\[([^\[\]]*)\])?\s*\{([^{}\\%#~^]*)\}"), "page": re.compile(r"\{([A-Za-z]+)\}")}


PLAIN_BOX = re.compile(r"(?![ \t]*\[)|[ \t]*\[[A-Za-z0-9\s=,.!%:+-]*\]")


def checked(text: str, own=frozenset(), *, value: bool = False) -> tuple[str | None, str]:
    """(``text`` as TeX may have it, "") when all its commands are known, else (None, what is not). ``own``: the macros that the document defines. ``value``: a
    setting and no piece of LaTeX, in which a percent sign is one."""
    if "^^" in text:
        return None, "^^"
    out: list[str] = []
    depth, at, end = 0, 0, len(text)
    while True:
        found = re.compile(r"[\\{}%]").search(text, at)
        if found is None:
            out.append(text[at:])
            break
        out.append(text[at:found.start()])
        sign, at = found[0], found.end()
        if sign != "\\":
            depth += (sign == "{") - (sign == "}")
            if depth < 0:
                return None, "}"
            if sign == "%" and not value:
                line = text.find("\n", at)
                if line < 0:
                    return None, "%"                # what comes after the piece would be a part of the remark
                at = line
            out.append(sign)
            continue
        word = WORD.match(text, at)
        if word is None:
            if text[at:at + 1] not in SIGNS or at == end:
                return None, "\\" + text[at:at + 1]
            out.append("\\" + text[at])
            at += 1
            continue
        name, at = word[0], word.end()
        if text[at:at + 1] > "\x7f":                # a letter for some engines: then the name goes on
            return None, "\\" + name + text[at]
        if name in DEFINES:
            named = NEXT["name"].match(text, at)
            new = named and (named[1] or named[2])
            if new and (new.startswith(OWN) or name == "renewcommand" and new in RENEWED):          # renamed by a look before this one
                out.append(text[word.start() - 1:named.end()])
            elif new and new in own:
                star = "*" if text[at:at + 1] == "*" else ""
                new = f"{{\\{OWN}{new}}}"
                out.append({"def": "\\def" + new[1:-1], "DeclareSIUnit": "\\DeclareSIUnit" + new, "DeclareMathOperator": f"\\DeclareMathOperator{star}{new}"}.get(
                    name, f"\\providecommand{new}{{}}\\renewcommand{star}{new}"))
            else:
                return None, "\\" + (new or name)
            at = named.end()
            continue
        if name.startswith(OWN):
            out.append("\\" + name)
            continue
        if name in own:
            out.append("\\" + OWN + name)
            continue
        what = _next(name, text, at)
        if what is not None:
            if not what:
                return None, "\\" + name + (found[0] if (found := re.compile(r"[ \t]*\{[^{}\n]{0,40}\}").match(text, at)) else "")
            out.append(text[word.start() - 1:what])
            at = what
        elif name in KNOWN:
            out.append("\\" + name)
        else:
            return None, "\\" + name
    return (None, "{") if depth else ("".join(out), "")


def _next(name: str, text: str, at: int) -> int | None:
    """Where the name ends that follows a command which takes one, 0 when that is not a known one, None when ``name`` takes none."""
    if name in ("begin", "end"):
        found = NEXT["block"].match(text, at)
        if found and name == "begin" and found[1] in BOXES and not PLAIN_BOX.match(text, found.end()):
            return 0
        return found.end() if found and found[1] in KNOWN_BLOCKS else 0
    if name == "newtheorem":
        found = NEXT["theorem"].match(text, at)
        return found.end() if found and found[1] in KNOWN_BLOCKS else 0
    if name in LOADS:
        found = NEXT["packages"].match(text, at)
        return found.end() if found and all(package.strip() in PACKAGES for package in found[2].split(",")) else 0
    if name == "pagenumbering":
        found = NEXT["page"].match(text, at)
        return found.end() if found and found[1] in PAGES else 0
    if name == "includegraphics":
        found = NEXT["picture"].match(text, at)
        good = found and picture(found[2]) and all(part.split("=")[0].strip() in PICTURE_KEYS for part in (found[1] or "").split(",") if part.strip()) \
            and ("\\" not in (found[1] or "") or checked(found[1])[0] is not None)
        return found.end() if good else 0
    return None


def picture(name: str) -> bool:
    """Whether TeX may have the file ``name`` as a picture: one that it does not read as TeX."""
    return Path(name.strip()).suffix.casefold() in PICTURES


def own_macros(pieces) -> frozenset:
    """The macros that ``pieces`` define out of known commands and of each other."""
    made = [(piece, {name for found in DEFINED.finditer(piece) for name in (found[2] or found[3],) if not (name.startswith(OWN) or found[1] == "renewcommand" and name in RENEWED)})
            for piece in pieces if "\\" in piece]
    made = [(piece, names) for piece, names in made if names]
    own = frozenset(name for _, names in made for name in names)
    while True:
        bad = {name for piece, names in made for name in names if checked(piece, own)[0] is None}
        if not bad & own:
            return own
        own -= bad


def without(text: str, own=frozenset()) -> str:
    """A title or another line of text without the commands that are not known."""
    for _ in range(1000):
        now, what = checked(text, own, value=True)
        if now is not None:
            return now
        if what == "^^":
            text = text.replace("^^", "^ ^")
        elif what in ("{", "}"):
            text = re.sub(r"(?<!\\)[{}]", "", text) if re.search(r"(?<!\\)[{}]", text) else re.sub(r"[{}]", "", text)
        else:
            text = text.replace(what.split("{")[0], " ") if what != "\\" else text.replace("\\", " ")
    return ""


TYPST_CALL = re.compile(r"#(?:pagebreak|colbreak|linebreak|parbreak|v|h|line)\([A-Za-z0-9\s.:,%+-]*\);?")


def typst_known(text: str) -> bool:
    """Whether raw Typst is only a few calls that read nothing. In that language the name of a file can be put together, so nothing else is vouched for."""
    return not TYPST_CALL.sub("", text).strip()


# ---- what a question shows ---------------------------------------------------------------------------------------------------

MARKDOWN = (".md", ".markdown", ".mdown", ".mkd", ".mkdn", ".mdwn", ".qmd", ".rmd", ".txt", ".rst", ".org")
CODE = (".tex", ".ltx", ".sty", ".cls", ".clo", ".def", ".cfg", ".fd", ".ldf", ".bst", ".bbx", ".cbx", ".lbx", ".dbx", ".tikz", ".pgf", ".mps", ".latex", ".pdf_tex", ".typst", ".ms")
SETTINGS = (".yaml", ".yml", ".kit")
LOOKED_INTO = (*CODE, *MARKDOWN, *SETTINGS, ".bib", ".csv", ".tsv", ".ipynb")
RAW_FENCE = re.compile(r"(?msi)^[ \t]*(`{3,}|~{3,})[ \t]*\{=\s*((?:la)?tex|beamer|context|typst|ms|man)\s*\}[ \t]*\n(.*?)^[ \t]*\1[`~]*[ \t]*$")
RAW_CODE = re.compile(r"(`+)(.+?)\1\{=\s*((?:la)?tex|beamer|context|typst|ms|man)\s*\}", re.S | re.I)
COMMAND = re.compile(r"\\[A-Za-z]")
WINDOWS_PATH = re.compile(r"[\w. -]+(?:\\[\w. -]+)*\\[\w. -]+\.\w{1,5}")


def pieces(name: str, raw: bytes, settings=None) -> list[str]:
    """What in the file ``name`` of an archive waits for the reader's word. ``settings(text)``: its front matter, or the whole of a file of settings, as data."""
    ending = Path(name).suffix.casefold()
    if ending in CODE:
        text = raw.decode("utf-8", errors="replace")
        return [] if ending in (".tex", ".ltx") and not re.search(r"\\document(?:class|style)(?![A-Za-z])", text) and checked(text, own_macros([text]))[0] is not None else [text]
    if ending not in LOOKED_INTO or b"\\" not in raw and b"typ" not in raw and b"{=" not in raw:
        return []
    text = raw.decode("utf-8-sig", errors="replace")
    if ending == ".ipynb":
        text = text.replace("\\\\", "\\")
    found: list[str] = []
    if ending in MARKDOWN:
        from pdfmd_check.lint import mask_code

        written = [(match[2], match[3]) for match in RAW_FENCE.finditer(text)] + [(match[3], match[2]) for match in RAW_CODE.finditer(text)]
        raws = [body for kind, body in written if kind.casefold() not in ("typst", "ms", "man")]
        front, body = settings(text) if settings is not None else (None, text)
        given = list(strings(front))
        parts = [part for part in re.split(r"\n[ \t]*\n", mask_code(body)[0]) if COMMAND.search(part)]
        found += [body for kind, body in written if kind.casefold() == "typst" and not typst_known(body) or kind.casefold() in ("ms", "man")]       # groff's `.so` reads any file
    else:
        front = settings(text)[0] if settings is not None and ending in SETTINGS else None
        given, raws, parts = list(strings(front)) if front is not None else [], [], [] if front is not None else [line for line in text.splitlines() if COMMAND.search(line)]
    found += [f"template: {text}" for text in given if re.fullmatch(r"[^\s\\]+\.typ", text)]       # Typst alone reads nothing above its folder; as a template it has the whole disk
    own = own_macros([*given, *raws, *parts])
    for piece in (*given, *raws):
        if COMMAND.search(piece) and checked(piece, own, value=True)[0] is None:
            found.append(piece)
    for part in parts:
        if unknown(part, own):
            found.append(part)
    return [piece.strip() for piece in found if piece.strip()]


def unknown(text: str, own) -> bool:
    """Whether a paragraph of Markdown holds a command that is not known. Signs are Markdown's here, and what it writes with two backslashes is text."""
    text = re.sub(r"\\[^A-Za-z]", "  ", text)
    while True:
        now, what = checked(text, own, value=True)
        if now is not None:
            return False
        if re.match(r"\\[A-Za-z]", what):
            return True
        text = re.sub(r"\^\^|[{}]", " ", text)


def strings(data):
    """Every text in the data of a settings file."""
    if isinstance(data, str):
        if not WINDOWS_PATH.fullmatch(data):
            yield data
    elif isinstance(data, dict):
        for value in data.values():
            yield from strings(value)
    elif isinstance(data, list):
        for value in data:
            yield from strings(value)


def digest(found: list[str]) -> str:
    """What stands for the LaTeX of a file in the reader's answer: other words around it change nothing, another command does."""
    return hashlib.sha256(json.dumps(["latex", *sorted(set(found))]).encode("utf-8")).hexdigest()
