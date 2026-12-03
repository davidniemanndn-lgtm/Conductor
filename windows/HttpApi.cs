// Conductor Agent - HTTP API on http.sys (HttpListener).
//
// Every request and response is signed with HMAC-SHA256 using the shared key. The traffic is
// NOT encrypted; the signature only proves who sent it and that it was not changed.
//
// Request headers:
//   X-Conductor-Timestamp: unix seconds (must be within +-300 s of the agent clock)
//   X-Conductor-Nonce:     16..64 chars [A-Za-z0-9_-], never reused
//   X-Conductor-Signature: hex(HMAC(key, METHOD \n PATH \n TIMESTAMP \n NONCE \n hex(SHA256(body))))
// Response header:
//   X-Conductor-Signature: hex(HMAC(key, "response" \n NONCE \n STATUS \n hex(SHA256(body))))
//
// C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace Conductor
{
    internal sealed class HttpApi
    {
        public const int MaxClockSkewSeconds = 300;
        private const int MaxBodyBytes = 64 * 1024;

        private readonly AgentConfig config;
        private readonly SystemInfo info;
        private readonly HelperPipe pipe;
        private readonly Power power;
        private readonly byte[] keyBytes;
        private readonly HttpListener listener = new HttpListener();
        private readonly Dictionary<string, DateTime> nonces = new Dictionary<string, DateTime>();
        private Thread thread;
        private volatile bool running;

        public HttpApi(AgentConfig config, SystemInfo info, HelperPipe pipe, Power power)
        {
            this.config = config;
            this.info = info;
            this.pipe = pipe;
            this.power = power;
            keyBytes = Encoding.UTF8.GetBytes(config.Key);
        }

        public void Start()
        {
            listener.Prefixes.Add("http://+:" + config.Port + "/");
            listener.IgnoreWriteExceptions = true;
            listener.Start();
            running = true;
            thread = new Thread(Loop);
            thread.IsBackground = true;
            thread.Name = "HttpApi";
            thread.Start();
        }

        public void Stop()
        {
            running = false;
            try
            {
                listener.Stop();
                listener.Close();
            }
            catch
            {
            }
        }

        private void Loop()
        {
            while (running)
            {
                HttpListenerContext ctx;
                try
                {
                    ctx = listener.GetContext();
                }
                catch (Exception ex)
                {
                    if (running) Log.Error("HTTP accept", ex);
                    continue;
                }
                ThreadPool.QueueUserWorkItem(delegate { Handle(ctx); });
            }
        }

        // ---- Request handling ----

        private void Handle(HttpListenerContext ctx)
        {
            string nonce = null;
            try
            {
                HttpListenerRequest req = ctx.Request;
                string path = req.Url.AbsolutePath;

                if (req.HttpMethod == "GET" && path == "/")
                {
                    // Unsigned hello, useful to check port and firewall from a browser.
                    byte[] hello = Encoding.UTF8.GetBytes("Conductor Agent " + AgentInfo.Version + "\n");
                    ctx.Response.ContentType = "text/plain; charset=utf-8";
                    ctx.Response.OutputStream.Write(hello, 0, hello.Length);
                    ctx.Response.Close();
                    return;
                }

                byte[] body = ReadBody(req);
                if (body == null)
                {
                    Respond(ctx, 413, Error("body_too_large"), null);
                    return;
                }

                nonce = req.Headers["X-Conductor-Nonce"];
                string authError = Verify(req.HttpMethod, req.Url.PathAndQuery,
                    req.Headers["X-Conductor-Timestamp"], nonce, req.Headers["X-Conductor-Signature"], body);
                if (authError != null)
                {
                    Log.Warn("Rejected request from " + req.RemoteEndPoint + ": " + authError);
                    Dictionary<string, object> e = Error(authError);
                    e["server_time"] = UnixNow();
                    Respond(ctx, 401, e, IsValidNonce(nonce) ? nonce : null);
                    return;
                }

                if (req.HttpMethod == "GET" && path == "/api/v1/status")
                {
                    Respond(ctx, 200, BuildStatus(), nonce);
                }
                else if (req.HttpMethod == "POST" && path == "/api/v1/power")
                {
                    HandlePower(ctx, body, nonce);
                }
                else
                {
                    Respond(ctx, 404, Error("not_found"), nonce);
                }
            }
            catch (Exception ex)
            {
                Log.Error("HTTP request failed", ex);
                try
                {
                    Dictionary<string, object> e = Error("internal");
                    e["message"] = ex.Message;
                    Respond(ctx, 500, e, IsValidNonce(nonce) ? nonce : null);
                }
                catch
                {
                }
            }
        }

        private void HandlePower(HttpListenerContext ctx, byte[] body, string nonce)
        {
            JavaScriptSerializer json = new JavaScriptSerializer();
            Dictionary<string, object> req;
            try
            {
                req = json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(body));
            }
            catch (Exception)
            {
                Respond(ctx, 400, Error("invalid_json"), nonce);
                return;
            }
            if (req == null)
            {
                Respond(ctx, 400, Error("invalid_json"), nonce);
                return;
            }
            string action = Get(req, "action") as string;
            int delay = ToInt(Get(req, "delay"), 0);
            string message = Get(req, "message") as string;
            bool force = Get(req, "force") is bool && (bool)Get(req, "force");

            if (action == "shutdown" || action == "restart")
            {
                power.Schedule(action == "restart", delay, message, force);
            }
            else if (action == "abort")
            {
                power.Abort();
            }
            else
            {
                Respond(ctx, 400, Error("invalid_action"), nonce);
                return;
            }
            Dictionary<string, object> result = new Dictionary<string, object>();
            result["ok"] = true;
            result["shutdown"] = power.State();
            Respond(ctx, 200, result, nonce);
        }

        // ---- Status document ----

        private Dictionary<string, object> BuildStatus()
        {
            Dictionary<string, object> s = new Dictionary<string, object>();

            Dictionary<string, object> agent = new Dictionary<string, object>();
            agent["version"] = AgentInfo.Version;
            agent["machine_id"] = info.MachineId;
            agent["hostname"] = Environment.MachineName;
            agent["started"] = info.StartedUtc;
            s["agent"] = agent;

            s["time"] = SystemInfo.Iso(DateTime.UtcNow);
            s["os"] = info.OperatingSystem();
            long uptime = info.UptimeSeconds;
            s["uptime_seconds"] = uptime;
            s["boot_time"] = SystemInfo.Iso(DateTime.UtcNow.AddSeconds(-uptime));
            s["cpu_percent"] = info.CpuPercent;
            s["memory"] = info.Memory();
            s["disks"] = info.Disks();
            s["network"] = info.Network();

            Dictionary<int, HelperReport> reports = pipe.Reports();
            List<SessionInfo> sessions = info.Sessions();
            List<object> sessionList = new List<object>();
            List<object> windows = new List<object>();
            int remoteSessions = 0;
            foreach (SessionInfo si in sessions)
            {
                HelperReport report;
                reports.TryGetValue(si.Id, out report);
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["id"] = si.Id;
                d["user"] = si.User;
                d["domain"] = si.Domain;
                d["state"] = si.State;
                d["station"] = si.Station;
                d["remote"] = si.Remote;
                d["locked"] = si.Locked;
                d["idle_seconds"] = report != null && report.IdleSeconds.HasValue ? report.IdleSeconds : si.IdleSeconds;
                d["logon_time"] = si.LogonTime;
                d["helper"] = report != null;
                sessionList.Add(d);
                if (si.Remote && si.State == "active") remoteSessions++;

                if (report != null && report.Windows != null)
                {
                    foreach (object o in report.Windows)
                    {
                        Dictionary<string, object> w = o as Dictionary<string, object>;
                        if (w == null) continue;
                        Dictionary<string, object> copy = new Dictionary<string, object>(w);
                        copy["session"] = si.Id;
                        copy["user"] = si.User;
                        windows.Add(copy);
                    }
                }
            }
            s["sessions"] = sessionList;
            s["windows"] = windows;
            s["processes"] = info.Processes();

            Dictionary<string, object> rdp = new Dictionary<string, object>();
            rdp["enabled"] = info.RdpEnabled();
            rdp["active_sessions"] = remoteSessions;
            s["rdp"] = rdp;

            s["shutdown"] = power.State();
            return s;
        }

        // ---- Authentication ----

        private string Verify(string method, string pathAndQuery, string timestamp, string nonce, string signature, byte[] body)
        {
            if (string.IsNullOrEmpty(timestamp) || string.IsNullOrEmpty(nonce) || string.IsNullOrEmpty(signature))
            {
                return "missing_signature";
            }
            long ts;
            if (!long.TryParse(timestamp, out ts)) return "invalid_timestamp";
            if (!IsValidNonce(nonce)) return "invalid_nonce";

            string canonical = method + "\n" + pathAndQuery + "\n" + timestamp + "\n" + nonce + "\n" + Sha256Hex(body);
            if (!FixedTimeEquals(Sign(canonical), signature.ToLowerInvariant())) return "invalid_signature";

            // Only checked after the signature so that strangers learn nothing about the clock.
            if (Math.Abs(UnixNow() - ts) > MaxClockSkewSeconds) return "clock_skew";

            lock (nonces)
            {
                DateTime now = DateTime.UtcNow;
                if (nonces.Count > 1000)
                {
                    List<string> old = new List<string>();
                    foreach (KeyValuePair<string, DateTime> kv in nonces)
                    {
                        if (now - kv.Value > TimeSpan.FromSeconds(2 * MaxClockSkewSeconds)) old.Add(kv.Key);
                    }
                    foreach (string k in old) nonces.Remove(k);
                }
                if (nonces.ContainsKey(nonce)) return "replayed_nonce";
                nonces[nonce] = now;
            }
            return null;
        }

        private static bool IsValidNonce(string nonce)
        {
            if (nonce == null || nonce.Length < 16 || nonce.Length > 64) return false;
            foreach (char c in nonce)
            {
                bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
                if (!ok) return false;
            }
            return true;
        }

        private string Sign(string canonical)
        {
            using (HMACSHA256 h = new HMACSHA256(keyBytes))
            {
                return Hex(h.ComputeHash(Encoding.UTF8.GetBytes(canonical)));
            }
        }

        private static string Sha256Hex(byte[] data)
        {
            using (SHA256 sha = SHA256.Create())
            {
                return Hex(sha.ComputeHash(data));
            }
        }

        private static string Hex(byte[] data)
        {
            StringBuilder sb = new StringBuilder(data.Length * 2);
            foreach (byte b in data) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }

        private static bool FixedTimeEquals(string a, string b)
        {
            if (a.Length != b.Length) return false;
            int diff = 0;
            for (int i = 0; i < a.Length; i++) diff |= a[i] ^ b[i];
            return diff == 0;
        }

        private static long UnixNow()
        {
            return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        }

        // ---- Helpers ----

        private void Respond(HttpListenerContext ctx, int status, Dictionary<string, object> payload, string nonce)
        {
            JavaScriptSerializer json = new JavaScriptSerializer();
            json.MaxJsonLength = 16 * 1024 * 1024;
            byte[] body = Encoding.UTF8.GetBytes(json.Serialize(payload));
            HttpListenerResponse resp = ctx.Response;
            resp.StatusCode = status;
            resp.ContentType = "application/json; charset=utf-8";
            if (nonce != null)
            {
                resp.Headers["X-Conductor-Signature"] =
                    Sign("response\n" + nonce + "\n" + status + "\n" + Sha256Hex(body));
            }
            resp.ContentLength64 = body.Length;
            resp.OutputStream.Write(body, 0, body.Length);
            resp.Close();
        }

        private static byte[] ReadBody(HttpListenerRequest req)
        {
            if (!req.HasEntityBody) return new byte[0];
            if (req.ContentLength64 > MaxBodyBytes) return null;
            MemoryStream ms = new MemoryStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = req.InputStream.Read(buf, 0, buf.Length)) > 0)
            {
                ms.Write(buf, 0, n);
                if (ms.Length > MaxBodyBytes) return null;
            }
            return ms.ToArray();
        }

        private static Dictionary<string, object> Error(string code)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["error"] = code;
            return d;
        }

        private static object Get(Dictionary<string, object> d, string key)
        {
            object v;
            return d.TryGetValue(key, out v) ? v : null;
        }

        private static int ToInt(object value, int fallback)
        {
            if (value is int) return (int)value;
            if (value is long) return (int)Math.Min(int.MaxValue, Math.Max(int.MinValue, (long)value));
            if (value is decimal) return (int)(decimal)value;
            if (value is double) return (int)(double)value;
            return fallback;
        }
    }
}
