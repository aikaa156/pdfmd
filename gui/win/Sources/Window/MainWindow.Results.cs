using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Text.Json;

namespace ColophonWin;

public partial class MainWindow
{
    private readonly Dictionary<string, string> _originals = new();
    private readonly Dictionary<string, DesktopResult> _saved = new();
    private static string DestinationFile => Path.Combine(AppPaths.DataDir, "convert-destination.json");
    private string? _askedRun, _askedFolder;

    private string? AskFolder()
    {
        using var dialog = new System.Windows.Forms.FolderBrowserDialog { Description = "Save conversions to" };
        return dialog.ShowDialog() == System.Windows.Forms.DialogResult.OK ? dialog.SelectedPath : null;
    }

    private async Task ResultMessageAsync(JsonElement root)
    {
        if (_serve is not { } session || _readers != null) return;
        var call = ServerCall.Text(root, "call");
        object reply;
        try { reply = await ResultActionAsync(root); }
        catch (Exception e) when (e is not OutOfMemoryException) { reply = new { failed = true }; }
        if (!_closed && _serve == session && Origins.IsServeOrigin(Browser?.Source ?? "", session.Info.Port))
            await EvalAsync("window.__colophonHost.answer(" + JsonSerializer.Serialize(call) + "," +
                JsonSerializer.Serialize(reply) + ")", PageLimit);
    }

    private async Task<object> ResultActionAsync(JsonElement root)
    {
        string Get(string key) => ServerCall.Text(root, key) ?? "";
        var destination = Destination.Read(DestinationFile);
        switch (Get("action"))
        {
            case "mode":
                var mode = Get("mode");
                if (mode is "beside" or "downloads" or "folder" or "ask")
                {
                    var folder = mode == "folder" ? AskFolder() : null;
                    if (mode != "folder" || folder != null)
                    {
                        destination = new Destination { Mode = mode, Folder = folder };
                        destination.Remember(DestinationFile);
                    }
                }
                return new { mode = destination.Mode, folder = Path.GetFileName(destination.Folder) };
            case "forget":
                _originals.Remove(Get("upload"));
                return new { };
            case "save":
                if (_serve is not { } session || !_originals.TryGetValue(Get("upload"), out var original))
                    return new { unknown = true };
                var directory = Path.GetDirectoryName(original)!;
                if (destination.Mode == "downloads") directory = Destination.Downloads();
                if (destination.Mode == "folder") directory = destination.Folder ?? directory;
                if (destination.Mode == "ask")
                {
                    if (_askedRun != Get("run"))
                    {
                        _askedRun = Get("run");
                        _askedFolder = AskFolder();
                    }
                    if (_askedFolder == null) return new { cancelled = true };
                    directory = _askedFolder;
                }
                var url = "/api/result?id=" + Uri.EscapeDataString(Get("result")) + "&desktop=" + Uri.EscapeDataString(Get("upload"));
                using (var request = ServerCall.Request(session.Info, HttpMethod.Get, url))
                using (var response = await ServerCall.Client.SendAsync(request))
                {
                    response.EnsureSuccessStatusCode();
                    var name = response.Content.Headers.ContentDisposition?.FileNameStar;
                    if (name == null) return new { failed = true };
                    var data = await response.Content.ReadAsByteArrayAsync();
                    if (_closed || session != _serve) return new { cancelled = true };
                    var saved = await Task.Run(() => DesktopResult.Save(directory, Destination.Downloads, name, data));
                    var key = Guid.NewGuid().ToString("N");
                    _saved[key] = saved;
                    return new { key, name = Path.GetFileName(saved.FileName), fallback = saved.Fallback,
                        folder = Path.GetFileName(Path.GetDirectoryName(saved.FileName)), mode = destination.Mode };
                }
        }
        var id = Get("key");
        if (!_saved.TryGetValue(id, out var receipt)) return new { failed = true };
        var path = receipt.FileName;
        switch (Get("action"))
        {
            case "undo":
                _saved.Remove(id);
                return new { moved = await Task.Run(receipt.Unchanged) && ResultBin.Move(path) };
            case "show":
                Process.Start("explorer.exe", "/select,\"" + path + "\"");
                break;
            case "open":
                if (Path.GetExtension(path).ToLowerInvariant() is ".md" or ".markdown" or ".txt" or ".pdf")
                    await OpenFileAsync(path);
                break;
            case "release":
                _saved.Remove(id);
                break;
        }
        return new { };
    }
}
