using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace ColophonWin;

/// <summary>Windows' mark that a file came from the net (its stream <c>Zone.Identifier</c>), so that Word opens what an .mdz brought along as protected.</summary>
public sealed class DownloadMark
{
    private const string Stream = ":Zone.Identifier";
    private readonly byte[]? _data;

    private DownloadMark(byte[]? data) => _data = data;

    public static readonly DownloadMark None = new(null);

    /// <summary>What a file gets when nobody can say where its archive came from: the mark of the internet.</summary>
    private static readonly DownloadMark Internet = new(System.Text.Encoding.ASCII.GetBytes("[ZoneTransfer]\r\nZoneId=3\r\n"));

    /// <summary>What <paramref name="file"/> carries. A disk without streams (FAT) can hold no mark. One that cannot be read, or whose file is gone, counts as from the internet.</summary>
    public static DownloadMark Of(string file)
    {
        if (!File.Exists(file)) return Internet;
        using var handle = Open(file, 0x80000000, 7, 3);                                          // read; others may do anything; it must be there
        if (handle.IsInvalid) return Marshal.GetLastWin32Error() is 2 or 123 ? None : Internet;   // no such stream; no such name on this disk
        try
        {
            using var stream = new FileStream(handle, FileAccess.Read);
            using var all = new MemoryStream();
            stream.CopyTo(all);
            return new(all.ToArray());
        }
        catch (IOException) { return Internet; }
    }

    /// <summary>Puts the mark on another file; false when that cannot be done.</summary>
    public bool PutOn(string file)
    {
        if (_data is null) return true;
        using var handle = Open(file, 0x40000000, 0, 2);                                          // write; for itself; made anew
        if (handle.IsInvalid) return false;
        try
        {
            using var stream = new FileStream(handle, FileAccess.Write);
            stream.Write(_data, 0, _data.Length);
            return true;
        }
        catch (IOException) { return false; }
    }

    private static SafeFileHandle Open(string file, uint access, uint share, uint creation) => CreateFile(file + Stream, access, share, 0, creation, 0, 0);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, EntryPoint = "CreateFileW", SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string name, uint access, uint share, nint security, uint creation, uint flags, nint template);
}
