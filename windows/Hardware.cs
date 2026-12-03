// Conductor Agent - hardware inventory (CPU, RAM, mainboard, BIOS, GPU, physical disks).
// Read once at start and then every few hours via WMI; never on the request path.
// C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.Management;
using System.Threading;

namespace Conductor
{
    internal sealed class Hardware
    {
        private static readonly TimeSpan Refresh = TimeSpan.FromHours(6);
        private readonly object sync = new object();
        private Dictionary<string, object> cached;
        private Timer timer;

        public void Start()
        {
            timer = new Timer(delegate { Collect(); }, null, 0, (long)Refresh.TotalMilliseconds);
        }

        public void Stop()
        {
            if (timer != null) timer.Dispose();
        }

        /// <summary>The last inventory, or null while the first one is still being read.</summary>
        public Dictionary<string, object> Inventory
        {
            get { lock (sync) { return cached; } }
        }

        private void Collect()
        {
            Dictionary<string, object> hw = new Dictionary<string, object>();
            hw["cpu"] = Safe("cpu", Cpu);
            hw["memory"] = Safe("memory", MemoryModules);
            hw["system"] = Safe("system", SystemModel);
            hw["board"] = Safe("board", Board);
            hw["bios"] = Safe("bios", Bios);
            hw["gpus"] = Safe("gpus", Gpus);
            hw["physical_disks"] = Safe("physical_disks", PhysicalDisks);
            lock (sync) { cached = hw; }
        }

        private delegate object Reader();

        private static object Safe(string name, Reader reader)
        {
            try
            {
                return reader();
            }
            catch (Exception ex)
            {
                Log.Warn("Hardware info '" + name + "' not available: " + ex.Message);
                return null;
            }
        }

        private static List<ManagementBaseObject> Query(string scope, string wql)
        {
            List<ManagementBaseObject> list = new List<ManagementBaseObject>();
            using (ManagementObjectSearcher s = new ManagementObjectSearcher(scope, wql))
            {
                s.Options.Timeout = TimeSpan.FromSeconds(20);
                foreach (ManagementBaseObject o in s.Get()) list.Add(o);
            }
            return list;
        }

        private static string Str(ManagementBaseObject o, string prop)
        {
            object v = o[prop];
            return v == null ? null : v.ToString().Trim();
        }

        private static long? Num(ManagementBaseObject o, string prop)
        {
            object v = o[prop];
            if (v == null) return null;
            try { return Convert.ToInt64(v); }
            catch { return null; }
        }

        private static object Cpu()
        {
            List<object> cpus = new List<object>();
            foreach (ManagementBaseObject o in Query(@"root\cimv2",
                "SELECT Name, Manufacturer, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed FROM Win32_Processor"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["name"] = Str(o, "Name");
                d["manufacturer"] = Str(o, "Manufacturer");
                d["cores"] = Num(o, "NumberOfCores");
                d["threads"] = Num(o, "NumberOfLogicalProcessors");
                d["max_mhz"] = Num(o, "MaxClockSpeed");
                cpus.Add(d);
            }
            return cpus;
        }

        private static object MemoryModules()
        {
            long total = 0;
            int modules = 0;
            long speed = 0;
            foreach (ManagementBaseObject o in Query(@"root\cimv2", "SELECT Capacity, Speed FROM Win32_PhysicalMemory"))
            {
                long? cap = Num(o, "Capacity");
                long? sp = Num(o, "Speed");
                if (cap.HasValue) total += cap.Value;
                if (sp.HasValue && sp.Value > speed) speed = sp.Value;
                modules++;
            }
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["total"] = total;
            d["modules"] = modules;
            d["speed_mhz"] = speed > 0 ? (object)speed : null;
            return d;
        }

        private static object SystemModel()
        {
            foreach (ManagementBaseObject o in Query(@"root\cimv2", "SELECT Manufacturer, Model FROM Win32_ComputerSystem"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["manufacturer"] = Str(o, "Manufacturer");
                d["model"] = Str(o, "Model");
                return d;
            }
            return null;
        }

        private static object Board()
        {
            foreach (ManagementBaseObject o in Query(@"root\cimv2", "SELECT Manufacturer, Product FROM Win32_BaseBoard"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["manufacturer"] = Str(o, "Manufacturer");
                d["product"] = Str(o, "Product");
                return d;
            }
            return null;
        }

        private static object Bios()
        {
            foreach (ManagementBaseObject o in Query(@"root\cimv2",
                "SELECT Manufacturer, SMBIOSBIOSVersion, ReleaseDate FROM Win32_BIOS"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["manufacturer"] = Str(o, "Manufacturer");
                d["version"] = Str(o, "SMBIOSBIOSVersion");
                string date = Str(o, "ReleaseDate");
                d["date"] = date != null && date.Length >= 8
                    ? date.Substring(0, 4) + "-" + date.Substring(4, 2) + "-" + date.Substring(6, 2)
                    : null;
                return d;
            }
            return null;
        }

        private static object Gpus()
        {
            List<object> list = new List<object>();
            foreach (ManagementBaseObject o in Query(@"root\cimv2", "SELECT Name, DriverVersion FROM Win32_VideoController"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["name"] = Str(o, "Name");
                d["driver"] = Str(o, "DriverVersion");
                list.Add(d);
            }
            return list;
        }

        private static readonly Dictionary<long, string> MediaTypes = new Dictionary<long, string>
        {
            { 3, "HDD" }, { 4, "SSD" }, { 5, "SCM" }
        };

        private static readonly Dictionary<long, string> Health = new Dictionary<long, string>
        {
            { 0, "healthy" }, { 1, "warning" }, { 2, "unhealthy" }
        };

        private static object PhysicalDisks()
        {
            List<object> list = new List<object>();
            try
            {
                foreach (ManagementBaseObject o in Query(@"root\Microsoft\Windows\Storage",
                    "SELECT FriendlyName, MediaType, BusType, Size, HealthStatus FROM MSFT_PhysicalDisk"))
                {
                    Dictionary<string, object> d = new Dictionary<string, object>();
                    d["model"] = Str(o, "FriendlyName");
                    long? media = Num(o, "MediaType");
                    long? bus = Num(o, "BusType");
                    long? health = Num(o, "HealthStatus");
                    string m;
                    d["type"] = media.HasValue && MediaTypes.TryGetValue(media.Value, out m) ? m : null;
                    d["nvme"] = bus.HasValue && bus.Value == 17;
                    d["size"] = Num(o, "Size");
                    string h;
                    d["health"] = health.HasValue && Health.TryGetValue(health.Value, out h) ? h : null;
                    list.Add(d);
                }
                return list;
            }
            catch (ManagementException)
            {
                // Storage namespace missing (very old systems): fall back to Win32_DiskDrive.
            }
            foreach (ManagementBaseObject o in Query(@"root\cimv2", "SELECT Model, Size FROM Win32_DiskDrive"))
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["model"] = Str(o, "Model");
                d["size"] = Num(o, "Size");
                list.Add(d);
            }
            return list;
        }
    }
}
