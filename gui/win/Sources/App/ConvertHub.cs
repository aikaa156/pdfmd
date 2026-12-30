using System.Text.Json;
using System.Windows;

namespace ColophonWin;

// Explorer can run one command per document. Collect arrivals while WebView2 starts and during an upload.
internal sealed class ConvertHub
{
    private readonly List<string> _pending = new();
    private MainWindow? _window;
    private bool _sending;

    internal bool ForwardOrListen(string[] files, string channel = "Convert") =>
        ReaderHub.ForwardOrListen(channel, files.Length == 0 ? null : JsonSerializer.Serialize(files), Receive);

    internal void Ready(MainWindow window, string[] initial)
    {
        _pending.InsertRange(0, initial);
        _window = window;
        _ = SendAsync();
    }

    // The pipe belongs to the process. A recovered text or archive can outlive the first Studio.
    private bool HasWindow()
    {
        if (_window == null) return false;
        if (!_window.IsGone) return true;
        var next = Application.Current.Windows.OfType<MainWindow>().FirstOrDefault(w => w.CanReceiveConversion);
        if (next == null) return false;
        _window = next;
        return true;
    }

    private bool Receive(string message)
    {
        if (_window != null && !HasWindow()) return false;
        string[]? files;
        try { files = JsonSerializer.Deserialize<string[]>(message); }
        catch (JsonException) { return false; }
        if (files == null || files.Any(file => string.IsNullOrWhiteSpace(file) || !System.IO.Path.IsPathRooted(file))) return false;
        var target = CommandLineTarget.Parse(new[] { "--convert" }.Concat(files).ToArray());
        if (target.Error != null) return false;
        _pending.AddRange(target.Conversion);
        _ = SendAsync();
        return true;
    }

    private async Task SendAsync()
    {
        if (_window == null || _sending) return;
        _sending = true;
        try
        {
            while (_pending.Count > 0)
            {
                await Task.Delay(250);
                if (!HasWindow()) break;
                var paths = _pending.Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
                _pending.Clear();
                if (!_window.IsSmoke)
                {
                    if (_window.WindowState == WindowState.Minimized) _window.WindowState = WindowState.Normal;
                    _window.Activate();
                }
                await _window.ConvertFilesAsync(paths);
            }
        }
        finally { _sending = false; }
    }
}
