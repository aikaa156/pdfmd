using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Text.Json;
using System.Windows;

namespace ColophonWin;

// An .mdz in the window (pdfmd --serve FILE.mdz; docs/design/mdz.md, "Colophon and the archive"). pdfmd unpacks it into a folder of its own and the page works there,
// asks its questions and writes the file. The window goes by the file's name and asks when it is left. Windows ends the server by force, so what is not said to
// pdfmd before that (appCloseArchive, or DELETE /api/mdz) leaves the folder behind. The open ones are remembered (OpenArchives) for the next start.
public partial class MainWindow
{
    private string? _archive;             // the file on the disk; _folder is then pdfmd's working folder and is never shown as the person's
    private DownloadMark _mark = DownloadMark.None;
    private bool _pageSpoke;              // the page of this server has said how it stands
    private DateTime? _savingSince;
    private bool _savingGivenUp;

    internal string? Archive => _archive;
    internal bool IsGone => _closed;
    internal bool IsStarting => _starting;

    /// <summary>What the window has said by itself under <c>--smoke</c>.</summary>
    internal List<string> InformedForSmoke { get; } = new();

    private void Inform(string text)
    {
        if (IsSmoke) { InformedForSmoke.Add(text); return; }
        if (_closed || !IsVisible) MessageBox.Show(text, "Colophon", MessageBoxButton.OK, MessageBoxImage.Information);
        else MessageBox.Show(this, text, "Colophon", MessageBoxButton.OK, MessageBoxImage.Information);
    }

    /// <summary>A word in the page, which goes away by itself.</summary>
    private async Task SayAsync(string text)
    {
        if (IsSmoke) InformedForSmoke.Add(text);
        if (!_closed) await EvalAsync("window.appSay&&window.appSay(" + JsonSerializer.Serialize(text) + ");0", TimeSpan.FromSeconds(Math.Max(1, _settings.PageAnswerSeconds)));
    }

    private TimeSpan SaveLimit => TimeSpan.FromSeconds(Math.Max(3, _settings.SaveTimeoutSeconds));

    private string ArchiveName => Path.GetFileName(_archive ?? "");

    internal async Task OpenArchiveAsync(string archive)
    {
        var other = Application.Current?.Windows.OfType<MainWindow>().FirstOrDefault(w => w != this && w._archive is { } open && OpenArchives.Same(open, archive));
        if (other is not null) { if (!IsSmoke) other.Activate(); return; }
        // Started from a folder that is always there: the archive's own may be gone while pdfmd still has text of it.
        await OpenFolderAsync(Path.GetTempPath(), null, archive: Path.GetFullPath(archive));
    }

    /// <summary>The server has it open.</summary>
    private void ArchiveOpened(string archive, string folder)
    {
        _archive = archive;
        _folder = folder;
        _project = Path.GetFileName(archive);
        _mark = DownloadMark.Of(archive);
        OpenArchives.Remember(archive);
        UpdateTitle();
    }

    /// <summary>A save that another program's change turned into a second copy: the window goes on with that one, which lies beside the first.</summary>
    private void FollowArchive(string? name)
    {
        if (_archive is null || string.IsNullOrEmpty(name) || name == ArchiveName || name!.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) return;
        var old = _archive;
        _archive = Path.Combine(Path.GetDirectoryName(old)!, name);
        OpenArchives.Remember(_archive);
        OpenArchives.Forget(old);
        // the mark stays: what came with the first one is still from the net
    }

    private bool ServerRuns => _serve is { HasExited: false };

