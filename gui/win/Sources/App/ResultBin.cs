using System.IO;
using System.Runtime.InteropServices;

namespace ColophonWin;

// As in pdfmd_serve/windows_bin.py, ask the Shell to recycle, never to delete.
// Called on the window's STA thread. Each acquired interface has one release.
internal static class ResultBin
{
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SHCreateItemFromParsingName(string path, IntPtr context, in Guid iid, out IntPtr item);
    [DllImport("shell32.dll")]
    private static extern int SHGetKnownFolderItem(in Guid id, uint flags, IntPtr token, in Guid iid, out IntPtr item);
    private delegate int Bind(IntPtr parent, IntPtr context, in Guid handler, in Guid iid, out IntPtr source);
    private delegate int Recycle(IntPtr source, IntPtr item, IntPtr bin, uint flags, out IntPtr moved);

    private static T Method<T>(IntPtr obj, int slot) where T : Delegate =>
        Marshal.GetDelegateForFunctionPointer<T>(Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj), slot * IntPtr.Size));

    internal static bool Move(string path)
    {
        if (new DriveInfo(Path.GetPathRoot(path)).DriveType != DriveType.Fixed) return false;
        var itemId = new Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe");
        var binId = new Guid("b7534046-3ecb-4c18-be4e-64cd4cb7d6ac");
        var handler = new Guid("d5e346a1-f753-4932-b403-4574800e2498");
        var transfer = new Guid("00adb003-bde9-45c6-8e29-d09f9353e108");
        IntPtr folder = default, item = default, bin = default, source = default, moved = default;
        try
        {
            return SHCreateItemFromParsingName(Path.GetDirectoryName(path)!, default, itemId, out folder) >= 0 &&
                SHCreateItemFromParsingName(path, default, itemId, out item) >= 0 &&
                SHGetKnownFolderItem(binId, 0, default, itemId, out bin) >= 0 &&
                Method<Bind>(folder, 3)(folder, default, handler, transfer, out source) >= 0 &&
                Method<Recycle>(source, 8)(source, item, bin, 0, out moved) >= 0 &&
                moved != IntPtr.Zero && !File.Exists(path);
        }
        finally
        {
            foreach (var ptr in new[] { moved, source, bin, item, folder })
                if (ptr != IntPtr.Zero) Marshal.Release(ptr);
        }
    }
}
