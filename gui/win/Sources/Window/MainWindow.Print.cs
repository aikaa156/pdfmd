using System.Drawing;
using System.Drawing.Printing;
using System.IO;
using System.Text.Json;

namespace ColophonWin;

public partial class MainWindow
{
    private bool _sendingSheets;
    private static readonly TimeSpan SheetTimeout = TimeSpan.FromSeconds(45);

    private static string? SheetName(PaperSize paper) =>
        paper.Kind == PaperKind.A4 ? "A4" : paper.Kind == PaperKind.Letter ? "Letter" : null;

    private static object[] PrintDevices()
    {
        var result = new List<object>();
        foreach (string name in PrinterSettings.InstalledPrinters)
        {
            try
            {
                var device = new PrinterSettings { PrinterName = name };
                if (!device.IsValid) continue;
                var paper = device.PaperSizes.Cast<PaperSize>().Select(SheetName)
                    .Where(size => size != null).Distinct().ToArray();
                if (paper.Length != 0) result.Add(new { name, paper, duplex = device.CanDuplex });
            }
            catch (System.ComponentModel.Win32Exception) { } // The device was disconnected.
            catch (InvalidPrinterException) { }
        }
        return result.ToArray();
    }

    private async Task ListPrintDevices()
    {
        object[] devices;
        try
        {
            devices = IsSmoke ? new object[] { new { name = "Preview", paper = new[] { "A4" }, duplex = false } }
                : await Task.Run(PrintDevices);
        }
        catch { devices = Array.Empty<object>(); }
        if (!_closed) await EvalAsync("window.readerDevices?.list(" + JsonSerializer.Serialize(devices) + ");0");
    }

    // The UI thread remains available for WebView requests while PrintDocument runs on a worker.
    // Keep only one raster in memory. No paths, output ports or print commands come from the PDF.
    private async Task<Bitmap> ReadSheet(string id, int index)
    {
        var start = DateTime.UtcNow;
        await EvalAsync($"window.readerDevices?.prepare('{id}',{index});0", SheetTimeout);
        using var bytes = new MemoryStream();
        while (!_closed && DateTime.UtcNow - start < SheetTimeout)
        {
            var reply = await EvalAsync($"window.readerDevices ? window.readerDevices.read('{id}') : false", SheetTimeout);
            if (reply == "null") { await Task.Delay(40); continue; }
            if (reply == null || reply == "false") throw new OperationCanceledException();
            var part = JsonSerializer.Deserialize<string>(reply);
            if (string.IsNullOrEmpty(part))
            {
                bytes.Position = 0;
                using var source = Image.FromStream(bytes);
                return new Bitmap(source);
            }
            var buffer = Convert.FromBase64String(part);
            if (bytes.Length + buffer.Length > 40 * 1024 * 1024) throw new InvalidDataException();
            bytes.Write(buffer, 0, buffer.Length);
        }
        throw new TimeoutException();
    }

    private async Task SendSheets(JsonElement data)
    {
        if (_sendingSheets || !Guid.TryParseExact(ServerCall.Text(data, "id"), "D", out var token)) return;
        string id = token.ToString("D");
        _sendingSheets = true;
        bool ok = false;
        try
        {
            var name = ServerCall.Text(data, "name");
            var paper = ServerCall.Text(data, "paper");
            bool duplex = data.TryGetProperty("duplex", out var both) && both.ValueKind == JsonValueKind.True;
            if (string.IsNullOrEmpty(name) || !data.TryGetProperty("count", out var n) ||
                n.ValueKind != JsonValueKind.Number || !n.TryGetInt32(out int count) || count < 1 || count > 10000) return;
            if (IsSmoke)
            {
                if (name != "Preview" || count != 1) return;
                using var sheet = await ReadSheet(id, 0);
                ok = sheet.Width > 1000 && sheet.Height > 1000;
                return;
            }
            await Task.Run(() =>
            {
                if (!PrinterSettings.InstalledPrinters.Cast<string>().Contains(name)) throw new InvalidPrinterException(new PrinterSettings());
                using var document = new PrintDocument { DocumentName = "Colophon", PrintController = new StandardPrintController() };
                var printer = document.PrinterSettings;
                printer.PrinterName = name;
                if (!printer.IsValid || printer.PrinterName != name || duplex && !printer.CanDuplex) throw new InvalidPrinterException(printer);
                printer.Copies = 1;
                printer.PrintToFile = false;
                if (printer.CanDuplex) printer.Duplex = duplex ? Duplex.Vertical : Duplex.Simplex;
                document.DefaultPageSettings.PaperSize = printer.PaperSizes.Cast<PaperSize>().First(
                    size => SheetName(size) != null && SheetName(size) == paper);
                document.DefaultPageSettings.Landscape = false;
                int index = 0;
                document.PrintPage += (_, args) =>
                {
                    using var image = Dispatcher.InvokeAsync(() => ReadSheet(id, index)).Task.Unwrap()
                        .WaitAsync(SheetTimeout).GetAwaiter().GetResult();
                    if (image.Width > image.Height) image.RotateFlip(RotateFlipType.Rotate90FlipNone);
                    var area = args.PageSettings.PrintableArea;
                    float scale = Math.Min(area.Width / image.Width, area.Height / image.Height);
                    float width = scale * image.Width, height = scale * image.Height;
                    args.Graphics.DrawImage(image, (area.Width-width)/2, (area.Height-height)/2, width, height);
                    args.HasMorePages = ++index < count;
                };
                document.Print();
                if (index != count) throw new OperationCanceledException();
            });
            ok = true;
        }
        catch (Exception error) { System.Diagnostics.Debug.WriteLine(error.Message); }
        finally
        {
            _sendingSheets = false;
            if (!_closed) await EvalAsync($"window.readerDevices?.complete('{id}',{(ok ? "true" : "false")});0");
        }
    }
}
