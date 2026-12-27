using System;
using System.Collections.Generic;
using System.IO;
using System.Diagnostics;
using System.Text;
using System.Windows.Forms;
class Portable {
    static string QuoteArgument(string word) {
        var text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in word) {
            if (c == '\\') { slashes++; continue; }
            text.Append('\\', c == '"' ? 2 * slashes + 1 : slashes).Append(c);
            slashes = 0;
        }
        return text.Append('\\', 2 * slashes).Append('"').ToString();
    }

    [STAThread] static int Main(string[] args) {
        try {
            string home = AppDomain.CurrentDomain.BaseDirectory;
            string data = Path.Combine(home,"Data");
            string app = Path.Combine(home,"App","colophon-win.exe");
            if (!File.Exists(app)) throw new IOException("Extract the entire ZIP before opening Colophon.");
            bool check = args.Length==1 && (args[0]=="--smoke-reader" || args[0]=="--selftest");
            var launches = new List<string>();
            if(check) launches.Add(args[0]);
            else if(args.Length==0) launches.Add("");
            else {
                foreach(string raw in args) {
                    string file=Path.GetFullPath(raw);
                    if(!File.Exists(file) || !String.Equals(Path.GetExtension(file),".pdf",StringComparison.OrdinalIgnoreCase))
                        throw new IOException("Choose existing PDF files only.");
                    launches.Add(QuoteArgument(file));
                }
            }
            foreach(string arguments in launches) {
                var start=new ProcessStartInfo(app,arguments) {UseShellExecute=false, WorkingDirectory=home};
                var env=start.EnvironmentVariables;
                env.Remove("COLOPHON_PDFMD");
                env["COLOPHON_DATA_DIR"]=data;
                foreach(string key in new[]{"APPDATA","LOCALAPPDATA","XDG_CONFIG_HOME","XDG_CACHE_HOME","XDG_DATA_HOME","XDG_STATE_HOME"}) {
                    env[key]=Directory.CreateDirectory(Path.Combine(data,key)).FullName;
                }
                env["TEMP"]=env["TMP"]=Directory.CreateDirectory(Path.Combine(data,"Temp")).FullName;
                using(var child=Process.Start(start)) {
                    if(check) {child.WaitForExit(); return child.ExitCode;}
                }
            }
            return 0;
        } catch(Exception e) {
            MessageBox.Show(e.Message,"Colophon Portable",MessageBoxButtons.OK,MessageBoxIcon.Error);return 1;
        }
    }
}
