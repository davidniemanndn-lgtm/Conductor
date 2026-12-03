// Conductor Agent - shutdown, restart and abort.
// Uses InitiateSystemShutdownEx so that a delay does NOT imply forcing applications closed
// (unlike shutdown.exe /t, which always implies /f). C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;

namespace Conductor
{
    internal sealed class Power
    {
        public const int MaxDelaySeconds = 24 * 3600;

        private readonly object sync = new object();
        private string pendingAction;
        private DateTime pendingAtUtc;
        private bool pendingForce;

        public void Schedule(bool restart, int delaySeconds, string message, bool force)
        {
            if (delaySeconds < 0) delaySeconds = 0;
            if (delaySeconds > MaxDelaySeconds) delaySeconds = MaxDelaySeconds;
            if (message != null && message.Length > 500) message = message.Substring(0, 500);
            lock (sync)
            {
                EnablePrivilege("SeShutdownPrivilege");
                if (!Native.InitiateSystemShutdownEx(null, message, (uint)delaySeconds, force, restart,
                    Native.SHTDN_REASON_MAJOR_OTHER | Native.SHTDN_REASON_MINOR_OTHER | Native.SHTDN_REASON_FLAG_PLANNED))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                }
                pendingAction = restart ? "restart" : "shutdown";
                pendingAtUtc = DateTime.UtcNow.AddSeconds(delaySeconds);
                pendingForce = force;
                Log.Info("Scheduled " + pendingAction + " in " + delaySeconds + " s (force=" + force + ")");
            }
        }

        public void Abort()
        {
            lock (sync)
            {
                EnablePrivilege("SeShutdownPrivilege");
                bool ok = Native.AbortSystemShutdown(null);
                int err = Marshal.GetLastWin32Error();
                pendingAction = null;
                // ERROR_NO_SHUTDOWN_IN_PROGRESS (1116) is not an error for the caller.
                if (!ok && err != 1116)
                {
                    throw new Win32Exception(err);
                }
                Log.Info("Shutdown aborted (was pending: " + ok + ")");
            }
        }

        public Dictionary<string, object> State()
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            lock (sync)
            {
                // Shutdowns started elsewhere are not visible here; ours expire after their deadline.
                if (pendingAction != null && DateTime.UtcNow > pendingAtUtc.AddMinutes(10))
                {
                    pendingAction = null;
                }
                d["pending"] = pendingAction != null;
                d["action"] = pendingAction;
                d["at"] = pendingAction == null ? null : SystemInfo.Iso(pendingAtUtc);
                d["force"] = pendingAction != null && pendingForce;
            }
            return d;
        }

        private static void EnablePrivilege(string name)
        {
            IntPtr token;
            if (!Native.OpenProcessToken(Native.GetCurrentProcess(),
                Native.TOKEN_ADJUST_PRIVILEGES | Native.TOKEN_QUERY, out token))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            try
            {
                Native.TOKEN_PRIVILEGES tp = new Native.TOKEN_PRIVILEGES();
                tp.PrivilegeCount = 1;
                tp.Attributes = Native.SE_PRIVILEGE_ENABLED;
                if (!Native.LookupPrivilegeValue(null, name, out tp.Luid))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                }
                if (!Native.AdjustTokenPrivileges(token, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                }
            }
            finally
            {
                Native.CloseHandle(token);
            }
        }
    }
}
