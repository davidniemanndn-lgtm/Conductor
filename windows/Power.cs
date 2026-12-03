// Conductor Agent - shutdown, restart and abort.
//
// Uses InitiateSystemShutdownEx so that a delay does NOT imply forcing applications closed
// (unlike shutdown.exe /t, which always implies /f).
//
// A shutdown can wait for programs: as long as one of the given processes runs in a user
// session, the shutdown is held back. Once they are all closed (or the maximum wait is over)
// the normal delayed shutdown starts. C# 5 / .NET Framework 4, ASCII only.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

namespace Conductor
{
    internal sealed class Power
    {
        public const int MaxDelaySeconds = 24 * 3600;
        public const int MaxWaitSeconds = 7 * 24 * 3600;
        private const int CheckIntervalMs = 5000;

        private readonly object sync = new object();
        private string pendingAction;          // "shutdown" | "restart" | null
        private string phase;                  // "waiting_for_programs" | "scheduled"
        private DateTime pendingAtUtc;
        private bool pendingForce;
        private int pendingDelay;
        private string pendingMessage;
        private List<string> waitFor = new List<string>();
        private List<string> stillRunning = new List<string>();
        private DateTime waitUntilUtc;         // DateTime.MaxValue = no limit
        private Timer waitTimer;

        public void Schedule(bool restart, int delaySeconds, string message, bool force,
            List<string> programs, int maxWaitSeconds)
        {
            if (delaySeconds < 0) delaySeconds = 0;
            if (delaySeconds > MaxDelaySeconds) delaySeconds = MaxDelaySeconds;
            if (maxWaitSeconds < 0) maxWaitSeconds = 0;
            if (maxWaitSeconds > MaxWaitSeconds) maxWaitSeconds = MaxWaitSeconds;
            if (message != null && message.Length > 500) message = message.Substring(0, 500);

            lock (sync)
            {
                CancelWaitLocked();
                pendingAction = restart ? "restart" : "shutdown";
                pendingForce = force;
                pendingDelay = delaySeconds;
                pendingMessage = message;
                waitFor = Normalize(programs);
                stillRunning = RunningAmong(waitFor);

                if (stillRunning.Count > 0)
                {
                    phase = "waiting_for_programs";
                    waitUntilUtc = maxWaitSeconds > 0 ? DateTime.UtcNow.AddSeconds(maxWaitSeconds) : DateTime.MaxValue;
                    waitTimer = new Timer(delegate { CheckWait(); }, null, CheckIntervalMs, CheckIntervalMs);
                    Log.Info("Holding " + pendingAction + " until closed: " + string.Join(", ", stillRunning.ToArray()));
                    return;
                }
                InitiateLocked();
            }
        }

        public void Abort()
        {
            lock (sync)
            {
                bool wasWaiting = waitTimer != null;
                CancelWaitLocked();
                EnablePrivilege("SeShutdownPrivilege");
                bool ok = Native.AbortSystemShutdown(null);
                int err = Marshal.GetLastWin32Error();
                pendingAction = null;
                phase = null;
                // ERROR_NO_SHUTDOWN_IN_PROGRESS (1116) is not an error for the caller.
                if (!ok && err != 1116 && !wasWaiting)
                {
                    throw new Win32Exception(err);
                }
                Log.Info("Shutdown aborted");
            }
        }

        public Dictionary<string, object> State()
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            lock (sync)
            {
                // Shutdowns started elsewhere are not visible here; ours expire after their deadline.
                if (pendingAction != null && phase == "scheduled" && DateTime.UtcNow > pendingAtUtc.AddMinutes(10))
                {
                    pendingAction = null;
                    phase = null;
                }
                bool waiting = pendingAction != null && phase == "waiting_for_programs";
                d["pending"] = pendingAction != null;
                d["action"] = pendingAction;
                d["phase"] = phase;
                d["at"] = pendingAction != null && !waiting ? SystemInfo.Iso(pendingAtUtc) : null;
                d["force"] = pendingAction != null && pendingForce;
                d["waiting_for"] = waiting ? new List<string>(stillRunning) : new List<string>();
                d["wait_until"] = waiting && waitUntilUtc != DateTime.MaxValue ? SystemInfo.Iso(waitUntilUtc) : null;
            }
            return d;
        }

        private void CheckWait()
        {
            lock (sync)
            {
                if (waitTimer == null || pendingAction == null) return;
                try
                {
                    stillRunning = RunningAmong(waitFor);
                    bool timeUp = DateTime.UtcNow >= waitUntilUtc;
                    if (stillRunning.Count > 0 && !timeUp) return;
                    if (timeUp && stillRunning.Count > 0)
                    {
                        Log.Info("Maximum wait over, still running: " + string.Join(", ", stillRunning.ToArray()));
                    }
                    CancelWaitLocked();
                    InitiateLocked();
                }
                catch (Exception ex)
                {
                    Log.Error("Delayed " + pendingAction + " failed", ex);
                    CancelWaitLocked();
                    pendingAction = null;
                    phase = null;
                }
            }
        }

        private void InitiateLocked()
        {
            EnablePrivilege("SeShutdownPrivilege");
            if (!Native.InitiateSystemShutdownEx(null, pendingMessage, (uint)pendingDelay, pendingForce,
                pendingAction == "restart",
                Native.SHTDN_REASON_MAJOR_OTHER | Native.SHTDN_REASON_MINOR_OTHER | Native.SHTDN_REASON_FLAG_PLANNED))
            {
                int err = Marshal.GetLastWin32Error();
                pendingAction = null;
                phase = null;
                throw new Win32Exception(err);
            }
            phase = "scheduled";
            pendingAtUtc = DateTime.UtcNow.AddSeconds(pendingDelay);
            stillRunning = new List<string>();
            Log.Info("Scheduled " + pendingAction + " in " + pendingDelay + " s (force=" + pendingForce + ")");
        }

        private void CancelWaitLocked()
        {
            if (waitTimer != null)
            {
                waitTimer.Dispose();
                waitTimer = null;
            }
        }

        private static List<string> Normalize(List<string> names)
        {
            List<string> result = new List<string>();
            if (names == null) return result;
            foreach (string n in names)
            {
                if (n == null) continue;
                string s = n.Trim().ToLowerInvariant();
                if (s.EndsWith(".exe")) s = s.Substring(0, s.Length - 4);
                if (s.Length > 0 && !result.Contains(s)) result.Add(s);
                if (result.Count >= 50) break;
            }
            return result;
        }

        /// <summary>Which of the given process names run in a user session (not session 0).</summary>
        public static List<string> RunningAmong(List<string> names)
        {
            List<string> running = new List<string>();
            if (names.Count == 0) return running;
            foreach (Process p in Process.GetProcesses())
            {
                try
                {
                    if (p.SessionId == 0) continue;
                    string n = p.ProcessName.ToLowerInvariant();
                    if (names.Contains(n) && !running.Contains(n)) running.Add(n);
                }
                catch
                {
                }
                finally
                {
                    p.Dispose();
                }
            }
            return running;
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
