// Convert works with the same formats and build requests as Export As.
(function (root) {
  "use strict";
  const word = path => /\.docx?$/i.test(path);
  function choices(formats, path) {
    if (word(path)) return formats.filter(f => f.id === "pdf");
    if (!/\.(md|markdown|mdown|mkd|mkdn|mdwn)$/i.test(path)) return [];
    return formats.filter(f => !f.id.startsWith("pdf:") && f.id !== "mdz");
  }
  function row(formats, stars, counts, limit) {
    const ids = formats.map(f => f.id);
    const used = ids.filter(id => !stars.includes(id) && counts[id] > 0);
    return [stars.filter(id => ids.includes(id)), used.sort((a, b) => counts[b] - counts[a]).slice(0, Math.max(0, limit))];
  }
  // Only the server knows whether the name (or a picture folder) is free.
  async function make(file, format, build) {
    const stem = file.replace(/\.[^./]+$/, "");
    for (let n = 1; ; n++) {
      const output = stem + (n === 1 ? "" : "-" + n) + "." + format.extension;
      if (output.toLowerCase() === file.toLowerCase()) continue;
      const result = await build({ file, format: format.id, output, replace: false });
      if (result.code === "exists" || result.code === "output_is_source") continue;
      return { ...result, path: result.outputs?.[0] || output, renamed: n > 1 };
    }
  }
  const api = { choices, row, make };
  if (typeof module !== "undefined") module.exports = api;
  else root.AppConvert = api;
})(globalThis);
