// 双击打开小薇的小程序（make_launcher.py 用 Windows 自带的 C# 编译器编成小薇.exe）。
// 它是图形程序：双击不会多出黑色命令行窗口。只做一件事：找到和自己放在一起的 shell 文件夹，用里面自带的 Electron 打开软件。
// 软件后台要 Python：发布包自带的那一份（runtime\python，tools/python_runtime.py 做的，带着插件要的库）在就用它；没有（从源码检出）才用用户自己的，
// 这时把它的文件夹放在交给 Electron 的 PATH 最前面，软件起的子进程、干活的 AI 敲的 python 都用它。只改交给 Electron 的那份环境，不改系统的 PATH。
// 路径都按这个小程序自己所在的位置算，不写死哪台电脑的路径；放在仓库根目录（旁边有 shell 文件夹）或 shell 文件夹里都行。
// 起 Electron 时不带任何「隐藏」的启动信息（UseShellExecute=false、不设 WindowStyle），
// 主窗口第一次显示时系统按正常显示处理（start.cjs 带 windowsHide 时窗口开出来是隐藏的）。
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("小薇")]
[assembly: System.Reflection.AssemblyProduct("小薇")]

static class Launcher
{
    const string Title = "小薇";
    const int CheckMs = 15000;   // 探 Python 最多等多久（见 CheckPython）

