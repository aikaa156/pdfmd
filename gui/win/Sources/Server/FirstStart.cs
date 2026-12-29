using System.IO;
using System.Net.Http;
using System.Text.Json;

namespace ColophonWin;

/// <summary>The server behind the window of the first start. It outlives that window as long as a program is being fetched: the downloads go on while a person
/// writes. It ends with Colophon; pdfmd keeps the part that has arrived, and the window comes again at the next start.</summary>
internal sealed class FirstStart : IDisposable
{
    private static readonly string[] Running = { "waiting", "fetching", "unpacking", "starting" };
    private readonly AppSettings _settings;
    private readonly Dictionary<string, string> _names = new();
    private ServeSession? _serve;
    private string? _sentence;       // the page's own words, "Installing {{program}}, {{done}} of {{mb}} MB"
    private bool _disposed;

    internal FirstStart(AppSettings settings) => _settings = settings;

    internal ServeInfo? Info => _serve?.Info;

    /// <summary>Whether the first start is still to come. A person who opens a file is not kept from it, so only a start without one counts.</summary>
    internal static bool IsDue(CommandLineTarget target) => target.Folder is null && target.Archive is null && !File.Exists(AppPaths.FirstStartFile);

    internal static void Done()
    {
        try { File.WriteAllText(AppPaths.FirstStartFile, "Colophon has shown its first window. Without this file it shows it again.\r\n"); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }

    /// <summary>False when this pdfmd is an older one that knows nothing of programs.</summary>
    internal async Task<bool> StartAsync()
    {
        var folder = Directory.CreateDirectory(Path.Combine(AppPaths.DataDir, "first-start")).FullName;      // a server has a folder; this one stays empty
        var started = await ServeSession.StartAsync(folder, Math.Max(3, _settings.ServerStartTimeoutSeconds), CancellationToken.None, Math.Max(1000, _settings.ServerErrorCharacters));
        if (_disposed) { started.Dispose(); return false; }
        _serve = started;
        var list = await AskAsync("/api/programs");
        if (list is not { } o || !o.TryGetProperty("programs", out var programs) || programs.ValueKind != JsonValueKind.Array) return false;
        foreach (var program in programs.EnumerateArray())
            if (ServerCall.Text(program, "id") is { } id) _names[id] = ServerCall.Text(program, "name") ?? id;
        if (await AskAsync("/words/en.json") is { } words && words.TryGetProperty("first", out var first)) _sentence = ServerCall.Text(first, "status");
        return true;
    }

    private async Task<JsonElement?> AskAsync(string path) =>
        _serve is { HasExited: false } serve ? await ServerCall.TellAsync(serve.Info, HttpMethod.Get, path, null, TimeSpan.FromSeconds(Math.Max(1, _settings.PageAnswerSeconds))) : null;

    /// <summary>After the window: says how far the downloads are until none is left. Ended is ended, whether all of them arrived or not; the programs that are
    /// missing are offered elsewhere, so the window does not come again.</summary>
    internal async Task WatchAsync(Action<string?> say)
    {
        try
        {
            var silent = 0;
            while (!_disposed && _serve is { HasExited: false })
            {
                var answer = await AskAsync("/api/programs/queue");
                if (answer is null && ++silent < 3) continue;      // each try has waited for its answer already
                if (answer is null) return;
                silent = 0;
                if (!IsRunning(answer.Value)) { Done(); return; }
                say(Line(answer.Value, _names, _sentence));
                await Task.Delay(Math.Max(200, _settings.DownloadLookMilliseconds));
            }
        }
        finally
        {
            say(null);
            Dispose();
        }
    }

    private static IEnumerable<JsonElement> Queue(JsonElement answer) =>
        answer.TryGetProperty("queue", out var queue) && queue.ValueKind == JsonValueKind.Array ? queue.EnumerateArray() : Enumerable.Empty<JsonElement>();

    internal static bool IsRunning(JsonElement answer) => Queue(answer).Any(q => Running.Contains(ServerCall.Text(q, "state")));

    /// <summary>The program that is being fetched, in the page's sentence; null when nothing can be said about it.</summary>
    internal static string? Line(JsonElement answer, IReadOnlyDictionary<string, string> names, string? sentence)
    {
        if (sentence is null) return null;
        foreach (var q in Queue(answer))
        {
            if (ServerCall.Text(q, "state") is not ("fetching" or "unpacking" or "starting") || ServerCall.Text(q, "id") is not { } id) continue;
            double Number(string name) => q.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() / 1e6 : 0;
            string Whole(double mb) => mb.ToString("0", System.Globalization.CultureInfo.InvariantCulture);
            if (Number("total") <= 0) return null;
            return sentence.Replace("{{program}}", names.TryGetValue(id, out var name) ? name : id)
                .Replace("{{done}}", Whole(Math.Floor(Number("done")))).Replace("{{mb}}", Whole(Math.Max(1, Math.Round(Number("total")))));
        }
        return null;
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _serve?.Dispose();
        _serve = null;
    }
}
