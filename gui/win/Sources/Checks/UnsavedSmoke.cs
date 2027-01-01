using System.IO;
using System.Text.Json;
using System.Windows;

namespace ColophonWin;

/// <summary><c>--smoke-unsaved</c>: a text without a place in windows outside the screen, against the real <c>pdfmd --serve-new</c>. It is there at once, asks for its place at the first save and when it is closed, goes on
/// there with its picture, is taken away with Don't Save and comes back after a crash. Everything, pdfmd's data too, lies in a scratch folder.</summary>
internal static class UnsavedSmoke
{
    private const int Long = 40, Short = 10;

    public static async Task<int> RunAsync()
    {
        var root = Path.Combine(Path.GetTempPath(), "colophon-win-text-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(root, "colophon"));
        Environment.SetEnvironmentVariable("COLOPHON_DATA_DIR", Path.Combine(root, "colophon"));
        foreach (var name in new[] { "LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME" })
        {
            Directory.CreateDirectory(Path.Combine(root, name));
            Environment.SetEnvironmentVariable(name, Path.Combine(root, name));
        }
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
        checks.Note("not checked here: the dialogs, and how it looks");
        return checks.Finish();
    }

    private static async Task Checks(string root, Smoke.Checks checks, List<MainWindow> open)
    {
        var asked = new List<string>();
        var says = MessageBoxResult.Cancel;
        MainWindow Window(params string[] args)
        {
            var window = new MainWindow(CommandLineTarget.Parse(args)) { IsSmoke = true, ShowInTaskbar = false, ShowActivated = false,
                WindowStartupLocation = WindowStartupLocation.Manual, Left = -32000, Top = -32000 };
            window.AnswerForSmoke = text => { asked.Add(text); return says; };
            open.Add(window);
            return window;
        }
        async Task<MainWindow> New()
        {
            var window = Window();
            window.Show();
            await window.StartAsync();
            await Smoke.WaitUntil(() => window.CurrentFile == "untitled.md", Long);
            return window;
        }
        static async Task<string> Text(MainWindow w) => await Smoke.EvalString(w, "window.__app.editor.getText()") ?? "";
        static async Task<bool> Typed(MainWindow w, string words)
        {
            await w.EvalAsync("window.__app.editor.setSelection(0);window.__app.editor.replaceSelection(" + JsonSerializer.Serialize(words) + ",false);0");
            return await Smoke.WaitUntil(() => w.Dirtied, Short);
        }
        static async Task<bool> Gone(MainWindow w) => await Smoke.WaitUntil(() => w.IsGone, Long);
        static string Read(string file) { try { return File.ReadAllText(file); } catch (IOException) { return "(not there)"; } }
        var waiting = Path.Combine(root, "LOCALAPPDATA", "pdfmd", "studio", "unsaved");
        string[] Folders() => Directory.Exists(waiting) ? Directory.GetDirectories(waiting) : [];
        var home = Directory.CreateDirectory(Path.Combine(root, "My files & more")).FullName;

        var report = Path.Combine(home, "Доклад.md");
        var letter = Path.Combine(home, "letter.rtf");
        var images = Directory.CreateDirectory(Path.Combine(home, "pictures")).FullName;
        var pixel = Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==");
        File.WriteAllBytes(Path.Combine(home, "local.png"), pixel);
        File.WriteAllBytes(Path.Combine(images, "Фото 1.png"), pixel);
        File.WriteAllBytes(Path.Combine(home, "unused.png"), pixel);
        File.WriteAllBytes(Path.Combine(root, "private.png"), pixel);
        File.WriteAllText(report, "# Example\n\n![](local.png) ![](pictures/Фото%201.png) ![](missing.png) " +
            "![](../private.png) ![](%2e%2e/private.png) `![](unused.png)`");
        File.WriteAllText(letter, @"{\rtf1 Test}");
        var converter = Window("--convert", report, letter);
        converter.Show();
        await converter.StartAsync();
        var channel = "Smoke" + Guid.NewGuid().ToString("N");
        var hub = new ConvertHub();
        hub.ForwardOrListen([], channel);
        var third = Path.Combine(home, "third.md");
        File.WriteAllText(third, "# Another");
        var accepted = await Task.Run(() => new ConvertHub().ForwardOrListen([third], channel));
        hub.Ready(converter, [report, letter]);
        checks.Check("Explorer: the source folder stays out of the project", converter.IsUnsaved && converter.Folder != home, converter.Title);
        checks.Check("Explorer: a later command reaches the open window", accepted &&
            await Smoke.WaitUntilBool(converter, "document.querySelectorAll('.convertTab .cvOutside').length === 3", true, Short),
            "the same tab should have all three files");
        checks.Check("Explorer: the initial selection and arrivals during startup are selected together",
            await converter.EvalBoolAsync("document.querySelectorAll('.convertTab .cvPaper[aria-pressed=true]').length === 3") == true,
            "some files were left out of the batch");
        await converter.EvalAsync("Promise.all([window.api.outside(), window.api.programsFound()]).then(([r, p]) => { " +
            "window.pandocIsHere = ['yours', 'own', 'found'].includes(p.found.pandoc?.state); " +
            "window.attached = r.files.map(f => [f.name, f.pictures.map(p => p.name)]); });0");
        checks.Check("Explorer: only the named pictures beside and below the right document arrive",
            await Smoke.WaitUntilBool(converter, "window.attached?.length === 3", true, Long) &&
            await converter.EvalBoolAsync("window.attached.some(([n]) => n === 'Доклад.md') && window.attached.every(([name, pics]) => name === 'Доклад.md' ? " +
                "pics.join('|') === (window.pandocIsHere ? 'local.png|pictures/Фото 1.png' : '') : pics.length === 0)") == true,
            (await converter.EvalAsync("window.attached") ?? "no answer") + ", Pandoc: " + await converter.EvalAsync("window.pandocIsHere"));
        if (await converter.EvalBoolAsync("window.pandocIsHere") != true) checks.Note("no Pandoc here: that the named pictures arrive was not checked");
        var fourth = Path.Combine(home, "fourth.md");
        File.WriteAllText(fourth, "# Fourth");
        checks.Check("Explorer: a new selection joins the same tab after startup",
            await Task.Run(() => new ConvertHub().ForwardOrListen([fourth], channel)) &&
            await Smoke.WaitUntilBool(converter, "document.querySelectorAll('.convertTab .cvOutside').length === 4", true, Short),
            "the fourth file did not reach the tab");
        if (await converter.EvalBoolAsync("window.pandocIsHere") == true)
        {
            await converter.EvalAsync("document.querySelector('.cvDestination')?.click();0");
            checks.Check("Convert: Save To offers all four choices",
                await Smoke.WaitUntilBool(converter, "document.querySelectorAll('.cvDestinations button').length === 4", true, Short),
                "missing destination choices");
            await converter.EvalAsync("document.querySelector('.cvDestinations button')?.click();0");
            var taken = Path.Combine(home, "fourth.html");
            File.WriteAllText(taken, "mine");
            await converter.EvalAsync("[...document.querySelectorAll('.cvStrip .cvFormat')].find(b=>b.textContent.includes('Web page'))?.click();0");
            var saved = Path.Combine(home, "fourth-2.html");
            checks.Check("Convert: beside the original with a free name and only a folder label",
                await Smoke.WaitUntilBool(converter, "document.querySelector('.cvShow')?.textContent.includes('Show in Folder') === true", true, Long) &&
                Read(saved).Contains("Fourth") && Read(taken) == "mine" &&
                await converter.EvalBoolAsync("document.querySelector('.cvHead').textContent.includes('My files & more')") == true,
                await converter.EvalAsync("document.querySelector('.cvHead').textContent") ?? "no answer");
            if (File.Exists(saved))
            {
                File.WriteAllText(saved, "edited");
                await converter.EvalAsync("document.querySelector('.cvDesktopUndo').click();0");
                checks.Check("Convert: undo leaves an edited result alone",
                    await Smoke.WaitUntilBool(converter, "!document.querySelector('.cvDesktopUndo')", true, Short) &&
                    Read(saved) == "edited", "changed result lost");
            }
        }
        var next = Window("--convert", report);
        next.Show();
        await next.StartAsync();
        checks.Check("Explorer: Convert opens alone and needs no save before a selection arrives",
            await Smoke.WaitUntilBool(next, "!!document.querySelector('.cvEmpty') && document.body.dataset.side === 'off' && " +
                "window.__app.tabs.length === 1 && !window.appDirty()", true, Long), "the empty Convert tab was not ready");
        if (await converter.EvalBoolAsync("window.pandocIsHere") == true)
        {
            var sample = Path.Combine(home, "invitation.md");
            File.WriteAllText(sample, "# Invitation to the summer party\n\nThe garden club invites you to tea on Saturday.");
            await next.ConvertFilesAsync([sample]);
            await Smoke.WaitUntilBool(next, "!!document.querySelector('.cvOutside')", true, Short);
            await next.EvalAsync("[...document.querySelectorAll('.cvStrip .cvFormat')].find(b=>b.textContent.includes('Plain text'))?.click();0");
            checks.Check("Convert: the source and the saved text stand side by side",
                await Smoke.WaitUntilBool(next, "document.querySelectorAll('.cvPages .cvPage').length === 2 && " +
                    "document.querySelector('.cvPage button.cvName')?.textContent === 'invitation.txt'", true, Short),
                await next.EvalAsync("document.querySelector('.cvHead').textContent") ?? "no answer");
            checks.Check("Convert: preview the uploaded Markdown alongside the result",
                await Smoke.WaitUntilBool(next, "document.querySelector('.cvPair .cvPage:first-child')?.textContent.includes('Invitation to the summer party') === true",
                    true, Short), "only the file kind was shown");
            if (Environment.GetEnvironmentVariable("COLOPHON_RESULT_SHOTS") is { } shots)
            {
                foreach (var number in new[] { "16", "17" })
                {
                    if (number == "17") await next.EvalAsync("document.querySelector('.cvDestination').click();0");
                    await Task.Delay(500);
                    using var image = File.Create(Path.Combine(shots, number + ".png"));
                    await next.Browser!.CapturePreviewAsync(Microsoft.Web.WebView2.Core.CoreWebView2CapturePreviewImageFormat.Png, image);
                }
            }
            await next.EvalAsync("document.querySelector('.cvOutside button').click();0");
            await Smoke.WaitUntilBool(next, "!!document.querySelector('.cvEmpty')", true, Short);
        }
        converter.CloseForSmoke();
        await Gone(converter);
        var firstAfterClose = await Task.Run(() => new ConvertHub().ForwardOrListen([report], channel));
        var secondAfterClose = await Task.Run(() => new ConvertHub().ForwardOrListen([third], channel));
        checks.Check("Explorer: two commands after closing the first window reach the surviving Studio",
            firstAfterClose && secondAfterClose &&
            await Smoke.WaitUntilBool(next, "document.querySelectorAll('.convertTab .cvOutside').length === 2", true, Short),
            $"pipe acknowledgements: {firstAfterClose}, {secondAfterClose}");
        if (Environment.GetEnvironmentVariable("COLOPHON_SMOKE_PDF") is { } fixture)
        {
            var pdf = Path.Combine(home, "sample.pdf");
            var secondPdf = Path.Combine(home, "copy.pdf");
            File.Copy(fixture, pdf);
            File.Copy(pdf, secondPdf);
            await next.ConvertFilesAsync([pdf, secondPdf]);
            checks.Check("PDF trays: native files arrive as separate documents",
                await Smoke.WaitUntilBool(next, "document.querySelectorAll('.ptTray').length===2", true, Long),
                await next.EvalAsync("document.querySelector('.ptNote')?.textContent") ?? "no table");
            await next.EvalAsync("document.querySelector('.ptJoin')?.click();document.querySelector('.ptHead .cvSave')?.click();0");
            checks.Check("PDF trays: the result is saved beside the originals",
                await Smoke.WaitUntilBool(next, "!!document.querySelector('.ptTitle button.cvName')", true, Long) &&
                File.Exists(Path.Combine(home, "sample-2.pdf")) && File.ReadAllBytes(pdf).SequenceEqual(File.ReadAllBytes(secondPdf)),
                await next.EvalAsync("document.querySelector('.ptNote')?.textContent") ?? "no table");
        }
        next.CloseForSmoke();
        await Gone(next);

        // an empty one
        var a = await New();
        checks.Check("Colophon opens on an empty text", a.IsUnsaved && await Text(a) == "" && !a.Dirtied, a.Title + " " + await Smoke.EvalString(a, "document.body.innerText.slice(0,200)"));
        checks.Check("it goes by no file name", a.Title == "Untitled", a.Title);
        var app = (App)Application.Current;
        checks.Check("... and does not hold up signing out of Windows", !app.AskBeforeSignOut() && !a.IsGone, "it was asked to close");
        a.Close();
        checks.Check("without a word in it, it closes without a question and leaves nothing", await Gone(a) && asked.Count == 0 && Folders().Length == 0 && WaitingTexts.All().Count == 0, string.Join(" | ", asked) + string.Join(", ", Folders()));

        // Cancel, Save by the page, a picture
        var b = await New();
        checks.Check("typing makes it unsaved, although pdfmd has it", await Typed(b, "# Привет, one\n\n![](dot.png)\n") && b.Title == "Untitled *", b.Title);
        File.WriteAllBytes(Path.Combine(b.Folder!, "dot.png"), Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="));
        b.Close();
        checks.Check("closing asks, and Cancel keeps it", await Smoke.WaitUntil(() => asked.Count == 1, Short) && !b.IsGone && asked[0].Contains("Untitled"), string.Join(" | ", asked));
        await Task.Delay(300);
        checks.Check("signing out of Windows waits for the same question", app.AskBeforeSignOut() && await Smoke.WaitUntil(() => asked.Count == 2, Short) && !b.IsGone, string.Join(" | ", asked));
        await Task.Delay(300);
        string? proposed = null;
        b.PickPlace = name => { proposed = name; return null; };
        await b.EvalAsync("window.appSave();0");
        checks.Check("Save asks for a place by the text's title; giving that up keeps the text here", await Smoke.WaitUntil(() => proposed is not null, Short) && proposed == "Привет, one.md" && b.IsUnsaved, proposed ?? "not asked");
        await Task.Delay(500);
        checks.Check("... and it can be written in again", await b.EvalAsync("document.body.inert") == "false", "the page is still held");
        var file = Path.Combine(home, "Привет, one.md");
        var first = b.Folder!;
        b.PickPlace = _ => file;
        await b.EvalAsync("window.appSave();0");
        checks.Check("then it is saved there, with its picture", await Smoke.WaitUntil(() => !b.IsUnsaved && b.CurrentFile == "Привет, one.md", Long) && Read(file).StartsWith("# Привет, one", StringComparison.Ordinal) && File.Exists(Path.Combine(home, "dot.png")),
            b.Title + ", " + string.Join(" | ", b.InformedForSmoke));
        checks.Check("the same window goes on in that folder", b.Folder == home && await Text(b) == Read(file) && !b.Dirtied, b.Folder + ", " + b.Title);
        checks.Check("and the first folder is gone", await Smoke.WaitUntil(() => !Directory.Exists(first), Short) && WaitingTexts.All().Count == 0, string.Join(", ", Folders()));
        await Typed(b, "More. ");
        await b.EvalAsync("window.appSave();0");
        checks.Check("the next save writes the file and asks nothing", await Smoke.WaitUntil(() => Read(file).StartsWith("More. ", StringComparison.Ordinal), Short), Read(file));
        b.Close();
        await Gone(b);

        // Save while closing, Don't Save
        asked.Clear();
        var c = await New();
        await Typed(c, "Kept.\n");
        says = MessageBoxResult.Yes;
        var second = Path.Combine(home, "second.md");
        c.PickPlace = _ => second;
        c.Close();
        checks.Check("Save in the question asks for the place, writes the text and closes", await Gone(c) && Read(second) == "Kept.\n" && Folders().Length == 0, Read(second) + ", " + string.Join(" | ", c.InformedForSmoke));
        var d = await New();
        await Typed(d, "Not wanted.\n");
        says = MessageBoxResult.No;
        d.Close();
        checks.Check("Don't Save takes the text away", await Gone(d) && Folders().Length == 0 && WaitingTexts.All().Count == 0, string.Join(", ", Folders()));

        // a crash, and another start beside a window that has a text
        var e = await New();
        await Typed(e, "Before the crash.\n");
        await Smoke.WaitUntil(() => Read(Path.Combine(e.Folder!, "untitled.md")).StartsWith("Before", StringComparison.Ordinal), Short);
        e.CloseForSmoke();
        await Gone(e);
        checks.Check("after a crash the text is still there", Folders().Length == 1 && WaitingTexts.Left().Count == 1, string.Join(", ", Folders()));
        var f = await New();
        checks.Check("the next start opens it, still unsaved", await Text(f) == "Before the crash.\n" && f.IsUnsaved && await Smoke.WaitUntil(() => f.Dirtied, Short), f.Title);
        var g = await New();
        checks.Check("another window does not take the same one", await Text(g) == "" && g.Folder != f.Folder, g.Folder ?? "");

        // another folder in its place
        asked.Clear();
        says = MessageBoxResult.Cancel;
        await f.OpenFolderAsync(home, "second.md");
        checks.Check("another folder asks first, and Cancel stays", asked.Count == 1 && f.IsUnsaved, string.Join(" | ", asked));
        await g.OpenFolderAsync(home, "second.md");
        checks.Check("an empty text gives way without a question", asked.Count == 1 && await Smoke.WaitUntil(() => g.CurrentFile == "second.md", Long) && !g.IsUnsaved && Folders().Length == 1, g.Title + ", " + string.Join(", ", Folders()));
        g.Close();
        says = MessageBoxResult.No;
        f.Close();
        checks.Check("the windows close, and nothing is left behind", await Gone(f) && await Gone(g) && Folders().Length == 0 && WaitingTexts.All().Count == 0, string.Join(", ", Folders()));
    }
}
