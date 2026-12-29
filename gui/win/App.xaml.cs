using System.Windows;

namespace ColophonWin;

public partial class App : Application
{
    protected override async void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        if (e.Args.Contains("--selftest"))
        {
            ConsoleSupport.Attach();
            Shutdown(SelfTest.Run(Console.Out));
            return;
        }

        if (e.Args.Contains("--smoke-reader"))
        {
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            try { Shutdown(await Smoke.ReaderAsync()); }
            catch (Exception ex) { Console.Error.WriteLine(ex); Shutdown(1); }
            return;
        }

        if (e.Args.Contains("--smoke-mdz"))
        {
            ConsoleSupport.Attach();
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var code = 1;
            try { code = await ArchiveSmoke.RunAsync(); }
            catch (Exception ex) { Console.Error.WriteLine("FAIL  mdz smoke threw: " + ex); }
            Shutdown(code);
            return;
        }

        if (e.Args.Contains("--smoke"))
        {
            ConsoleSupport.Attach();
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var code = 1;
            try { code = await Smoke.RunAsync(e.Args); }
            catch (Exception ex) { Console.Error.WriteLine("FAIL  smoke threw: " + ex); }
            Shutdown(code);
            return;
        }

        if (e.Args.Contains("--smoke-crash"))
        {
            ConsoleSupport.Attach();
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var code = 2;
            try { code = await Smoke.RunCrashAsync(); }
            catch (Exception ex) { Console.Error.WriteLine("FAIL  crash smoke threw: " + ex); }
            Shutdown(code);
            return;
        }

        var target = CommandLineTarget.Parse(e.Args);
        if (target.Error is not null)
        {
            MessageBox.Show(target.Error, "Colophon", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(2);
            return;
        }

        if (target.File?.EndsWith(".pdf", StringComparison.OrdinalIgnoreCase) == true && target.Folder != null)
        {
            ShutdownMode = ShutdownMode.OnLastWindowClose;
            if (ColophonWin.MainWindow.PreferTabs && ReaderHub.ForwardOrListen(System.IO.Path.Combine(target.Folder, target.File)))
            {
                Shutdown(); return;
            }
            await ColophonWin.MainWindow.OpenReaderAsync(target);
            return;
        }
        var window = new MainWindow(target);
        MainWindow = window;
        window.Show();
        await window.StartAsync();
        await window.ReopenArchivesAsync();      // after its own server: pdfmd looks into every folder for a moment, and a server that starts then would find it in use
    }
}
