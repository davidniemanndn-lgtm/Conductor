// Conductor Agent - Windows service entry point, configuration and logging.
// Runs as LocalSystem. C# 5 / .NET Framework 4, ASCII only.
using System;
using System.IO;
using System.ServiceProcess;
using System.Text;
using Microsoft.Win32;

namespace Conductor
{
    internal static class AgentInfo
    {
        public const string Version = "0.2.0";
        public const string ServiceName = "ConductorAgent";
        public const string RegistryPath = @"SOFTWARE\Conductor";
        public const int DefaultPort = 8765;
    }

    internal sealed class AgentConfig
    {
        public string Key;
        public int Port;
        public bool Screenshots = true;

        public static AgentConfig Load()
        {
            AgentConfig cfg = new AgentConfig();
            cfg.Port = AgentInfo.DefaultPort;
            using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            using (RegistryKey key = hklm.OpenSubKey(AgentInfo.RegistryPath))
            {
                if (key == null)
                {
                    throw new InvalidOperationException("Registry key HKLM\\" + AgentInfo.RegistryPath + " is missing. Run install.ps1.");
                }
                cfg.Key = key.GetValue("Key") as string;
                object port = key.GetValue("Port");
                if (port is int && (int)port > 0 && (int)port < 65536)
                {
                    cfg.Port = (int)port;
                }
                object shots = key.GetValue("Screenshots");
                if (shots is int) cfg.Screenshots = (int)shots != 0;
            }
            if (string.IsNullOrEmpty(cfg.Key) || cfg.Key.Length < 16)
            {
                throw new InvalidOperationException("No valid key configured. Run install.ps1.");
            }
            return cfg;
        }
    }

    internal static class Log
    {
        private static readonly object Sync = new object();
        private static string path;
        public static bool Console;

        private static string LogPath
        {
            get
            {
                if (path == null)
                {
                    // Inside the install folder: only SYSTEM and administrators may write there.
                    // (A folder under ProgramData is writable for users by default, which would allow
                    // link tricks against a service that writes and renames files.)
                    string dir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "logs");
                    Directory.CreateDirectory(dir);
                    path = Path.Combine(dir, "agent.log");
                }
                return path;
            }
        }

        public static void Info(string message) { Write("INFO ", message); }
        public static void Warn(string message) { Write("WARN ", message); }
        public static void Error(string message, Exception ex)
        {
            Write("ERROR", ex == null ? message : message + ": " + ex);
        }

        private static void Write(string level, string message)
        {
            string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + level + " " + message;
            if (Console)
            {
                System.Console.WriteLine(line);
            }
            try
            {
                lock (Sync)
                {
                    FileInfo fi = new FileInfo(LogPath);
                    if (fi.Exists && fi.Length > 1024 * 1024)
                    {
                        string old = LogPath + ".1";
                        if (File.Exists(old)) File.Delete(old);
                        File.Move(LogPath, old);
                    }
                    File.AppendAllText(LogPath, line + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch
            {
                // Logging must never take the service down.
            }
        }
    }

    internal sealed class Agent : IDisposable
    {
        private HttpApi api;
        private HelperPipe pipe;
        private SystemInfo info;
        private Power power;
        private Hardware hardware;

        public void Start()
        {
            AgentConfig cfg = AgentConfig.Load();
            info = new SystemInfo();
            pipe = new HelperPipe();
            power = new Power();
            hardware = new Hardware();
            api = new HttpApi(cfg, info, pipe, power, hardware);
            info.Start();
            hardware.Start();
            pipe.Start();
            api.Start();
            Log.Info("Conductor Agent " + AgentInfo.Version + " listening on port " + cfg.Port +
                (cfg.Screenshots ? "" : " (screenshots disabled)"));
        }

        public void Dispose()
        {
            if (api != null) api.Stop();
            if (pipe != null) pipe.Stop();
            if (hardware != null) hardware.Stop();
            if (info != null) info.Stop();
            Log.Info("Conductor Agent stopped");
        }
    }

    internal sealed class AgentService : ServiceBase
    {
        private Agent agent;

        public AgentService()
        {
            ServiceName = AgentInfo.ServiceName;
            CanStop = true;
            CanShutdown = true;
            AutoLog = true;
        }

        protected override void OnStart(string[] args)
        {
            try
            {
                agent = new Agent();
                agent.Start();
            }
            catch (Exception ex)
            {
                Log.Error("Start failed", ex);
                throw;
            }
        }

        protected override void OnStop()
        {
            if (agent != null) agent.Dispose();
            agent = null;
        }

        protected override void OnShutdown()
        {
            OnStop();
        }
    }

    internal static class Program
    {
        public static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--console")
            {
                Log.Console = true;
                using (Agent agent = new Agent())
                {
                    agent.Start();
                    System.Console.WriteLine("Running. Press Enter to stop.");
                    System.Console.ReadLine();
                }
                return 0;
            }
            if (args.Length > 0 && args[0] == "--version")
            {
                System.Console.WriteLine(AgentInfo.Version);
                return 0;
            }
            ServiceBase.Run(new AgentService());
            return 0;
        }
    }
}
