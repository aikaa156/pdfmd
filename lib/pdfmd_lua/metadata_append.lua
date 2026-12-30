-- Metadata values that APPEND instead of replace (v3.31.40, entry 3du point 20).
--
-- pdfmd merges the layers itself (global metadata, a folder's .pdfmd/metadata.yaml, metadata/, the document's own front
-- matter: `author+: [B]` adds to what the layers below hold, and `pdfmd-options: {metadata-append: [author]}` makes the
-- document's own `author:` add to it too). A writer variable names the YAML file with the finished values.
-- Pandoc cannot do this part: the document's front matter beats every metadata file, so a file could never replace the
-- value the document itself sets. This filter runs FIRST, so every other filter and the template see the finished value,
-- and it removes the `key+` keys, which no template knows.

if package.config:sub(1, 1) == "\\" then pcall(function() pandoc.system.with_working_directory(pandoc.path.directory(PANDOC_SCRIPT_FILE), function() dofile("files.lua") end) end) end   -- Windows: names beyond ASCII
function Meta(meta)
  local path = PANDOC_WRITER_OPTIONS.variables["pdfmd-merged-file"]
  local merged
  if path then
    path = tostring(path)
    local file, reason = io.open(path, "rb")
    assert(file, reason)
    local yaml = file:read("a")
    file:close()
    merged = pandoc.read("---\n" .. yaml .. "---\n", "markdown").meta["pdfmd-merged"]
  end
  if merged ~= nil then
    for _, key in ipairs(merged["pdfmd-remove-keys"] or {}) do
      meta[pandoc.utils.stringify(key)] = nil
    end
    merged["pdfmd-remove-keys"] = nil
    local keys = {}
    for key in pairs(merged) do keys[#keys + 1] = key end
    for _, key in ipairs(keys) do meta[key] = merged[key] end
  end
  local plus = {}
  for key in pairs(meta) do
    if type(key) == "string" and #key > 1 and key:sub(-1) == "+" then plus[#plus + 1] = key end
  end
  for _, key in ipairs(plus) do meta[key] = nil end
  return meta
end
