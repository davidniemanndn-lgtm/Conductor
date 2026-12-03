// Conductor Agent - collects system state: sessions, CPU, memory, disks, network, processes.
// C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32;

namespace Conductor
{
    internal sealed class SessionInfo
    {
        public int Id;
        public string User;
        public string Domain;
        public string State;
        public string Station;
        public bool Remote;
        public bool? Locked;
        public long? IdleSeconds;
        public string LogonTime;
    }

    internal sealed class SystemInfo
    {
        private readonly DateTime startedUtc = DateTime.UtcNow;
        private Timer cpuTimer;
        private long lastIdle, lastKernel, lastUser;
        private volatile int cpuPercentTimes10 = -1;
        private string machineId;

        public void Start()
        {
            SampleCpu();
            cpuTimer = new Timer(delegate { SampleCpu(); }, null, 2000, 2000);
        }

        public void Stop()
        {
            if (cpuTimer != null) cpuTimer.Dispose();
        }

        private void SampleCpu()
        {
            try
            {
                long idle, kernel, user;
                if (!Native.GetSystemTimes(out idle, out kernel, out user)) return;
                long dIdle = idle - lastIdle;
                long dTotal = (kernel - lastKernel) + (user - lastUser);
                bool first = lastKernel == 0;
                lastIdle = idle;
                lastKernel = kernel;
                lastUser = user;
                if (!first && dTotal > 0)
                {
                    double pct = 100.0 * (dTotal - dIdle) / dTotal;
                    if (pct < 0) pct = 0;
                    if (pct > 100) pct = 100;
                    cpuPercentTimes10 = (int)Math.Round(pct * 10);
                }
            }
            catch (Exception ex)
            {
                Log.Error("CPU sample failed", ex);
            }
        }

        public double? CpuPercent
        {
            get
            {
                int v = cpuPercentTimes10;
                if (v < 0) return null;
                return v / 10.0;
            }
        }

        public string StartedUtc
        {
            get { return Iso(startedUtc); }
        }

        public static string Iso(DateTime utc)
        {
            return utc.ToString("yyyy-MM-ddTHH:mm:ssZ");
        }