    // 不弹提示框的情形（测试时机器忙，弹框会一直等人去关）：
    // 1. 环境变量 CREATOR_LAUNCHER_QUIET=1（测试、自查）；2. 起它的一方要它隐藏（启动信息带 STARTF_USESHOWWINDOW 且 SW_HIDE，
    //    只有程序这样起它，资源管理器双击、开始菜单、快捷方式都不会）。这两种情形只把那句话写进 CREATOR_LAUNCHER_REPORT 指的文件（有的话），退出码照旧。
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo
    {
        // 这三个指针由系统管理，按地址接收，避免封送器尝试释放它们。
        public int cb; public IntPtr lpReserved, lpDesktop, lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern void GetStartupInfoW(out StartupInfo si);

    static bool Quiet()
    {
        if (Environment.GetEnvironmentVariable("CREATOR_LAUNCHER_QUIET") == "1") return true;
        try { StartupInfo si; GetStartupInfoW(out si); return (si.dwFlags & 1) != 0 && si.wShowWindow == 0; }
        catch (Exception) { return false; }
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowW(string cls, string title);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr w);

    // 双击以后马上有东西（原来双击后十几秒什么都没有，容易以为没打开又点一次）：一个写软件名字和「正在打开」的小窗，
    // 软件窗口出来就关；探 Python、起 Electron 都在后台线程里做。静默的情形（测试、程序隐藏地起它）不出这个小窗。
    // 原来是系统默认的白底小窗加一条绿色走马灯，接着换成深色的主窗口，像另一个程序开了又关；绿条走到头又从头来，像进度重来。
    // 现在照主窗口的颜色画（系统用深色就深色，和 main.cjs 的 WIN_BG、默认配色一样），左上角是软件的图标，下面一个转圈加一句话，不画会走到头的进度条。
    static Form splash;

    static Form MakeSplash() { return new Splash(LightTheme(), 1f); }

    // 系统「应用」用浅色还是深色（主窗口没改过显示设置时跟它走）。读不到当深色。
    static bool LightTheme()
    {
        try
        {
            using (var k = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
            {
                object v = k == null ? null : k.GetValue("AppsUseLightTheme");
                return v is int && (int)v == 1;
            }
        }
        catch (Exception) { return false; }
    }

    // 按屏幕真实的像素画（不然渲染分辨率和屏幕对不上，小窗会发虚）。原来没告诉系统自己会按缩放画，
    // 125%、150%、200% 的屏幕上系统先按 100% 画好再整张拉大，字和图标都是糊的。现在开头就声明「每块屏按自己的缩放画」，
    // 小窗自己按缩放放大坐标、字和图标（Splash.scale）。老系统没有这个接口就退一步按主屏的缩放画。任何窗口（含提示框）出来以前调。
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr window);
    static string Crisp()
    {
        try { if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return "permonitorv2"; } catch (Exception) { }   // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        try { if (SetProcessDPIAware()) return "system"; } catch (Exception) { }
        return "none";
    }
    static string crisp = "none";

    // 小薇的图标：编 exe 时把 icon/viola.ico 带进程序里（make_launcher.py 的 /resource），按要画的像素挑一张不小于它的（16 到 256 都有），
    // 一张都没有就不画图标（不再画原来那个圆角方块加播放三角）。
    static Bitmap Mark(int px)
    {
        try
        {
            using (var s = System.Reflection.Assembly.GetExecutingAssembly().GetManifestResourceStream("viola.ico"))
            {
                if (s == null) return null;
                var all = new MemoryStream(); s.CopyTo(all); byte[] d = all.ToArray();
                int n = BitConverter.ToUInt16(d, 4), pick = -1, best = 0;
                for (int i = 0; i < n; i++)
                {
                    int w = d[6 + 16 * i] == 0 ? 256 : d[6 + 16 * i];
                    if (pick < 0 || (best < px ? w > best : w >= px && w < best)) { pick = i; best = w; }
                }
                if (pick < 0) return null;
                int size = BitConverter.ToInt32(d, 6 + 16 * pick + 8), at = BitConverter.ToInt32(d, 6 + 16 * pick + 12);
                if (size >= 8 && d[at] == 0x89 && d[at + 1] == 0x50) return new Bitmap(new MemoryStream(d, at, size));   // 这几张都是 PNG
                using (var one = new MemoryStream())   // 万一是老式的位图：拼成只有这一张的 ico 再读
                {
                    var w = new BinaryWriter(one);
                    w.Write((short)0); w.Write((short)1); w.Write((short)1); w.Write(d, 6 + 16 * pick, 8); w.Write(size); w.Write(22); w.Write(d, at, size);
                    one.Position = 0; using (var ic = new Icon(one)) return ic.ToBitmap();
                }
            }
        }
        catch (Exception) { return null; }
    }

    class Splash : Form
    {
        // 一开始那句，等过 LaterAfterMs 还没开好换成第二句（解开以后隔一阵第一次打开、电脑又忙时，可能要等半分钟上下）
        public const string Words = "正在打开，稍微等一会儿";
        public const string Later = "还在正常打开，不用再点一次";
        public const int LaterAfterMs = 20000;
        public string Line = Words;
        public const int W = 380, H = 132, MarkAt = 24, MarkTop = 26, MarkSize = 32;   // 下面的坐标都按 100% 写，画的时候整体乘 scale
        readonly Color bg, edge, fg, sub, accent, track;
        float turn;
        public float scale;
        Bitmap mark;
        readonly System.Windows.Forms.Timer spin = new System.Windows.Forms.Timer();

        public Splash(bool light, float scale)
        {
            // 颜色跟软件默认的那套配色（ui/palettes.css 的 grade）和主窗口还没画出页面时的底色（main.cjs 的 WIN_BG）
            bg = light ? Color.FromArgb(0xf3, 0xf3, 0xf6) : Color.FromArgb(0x18, 0x18, 0x18);
            edge = light ? Color.FromArgb(0xdc, 0xdc, 0xe2) : Color.FromArgb(0x30, 0x30, 0x33);
            fg = light ? Color.FromArgb(30, 31, 37) : Color.FromArgb(229, 229, 229);
            sub = light ? Color.FromArgb(0x5f, 0x60, 0x68) : Color.FromArgb(0xa3, 0xa3, 0xa8);
            accent = light ? Color.FromArgb(0x77, 0x44, 0xaf) : Color.FromArgb(0xc1, 0x95, 0xfb);
            track = light ? Color.FromArgb(0xdc, 0xdc, 0xe2) : Color.FromArgb(0x3a, 0x3a, 0x3c);
            Text = Title; FormBorderStyle = FormBorderStyle.None; StartPosition = FormStartPosition.CenterScreen; ShowInTaskbar = true;
            BackColor = bg; DoubleBuffered = true;
            Rescale(scale);
            spin.Interval = 33; spin.Tick += (s, e) => { turn = (turn + 10f) % 360f; Invalidate(Px(new RectangleF(24, 82, 28, 28))); };
            Shown += (s, e) => spin.Start();
            FormClosed += (s, e) => spin.Stop();
        }

        void Rescale(float s)
        {
            scale = s <= 0 ? 1f : s;
            var old = mark; mark = Mark((int)Math.Round(MarkSize * scale)); if (old != null) old.Dispose();
            ClientSize = new Size((int)Math.Round(W * scale), (int)Math.Round(H * scale));
        }

        Rectangle Px(RectangleF r) { return Rectangle.FromLTRB((int)Math.Floor(r.Left * scale) - 1, (int)Math.Floor(r.Top * scale) - 1, (int)Math.Ceiling(r.Right * scale) + 1, (int)Math.Ceiling(r.Bottom * scale) + 1); }

        // 窗口要出来前：看它落在的那块屏是几倍，按几倍的尺寸重新摆在屏幕正中
        protected override void OnLoad(EventArgs e)
        {
            base.OnLoad(e);
            uint dpi = 0;
            try { dpi = GetDpiForWindow(Handle); } catch (Exception) { }
            if (dpi == 0) using (var g = CreateGraphics()) dpi = (uint)Math.Round(g.DpiX);
            Rescale(dpi / 96f);
            CenterToScreen();
        }

        // 拖到另一块缩放不同的屏上（WM_DPICHANGED）：照新的倍数重画，摆到系统建议的位置
        [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == 0x02E0)
            {
                Rescale((m.WParam.ToInt64() & 0xFFFF) / 96f);
                var r = (Rect)Marshal.PtrToStructure(m.LParam, typeof(Rect));
                SetBounds(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top);
                Invalidate(); m.Result = IntPtr.Zero; return;
            }
            base.WndProc(ref m);
        }

        protected override CreateParams CreateParams
        {
            get { var p = base.CreateParams; p.ClassStyle |= 0x00020000; return p; }   // CS_DROPSHADOW：没有边框的小窗也带一圈阴影
        }

        protected override void OnPaint(PaintEventArgs e) { Draw(e.Graphics, turn); }

        public void Draw(Graphics g, float at)
        {
            g.ResetTransform();
            g.Clear(bg);
            using (var pen = new Pen(edge, Math.Max(1f, (float)Math.Floor(scale)))) { pen.Alignment = System.Drawing.Drawing2D.PenAlignment.Inset; g.DrawRectangle(pen, 0, 0, ClientSize.Width - 1, ClientSize.Height - 1); }
            g.ScaleTransform(scale, scale);
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = System.Drawing.Drawing2D.PixelOffsetMode.HighQuality;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            // 小薇的图标（和 exe、任务栏、窗口用的同一张）
            if (mark != null) g.DrawImage(mark, new RectangleF(MarkAt, MarkTop, MarkSize, MarkSize));
            // 字号按像素给（14、10 磅在 100% 下是这么多像素），跟着上面的 scale 一起放大，不受系统报的 DPI 影响
            using (var f = new Font("Microsoft YaHei UI", 14f * 96f / 72f, FontStyle.Bold, GraphicsUnit.Pixel))
            using (var b = new SolidBrush(fg)) g.DrawString(Title, f, b, 66, 28);
            // 转圈：一圈浅色的底，上面一段主色的弧在转
            using (var pen = new Pen(track, 2.5f)) g.DrawEllipse(pen, 28, 86, 18, 18);
            using (var pen = new Pen(accent, 2.5f)) { pen.StartCap = pen.EndCap = System.Drawing.Drawing2D.LineCap.Round; g.DrawArc(pen, 28, 86, 18, 18, at, 100f); }
            using (var f = new Font("Microsoft YaHei UI", 10f * 96f / 72f, FontStyle.Regular, GraphicsUnit.Pixel))
            using (var b = new SolidBrush(sub)) g.DrawString(Line, f, b, 58, 85);
            g.ResetTransform();
        }

        protected override void Dispose(bool disposing) { if (disposing && mark != null) { mark.Dispose(); mark = null; } base.Dispose(disposing); }
    }

