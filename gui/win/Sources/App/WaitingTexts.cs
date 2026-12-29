using System.IO;

namespace ColophonWin;

/// <summary>The texts that nobody has saved yet, by the folder that pdfmd made for each (<c>pdfmd --serve-new</c>), kept in <c>waiting-texts.json</c>. One that is still in the list at the next start was open in a crash.</summary>
internal static class WaitingTexts
{
    private const string First = "untitled.md";       // lib/pdfmd_serve/unsaved.py
    private static readonly PathList List = new(() => AppPaths.WaitingTextsFile, "ColophonWaitingTexts");

    internal static IReadOnlyList<string> All() => List.All();
    internal static void Remember(string folder) => List.Remember(folder);
    internal static void Forget(string folder) => List.Forget(folder);

    /// <summary>Marks the text as open here until the answer is disposed; null when another window or another Colophon has it. The mark is a name in Windows, which goes with a program that crashes.</summary>
    internal static IDisposable? Hold(string folder)
    {
        var mark = new Mutex(false, @"Local\ColophonText-" + Path.GetFileName(folder.TrimEnd('\\', '/')).ToLowerInvariant(), out var mine);
        if (mine) return mark;
        mark.Dispose();
        return null;
    }

    /// <summary>What an earlier run left and nobody has open. An empty one is no text: it goes.</summary>
    internal static IReadOnlyList<string> Left()
    {
        var left = new List<string>();
        foreach (var folder in All())
        {
            using var held = Hold(folder);
            if (held is null) continue;
            if (!IsBlank(folder)) { left.Add(folder); continue; }
            Forget(folder);
            try { File.Delete(Path.Combine(folder, First)); Directory.Delete(folder); }      // not with what is in it: there is nothing
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
        return left;
    }

    /// <summary>Nothing was written or put in, or the folder is not there. One that cannot be read counts as a text.</summary>
    internal static bool IsBlank(string folder)
    {
        try
        {
            if (!Directory.Exists(folder)) return true;
            var inside = new DirectoryInfo(folder).GetFileSystemInfos();
            return inside.Length == 0 || inside.Length == 1 && inside[0] is FileInfo { Length: 0 } only && only.Name == First;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return false; }
    }
}
