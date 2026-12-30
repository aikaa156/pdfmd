-- pdfmd: the raw LaTeX that an HTML, Typst, slide or EPUB output leaves out (docs/design/routes.md, "Raw LaTeX in HTML output").
--
-- Pandoc drops raw TeX for these writers without a word. This filter runs after every other one, so what one of them converted is
-- gone by now, and changes nothing: it writes one warning with the number of pieces and the line of the first. Formulas (Pandoc
-- keeps a raw `align` for them), comments, definitions and commands that only arrange a printed page are not counted.
-- `pdfmd-raw-left` in the writer variables is a JSON list of {path, name}: the files of the document, where the line is looked up.

if package.config:sub(1, 1) == "\\" then pcall(function() pandoc.system.with_working_directory(pandoc.path.directory(PANDOC_SCRIPT_FILE), function() dofile("files.lua") end) end) end   -- Windows: names beyond ASCII
local DROPS = {epub = true, epub2 = true, epub3 = true, chunkedhtml = true, revealjs = true, slidy = true, slideous = true, s5 = true,
               dzslides = true, pptx = true, typst = true}
local QUIET = {}
for name in ([[newcommand renewcommand providecommand DeclareMathOperator DeclareRobustCommand newenvironment renewenvironment
  newtheorem theoremstyle def gdef edef xdef let setlength addtolength newlength setcounter addtocounter stepcounter newcounter
  usepackage RequirePackage PassOptionsToPackage usetikzlibrary graphicspath definecolor colorlet captionsetup hypersetup geometry
  makeatletter makeatother relax protect begingroup endgroup allowbreak sloppy fussy
  newpage clearpage cleardoublepage pagebreak nopagebreak enlargethispage needspace Needspace FloatBarrier samepage
  vspace hspace vfill hfill vskip hskip smallskip medskip bigskip addvspace noindent indent centering raggedright raggedleft
  par linebreak nolinebreak newline break null strut phantom hphantom vphantom
  tiny scriptsize footnotesize small normalsize large Large LARGE huge Huge
  singlespacing onehalfspacing doublespacing setstretch linespread selectfont
  pagestyle thispagestyle pagenumbering markboth markright frontmatter mainmatter backmatter appendix columnbreak
  label index glossary phantomsection addcontentsline addtocontents nocite bibliographystyle hyphenation]]):gmatch("%a+") do
  QUIET[name] = true
end
local MATHS = {}
for name in ("math displaymath equation eqnarray align alignat xalignat flalign gather multline split subequations dmath dgroup"):gmatch("%a+") do
  MATHS[name] = true
end

local function is_tex(format) return format == "tex" or format == "latex" end

-- whether a piece of TeX prints nothing that an HTML page would miss
local function prints_nothing(text)
  local rest = text:gsub("\\%%", "\\,"):gsub("%%[^\n]*", ""):match("^%s*(.-)%s*$")
  local environment = rest:match("^\\begin%s*{(%a+)%*?}")
  if environment and MATHS[environment] then return true end
  while rest ~= "" do
    local name, tail = rest:match("^\\(%a+)%*?%s*(.*)$")
    if not name or not QUIET[name] then return false end
    if name:match("^[gex]?def$") then
      tail = tail:match("^\\[%a@]+[^{}]*(%b{}.*)$") or ""
    elseif name == "vskip" or name == "hskip" then
      tail = tail:gsub("^[^\\]*", "", 1)
    elseif name == "let" then
      tail = tail:gsub("^\\[%a@]+%s*=?%s*\\?[%a@]*", "", 1)
    end
    local before
    repeat                                       -- its arguments: {..}, [..], and a command's name after \newcommand or \setlength
      before = tail
      tail = tail:gsub("^%b{}%s*", "", 1):gsub("^%b[]%s*", "", 1)
      if tail == before and (name:match("command$") or name:match("length$")) then
        tail = tail:gsub("^\\[%a@]+%s*([%[{])", "%1", 1)
      end
    until tail == before
    rest = tail:match("^%s*(.-)$")
  end
  return true
end

