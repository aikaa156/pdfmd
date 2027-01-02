using System.IO;
using System.IO.Compression;
using System.Text;
using System.Text.Json;
using System.Windows;

namespace ColophonWin;

/// <summary><c>--smoke-mdz</c>: an .mdz in windows outside the screen, against the real <c>pdfmd --serve FILE.mdz</c>. Somebody else's file opens to read only, is edited, saved and closed; Cancel, Don't Save,
/// a crash and a save that never ends; a file that is no archive. Everything, pdfmd's data too, lies in a scratch folder.</summary>
internal static class ArchiveSmoke
{
    private const int Long = 40, Short = 10;

    public static async Task<int> RunAsync()
    {
        var root = Path.Combine(Path.GetTempPath(), "colophon-win-mdz-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(root, "colophon"));
        Environment.SetEnvironmentVariable("COLOPHON_DATA_DIR", Path.Combine(root, "colophon"));
        foreach (var name in new[] { "LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME" })
        {
            Directory.CreateDirectory(Path.Combine(root, name));
            Environment.SetEnvironmentVariable(name, Path.Combine(root, name));
        }
        File.WriteAllText(AppPaths.SettingsFile, "{\"SaveTimeoutSeconds\":3,\"PageAnswerSeconds\":3}");
        using var log = Smoke.OpenLog();
        var checks = new Smoke.Checks(log ?? Console.Out, Console.Out);
        var open = new List<MainWindow>();
        try { await Checks(root, checks, open); }
        catch (Exception ex) { checks.Fail("the run", ex.ToString()); }
        finally
        {
            foreach (var window in open) if (!window.IsGone) window.CloseForSmoke();
            await Task.Delay(1000);
            try { Directory.Delete(root, true); } catch { }
        }
        checks.Note("not checked here: the dialogs, dropping a file, a double click in Explorer, and how it looks");
        return checks.Finish();
    }

    private static async Task Checks(string root, Smoke.Checks checks, List<MainWindow> open)
    {
        MainWindow Window(params string[] words)
        {
            var window = new MainWindow(CommandLineTarget.Parse(words)) { IsSmoke = true, ShowInTaskbar = false, ShowActivated = false,
                WindowStartupLocation = WindowStartupLocation.Manual, Left = -32000, Top = -32000 };
            open.Add(window);
            return window;
        }
        async Task<MainWindow> Opened(string archive)
        {
            var window = Window(archive);
            window.Show();
            await window.StartAsync();
            await Smoke.WaitUntil(() => window.CurrentFile == "report.md", Long);
            return window;
        }
        static string Quoted(string text) => JsonSerializer.Serialize(text);
        static async Task<string> Text(MainWindow w) => await Smoke.EvalString(w, "window.__app.editor.getText()") ?? "";
        static async Task<string> Bar(MainWindow w) => await Smoke.EvalString(w, "(function(){var b=document.querySelector('#mdzBar');return b.hidden?'':b.textContent})()") ?? "";
        static async Task<bool> Editing(MainWindow w)
        {
            await w.EvalAsync("[].slice.call(document.querySelectorAll('#mdzBar button')).filter(function(b){return b.textContent==='Enable Editing'}).forEach(function(b){b.click()});0");
            return await Smoke.WaitUntilBool(w, "document.querySelector('#mdzBar').textContent.indexOf('Enable Editing')<0||document.querySelector('#mdzBar').hidden", true, Short);
        }
        static async Task<bool> Typed(MainWindow w, string words)
        {
            await w.EvalAsync("window.__app.editor.setSelection(0);window.__app.editor.replaceSelection(" + Quoted(words) + ",false);0");
            return await Smoke.WaitUntil(() => w.Dirtied, Short);
        }
        static bool Has(string? folder, string words)
        {
            try { return folder is not null && File.ReadAllText(Path.Combine(folder, "report.md")).Contains(words); } catch (IOException) { return false; }
        }
        static async Task<bool> Gone(MainWindow w) => await Smoke.WaitUntil(() => w.IsGone, Long);
        var working = Path.Combine(root, "LOCALAPPDATA", "pdfmd", "studio", "mdz");
        string[] Folders() => Directory.Exists(working) ? Directory.GetDirectories(working).Select(d => Path.GetFileName(d)!).Where(n => !n.StartsWith(".", StringComparison.Ordinal)).ToArray() : [];

        var place = Path.Combine(root, "My files & more");
        Directory.CreateDirectory(place);
        var file = Path.Combine(place, "Отчёт.mdz");
        Pack(file, ("report.md", "# Hi\n\ntext\n"), ("old.docx", "PK"), ("macros.doc", "PK"));
        File.WriteAllText(Path.Combine(root, "zone.txt"), "[ZoneTransfer]\r\nZoneId=3\r\n");
        Cmd("type \"" + Path.Combine(root, "zone.txt") + "\" > \"" + file + ":Zone.Identifier\"");

        // opening
        var a = await Opened(file);
        checks.Check("an .mdz opens on its document", await Text(a) == "# Hi\n\ntext\n", await Text(a) + " " + string.Join(" ", a.InformedForSmoke));
        checks.Check("the window goes by the file's name", a.Title == "Отчёт.mdz" && a.Archive == file, a.Title + ", " + a.Archive);
        checks.Check("it is remembered while it is open", OpenArchives.All().SequenceEqual(new[] { file }), string.Join(", ", OpenArchives.All()));
        checks.Check("somebody else's file is open to read only", (await Bar(a)).Contains("Enable Editing") && !a.Dirtied, await Bar(a));
        await a.EvalAsync("window.NATIVE.post({type:'openFile',path:'old.docx'});0");
        checks.Check("no other program gets a file of it meanwhile", await Smoke.WaitUntil(() => a.InformedForSmoke.Any(t => t.Contains("Enable Editing")), Short) && a.OutsideFiles.Count == 0, string.Join(", ", a.OutsideFiles));

        var selection = Path.Combine(place, "other.md");
        File.WriteAllText(selection, "# Outside");
        var studio = Window("--convert", selection);
        studio.Show();
        await studio.StartAsync();
        var hub = new ConvertHub(Window);
        var channel = "Smoke" + Guid.NewGuid().ToString("N");
        hub.ForwardOrListen([], channel);
        hub.Ready(a, []);
        async Task<bool> Send() => await Task.Run(() => new ConvertHub().ForwardOrListen([selection], channel));
        const string arrived = "document.querySelectorAll('.convertTab .cvOutside').length === 1";
        checks.Check("Explorer: an editable Studio takes files instead of a protected archive",
            await Send() && await Smoke.WaitUntilBool(studio, arrived, true, Short) && (await Bar(a)).Contains("Enable Editing"),
            "the outside file did not reach the other Studio");
        studio.CloseForSmoke();
        await Gone(studio);

        var before = Application.Current.Windows.OfType<MainWindow>().ToArray();
        MainWindow? Fresh() => Application.Current.Windows.OfType<MainWindow>().FirstOrDefault(w => !before.Contains(w));
        var accepted = await Send();
        var opened = accepted && await Smoke.WaitUntil(() => Fresh() is { IsUnsaved: true, Archive: null }, Long);
        var delivered = opened && Fresh() is { IsUnsaved: true } fresh && await Smoke.WaitUntilBool(fresh, arrived, true, Long);
        checks.Check("Explorer: a protected archive alone gets a separate untitled Studio",
            delivered && (await Bar(a)).Contains("Enable Editing"),
            $"pipe accepted: {accepted}, untitled opened: {opened}, file delivered: {delivered}");
        if (Fresh() is { } extra) { extra.CloseForSmoke(); await Gone(extra); }

        // editing, Cancel, Save
        checks.Check("Enable Editing works", await Editing(a), await Bar(a));
        await a.EvalAsync("window.NATIVE.post({type:'openFile',path:'old.docx'});0");
        checks.Check("then its Word file opens in Word", await Smoke.WaitUntil(() => a.OutsideFiles.Contains("old.docx opens"), Short), string.Join(", ", a.OutsideFiles));
        await a.EvalAsync("window.NATIVE.post({type:'openFile',path:'macros.doc'});0");
        checks.Check("one that can hold macros is only shown, and both carry the mark of the download",
            await Smoke.WaitUntil(() => a.OutsideFiles.Contains("macros.doc in its folder"), Short) && new[] { "old.docx", "macros.doc" }.All(n => Mark(Path.Combine(a.Folder!, n)).Contains("ZoneId=3")), string.Join(", ", a.OutsideFiles));
        checks.Check("typing makes the window unsaved, and the file stays as it was", await Typed(a, "Mine. ") && Inside(file) == "# Hi\n\ntext\n" && a.Title == "Отчёт.mdz *", a.Title + ", " + Inside(file));
        var asked = new List<string>();
        var says = MessageBoxResult.Cancel;
        MessageBoxResult Answer(string text) { asked.Add(text); return says; }
        a.AnswerForSmoke = Answer;
        a.Close();
        checks.Check("closing asks by the file's name, and Cancel keeps the window", await Smoke.WaitUntil(() => asked.Count == 1, Short) && asked[0].Contains("Отчёт.mdz") && !a.IsGone, string.Join(" | ", asked));
        await Task.Delay(300);
        says = MessageBoxResult.Yes;
        a.Close();
        checks.Check("Save writes the file and closes", await Gone(a) && Inside(file).StartsWith("Mine. ", StringComparison.Ordinal), Inside(file));
        checks.Check("nothing is left of it", OpenArchives.All().Count == 0 && await Smoke.WaitUntil(() => Folders().Length == 0, Short), string.Join(", ", Folders()));

        // without a change, and Don't Save
        asked.Clear();
        var b = await Opened(file);
        b.AnswerForSmoke = Answer;
        checks.Check("a file that was saved here opens for editing", !(await Bar(b)).Contains("Enable Editing"), await Bar(b));
        checks.Check("Explorer: an archive that allows editing takes the file itself",
            await Send() && await Smoke.WaitUntilBool(b, arrived, true, Short), "editable archive skipped");
        b.Close();
        checks.Check("without a change it closes without a question", await Gone(b) && asked.Count == 0 && Folders().Length == 0 && OpenArchives.All().Count == 0, asked.Count + " questions, " + string.Join(", ", Folders()));
        var c = await Opened(file);
        c.AnswerForSmoke = Answer;
        await Typed(c, "Not wanted. ");
        says = MessageBoxResult.No;
        c.Close();
        checks.Check("Don't Save closes, leaves the file as it was and nothing else", await Gone(c) && !Inside(file).Contains("Not wanted") && Folders().Length == 0 && OpenArchives.All().Count == 0,
            Inside(file) + ", " + string.Join(", ", Folders()));

        // a crash: the server ends by force with text that is in no file
        var d = await Opened(file);
        await Typed(d, "Before the crash. ");
        var kept = await Smoke.WaitUntil(() => Has(d.Folder, "Before the crash. "), Short);
        d.CloseForSmoke();
        await Gone(d);
        checks.Check("after a crash the text is still with pdfmd, and the file is remembered", kept && Folders().Length == 1 && OpenArchives.All().Count == 1 && !Inside(file).Contains("Before the crash"), string.Join(", ", Folders()));
        var e = Window();
        e.Show();
        await e.StartAsync();
        await e.ReopenArchivesAsync(() => Window());
        checks.Check("the next start opens it again with that text", await Smoke.WaitUntil(() => e.CurrentFile == "report.md", Long) && (await Text(e)).StartsWith("Before the crash. ", StringComparison.Ordinal), e.Title);

        // a save that never ends
        asked.Clear();
        e.AnswerForSmoke = Answer;
        await e.EvalAsync("window.appSaveAll=function(){return new Promise(function(){})};0");
        says = MessageBoxResult.Yes;
        e.Close();
        await Smoke.WaitUntil(() => asked.Count == 1, Short);
        e.Close();
        checks.Check("a second Close comes too early for a question", asked.Count == 1 && !e.IsGone, string.Join(" | ", asked));
        await Task.Delay(3500);
        e.Close();
        checks.Check("after a while it offers to close anyway, and does", await Gone(e) && asked.Count == 2 && asked[1].Contains("not saved yet") && OpenArchives.All().Count == 1, string.Join(" | ", asked));
        var f = Window();
        f.Show();
        await f.StartAsync();
        await f.ReopenArchivesAsync(() => Window());
        checks.Check("the text is here again after that too", await Smoke.WaitUntil(() => f.CurrentFile == "report.md", Long) && (await Text(f)).StartsWith("Before the crash. ", StringComparison.Ordinal), f.Title);

        // leaving it for another file, in the same window
        asked.Clear();
        f.AnswerForSmoke = Answer;
        var second = Path.Combine(place, "second.mdz");
        Pack(second, ("report.md", "# Second\n"));
        says = MessageBoxResult.Cancel;
        await f.OpenFileAsync(second);
        checks.Check("another file asks first, and Cancel stays", asked.Count == 1 && f.Archive == file, f.Archive + ", " + asked.Count + " questions");
        says = MessageBoxResult.Yes;
        await f.OpenFileAsync(second);
        await Smoke.WaitUntil(() => f.CurrentFile == "report.md" && f.Title == "second.mdz", Long);
        checks.Check("Save writes the first and opens the second", Inside(file).StartsWith("Before the crash. ", StringComparison.Ordinal) && f.Archive == second && await Text(f) == "# Second\n" && OpenArchives.All().SequenceEqual(new[] { second }),
            f.Title + ", " + string.Join(", ", OpenArchives.All()));

        // another program changes the file meanwhile
        asked.Clear();
        await Editing(f);
        await Typed(f, "Mine too. ");
        Pack(second, ("report.md", "# Theirs\n"));
        await f.OpenFileAsync(file);
        await Smoke.WaitUntil(() => f.Archive == file && f.CurrentFile == "report.md", Long);
        var copies = Directory.GetFiles(place, "second*.mdz").Where(p => p != second).ToArray();
        checks.Check("a save beside another program's file says where the text is, although the page goes",
            Inside(second) == "# Theirs\n" && copies.Length == 1 && Inside(copies[0]).StartsWith("Mine too. ", StringComparison.Ordinal) && f.InformedForSmoke.Any(t => t.Contains(Path.GetFileName(copies[0]))),
            string.Join(", ", copies.Select(p => Path.GetFileName(p) + ": " + Inside(p))) + " | the first: " + Inside(second) + " | said: " + string.Join(" | ", f.InformedForSmoke) + " | " + asked.Count +
            " questions | open: " + f.Title + ", " + f.Archive + " | the page: " + await Bar(f) + ", unsaved: " + await f.EvalAsync("window.appDirty()"));

        // another folder is chosen while an .mdz with text from a crash is still starting
        await Typed(f, "Left behind. ");
        await Smoke.WaitUntil(() => Has(f.Folder, "Left behind. "), Short);
        f.CloseForSmoke();
        await Gone(f);
        var plain = Path.Combine(root, "plain");
        Directory.CreateDirectory(plain);
        File.WriteAllText(Path.Combine(plain, "other.md"), "# Other\n");
        var g = Window();
        g.AnswerForSmoke = Answer;
        g.Show();
        await g.StartAsync();
        var slow = g.OpenArchiveAsync(file);
        await Smoke.WaitUntil(() => g.IsStarting, Short);          // before that the window still asks whether it may leave, and takes no second wish
        var early = g.IsStarting && g.Archive is null;
        await g.OpenFolderAsync(plain, "other.md");
        await slow;
        await Smoke.WaitUntil(() => g.CurrentFile == "other.md", Long);
        await Task.Delay(1000);
        checks.Check("the folder that was chosen last is the one that is open", early && g.Archive is null && g.Folder == plain && g.Title.StartsWith("other.md", StringComparison.Ordinal), g.Title + ", " + g.Archive + (early ? "" : ", the first was open too soon"));
        g.Close();
        checks.Check("the .mdz that it overtook stays remembered", await Gone(g) && OpenArchives.All().SequenceEqual(new[] { file }), string.Join(", ", OpenArchives.All()));

        // the folder of the archive is not there any more
        var moved = place + " (away)";
        Directory.Move(place, moved);
        f = Window();
        f.AnswerForSmoke = Answer;
        f.Show();
        await f.StartAsync();
        await f.ReopenArchivesAsync(() => Window());
        checks.Check("text of an archive whose folder is gone is still offered", await Smoke.WaitUntil(() => f.CurrentFile == "report.md", Long) && (await Text(f)).StartsWith("Left behind. ", StringComparison.Ordinal) && f.Archive == file, f.Title + " " + await Smoke.EvalString(f, "document.body.innerText.slice(0,200)"));
        Directory.Move(moved, place);
        says = MessageBoxResult.No;
        await f.OpenFileAsync(second);
        await Smoke.WaitUntil(() => f.Archive == second && f.CurrentFile == "report.md", Long);
        says = MessageBoxResult.Yes;

        // a copy for sharing that the server does not have, and a file that is no archive
        var shared = Path.Combine(place, "for you.mdz");
        string? proposed = null;
        f.PickShared = name => { proposed = name; return shared; };
        await f.EvalAsync("window.NATIVE.post({type:'shared',name:'../second (shared).mdz'});0");
        checks.Check("a copy for sharing is asked for by its name; one that is not there is said, and leaves no file",
            await Smoke.WaitUntil(() => f.InformedForSmoke.Any(t => t.Contains("was not saved")), Short) && proposed == "second (shared).mdz" && !File.Exists(shared) && Directory.GetFiles(place, ".colophon-*").Length == 0, proposed ?? "not asked");
        var broken = Path.Combine(place, "broken.mdz");
        File.WriteAllText(broken, "this is no archive");
        await f.OpenFileAsync(broken);
        checks.Check("a file that is no archive is refused with pdfmd's own words, and not remembered",
            await Smoke.WaitUntilBool(f, "document.body.innerText.indexOf('ERR_ZIP_INVALID')>=0", true, Short) && f.Archive is null && OpenArchives.All().Count == 0, await Smoke.EvalString(f, "document.body.innerText.slice(0,300)") ?? "");
        f.Close();
        checks.Check("the window closes, and nothing is left behind", await Gone(f) && await Smoke.WaitUntil(() => Folders().Length == 0, Short), string.Join(", ", Folders()));
    }

    private static void Pack(string file, params (string Name, string Text)[] entries)
    {
        using var stream = new FileStream(file, FileMode.Create);
        using var zip = new ZipArchive(stream, ZipArchiveMode.Create);
        foreach (var (name, text) in entries)
        {
            using var to = zip.CreateEntry(name).Open();
            var bytes = new UTF8Encoding(false).GetBytes(text);
            to.Write(bytes, 0, bytes.Length);
        }
    }

    private static string Cmd(string line)
    {
        using var run = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("cmd.exe", "/d /s /c \"" + line + "\"")
            { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true })!;
        _ = run.StandardError.ReadToEndAsync();
        var said = run.StandardOutput.ReadToEnd();
        run.WaitForExit(20000);
        return said;
    }

    /// <summary>The mark of a download that a file carries, as Windows' own tools see it.</summary>
    internal static string Mark(string file) => Cmd("more < \"" + file + ":Zone.Identifier\"");

    private static string Inside(string file)
    {
        using var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        using var zip = new ZipArchive(stream, ZipArchiveMode.Read);
        using var text = new StreamReader(zip.GetEntry("report.md")!.Open(), Encoding.UTF8);
        return text.ReadToEnd();
    }
}