    /// <summary>Whether the window may leave its archive, which is then closed or kept by pdfmd for the next start. Nothing that is unsaved goes without a question.</summary>
    private async Task<bool> SettleArchiveAsync(string what)
    {
        var ask = false;
        string? beside = null;
        while (true)
        {
            if (_closed || _archive is null) return true;
            if (!_pageSpoke || _pageGone || !ServerRuns) return await LeaveWithoutPageAsync();
            if (!ask)
            {
                var dirty = await PageDirtyAsync();
                if (_pageGone || !ServerRuns) continue;
                if (dirty is null) return await LeaveSilentArchiveAsync();
                ask = dirty == true;
            }
            var discard = false;
            if (ask)
            {
                var answer = AskSave(ArchiveName);
                if (answer == MessageBoxResult.Cancel) return false;
                if (answer == MessageBoxResult.Yes)
                {
                    var first = ArchiveName;                      // before the save: the page tells the new name while it is awaited
                    var saved = await SaveArchiveAsync();
                    if (saved is null) return true;               // Close Anyway: what has reached pdfmd waits for the next start
                    if (saved == false) return false;             // the page says why
                    if (_serve is { HasExited: false } serve) FollowArchive(ServerCall.Text(await ServerCall.TellAsync(serve.Info, HttpMethod.Get, "/api/mdz", null, SaveLimit), "file"));
                    if (ArchiveName != first) beside = $"Another program had changed “{first}”, so your text was saved beside it, as “{ArchiveName}”.";
                }
                else discard = true;
            }
            if (!MayEndBuild(what)) return false;
            if (await EndArchiveAsync(discard))
            {
                if (beside is not null) Inform(beside);      // the page said so too, but it goes with the window
                return true;
            }
            ask = true;                                           // typed after the last save, or the file is gone
        }
    }