    // 自查用：CREATOR_SPLASH_SHOT=图片路径 时不开任何窗口，只把小窗画成图存下（CREATOR_SPLASH_LIGHT=1 画浅色那一版，
    // CREATOR_SPLASH_SCALE=1.25、1.5、2 按那个缩放画），然后退出。CREATOR_SPLASH_INFO=文件 时另外写一份说明：这个程序声明的
    // 按缩放画的方式（crisp）、倍数、图的像素、用了几像素的图标
    static int Shot(string file)
    {
        float scale = 1f;
        float.TryParse(Environment.GetEnvironmentVariable("CREATOR_SPLASH_SCALE") ?? "1", System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out scale);
        if (scale <= 0 || scale > 8) scale = 1f;
        var s = new Splash(Environment.GetEnvironmentVariable("CREATOR_SPLASH_LIGHT") == "1", scale);
        if (Environment.GetEnvironmentVariable("CREATOR_SPLASH_LATER") == "1") s.Line = Splash.Later;   // 画等久了以后换上的那一句
        int markPx = 0; using (var m = Mark((int)Math.Round(Splash.MarkSize * scale))) if (m != null) markPx = m.Width;
        long r = 0, gr = 0, b = 0, cnt = 0; float lineRight = 0;
        using (var bmp = new Bitmap(s.ClientSize.Width, s.ClientSize.Height))
        {
            using (var g = Graphics.FromImage(bmp))
            {
                s.Draw(g, 300f);
                // 那句话右边到哪（按 100% 的坐标）：测试核对两句都放得下，不出小窗的右边
                using (var f = new Font("Microsoft YaHei UI", 10f * 96f / 72f, FontStyle.Regular, GraphicsUnit.Pixel)) lineRight = 58f + g.MeasureString(s.Line, f).Width;
            }
            bmp.Save(file, System.Drawing.Imaging.ImageFormat.Png);
            // 图标那一块的平均颜色（测试拿它认出画的是小薇的紫底图标，不是原来的播放三角）
            int x0 = (int)Math.Ceiling(Splash.MarkAt * scale), y0 = (int)Math.Ceiling(Splash.MarkTop * scale), x1 = (int)Math.Floor((Splash.MarkAt + Splash.MarkSize) * scale), y1 = (int)Math.Floor((Splash.MarkTop + Splash.MarkSize) * scale);
            for (int y = y0; y < y1; y++) for (int x = x0; x < x1; x++) { Color c = bmp.GetPixel(x, y); r += c.R; gr += c.G; b += c.B; cnt++; }
        }
        if (cnt == 0) cnt = 1;
        string info = Environment.GetEnvironmentVariable("CREATOR_SPLASH_INFO");
        if (!string.IsNullOrEmpty(info))
            File.WriteAllText(info, string.Format(System.Globalization.CultureInfo.InvariantCulture,
                "{{\"crisp\":\"{0}\",\"scale\":{1},\"width\":{2},\"height\":{3},\"markPx\":{4},\"markBox\":[{5},{6},{7}],\"markRGB\":[{8},{9},{10}],\"line\":\"{11}\",\"lineRight\":{12},\"boxWidth\":{13}}}",
                crisp, scale, s.ClientSize.Width, s.ClientSize.Height, markPx, Splash.MarkAt, Splash.MarkTop, Splash.MarkSize, r / cnt, gr / cnt, b / cnt, s.Line, Math.Round(lineRight, 1), Splash.W), new UTF8Encoding(false));
        s.Dispose();
        return 0;
    }

