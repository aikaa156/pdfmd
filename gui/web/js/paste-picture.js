// Capture before CodeMirror handles the text representation of a clipboard image.
window.pastePictures = function (host, { api, setting, toast, file, state, added }) {
  host.addEventListener("paste", async event => {
    const files = event.clipboardData?.files;
    const { cur: path, editor, words: { pastePicture: words } } = state;
    if (!files?.length || !file() || file().view || !/\.(md|markdown|mdown|mkd|mkdn|mdwn)$/i.test(path)) return;
    if (!event.target.closest(".cm-content, textarea") || ![...files].some(f => f.type.startsWith("image/"))) return;
    event.preventDefault();
    event.stopPropagation();
    if (state.mdz?.refuse()) return;
    if (files.length !== 1) return toast(words.one);
    const picture = files[0], current = file(), before = editor.getText(), selection = editor.selection();
    try {
      if (state.project.unsaved || !await api.live()) return toast(words.save);
      const result = await api.pastePicture(picture, { path, folder: setting("pictureFolder"), pattern: setting("pictureName") });
      added(result.path);
      const now = editor.selection();
      if (!host.contains(document.activeElement) || path !== state.cur || file() !== current || state.editor !== editor || state.mdz?.readOnly() ||
          editor.getText() !== before || selection.from !== now.from || selection.to !== now.to) {
        toast(words.changed.replace("{{path}}", () => result.path));
        return;
      }
      if (event.target.tagName === "TEXTAREA") return editor.change([{ from: now.from, to: now.to, insert: result.text }]);
      editor.replaceSelection(result.text, false);
    } catch (error) {
      toast(words.failed.replace("{{reason}}", () => error.message));
    }
  }, true);
};
