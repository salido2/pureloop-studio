using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("PureLoop Studio")]
[assembly: AssemblyProduct("PureLoop Studio")]

namespace PureLoopLauncher
{
    static class Program
    {
        [STAThread]
        static void Main()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string mainPy = Path.Combine(baseDir, "main.py");
            string pythonw = @"C:\Users\PC\AppData\Local\Programs\Python\Python312\pythonw.exe";
            if (!File.Exists(pythonw))
            {
                pythonw = "pythonw.exe";
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonw,
                Arguments = "\"" + mainPy + "\"",
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };

            using (var proc = Process.Start(psi))
            {
                if (proc != null)
                {
                    proc.WaitForExit();
                }
            }
        }
    }
}
