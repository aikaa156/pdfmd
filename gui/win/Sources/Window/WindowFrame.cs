using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;

namespace ColophonWin;

/// <summary>
/// Gives the top of the window to the shell's own title bar. Only the top of Windows' frame goes: the sides and the bottom stay
/// Windows' own, because the page is a window of its own above WPF's content and would cover any edge that WPF had to draw.
/// Dragging, double click, snapping and the window's menu stay Windows' work: the bar only says which part of it is what.
/// </summary>
internal sealed class WindowFrame
{
    internal enum Part { Client = 1, Caption = 2, Maximise = 9, Top = 12 }      // HTCLIENT, HTCAPTION, HTMAXBUTTON, HTTOP

    private const int NcCalcSize = 0x0083, NcHitTest = 0x0084, NcMouseMove = 0x00A0, NcLeftDown = 0x00A1, NcLeftUp = 0x00A2,
        NcLeftDouble = 0x00A3, NcRightDown = 0x00A4, NcRightUp = 0x00A5, NcMiddleDown = 0x00A7, NcMouseLeave = 0x02A2;

    private readonly Window _window;
    private readonly FrameworkElement _bar;
    private readonly Button _maximise;
    private bool _pressed;

    /// <summary>A mouse button went down on a part that Windows keeps to itself, of which WPF hears nothing.</summary>
    public event Action? Pressed;

    public WindowFrame(Window window, FrameworkElement bar, Button maximise)
    {
        _window = window;
        _bar = bar;
        _maximise = maximise;
    }

    public void Attach()
    {
        var handle = new WindowInteropHelper(_window).Handle;
        HwndSource.FromHwnd(handle)?.AddHook(Hook);
        SetWindowPos(handle, 0, 0, 0, 0, 0, 0x0037);      // SWP_FRAMECHANGED, and nothing else changes: the frame is worked out anew
    }

    /// <summary>What a point of the window's inside is, <paramref name="y"/> down from its top edge, in the same unit as <paramref name="edge"/> (the height of the strip that resizes).</summary>
    internal static Part At(double y, double edge, bool maximised, bool inBar, bool onControl, bool onMaximise)
    {
        if (!maximised && y >= 0 && y < edge && inBar) return Part.Top;
        if (onMaximise) return Part.Maximise;
        return inBar && !onControl ? Part.Caption : Part.Client;
    }

    private nint Hook(nint handle, int message, nint word, nint value, ref bool handled)
    {
        if (message is NcLeftDown or NcLeftDouble or NcRightDown or NcMiddleDown) Pressed?.Invoke();
        switch (message)
        {
            case NcCalcSize:
            {
                var top = Marshal.PtrToStructure<Rectangle>(value).Top;
                var result = DefWindowProc(handle, message, word, value);
                var inside = Marshal.PtrToStructure<Rectangle>(value);
                // Windows lays a maximised window out larger than the screen by its frame, so that much of the top is off the screen.
                inside.Top = top + (IsZoomed(handle) ? Edge(handle) : 0);
                if (IsZoomed(handle)) LeaveRoomForHiddenTaskbar(handle, ref inside);
                Marshal.StructureToPtr(inside, value, false);
                handled = true;
                return result;
            }
            case NcHitTest:
            {
                handled = true;
                var native = DefWindowProc(handle, message, word, value);
                if (native != (nint)Part.Client) return native;
                return (nint)PartAt(handle, PointOf(value));
            }
            case NcRightUp when word == (nint)Part.Caption:      // Windows looks for a caption of its own there and finds none
                handled = true;
                if (HwndSource.FromHwnd(handle)?.CompositionTarget is { } target)
                    SystemCommands.ShowSystemMenu(_window, target.TransformFromDevice.Transform(PointOf(value)));
                return 0;
            case NcMouseMove:
                Hot(word == (nint)Part.Maximise, handle);
                return 0;
            case NcMouseLeave:
                _pressed = false;
                Hot(false, handle);
                return 0;
            case NcLeftDown or NcLeftDouble when word == (nint)Part.Maximise:
                handled = true;
                _pressed = ButtonIsDown();
                if (!_pressed) Toggle(_window);      // a tap that is over already: its release does not arrive here
                return 0;
            case NcLeftUp when word == (nint)Part.Maximise:
                handled = true;
                if (_pressed) Toggle(_window);
                _pressed = false;
                return 0;
        }
        return 0;
    }