    static void OnSplash(Action act)
    {
        var f = splash;
        if (f == null) return;
        try { if (f.IsHandleCreated) f.Invoke(act); } catch (Exception) { }
    }

    // ask：问一句「是」还是「否」，回用户点的是不是「是」；不弹框的情形当「是」，照着往下走。
    static bool Tell(string text, bool ask = false)
    {
        OnSplash(() => splash.Hide());   // a message box, never behind the little window
        if (Quiet())
        {
            string report = Environment.GetEnvironmentVariable("CREATOR_LAUNCHER_REPORT");
            if (!string.IsNullOrEmpty(report)) { try { File.WriteAllText(report, text, new System.Text.UTF8Encoding(false)); } catch (Exception) { } }
            return true;
        }
        bool yes = MessageBox.Show(text, Title, ask ? MessageBoxButtons.YesNo : MessageBoxButtons.OK, MessageBoxIcon.Warning) != DialogResult.No;
        if (ask && yes) OnSplash(() => splash.Show());
        return yes;
    }

    static string FindShell(string here)
    {
        // 放在 shell 文件夹里：自己旁边就是 package.json
        if (File.Exists(Path.Combine(here, "package.json")) && File.Exists(Path.Combine(here, "main.cjs"))) return here;
        // 放在仓库根目录：旁边有 shell 文件夹
        string shell = Path.Combine(here, "shell");
        if (File.Exists(Path.Combine(shell, "main.cjs"))) return shell;
        // 解开的发布包：顶层只有这个启动程序、「先看我」和软件本身的文件夹。那个文件夹带版本和提交号
        // （比如 程序文件-0.1.0-<提交号>），这个启动程序编的时候记下了是哪一个（Build.AppDir，make_launcher.py --app-dir），只认它：
        // 新版解到装过旧版的地方时，旧的文件夹还在旁边，也不会被它打开、混着用。从源码编的（没记）照旧认「程序文件」。
        string app = Path.Combine(here, string.IsNullOrEmpty(Build.AppDir) ? "程序文件" : Build.AppDir, "shell");
        if (File.Exists(Path.Combine(app, "main.cjs"))) return app;
        return null;
    }

