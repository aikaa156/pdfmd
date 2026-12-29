using System.IO;
using System.Text;
using System.Text.Json;

namespace ColophonWin;

/// <summary>Files or folders that are open in a window, kept in a JSON file of the data folder: what is still in it at the next start was not closed properly. Every Colophon that runs has the same list.</summary>
internal sealed class PathList(Func<string> file, string mutex)
{
    internal IReadOnlyList<string> All() => Locked(() => Read() ?? new());

    internal void Remember(string path) => Change(all => { if (!all.Any(a => Same(a, path))) all.Add(path); });

    internal void Forget(string path) => Change(all => all.RemoveAll(a => Same(a, path)));

    internal static bool Same(string a, string b)
    {
        try { return string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase); }
        catch (Exception e) when (e is ArgumentException or NotSupportedException or IOException) { return false; }
    }

    /// <summary>Null when the file is there but cannot be read now (a virus scanner has it): then nothing may be written over it.</summary>
    private List<string>? Read()
    {
        try { return File.Exists(file()) ? JsonSerializer.Deserialize<List<string>>(File.ReadAllText(file())) ?? new() : new(); }
        catch (JsonException) { return new(); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return null; }
    }

    private void Change(Action<List<string>> change) => Locked(() =>
    {
        if (Read() is not { } all) return 0;
        change(all);
        var beside = file() + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(beside, JsonSerializer.Serialize(all), new UTF8Encoding(false));
            SharedCopy.PutInPlace(beside, file());
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            if (File.Exists(file())) { try { File.Delete(beside); } catch { } }      // not remembered: pdfmd still has the text
        }
        return 0;
    });

    private T Locked<T>(Func<T> work)
    {
        using var one = new Mutex(false, @"Local\" + mutex);
        var held = false;
        try { held = one.WaitOne(TimeSpan.FromSeconds(5)); }
        catch (AbandonedMutexException) { held = true; }      // another Colophon ended while it had it
        try { return work(); }
        finally { if (held) one.ReleaseMutex(); }
    }
}
