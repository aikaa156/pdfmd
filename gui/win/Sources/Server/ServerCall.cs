using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace ColophonWin;

/// <summary>The window's own questions to its server, beside the page's.</summary>
internal static class ServerCall
{
    // Only ever our own server on 127.0.0.1, so no proxy of the system's may stand between.
    internal static readonly HttpClient Client = new(new HttpClientHandler { UseProxy = false }) { Timeout = Timeout.InfiniteTimeSpan };

    internal static HttpRequestMessage Request(ServeInfo server, HttpMethod method, string path)
    {
        var request = new HttpRequestMessage(method, FormattableString.Invariant($"http://127.0.0.1:{server.Port}{path}"));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", server.Token);
        return request;
    }

    /// <summary>The answer's JSON, a refusal's too; null when none came within <paramref name="limit"/>.</summary>
    internal static async Task<JsonElement?> TellAsync(ServeInfo server, HttpMethod method, string path, object? body, TimeSpan limit)
    {
        try
        {
            using var late = new CancellationTokenSource(limit);
            using var request = Request(server, method, path);
            if (body is not null) request.Content = new StringContent(JsonSerializer.Serialize(body), Encoding.UTF8, "application/json");
            using var answer = await Client.SendAsync(request, late.Token);
            return Parsed(await answer.Content.ReadAsStringAsync());
        }
        catch (Exception e) when (e is HttpRequestException or OperationCanceledException or System.IO.IOException) { return null; }
    }

    internal static JsonElement? Parsed(string? text)
    {
        if (string.IsNullOrWhiteSpace(text)) return null;
        try
        {
            using var document = JsonDocument.Parse(text!);
            return document.RootElement.ValueKind == JsonValueKind.Object ? document.RootElement.Clone() : null;
        }
        catch (JsonException) { return null; }
    }

    internal static string? Text(JsonElement? from, string name) =>
        from is { } o && o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    internal static bool? Flag(JsonElement? from, string name) =>
        from is { } o && o.TryGetProperty(name, out var v) ? v.ValueKind switch { JsonValueKind.True => true, JsonValueKind.False => false, _ => null } : null;
}