    private static Point PointOf(nint value) => new((short)(value & 0xFFFF), (short)((value >> 16) & 0xFFFF));

    private Part PartAt(nint handle, Point screen)
    {
        if (PresentationSource.FromVisual(_bar) is null || !GetWindowRect(handle, out var window)) return Part.Client;
        var point = _bar.PointFromScreen(screen);
        var inBar = point.X >= 0 && point.Y >= 0 && point.X < _bar.ActualWidth && point.Y < _bar.ActualHeight;
        var hit = inBar ? _bar.InputHitTest(point) as DependencyObject : null;
        Control? control = null;
        for (var at = hit; at is not null && control is null && at != _bar; at = VisualTreeHelper.GetParent(at))
            if (at is Button or ListBoxItem) control = (Control)at;
        return At(screen.Y - window.Top, Edge(handle), IsZoomed(handle), inBar, control is not null, control == _maximise);
    }

    /// <summary>Lets Windows move the window from here on, as if its own title bar had been pressed: snapping and coming out of the maximised state are its work.
    /// Only while the button is still down: the window would hang at the mouse otherwise. Posted, because the move is a loop of its own that must not run inside a message of the page.</summary>
    internal static void Drag(Window window)
    {
        if (!ButtonIsDown() || !GetCursorPos(out var at)) return;
        ReleaseCapture();
        PostMessage(new WindowInteropHelper(window).Handle, NcLeftDown, (nint)Part.Caption, (nint)((at.Y & 0xFFFF) << 16 | at.X & 0xFFFF));
    }

    private static bool ButtonIsDown() => GetAsyncKeyState(GetSystemMetrics(23) != 0 ? 2 : 1) < 0;      // SM_SWAPBUTTON; VK_RBUTTON, VK_LBUTTON

    /// <summary>The window's menu (Restore, Move, Size …) at the mouse.</summary>
    internal static void ShowMenu(Window window)
    {
        if (GetCursorPos(out var at) && PresentationSource.FromVisual(window)?.CompositionTarget is { } target)
            SystemCommands.ShowSystemMenu(window, target.TransformFromDevice.Transform(new Point(at.X, at.Y)));
    }

    /// <summary>Cuts a strip along the top and the corner at the right out of a child window: there the window behind it shows and gets the mouse.
    /// The rest is made far larger than the child, so that it needs no new shape at each step of a change of size. No cut gives the whole child back.</summary>
    internal static void Cut(nint child, int width, int strip, int cornerWidth, int cornerHeight)
    {
        if (cornerWidth <= 0) { SetWindowRgn(child, 0, true); return; }
        var shape = CreateRectRgn(0, strip, 32000, 32000);
        var corner = CreateRectRgn(width - cornerWidth, 0, 32000, cornerHeight);
        CombineRgn(shape, shape, corner, 4);      // RGN_DIFF
        DeleteObject(corner);
        if (SetWindowRgn(child, shape, true) == 0) DeleteObject(shape);      // otherwise it belongs to Windows now
    }

    /// <summary>Whether a point of the child, in its own pixels, still belongs to it.</summary>
    internal static bool Has(nint child, int x, int y)
    {
        var shape = CreateRectRgn(0, 0, 0, 0);
        try { return GetWindowRgn(child, shape) == 0 || PtInRegion(shape, x, y); }
        finally { DeleteObject(shape); }
    }

    internal static void Toggle(Window window)
    {
        if (window.WindowState == WindowState.Maximized) SystemCommands.RestoreWindow(window);
        else SystemCommands.MaximizeWindow(window);
    }

    /// <summary>The button that Windows takes for its own gets no mouse from WPF, so its look under the mouse is set here.</summary>
    private void Hot(bool hot, nint handle)
    {
        if (hot == (_maximise.Tag is "hot")) return;
        _maximise.Tag = hot ? "hot" : null;
        if (!hot) return;
        var track = new TrackMouse { Size = Marshal.SizeOf<TrackMouse>(), Flags = 0x12, Window = handle };      // TME_LEAVE, TME_NONCLIENT
        TrackMouseEvent(ref track);
    }

