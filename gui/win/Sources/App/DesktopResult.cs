using System.IO;
using System.Security.Cryptography;

namespace ColophonWin;

// A receipt stays in the window. Only its random key and the two leaf names reach the page.
internal sealed class DesktopResult
{
    internal string FileName { get; }
    internal bool Fallback { get; }
    private readonly DateTime _created, _written;
    private readonly byte[] _digest;

    private DesktopResult(string path, byte[] data, bool fallback)
    {
        FileName = path;
        Fallback = fallback;
        _created = File.GetCreationTimeUtc(path);
        _written = File.GetLastWriteTimeUtc(path);
        using var sha = SHA256.Create();
        _digest = sha.ComputeHash(data);
    }

    internal bool Unchanged()
    {
        var info = new FileInfo(FileName);
        if (!info.Exists || (info.Attributes & FileAttributes.ReparsePoint) != 0 ||
            info.CreationTimeUtc != _created || info.LastWriteTimeUtc != _written) return false;
        using var file = info.OpenRead();
        using var sha = SHA256.Create();
        return sha.ComputeHash(file).SequenceEqual(_digest);
    }

    internal static DesktopResult Save(string folder, Func<string> downloads, string name, byte[] data)
    {
        if (string.IsNullOrWhiteSpace(name) || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
            name.TrimEnd(' ', '.') != name) throw new ArgumentException("Expected a file name.");
        try { return Write(folder, false); }
        catch (Exception ex) when (ex is UnauthorizedAccessException or IOException)
        {
            return Write(downloads(), true);
        }

        DesktopResult Write(string directory, bool fallback)
        {
            var stem = Path.GetFileNameWithoutExtension(name);
            var extension = Path.GetExtension(name);
            for (var i = 1; ; i++)
            {
                var path = Path.Combine(directory, i == 1 ? name : $"{stem}-{i}{extension}");
                FileStream file;
                try { file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None); }
                catch (Exception ex) when ((ex is IOException or UnauthorizedAccessException) &&
                    (File.Exists(path) || Directory.Exists(path))) { continue; }
                try { using (file) file.Write(data, 0, data.Length); }
                catch (IOException) { File.Delete(path); throw; }
                return new DesktopResult(path, data, fallback);
            }
        }
    }
}
