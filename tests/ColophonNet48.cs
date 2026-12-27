// This runs under the inbox CLR. The test program doubles as its own child and as a silent server.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using ColophonWin;

class Probe
{
    static string Me { get { return typeof(Probe).Assembly.Location; } }

    static int Main(string[] args)
    {
        try { return Run(args); }
        catch (Exception e) { Console.Error.WriteLine(e.Message); return 1; }
    }

    static int Run(string[] args)
    {
        if (args.Length == 0) return 2;
        if (args[0] == "echo")
        {
            for (int i = 1; i < args.Length; i++)
                Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(args[i])));
            return 0;
        }
        if (args[0] == "sleep") { Thread.Sleep(15000); return 0; }
        if (args[0] == "--serve")
        {
            using (var worker = Process.Start(new ProcessStartInfo(Me, "sleep") {
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true }))
            {
                File.WriteAllText("ready.tmp", worker.Id.ToString());
                File.Move("ready.tmp", "ready");
                worker.WaitForExit();
            }
            return 0;
        }
        if (args[0] == "arguments")
        {
            string[] words = { "Қазақша & русский текст.md", "", "a\"b", "back\\\"slash", "C:\\two words\\", "--dash", "%PATH%" };
            var command = new PdfmdCommand(Me, new[] { "echo" }, "test", null, null);
            using (var child = Process.Start(PdfmdLocator.StartInfo(command, Directory.GetCurrentDirectory(), words)))
            {
                foreach (var word in words)
                {
                    var line = child.StandardOutput.ReadLine();
                    if (line == null || Encoding.UTF8.GetString(Convert.FromBase64String(line)) != word)
                        throw new Exception("Argument changed: " + word);
                }
                if (!child.WaitForExit(5000) || child.ExitCode != 0 || child.StandardOutput.ReadLine() != null)
                    throw new Exception("Unexpected extra argument or process failure");
            }
            return 0;
        }
        Environment.SetEnvironmentVariable("COLOPHON_PDFMD", Me);
        using (var cancel = new CancellationTokenSource())
        {
            var session = ServeSession.StartAsync(Directory.GetCurrentDirectory(), 10, cancel.Token, 20000);
            if (!SpinWait.SpinUntil(() => File.Exists("ready"), 5000))
                throw new Exception("Server worker never started: " + session.Exception);
            using (var worker = Process.GetProcessById(int.Parse(File.ReadAllText("ready"))))
            {
                // The token callback can itself block while closing the process pipes.
                var stop = System.Threading.Tasks.Task.Run(() => cancel.Cancel());
                if (!SpinWait.SpinUntil(() => session.IsCompleted, 6000))
                {
                    if (!worker.HasExited) worker.Kill();
                    throw new Exception("Cancellation waited for the worker to exit on its own");
                }
                stop.GetAwaiter().GetResult();
                try { session.GetAwaiter().GetResult(); throw new Exception("Cancellation ignored"); }
                catch (InvalidOperationException failure)
                {
                    if (!(failure.InnerException is OperationCanceledException)) throw;
                }
                if (!worker.WaitForExit(3000))
                {
                    worker.Kill();
                    worker.WaitForExit(3000);
                    throw new Exception("Orphaned worker before closing the window");
                }
            }
        }
        return 0;
    }
}
