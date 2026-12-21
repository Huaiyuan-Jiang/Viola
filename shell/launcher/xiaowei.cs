// 小薇给别的 AI 软件（Claude Code、Codex 等）用的入口：别家配置里写的就是这个程序的绝对路径（headless/link.py entry）。
// 它放在一个固定的地方（%LOCALAPPDATA%\小薇\接入），不随小薇的版本换文件夹；同一文件夹里的「指向.txt」写着当前这一版的 Python 和程序文件夹，
// 小薇每次打开都会重写（headless/link.py write_pointer）。这里只照它起 `python -X utf8 -B -m headless mcp …`，标准输入输出原样交给它。
//   xiaowei.exe --from codex            MCP 服务（标准输入输出）
//   xiaowei.exe --from codex --probe    只看找不找得到小薇，打一行 JSON
//   xiaowei.exe cli <命令…>              等于 python -m headless <命令…>
// 控制台程序（标准输入输出是管道时不开窗口）。不改系统设置、不写注册表。由 headless/link.py ensure_stub 用 Windows 自带的 C# 编译器编出。
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

static class XiaoweiMcp
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo
    {
        public int cb; public string lpReserved, lpDesktop, lpTitle; public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcessW(string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit, uint flags, IntPtr env, string cwd, ref StartupInfo si, out ProcessInfo pi);
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int which);
    [DllImport("kernel32.dll")] static extern bool SetHandleInformation(IntPtr h, uint mask, uint flags);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr h, uint ms);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr h, out uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);

    static void Say(string words)
    {
        try { var w = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false)); w.WriteLine(words); w.Flush(); } catch { }
    }

    // 一个参数按 CommandLineToArgvW 的规矩加引号（Python 就是这样拆的）
    static string Quote(string a)
    {
        if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"', '\n', '\v' }) < 0) return a;
        var sb = new StringBuilder("\"");
        for (int i = 0; ; i++)
        {
            int slashes = 0;
            while (i < a.Length && a[i] == '\\') { slashes++; i++; }
            if (i == a.Length) { sb.Append('\\', slashes * 2); break; }
            if (a[i] == '"') sb.Append('\\', slashes * 2 + 1).Append('"');
            else sb.Append('\\', slashes).Append(a[i]);
        }
        return sb.Append('"').ToString();
    }

    static int Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory, py = null, root = null;
        try
        {
            foreach (string line in File.ReadAllLines(Path.Combine(dir, "指向.txt"), Encoding.UTF8))
            {
                int at = line.IndexOf('=');
                if (at <= 0) continue;
                string key = line.Substring(0, at).Trim(), value = line.Substring(at + 1).Trim();
                if (key == "python") py = value; else if (key == "root") root = value;
            }
        }
        catch { }
        if (py == null || root == null || !File.Exists(py) || !Directory.Exists(Path.Combine(root, "headless")))
        {
            Say("小薇没找到：先打开一次小薇（换了文件夹或刚更新完都要打开一次），再回来试。");
            return 1;
        }
        var argv = new List<string> { py, "-X", "utf8", "-B", "-m", "headless" };
        int from = 0;
        if (args.Length > 0 && args[0] == "cli") from = 1; else argv.Add("mcp");
        // 经入口的命令行（headless/cli.py entry_cli）：不收回答（报价的同意只给用户本人），交活时记下是别的 AI 做的
        if (from == 1) Environment.SetEnvironmentVariable("XIAOWEI_VIA_ENTRY", "cli");
        for (int i = from; i < args.Length; i++) argv.Add(args[i]);
        var cmd = new StringBuilder();
        foreach (string a in argv) { if (cmd.Length > 0) cmd.Append(' '); cmd.Append(Quote(a)); }
        var si = new StartupInfo();
        si.cb = Marshal.SizeOf(typeof(StartupInfo));
        si.dwFlags = 0x100;   // STARTF_USESTDHANDLES：标准输入输出原样交给 Python
        si.hStdInput = GetStdHandle(-10); si.hStdOutput = GetStdHandle(-11); si.hStdError = GetStdHandle(-12);
        foreach (IntPtr h in new[] { si.hStdInput, si.hStdOutput, si.hStdError }) if (h != IntPtr.Zero && h != new IntPtr(-1)) SetHandleInformation(h, 1, 1);
        ProcessInfo pi;
        if (!CreateProcessW(null, cmd, IntPtr.Zero, IntPtr.Zero, true, 0, IntPtr.Zero, root, ref si, out pi))
        {
            Say("小薇没能启动（错误 " + Marshal.GetLastWin32Error() + "）。先打开一次小薇再试。");
            return 1;
        }
        CloseHandle(pi.hThread);
        WaitForSingleObject(pi.hProcess, 0xFFFFFFFF);
        uint code;
        if (!GetExitCodeProcess(pi.hProcess, out code)) code = 1;
        CloseHandle(pi.hProcess);
        return (int)code;
    }
}
