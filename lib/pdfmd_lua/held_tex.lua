-- pdfmd: LaTeX that came in somebody else's .mdz waits for the reader's word (pdfmd_mdz/latex.py, which has the same rule and says why). So does Typst, whose
-- `#read` opens any file as well, since pdfmd gives it the whole disk as its root.
-- `held_tex_first.lua` runs before every other filter and looks at all of the document. A filter that reads text of its own (a table of a file, a calculation)
-- and the bibliography bring in more: `held_tex_note.lua` before it notes what is there, and `held_tex_after.lua` looks at what came since. So what pdfmd's own
-- filters and the reader's write is never taken for the archive's. What the reader's own settings say stays.

return function(mode)
  local told = os.getenv("PDFMD_MDZ_LATEX")
  if not told then return {} end
  local text = pdfmd_mdz_latex                      -- the live view has read it already (pdfmd_serve/contain.py)
  if not text then
    local file = assert(io.open(told, "r"))         -- without the rule nothing is built
    text = file:read("a")
    file:close()
  end
  local rule, mine = {}, {}
  for line in text:gmatch("[^\n]+") do
    local key, value = line:match("^(%S+)\t(.*)$")
    if key == "mine" then mine[#mine + 1] = value elseif key == "token" then rule.token = value elseif key then
      rule[key] = rule[key] or {}
      for word in value:gmatch("%S+") do rule[key][word] = true end
    end
  end
  local function squeeze(text) return (text:gsub("%s+", " "):gsub("^ ", ""):gsub(" $", "")) end
  local function readers(text)                      -- the reader's own settings say it
    text = squeeze(text)
    for _, value in ipairs(mine) do if value:find(text, 1, true) then return true end end
    return false
  end

  local defines = {newcommand = true, renewcommand = true, providecommand = true, DeclareMathOperator = true, DeclareRobustCommand = true, DeclareSIUnit = true, def = true}
  local loads = {usepackage = true, RequirePackage = true}
  local pages = {arabic = true, roman = true, Roman = true, alph = true, Alph = true, gobble = true}
  local signs = {}
  for sign in (" \t\n,;:!>|{}%#&$_-/()[]\\'\"`^~=.+*<"):gmatch(".") do signs[sign] = true end
  local own = {}
  local prefix = "mdzown"

  local function picture(name)
    local ending = name:gsub("%s+$", ""):match("%.(%w+)$")
    return ending ~= nil and rule.pictures["." .. ending:lower()] == true
  end

  local function definition(text, at)               -- the name after \newcommand, and where it ends
    local star = text:match("^%*?", at)
    local start = at + #star
    local name, stop = text:match("^%s*{%s*\\(%a+)%s*}()", start)
    if not name then name, stop = text:match("^%s*\\(%a+)()", start) end
    if name and text:match("^[%a@]", stop) then return nil end
    return name, stop, star
  end

  local checked
  local function following(name, text, at)          -- where a name that the command takes ends, false when it is not a known one, nil when it takes none
    local function good(value, stop, set) return value and set[value] and stop or false end
    if name == "begin" or name == "end" then
      local block, stop = text:match("^[ \t]*{(%a+%*?)}()", at)
      if block and name == "begin" and rule.boxes[block] and text:match("^[ \t]*%[", stop) and not text:match("^[ \t]*%[[%w%s=,.!%%:+-]*%]", stop) then return false end
      return good(block, stop, rule.blocks)
    elseif name == "newtheorem" then
      local block, stop = text:match("^%*?{(%a+)}()", at)
      return good(block, stop, rule.blocks)
    elseif name == "pagenumbering" then
      local page, stop = text:match("^{(%a+)}()", at)
      return good(page, stop, pages)
    elseif loads[name] then
      local names, stop = text:match("^%s*%[[^%[%]\\/]*%]%s*{([%w,%s-]+)}()", at)
      if not names then names, stop = text:match("^%s*{([%w,%s-]+)}()", at) end
      if not names then return false end
      for package in (names .. ","):gmatch("([^,]*),") do if not rule.packages[(package:gsub("%s+", ""))] then return false end end
      return stop
    elseif name == "includegraphics" then
      local options, shown, stop = text:match("^%*?%s*%[([^%[%]]*)%]%s*{([^{}\\%%#~^]*)}()", at)
      if not options then options = "" shown, stop = text:match("^%*?%s*{([^{}\\%%#~^]*)}()", at) end
      if not shown or not picture(shown) then return false end
      for part in options:gmatch("[^,]+") do
        local key = part:match("^%s*([^=]-)%s*$") or part:match("^%s*([^=]-)%s*=")
        if key ~= "" and not rule.keys[key] then return false end
      end
      if options:find("\\", 1, true) and not checked(options) then return false end
      return stop
    end
  end

  -- `text` as TeX may have it, or nil and what in it is not known
  function checked(text, value)
    if text:find("^^", 1, true) then return nil, "^^" end
    local out, depth, at = {}, 0, 1
    while true do
      local here = text:find("[\\{}%%]", at)
      if not here then out[#out + 1] = text:sub(at) break end
      out[#out + 1] = text:sub(at, here - 1)
      local sign = text:sub(here, here)
      at = here + 1
      if sign ~= "\\" then
        depth = depth + (sign == "{" and 1 or sign == "}" and -1 or 0)
        if depth < 0 then return nil, "}" end
        if sign == "%" and not value then
          at = text:find("\n", at, true)
          if not at then return nil, "%" end
        end
        out[#out + 1] = sign
      else
        local name = text:match("^[%a@]+", at)
        if not name then
          local next_ = text:sub(at, at)
          if not signs[next_] then return nil, "\\" .. next_ end
          out[#out + 1] = "\\" .. next_
          at = at + 1
        else
          at = at + #name
          if text:match("^[\128-\255]", at) then return nil, "\\" .. name end
          if defines[name] then
            local new, stop, star = definition(text, at)
            if new and (new:sub(1, #prefix) == prefix or name == "renewcommand" and rule.renewed[new]) then      -- renamed by a look before this one
              out[#out + 1] = text:sub(here, stop - 1)
            elseif new and own[new] then
              local named = "{\\" .. prefix .. new .. "}"
              if name == "def" then out[#out + 1] = "\\def\\" .. prefix .. new
              elseif name == "DeclareSIUnit" then out[#out + 1] = "\\DeclareSIUnit" .. named
              elseif name == "DeclareMathOperator" then out[#out + 1] = "\\DeclareMathOperator" .. star .. named
              else out[#out + 1] = "\\providecommand" .. named .. "{}\\renewcommand" .. star .. named end
            else
              return nil, "\\" .. (new or name)
            end
            at = stop
          elseif name:sub(1, #prefix) == prefix then
            out[#out + 1] = "\\" .. name
          elseif own[name] then
            out[#out + 1] = "\\" .. prefix .. name
          else
            local stop = following(name, text, at)
            if stop == false then return nil, "\\" .. name .. (text:match("^[ \t]*{[^{}\n]*}", at) or "") end
            if stop then
              out[#out + 1] = text:sub(here, stop - 1)
              at = stop
            elseif rule.known[name] then
              out[#out + 1] = "\\" .. name
            else
              return nil, "\\" .. name
            end
          end
        end
      end
    end
    if depth ~= 0 then return nil, "{" end
    return table.concat(out), ""
  end

  local function defined_in(text)
    local names, at = {}, 1
    while true do
      local start, stop = text:find("\\[%a@]+", at)
      if not start then return names end
      local name = text:sub(start + 1, stop)
      at = stop + 1
      if defines[name] then
        local new = definition(text, at)
        if new and new:sub(1, #prefix) ~= prefix and not (name == "renewcommand" and rule.renewed[new]) then names[#names + 1] = new end
      end
    end
  end

  local is_tex = {tex = true, latex = true, beamer = true, context = true}
  local function of_tex(format) format = format:lower() return is_tex[format] or format:match("tex$") ~= nil end

  -- Typst is a language, in which a name can be put together: only these few calls, with plain lengths in them
  local calls = {pagebreak = true, colbreak = true, linebreak = true, parbreak = true, v = true, h = true, line = true}
  local function typst(text)
    local rest = text:gsub("#(%a+)%(([%w%s.:,%%+-]*)%);?", function(name) return calls[name] and "" or nil end)
    return rest:match("^%s*$") ~= nil
  end
  local function of_typst(format) return format:lower() == "typst" end
  local function of_groff(format) return format:lower() == "ms" or format:lower() == "man" end       -- `.so` reads any file

  local function learn(pieces)                      -- the macros that the document defines out of known commands and of each other
    for name in pairs(rule.own or {}) do own[name] = true end
    local made = {}
    for _, piece in ipairs(pieces) do
      local names = piece:find("\\", 1, true) and defined_in(piece) or {}
      if #names > 0 then
        made[#made + 1] = {piece, names}
        for _, name in ipairs(names) do own[name] = true end
      end
    end
    repeat
      local lost = false
      for _, one in ipairs(made) do
        if not checked(one[1]) then
          for _, name in ipairs(one[2]) do if own[name] and not (rule.own or {})[name] then own[name] = nil lost = true end end
        end
      end
    until not lost
  end

  local named = {}
  local function tell(text, what, kind, language)
    text = squeeze(text)
    if #text > 90 then text = text:sub(1, 87):gsub("[\128-\255]+$", "") .. "..." end
    if named[text] then return end
    named[text] = true
    io.stderr:write(os.getenv("PDFMD_LUA_IDS") and "[pdfmd-lua:held_tex.lua:mdz-latex-held] " or "", "WARN  ", kind, " ", text, ": left out until you allow it, because of ",
                    what:gsub("%s+", " "), " (", language or "LaTeX", " that came in the .mdz can read files of this computer). Read it first (--unpack), then add --trust-embedded\n")
  end
  local function gap(block, language)
    local words = pandoc.Inlines({pandoc.Strong({pandoc.Str("[" .. (language or "LaTeX")), pandoc.Space(), pandoc.Str("left"), pandoc.Space(), pandoc.Str("out]")})})
    return block and pandoc.Para(words) or words
  end

  local for_tex = FORMAT:match("latex") or FORMAT == "beamer" or FORMAT == "context"
  local seen = {}                                   -- what stood there before the filter that ran last
  local quiet = false                               -- in a setting, where a mark would be read as a part of its value
  local function raw(el, block)
    if of_typst(el.format) and not seen[el.text] and not typst(el.text) and not readers(el.text) then
      if FORMAT ~= "typst" then return {} end       -- no other format has it
      tell(el.text, "#", "raw Typst", "Typst")
      return quiet and {} or gap(block, "Typst")
    end
    if of_groff(el.format) and not seen[el.text] and not readers(el.text) then
      if FORMAT ~= "ms" and FORMAT ~= "man" then return {} end
      tell(el.text, "its language", "raw groff", "groff")
      return quiet and {} or gap(block, "groff")
    end
    if not of_tex(el.format) or seen[el.text] then return nil end
    local now, what = checked(el.text)
    if now == el.text or readers(el.text) then return nil end
    if now then el.text = now return el end
    tell(el.text, what, "raw LaTeX")
    return quiet and {} or gap(block)
  end
  -- an old Pandoc writes a quote of a formula into Typst's text as it is, and what follows runs (pdfmd_routing/outside.py)
  local function typst_formula(text)
    text = text:gsub('"', "\u{201d}")
    if text:find("#", 1, true) then return nil, "#" end
    for name, rest in text:gmatch("\\(%a+)()") do
      if not rule.formula[name] and not own[name] and not loads[name] then return nil, "\\" .. name end
      if name == "operatorname" and not text:match("^%s*%*?%s*{[%w .*'-]*}", rest) then return nil, "\\operatorname" end
    end
    return text
  end
  local function math(el)
    if seen[el.text] then return nil end
    local now, what = checked(el.text)
    if now and FORMAT == "typst" and not readers(el.text) then
      now, what = typst_formula(now)
    end
    if now == el.text or readers(el.text) then return nil end
    if now then el.text = now return el end
    tell(el.text, what, "the formula")
    return quiet and {} or gap(false)
  end

  -- an identifier, a class or an attribute goes into LaTeX as it is in more places than anyone would list
  local function plain(text)
    if not text:find("[\\{}]") and not text:find("^^", 1, true) then return true end
    return checked(text, true) == text or readers(text)
  end
  local drawn = rule.draws and {tikz = true, asymptote = true, typst = true, cetz = true} or {}        -- only a filter that is not pdfmd's makes a picture of it
  local function attributes(el)
    if not el.attributes and not el.attr then return nil end
    local changed = false
    if not plain(el.identifier or "") then el.identifier = "" changed = true end
    local classes = pandoc.List()
    for _, class in ipairs(el.classes or {}) do if plain(class) then classes:insert(class) else changed = true end end
    if changed or #classes ~= #(el.classes or {}) then el.classes = classes changed = true end
    local gone = {}
    for key, value in pairs(el.attributes or {}) do
      if not key:match("^[%w_:.-]+$") or not plain(value) or key:lower():match("^typst:") and not value:match("^[%w%s.,:;%%+_/#-]*$") or rule.listing[key:lower()] and (el.t == "CodeBlock" or el.t == "Code") then gone[#gone + 1] = {key, value} end
    end
    for _, one in ipairs(gone) do
      el.attributes[one[1]] = nil
      tell(one[1] .. "=" .. one[2], rule.listing[one[1]:lower()] and one[1] or select(2, checked(one[2], true)) or one[1], "the attribute")
    end
    return (changed or #gone > 0) and el or nil
  end
  local function code(el)
    for _, class in ipairs(el.classes) do
      if drawn[class:lower():gsub("^{?%.?", "")] and not seen[el.text] and not readers(el.text) then
        tell(el.text, class, "the drawing")
        return gap(el.t == "CodeBlock")
      end
    end
    local now = attributes(el)
    if for_tex and el.t == "CodeBlock" then         -- LaTeX reads code up to these words, and what follows them as commands again
      local text = el.text:gsub("\\end(%s*{%s*(%a+)%*?%s*})", function(rest, name)
        name = name:lower()
        return (name:find("verb", 1, true) or name:find("listing", 1, true) or name:find("highlight", 1, true) or name:find("code", 1, true) or name == "frame")
          and "\\end " .. rest or nil
      end)
      if text ~= el.text then el.text = text return el end
    end
    return now
  end
  local function shown(el)
    if for_tex and not seen["\1" .. el.src] then
      local ending = el.src:gsub("[?#].*$", ""):match("%.(%w+)$")
      if ending and rule.code["." .. ending:lower()] then
        tell(el.src, "its ending", "the picture")
        return #el.caption > 0 and el.caption or gap(false)
      end
    end
    return attributes(el)
  end

  local prose = {title = true, subtitle = true, author = true, name = true, abstract = true, description = true, keywords = true, subject = true, date = true, institute = true,
                 affiliation = true, thanks = true, caption = true, note = true, ["toc-title"] = true, ["reference-section-title"] = true}
  local looks = {RawInline = function(el) return raw(el, false) end, RawBlock = function(el) return raw(el, true) end, Math = math, Code = code, CodeBlock = code, Image = shown,
                 Div = attributes, Span = attributes, Link = attributes, Header = attributes, Table = attributes, Figure = attributes}
  local silent = {}
  for name, run in pairs(looks) do silent[name] = function(el) quiet = true local now = run(el) quiet = false return now end end

  -- the templates put these values into a program, of Typst or of LaTeX, as they stand
  local numbers, names = "^[%w%s.,:;%%+_/#-]*$", "^[^\"\\#$]*$"
  local plain_values = {margin = numbers, papersize = numbers, fontsize = numbers, linestretch = numbers, columns = numbers, lang = numbers, region = numbers, linkcolor = numbers,
                        citecolor = numbers, filecolor = numbers, urlcolor = numbers, ["toc-depth"] = numbers, ["figure-caption-position"] = numbers, ["table-caption-position"] = numbers}
  if FORMAT == "typst" then
    for _, key in ipairs({"mainfont", "sansfont", "monofont", "mathfont", "codefont", "page-numbering", "section-numbering", "keywords", "nocite-ids"}) do plain_values[key] = names end
    for _, key in ipairs({"template", "highlighting-definitions", "definitions", "citations", "bibliographystyle", "full-bibliography"}) do plain_values[key] = numbers end
  end
  local function simple(value, form)
    local kind = pandoc.utils.type(value)
    if kind == "List" or kind == "table" and #value > 0 then
      for _, item in ipairs(value) do if not simple(item, form) then return false end end
      return true
    elseif kind == "table" or kind == "Meta" then
      for name, item in pairs(value) do if not tostring(name):match("^[%w_-]+$") or not simple(item, form) then return false end end
      return true
    end
    return kind == "boolean" or pandoc.utils.stringify(value):match(form) ~= nil
  end

  local function setting(value, key)
    local kind = pandoc.utils.type(value)
    if plain_values[key] and not simple(value, plain_values[key]) and not readers(kind == "table" and "\0" or pandoc.utils.stringify(value)) then
      tell(key, "what it says", "the setting", FORMAT == "typst" and "Typst" or nil)
      return nil
    end
    if type(key) == "string" and (key == "classoption" or key == "fontenc" or key:match("^%a+options$") and not key:match("^%a+fontoptions$")) then     -- an option of a package can name a file
      for _, item in ipairs((kind == "List" or kind == "table" and #value > 0) and value or {value}) do
        local text = pandoc.utils.type(item) == "table" and "" or pandoc.utils.stringify(item)
        if text:find("/", 1, true) and not readers(text) then tell(text, "/", "the setting") return nil end
      end
    end
    if type(key) == "string" and key:match("fallback$") and not key:match("^pdfmd") then       -- the template puts these fonts into a text of Lua
      for _, item in ipairs((kind == "List" or kind == "table" and #value > 0) and value or {value}) do
        local text = pandoc.utils.type(item) == "table" and "{" or pandoc.utils.stringify(item)
        if text:find("[^%w%s.,:;=+_/-]") and not readers(text) then tell(text, text:match("[^%w%s.,:;=+_/-]"), "the setting") return nil end
      end
    end
    if kind == "string" then
      if plain(value) then return value end
      tell(value, select(2, checked(value, true)) or value, "the setting")
      return nil
    elseif kind == "Inlines" or kind == "Blocks" then
      if prose[key] then return value:walk(looks) end
      local bad = false
      local now = value:walk({
        RawInline = function(el) if of_groff(el.format) and not readers(el.text) then bad = true end if of_typst(el.format) and not typst(el.text) and not readers(el.text) then bad = true if FORMAT == "typst" then tell(el.text, "#", "the setting", "Typst") end end if of_tex(el.format) and not readers(el.text) then local good, what = checked(el.text) if good then el.text = good return el end bad = true tell(el.text, what, "the setting") end end,
        RawBlock = function(el) if of_groff(el.format) and not readers(el.text) then bad = true end if of_typst(el.format) and not typst(el.text) and not readers(el.text) then bad = true if FORMAT == "typst" then tell(el.text, "#", "the setting", "Typst") end end if of_tex(el.format) and not readers(el.text) then local good, what = checked(el.text) if good then el.text = good return el end bad = true tell(el.text, what, "the setting") end end,
        Math = function(el) if not readers(el.text) then local good, what = checked(el.text) if good then el.text = good return el end bad = true tell(el.text, what, "the setting") end end})
      if bad then return nil end
      return now:walk(silent)
    elseif kind == "List" or kind == "table" and #value > 0 then
      local out = pandoc.List()
      for _, item in ipairs(value) do
        local now = setting(item, key)
        if now ~= nil then out:insert(now) end
      end
      return pandoc.MetaList and pandoc.MetaList(out) or out
    elseif kind == "table" or kind == "Meta" then
      local names = {}
      for name in pairs(value) do names[#names + 1] = name end
      for _, name in ipairs(names) do
        if type(name) == "string" and not plain(name) then value[name] = nil else value[name] = setting(value[name], name) end
      end
    end
    return value
  end

  local MARK = "pdfmd-held-tex"
  local function texts(doc)
    local found = {}
    local function add(el) found[#found + 1] = el.text end
    doc:walk({RawInline = add, RawBlock = add, Math = add, Code = add, CodeBlock = add, Image = function(el) found[#found + 1] = "\1" .. el.src end})
    return found
  end

  local function look(doc)
    local state = doc.meta[MARK] and pandoc.utils.type(doc.meta[MARK]) == "table" and doc.meta[MARK] or {}
    local known = state.token and pandoc.utils.stringify(state.token) == rule.token
    if mode == "first" and known then return nil end
    if mode == "note" then
      local found = pandoc.List()
      for _, text in ipairs(texts(doc)) do found:insert(pandoc.MetaString and pandoc.MetaString(text) or text) end
      doc.meta[MARK] = {token = rule.token, seen = pandoc.MetaList and pandoc.MetaList(found) or found}
      return doc
    end
    if mode == "after" and known then for _, text in ipairs(state.seen or {}) do seen[pandoc.utils.stringify(text)] = true end end
    doc.meta[MARK] = nil
    local found = {}
    local function add(el) if not el.format or of_tex(el.format) then found[#found + 1] = el.text end end
    doc:walk({RawInline = add, RawBlock = add})
    learn(found)
    if mode == "first" then
      for _, key in ipairs((function() local keys = {} for key in pairs(doc.meta) do keys[#keys + 1] = key end return keys end)()) do
        if key == "pdfmd-options" or not key:match("^pdfmd%-") then doc.meta[key] = setting(doc.meta[key], key) end
      end
    end
    local blocks = doc.blocks:walk(looks)
    local meta = doc.meta
    meta[MARK] = {token = rule.token}
    return pandoc.Pandoc(blocks, meta)
  end

  -- Lua's %a, %w and %s ask the C library, and Pandoc runs in the reader's locale: on macOS single bytes of a UTF-8 letter then count as letters and as spaces
  -- (the second byte of Р is a space), which cuts names and messages apart. The rule is about ASCII, as latex.py has it, so it is read in the C locale.
  return {{Pandoc = function(doc)
    local before = os.setlocale(nil, "ctype")
    os.setlocale("C", "ctype")
    local now = look(doc)
    os.setlocale(before, "ctype")
    return now
  end}}
end
