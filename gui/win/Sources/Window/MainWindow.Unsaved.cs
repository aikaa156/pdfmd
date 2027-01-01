using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Windows;

namespace ColophonWin;

// A text that has no place yet. pdfmd keeps it in a folder of its own (--serve-new), so the live view, a build and a pasted picture work at once. The first save asks
// where it belongs: pdfmd copies the text and what was put in to that place, and the window goes on in the folder there, with its tabs. The page has no way out of its
// folder, so this is done by the command line (pdfmd --api POST /api/unsaved). After a crash the next start opens the text again (WaitingTexts).
public partial class MainWindow
{
    private bool _unsaved;                // _folder is then the folder it waits in and is never shown as the person's
    private bool _pageReady;              // the page of this server has opened its first file
    private IDisposable? _textHeld;

    internal bool IsUnsaved => _unsaved;

    /// <summary>Whether Windows has to wait with signing out: something here is in no file of the person's, or the window is asking about it.</summary>
    internal bool HoldsUnsaved => !_closed && (_dirty || _leaving);

    /// <summary>Stands in for the dialog under <c>--smoke</c>.</summary>
    internal Func<string, string?>? PickPlace { get; set; }

    private sealed record Place(string Folder, string File, Dictionary<string, string> Names);

    private TimeSpan PageLimit => TimeSpan.FromSeconds(Math.Max(1, _settings.PageAnswerSeconds));

    /// <summary>A new text, or one that waits since a crash.</summary>
    internal async Task OpenTextAsync(string? waiting)
    {
        if (waiting is not null && (_textHeld = WaitingTexts.Hold(waiting)) is null) waiting = null;      // another Colophon was quicker
        await OpenFolderAsync(Path.GetTempPath(), null, text: waiting ?? "");
    }

    /// <summary>The server has it open. A folder that pdfmd does not know as such a text (its data folder is another one now) is a folder like any other.</summary>
    private void TextOpened(string? folder, string asked)
    {
        if (folder is null)
        {
            WaitingTexts.Forget(asked);
            LetTextGo();
            (_folder, _project) = (asked, Path.GetFileName(asked));
            return;
        }
        _unsaved = true;
        _folder = folder;
        _textHeld ??= WaitingTexts.Hold(folder);
        WaitingTexts.Remember(folder);
    }

    /// <summary>Whether this window shows a new text in which nothing was written: another document may take its place.</summary>
    private bool IsBlankText => _unsaved && !_dirty && _folder is not null && WaitingTexts.IsBlank(_folder);

    private async Task HoldPageAsync(bool on) =>
        await EvalAsync(on ? "document.body.inert = true; 0" : "window.appResume && window.appResume(); 0", PageLimit);

    /// <summary>Whether the window may leave its text: saved to a place, not wanted, or kept by pdfmd for the next start.</summary>
    private async Task<bool> SettleTextAsync(string what)
    {
        var may = await MayLetTextGoAsync(what);
        if (may) LetTextGo();
        else if (!_closed) await HoldPageAsync(false);
        return may;
    }

    private void LetTextGo()
    {
        _unsaved = false;
        _textHeld?.Dispose();
        _textHeld = null;
    }

