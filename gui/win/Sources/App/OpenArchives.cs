namespace ColophonWin;

/// <summary>The .mdz files that are open in a window (<c>open-archives.json</c>). pdfmd is asked at the next start what it has of those that are left; opening the file brings it back too.</summary>
public static class OpenArchives
{
    private static readonly PathList List = new(() => AppPaths.ArchivesFile, "ColophonOpenArchives");

    public static IReadOnlyList<string> All() => List.All();
    public static void Remember(string archive) => List.Remember(archive);
    public static void Forget(string archive) => List.Forget(archive);
    public static bool Same(string a, string b) => PathList.Same(a, b);
}
