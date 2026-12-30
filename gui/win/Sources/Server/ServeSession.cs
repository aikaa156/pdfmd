using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace ColophonWin;

/// <summary><paramref name="Archive"/> and <paramref name="Root"/>, its working folder, are named for an .mdz, <paramref name="Folder"/> for a text without a place.</summary>
public sealed record ServeInfo(string Url, int Port, string Token, string? Archive = null, string? Root = null, string? Folder = null);

/// <summary>pdfmd said why it does not open the .mdz, or it is one that cannot.</summary>
public sealed class ArchiveRefusedException(string message) : Exception(message);

/// <summary>One <c>pdfmd --serve FOLDER</c> child: its address once it prints one, what it wrote to stderr, and when it stopped.</summary>
public sealed class ServeSession : IDisposable
{
    // Scope kill-on-close to one server, so switching folders can never kill its successor.
    private readonly ChildJob _job = new();
    private readonly StringBuilder _error = new();
    private readonly object _gate = new();
    private readonly TaskCompletionSource<ServeInfo> _started = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private int _exitHandled;
    private volatile bool _reading;
    private int _errorLimit = 20000;
    private bool _disposed;

    public Process Process { get; }
    public ServeInfo Info { get; private set; } = new("", 0, "");
    public string Folder { get; }
    public string CommandLine { get; }

    /// <summary>Set when the server could not be put in its own job: it then outlives a crash of the shell.</summary>
    public string? JobWarning { get; private set; }

    /// <summary>Raised once when the server stops by itself after it was running (not when the window stops it).</summary>
    public event Action<int>? Stopped;

    private ServeSession(Process process, string folder, string commandLine)
    {
        Process = process;
        Folder = folder;
        CommandLine = commandLine;
    }

    /// <summary>Everything the server wrote to stderr so far (the first characters, up to the limit the settings give).</summary>
    public string ErrorText
    {
        get { lock (_gate) return _error.ToString(); }
    }

    /// <summary>True once the server process has ended, whether or not <see cref="Stopped"/> was raised yet.</summary>
    public bool HasExited
    {
        get { try { return Process.HasExited; } catch { return true; } }
    }

    public int ExitCode
    {
        get { try { return Process.ExitCode; } catch { return -1; } }
    }

    /// <param name="beforeReading">For the checks: called between the start and the first reading of the output.</param>
    /// <param name="text">A text without a place: its folder, or "" for a new one. pdfmd is started elsewhere, since Windows removes no folder that a program works in.</param>
    public static async Task<ServeSession> StartAsync(string folder, int timeoutSeconds, CancellationToken cancellation,
                                                      int errorCharacters = 20000, string? readerFile = null, string? archive = null, string? text = null,
                                                      Action<Process>? beforeReading = null)
    {
        var command = PdfmdLocator.Find();
        var arguments = text == "" ? new[] { "--serve-new" } : new[] { "--serve", text ?? archive ?? folder };
        var start = PdfmdLocator.StartInfo(command, folder, arguments);
        if (readerFile != null) start.Environment["PDFMD_READER_FILE"] = readerFile;
        else start.Environment.Remove("PDFMD_READER_FILE");
        using var parent = Process.GetCurrentProcess();
        start.Environment["PDFMD_SERVE_PARENT"] = parent.Id.ToString(System.Globalization.CultureInfo.InvariantCulture);
        var process = new Process { StartInfo = start, EnableRaisingEvents = true };
        var session = new ServeSession(process, folder, PdfmdLocator.Display(command, folder, arguments)) { _errorLimit = errorCharacters };

        // Every handler is in place before the process starts, so no output line and no exit can be missed.
        process.OutputDataReceived += (_, e) => session.OnOutput(e.Data);
        process.ErrorDataReceived += (_, e) => session.OnError(e.Data);
        // Waiting for the end also waits for the last lines, but only once they are being read: an earlier end is seen below.
        process.Exited += (_, _) => { if (session._reading) session.OnExited(); };

        try
        {
            if (!process.Start()) throw new InvalidOperationException("pdfmd did not start.");
        }
        catch (Exception ex)
        {
            session._job.Dispose();
            process.Dispose();
            throw new InvalidOperationException("pdfmd could not be started: " + ex.Message, ex);
        }

        session.JobWarning = session._job.Assign(process) ? null : session._job.Warning;
        beforeReading?.Invoke(process);
        process.BeginOutputReadLine();
        process.BeginErrorReadLine();
        session._reading = true;
        if (process.HasExited) _ = Task.Run(session.OnExited);   // it ended before its output was read; not on the window's thread, for it waits

        try
        {
            session.Info = await session._started.Task.WaitAsync(TimeSpan.FromSeconds(timeoutSeconds), cancellation);
            if (archive is not null && session.Info.Archive is null)
                throw new ArchiveRefusedException("The pdfmd in use is too old for .mdz files: 3.36.20 or newer is needed. Update pdfmd, or name a newer one in COLOPHON_PDFMD.");
            return session;
        }
        catch (Exception ex)
        {
            session.Dispose();
            await Task.Delay(100, CancellationToken.None);
            var detail = Detail(session.ErrorText);
            throw ex switch
            {
                TimeoutException => new InvalidOperationException(
                    $"pdfmd --serve did not print a URL within {timeoutSeconds} s" + detail, ex),
                OperationCanceledException => new InvalidOperationException("Starting pdfmd --serve was cancelled.", ex),
                ServeStoppedException when archive is not null && session.ErrorText.Trim() is { Length: > 0 } why => new ArchiveRefusedException(why),
                ServeStoppedException stopped => new InvalidOperationException(
                    $"pdfmd --serve stopped before it printed a URL (exit status {stopped.ExitCode})" + detail, ex),
                _ => ex
            };
        }
    }