    // 软件后台是 Python（3.11 或以上）：和 transport.cjs 一样，先看环境变量 CREATOR_PYTHON，没设就在 PATH 里找 python.exe。
    // 找到的要真跑一下：微软商店那个空壳 python.exe、3.11 以前的旧版本都不算，PATH 里接着往后找。
    // 找不到就先说清楚，不然窗口开出来了，后台却起不来。
    // 交出去的一律是完整的绝对路径：Electron 的工作目录在 shell 文件夹，相对路径到了那边就指到别处去了。
    // CREATOR_PYTHON 只认 .exe：后台（transport.cjs）不经 cmd 直接起它，.cmd、.bat 包装脚本在那里起不来，这里就不放行。
    static string FindPython()
    {
        string set = Environment.GetEnvironmentVariable("CREATOR_PYTHON");
        if (!string.IsNullOrEmpty(set))
        {
            try { string full = Path.GetFullPath(set); return full.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) && File.Exists(full) && CheckPython(full) ? full : null; }
            catch (Exception) { return null; }   // 写坏的路径当没有
        }
        string path = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in path.Split(Path.PathSeparator))
        {
            string d = dir.Trim().Trim('"');
            if (d.Length == 0) continue;
            try { string p = Path.GetFullPath(Path.Combine(d, "python.exe")); if (File.Exists(p) && CheckPython(p)) return p; }
            catch (Exception) { /* PATH 里写坏的一项跳过 */ }
        }
        return null;
    }

    // 静默问一下这个 python.exe 是不是 3.11 或以上：不开窗口，输出一直在后台读走丢掉（话多的包装脚本写满管道也不会卡住），
    // 最多等 15 秒，到时没答就结束它、当它不能用。原来等 4 秒：机器忙（渲染、全套测试）时 Python 起得慢，好好的 Python 也被当成没装。
    static bool CheckPython(string exe) { return Runs(exe, "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"); }

    static bool late;   // 刚才那一次是等满了时间没答，不是一起就退、起不来

    static bool Runs(string exe, string code)
    {
        late = false;
        try
        {
            var check = new ProcessStartInfo(exe, "-c \"" + code + "\"");
            check.UseShellExecute = false;
            check.CreateNoWindow = true;
            check.RedirectStandardInput = true;
            check.RedirectStandardOutput = true;
            check.RedirectStandardError = true;
            using (Process p = Process.Start(check))
            {
                p.OutputDataReceived += (s, e) => { };
                p.ErrorDataReceived += (s, e) => { };
                p.BeginOutputReadLine();
                p.BeginErrorReadLine();
                p.StandardInput.Close();
                if (!p.WaitForExit(CheckMs)) { try { p.Kill(); } catch (Exception) { } late = true; return false; }
                return p.ExitCode == 0;
            }
        }
        catch (Exception) { return false; }
    }

    // 发布包自带的 Python：在 shell 文件夹上一层的 runtime\python 里。不在回 null。跑不跑得起来由 Open 去试。
    static string BundledPython(string shell)
    {
        try
        {
            string root = Path.GetDirectoryName(shell.TrimEnd(Path.DirectorySeparatorChar));
            string py = Path.GetFullPath(Path.Combine(root, @"runtime\python\python.exe"));
            return File.Exists(py) ? py : null;
        }
        catch (Exception) { return null; }
    }

    // 「只开一个」的锁按窗口数据文件夹算，和软件主进程的 requestSingleInstanceLock 一致：平时（没设 CREATOR_USER_DATA）名字不变；
    // 设了单独的窗口数据文件夹（自查、验收）就各用各的锁，同一个 Windows 会话里同时开几份互不挡。
    static string OnceName()
    {
        string own = Environment.GetEnvironmentVariable("CREATOR_USER_DATA");
        if (string.IsNullOrEmpty(own)) return @"Local\小薇-打开";
        string key;
        try { key = Path.GetFullPath(own).TrimEnd('\\').ToLowerInvariant(); } catch (Exception) { key = own; }
        using (var sha = System.Security.Cryptography.SHA256.Create())
            return @"Local\小薇-打开-" + BitConverter.ToString(sha.ComputeHash(new UTF8Encoding(false).GetBytes(key)), 0, 8).Replace("-", "");
    }

    [STAThread]
    static int Main(string[] args)
    {
        crisp = Crisp();   // 任何窗口出来以前
        string shot = Environment.GetEnvironmentVariable("CREATOR_SPLASH_SHOT");
        if (!string.IsNullOrEmpty(shot)) return Shot(shot);
        // 测试用：CREATOR_START_MENU_WHERE=文件 时只把「这次会把开始菜单快捷方式放在哪」写进那个文件（不建就写空），不开任何窗口、不起软件、不碰开始菜单
        string where = Environment.GetEnvironmentVariable("CREATOR_START_MENU_WHERE");
        if (!string.IsNullOrEmpty(where))
        {
            string sh = FindShell(Path.GetDirectoryName(Application.ExecutablePath));
            File.WriteAllText(where, sh == null ? "" : StartMenu.Where(sh, Quiet()) ?? "", new UTF8Encoding(false));
            return 0;
        }
        bool fresh;
        using (var once = new Mutex(true, OnceName(), out fresh))
        {
            if (!fresh)   // 已经有一个在打开了（等不及又点了一次）：把它那个窗口叫到前面，自己不再起第二份
            {
                IntPtr w = FindWindowW(null, Title);
                if (w != IntPtr.Zero) SetForegroundWindow(w);
                return 0;
            }
            if (Quiet()) return Open();
            Application.EnableVisualStyles();
            splash = MakeSplash();
            int code = 0;
            var work = new Thread(() => { code = Open(); OnSplash(() => splash.Close()); });
            work.IsBackground = true;
            splash.Shown += (s, e) => work.Start();
            Application.Run(splash);
            return code;
        }
    }

    // 找到 shell、Python，起 Electron；起来以后等它的窗口出来（最多 60 秒）再回来，好让「正在打开」的小窗接着它关。
    static int Open()
    {
        string here = Path.GetDirectoryName(Application.ExecutablePath);
        string shell = FindShell(here);
        if (shell == null && !string.IsNullOrEmpty(Build.AppDir))
        {
            Tell("启动器旁边找不到匹配版本的「" + Build.AppDir + "」文件夹或里面所需文件，不会改用旧版，启动失败。\n\n请把下载的压缩包全部解压到新的空文件夹，再双击解出来的「打开小薇」。");
            return 2;
        }
        if (shell == null)
        {
            Tell("没找到软件的 shell 文件夹。\n\n这个程序要和 shell 文件夹放在同一个文件夹里（或者放进 shell 文件夹里）。");
            return 2;
        }
        string electron = Path.Combine(shell, @"node_modules\electron\dist\electron.exe");
        if (!File.Exists(electron))
        {
            Tell("没找到桌面壳要用的 Electron。\n\n" +
                "如果你拿到的是打包好的发布包：发布包不完整，请重新下载解压，别只拷出这个 exe。\n" +
                "如果你是从源码检出的：先装好 Node.js，在 shell 文件夹里运行一次 npm install，再双击这里。");
            return 3;
        }
        // 发布包里有自带的 Python 就先用它（它带着画字幕、图形动画、封面要的库，用户电脑上装着的 Python 一般没有这些库，
        // 原来先用用户的，装过 Python 的电脑上成员一画字幕就报没装 Pillow）。用户指定了 CREATOR_PYTHON 就只认用户的；
        // 从源码检出、没有 runtime\python 时照旧在 PATH 里找。
        string set = Environment.GetEnvironmentVariable("CREATOR_PYTHON");
        string own = string.IsNullOrEmpty(set) ? BundledPython(shell) : null;
        string bundled = null; bool busy = own != null;   // busy：两次都是等满了时间，多半是电脑正忙，别让用户白白重新解压一遍
        for (int i = 0; i < 2 && own != null && bundled == null; i++)   // 电脑忙、杀毒软件头一次扫它的时候可能来不及答，再问一次
            if (CheckPython(own)) bundled = own; else busy = busy && late;
        string py = bundled ?? FindPython();
        if (own != null && bundled == null)
        {
            // 自带的在，但是起不来。原来悄悄换成用户的：那份多半没有画字幕、图形动画要的库，后面一路报缺东西，用户不知道为什么
            string broken = busy ? "小薇等了半分钟还没打开，多半是电脑正忙，不是坏了。请等一会儿再试；要是一直打不开，把压缩包重新解压到新的空文件夹，再从里面打开。"
                : "小薇暂时打不开，多半是被杀毒软件拦了，或者压缩包没解压完整。请把下载的压缩包全部解压到新的空文件夹，再从里面打开；还不行，就在杀毒软件里把这个文件夹加入信任。";
            if (py == null) { Tell(broken); return 5; }
            string borrow = Runs(py, "import PIL, numpy, cv2") ? "" : "；剪辑能用，只是它少了点组件，画字幕和图形动画可能做不了";
            if (!Tell(broken + "\n\n不过你电脑上正好有能替用的运行程序，也可以先借它打开" + borrow + "。现在先这样打开吗？", true)) return 5;
        }
        if (py == null)
        {
            Tell((string.IsNullOrEmpty(set)
                    ? "没找到 Python 3.11 或以上，软件自带的那一份也不在。\n\n" +
                      "如果你拿到的是打包好的发布包：发布包不完整，请重新下载解压，别只拷出这个 exe。\n" +
                      "如果你是从源码检出的：装好 Python 3.11 或以上，安装时勾选加入 PATH；或者设置环境变量 CREATOR_PYTHON，指向 python.exe。"
                    : "环境变量 CREATOR_PYTHON 指向的 Python 不存在，或者不是能用的 Python 3.11 或以上：\n" + set + "\n\n请改成本机 Python 3.11 或以上的 python.exe 完整路径（要 .exe，.cmd、.bat 包装脚本软件后台起不来），或者删掉这个环境变量、改用 PATH 里的 Python。")
                + "\n\n装好以后再双击这里。");
            return 5;
        }
        var start = new ProcessStartInfo(electron, "\"" + shell.TrimEnd('\\') + "\"");
        start.UseShellExecute = false;
        start.WorkingDirectory = shell;
        start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";   // 软件起的 Python 都不读用户自己的 Python 包目录（自带的运行时没有 ._pth，默认会读）
        start.EnvironmentVariables["CREATOR_PYTHON"] = py;   // 后台照用这个验过的，不再自己去 PATH 里找、碰上坏的
        if (bundled != null)
        {
            // 自带的 Python 排在 PATH 最前：电脑上的微软商店空壳、旧版本的 python 都排在它后面。Scripts 是 pip 装的小程序放的地方
            string dir = Path.GetDirectoryName(bundled);
            string path = start.EnvironmentVariables["PATH"] ?? "";
            start.EnvironmentVariables["PATH"] = dir + ";" + Path.Combine(dir, "Scripts") + (path.Length > 0 ? ";" + path : "");
        }
        if (start.EnvironmentVariables.ContainsKey("ELECTRON_RUN_AS_NODE")) start.EnvironmentVariables.Remove("ELECTRON_RUN_AS_NODE");
        Process app;
        try { app = Process.Start(start); }
        catch (Exception e)
        {
            Tell("软件没能打开：" + e.Message);
            return 4;
        }
        // 系统通知署名「小薇」要靠它，出了错也照常打开。放在起了 Electron 以后：读写快捷方式不再排在打开软件前面
        StartMenu.Ensure(Application.ExecutablePath, shell, Quiet());
        // 小窗一直留到软件的窗口出来，或者它自己退了（已经开着一份时它把那一份叫到前面就退）。原来最多等 60 秒：慢的电脑上冷启动过了 60 秒，
        // 小窗先没了、软件窗口还没出来，就像没反应。现在等到 180 秒；过了 LaterAfterMs 还没开好，换成第二句，告诉用户还在开。
        var clock = Stopwatch.StartNew(); bool later = false;
        while (splash != null && app != null && clock.ElapsedMilliseconds < 180000)
        {
            try { app.Refresh(); if (app.HasExited || app.MainWindowHandle != IntPtr.Zero) break; } catch (Exception) { break; }
            if (!later && clock.ElapsedMilliseconds >= Splash.LaterAfterMs) { later = true; OnSplash(() => { ((Splash)splash).Line = Splash.Later; splash.Invalidate(); }); }
            Thread.Sleep(200);
        }
        return 0;
    }
}

