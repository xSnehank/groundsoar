// Groundsoar.exe: starts Groundsoar hidden, waiting for the wake phrase. It only runs the Python program next to it.
// Double-clicked, it also offers to start with Windows. Groundsoar.cmd builds it with the compiler that comes with Windows.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("Groundsoar")]
[assembly: AssemblyProduct("Groundsoar")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Launcher
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern uint GetShortPathName(string path, StringBuilder result, uint size);

    [STAThread]
    static void Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            var small = new StringBuilder(600);  // long folder names are too much for some of Python's parts
            if (GetShortPathName(root, small, 600) > 0) root = small.ToString();
            string python = root + @"\.venv\Scripts\pythonw.exe";
            if (!File.Exists(python))
            {
                MessageBox.Show(File.Exists(root + @"\Groundsoar.cmd")
                    ? "Groundsoar isn't set up yet. Open Groundsoar.cmd once, then try again."
                    : "Keep Groundsoar.exe in the Groundsoar folder. It needs the files next to it.",
                    "Groundsoar", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            string how = Array.IndexOf(args, "--asleep") >= 0 ? "--asleep" : "--asleep --ask";
            Process.Start(new ProcessStartInfo(python, "-m groundsoar " + how) { WorkingDirectory = root, UseShellExecute = false });
        }
        catch (Exception e)
        {
            MessageBox.Show("Groundsoar couldn't start.\n\n" + e.Message, "Groundsoar", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
