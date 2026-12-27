using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;

namespace ColophonWin;

// The top row. The studio page draws it, tabs and all, and lies over the window's own bar; only the corner with the three buttons and a thin
// strip that resizes are cut out of the page, so these stay Windows' business. Without such a page the window has a plain bar with its title.
public partial class MainWindow
{
    private const double PageBar = 36, OwnBar = 32, LeastBar = 28, Strip = 4;      // the page's row (its --bar) at 100 %, ours, the lowest that the buttons fit in, the strip

    private bool _pageHasBar;
    private PageLook? _look;

    private double ButtonsWidth => MinimiseButton.Width + MaximiseButton.Width + CloseButton.Width;

    private double Zoom => _webReady && Web.ZoomFactor > 0 ? Web.ZoomFactor : 1;

    /// <summary>The room of the window's buttons as the page's appFrame takes it. The page counts in its own pixels, which its zoom changes; the buttons keep their size.</summary>
    internal static string RoomAt(double zoom, double buttons) => FormattableString.Invariant(
        $"{{\"right\":{Math.Ceiling(buttons / zoom)},\"height\":{Math.Max(PageBar, Math.Ceiling(LeastBar / zoom))}}}");

    private string Room() => RoomAt(Zoom, ButtonsWidth);

    /// <summary>The page says whether its top row is the title bar, and its colours; the window takes the bar back when there is no such page.</summary>
    private void TakeBar(bool byPage, PageLook? look)
    {
        if (look != _look)
        {
            _look = look;
            Theme.Apply(TitleBar, look);
            Theme.ApplyTitleBar(this, look?.Dark ?? Theme.IsDark());
        }
        if (byPage == _pageHasBar) return;
        _pageHasBar = byPage;
        ShowBar();
    }

    private void ShowBar()
    {
        TitleText.Visibility = _pageHasBar ? Visibility.Collapsed : Visibility.Visible;
        TitleBar.Height = _pageHasBar ? Math.Max((_readers == null ? PageBar : 40) * Zoom, LeastBar) : OwnBar;
        Grid.SetRow(Web, _pageHasBar ? 0 : 1);
        Grid.SetRowSpan(Web, _pageHasBar ? 2 : 1);
        ShapePage();
        if (_pageHasBar) _ = EvalAsync("window.appFrame&&window.appFrame(" + Room() + ");0");
    }

    /// <summary>Gives the page's window its shape. Whatever fills the whole window (a film in full screen) is not cut.</summary>
    private void ShapePage()
    {
        if (!_webReady || Web.Handle == IntPtr.Zero) return;
        var scale = VisualTreeHelper.GetDpi(this).DpiScaleX;
        int Pixels(double length) => (int)Math.Round(length * scale);
        var cut = _pageHasBar && !Web.CoreWebView2.ContainsFullScreenElement;
        WindowFrame.Cut(Web.Handle, Pixels(Web.ActualWidth), WindowState == WindowState.Maximized ? 0 : Pixels(Strip), cut ? Pixels(ButtonsWidth) : 0, Pixels(TitleBar.Height));
    }

    private void PressBar(bool twice)
    {
        if (!_pageHasBar) return;
        if (twice) WindowFrame.Toggle(this);
        else WindowFrame.Drag(this);
    }

    private void ShowWindowMenu()
    {
        if (!_pageHasBar) return;
        ClosePageMenus();
        Dispatcher.BeginInvoke(() => WindowFrame.ShowMenu(this));      // the menu is a loop of its own too
    }

    /// <summary>A press in the window's part of the bar closes the page's menus: the page itself hears only of presses in the page.</summary>
    private void ClosePageMenus() => _ = EvalAsync("window.appCloseMenus&&window.appCloseMenus();0");

    internal bool PageHasBar => _pageHasBar;
    internal string BarForSmoke => TitleBar.Background + "";

    /// <summary>For <c>--smoke</c>: how far the inside begins under the window's top edge, what Windows is told at the edge, the bar, the three buttons and the page, and at the left edge.</summary>
    internal string FrameForSmoke()
    {
        var handle = new WindowInteropHelper(this).Handle;
        WindowFrame.GetWindowRect(handle, out var window);
        nint Ask(Point at) => WindowFrame.SendMessage(handle, 0x0084, 0, (nint)(((int)at.Y & 0xFFFF) << 16 | (int)at.X & 0xFFFF));
        Point Middle(FrameworkElement e) => e.PointToScreen(new Point(e.ActualWidth / 2, e.ActualHeight / 2));
        var top = TitleBar.PointToScreen(new Point(0, 0)).Y - window.Top;
        var bar = Middle(TitleBar);
        var parts = new[] { bar with { Y = window.Top + 2 }, bar, Middle(MinimiseButton), Middle(MaximiseButton), Middle(CloseButton), Middle(Web) };
        return "top " + top + "; " + string.Join(" ", parts.Select(p => ((WindowFrame.Part)Ask(p)).ToString())) +
            "; left " + Ask(new Point(window.Left + 2, bar.Y + 200));
    }

    /// <summary>For <c>--smoke</c>: which of these the page's window covers: the top edge, the row, the three buttons, and the place under them.</summary>
    internal string CoverForSmoke()
    {
        bool Page(Point screen)
        {
            var at = Web.PointFromScreen(screen);
            var scale = VisualTreeHelper.GetDpi(this).DpiScaleX;
            return WindowFrame.Has(Web.Handle, (int)(at.X * scale), (int)(at.Y * scale));
        }
        Point In(FrameworkElement e, double y) => e.PointToScreen(new Point(e.ActualWidth / 2, y));
        var middle = TitleBar.ActualHeight / 2;
        return string.Join(" ", new[] { In(TitleBar, 1), In(TitleBar, middle), In(MinimiseButton, middle), In(MaximiseButton, middle), In(CloseButton, middle), In(CloseButton, TitleBar.ActualHeight + 10) }
            .Select(p => Page(p) ? "page" : "window"));
    }

    /// <summary>A press on a part of the frame as it arrives from Windows; the middle button, which does nothing else there.</summary>
    internal void PressBarForSmoke() =>
        WindowFrame.SendMessage(new WindowInteropHelper(this).Handle, 0x00A7, (nint)WindowFrame.Part.Caption, 0);
}