// 开始菜单里的「小薇」快捷方式：带和窗口一样的应用标识（AppUserModelID）和通知激活标识（ToastActivatorCLSID），
// Windows 照它给系统通知署名、在任务栏上分组；没有它，解压就用的包发出的通知署名是「Electron」，有的电脑直接不弹。
// 发布包里（shell 在「程序文件」里）每次打开时看一眼：没有、或者指向别处（包挪了位置）才重写，指向这个启动器。
// 从源码检出时不建，免得开发的电脑开始菜单里多一个；环境变量 CREATOR_START_MENU 指一个文件夹时只建在那里（测试用，不碰真的开始菜单）。
// 两个标识要和 shell/main.cjs 里 app.setAppUserModelId、app.setToastActivatorCLSID 的一样（shell/tests/launch.test.cjs 核对）。
static class StartMenu
{
    public const string AppId = "小薇";
    public const string ToastClsid = "{1269316D-9245-4F4F-943F-FEE3024E04AE}";
    static readonly Guid Keys = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");   // System.AppUserModel.*：ID 是 5，ToastActivatorCLSID 是 26

    // 自查、冒烟、验包、测试带的变量（和 boot.cjs 的 CHECK_ENV 同一批，再加启动检查、更新测试用的）。带着任何一个就是在测，不是用户在用。
    static readonly string[] CheckVars = { "CREATOR_SMOKE", "CREATOR_HIDDEN", "CREATOR_USER_DATA", "CREATOR_CHECK_DIR", "CREATOR_REAL_CHECK", "CREATOR_SHOT",
        "CREATOR_QUIT_AFTER_MS", "CREATOR_FAKE_ONLY", "CREATOR_STATUS_FILE", "CREATOR_UPDATE_TEST", "CREATOR_UPDATE_DIR" };

