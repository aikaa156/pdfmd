using System.IO;
using System.Text.Json;
using System.Windows;

namespace ColophonWin;

public partial class MainWindow
{
    // The page supplies the bytes. Only a native choice can name a destination.
    internal Func<string?>? PickSaveAs { get; set; }

    private string? ChoosePdfDestination()
    {
        var pick = new Microsoft.Win32.SaveFileDialog {
            Filter = "PDF documents|*.pdf", DefaultExt = ".pdf", AddExtension = true,
            InitialDirectory = _folder, FileName = Path.GetFileNameWithoutExtension(_target.File) + "-copy.pdf",
            OverwritePrompt = true
        };
        return pick.ShowDialog(this) == true ? pick.FileName : null;
    }

    private async Task SaveReaderAsAsync()
    {
        if (_leaving || _closed || _readers == null || _folder == null || _target.File == null) return;
        _leaving = true;
        string? temporary = null;
        var switched = false;
        try
        {
            var choice = PickSaveAs != null ? PickSaveAs() : ChoosePdfDestination();
            if (string.IsNullOrEmpty(choice)) return;
            var path = Path.GetFullPath(choice);
            if (!Path.GetExtension(path).Equals(".pdf", StringComparison.OrdinalIgnoreCase) ||
                Application.Current.Windows.OfType<MainWindow>().Any(w => w._readers != null &&
                    w._target.Folder != null && w._target.File != null &&
                    string.Equals(Path.Combine(w._target.Folder, w._target.File), path, StringComparison.OrdinalIgnoreCase)))
            {
                Status("Choose a different PDF that is not already open.");
                return;
            }
            var existing = File.Exists(path);
            var directory = Path.GetDirectoryName(path)!;
            var timeout = TimeSpan.FromSeconds(Math.Max(15, _settings.SaveTimeoutSeconds));
            var deadline = DateTime.UtcNow + timeout;
            if (await EvalAsync("window.readerPrepare()", timeout) != "true") throw new IOException("The page is busy.");
            var staging = Path.Combine(directory, ".colophon-" + Guid.NewGuid().ToString("N") + ".tmp");
            using (var file = new FileStream(staging, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, true))
            {
                temporary = staging;
                while (true)
                {
                    var reply = await EvalAsync("window.readerRead()", timeout);
                    if (reply == "null" && DateTime.UtcNow < deadline) { await Task.Delay(35); continue; }
                    if (reply == null || reply == "null" || reply == "false")
                        throw new IOException("The reader could not prepare this document.");
                    var chunk = JsonSerializer.Deserialize<string>(reply);
                    if (string.IsNullOrEmpty(chunk)) break;
                    var bytes = Convert.FromBase64String(chunk);
                    await file.WriteAsync(bytes, 0, bytes.Length);
                }
                if (file.Length == 0) throw new IOException("The PDF was empty.");
                file.Flush(true);
            }
            if (existing) File.Replace(staging, path, null);
            else File.Move(staging, path);
            temporary = null;
            var previousTarget = _target;
            _target = CommandLineTarget.Parse(new[] { path });
            FlushPageSettings();
            try
            {
                await OpenFolderAsync(directory, Path.GetFileName(path), afterSaveAs: true);
                switched = true;
            }
            catch
            {
                _target = previousTarget;
                throw;
            }
        }
        catch (Exception error)
        {
            Status("Save As: " + error.Message);
        }
        finally
        {
            if (temporary != null) { try { File.Delete(temporary); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
            if (!switched && !_closed) await EvalAsync("window.readerResume?.();0");
            _leaving = false;
        }
    }
}
