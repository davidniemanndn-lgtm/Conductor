// Conductor Agent - named pipe server that receives window reports from ConductorHelper.exe,
// which runs in every interactive user session. The session of a report is taken from the
// connecting process, never from the report itself. C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace Conductor
{
    internal sealed class HelperReport
    {
        public int Session;
        public DateTime ReceivedUtc;
        public string HelperVersion;
        public long? IdleSeconds;
        public List<object> Windows;
    }

    internal sealed class HelperPipe
    {
        public const string PipeName = "ConductorHelper";
        public static readonly TimeSpan ReportMaxAge = TimeSpan.FromSeconds(30);
        private const int MaxMessageBytes = 512 * 1024;
        private const int Instances = 4;

        private readonly object sync = new object();
        private readonly Dictionary<int, HelperReport> reports = new Dictionary<int, HelperReport>();
        private volatile bool running;
        private readonly List<Thread> threads = new List<Thread>();

        public void Start()
        {
            running = true;
            for (int i = 0; i < Instances; i++)
            {
                Thread t = new Thread(Loop);
                t.IsBackground = true;
                t.Name = "HelperPipe" + i;
                t.Start();
                threads.Add(t);
            }
        }

        public void Stop()
        {
            running = false;
            // Unblock waiting servers by connecting once per instance.
            for (int i = 0; i < Instances; i++)
            {
                try
                {
                    using (NamedPipeClientStream c = new NamedPipeClientStream(".", PipeName, PipeDirection.InOut))
                    {
                        c.Connect(200);
                    }
                }
                catch
                {
                }
            }
        }

        /// <summary>Current reports, keyed by session id. Stale reports are dropped.</summary>
        public Dictionary<int, HelperReport> Reports()
        {
            Dictionary<int, HelperReport> copy = new Dictionary<int, HelperReport>();
            lock (sync)
            {
                DateTime now = DateTime.UtcNow;
                List<int> stale = new List<int>();
                foreach (KeyValuePair<int, HelperReport> kv in reports)
                {
                    if (now - kv.Value.ReceivedUtc > ReportMaxAge) stale.Add(kv.Key);
                    else copy[kv.Key] = kv.Value;
                }
                foreach (int s in stale) reports.Remove(s);
            }
            return copy;
        }

        private static PipeSecurity CreateSecurity()
        {
            PipeSecurity ps = new PipeSecurity();
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                PipeAccessRights.FullControl, AccessControlType.Allow));
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
                PipeAccessRights.ReadWrite, AccessControlType.Allow));
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
                PipeAccessRights.ReadWrite, AccessControlType.Allow));
            return ps;
        }

        private void Loop()
        {
            PipeSecurity security = CreateSecurity();
            while (running)
            {
                try
                {
                    using (NamedPipeServerStream server = new NamedPipeServerStream(PipeName, PipeDirection.InOut,
                        NamedPipeServerStream.MaxAllowedServerInstances, PipeTransmissionMode.Byte,
                        PipeOptions.None, 4096, 4096, security))
                    {
                        server.WaitForConnection();
                        if (!running) return;
                        Handle(server);
                    }
                }
                catch (Exception ex)
                {
                    if (running)
                    {
                        Log.Error("Helper pipe", ex);
                        Thread.Sleep(1000);
                    }
                }
            }
        }

        private void Handle(NamedPipeServerStream server)
        {
            uint pid, session;
            if (!Native.GetNamedPipeClientProcessId(server.SafePipeHandle, out pid) ||
                !Native.ProcessIdToSessionId(pid, out session))
            {
                Log.Warn("Helper pipe: cannot identify client");
                return;
            }

            string line = ReadLine(server);
            if (line == null) return;

            JavaScriptSerializer json = new JavaScriptSerializer();
            json.MaxJsonLength = MaxMessageBytes;
            Dictionary<string, object> msg = json.Deserialize<Dictionary<string, object>>(line);

            HelperReport report = new HelperReport();
            report.Session = (int)session;
            report.ReceivedUtc = DateTime.UtcNow;
            report.HelperVersion = Get(msg, "version") as string;
            object idle = Get(msg, "idle_seconds");
            if (idle is int) report.IdleSeconds = (int)idle;
            else if (idle is long) report.IdleSeconds = (long)idle;
            ArrayListToList(Get(msg, "windows"), out report.Windows);

            lock (sync)
            {
                reports[report.Session] = report;
            }

            // Reply. Reserved for commands to the helper (e.g. confirming approved dialogs).
            Dictionary<string, object> reply = new Dictionary<string, object>();
            reply["ok"] = true;
            reply["commands"] = new List<object>();
            byte[] bytes = Encoding.UTF8.GetBytes(json.Serialize(reply) + "\n");
            server.Write(bytes, 0, bytes.Length);
            server.Flush();
            try
            {
                server.WaitForPipeDrain();
            }
            catch (IOException)
            {
            }
        }

        private static void ArrayListToList(object value, out List<object> list)
        {
            list = new List<object>();
            System.Collections.IEnumerable items = value as System.Collections.IEnumerable;
            if (items == null || value is string) return;
            foreach (object o in items) list.Add(o);
        }

        private static object Get(Dictionary<string, object> d, string key)
        {
            object v;
            return d != null && d.TryGetValue(key, out v) ? v : null;
        }

        private static string ReadLine(Stream s)
        {
            MemoryStream buf = new MemoryStream();
            byte[] one = new byte[4096];
            while (buf.Length < MaxMessageBytes)
            {
                int n = s.Read(one, 0, one.Length);
                if (n <= 0) break;
                int nl = Array.IndexOf(one, (byte)'\n', 0, n);
                if (nl >= 0)
                {
                    buf.Write(one, 0, nl);
                    return Encoding.UTF8.GetString(buf.ToArray());
                }
                buf.Write(one, 0, n);
            }
            return buf.Length > 0 && buf.Length < MaxMessageBytes ? Encoding.UTF8.GetString(buf.ToArray()) : null;
        }
    }
}