    // 这次快捷方式该放在哪个文件夹，null 是不建。指定了 CREATOR_START_MENU 就只放那里（测试用）。
    // 没指定时，静默起的（quiet：CREATOR_LAUNCHER_QUIET 或被程序隐藏地起）、带着任何自查变量的，一律不碰这台电脑真的开始菜单，
    // 免得测试包把用户开始菜单里的「小薇」改指到测试包。
    public static string Where(string shell, bool quiet)
    {
        string folder = Environment.GetEnvironmentVariable("CREATOR_START_MENU");
        if (!string.IsNullOrEmpty(folder)) return folder;
        if (quiet) return null;
        foreach (string v in CheckVars) if (!string.IsNullOrEmpty(Environment.GetEnvironmentVariable(v))) return null;
        DirectoryInfo up = Directory.GetParent(shell.TrimEnd('\\'));
        if (up == null || !up.Name.StartsWith("程序文件")) return null;   // 从源码检出（发布包里是「程序文件」或带版本的「程序文件-0.1.0-…」）
        return Environment.GetFolderPath(Environment.SpecialFolder.Programs);
    }

    public static void Ensure(string target, string shell, bool quiet)
    {
        try
        {
            string folder = Where(shell, quiet);
            if (string.IsNullOrEmpty(folder)) return;
            Directory.CreateDirectory(folder);
            string lnk = Path.Combine(folder, AppId + ".lnk");
            if (File.Exists(lnk) && string.Equals(Target(lnk), target, StringComparison.OrdinalIgnoreCase)) return;
            Write(lnk, target);
        }
        catch (Exception) { }   // 建不成只是通知署名不对，软件照开
    }

