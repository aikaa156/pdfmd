using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Windows;

namespace ColophonWin;

// Only the current Windows login may send another PDF to this copy of the reader.
internal static class ReaderHub
{
    private static string DirectoryTag()
    {
        using var sha = SHA256.Create();
        var digest = sha.ComputeHash(Encoding.UTF8.GetBytes(AppContext.BaseDirectory.ToUpperInvariant()));
        return BitConverter.ToString(digest, 0, 8).Replace("-", "");
    }

    internal static bool ForwardOrListen(string path)
    {
        var sid = WindowsIdentity.GetCurrent().User!;
        var key = "ColophonReader-" + sid.Value + "-" + System.Diagnostics.Process.GetCurrentProcess().SessionId
            + "-" + DirectoryTag();
        var acl = new PipeSecurity();
        acl.SetAccessRuleProtection(true, false);
        acl.AddAccessRule(new PipeAccessRule(sid, PipeAccessRights.FullControl, AccessControlType.Allow));
        try
        {
            var server = new NamedPipeServerStream(key, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
                PipeOptions.Asynchronous, 0, 0, acl);
            _ = Listen(server);
            return false;
        }
        catch (IOException)
        {
            try
            {
                using var client = new NamedPipeClientStream(".", key, PipeDirection.InOut, PipeOptions.Asynchronous,
                    TokenImpersonationLevel.Identification);
                client.Connect(1500);
                using var writer = new StreamWriter(client) { AutoFlush = true };
                writer.WriteLine(path);
                var ack = new byte[1];
                var read = client.ReadAsync(ack, 0, 1);
                return read.Wait(2000) && read.Result == 1 && ack[0] == 1;
            }
            catch (Exception ex) when (ex is IOException or TimeoutException or AggregateException or UnauthorizedAccessException) { return false; }
        }
        catch (UnauthorizedAccessException) { return false; }
    }

    private static async Task Listen(NamedPipeServerStream server)
    {
        using (server)
        {
            while (!Application.Current.Dispatcher.HasShutdownStarted)
            {
                try
                {
                    await server.WaitForConnectionAsync();
                    var reader = new StreamReader(server);
                    var line = reader.ReadLineAsync();
                    if (await Task.WhenAny(line, Task.Delay(3000)) != line) continue;
                    var path = await line;
                    if (string.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path) ||
                        !path.EndsWith(".pdf", StringComparison.OrdinalIgnoreCase) || !File.Exists(path)) continue;
                    var target = CommandLineTarget.Parse(new[] { path });
                    if (target.File == null) continue;
                    _ = MainWindow.OpenReaderAsync(target);
                    server.WriteByte(1);
                }
                catch (Exception ex) when (ex is IOException or ArgumentException or UnauthorizedAccessException) { }
                finally { if (server.IsConnected) server.Disconnect(); }
            }
        }
    }
}
