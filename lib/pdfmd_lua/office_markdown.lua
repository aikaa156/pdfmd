-- pdfmd: Markdown of an Office file that office_input.lua has cleaned, for --stop-at markdown and an import: a person reads
-- it, and Pandoc and pdfmd may read it again.
--
-- The text goes on as Markdown, which Pandoc and pdfmd read again. Pandoc's writer escapes what it knows to be read there,
-- and that is not all ({ after code, @ after a bracket, ==, a caption's "Table:"). So every sign is escaped here, whatever
-- it means; only the comma, the semicolon and the slash begin nothing. The curly quotes too, which `smart` would turn round.
local QUOTES = { ["\u{2018}"] = true, ["\u{2019}"] = true, ["\u{201C}"] = true, ["\u{201D}"] = true }

local function literal(text)
  text = text:gsub("[\t-\r]", " "):gsub("[!-+%-.:<-@%[\\%]^_`{-~]", "\\%0")
  text = text:gsub("\xE2\x80[\x98-\x9D]", function(quote) return QUOTES[quote] and "\\" .. quote or nil end)
  return pandoc.RawInline("markdown", text)
end

-- Pandoc's reader reads what stands in ^...^ and ~...~ twice, so that an escaped sign is a sign again: what holds one
-- is written on the line.
local function raised(el)
  for _, item in ipairs(el.content) do
    if item.t ~= "Str" or item.text:find("[^%w%+%-,()\x80-\xFF]") or item.text:find("--", 1, true) or item.text:find("\xE2\x80") then
      return el.content
    end
  end
end

-- An empty comment, as Pandoc's own writer puts it between two lists: it keeps apart what its Markdown would join, a list
-- and the table after it, or two pieces in bold that touch. It is no text in any format.
local APART = "<!-- -->"
local PLAIN = { Str = true, Space = true, SoftBreak = true, LineBreak = true }
local LISTS = { BulletList = true, OrderedList = true, DefinitionList = true }

local function apart_inlines(inlines)
  local out = pandoc.List({})
  for index, item in ipairs(inlines) do
    local before = inlines[index - 1]
    if before and not PLAIN[before.t] and (not PLAIN[item.t] or before.t == "Math" and item.t == "Str") then
      out:insert(pandoc.RawInline("markdown", APART))
    end
    out:insert(item)
  end
  return out
end

local function apart_blocks(blocks)
  local out = pandoc.List({})
  for index, item in ipairs(blocks) do
    if index > 1 and LISTS[blocks[index - 1].t] and not LISTS[item.t] then
      out:insert(pandoc.RawBlock("markdown", APART))
    end
    out:insert(item)
  end
  return out
end

-- Emphasis that begins or ends with a space has none for Markdown (a word marked together with the space after it): the
-- space goes outside. One that begins or ends with emphasis would be *****, which says nothing certain.
local BLANK = { Space = true, SoftBreak = true, LineBreak = true }

local function emphasis(el)
  local content = pandoc.Inlines(el.content):walk({ [el.t] = function(inner) return inner.content end })       -- bold in bold is bold
  local before, after = pandoc.List({}), pandoc.List({})
  while content[1] and BLANK[content[1].t] do before:insert(content:remove(1)) end
  while content[1] and BLANK[content[#content].t] do after:insert(1, content:remove()) end
  if content[1] then
    if not PLAIN[content[1].t] then content:insert(1, pandoc.RawInline("markdown", APART)) end
    if not PLAIN[content[#content].t] then content:insert(pandoc.RawInline("markdown", APART)) end
    el.content = content
    before:insert(el)
  end
  before:extend(after)
  return before
end

-- Every other byte of an address as %XX: nothing in it can end the address or begin something else.
local function safe_address(target)
  return (target:gsub("[^A-Za-z0-9%-._~:/?#@!$&+,;=%%]", function(byte) return string.format("%%%02X", byte:byte()) end)
    :gsub("(&#?%w+);", "%1%%3B"))
end

-- Code and equations are not escaped: a line break in them could end them, and a space at their edge joins or breaks them.
local function trimmed(el)
  local text = el.text:gsub("[\r\n]+", " ")
  if el.t == "Math" then text = text:gsub("^[%s]+", ""):gsub("\\%s+$", ""):gsub("%s+$", "") end
  local before, inside, after = text:match("^(%s*)(.-)(%s*)$")
  local out = pandoc.List({})
  if before ~= "" then out:insert(pandoc.Space()) end
  if inside ~= "" then
    el.text = inside
    out:insert(el)
  end
  if after ~= "" and inside ~= "" then out:insert(pandoc.Space()) end
  return out
end

-- An image alone in its paragraph would become a figure, with its alternative text as a caption.
local function alone(el)
  if #el.content == 1 and el.content[1].t == "Image" then
    el.content:insert(pandoc.RawInline("markdown", APART))
    return el
  end
end

function Pandoc(doc)
  return doc:walk({
    Superscript = raised, Subscript = raised, Code = trimmed, Math = trimmed, Para = alone,
    Header = function(el)
      if not el.identifier:match("^ref%-%d+$") then el.identifier = "" end
      return el
    end,
    Link = function(el)
      if el.target:sub(1, 1) ~= "#" then el.target = safe_address(el.target) end
      return el
    end,
  }):walk({ Inlines = apart_inlines, Blocks = apart_blocks, Emph = emphasis, Strong = emphasis, Strikeout = emphasis })
    :walk({ Str = function(el) return literal(el.text) end })
end
