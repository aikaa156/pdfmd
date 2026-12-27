using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
class Portable {
    [STAThread] static int Main(string[] args) {
        try {
            string home = AppDomain.CurrentDomain.BaseDirectory;
            string data = Path.Combine(home,"Data");
            string app = Path.Combine(home,"App","colophon-win.exe");
            if (!File.Exists(app)) throw new IOException("Extract the entire ZIP before opening Colophon.");
            bool check = args.Length==1 && (args[0]=="--smoke-reader" || args[0]=="--selftest");
            string arguments = "";
            if(check) arguments=args[0];
            else if(args.Length>0) {
                if(args.Length!=1) throw new IOException("Drop one PDF at a time.");
                string file=Path.GetFullPath(args[0]);
                if(!File.Exists(file) || !String.Equals(Path.GetExtension(file),".pdf",StringComparison.OrdinalIgnoreCase))
                    throw new IOException("Choose an existing PDF file.");
                arguments="\""+file+"\"";
            }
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
            return 0;
        } catch(Exception e) {
            MessageBox.Show(e.Message,"Colophon Portable",MessageBoxButtons.OK,MessageBoxIcon.Error);return 1;
        }
    }
}
