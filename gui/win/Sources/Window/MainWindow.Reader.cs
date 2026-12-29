using System.IO;
using System.Text.Json;
using System.Windows;
using Microsoft.Web.WebView2.Core;

namespace ColophonWin;

// One live WebView and server per document. A tab switch changes which window is
// visible. Detaching can therefore keep unsaved ink, selection and undo history.
public partial class MainWindow
{
    private WindowState? _beforeFullscreen;
    internal void ReaderFullscreen(bool enter)
    {
        if (enter && _beforeFullscreen == null)
        {
            _beforeFullscreen = WindowState;
            TitleBar.Visibility = Visibility.Collapsed;
            WindowState = WindowState.Maximized;
        }
        else if (!enter && _beforeFullscreen is WindowState previous)
        {
            _beforeFullscreen = null;
            WindowState = previous;
            TitleBar.Visibility = Visibility.Visible;
        }
        ShapePage();
    }

    private List<MainWindow>? _readers;
    private static MainWindow? _frontReader;
    private static string Preference => Path.Combine(AppPaths.DataDir, "reader-windows.txt");
    internal static bool PreferTabs => !File.Exists(Preference);

    internal void JoinReader(MainWindow? other)
    {
        _readers = other?._readers ?? new List<MainWindow>();
        _readers.Add(this);
        OpenButton.Visibility = Visibility.Collapsed;
        Activated += (_, _) => { if (_readers != null) _frontReader = this; };
        if (other != null) other.SwitchReader(this);
        else { _frontReader = this; Show(); }
    }

    internal static async Task OpenReaderAsync(CommandLineTarget target, MainWindow? group = null, bool forceTab = false)
    {
        var other = forceTab || PreferTabs ? group ?? _frontReader : null;
        if (other?._closed == true || other?._leaving == true || other?._readers == null) other = null;
        var next = new MainWindow(target);
        if (other?.IsSmoke == true) { next.IsSmoke = true; next.ShowInTaskbar = false; next.ShowActivated = false; }
        next.JoinReader(other);
        await next.StartAsync();
    }

    private void SwitchReader(MainWindow next)
    {
        if (_readers == null || !_readers.Contains(next) || _leaving) return;
        if (this != next)
        {
            var bounds = WindowState == WindowState.Normal ? new Rect(Left, Top, ActualWidth, ActualHeight) : RestoreBounds;
            if (!bounds.IsEmpty && bounds.Width > 0 && bounds.Height > 0)
            {
                next.WindowStartupLocation = WindowStartupLocation.Manual;
                next.Left = bounds.X; next.Top = bounds.Y; next.Width = bounds.Width; next.Height = bounds.Height;
            }
            next.WindowState = WindowState == WindowState.Maximized ? WindowState.Maximized : WindowState.Normal;
            next.Show();
            Hide();
            SetReaderVisible(false);
        }
        _frontReader = next;
        if (!IsSmoke) next.Activate();
        next.ReportReaders();
    }

    private void SetReaderVisible(bool visible)
    {
        if (!_webReady || _closed) return;
        // Keep scripts available for pending saves, messages and close confirmation.
        try
        {
            var level = visible ? CoreWebView2MemoryUsageTargetLevel.Normal : CoreWebView2MemoryUsageTargetLevel.Low;
            if (Web.CoreWebView2.MemoryUsageTargetLevel != level) Web.CoreWebView2.MemoryUsageTargetLevel = level;
        }
        catch (NotImplementedException) { } // Older WebView2 runtimes lack this hint.
        _ = EvalAsync(visible ? "window.readerVisible?.(true);0" : "window.readerVisible?.(false);0");
    }

    private void ReportReaders()
    {
        if (_readers == null || !_webReady || _closed) return;
        SetReaderVisible(IsVisible);
        var state = new {
            tabs = _readers.Select(w => new { name = w._target.File, dirty = w._dirty }),
            active = _readers.IndexOf(this), preferTabs = PreferTabs
        };
        _ = EvalAsync("window.readerTabs && window.readerTabs(" + JsonSerializer.Serialize(state) + ");0");
    }

    private void LeaveReaders(bool detach)
    {
        if (_readers == null) return;
        var group = _readers;
        int index = group.IndexOf(this);
        group.Remove(this);
        _readers = null;
        if (_frontReader == this)
            _frontReader = Application.Current.Windows.OfType<MainWindow>().FirstOrDefault(w => w != this && w.IsVisible && w._readers != null);
        if (group.Count != 0)
        {
            var next = group.FirstOrDefault(w => w.IsVisible) ?? group[Math.Min(index, group.Count - 1)];
            if (!next.IsVisible) next.Show();
            _frontReader = next;
            next.ReportReaders();
        }
        if (detach)
        {
            _readers = new List<MainWindow> { this };
            if (WindowState == WindowState.Normal) { Left += 28; Top += 28; }
            _frontReader = this;
            if (!IsSmoke) Activate();
            ReportReaders();
        }
    }

    private async Task PickReader(bool forceTab)
    {
        var pick = new Microsoft.Win32.OpenFileDialog { Filter = "PDF documents|*.pdf", CheckFileExists = true };
        if (pick.ShowDialog(this) != true || !Path.GetExtension(pick.FileName).Equals(".pdf", StringComparison.OrdinalIgnoreCase)) return;
        if (!IsSmoke) Application.Current.ShutdownMode = ShutdownMode.OnLastWindowClose;
        if (_readers == null && PreferTabs && ReaderHub.ForwardOrListen(pick.FileName)) return;
        await OpenReaderAsync(CommandLineTarget.Parse(new[] { pick.FileName }), _readers == null ? null : this, forceTab);
        if (_target.Folder == null && _folder == null) { _closingApproved = true; Close(); }
    }

    private async Task ReaderCommand(string? command, JsonElement data)
    {
        if (_readers == null || _leaving || !IsVisible) return;
        if (command == "openFolder" || command == "add")
        {
            await PickReader(command == "add");
        }
        else if (command == "reveal" && _target.Folder != null && _target.File != null)
            OpenOutside(Path.Combine(_target.Folder, _target.File), false);
        else if (command == "saveAs") await SaveReaderAsAsync();
        else if (command == "switch" && data.TryGetProperty("index", out var i) && i.ValueKind == JsonValueKind.Number &&
                 i.TryGetInt32(out var index) && index >= 0 && index < _readers.Count) SwitchReader(_readers[index]);
        else if (command == "closeTab" && data.TryGetProperty("index", out var id) &&
                 id.ValueKind == JsonValueKind.Number && id.TryGetInt32(out var tab) && tab >= 0 && tab < _readers.Count)
        {
            var target = _readers[tab];
            if (target != this) SwitchReader(target);
            target.Close();
        }
        else if (command == "detach" && _readers.Count > 1) LeaveReaders(true);
        else if (command == "closeWindow") Close();
        else if (command == "preference")
        {
            try
            {
                if (data.TryGetProperty("tabs", out var tabs) && tabs.ValueKind == JsonValueKind.True) File.Delete(Preference);
                else File.WriteAllText(Preference, "Separate windows");
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Status("Could not save reader preferences."); }
            ReportReaders();
        }
    }
}
