// Conductor Agent - named pipes to ConductorHelper.exe, which runs in every interactive session.
//
//  * "ConductorHelper":    the helper connects every few seconds and sends a window report.
//  * "ConductorHelperCmd": the helper keeps one connection open; the service sends commands
//                          (e.g. take a screenshot) and reads one reply line per command.
//
// The session of a helper is always taken from the connecting process, never from what the
// helper claims. The helper in turn checks that the pipe server is ConductorAgent.exe from the
// install folder before it sends anything. C# 5 / .NET Framework 4, ASCII only.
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

    internal sealed class HelperConnection
    {
        public NamedPipeServerStream Pipe;
        public int Session;
        public string Version;
        public DateTime ConnectedUtc;
        public readonly object Lock = new object();
    }

    internal sealed class HelperPipe
    {
        public const string ReportPipeName = "ConductorHelper";
        public const string CommandPipeName = "ConductorHelperCmd";
        public static readonly TimeSpan ReportMaxAge = TimeSpan.FromSeconds(30);
        private const int MaxReportBytes = 512 * 1024;
        private const int MaxReplyBytes = 16 * 1024 * 1024;
        private const int ReportThreads = 4;
        private const int CommandThreads = 2;

        private readonly object sync = new object();
        private readonly Dictionary<int, HelperReport> reports = new Dictionary<int, HelperReport>();
        private readonly Dictionary<int, HelperConnection> connections = new Dictionary<int, HelperConnection>();
        private volatile bool running;
        private int commandId;

        public void Start()
        {
            running = true;
            for (int i = 0; i < ReportThreads; i++) StartThread("HelperReport" + i, ReportLoop);
            for (int i = 0; i < CommandThreads; i++) StartThread("HelperCmd" + i, CommandLoop);
        }

        private static void StartThread(string name, ThreadStart body)
        {
            Thread t = new Thread(body);
            t.IsBackground = true;
            t.Name = name;
            t.Start();
        }

        public void Stop()
        {
            running = false;
            lock (sync)
            {
                foreach (HelperConnection c in connections.Values) Close(c);
                connections.Clear();
            }
            // Unblock waiting servers by connecting once per instance.
            for (int i = 0; i < ReportThreads + CommandThreads; i++)
            {
                Poke(i < ReportThreads ? ReportPipeName : CommandPipeName);
            }
        }

        private static void Poke(string name)
        {
            try
            {
                using (NamedPipeClientStream c = new NamedPipeClientStream(".", name, PipeDirection.InOut))
                {
                    c.Connect(200);
                }
            }
            catch
            {
            }
        }

        // ---- Reports ----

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

        private void ReportLoop()
        {
            PipeSecurity security = CreateSecurity();
            while (running)
            {
                try
                {
                    using (NamedPipeServerStream server = new NamedPipeServerStream(ReportPipeName, PipeDirection.InOut,
                        NamedPipeServerStream.MaxAllowedServerInstances, PipeTransmissionMode.Byte,
                        PipeOptions.Asynchronous, 4096, 4096, security))
                    {
                        server.WaitForConnection();
                        if (!running) return;
                        HandleReport(server);
                    }
                }
                catch (Exception ex)
                {
                    if (running)
                    {
                        Log.Error("Helper report pipe", ex);
                        Thread.Sleep(1000);
                    }
                }
            }
        }

        private void HandleReport(NamedPipeServerStream server)
        {
            int session = ClientSession(server);
            if (session < 0) return;

            string line = ReadLine(server, 5000, MaxReportBytes);
            JavaScriptSerializer json = Serializer(MaxReportBytes);
            Dictionary<string, object> msg = json.Deserialize<Dictionary<string, object>>(line);

            HelperReport report = new HelperReport();
            report.Session = session;
            report.ReceivedUtc = DateTime.UtcNow;
            report.HelperVersion = Get(msg, "version") as string;
            object idle = Get(msg, "idle_seconds");
            if (idle is int && (int)idle >= 0) report.IdleSeconds = (int)idle;
            else if (idle is long && (long)idle >= 0) report.IdleSeconds = (long)idle;
            report.Windows = ToList(Get(msg, "windows"));

            lock (sync)
            {
                reports[session] = report;
            }
            WriteLine(server, "{\"ok\":true}");
        }

        // ---- Commands ----

        /// <summary>Sessions that currently have a command connection.</summary>
        public HashSet<int> CommandSessions()
        {
            lock (sync)
            {
                return new HashSet<int>(connections.Keys);
            }
        }

        /// <summary>Send a command to the helper of a session and wait for its reply.</summary>
        public Dictionary<string, object> Request(int session, Dictionary<string, object> command, int timeoutMs)
        {
            HelperConnection conn;
            lock (sync)
            {
                if (!connections.TryGetValue(session, out conn)) return null;
            }
            lock (conn.Lock)
            {
                int id = Interlocked.Increment(ref commandId);
                Dictionary<string, object> cmd = new Dictionary<string, object>(command);
                cmd["id"] = id;
                JavaScriptSerializer json = Serializer(MaxReplyBytes);
                try
                {
                    WriteLine(conn.Pipe, json.Serialize(cmd));
                    string line = ReadLine(conn.Pipe, timeoutMs, MaxReplyBytes);
                    Dictionary<string, object> reply = json.Deserialize<Dictionary<string, object>>(line);
                    object rid = Get(reply, "id");
                    if (!(rid is int) || (int)rid != id) throw new IOException("reply id mismatch");
                    return reply;
                }
                catch (Exception ex)
                {
                    Log.Warn("Helper in session " + session + " did not answer: " + ex.Message);
                    Drop(conn);
                    return null;
                }
            }
        }

        private void CommandLoop()
        {
            PipeSecurity security = CreateSecurity();
            while (running)
            {
                NamedPipeServerStream server = null;
                try
                {
                    server = new NamedPipeServerStream(CommandPipeName, PipeDirection.InOut,
                        NamedPipeServerStream.MaxAllowedServerInstances, PipeTransmissionMode.Byte,
                        PipeOptions.Asynchronous, 4096, 4096, security);
                    server.WaitForConnection();
                    if (!running)
                    {
                        server.Dispose();
                        return;
                    }
                    int session = ClientSession(server);
                    if (session < 0)
                    {
                        server.Dispose();
                        continue;
                    }
                    string hello = ReadLine(server, 5000, 4096);
                    Dictionary<string, object> msg = Serializer(4096).Deserialize<Dictionary<string, object>>(hello);

                    HelperConnection conn = new HelperConnection();
                    conn.Pipe = server;
                    conn.Session = session;
                    conn.Version = Get(msg, "version") as string;
                    conn.ConnectedUtc = DateTime.UtcNow;
                    WriteLine(server, "{\"ok\":true}");

                    HelperConnection old = null;
                    lock (sync)
                    {
                        connections.TryGetValue(session, out old);
                        connections[session] = conn;
                    }
                    if (old != null) Close(old);
                    server = null; // owned by the connection now
                }
                catch (Exception ex)
                {
                    if (server != null) server.Dispose();
                    if (running)
                    {
                        Log.Error("Helper command pipe", ex);
                        Thread.Sleep(1000);
                    }
                }
            }
        }

        private void Drop(HelperConnection conn)
        {
            lock (sync)
            {
                HelperConnection current;
                if (connections.TryGetValue(conn.Session, out current) && current == conn)
                {
                    connections.Remove(conn.Session);
                }
            }
            Close(conn);
        }

        private static void Close(HelperConnection conn)
        {
            try { conn.Pipe.Dispose(); }
            catch { }
        }

        // ---- Shared ----

        private static PipeSecurity CreateSecurity()
        {
            PipeSecurity ps = new PipeSecurity();
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                PipeAccessRights.FullControl, AccessControlType.Allow));
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null),
                PipeAccessRights.ReadWrite, AccessControlType.Allow));
            // Users may connect (read/write) but not create server instances.
            ps.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
                PipeAccessRights.ReadWrite, AccessControlType.Allow));
            return ps;
        }

        private static int ClientSession(NamedPipeServerStream server)
        {
            uint pid, session;
            if (!Native.GetNamedPipeClientProcessId(server.SafePipeHandle, out pid) ||
                !Native.ProcessIdToSessionId(pid, out session))
            {
                Log.Warn("Helper pipe: cannot identify client");
                return -1;
            }
            return (int)session;
        }

        private static JavaScriptSerializer Serializer(int max)
        {
            JavaScriptSerializer json = new JavaScriptSerializer();
            json.MaxJsonLength = max;
            return json;
        }

        private static void WriteLine(Stream s, string text)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(text + "\n");
            s.Write(bytes, 0, bytes.Length);
            s.Flush();
        }

        /// <summary>Read up to a newline with an overall timeout. Throws on timeout or end of stream.</summary>
        private static string ReadLine(Stream s, int timeoutMs, int maxBytes)
        {
            DateTime deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
            MemoryStream buf = new MemoryStream();
            byte[] chunk = new byte[65536];
            while (true)
            {
                int remaining = (int)(deadline - DateTime.UtcNow).TotalMilliseconds;
                if (remaining <= 0) throw new TimeoutException("pipe read timed out");
                IAsyncResult ar = s.BeginRead(chunk, 0, chunk.Length, null, null);
                if (!ar.AsyncWaitHandle.WaitOne(remaining))
                {
                    throw new TimeoutException("pipe read timed out");
                }
                int n = s.EndRead(ar);
                if (n <= 0) throw new EndOfStreamException("pipe closed");
                int nl = Array.IndexOf(chunk, (byte)'\n', 0, n);
                if (nl >= 0)
                {
                    buf.Write(chunk, 0, nl);
                    return Encoding.UTF8.GetString(buf.ToArray());
                }
                buf.Write(chunk, 0, n);
                if (buf.Length > maxBytes) throw new InvalidDataException("message too large");
            }
        }

        private static List<object> ToList(object value)
        {
            List<object> list = new List<object>();
            System.Collections.IEnumerable items = value as System.Collections.IEnumerable;
            if (items == null || value is string) return list;
            foreach (object o in items) list.Add(o);
            return list;
        }

        internal static object Get(Dictionary<string, object> d, string key)
        {
            object v;
            return d != null && d.TryGetValue(key, out v) ? v : null;
        }
    }
}