    static string Target(string lnk)
    {
        IShellLinkW link = (IShellLinkW)new CShellLink();
        try
        {
            ((IPersistFile)link).Load(lnk, 0);
            StringBuilder got = new StringBuilder(1024);
            link.GetPath(got, got.Capacity, IntPtr.Zero, 0);
            return got.ToString();
        }
        finally { Marshal.ReleaseComObject(link); }
    }

    static void Write(string lnk, string target)
    {
        IShellLinkW link = (IShellLinkW)new CShellLink();
        IntPtr id = IntPtr.Zero, clsid = IntPtr.Zero;
        try
        {
            link.SetPath(target);
            link.SetWorkingDirectory(Path.GetDirectoryName(target));
            link.SetDescription(AppId);
            link.SetIconLocation(target, 0);
            IPropertyStore store = (IPropertyStore)link;
            id = Marshal.StringToCoTaskMemUni(AppId);
            PropVariant v = new PropVariant();
            v.vt = 31; v.p = id;   // VT_LPWSTR
            PropertyKey k = new PropertyKey(Keys, 5);
            store.SetValue(ref k, ref v);
            clsid = Marshal.AllocCoTaskMem(16);
            Marshal.Copy(new Guid(ToastClsid).ToByteArray(), 0, clsid, 16);
            v = new PropVariant();
            v.vt = 72; v.p = clsid;   // VT_CLSID
            k = new PropertyKey(Keys, 26);
            store.SetValue(ref k, ref v);
            store.Commit();
            ((IPersistFile)link).Save(lnk, true);
        }
        finally
        {
            if (id != IntPtr.Zero) Marshal.FreeCoTaskMem(id);
            if (clsid != IntPtr.Zero) Marshal.FreeCoTaskMem(clsid);
            Marshal.ReleaseComObject(link);
        }
    }

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int cch, IntPtr data, uint flags);
        void GetIDList(out IntPtr pidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short key);
        void SetHotkey(short key);
        void GetShowCmd(out int show);
        void SetShowCmd(int show);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder icon, int cch, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string icon, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string rel, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey
    {
        public Guid fmtid;
        public uint pid;
        public PropertyKey(Guid f, uint p) { fmtid = f; pid = p; }
    }

    [StructLayout(LayoutKind.Sequential)]
    struct PropVariant
    {
        public ushort vt;
        public ushort r1, r2, r3;
        public IntPtr p;
        public IntPtr p2;
    }
}

// 编的时候记下的：发布包里软件文件夹的名字。make_launcher.py --app-dir 另外生成一份同名的 Build.AppDir 覆盖它；
// 这里是从源码编时的默认（空：照旧认「程序文件」）。
#if !RELEASE_BUILD
static class Build { public const string AppDir = ""; }
#endif
