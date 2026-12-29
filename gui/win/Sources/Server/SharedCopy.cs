using System.IO;
using System.Net.Http;

namespace ColophonWin;

/// <summary>Fetches the copy for sharing that the server has ready (<c>GET /api/share</c>). It is written beside its place first and then moved there, so that a full disk or a lost
/// server leaves the old file as it was. A file that is replaced keeps its permissions.</summary>
internal static class SharedCopy
{
    /// <param name="limit">How long the server may take to answer; the copy itself has no limit.</param>
    internal static async Task FetchAsync(ServeInfo server, string place, TimeSpan limit)
    {
        using var late = new CancellationTokenSource(limit);
        using var request = ServerCall.Request(server, HttpMethod.Get, "/api/share");
        using var answer = await ServerCall.Client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, late.Token);
        if (!answer.IsSuccessStatusCode)
            throw new IOException(ServerCall.Text(ServerCall.Parsed(await answer.Content.ReadAsStringAsync()), "error") ?? $"pdfmd gave no copy ({(int)answer.StatusCode}).");
        var beside = Path.Combine(Path.GetDirectoryName(place)!, ".colophon-" + Guid.NewGuid().ToString("N") + ".tmp");
        var made = false;
        var replaces = File.Exists(place);
        try
        {
            using (var file = new FileStream(beside, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, true))
            {
                made = true;
                await answer.Content.CopyToAsync(file);
                if (answer.Content.Headers.ContentLength is { } whole && whole != file.Length) throw new IOException("The copy did not arrive whole.");
                file.Flush(true);
            }
            PutInPlace(beside, place);
            made = false;
        }
        finally { if (made && (!replaces || File.Exists(place))) { try { File.Delete(beside); } catch { } } }      // never the only one that is left
    }

    /// <summary>Moves a finished file to its place in one step. Windows can fail halfway through a replacement, with the old file gone and the new one still under its other name.</summary>
    internal static void PutInPlace(string beside, string place)
    {
        if (!File.Exists(place)) { File.Move(beside, place); return; }
        try { File.Replace(beside, place, null); }
        catch (IOException) when (!File.Exists(place) && File.Exists(beside)) { File.Move(beside, place); }
    }
}
