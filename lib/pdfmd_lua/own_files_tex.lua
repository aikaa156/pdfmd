-- pdfmd: the last filter in a build of an .mdz by somebody else (pdfmd_mdz/confine.py). TeX reads a file by its path only from one folder there, and none by `..`:
-- what the document or pdfmd names so is named by its place in that folder, where the archive and the cache are to be found.

local told = os.getenv("PDFMD_MDZ_NAMES")
if not told or not (FORMAT:match("latex") or FORMAT == "beamer" or FORMAT == "context") then return {} end
local pairs_of = {}
for line in told:gmatch("[^\n]+") do
  local from, to = line:match("^(.-)\t(.*)$")
  if from then pairs_of[#pairs_of + 1] = {from, to} end
end
local folder = pandoc.system.get_working_directory()

local function plain(path)
  local parts = {}
  for part in path:gmatch("[^/]+") do
    if part == ".." then parts[#parts] = nil elseif part ~= "." then parts[#parts + 1] = part end
  end
  return "/" .. table.concat(parts, "/")
end

local function names(text)
  text = text:gsub("[^%s{}%[%],\"'=|()]*%.%./[^%s{}%[%],\"'=|()]*", function(found)
    if found:sub(1, 1) == "/" or found:find("\\", 1, true) then return nil end
    return plain(folder .. "/" .. found)
  end)
  for _, pair in ipairs(pairs_of) do
    local from, to, at = pair[1], pair[2], 1
    while true do
      local start, stop = text:find(from, at, true)
      if not start then break end
      text = text:sub(1, start - 1) .. to .. text:sub(stop + 1)
      at = start + #to
    end
  end
  return text
end

local function raw(el)
  if not el.format:match("tex$") and el.format ~= "beamer" and el.format ~= "context" then return nil end
  local now = names(el.text)
  if now ~= el.text then el.text = now return el end
end

return {{RawInline = raw, RawBlock = raw}}
