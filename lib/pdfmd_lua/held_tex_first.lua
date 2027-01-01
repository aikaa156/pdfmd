-- pdfmd: `held_tex.lua` says what this does.
if package.config:sub(1, 1) == "\\" then pcall(function() pandoc.system.with_working_directory(pandoc.path.directory(PANDOC_SCRIPT_FILE), function() dofile("files.lua") end) end) end   -- Windows: names beyond ASCII
return dofile(pandoc.path.join({pandoc.path.directory(PANDOC_SCRIPT_FILE), "held_tex.lua"}))("first")