    /// <summary>The height of the frame's edge in the pixels of the window's screen.</summary>
    private static int Edge(nint handle)
    {
        var dpi = GetDpiForWindow(handle);
        return GetSystemMetricsForDpi(33, dpi) + GetSystemMetricsForDpi(92, dpi);      // SM_CYSIZEFRAME, SM_CXPADDEDBORDER
    }

    /// <summary>A taskbar that hides itself comes back only when the mouse reaches the edge of the screen, which a window that covers all of it prevents.</summary>
    private static void LeaveRoomForHiddenTaskbar(nint handle, ref Rectangle inside)
    {
        var monitor = new MonitorInfo { Size = Marshal.SizeOf<MonitorInfo>() };
        if (!GetMonitorInfo(MonitorFromWindow(handle, 2), ref monitor)) return;
        for (var edge = 0; edge < 4; edge++)      // ABE_LEFT, ABE_TOP, ABE_RIGHT, ABE_BOTTOM
        {
            var bar = new AppBar { Size = Marshal.SizeOf<AppBar>(), Edge = edge, Place = monitor.Screen };
            if (SHAppBarMessage(11, ref bar) == 0) continue;      // ABM_GETAUTOHIDEBAREX
            if (edge == 0) inside.Left += 2;
            else if (edge == 1) inside.Top += 2;
            else if (edge == 2) inside.Right -= 2;
            else inside.Bottom -= 2;
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Rectangle { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    private struct TrackMouse { public int Size, Flags; public nint Window; public int Hover; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorInfo { public int Size; public Rectangle Screen, Work; public int Flags; }

    [StructLayout(LayoutKind.Sequential)]
    private struct AppBar { public int Size; public nint Window; public int Message, Edge; public Rectangle Place; public nint Value; }

    [DllImport("user32.dll", EntryPoint = "DefWindowProcW")]
    private static extern nint DefWindowProc(nint window, int message, nint word, nint value);

    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(nint window, nint after, int x, int y, int width, int height, uint flags);

    [DllImport("user32.dll")]
    internal static extern bool GetWindowRect(nint window, out Rectangle rectangle);

    [DllImport("user32.dll", EntryPoint = "SendMessageW")]
    internal static extern nint SendMessage(nint window, int message, nint word, nint value);

    [DllImport("user32.dll")]
    internal static extern nint GetFocus();

    [StructLayout(LayoutKind.Sequential)]
    private struct Place { public int X, Y; }

    [DllImport("user32.dll")]
    private static extern bool GetCursorPos(out Place at);

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int index);

    [DllImport("user32.dll")]
    private static extern bool ReleaseCapture();

    [DllImport("user32.dll", EntryPoint = "PostMessageW")]
    private static extern bool PostMessage(nint window, int message, nint word, nint value);

    [DllImport("user32.dll")]
    private static extern int SetWindowRgn(nint window, nint region, bool redraw);

    [DllImport("user32.dll")]
    private static extern int GetWindowRgn(nint window, nint region);

    [DllImport("gdi32.dll")]
    private static extern nint CreateRectRgn(int left, int top, int right, int bottom);

    [DllImport("gdi32.dll")]
    private static extern int CombineRgn(nint result, nint one, nint other, int how);

    [DllImport("gdi32.dll")]
    private static extern bool PtInRegion(nint region, int x, int y);

    [DllImport("gdi32.dll")]
    private static extern bool DeleteObject(nint thing);

    [DllImport("user32.dll")]
    private static extern bool IsZoomed(nint window);

    [DllImport("user32.dll")]
    private static extern int GetDpiForWindow(nint window);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetricsForDpi(int index, int dpi);

    [DllImport("user32.dll")]
    private static extern bool TrackMouseEvent(ref TrackMouse track);

    [DllImport("user32.dll")]
    private static extern nint MonitorFromWindow(nint window, int otherwise);

    [DllImport("user32.dll", EntryPoint = "GetMonitorInfoW")]
    private static extern bool GetMonitorInfo(nint monitor, ref MonitorInfo info);

    [DllImport("shell32.dll")]
    private static extern nint SHAppBarMessage(int message, ref AppBar bar);
}
