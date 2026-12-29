using System.IO;
using System.Text;
using System.Text.Json;

namespace ColophonWin;

/// <summary>The .mdz files that are open in a window, kept in <c>open-archives.json</c>: what is still in it at the next start was not closed properly, and pdfmd is asked what it has of it.</summary>
public static class OpenArchives
{
    public static IReadOnlyList<string> All() => Locked(Read);

    public static void Remember(string archive) => Change(all => { if (!all.Any(a => Same(a, archive))) all.Add(archive); });

    public static void Forget(string archive) => Change(all => all.RemoveAll(a => Same(a, archive)));

    public static bool Same(string a, string b)
    {
        try { return string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase); }
        catch (Exception e) when (e is ArgumentException or NotSupportedException or IOException) { return false; }
    }

    private static List<string> Read()
    {
        try { return File.Exists(AppPaths.ArchivesFile) ? JsonSerializer.Deserialize<List<string>>(File.ReadAllText(AppPaths.ArchivesFile)) ?? new() : new(); }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException) { return new(); }
    }

    private static void Change(Action<List<string>> change) => Locked(() =>
    {
        var all = Read();
        change(all);
        var beside = AppPaths.ArchivesFile + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(beside, JsonSerializer.Serialize(all), new UTF8Encoding(false));
            if (File.Exists(AppPaths.ArchivesFile)) File.Replace(beside, AppPaths.ArchivesFile, null);
            else File.Move(beside, AppPaths.ArchivesFile);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            try { File.Delete(beside); } catch { }      // not remembered: pdfmd still has the text, and opening the file brings it back
        }
        return 0;
    });

    /// <summary>Every Colophon that runs has the same list.</summary>
    private static T Locked<T>(Func<T> work)
    {
        using var one = new Mutex(false, @"Local\ColophonOpenArchives");
        var held = false;
        try { held = one.WaitOne(TimeSpan.FromSeconds(5)); }
        catch (AbandonedMutexException) { held = true; }      // another Colophon ended while it had it
        try { return work(); }
        finally { if (held) one.ReleaseMutex(); }
    }
}