    private async Task<bool> MayLetTextGoAsync(string what)
    {
        if (!_pageSpoke || _pageGone || !ServerRuns) return await LeaveTextWithoutPageAsync();
        await HoldPageAsync(true);                                // what is typed from here on would be in no file
        var dirty = await PageDirtyAsync();
        if (_pageGone || !ServerRuns) return await LeaveTextWithoutPageAsync();
        if (dirty is null)
            return !_dirty || Ask("The page does not answer. What has reached pdfmd is kept, and is here again the next time Colophon starts.\n\nClose the text anyway?",
                                  MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
        var answer = dirty == true ? AskSave(_project ?? "Untitled") : MessageBoxResult.No;
        if (answer is not (MessageBoxResult.Yes or MessageBoxResult.No) || !MayEndBuild(what)) return false;
        if (answer == MessageBoxResult.Yes && await PutInPlaceAsync() is null) return false;
        await DropTextAsync(_serve!, _folder!);
        return true;
    }

    /// <summary>No page to ask: it is not there yet, it crashed, or pdfmd has stopped. A text with something in it waits for the next start.</summary>
    private async Task<bool> LeaveTextWithoutPageAsync()
    {
        if (_folder is not null && WaitingTexts.IsBlank(_folder) && !_dirty)
        {
            if (_serve is { HasExited: false } serve) await DropTextAsync(serve, _folder);
            return true;
        }
        return !_dirty || _pageGone || ServerRuns ||
            Ask("pdfmd has stopped, so this text cannot be saved now.\n\nWhat has reached pdfmd is kept and is here again the next time Colophon starts. What you typed last may be lost: copy it first.\n\nClose anyway?",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
    }

    /// <summary>pdfmd takes the folder away: the text is somewhere else now, or nobody wants it.</summary>
    private async Task DropTextAsync(ServeSession serve, string folder)
    {
        WaitingTexts.Forget(folder);
        if (!serve.HasExited) await ServerCall.TellAsync(serve.Info, HttpMethod.Delete, "/api/unsaved", new { }, SaveLimit);
    }

    /// <summary>Save in a text without a place.</summary>
    private async Task SaveTextAsync()
    {
        if (!_unsaved || _leaving || _closed || _starting || !ServerRuns) return;
        _leaving = true;
        var went = false;
        try
        {
            await HoldPageAsync(true);
            if (MayEndBuild("saving the text to its place") && await PutInPlaceAsync() is { } place) went = await GoOnInAsync(place);
        }
        finally
        {
            if (!went && !_closed) await HoldPageAsync(false);
            _leaving = false;
        }
    }

    /// <summary>Asks for the place and has pdfmd copy everything there; null when the person gave it up or it did not work, which is said.</summary>
    private async Task<Place?> PutInPlaceAsync()
    {
        var until = DateTime.UtcNow + SaveLimit;
        var written = ServerCall.Parsed(await PageAnswerAsync("window.appPlace()", () => DateTime.UtcNow < until && !_pageGone && !_closed));
        if (ServerCall.Text(written, "path") is not { } path || ServerCall.Text(written, "name") is not { } name)
        {
            if (!_closed) Inform("The text was not saved. Its newest state could not be written to the folder it waits in; the page says why.");
            return null;
        }
        if (ChoosePlace(name) is not { Length: > 0 } chosen || _closed || _folder is not { } folder) return null;
        var answer = await Task.Run(() => Copy(folder, new { path, file = Path.GetFullPath(chosen), replace = true }));      // the dialog has asked about a file that is there
        if (ServerCall.Text(answer, "folder") is { } home && ServerCall.Text(answer, "file") is { } file && answer!.Value.TryGetProperty("names", out var names) && names.ValueKind == JsonValueKind.Object)
            return new(home, file, names.EnumerateObject().Where(n => n.Value.ValueKind == JsonValueKind.String).ToDictionary(n => n.Name, n => n.Value.GetString()!));
        if (!_closed) Inform("The text was not saved.\n\n" + (ServerCall.Text(answer, "error") ?? "pdfmd gave no answer. What is at the place you chose may be there only in part; the whole text is still in this window."));
        return null;
    }

    private string? ChoosePlace(string name)
    {
        if (name.Length == 0 || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) name = "untitled.md";
        if (PickPlace is not null) return PickPlace(name);
        var ending = Path.GetExtension(name);
        var pick = new Microsoft.Win32.SaveFileDialog { FileName = name, DefaultExt = ending, AddExtension = true, OverwritePrompt = true,
            Filter = (ending.Length > 0 ? $"*{ending}|*{ending}|" : "") + "All files|*.*" };
        return pick.ShowDialog(this) == true ? pick.FileName : null;
    }

    private JsonElement? Copy(string folder, object body)
    {
        try
        {
            var info = PdfmdLocator.StartInfo(PdfmdLocator.Find(), folder, "--api", "POST", "/api/unsaved", "-");
            info.RedirectStandardInput = true;                    // a .cmd file takes no quotes on its command line
            using var process = Process.Start(info)!;
            var said = process.StandardOutput.ReadToEndAsync();
            _ = process.StandardError.ReadToEndAsync();
            var bytes = Encoding.ASCII.GetBytes(JsonSerializer.Serialize(body));      // the serializer writes other letters as \uXXXX
            process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
            process.StandardInput.Close();
            if (process.WaitForExit((int)SaveLimit.TotalMilliseconds)) return ServerCall.Parsed(said.GetAwaiter().GetResult());
            try { process.Kill(); } catch { }
        }
        catch (Exception e) when (e is IOException or InvalidOperationException or System.ComponentModel.Win32Exception) { }
        return null;
    }

    // What the page of the new place needs of the old one's tabs: it reads the texts from the disk.
    private const string OpenTabs = "(function(){var c=window.appCheckpoint();return{cur:c.cur,tabs:c.tabs.map(function(t){return[t[0],{view:t[1].view,sel:t[1].sel}]})}})()";

    /// <summary>The window goes on in the folder that the text was saved to. False: the server there did not start, and the window stays as it was.</summary>
    private async Task<bool> GoOnInAsync(Place place)
    {
        var (old, waited, seconds) = (_serve!, _folder!, Math.Max(3, _settings.ServerStartTimeoutSeconds));
        ServeSession next;
        try { next = await ServeSession.StartAsync(place.Folder, seconds, CancellationToken.None, Math.Max(1000, _settings.ServerErrorCharacters)); }
        catch (Exception e)
        {
            if (!_closed) Inform($"The text is saved:\n\n{Path.Combine(place.Folder, place.File)}\n\nThis window could not go on there. {e.Message}");
            return false;
        }
        if (_closed) { next.Dispose(); return true; }
        var tabs = await EvalAsync(OpenTabs, PageLimit);
        old.Stopped -= OnServeStopped;
        _openings++;
        (_serve, _folder, _project, _currentFile) = (next, place.Folder, new DirectoryInfo(place.Folder).Name, null);
        _unsaved = _pageSpoke = _pageReady = _pageGone = _dirty = _building = false;
        next.Stopped += OnServeStopped;
        if (next.HasExited) OnServeStopped(next.ExitCode);
        TakeBar(false, null);
        await GiveNativeScriptAsync(Web.CoreWebView2);
        if (!_closed)
        {
            Web.CoreWebView2.Navigate(next.Info.Url + (next.Info.Url.Contains('?') ? "&" : "?") + "open=" + Uri.EscapeDataString(place.File) + "&single=1");
            HideStatus();
            var until = DateTime.UtcNow.AddSeconds(seconds);
            bool Waits() => DateTime.UtcNow < until && !_pageGone && !_closed && !next.HasExited;
            while (!_pageReady && Waits()) await Task.Delay(50);
            if (_pageReady && tabs is not (null or "null")) await PageAnswerAsync("window.appMoved(" + tabs + "," + JsonSerializer.Serialize(place.Names) + ")", Waits);
        }
        await DropTextAsync(old, waited);
        old.Dispose();
        _textHeld?.Dispose();
        _textHeld = null;
        return true;
    }

    /// <summary>At the start: the other texts that were not saved when Colophon ended without asking, each in a window of its own.</summary>
    internal async Task ReopenTextsAsync(Func<MainWindow>? another = null)
    {
        foreach (var folder in WaitingTexts.Left())
        {
            var window = another?.Invoke() ?? new MainWindow(new CommandLineTarget(null, null, null));
            window.Show();
            await window.StartAsync(text: folder);
        }
    }
}
