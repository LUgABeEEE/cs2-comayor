# Launch Cities: Skylines II on a separate (hidden) desktop so it never takes
# focus from whatever is in the foreground. Prints the PID and desktop name.
#   pwsh -NoProfile -File launch_hidden.ps1 [-Width 1280] [-Height 720]
param(
    [int]$Width = 1280,
    [int]$Height = 720,
    [string]$DesktopName = 'DSH_CS2_BG',
    [string]$Exe = '',
    [string]$ArgLine = ''
)
if (-not $Exe) {
    if ($env:CS2_EXE) { $Exe = $env:CS2_EXE }
    elseif ($env:CS2_PATH) { $Exe = Join-Path $env:CS2_PATH 'Cities2.exe' }
    else { throw 'Set CS2_EXE (path to Cities2.exe) or CS2_PATH (game folder).' }
}
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.ComponentModel;

public static class HiddenDesktopLauncher
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFOW
    {
        public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION
    {
        public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId;
    }
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr CreateDesktopW(string name, IntPtr device, IntPtr devmode, int flags, uint access, IntPtr sa);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool CloseDesktop(IntPtr h);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CreateProcessW(string app, string cmd, IntPtr pa, IntPtr ta, bool inherit, uint flags, IntPtr env, string cwd, ref STARTUPINFOW si, out PROCESS_INFORMATION pi);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr h);

    public static int Launch(string exe, string args, string cwd, string desktop, int w, int h)
    {
        // GENERIC_ALL for the desktop so the game can create windows, read input, etc.
        IntPtr hd = CreateDesktopW(desktop, IntPtr.Zero, IntPtr.Zero, 0, 0x10000000, IntPtr.Zero);
        if (hd == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error(), "CreateDesktopW failed");
        // Desktop handle is intentionally kept open for the lifetime of this process.
        var si = new STARTUPINFOW();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFOW));
        si.lpDesktop = desktop;
        si.dwFlags = 0x00000001; // STARTF_USESHOWWINDOW
        si.wShowWindow = 1;      // SW_SHOWNORMAL on the hidden desktop
        string cmd = "\"" + exe + "\" " + args;
        PROCESS_INFORMATION pi;
        if (!CreateProcessW(exe, cmd, IntPtr.Zero, IntPtr.Zero, false, 0x00000200 /* CREATE_NEW_PROCESS_GROUP */, IntPtr.Zero, cwd, ref si, out pi))
            throw new Win32Exception(Marshal.GetLastWin32Error(), "CreateProcessW failed");
        CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
        return pi.dwProcessId;
    }
}
'@

if ($ArgLine) { $argsLine = $ArgLine } else { $argsLine = "-screen-fullscreen 0 -screen-width $Width -screen-height $Height" }
$pidOut = [HiddenDesktopLauncher]::Launch($Exe, $argsLine, (Split-Path -Parent $Exe), $DesktopName, $Width, $Height)
Write-Output "launched pid=$pidOut desktop=$DesktopName args=$argsLine"
