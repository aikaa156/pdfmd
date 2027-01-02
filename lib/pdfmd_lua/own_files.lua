-- pdfmd: a build of an .mdz by somebody else uses the files that came in it (pdfmd_mdz/confine.py, which has the same rule and says why).
-- What names a file from elsewhere is left out and named: a picture leaves its caption, a raw piece and a value of the metadata nothing.
-- Runs first and last, since a filter in between can read a file, or make a picture out of a table cell.

local told = os.getenv("PDFMD_MDZ_FILES")
if not told then return {} end
local rule = pandoc.json and pandoc.json.decode(told, false)
if not rule then
  -- Pandoc before 3.1.1 has no JSON for a filter: a small reader of what confine.py writes
  local at = 1
  local function value()
    at = told:find("%S", at)
    local sign = told:sub(at, at)
    if sign == '"' then
      local out = {}
      at = at + 1
      while true do
        local stop = told:find('["\\]', at)
        out[#out + 1] = told:sub(at, stop - 1)
        if told:sub(stop, stop) == '"' then at = stop + 1 return table.concat(out) end
        local kind = told:sub(stop + 1, stop + 1)
        if kind == "u" then
          local code = tonumber(told:sub(stop + 2, stop + 5), 16)
          at = stop + 6
          if code >= 0xD800 and code < 0xDC00 then
            code = 0x10000 + (code - 0xD800) * 0x400 + tonumber(told:sub(at + 2, at + 5), 16) - 0xDC00
            at = at + 6
          end
          out[#out + 1] = utf8.char(code)
        else
          out[#out + 1] = ({n = "\n", t = "\t", r = "\r", b = "\b", f = "\f"})[kind] or kind
          at = stop + 2
        end
      end
    elseif sign == "[" or sign == "{" then
      local out, close = {}, sign == "[" and "]" or "}"
      at = told:find("%S", at + 1)
      while told:sub(at, at) ~= close do
        local item = value()
        if close == "}" then
          at = told:find(":", at, true) + 1
          out[item] = value()
        else
          out[#out + 1] = item
        end
        at = told:find("[,%]}]", at)
        if told:sub(at, at) == "," then at = told:find("%S", at + 1) end
      end
      at = at + 1
      return out
    end
    local word = told:match("^[%w.+-]+", at)
    at = at + #word
    if word == "true" then return true elseif word == "false" then return false end
    return tonumber(word)
  end
  rule = value()
end

local function set(list) local out = {} for _, item in ipairs(list or {}) do out[item] = true end return out end
local roots, held, own = set(rule.roots), set(rule.held), set(rule.own)
local folded = rule.windows and function(text) return text:lower() end or function(text) return text end

local function plain(path)
  path = path:gsub("\\", "/")
  local drive = path:match("^%a:/") and path:sub(1, 2) or ""
  local rooted = path:sub(#drive + 1)
  local parts = {}
  for part in rooted:gmatch("[^/]+") do
    if part == ".." and #parts > 0 and parts[#parts] ~= ".." then parts[#parts] = nil
    elseif part ~= "." and not (part == ".." and rooted:sub(1, 1) == "/") then parts[#parts + 1] = part end
  end
  return drive .. (rooted:sub(1, 1) == "/" and "/" or "") .. table.concat(parts, "/")
end

local function within(path, place)
  path, place = folded(path), folded(place):gsub("/$", "")
  return path == place or path:sub(1, #place + 1) == place .. "/"
end

local function inside(path)
  path = plain(path)
  for _, place in ipairs(rule.allowed) do if within(path, place) then return true end end
  for _, start in ipairs(rule.made) do if folded(path):sub(1, #start) == folded(start) then return true end end
  return false
end

local entities = {amp = "&", sol = "/", bsol = "\\", period = ".", colon = ":", quot = '"', apos = "'", lt = "<", gt = ">", num = "#", quest = "?", percnt = "%",
                  Tab = "", NewLine = "", nbsp = " ", lowbar = "_", lpar = "(", rpar = ")", commat = "@", equals = "=", excl = "!"}
local function letter(code) code = code and code > 0 and code < 0x110000 and code or 0xFFFD return utf8.char(code) end
local function unescape(text)
  return (text:gsub("&#[xX](%x+);?", function(code) return letter(tonumber(code, 16)) end):gsub("&#(%d+);?", function(code) return letter(tonumber(code)) end)
          :gsub("&(%a+);", entities))
end
local function unquote(text) return (text:gsub("%%(%x%x)", function(code) return string.char(tonumber(code, 16)) end)) end
local function trimmed(text) return (text:gsub("[%z\1-\31]", ""):gsub("^%s+", ""):gsub("%s+$", "")) end

-- whether `value` names a file from elsewhere; `sure`: it stands where only a file is named
local function outside(value, sure)
  value = trimmed(value)
  local decoded = unescape(value)
  for _, text in ipairs({value, decoded, unquote(decoded), unquote(unquote(decoded))}) do
    for _, form in ipairs({text, (text:gsub("[?#].*$", ""))}) do
      local certain, skip = sure, false
      if form:lower():match("^file:") then
        form, certain = form:sub(6), true
        if form:match("^//") then form = form:gsub("^//[^/\\]*", "") end
      elseif form:match("^%a[%w+.-]+:") then
        skip = true
      end
      if not skip and form ~= "" then
        form = form:gsub("\\", "/")
        if form:match("^~[%w._-]*/") or form:match("^%a:/") and not inside(form) then return true end
        if form:sub(1, 1) == "/" then
          local first = plain(form):match("^/([^/ \t\r\n]+)")
          if (certain or rule.windows and form:match("^//[^ \t\r\n/]+/[^ \t\r\n/]") or first and roots[first:lower()]) and #form > 1 and not inside(form) then return true end
        elseif form:find("..", 1, true) and not within(plain(rule.folder .. "/" .. form), rule.top) then
          return true
        end
        if held[form:match("[^/]*$")] and (certain or form:find(".", 1, true)) then return true end
      end
    end
  end
  return false
end

local loading = {src = true, srcset = true, href = true, poster = true, background = true, ["background-image"] = true, ["background-video"] = true,
                 ["background-iframe"] = true}
local whole = {data = true, code = true, codebase = true, archive = true, lowsrc = true}
local function loads(name)
  name = name:lower()
  return whole[name] or loading[name] or loading[name:match("[:-](%a+)$") or ""] or loading[name:match("[:-](%a+%-%a+)$") or ""] or name:match("src$") ~= nil
      or name:match("srcset$") ~= nil or name:match("href$") ~= nil
end

local function bare(value) return (value:gsub("^[\"']", ""):gsub("[\"']$", "")) end

local function value_outside(name, value)
  if name:lower():match("srcset$") then
    for piece in value:gmatch("[^%s,]+") do if outside(piece, true) then return true end end
    return false
  end
  return outside(value, true)
end

local function style_outside(text)
  local decoded = text:gsub("\\(%x%x?%x?%x?%x?%x?)%s?", function(code) return letter(tonumber(code, 16)) end):gsub("\\([^\n])", "%1"):gsub("/%*.-%*/", "")
  for _, form in ipairs({text, decoded}) do
    local low = form:lower()
    for _, call in ipairs({"url%(%s*()", "src%(%s*()", "image%(%s*()", "image%-set%(%s*()", "@import%s*()[\"']", "[;%s]url%s*=%s*()"}) do
      for at in low:gmatch(call) do
        local rest = form:sub(at)
        local value = rest:match('^"([^"]*)') or rest:match("^'([^']*)") or rest:match("^([^)\"'>%s]*)")
        if value and value ~= "" and outside(value, true) then return true end
      end
    end
  end
  return false
end

local function page_outside(text)
  -- a piece that stops inside a tag, a comment or a style could be finished by the next one
  local open = text:gsub("<!%-%-.-%-%->", ""):gsub("<%a[^>\"']*>", ""):gsub("<%a[%w:-]*[^<>]-%b\"\"[^<>]*>", ""):gsub("<[^<>]*>", "")
  if open:match("<[%a!]") and open:match("<[%a!][^>]*$") then return true end
  for _, form in ipairs({text, unescape(text), unescape(unescape(text))}) do
    -- the links that only lead somewhere are taken out, tag by tag
    local out, at = {}, 1
    while true do
      local start, stop, name = form:find("<(%a[%w:-]*)", at)
      if not start then out[#out + 1] = form:sub(at) break end
      out[#out + 1] = form:sub(at, start - 1)
      local stand = stop + 1
      while stand <= #form do
        local sign = form:sub(stand, stand)
        if sign == ">" then break end
        if sign == '"' or sign == "'" then stand = form:find(sign, stand + 1, true) or #form end
        stand = stand + 1
      end
      local tag = form:sub(start, stand)
      name = name:lower()
      if (name == "a" or name == "area") and not tag:lower():find("attachment", 1, true) and not tag:lower():find("rel%s*=[^>]*&") then      -- WeasyPrint puts a `rel=attachment` into the PDF
        tag = tag:gsub("([%s\"'/])[hH][rR][eE][fF]%s*=%s*%b\"\"", "%1"):gsub("([%s\"'/])[hH][rR][eE][fF]%s*=%s*%b''", "%1"):gsub("([%s\"'/])[hH][rR][eE][fF]%s*=%s*[^%s\"'>]+", "%1")
      end
      out[#out + 1] = tag
      at = stand + 1
    end
    local rest = table.concat(out)
    for name, here in rest:gmatch("([%w:._-]+)%s*=%s*()") do
      if loads(name) then
        local tail = rest:sub(here)
        local value = tail:match('^"([^"]*)') or tail:match("^'([^']*)") or tail:match("^([^%s>]+)")
        if value and value_outside(name, value) then return true end
      end
    end
    if style_outside(rest) then return true end
    for found in rest:gmatch("[fF][iI][lL][eE]:[\\/]+[^%s\"'<>)]*") do if outside(found, true) then return true end end
  end
  return false
end

local reading = set{"input", "include", "includegraphics", "includesvg", "includepdf", "includestandalone", "InputIfFileExists", "IfFileExists", "openin", "import",
                    "subimport", "verbatiminput", "lstinputlisting", "inputminted", "addbibresource", "bibliography", "graphicspath", "pgfimage",
                    "pgfplotstableread", "csvreader"}
local stop = "[^%s{}%[%],\"'|()]"

local function tex_outside(text)
  text = ("\n" .. text):gsub("\n[ \t]*%%[^\n]*", "\n")
  if text:find("^^", 1, true) or text:find("[^%w\\]~/%w") then return true end
  for name, here in text:gmatch("\\(%a+)%*?%s*()") do
    if reading[name] then
      local tail = text:sub(here)
      while tail:match("^%b[]") do tail = tail:gsub("^%b[]%s*", "") end
      local value = tail:match("^{+([^{}]*)") or tail:match("^[=%w%s]*([^%s{}]+)")
      if value then
        if value:gsub("\\jobname", ""):find("\\", 1, true) then return true end
        if outside(value, true) then return true end
      end
    end
  end
  for before, found in text:gmatch("()(" .. stop .. "*%.%.[/\\]" .. stop .. "*)") do if outside(found) then return true end end
  for before, found in text:gmatch("([^%w\\/.:)*}])(/+" .. stop .. "+)") do if outside(found) then return true end end
  for before, found in text:gmatch("(%A)(%a:[/\\]+" .. stop .. "+)") do if outside(found) then return true end end
  for found in text:gmatch("[fF][iI][lL][eE]:/" .. stop .. "+") do if outside(found, true) then return true end end
  for name in pairs(held) do
    local stem = name:match("^(.+)%.(%a+)$")
    if stem and text:find("{" .. stem .. "}", 1, true) or text:find(name, 1, true) then return true end
  end
  return false
end

local named = {}
local function left(what, kind, names)
  what = trimmed(what:gsub("%s+", " "))
  if #what > 120 then what = what:sub(1, 117):gsub("[\128-\255]+$", "") .. "..." end
  if named[what] then return end
  named[what] = true
  io.stderr:write(os.getenv("PDFMD_LUA_IDS") and "[pdfmd-lua:own_files.lua:mdz-outside-file] " or "", "WARN  ", kind or "", what,
                  ": left out, since it ", (names or held[what:match("[^/]*$")]) and "names a file that is" or "is", " not in the .mdz. An archive by somebody else is built from its own files only; put the file into the archive, ",
                  "or unpack it (--unpack) and build there\n")
end

local function raw(el)
  local format = el.format:lower()
  if format:match("tex$") or format == "beamer" or format == "context" then
    if tex_outside(el.text) then left(el.text, "raw LaTeX ", true) return {} end
  elseif page_outside(el.text) then
    left(el.text, format:match("html") and "raw HTML " or "raw " .. format .. " ", true)
    return {}
  end
end

local function attributes(el)
  local gone = {}
  for name, value in pairs(el.attributes) do
    if name:lower() == "style" and style_outside(value) or name:lower() ~= "style" and loads(name) and value_outside(name, value) then
      gone[#gone + 1] = name
      left(value)
    end
  end
  for _, name in ipairs(gone) do el.attributes[name] = nil end
  return #gone > 0
end
local function carrier(el) if attributes(el) then return el end end

local diagrams = set{"mermaid", "plantuml", "graphviz", "dot", "tikz", "asymptote", "cetz", "typst", "d2", "ascii", "svgbob", "ditaa"}
local function block(el)
  for _, class in ipairs(el.classes) do
    if diagrams[class:lower()] then
      local text = el.text:gsub('"%s*%+%s*"', "")
      if tex_outside(text) or page_outside("<x>" .. text:gsub("<", "&lt;") .. "</x>") then
        left(el.text, "a " .. class .. " diagram ", true)
        return {}
      end
    end
  end
  return carrier(el)
end

local function value_of(value)
  local kind = pandoc.utils.type(value)
  if kind == "string" then return value end
  if kind == "Inlines" then return pandoc.utils.stringify(value) end
  if kind == "Blocks" and #value == 1 and (value[1].t == "Para" or value[1].t == "Plain") then return pandoc.utils.stringify(value) end
end

local function cleaned(value)
  local text = value_of(value)
  if text then
    if not own[trimmed(text:gsub("%s+", " "))] and outside(text) then left(text) return nil end
    return value
  end
  local kind = pandoc.utils.type(value)
  if kind == "List" or kind == "table" and #value > 0 then
    local out = pandoc.List()
    for _, item in ipairs(value) do
      local now = cleaned(item)
      if now ~= nil then out:insert(now) end
    end
    return pandoc.MetaList and pandoc.MetaList(out) or out
  elseif kind == "table" or kind == "Meta" then
    for key, item in pairs(value) do value[key] = cleaned(item) end
  end
  return value
end

return {
  {Meta = function(meta)
    local names = {}
    for key in pairs(meta) do names[#names + 1] = key end
    for _, key in ipairs(names) do if not key:match("^pdfmd%-") then meta[key] = cleaned(meta[key]) end end
    return meta
  end},
  {Image = function(el)
     -- the live view shows each picture as the file of the archive that it is, or as missing (pdfmd_serve/core.py)
     if not rule.live and outside(el.src, true) then
       left(el.src)
       return #el.caption > 0 and el.caption or pandoc.Str("")
     end
     return carrier(el)
   end,
   RawInline = raw, RawBlock = raw, CodeBlock = block, Code = carrier, Div = carrier, Span = carrier,
   Link = function(el)
     if (el.attributes.rel or ""):lower():find("attachment", 1, true) and outside(el.target, true) then left(el.target) el.attributes.rel = nil return el end
     return carrier(el)
   end, Header = carrier, Table = carrier, Figure = carrier},
}
