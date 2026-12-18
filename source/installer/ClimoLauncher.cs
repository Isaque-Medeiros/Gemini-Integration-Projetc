using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class ClimoLauncher
{
    [STAThread]
    private static void Main(string[] args)
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
        bool silent = false;
        foreach (string arg in args)
        {
            if (string.Equals(arg, "/silent", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(arg, "--headless", StringComparison.OrdinalIgnoreCase))
            {
                silent = true;
            }
        }

        try
        {
            string engineExe = Path.Combine(baseDir, "climo-engine", "climo-engine.exe");
            if (File.Exists(engineExe))
            {
                var psi = new ProcessStartInfo(engineExe, silent ? "--headless" : "");
                psi.WorkingDirectory = baseDir;
                psi.UseShellExecute = false;
                Process.Start(psi);
                return;
            }

            string venvDir = Path.Combine(baseDir, "venv");
            string pyExe = Path.Combine(venvDir, "Scripts", "python.exe");
            string pywExe = Path.Combine(venvDir, "Scripts", "pythonw.exe");
            string desktopPy = Path.Combine(baseDir, "desktop_app.py");
            string[] readyFlags = Directory.Exists(venvDir)
                ? Directory.GetFiles(venvDir, ".climo-ready-*")
                : new string[0];

            bool depsOk = false;
            if (readyFlags.Length > 0 && File.Exists(pyExe) && File.Exists(desktopPy))
            {
                var chk = new ProcessStartInfo(
                    pyExe,
                    "-c \"import PIL, pystray, dotenv, requests, psutil, fastapi, uvicorn, httpx, desktop_app\"");
                chk.WorkingDirectory = baseDir;
                chk.UseShellExecute = false;
                chk.CreateNoWindow = true;
                using (Process p = Process.Start(chk))
                {
                    if (p != null)
                    {
                        p.WaitForExit(15000);
                        depsOk = p.HasExited && p.ExitCode == 0;
                    }
                }
            }

            if (depsOk)
            {
                string runner = File.Exists(pywExe) ? pywExe : pyExe;
                string appArgs = "\"" + desktopPy + "\"" + (silent ? " --headless" : "");
                var psi = new ProcessStartInfo(runner, appArgs);
                psi.WorkingDirectory = baseDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                Process.Start(psi);
                return;
            }

            string bat = Path.Combine(baseDir, "AutoAgent.bat");
            if (!File.Exists(bat))
            {
                throw new FileNotFoundException("AutoAgent.bat nao encontrado em " + baseDir, bat);
            }

            var batPsi = new ProcessStartInfo(
                "cmd.exe",
                "/c \"\"" + bat + "\"" + (silent ? " /silent" : "") + "\"");
            batPsi.WorkingDirectory = baseDir;
            batPsi.UseShellExecute = false;
            if (silent)
            {
                batPsi.CreateNoWindow = true;
                batPsi.WindowStyle = ProcessWindowStyle.Hidden;
            }
            Process.Start(batPsi);
        }
        catch (Exception ex)
        {
            if (!silent)
            {
                MessageBox.Show(
                    "Nao foi possivel iniciar o Climo:\n\n" + ex.Message,
                    "Climo",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
            }
        }
    }
}