-- The line of a file where a piece of TeX stands: not one in code or a comment; `top`: it may stand in the front matter.
local function find_line(path, wanted, top)
  local file = io.open(path, "rb")
  if not file then return nil end
  local text = file:read("a"):gsub("\r\n?", "\n")
  file:close()
  local number, fence, raw_fence, comment, front = 0, nil, false, false, false
  for line in (text .. "\n"):gmatch("([^\n]*)\n") do
    number = number + 1
    if number == 1 and line:match("^%-%-%-%s*$") then
      front = true
    elseif front then
      if line:match("^%-%-%-%s*$") or line:match("^%.%.%.%s*$") then front = false
      elseif top and line:find(wanted, 1, true) then return number end
    elseif fence then
      local closing = line:match("^%s*([`~]+)%s*$")
      if closing and closing:sub(1, 1) == fence:sub(1, 1) and #closing >= #fence then
        fence = nil
      elseif raw_fence and line:find(wanted, 1, true) then
        return number
      end
    else
      local shown = line
      if comment then
        local _, stop = shown:find("-->", 1, true)
        shown = stop and shown:sub(stop + 1) or ""
        comment = stop == nil
      end
      shown = shown:gsub("<!%-%-.-%-%->", "")
      local start = shown:find("<!--", 1, true)
      if start then shown, comment = shown:sub(1, start - 1), true end
      local opening = shown:match("^%s*(```+)[^`]*$") or shown:match("^%s*(~~~+)")
      if opening then
        fence, raw_fence = opening, shown:match("{=%s*(%a+)%s*}") ~= nil and is_tex(shown:match("{=%s*(%a+)%s*}"))
      else
        local whole = shown
        shown = whole:gsub("(`+)(.-)%1()", function(_, code, after)
          return is_tex(whole:sub(after):match("^{=(%a+)}") or "") and code or ""
        end)
        if shown:find(wanted, 1, true) then return number end
      end
    end
  end
end

return {{Pandoc = function(doc)
  if not (DROPS[FORMAT] or FORMAT:match("^html") or FORMAT:match("^typst")) then return nil end
  local count, first, first_in_meta = 0, nil, false
  local in_meta = true
  local function note(element)
    if is_tex(element.format) and not prints_nothing(element.text) then
      count = count + 1
      if not first then first, first_in_meta = element.text, in_meta end
    end
  end
  local look = {traverse = "topdown", RawInline = note, RawBlock = note}
  for _, key in ipairs({"title", "subtitle", "author", "abstract"}) do
    local value = doc.meta[key]
    local kind = value and pandoc.utils.type(value)
    if kind == "Inlines" then pandoc.Plain(value):walk(look)
    elseif kind == "Blocks" then pandoc.Div(value):walk(look)
    elseif kind == "List" then
      for _, item in ipairs(value) do
        if pandoc.utils.type(item) == "Inlines" then pandoc.Plain(item):walk(look) end
      end
    end
  end
  in_meta = false
  pandoc.Div(doc.blocks):walk(look)
  if count == 0 then return nil end

  local wanted = first:match("^%s*([^\n]*)"):match("^(.-)%s*$")
  local ok, files = pcall(pandoc.json.decode, tostring(PANDOC_WRITER_OPTIONS.variables["pdfmd-raw-left"] or "[]"), false)
  files = ok and type(files) == "table" and files or {}
  local where = files[1] and files[1].name or "raw"
  for index, file in ipairs(files) do
    local line = find_line(file.path, wanted, first_in_meta and index == 1)
    if line then where = file.name .. ":" .. line break end
  end
  local sample = first:gsub("%s+", " ")
  if utf8.len(sample) and utf8.len(sample) > 40 then sample = sample:sub(1, utf8.offset(sample, 41) - 1) .. "..." end
  local target_name = DROPS[FORMAT] and FORMAT or (FORMAT:match("^typst") and "typst" or "html")
  io.stderr:write(os.getenv("PDFMD_LUA_IDS") and "[pdfmd-lua:raw_left.lua:raw-latex-left-out] " or "", string.format(
    "WARN  %s: %d piece%s of raw LaTeX %s left out, %s has no place for %s: %s (--raw converts or draws what it can)\n",
    where, count, count == 1 and "" or "s", count == 1 and "is" or "are",
    target_name, count == 1 and "it" or "them", sample))
end}}
