using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace ColophonWin;

internal sealed class Destination
{
    public string Mode { get; set; } = "beside";
    public string? Folder { get; set; }

    internal static Destination Read(string file)
    {
        try { return JsonSerializer.Deserialize<Destination>(File.ReadAllText(file)) ?? new Destination(); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { return new(); }
    }

    internal void Remember(string file) => File.WriteAllText(file, JsonSerializer.Serialize(this));

    [DllImport("shell32.dll", PreserveSig = false)]
    private static extern void SHGetKnownFolderPath(in Guid id, uint flags, IntPtr token,
        [MarshalAs(UnmanagedType.LPWStr)] out string path);

    internal static string Downloads()
    {
        SHGetKnownFolderPath(new Guid("374DE290-123F-4565-9164-39C4925E467B"), 0, IntPtr.Zero, out var path);
        return path;
    }
}
