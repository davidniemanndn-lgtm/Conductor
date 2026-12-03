// Conductor Helper - runs invisibly in every interactive user session (scheduled task at logon).
// Every few seconds it lists the visible top-level windows of the session, detects dialogs that
// wait for input, and reports them to the Conductor Agent service over a named pipe. A second,
// permanent pipe connection receives commands from the service (screenshot of the main monitor).
// Before sending anything the helper checks that the pipe server is ConductorAgent.exe from its
// own install folder, so no other program can pose as the service. C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace Conductor.Helper
{
    internal static class Program
    {
        public const string Version = "0.2.0";
        private const string PipeName = "ConductorHelper";
        private const string CommandPipeName = "ConductorHelperCmd";
        private const int IntervalMs = 5000;
        private const int MaxWindows = 200;
        private const int MaxTitle = 260;
        private const int MaxText = 400;

        private static string expectedServer;

        [STAThread]
        public static int Main(string[] args)
        {
            bool once = args.Length > 0 && args[0] == "--once";
            bool screenshotTest = args.Length > 1 && args[0] == "--screenshot";
            SetProcessDPIAware(); // otherwise the capture is cut off on scaled displays
            expectedServer = Path.Combine(
                Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName), "ConductorAgent.exe");

            if (screenshotTest)
            {
                // Diagnostics: write a screenshot to a file.
                Dictionary<string, object> r = Screenshot(1280, 70);
                if (!(bool)r["ok"]) { Console.WriteLine(r["error"] + ": " + r["message"]); return 1; }
                File.WriteAllBytes(args[1], Convert.FromBase64String((string)r["data"]));
                Console.WriteLine(r["width"] + "x" + r["height"]);
                return 0;
            }

            bool created;
            using (Mutex mutex = new Mutex(true, @"Local\ConductorHelper", out created))
            {
                if (!created && !once) return 0; // already running in this session
                int ownPid = Process.GetCurrentProcess().Id;
                if (!once)
                {
                    Thread commands = new Thread(CommandLoop);
                    commands.IsBackground = true;
                    commands.Name = "Commands";
                    commands.Start();
                }
                while (true)
                {
                    try
                    {
                        Dictionary<string, object> report = new Dictionary<string, object>();
                        report["version"] = Version;
                        report["idle_seconds"] = IdleSeconds();
                        report["windows"] = Windows(ownPid);
                        string json = Serializer().Serialize(report);
                        if (once)
                        {
                            Console.WriteLine(json);
                            return Send(json) ? 0 : 1;
                        }
                        Send(json);
                    }
                    catch (Exception)
                    {
                        if (once) throw;
                    }
                    Thread.Sleep(IntervalMs);
                }
            }
        }

        private static JavaScriptSerializer Serializer()
        {
            JavaScriptSerializer s = new JavaScriptSerializer();
            s.MaxJsonLength = 512 * 1024;
            return s;
        }

        private static bool Send(string json)
        {
            try
            {
                using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", PipeName, PipeDirection.InOut))
                {
                    pipe.Connect(2000);
                    if (!IsGenuineServer(pipe)) return false;
                    byte[] bytes = Encoding.UTF8.GetBytes(json + "\n");
                    pipe.Write(bytes, 0, bytes.Length);
                    pipe.Flush();
                    // Read the reply (reserved for commands from the service).
                    StreamReader reader = new StreamReader(pipe, Encoding.UTF8);
                    string reply = reader.ReadLine();
                    return reply != null;
                }
            }
            catch (TimeoutException)
            {
                return false; // service not running
            }
            catch (IOException)
            {
                return false;
            }
        }

        // ---- Commands from the service ----

        private static void CommandLoop()
        {
            JavaScriptSerializer json = Serializer();
            json.MaxJsonLength = 16 * 1024 * 1024;
            while (true)
            {
                try
                {
                    using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", CommandPipeName, PipeDirection.InOut))
                    {
                        pipe.Connect(2000);
                        if (!IsGenuineServer(pipe))
                        {
                            Thread.Sleep(30000);
                            continue;
                        }
                        StreamReader reader = new StreamReader(pipe, new UTF8Encoding(false));
                        WriteLine(pipe, "{\"version\":\"" + Version + "\"}");
                        if (reader.ReadLine() == null) continue;
                        while (true)
                        {
                            string line = reader.ReadLine();
                            if (line == null) break;
                            Dictionary<string, object> cmd = json.Deserialize<Dictionary<string, object>>(line);
                            Dictionary<string, object> reply = Execute(cmd);
                            object id;
                            reply["id"] = cmd.TryGetValue("id", out id) ? id : 0;
                            WriteLine(pipe, json.Serialize(reply));
                        }
                    }
                }
                catch (Exception)
                {
                    // Service not running or restarted: try again shortly.
                }
                Thread.Sleep(3000);
            }
        }

        private static void WriteLine(Stream s, string text)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(text + "\n");
            s.Write(bytes, 0, bytes.Length);
            s.Flush();
        }

        private static Dictionary<string, object> Execute(Dictionary<string, object> cmd)
        {
            object name;
            cmd.TryGetValue("cmd", out name);
            if ((name as string) == "screenshot")
            {
                return Screenshot(IntArg(cmd, "max_width", 1280), IntArg(cmd, "quality", 70));
            }
            Dictionary<string, object> r = new Dictionary<string, object>();
            r["ok"] = false;
            r["error"] = "unknown_command";
            return r;
        }

        private static int IntArg(Dictionary<string, object> d, string key, int fallback)
        {
            object v;
            return d.TryGetValue(key, out v) && v is int ? (int)v : fallback;
        }

        // ---- Server verification ----

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetNamedPipeServerProcessId(Microsoft.Win32.SafeHandles.SafePipeHandle pipe, out uint pid);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder name, ref int size);

        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr handle);

        private const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;

        /// <summary>True if the pipe server is ConductorAgent.exe from our install folder.</summary>
        private static bool IsGenuineServer(NamedPipeClientStream pipe)
        {
            uint pid;
            if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle, out pid)) return false;
            IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (h == IntPtr.Zero) return false;
            try
            {
                StringBuilder sb = new StringBuilder(1024);
                int size = sb.Capacity;
                if (!QueryFullProcessImageName(h, 0, sb, ref size)) return false;
                return string.Equals(sb.ToString(), expectedServer, StringComparison.OrdinalIgnoreCase);
            }
            finally
            {
                CloseHandle(h);
            }
        }

        // ---- Screenshot of the main monitor ----

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        private static extern int GetSystemMetrics(int index);

        private const int SM_CXSCREEN = 0;
        private const int SM_CYSCREEN = 1;

        private static Dictionary<string, object> Screenshot(int maxWidth, int quality)
        {
            Dictionary<string, object> r = new Dictionary<string, object>();
            try
            {
                // The primary monitor always starts at (0,0).
                int w = GetSystemMetrics(SM_CXSCREEN);
                int h = GetSystemMetrics(SM_CYSCREEN);
                if (w <= 0 || h <= 0) throw new InvalidOperationException("no screen");
                using (Bitmap full = new Bitmap(w, h, PixelFormat.Format24bppRgb))
                {
                    using (Graphics g = Graphics.FromImage(full))
                    {
                        g.CopyFromScreen(0, 0, 0, 0, new Size(w, h), CopyPixelOperation.SourceCopy);
                    }
                    int tw = Math.Min(w, Math.Max(160, maxWidth));
                    int th = (int)Math.Round((double)h * tw / w);
                    byte[] jpeg;
                    if (tw == w)
                    {
                        jpeg = Jpeg(full, quality);
                    }
                    else
                    {
                        using (Bitmap small = new Bitmap(tw, th, PixelFormat.Format24bppRgb))
                        {
                            using (Graphics g = Graphics.FromImage(small))
                            {
                                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                                g.DrawImage(full, 0, 0, tw, th);
                            }
                            jpeg = Jpeg(small, quality);
                        }
                    }
                    r["ok"] = true;
                    r["format"] = "jpeg";
                    r["width"] = tw;
                    r["height"] = th;
                    r["screen_width"] = w;
                    r["screen_height"] = h;
                    r["data"] = Convert.ToBase64String(jpeg);
                }
            }
            catch (System.ComponentModel.Win32Exception ex)
            {
                // Locked workstation, UAC prompt or disconnected session: the desktop is not visible.
                r["ok"] = false;
                r["error"] = "screen_unavailable";
                r["message"] = ex.Message;
            }
            catch (Exception ex)
            {
                r["ok"] = false;
                r["error"] = "screenshot_failed";
                r["message"] = ex.Message;
            }
            return r;
        }

        private static byte[] Jpeg(Bitmap bmp, int quality)
        {
            ImageCodecInfo codec = null;
            foreach (ImageCodecInfo c in ImageCodecInfo.GetImageEncoders())
            {
                if (c.FormatID == ImageFormat.Jpeg.Guid) codec = c;
            }
            using (MemoryStream ms = new MemoryStream())
            using (EncoderParameters p = new EncoderParameters(1))
            {
                p.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, (long)quality);
                bmp.Save(ms, codec, p);
                return ms.ToArray();
            }
        }

        // ---- Idle time ----

        [StructLayout(LayoutKind.Sequential)]
        private struct LASTINPUTINFO
        {
            public int cbSize;
            public uint dwTime;
        }

        [DllImport("user32.dll")]
        private static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);

        [DllImport("kernel32.dll")]
        private static extern uint GetTickCount();

        private static long IdleSeconds()
        {
            LASTINPUTINFO lii = new LASTINPUTINFO();
            lii.cbSize = Marshal.SizeOf(typeof(LASTINPUTINFO));
            if (!GetLastInputInfo(ref lii)) return -1;
            uint idleMs = unchecked(GetTickCount() - lii.dwTime);
            return idleMs / 1000;
        }

        // ---- Windows ----

        private delegate bool EnumWindowsProc(IntPtr hwnd, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool EnumChildWindows(IntPtr parent, EnumWindowsProc callback, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern bool IsWindowEnabled(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern bool IsHungAppWindow(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        private static extern IntPtr GetWindow(IntPtr hwnd, uint cmd);

        [DllImport("user32.dll")]
        private static extern int GetWindowLong(IntPtr hwnd, int index);

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint processId);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetClassName(IntPtr hwnd, StringBuilder name, int max);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, IntPtr wParam, StringBuilder lParam,
            uint flags, uint timeout, out IntPtr result);

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam,
            uint flags, uint timeout, out IntPtr result);

        [DllImport("dwmapi.dll")]
        private static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out int value, int size);

        private const uint GW_OWNER = 4;
        private const int GWL_STYLE = -16;
        private const int GWL_EXSTYLE = -20;
        private const int WS_DISABLED = 0x08000000;
        private const int WS_EX_TOOLWINDOW = 0x00000080;
        private const int WS_EX_APPWINDOW = 0x00040000;
        private const int DWMWA_CLOAKED = 14;
        private const uint WM_GETTEXT = 0x000D;
        private const uint WM_GETTEXTLENGTH = 0x000E;
        private const uint SMTO_ABORTIFHUNG = 0x0002;
        private const uint SMTO_BLOCK = 0x0001;

        private static readonly HashSet<string> IgnoredClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
            "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland", "Xaml_WindowedPopupClass"
        };

        private static List<object> Windows(int ownPid)
        {
            List<IntPtr> handles = new List<IntPtr>();
            EnumWindows(delegate(IntPtr h, IntPtr l) { handles.Add(h); return true; }, IntPtr.Zero);

            IntPtr foreground = GetForegroundWindow();
            Dictionary<uint, string> processNames = new Dictionary<uint, string>();
            List<object> result = new List<object>();

            foreach (IntPtr hwnd in handles)
            {
                if (result.Count >= MaxWindows) break;
                if (!IsWindowVisible(hwnd)) continue;
                if (IsCloaked(hwnd)) continue;

                string cls = ClassName(hwnd);
                if (IgnoredClasses.Contains(cls)) continue;

                uint pid;
                GetWindowThreadProcessId(hwnd, out pid);
                if (pid == ownPid) continue;

                bool hung = IsHungAppWindow(hwnd);
                string title = hung ? "" : Text(hwnd, MaxTitle);
                IntPtr owner = GetWindow(hwnd, GW_OWNER);
                int exStyle = GetWindowLong(hwnd, GWL_EXSTYLE);
                bool tool = (exStyle & WS_EX_TOOLWINDOW) != 0 && (exStyle & WS_EX_APPWINDOW) == 0;

                bool isDialogClass = cls == "#32770";
                bool ownerDisabled = owner != IntPtr.Zero && !IsWindowEnabled(owner);
                bool dialog = isDialogClass || ownerDisabled;

                // Skip untitled helper windows and tool windows unless they are dialogs.
                if (!dialog && (title.Length == 0 || tool)) continue;

                Dictionary<string, object> w = new Dictionary<string, object>();
                w["hwnd"] = hwnd.ToInt64();
                w["pid"] = (long)pid;
                w["process"] = ProcessName(pid, processNames);
                w["title"] = title;
                w["class"] = cls;
                w["dialog"] = dialog;
                // A dialog waits for input when it blocks its owner (modal) or is a standard dialog box.
                w["waiting"] = dialog && (ownerDisabled || isDialogClass);
                w["hung"] = hung;
                w["minimized"] = IsIconic(hwnd);
                w["foreground"] = hwnd == foreground;
                if (owner != IntPtr.Zero) w["owner"] = owner.ToInt64();
                if (dialog && !hung)
                {
                    List<object> buttons = new List<object>();
                    StringBuilder text = new StringBuilder();
                    CollectControls(hwnd, buttons, text);
                    w["buttons"] = buttons;
                    w["text"] = text.Length > MaxText ? text.ToString(0, MaxText) : text.ToString();
                }
                result.Add(w);
            }
            return result;
        }

        private static void CollectControls(IntPtr dialog, List<object> buttons, StringBuilder text)
        {
            EnumChildWindows(dialog, delegate(IntPtr child, IntPtr l)
            {
                if (buttons.Count > 20 || !IsWindowVisible(child)) return true;
                string cls = ClassName(child);
                string t = Text(child, 200);
                if (t.Length == 0) return true;
                if (cls == "Button")
                {
                    int style = GetWindowLong(child, GWL_STYLE);
                    Dictionary<string, object> b = new Dictionary<string, object>();
                    b["text"] = t.Replace("&", "");
                    b["enabled"] = (style & WS_DISABLED) == 0;
                    b["id"] = (long)GetDlgCtrlId(child);
                    buttons.Add(b);
                }
                else if (cls == "Static" || cls == "DirectUIHWND")
                {
                    if (text.Length < MaxText)
                    {
                        if (text.Length > 0) text.Append(" | ");
                        text.Append(t);
                    }
                }
                return true;
            }, IntPtr.Zero);
        }

        [DllImport("user32.dll", EntryPoint = "GetDlgCtrlID")]
        private static extern int GetDlgCtrlId(IntPtr hwnd);

        private static bool IsCloaked(IntPtr hwnd)
        {
            try
            {
                int cloaked;
                return DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, out cloaked, sizeof(int)) == 0 && cloaked != 0;
            }
            catch (DllNotFoundException)
            {
                return false;
            }
        }

        private static string ClassName(IntPtr hwnd)
        {
            StringBuilder sb = new StringBuilder(256);
            GetClassName(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        // WM_GETTEXT with a timeout also works for controls of other processes and never hangs.
        private static string Text(IntPtr hwnd, int max)
        {
            IntPtr len;
            if (SendMessageTimeout(hwnd, WM_GETTEXTLENGTH, IntPtr.Zero, IntPtr.Zero,
                SMTO_ABORTIFHUNG | SMTO_BLOCK, 500, out len) == IntPtr.Zero)
            {
                return "";
            }
            int n = (int)Math.Min(Math.Max(len.ToInt64(), 0), max);
            if (n == 0) return "";
            StringBuilder sb = new StringBuilder(n + 1);
            IntPtr copied;
            if (SendMessageTimeout(hwnd, WM_GETTEXT, new IntPtr(n + 1), sb,
                SMTO_ABORTIFHUNG | SMTO_BLOCK, 500, out copied) == IntPtr.Zero)
            {
                return "";
            }
            return sb.ToString();
        }

        private static string ProcessName(uint pid, Dictionary<uint, string> cache)
        {
            string name;
            if (cache.TryGetValue(pid, out name)) return name;
            try
            {
                using (Process p = Process.GetProcessById((int)pid))
                {
                    name = p.ProcessName;
                }
            }
            catch
            {
                name = "";
            }
            cache[pid] = name;
            return name;
        }
    }
}
