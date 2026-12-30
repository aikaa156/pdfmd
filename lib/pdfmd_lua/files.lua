-- pdfmd: file names with letters beyond ASCII, on Windows (v3.36.96). Pandoc gives a filter its names in UTF-8, and the C functions behind Lua's io.open,
-- os.rename, os.remove and dofile read them in the PC's own code page: with a Cyrillic user name the temporary folder, the cache and pdfmd itself were
-- not found, or a file was written under a garbled name. A filter that reaches files loads this first, on Windows only; it puts functions in the place of
-- those four that try, in this order:
--   1. the name in the code page (what Pandoc does for the filters themselves), when it can say all its letters;
--   2. if that is not possible or finds nothing, from inside the file's folder, which Pandoc can enter whatever its letters, when the file's own name
--      is ASCII;
--   3. nothing: an error that names the file. A name that is no UTF-8 is in the code page already and goes through as it is.

local open, rename, remove = io.open, os.rename, os.remove

local function plain(name) return not name:find("[\128-\255]") end

-- the name as the C functions want it, or nil when the code page lacks a letter of it
local function native(name)
  if plain(name) or not utf8.len(name) then return name end
  local ok, text = pcall(pandoc.text.toencoding, name)
  if not ok then return nil end
  local back, same = pcall(pandoc.text.fromencoding, text)
  return back and same == name and text or nil
end

-- the folder and the ASCII name in it, or nil
local function split(name)
  local folder, leaf = name:match("^(.*[/\\])([^/\\]+)$")
  if folder and plain(leaf) then return folder, leaf end
end

-- `action` from inside the folder. An old Pandoc (3.1.3) ends altogether, whatever pcall does, when it is to enter a folder that is not there; a
-- look into one that fails it reports.
local function within(folder, action)
  local there, reason = pcall(pandoc.system.list_directory, folder)
  if not there then return false, reason end
  return pcall(pandoc.system.with_working_directory, folder, action)
end

local function refused(name) return nil, name .. ": this Windows cannot open a file with these letters in its name" end

local function reach(name, action)
  if type(name) ~= "string" then return action(name) end
  local known, result = native(name), nil
  if known then
    result = table.pack(action(known))
    if result[1] or plain(name) then return table.unpack(result, 1, result.n) end
  end
  local folder, leaf = split(name)
  if folder then
    local inside
    local entered = within(folder, function() inside = table.pack(action(leaf)) end)
    if entered and (inside[1] or not result) then result = inside end
  end
  if not result then return refused(name) end
  return table.unpack(result, 1, result.n)
end

io.open = function(name, mode)
  return reach(name, function(known) return open(known, mode or "r") end)
end

os.remove = function(name) return reach(name, remove) end

os.rename = function(old, new)
  local from, to = native(old), native(new)
  if from and to then return rename(from, to) end
  local folder, leaf = split(old)
  local other, name = split(new)
  if not folder or folder ~= other then return refused(from and new or old) end
  local done
  local entered, reason = within(folder, function() done = table.pack(rename(leaf, name)) end)
  if not entered then return nil, tostring(reason) end
  return table.unpack(done, 1, done.n)
end

dofile = function(name)
  local file = assert(io.open(name, "rb"))
  local text = file:read("a")
  file:close()
  return assert(load(text, "@" .. name))()
end
