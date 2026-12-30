using System.IO;
using System.Net.Http;
using System.Text.Json;

namespace ColophonWin;

public partial class MainWindow
{
    internal bool CanReceiveConversion => !_closed && !_leaving && !_pageGone && _readers == null && _serve != null;

    // Send only the chosen bytes to our server. Even a file in the open project is an outside file here.
    internal async Task ConvertFilesAsync(string[] paths)
    {
        var session = _serve;
        if (session is null) return;
        var ids = new List<string>();
        var errors = new List<string>();
        foreach (var path in paths)
        {
            if (_closed || session != _serve) return;
            try
            {
                using var limit = new CancellationTokenSource(TimeSpan.FromMinutes(2));
                using var request = ServerCall.Request(session.Info, HttpMethod.Post,
                    "/api/outside?name=" + Uri.EscapeDataString(Path.GetFileName(path)));
                request.Content = new StreamContent(File.OpenRead(path));
                using var response = await ServerCall.Client.SendAsync(request, limit.Token);
                var answer = ServerCall.Parsed(await response.Content.ReadAsStringAsync());
                if (response.IsSuccessStatusCode && ServerCall.Text(answer, "id") is { } id) ids.Add(id);
                else errors.Add(ServerCall.Text(answer, "error") ?? response.ReasonPhrase);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or HttpRequestException or OperationCanceledException)
            {
                errors.Add(Path.GetFileName(path) + ": " + ex.Message);
            }
        }
        var until = DateTime.UtcNow + PageLimit;
        while (!_pageReady && !_closed && session == _serve && DateTime.UtcNow < until) await Task.Delay(100);
        if (_closed || session != _serve) return;
        if (!_pageReady || !Origins.IsServeOrigin(Browser?.Source ?? "", session.Info.Port))
        {
            Status("Convert could not reach the page.");
            return;
        }
        if (ids.Count > 0) await EvalAsync("void window.appConvertOutside(" + JsonSerializer.Serialize(ids) + ")", PageLimit);
        if (errors.Count > 0) Status(string.Join(" / ", errors));
    }
}