        public string MachineId
        {
            get
            {
                if (machineId == null)
                {
                    string id = null;
                    try
                    {
                        using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                        using (RegistryKey key = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Cryptography"))
                        {
                            if (key != null) id = key.GetValue("MachineGuid") as string;
                        }
                    }
                    catch (Exception ex)
                    {
                        Log.Error("MachineGuid not readable", ex);
                    }
                    machineId = string.IsNullOrEmpty(id) ? Environment.MachineName.ToLowerInvariant() : id.ToLowerInvariant();
                }
                return machineId;
            }
        }

        // ---- Uptime ----

        public long UptimeSeconds
        {
            get { return (long)(Native.GetTickCount64() / 1000UL); }
        }

        // ---- Operating system ----

        public Dictionary<string, object> OperatingSystem()
        {
            Dictionary<string, object> os = new Dictionary<string, object>();
            string name = "Windows";
            string display = null;
            string build = null;
            int ubr = -1;
            try
            {
                using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey key = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
                {
                    if (key != null)
                    {
                        name = (key.GetValue("ProductName") as string) ?? name;
                        display = key.GetValue("DisplayVersion") as string;
                        build = key.GetValue("CurrentBuildNumber") as string;
                        object u = key.GetValue("UBR");
                        if (u is int) ubr = (int)u;
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("OS info not readable", ex);
            }
            int buildNo;
            // Windows 11 still reports "Windows 10" in ProductName.
            if (build != null && int.TryParse(build, out buildNo) && buildNo >= 22000 && name.StartsWith("Windows 10"))
            {
                name = "Windows 11" + name.Substring("Windows 10".Length);
            }
            os["name"] = name;
            os["version"] = display;
            os["build"] = build == null ? null : (ubr >= 0 ? build + "." + ubr : build);
            return os;
        }

        // ---- Memory ----

        public Dictionary<string, object> Memory()
        {
            Native.MEMORYSTATUSEX m = new Native.MEMORYSTATUSEX();
            m.dwLength = Marshal.SizeOf(typeof(Native.MEMORYSTATUSEX));
            if (!Native.GlobalMemoryStatusEx(ref m)) return null;
            Dictionary<string, object> d = new Dictionary<string, object>();
            ulong used = m.ullTotalPhys - m.ullAvailPhys;
            d["total"] = (long)m.ullTotalPhys;
            d["used"] = (long)used;
            d["percent"] = m.ullTotalPhys == 0 ? 0.0 : Math.Round(100.0 * used / m.ullTotalPhys, 1);
            return d;
        }

        // ---- Disks ----

        public List<object> Disks()
        {
            List<object> list = new List<object>();
            foreach (DriveInfo drive in DriveInfo.GetDrives())
            {
                try
                {
                    if (drive.DriveType != DriveType.Fixed || !drive.IsReady) continue;
                    Dictionary<string, object> d = new Dictionary<string, object>();
                    long total = drive.TotalSize;
                    long free = drive.TotalFreeSpace;
                    d["name"] = drive.Name.TrimEnd('\\');
                    d["label"] = drive.VolumeLabel;
                    d["total"] = total;
                    d["free"] = free;
                    d["percent"] = total == 0 ? 0.0 : Math.Round(100.0 * (total - free) / total, 1);
                    list.Add(d);
                }
                catch (Exception ex)
                {
                    Log.Warn("Drive " + drive.Name + " skipped: " + ex.Message);
                }
            }
            return list;
        }

        // ---- Network ----

        public List<object> Network()
        {
            List<object> list = new List<object>();
            foreach (NetworkInterface nic in NetworkInterface.GetAllNetworkInterfaces())
            {
                try
                {
                    if (nic.OperationalStatus != OperationalStatus.Up) continue;
                    if (nic.NetworkInterfaceType == NetworkInterfaceType.Loopback ||
                        nic.NetworkInterfaceType == NetworkInterfaceType.Tunnel) continue;
                    byte[] mac = nic.GetPhysicalAddress().GetAddressBytes();
                    if (mac.Length != 6) continue;
                    List<object> ips = new List<object>();
                    foreach (UnicastIPAddressInformation ip in nic.GetIPProperties().UnicastAddresses)
                    {
                        if (ip.Address.AddressFamily == AddressFamily.InterNetwork)
                        {
                            ips.Add(ip.Address.ToString());
                        }
                    }
                    if (ips.Count == 0) continue;
                    Dictionary<string, object> d = new Dictionary<string, object>();
                    d["name"] = nic.Name;
                    d["mac"] = string.Format("{0:x2}:{1:x2}:{2:x2}:{3:x2}:{4:x2}:{5:x2}",
                        mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
                    d["ipv4"] = ips;
                    d["speed"] = nic.Speed;
                    d["wireless"] = nic.NetworkInterfaceType == NetworkInterfaceType.Wireless80211;
                    list.Add(d);
                }
                catch (Exception ex)
                {
                    Log.Warn("NIC skipped: " + ex.Message);
                }
            }
            return list;
        }

        // ---- Remote Desktop ----

        public bool RdpEnabled()
        {
            try
            {
                using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey key = hklm.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Terminal Server"))
                {
                    if (key == null) return false;
                    object deny = key.GetValue("fDenyTSConnections");
                    return deny is int && (int)deny == 0;
                }
            }
            catch (Exception ex)
            {
                Log.Error("RDP state not readable", ex);
                return false;
            }
        }

        // ---- Sessions ----

        private static readonly string[] StateNames =
        {
            "active", "connected", "connect_query", "shadow", "disconnected", "idle", "listen", "reset", "down", "init"
        };

        public List<SessionInfo> Sessions()
        {
            List<SessionInfo> result = new List<SessionInfo>();
            IntPtr buffer;
            int count;
            if (!Native.WTSEnumerateSessions(Native.WTS_CURRENT_SERVER_HANDLE, 0, 1, out buffer, out count))
            {
                Log.Warn("WTSEnumerateSessions failed: " + Marshal.GetLastWin32Error());
                return result;
            }
            try
            {
                int size = Marshal.SizeOf(typeof(Native.WTS_SESSION_INFO));
                for (int i = 0; i < count; i++)
                {
                    Native.WTS_SESSION_INFO si = (Native.WTS_SESSION_INFO)Marshal.PtrToStructure(
                        new IntPtr(buffer.ToInt64() + i * size), typeof(Native.WTS_SESSION_INFO));
                    if (si.SessionId == 0) continue; // services session
                    string user = QueryString(si.SessionId, Native.WTSUserName);
                    if (string.IsNullOrEmpty(user)) continue; // no user logged on
                    SessionInfo s = new SessionInfo();
                    s.Id = si.SessionId;
                    s.User = user;
                    s.Domain = QueryString(si.SessionId, Native.WTSDomainName);
                    s.Station = Marshal.PtrToStringUni(si.pWinStationName);
                    s.State = si.State >= 0 && si.State < StateNames.Length ? StateNames[si.State] : "unknown";
                    s.Remote = QueryProtocol(si.SessionId) == 2;
                    FillEx(s);
                    result.Add(s);
                }
            }
            finally
            {
                Native.WTSFreeMemory(buffer);
            }
            return result;
        }

        private static string QueryString(int sessionId, int infoClass)
        {
            IntPtr buf;
            int bytes;
            if (!Native.WTSQuerySessionInformation(Native.WTS_CURRENT_SERVER_HANDLE, sessionId, infoClass, out buf, out bytes))
            {
                return null;
            }
            try
            {
                return Marshal.PtrToStringUni(buf);
            }
            finally
            {
                Native.WTSFreeMemory(buf);
            }
        }

        private static int QueryProtocol(int sessionId)
        {
            IntPtr buf;
            int bytes;
            if (!Native.WTSQuerySessionInformation(Native.WTS_CURRENT_SERVER_HANDLE, sessionId,
                Native.WTSClientProtocolType, out buf, out bytes))
            {
                return -1;
            }
            try
            {
                return Marshal.ReadInt16(buf);
            }
            finally
            {
                Native.WTSFreeMemory(buf);
            }
        }

        private static void FillEx(SessionInfo s)
        {
            IntPtr buf;
            int bytes;
            if (!Native.WTSQuerySessionInformation(Native.WTS_CURRENT_SERVER_HANDLE, s.Id, Native.WTSSessionInfoEx,
                out buf, out bytes))
            {
                return;
            }
            try
            {
                Native.WTSINFOEX ex = (Native.WTSINFOEX)Marshal.PtrToStructure(buf, typeof(Native.WTSINFOEX));
                if (ex.Level != 1) return;
                if (ex.Data.SessionFlags == Native.WTS_SESSIONSTATE_LOCK) s.Locked = true;
                else if (ex.Data.SessionFlags == Native.WTS_SESSIONSTATE_UNLOCK) s.Locked = false;
                if (ex.Data.LastInputTime > 0 && ex.Data.CurrentTime > ex.Data.LastInputTime)
                {
                    s.IdleSeconds = (ex.Data.CurrentTime - ex.Data.LastInputTime) / 10000000L;
                }
                if (ex.Data.LogonTime > 0)
                {
                    s.LogonTime = Iso(DateTime.FromFileTimeUtc(ex.Data.LogonTime));
                }
            }
            catch (Exception e)
            {
                Log.Warn("WTSSessionInfoEx failed for session " + s.Id + ": " + e.Message);
            }
            finally
            {
                Native.WTSFreeMemory(buf);
            }
        }

        // ---- Processes ----

        public List<object> Processes()
        {
            Dictionary<string, int> counts = new Dictionary<string, int>();
            Dictionary<string, object[]> keys = new Dictionary<string, object[]>();
            foreach (Process p in Process.GetProcesses())
            {
                try
                {
                    int session = p.SessionId;
                    if (session == 0) continue; // services and system processes
                    string name = p.ProcessName;
                    string k = session + "|" + name.ToLowerInvariant();
                    int c;
                    counts.TryGetValue(k, out c);
                    counts[k] = c + 1;
                    if (!keys.ContainsKey(k)) keys[k] = new object[] { name, session };
                }
                catch
                {
                    // Process exited meanwhile.
                }
                finally
                {
                    p.Dispose();
                }
            }
            List<object> list = new List<object>();
            foreach (KeyValuePair<string, int> kv in counts)
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["name"] = keys[kv.Key][0];
                d["session"] = keys[kv.Key][1];
                d["count"] = kv.Value;
                list.Add(d);
            }
            return list;
        }
    }
}
