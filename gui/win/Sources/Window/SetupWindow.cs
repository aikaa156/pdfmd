using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Interop;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace ColophonWin;

/// <summary>The window of the very first start: the programs that pdfmd can use. It is the page `?setup=1` (gui/web/js/setup.js) in a small window with
/// Windows' own title bar; what the page cannot do, picking a file or a folder, is done here.</summary>
internal sealed class SetupWindow : Window
{
    private readonly FirstStart _run;
    private readonly WebView2 _web = new() { Width = 560, Height = 555 };      // the design's size, without the row that Windows draws
    private readonly ThemeWatcher _theme = new();
    private bool _gone;

    internal CoreWebView2? Browser => _gone ? null : _web.CoreWebView2;

    /// <summary>How the person left: "write", "without", "folder", "pdf" or "close" (the cross, which means "without").</summary>
    internal string Answer { get; private set; } = "close";

    internal SetupWindow(FirstStart run)
    {
        _run = run;
        Title = "Colophon";
        Content = _web;
        SizeToContent = SizeToContent.WidthAndHeight;
        ResizeMode = ResizeMode.CanMinimize;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        SetResourceReference(BackgroundProperty, "WindowBrush");
        Theme.Apply(Theme.IsDark());
        SourceInitialized += (_, _) => Theme.ApplyTitleBar(this, Theme.IsDark());
        _theme.Changed += OnThemeChanged;
        Closed += (_, _) => { _gone = true; _theme.Changed -= OnThemeChanged; _theme.Dispose(); _web.Dispose(); };
    }

    private void OnThemeChanged(bool dark)
    {
        Theme.Apply(dark);
        Theme.ApplyTitleBar(this, dark);
        Paint();
    }

    private void Paint()
    {
        try { if (_web.CoreWebView2 is { } core) core.Profile.PreferredColorScheme = Theme.IsDark() ? CoreWebView2PreferredColorScheme.Dark : CoreWebView2PreferredColorScheme.Light; }
        catch (Exception e) when (e is InvalidOperationException or NotImplementedException) { }
    }

    /// <summary>Starts pdfmd and shows the page. False when this pdfmd has no such window, or nothing could start: then Colophon opens as always,
    /// which says what is wrong.</summary>
    internal async Task<bool> OpenAsync()
    {
        try
        {
            var environment = await CoreWebView2Environment.CreateAsync(null, AppPaths.WebViewDataDir);
            if (_gone) return true;
            await _web.EnsureCoreWebView2Async(environment);
            if (_gone || !await _run.StartAsync()) return _gone;
            var core = _web.CoreWebView2;
            if (_gone || core is null) return true;
            core.Settings.AreDevToolsEnabled = core.Settings.IsStatusBarEnabled = core.Settings.IsZoomControlEnabled = core.Settings.AreDefaultContextMenusEnabled = false;
            core.PermissionRequested += (_, e) => { e.State = CoreWebView2PermissionState.Deny; e.Handled = true; };
            core.NewWindowRequested += (_, e) => e.Handled = true;
            core.NavigationStarting += (_, e) => e.Cancel = !Origins.MayNavigate(e.Uri, _run.Info?.Port);
            core.NavigationCompleted += (_, _) => _web.Focus();
            core.WebMessageReceived += OnMessage;
            await core.AddScriptToExecuteOnDocumentCreatedAsync(Host);
            Paint();
            var url = _run.Info!.Url;
            core.Navigate(url + (url.Contains('?') ? "&" : "?") + "setup=1");
            return true;
        }
        catch (Exception) when (_gone) { return true; }
        catch (Exception e) when (e is InvalidOperationException or IOException or UnauthorizedAccessException or WebView2RuntimeNotFoundException or System.Runtime.InteropServices.COMException)
        {
            return false;
        }
    }

    // `pick`: this window can pick a file. `frame`: it has a title bar, so the page draws none.
    private const string Host = """
        (function () {
          window.webkit = window.webkit || {};
          window.webkit.messageHandlers = { colophon: { postMessage: function (m) { window.chrome.webview.postMessage(m); } } };
          window.__colophonHost = { pick: true, frame: true };
        })();
        """;

    private async void OnMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (!Origins.IsServeOrigin(e.Source, _run.Info?.Port)) return;
        if (ServerCall.Parsed(e.WebMessageAsJson) is not { } said) return;
        var type = ServerCall.Text(said, "type");
        if (type == "setup")
        {
            Answer = ServerCall.Text(said, "left") ?? "close";
            Close();
        }
        else if (type == "pick")
        {
            var path = ServerCall.Text(said, "kind") == "folder" ? PickFolder() : PickProgram(ServerCall.Text(said, "name") ?? "");
            if (_gone || _web.CoreWebView2 is not { } core) return;
            try { await core.ExecuteScriptAsync("window.appPicked(" + JsonSerializer.Serialize(path) + ");0"); }
            catch (Exception x) when (x is InvalidOperationException or System.Runtime.InteropServices.COMException) { }      // the window closed meanwhile
        }
    }

    private string? PickProgram(string name)
    {
        var pick = new Microsoft.Win32.OpenFileDialog { Title = name.Length > 0 ? "Show " + name : "Show the program", CheckFileExists = true, Filter = "Programs|*.exe|All files|*.*" };
        return pick.ShowDialog(this) == true ? pick.FileName : null;
    }

    private string? PickFolder()
    {
        using var pick = new System.Windows.Forms.FolderBrowserDialog { Description = "Choose the folder for the programs", ShowNewFolderButton = true };
        var owner = new System.Windows.Forms.NativeWindow();
        owner.AssignHandle(new WindowInteropHelper(this).Handle);
        try { return pick.ShowDialog(owner) == System.Windows.Forms.DialogResult.OK ? pick.SelectedPath : null; }
        finally { owner.ReleaseHandle(); }
    }
}