    /// <summary>No page to ask: it is not there yet, it crashed, or pdfmd has stopped. pdfmd keeps unsaved text by itself and refuses to give it up.</summary>
    private async Task<bool> LeaveWithoutPageAsync()
    {
        if (_dirty && !_pageGone && !ServerRuns &&
            Ask($"pdfmd has stopped, so “{ArchiveName}” cannot be saved now.\n\nWhat has reached pdfmd is kept and is here again the next time. What you typed last may be lost: copy it first.\n\nClose anyway?",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return false;
        await TidyArchiveAsync();
        return true;
    }

    private async Task<bool> LeaveSilentArchiveAsync()
    {
        if (_dirty &&
            Ask($"The page does not answer. “{ArchiveName}” has changes that are not in the file.\n\nIf you close it, only what has reached pdfmd is kept: that is here again the next time.\n\nClose anyway?",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return false;
        await TidyArchiveAsync();
        return true;
    }

    /// <summary>Asks pdfmd to take the working folder away, which it refuses when there is unsaved text in it.</summary>
    private async Task TidyArchiveAsync()
    {
        if (_serve is not { HasExited: false } serve) return;
        var answer = await ServerCall.TellAsync(serve.Info, HttpMethod.Delete, "/api/mdz", new { }, SaveLimit);
        if (HasEnded(answer)) ArchiveEnded(answer);
    }

    private static bool HasEnded(JsonElement? answer) => ServerCall.Flag(answer, "closed") == true || ServerCall.Text(answer, "code") == "closed";

    private void ArchiveEnded(JsonElement? answer)
    {
        if (_archive is null) return;
        var name = ArchiveName;
        OpenArchives.Forget(_archive);
        _archive = null;
        if (ServerCall.Text(answer, "kept") is { Length: > 0 } kept)
            Inform($"The working folder of “{name}” is still there. It holds a git repository, which the file does not hold:\n\n{kept}");
    }

    /// <summary>True when the archive is written, false when something is left (the page says what), null when the person gave the waiting up. The save itself has no limit: the page may ask about links, and
    /// a big file takes its time. A second try to close asks (<see cref="OfferToStopWaiting"/>).</summary>
    private async Task<bool?> SaveArchiveAsync()
    {
        _savingGivenUp = false;
        _savingSince = DateTime.UtcNow;
        try
        {
            var left = await PageAnswerAsync(SaveEveryTab, () => !_savingGivenUp && !_pageGone && !_closed);
            if (left is null && _savingGivenUp) return null;
            return left == "false";
        }
        finally { _savingSince = null; }
    }

    /// <summary>A second Close while a save is awaited.</summary>
    private void OfferToStopWaiting()
    {
        if (_savingSince is not { } since || DateTime.UtcNow - since < SaveLimit) return;
        if (Ask($"“{ArchiveName}” is not saved yet; pdfmd is still at it.\n\nIf you close the window now, the file can stay as it was before, and only what has reached pdfmd is kept: that is here again the next time.\n\nClose anyway?",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes && _savingSince == since) _savingGivenUp = true;
    }

    /// <summary>The end of the opening. False: pdfmd or the page refused, since there is something to ask about.</summary>
    private async Task<bool> EndArchiveAsync(bool discard)
    {
        var until = DateTime.UtcNow + SaveLimit;
        var answer = ServerCall.Parsed(await PageAnswerAsync("window.appCloseArchive(" + (discard ? "true" : "false") + ")", () => DateTime.UtcNow < until && !_pageGone && !_closed));
        if (HasEnded(answer)) { ArchiveEnded(answer); return true; }
        if (!discard) return ServerCall.Text(answer, "code") is not ("changed" or "gone");      // no answer, and nothing unsaved: it stays remembered, and the next start tidies up
        // Don't Save where the page cannot say so any more: pdfmd is told directly.
        answer = _serve is { HasExited: false } serve ? await ServerCall.TellAsync(serve.Info, HttpMethod.Delete, "/api/mdz", new { discard = true }, SaveLimit) : null;
        var name = ArchiveName;
        ArchiveEnded(answer);                                                                    // not wanted: it does not come back by itself
        if (!HasEnded(answer))
            Inform($"“{name}” was closed, but pdfmd still has the text that you did not save. It could not be told to give it up. The text is here again when you open the file.");
        return true;
    }

    /// <summary>The JSON of what a call in the page gives in the end; null when <paramref name="goOn"/> ended the waiting.</summary>
    private async Task<string?> PageAnswerAsync(string call, Func<bool> goOn)
    {
        var slot = "window.__left" + (++_saveCalls).ToString(System.Globalization.CultureInfo.InvariantCulture);      // a late answer must not be the next call's
        var limit = TimeSpan.FromSeconds(Math.Max(1, _settings.PageAnswerSeconds));
        await EvalAsync(slot + " = null; new Promise(function(done){done(" + call + ")}).then(function(r){" + slot + " = JSON.stringify(r === undefined ? null : r)}, " +
                        "function(e){" + slot + " = JSON.stringify({error: String(e)})}); 0", limit);
        while (goOn())
        {
            if (await EvalAsync(slot, limit) is { } raw and not "null")
                try { return JsonSerializer.Deserialize<string>(raw); } catch (JsonException) { return null; }
            await Task.Delay(50);
        }
        return null;
    }

    // ---------- the next start -------------------------------------------------------------------------------------------------------------

    /// <summary>What a crash left of the archives that this app had open is opened again; the page says that the text is from last time. An archive that an old server still holds is asked about again
    /// a few times. Without an answer all of them wait for another start. This window takes the first one when it shows nothing yet.</summary>
    internal async Task ReopenArchivesAsync(Func<MainWindow>? another = null)
    {
        for (var tries = Math.Max(0, _settings.ReopenTries); OpenArchives.All() is { Count: > 0 } known; tries--)
        {
            var answer = await Task.Run(AskLeft);
            if (_closed || answer is not { } told || Paths(told, "left") is not { } left) return;
            var open = Paths(told, "open");
            if (open is null) return;                                                            // a pdfmd that cannot say which ones are in use
            var busy = false;
            foreach (var archive in known)
            {
                if (Application.Current.Windows.OfType<MainWindow>().Any(w => w._archive is { } here && OpenArchives.Same(here, archive))) continue;
                if (left.Any(a => OpenArchives.Same(a, archive)))
                {
                    var window = this;
                    if (_folder is not null && !IsBlankText || _starting || _closed)
                    {
                        window = another?.Invoke() ?? new MainWindow(new CommandLineTarget(null, null, null));
                        window.Show();
                        await window.StartAsync(archive: archive);
                        continue;
                    }
                    if (!window._closed && window._webReady) await window.OpenArchiveAsync(archive);
                }
                else if (open.Any(a => OpenArchives.Same(a, archive))) busy = true;
                else OpenArchives.Forget(archive);
            }
            if (!busy || tries <= 0) return;
            await Task.Delay(TimeSpan.FromSeconds(Math.Max(0, _settings.ReopenDelaySeconds)));
            if (_closed) return;
        }
    }

    private static List<string>? Paths(JsonElement answer, string name) =>
        answer.TryGetProperty(name, out var list) && list.ValueKind == JsonValueKind.Array
            ? list.EnumerateArray().Select(item => item.ValueKind == JsonValueKind.String ? item.GetString() : ServerCall.Text(item, "archive")).OfType<string>().ToList()
            : null;

    private JsonElement? AskLeft()
    {
        try
        {
            using var process = Process.Start(PdfmdLocator.StartInfo(PdfmdLocator.Find(), Path.GetTempPath(), "--api", "GET", "/api/mdz/left"))!;
            var said = process.StandardOutput.ReadToEndAsync();
            _ = process.StandardError.ReadToEndAsync();
            if (!process.WaitForExit(1000 * Math.Max(3, _settings.ServerStartTimeoutSeconds))) { try { process.Kill(); } catch { } return null; }
            return process.ExitCode == 0 ? ServerCall.Parsed(said.GetAwaiter().GetResult()) : null;
        }
        catch (Exception e) when (e is IOException or InvalidOperationException or System.ComponentModel.Win32Exception) { return null; }
    }

    // ---------- a file of the archive for another app ----------------------------------------------------------------------------------------

    /// <summary>A file of the working folder is handed over as what it is: a part of a file that may have come from the net. Not while the archive is protected; the server is asked, not the page.</summary>
    private async Task HandOverAsync(string file)
    {
        if (_serve is not { } serve) return;
        var archive = _archive;
        var held = ServerCall.Flag(await ServerCall.TellAsync(serve.Info, HttpMethod.Get, "/api/mdz", null, SaveLimit), "protected");
        if (_closed || _archive != archive) return;
        if (held is null) { await SayAsync($"pdfmd does not answer now, so {Path.GetFileName(file)} was not opened"); return; }
        if (held == true) { await SayAsync($"{ArchiveName} is open to read only: choose Enable Editing first"); return; }
        // Marked whatever becomes of it: one that is only shown in Explorer is a double click away from running.
        if (!_mark.PutOn(file)) { await SayAsync($"{Path.GetFileName(file)} was not opened: Windows could not mark it as a file from the internet"); return; }
        OpenOutside(file, OwnApp.IsDocument(file) && !OwnApp.CanHoldMacros(file));
    }

    // ---------- a copy for sharing --------------------------------------------------------------------------------------------------------------

    private bool _sharing;

    /// <summary>Stands in for the dialog under <c>--smoke</c>.</summary>
    internal Func<string, string?>? PickShared { get; set; }

    /// <summary>The page has a copy for sharing ready. Where it goes is asked here, and only the window can write there.</summary>
    private async Task SaveSharedAsync(string? proposed)
    {
        var name = Path.GetFileName((proposed ?? "").Replace('/', '\\'));
        if (_sharing || name.Length == 0 || _serve is not { } serve) return;
        _sharing = true;
        var place = name;
        try
        {
            var first = _archive is not null ? Path.GetDirectoryName(_archive) : _folder;
            string? chosen;
            if (PickShared is not null) chosen = PickShared(name);
            else
            {
                var ending = Path.GetExtension(name);
                var pick = new Microsoft.Win32.SaveFileDialog { FileName = name, DefaultExt = ending, AddExtension = true, Filter = $"*{ending}|*{ending}", InitialDirectory = first, OverwritePrompt = true };
                chosen = pick.ShowDialog(this) == true ? pick.FileName : null;
            }
            if (string.IsNullOrEmpty(chosen)) return;
            place = Path.GetFullPath(chosen);
            if (Application.Current.Windows.OfType<MainWindow>().Any(w => w._archive is { } open && OwnApp.SameFile(open, place)))
                throw new IOException("This file is open in Colophon, and the copy for sharing does not hold all of it. Choose another name.");
            await SharedCopy.FetchAsync(serve.Info, place, SaveLimit);
            await SayAsync("Saved " + Path.GetFileName(place));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or HttpRequestException or OperationCanceledException or ArgumentException or NotSupportedException)
        {
            Inform($"“{Path.GetFileName(place)}” was not saved.\n\n" + (e is OperationCanceledException ? "pdfmd gave no answer in time." : e.Message));
        }
        finally
        {
            _sharing = false;
        }
    }
}