    private void OnOutput(string? data)
    {
        if (data is null) return;
        var line = data.Trim();
        if (!line.StartsWith("{", StringComparison.Ordinal)) return;
        try
        {
            using var document = JsonDocument.Parse(line);
            var root = document.RootElement;
            var url = root.GetProperty("url").GetString();
            var port = root.GetProperty("port").GetInt32();
            var token = root.GetProperty("token").GetString();
            if (!string.IsNullOrEmpty(url) && !string.IsNullOrEmpty(token))
                _started.TrySetResult(new ServeInfo(url!, port, token!, Named(root, "archive"), Named(root, "root"), Named(root, "folder")));
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException or ArgumentException or NotSupportedException)
        {
        }
    }

    private static string? Named(JsonElement from, string name)
    {
        if (!from.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.String) return null;
        var path = value.GetString()!;
        if (path.StartsWith("~/", StringComparison.Ordinal) || path.StartsWith("~\\", StringComparison.Ordinal))      // pdfmd shows a place below the home folder so
            path = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), path.Substring(2));
        return System.IO.Path.GetFullPath(path);
    }

    private void OnError(string? data)
    {
        if (data is null) return;
        lock (_gate)
        {
            if (_error.Length < _errorLimit) _error.AppendLine(data);
        }
    }

    private void OnExited()
    {
        if (Interlocked.Exchange(ref _exitHandled, 1) == 1) return;
        try { Process.WaitForExit(); } catch { }   // lets the redirected output and error lines that are still coming arrive first
        var code = ExitCode;
        // A line the server printed just before it ended may still be on its way; the start task is settled first so a
        // started server that then stops is reported as stopped, and one that never started as a failed start.
        if (!_started.Task.IsCompleted) { _started.TrySetException(new ServeStoppedException(code)); return; }
        if (!_disposed) Stopped?.Invoke(code);
    }

    private sealed class ServeStoppedException : Exception
    {
        public ServeStoppedException(int exitCode) : base("pdfmd --serve stopped") => ExitCode = exitCode;
        public int ExitCode { get; }
    }

    private static string Detail(string error) =>
        string.IsNullOrWhiteSpace(error) ? "." : ":\n" + error.Trim();

    /// <summary>The last non-empty line the server wrote to stderr, or an empty string.</summary>
    public string LastErrorLine()
    {
        var lines = ErrorText.Split('\n').Select(l => l.Trim()).Where(l => l.Length > 0).ToArray();
        return lines.Length == 0 ? "" : lines[lines.Length - 1];
    }

    private void Kill(Process process)
    {
        try
        {
            _job.Dispose();  // Windows terminates the assigned tree, including any running build.
            if (!process.HasExited) process.Kill();  // launcher fallback if assignment failed
            process.WaitForExit(3000);
        }
        catch
        {
        }
    }

    public void Dispose()
    {
        if (_disposed && HasExited) return;
        _disposed = true;
        Kill(Process);
        Process.Dispose();
    }
}
