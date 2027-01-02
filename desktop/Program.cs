using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

namespace PerchHost;

public sealed class PerchHostConfig
{
    [JsonPropertyName("title")] public string Title { get; set; } = "Perch · B站蹲更雷达";
    [JsonPropertyName("theme")] public string Theme { get; set; } = "light";
    [JsonPropertyName("width")] public int Width { get; set; } = 1320;
    [JsonPropertyName("height")] public int Height { get; set; } = 860;
    [JsonPropertyName("minWidth")] public int MinWidth { get; set; } = 860;
    [JsonPropertyName("minHeight")] public int MinHeight { get; set; } = 580;
    [JsonPropertyName("preferredPort")] public int PreferredPort { get; set; } = 18968;
    [JsonPropertyName("backendExe")] public string BackendExe { get; set; } = "";
    [JsonPropertyName("startupTimeoutSec")] public int StartupTimeoutSec { get; set; } = 25;
}

public sealed class WindowStateData
{
    public int X { get; set; }
    public int Y { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    public bool Maximized { get; set; }
}

internal static class NativeWin32
{
    public const int SW_RESTORE = 9;
    public const int SW_SHOW = 5;
    public const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
    public const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;

    [DllImport("dwmapi.dll")]
    public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool BringWindowToTop(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string? lpName);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool SetInformationJobObject(IntPtr hJob, int infoType, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    public static IntPtr CreateKillOnCloseJob()
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) return IntPtr.Zero;
        var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        int len = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
        IntPtr ptr = Marshal.AllocHGlobal(len);
        try
        {
            Marshal.StructureToPtr(info, ptr, false);
            SetInformationJobObject(job, 9, ptr, (uint)len);
        }
        finally
        {
            Marshal.FreeHGlobal(ptr);
        }
        return job;
    }

    public static void ForceForeground(IntPtr hWnd)
    {
        if (hWnd == IntPtr.Zero) return;
        if (IsIconic(hWnd)) ShowWindow(hWnd, SW_RESTORE);
        else ShowWindow(hWnd, SW_SHOW);

        IntPtr fg = GetForegroundWindow();
        uint curTid = GetCurrentThreadId();
        uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out _) : 0;
        bool attached = false;
        if (fgTid != 0 && fgTid != curTid)
        {
            attached = AttachThreadInput(fgTid, curTid, true);
        }
        try
        {
            BringWindowToTop(hWnd);
            SetForegroundWindow(hWnd);
        }
        finally
        {
            if (attached) AttachThreadInput(fgTid, curTid, false);
        }
    }
}

public sealed class PerchForm : Form
{
    private const string ServiceSignature = "perch-bili-radar-v2";
    // A separately configured profile must not activate or reuse the normal desktop.
    internal static string ProfileSuffix {
        get {
            var dir = Environment.GetEnvironmentVariable("PERCH_DATA_DIR");
            if (string.IsNullOrWhiteSpace(dir)) return "";
            string path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(dir)).ToUpperInvariant();
            return "_" + Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(Encoding.UTF8.GetBytes(path)))[..16];
        }
    }
    internal static string PipeName => "PerchDesktopIpc_v2" + ProfileSuffix;
    private const string AutoStartRegPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string AutoStartRegName = "Perch";

    private readonly PerchHostConfig _cfg;
    private readonly string _appDir;
    private readonly string _dataDir;
    private readonly string _logPath;
    private readonly string _windowStatePath;
    private readonly bool _startMinimized;
    private readonly bool _noActivate;
    private readonly Rectangle? _overrideBounds;
    private readonly HttpClient _http;
    private readonly Queue<string> _recentLog = new();
    private readonly object _logLock = new();
    private readonly CancellationTokenSource _cts = new();

    private readonly Panel _overlayPanel;
    private readonly Label _titleLabel;
    private readonly Label _statusLabel;
    private readonly TextBox _errorBox;
    private readonly FlowLayoutPanel _btnBar;
    private readonly Button _retryBtn;
    private readonly Button _openLogBtn;

    private readonly NotifyIcon _trayIcon;
    private readonly ToolStripMenuItem _miPause;
    private readonly ToolStripMenuItem _miDnd;
    private readonly ToolStripMenuItem _miAutoStart;
    private readonly ToastCardManager _toastManager;
    private const string SessionHeader = "X-Perch-App-Session";
    private readonly string _appSession = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    private bool _pageReady;

    private WebView2? _webView;
    private Process? _backendProc;
    private IntPtr _jobHandle = IntPtr.Zero;
    private bool _ownsBackend = false;
    private bool _reallyExiting = false;
    private bool _shownTrayTipOnce = false;
    private bool _closeToTray = true;
    private bool _schedulerPaused = false;
    private bool _desktopDnd = false;
    private int _activePort = 0;
    private int _lastEventSeq = 0;
    private string _lastToastTargetKey = "";
    private string _lastToastPmRuleId = "";
    private string _lastToastAppSourceId = "";
    private string _lastToastJumpUrl = "";
    private string? _pendingFocusUrl;

    public PerchForm(PerchHostConfig cfg, string appDir, bool startMinimized, bool noActivate = false, Rectangle? overrideBounds = null)
    {
        _cfg = cfg;
        _appDir = appDir;
        _startMinimized = startMinimized;
        _noActivate = noActivate;
        _overrideBounds = overrideBounds;
        _toastManager = new ToastCardManager(overrideBounds);

        _dataDir = ProfileSuffix.Length > 0
            ? Path.GetFullPath(Environment.GetEnvironmentVariable("PERCH_DATA_DIR")!)
            : Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Perch");
        Directory.CreateDirectory(_dataDir);
        _logPath = Path.Combine(_dataDir, "host.log");
        _windowStatePath = Path.Combine(_dataDir, "window_state.json");

        _http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
        {
            Timeout = TimeSpan.FromSeconds(5)
        };

        bool isDark = string.Equals(cfg.Theme, "dark", StringComparison.OrdinalIgnoreCase);
        Color bgColor = isDark ? Color.FromArgb(20, 21, 24) : Color.FromArgb(248, 245, 239);
        Color fgColor = isDark ? Color.FromArgb(238, 235, 229) : Color.FromArgb(31, 29, 26);
        Color mutedColor = isDark ? Color.FromArgb(156, 152, 146) : Color.FromArgb(116, 109, 101);
        Color boxBg = isDark ? Color.FromArgb(30, 31, 36) : Color.FromArgb(255, 255, 255);

        Text = cfg.Title;
        MinimumSize = new Size(Math.Max(720, cfg.MinWidth), Math.Max(480, cfg.MinHeight));
        BackColor = bgColor;
        ForeColor = fgColor;
        StartPosition = FormStartPosition.CenterScreen;
        KeyPreview = true;

        Icon? appIcon = null;
        try
        {
            string icoFile = Path.Combine(_appDir, "assets", "perch.ico");
            if (File.Exists(icoFile))
                appIcon = new Icon(icoFile, new Size(64, 64));
            else
            {
                string? exePath = Environment.ProcessPath;
                if (!string.IsNullOrEmpty(exePath) && File.Exists(exePath))
                    appIcon = Icon.ExtractAssociatedIcon(exePath);
            }
        }
        catch { }
        if (appIcon != null) Icon = appIcon;

        RestoreWindowBounds();
        if (_overrideBounds.HasValue)
        {
            StartPosition = FormStartPosition.Manual;
            Bounds = _overrideBounds.Value;
        }

        // ===== System Tray =====
        var trayMenu = new PerchMenu(isDark);
        var miOpen = new ToolStripMenuItem("打开 Perch") { Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold) };
        miOpen.Click += (_, _) => ShowMainWindow();

        var miScanAll = new ToolStripMenuItem("立即检查全部");
        miScanAll.Click += async (_, _) => await TriggerScanAllAsync();

        _miPause = new ToolStripMenuItem("暂停自动检查");
        _miPause.Click += async (_, _) => await ToggleSchedulerPauseAsync();

        _miDnd = new ToolStripMenuItem("桌面免打扰") { CheckOnClick = true, Checked = false };
        _miDnd.Click += async (_, _) => await SetDesktopDndAsync(_miDnd.Checked);

        bool isIsolatedProfile = ProfileSuffix.Length > 0;
        _miAutoStart = new ToolStripMenuItem("开机自动启动")
        {
            CheckOnClick = !isIsolatedProfile,
            Enabled = !isIsolatedProfile,
            Checked = !isIsolatedProfile && IsAutoStartEnabled()
        };
        _miAutoStart.Click += async (_, _) => await SetAutoStartAsync(_miAutoStart.Checked);

        var miQuit = new ToolStripMenuItem("退出 Perch");
        miQuit.Click += (_, _) => ExitApplication();

        trayMenu.Items.Add(miOpen);
        trayMenu.Items.Add(miScanAll);
        trayMenu.Items.Add(new ToolStripSeparator());
        trayMenu.Items.Add(_miPause);
        trayMenu.Items.Add(_miDnd);
        trayMenu.Items.Add(_miAutoStart);
        trayMenu.Items.Add(new ToolStripSeparator());
        trayMenu.Items.Add(miQuit);

        trayMenu.Prepare();
        _trayIcon = new NotifyIcon
        {
            Icon = appIcon ?? SystemIcons.Application,
            Text = "Perch · 正在启动",
            ContextMenuStrip = trayMenu,
            Visible = true
        };
        _trayIcon.DoubleClick += (_, _) => ShowMainWindow();
        _trayIcon.MouseClick += (_, e) =>
        {
            if (e.Button == MouseButtons.Left) ShowMainWindow();
        };
        _trayIcon.BalloonTipClicked += (_, _) => OnToastClicked();

        // ===== Loading / Error Overlay =====
        _overlayPanel = new Panel { Dock = DockStyle.Fill, BackColor = bgColor, Padding = new Padding(44) };
        var centerBox = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 5, BackColor = bgColor };
        centerBox.RowStyles.Add(new RowStyle(SizeType.Percent, 32));
        centerBox.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        centerBox.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        centerBox.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        centerBox.RowStyles.Add(new RowStyle(SizeType.Percent, 68));

        _titleLabel = new Label
        {
            Text = "Perch",
            Font = new Font("Microsoft YaHei UI", 22f, FontStyle.Bold),
            ForeColor = fgColor,
            AutoSize = true,
            Anchor = AnchorStyles.None,
            Margin = new Padding(0, 0, 0, 8)
        };
        _statusLabel = new Label
        {
            Text = "正在唤醒本地雷达引擎…",
            Font = new Font("Microsoft YaHei UI", 10.5f),
            ForeColor = mutedColor,
            AutoSize = true,
            Anchor = AnchorStyles.None,
            Margin = new Padding(0, 0, 0, 16)
        };
        _errorBox = new TextBox
        {
            Multiline = true,
            ReadOnly = true,
            ScrollBars = ScrollBars.Vertical,
            Visible = false,
            Width = 640,
            Height = 190,
            Anchor = AnchorStyles.None,
            BackColor = boxBg,
            ForeColor = fgColor,
            BorderStyle = BorderStyle.FixedSingle,
            Font = new Font("Consolas", 9.5f),
            Margin = new Padding(0, 0, 0, 14)
        };
        _btnBar = new FlowLayoutPanel { AutoSize = true, Visible = false, Anchor = AnchorStyles.None };
        _retryBtn = new Button
        {
            Text = "重试启动",
            Width = 108,
            Height = 36,
            FlatStyle = FlatStyle.Flat,
            BackColor = Color.FromArgb(200, 70, 55),
            ForeColor = Color.White,
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold),
            Cursor = Cursors.Hand
        };
        _retryBtn.FlatAppearance.BorderSize = 0;
        _retryBtn.Click += async (_, _) => await BootAsync();

        _openLogBtn = new Button
        {
            Text = "查看日志",
            Width = 108,
            Height = 36,
            FlatStyle = FlatStyle.Flat,
            BackColor = Color.FromArgb(228, 223, 214),
            ForeColor = fgColor,
            Font = new Font("Microsoft YaHei UI", 9.5f),
            Cursor = Cursors.Hand,
            Margin = new Padding(10, 0, 0, 0)
        };
        _openLogBtn.FlatAppearance.BorderSize = 0;
        _openLogBtn.Click += (_, _) =>
        {
            try
            {
                if (!File.Exists(_logPath)) File.WriteAllText(_logPath, "暂无日志。", Encoding.UTF8);
                Process.Start(new ProcessStartInfo("notepad.exe", $"\"{_logPath}\"") { UseShellExecute = true });
            }
            catch { }
        };

        _btnBar.Controls.Add(_retryBtn);
        _btnBar.Controls.Add(_openLogBtn);

        centerBox.Controls.Add(new Panel { Height = 1 }, 0, 0);
        centerBox.Controls.Add(_titleLabel, 0, 1);
        centerBox.Controls.Add(_statusLabel, 0, 2);
        centerBox.Controls.Add(_errorBox, 0, 3);
        centerBox.Controls.Add(_btnBar, 0, 4);
        _overlayPanel.Controls.Add(centerBox);
        Controls.Add(_overlayPanel);

        HandleCreated += (_, _) =>
        {
            try
            {
                int darkVal = isDark ? 1 : 0;
                NativeWin32.DwmSetWindowAttribute(Handle, NativeWin32.DWMWA_USE_IMMERSIVE_DARK_MODE, ref darkVal, sizeof(int));
            }
            catch { }
        };

        Shown += async (_, _) =>
        {
            StartIpcListener();
            if (_startMinimized)
            {
                Hide();
                ShowInTaskbar = false;
            }
            else if (!_noActivate)
            {
                NativeWin32.ForceForeground(Handle);
            }
            await BootAsync();
        };

        KeyDown += (_, e) =>
        {
            if (_webView?.CoreWebView2 == null) return;
            if (e.KeyCode == Keys.F5 || (e.Control && e.KeyCode == Keys.R))
            {
                e.Handled = true;
                _webView.CoreWebView2.Reload();
            }
            else if (e.KeyCode == Keys.F12)
            {
                e.Handled = true;
                _webView.CoreWebView2.OpenDevToolsWindow();
            }
        };

        FormClosing += (_, e) =>
        {
            SaveWindowBounds();
            if (!_reallyExiting && _closeToTray && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                Hide();
                ShowInTaskbar = false;
                if (!_shownTrayTipOnce)
                {
                    _shownTrayTipOnce = true;
                    _lastToastTargetKey = "";
                    _lastToastPmRuleId = "";
                    _lastToastAppSourceId = "";
                    _lastToastJumpUrl = "";
                    _trayIcon.ShowBalloonTip(
                        3500,
                        "Perch 已收到右下角托盘",
                        "会在后台安静继续蹲更；右键托盘图标可随时退出。",
                        ToolTipIcon.None);
                }
                return;
            }

            _cts.Cancel();
            _toastManager.CloseAll();
            _trayIcon.Visible = false;
            _trayIcon.Dispose();
            trayMenu.Dispose();
            if (_webView != null)
            {
                try { _webView.Dispose(); _webView = null; } catch { }
            }
            ShutdownOwnedBackend();
        };
    }

    private static string? BuildFocusPath(string? focusTargetKey, string? focusPmRuleId, string? focusAppSourceId)
    {
        if (!string.IsNullOrWhiteSpace(focusAppSourceId))
            return $"/?tab=apps&source={Uri.EscapeDataString(focusAppSourceId)}";
        if (!string.IsNullOrWhiteSpace(focusPmRuleId))
            return $"/?tab=pm&pm_rule={Uri.EscapeDataString(focusPmRuleId)}";
        if (!string.IsNullOrWhiteSpace(focusTargetKey))
            return $"/?focus={Uri.EscapeDataString(focusTargetKey)}";
        return null;
    }

    private void ShowMainWindow(string? focusTargetKey = null, string? focusPmRuleId = null, string? focusAppSourceId = null)
    {
        if (IsDisposed) return;
        ShowInTaskbar = true;
        Show();
        if (WindowState == FormWindowState.Minimized)
            WindowState = FormWindowState.Normal;
        if (!_noActivate) NativeWin32.ForceForeground(Handle);

        string? focusPath = BuildFocusPath(focusTargetKey, focusPmRuleId, focusAppSourceId);
        if (focusPath == null) return;

        _pendingFocusUrl = focusPath;
        DeliverPendingFocus();
    }

    private void DeliverPendingFocus()
    {
        var core = _webView?.CoreWebView2;
        if (!_pageReady || core == null || _pendingFocusUrl == null) return;
        // Never navigate a live document. Wait for the page and its first bootstrap.
        core.PostWebMessageAsJson(JsonSerializer.Serialize(new { type = "perch-focus", path = _pendingFocusUrl }));
        _pendingFocusUrl = null;
    }

    private void OnToastClicked()
    {
        if (!string.IsNullOrWhiteSpace(_lastToastAppSourceId))
        {
            ShowMainWindow(focusAppSourceId: _lastToastAppSourceId);
        }
        else if (!string.IsNullOrWhiteSpace(_lastToastPmRuleId))
        {
            ShowMainWindow(focusPmRuleId: _lastToastPmRuleId);
        }
        else if (!string.IsNullOrWhiteSpace(_lastToastTargetKey))
        {
            ShowMainWindow(focusTargetKey: _lastToastTargetKey);
        }
        else if (!string.IsNullOrWhiteSpace(_lastToastJumpUrl))
        {
            OpenExternal(_lastToastJumpUrl);
        }
        else
        {
            ShowMainWindow();
        }
    }

    private void ExitApplication()
    {
        _reallyExiting = true;
        Close();
    }

    private void StartIpcListener()
    {
        _ = Task.Run(async () =>
        {
            while (!_cts.IsCancellationRequested)
            {
                try
                {
                    using var server = new NamedPipeServerStream(PipeName, PipeDirection.In, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);
                    await server.WaitForConnectionAsync(_cts.Token);
                    using var reader = new StreamReader(server, Encoding.UTF8);
                    string? msg = await reader.ReadLineAsync();
                    if (msg == "ACTIVATE" && !IsDisposed)
                    {
                        BeginInvoke(() => ShowMainWindow());
                    }
                }
                catch (OperationCanceledException) { break; }
                catch { await Task.Delay(250); }
            }
        });
    }

    private async Task BootAsync()
    {
        ShowLoading("正在初始化桌面窗口…");
        try
        {
            int port = await EnsureBackendAsync();
            _activePort = port;
            UpdateTrayTooltip(0, 0, false);
            StartHostEventPoller();

            await EnsureWebViewAsync();
            ShowLoading("正在加载界面…");
            _webView!.CoreWebView2.Navigate($"http://127.0.0.1:{port}/");
        }
        catch (Exception ex)
        {
            ShowMainWindow();
            ShowError($"启动失败：{ex.Message}", GetRecentLogText());
        }
    }

    private static void OpenExternal(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
            uri.Scheme is not ("http" or "https") || uri.IsLoopback || uri.UserInfo.Length != 0) return;
        try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); } catch { }
    }

    private async Task EnsureWebViewAsync()
    {
        if (_webView != null && _webView.CoreWebView2 != null) return;
        if (_webView == null)
        {
            _webView = new WebView2 { Dock = DockStyle.Fill, Visible = false, DefaultBackgroundColor = BackColor };
            Controls.Add(_webView);
        }

        string userDataDir = Path.Combine(_dataDir, "WebView2");
        Directory.CreateDirectory(userDataDir);
        string extraArgs = "--disable-extensions --disable-sync --no-first-run --proxy-bypass-list=\"<-loopback>;localhost;127.0.0.1\"";
        var envOptions = new CoreWebView2EnvironmentOptions(extraArgs)
        {
            AllowSingleSignOnUsingOSPrimaryAccount = false,
            AreBrowserExtensionsEnabled = false
        };
        var env = await CoreWebView2Environment.CreateAsync(null, userDataDir, envOptions);
        await _webView.EnsureCoreWebView2Async(env);

        var s = _webView.CoreWebView2!.Settings;
        s.IsStatusBarEnabled = false;
        s.AreDefaultContextMenusEnabled = true;
        s.AreDevToolsEnabled = true;
        s.IsZoomControlEnabled = true;

        bool LocalPage(Uri uri) => uri.Scheme == "http" && uri.Host == "127.0.0.1" && uri.Port == _activePort;
        // The host owns the credential. Never put it in a URL, JS, storage or a sender request.
        var core = _webView.CoreWebView2;
        core.AddWebResourceRequestedFilter("http://127.0.0.1:*/api/*", CoreWebView2WebResourceContext.All,
            CoreWebView2WebResourceRequestSourceKinds.Document);
        core.WebResourceRequested += (_, e) =>
        {
            if (_backendProc is not { HasExited: false } ||
                !Uri.TryCreate(e.Request.Uri, UriKind.Absolute, out var uri) || !LocalPage(uri) ||
                !Uri.TryCreate(core.Source, UriKind.Absolute, out var page) || !LocalPage(page)) return;
            string path = uri.AbsolutePath;
            if (path is "/api/bootstrap" or "/api/scan-all" or "/api/fav-folders/sync" or "/api/import-legacy" or "/api/apps"
                || (path.StartsWith("/api/apps/", StringComparison.Ordinal) && !path.EndsWith("/events", StringComparison.Ordinal)))
                e.Request.Headers.SetHeader(SessionHeader, _appSession);
        };
        _webView.CoreWebView2.WebMessageReceived += (_, e) =>
        {
            if (_reallyExiting || !Uri.TryCreate(e.Source, UriKind.Absolute, out var origin) || !LocalPage(origin)) return;
            string msg;
            try { msg = e.TryGetWebMessageAsString(); } catch { return; }
            if (msg == "perch-ready")
            {
                _pageReady = true;
                DeliverPendingFocus();
                return;
            }
            const string prefix = "perch-update:";
            if (!msg.StartsWith(prefix, StringComparison.Ordinal) ||
                !Guid.TryParseExact(msg.Substring(prefix.Length), "N", out var id)) return;
            string folder = Path.Combine(_appDir, ".perch-update-" + id.ToString("N"));
            if (!Directory.Exists(folder) || Directory.Exists(Path.Combine(_appDir,".git"))) return;
            try
            {
                var run = new ProcessStartInfo(Path.Combine(folder, "helper", "python.exe")) {
                    UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = folder
                };
                run.ArgumentList.Add("-I");
                run.ArgumentList.Add("-B");
                run.ArgumentList.Add(Path.Combine(folder, "apply.py"));
                run.ArgumentList.Add(Environment.ProcessId.ToString());
                if (Process.Start(run) != null) ExitApplication();
            }
            catch (Exception) { MessageBox.Show(this,"未能启动安装程序，请检查文件夹权限。","Perch"); }
        };
        _webView.CoreWebView2.NavigationStarting += (_, e) =>
        {
            if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri) || !LocalPage(uri)) e.Cancel = true;
            else _pageReady = false;
        };
        _webView.CoreWebView2.NewWindowRequested += (_, e) =>
        {
            e.Handled = true;
            if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri)) return;
            if (LocalPage(uri)) _webView.CoreWebView2.Navigate(e.Uri);
            else OpenExternal(e.Uri);
        };

        _webView.CoreWebView2.NavigationCompleted += (_, e) =>
        {
            if (e.IsSuccess)
            {
                _webView.Visible = true;
                _overlayPanel.Visible = false;
                _webView.BringToFront();
            }
            else if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
            {
                ShowError($"界面加载失败 ({e.WebErrorStatus})", GetRecentLogText());
            }
        };
    }

    private string ResolvePythonExe()
    {
        // 1. Portable embedded Python bundled inside release ZIP
        foreach (string rel in new[] { @"runtime\python\pythonw.exe", @"runtime\python\python.exe", @"python\python.exe" })
        {
            string p = Path.Combine(_appDir, rel);
            if (File.Exists(p)) return p;
        }
        // 2. Env var override
        string? envPy = Environment.GetEnvironmentVariable("PERCH_PYTHON");
        if (!string.IsNullOrWhiteSpace(envPy) && File.Exists(envPy)) return envPy;

        // 3. Host config override
        if (!string.IsNullOrWhiteSpace(_cfg.BackendExe))
        {
            string cfgPy = _cfg.BackendExe.Replace("{APP_DIR}", _appDir);
            if (File.Exists(cfgPy)) return cfgPy;
        }
        // 4. Fallback to python on PATH
        return "python";
    }

    private async Task<int> EnsureBackendAsync()
    {
        int preferred = _cfg.PreferredPort > 0 ? _cfg.PreferredPort : 18968;
        // Always start our own child. An occupied port can belong to another profile.
        int port = IsPortFree(preferred) ? preferred : PickEphemeralFreePort();
        string pyExe = ResolvePythonExe();
        string cliScript = Path.Combine(_appDir, "perch", "cli.py");
        if (!File.Exists(cliScript))
            throw new FileNotFoundException($"找不到后端入口：{cliScript}");

        var psi = new ProcessStartInfo
        {
            FileName = pyExe,
            WorkingDirectory = _appDir,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        psi.ArgumentList.Add("-X");
        psi.ArgumentList.Add("utf8");
        psi.ArgumentList.Add(cliScript);
        psi.ArgumentList.Add("serve");
        psi.ArgumentList.Add("--port");
        psi.ArgumentList.Add(port.ToString());
        psi.Environment["PYTHONUTF8"] = "1";
        psi.Environment["PERCH_DESKTOP_HOST"] = "1";
        psi.Environment["PERCH_APP_SESSION"] = _appSession;
        // Public correlation ID only. A venv launcher and its server can have different PIDs.
        string instanceId = Guid.NewGuid().ToString("N");
        psi.Environment["PERCH_INSTANCE_ID"] = instanceId;
        psi.Environment["PYTHONIOENCODING"] = "utf-8";
        if (ProfileSuffix.Length > 0 && string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("PERCH_SECRET_DIR")))
        {
            string isolatedSecretDir = Path.Combine(_dataDir, "secrets");
            Directory.CreateDirectory(isolatedSecretDir);
            psi.Environment["PERCH_SECRET_DIR"] = isolatedSecretDir;
        }

        AppendLog($"[{DateTime.Now:HH:mm:ss}] Spawning: {pyExe} {cliScript} serve --port {port}");

        var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
        proc.OutputDataReceived += (_, e) => { if (e.Data != null) AppendLog("[OUT] " + e.Data); };
        proc.ErrorDataReceived += (_, e) => { if (e.Data != null) AppendLog("[ERR] " + e.Data); };
        proc.Exited += (_, _) =>
        {
            if (!_reallyExiting && proc.ExitCode == 0 && !IsDisposed)
            {
                _reallyExiting = true;
                try { BeginInvoke(() => Close()); } catch { }
            }
        };
        if (!proc.Start()) throw new Exception($"无法启动 Python 后端：{pyExe}");
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();

        _jobHandle = NativeWin32.CreateKillOnCloseJob();
        if (_jobHandle != IntPtr.Zero) NativeWin32.AssignProcessToJobObject(_jobHandle, proc.Handle);
        _backendProc = proc;
        _ownsBackend = true;

        int timeoutMs = Math.Max(6000, _cfg.StartupTimeoutSec * 1000);
        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < timeoutMs)
        {
            if (await ProbeHealthAsync(port, instanceId) && !proc.HasExited) return port;
            if (proc.HasExited)
                throw new Exception($"后端进程提前退出（退出码 {proc.ExitCode}）。");
            ShowLoading($"正在唤醒本地雷达引擎… {sw.Elapsed.TotalSeconds:0.0}s");
            await Task.Delay(180);
        }
        throw new Exception($"等待本地服务超时（{_cfg.StartupTimeoutSec} 秒）。");
    }

    private void StartHostEventPoller()
    {
        _ = Task.Run(async () =>
        {
            while (!_cts.IsCancellationRequested)
            {
                try
                {
                    if (_activePort > 0 && _backendProc is { HasExited: false })
                    {
                        using var request = new HttpRequestMessage(HttpMethod.Get,
                            $"http://127.0.0.1:{_activePort}/api/host/events?after={_lastEventSeq}");
                        request.Headers.Add(SessionHeader, _appSession);
                        using var resp = await _http.SendAsync(request, _cts.Token);
                        if (resp.IsSuccessStatusCode)
                        {
                            string json = await resp.Content.ReadAsStringAsync(_cts.Token);
                            using var doc = JsonDocument.Parse(json);
                            var root = doc.RootElement;
                            if (root.TryGetProperty("latest_seq", out var seqEl))
                                _lastEventSeq = seqEl.GetInt32();
                            int unread = root.TryGetProperty("unread_total", out var uEl) ? uEl.GetInt32() : 0;
                            int watching = root.TryGetProperty("watching_count", out var wEl) ? wEl.GetInt32() : 0;
                            bool paused = root.TryGetProperty("scheduler_paused", out var pEl) && pEl.GetBoolean();
                            bool dnd = root.TryGetProperty("desktop_dnd", out var dEl) && dEl.GetBoolean();
                            if (root.TryGetProperty("close_to_tray", out var cEl))
                                _closeToTray = cEl.GetBoolean();
                            _schedulerPaused = paused;
                            bool dark = root.TryGetProperty("theme", out var theme) && theme.GetString() == "dark";
                            _desktopDnd = dnd;

                            if (!IsDisposed)
                            {
                                BeginInvoke(() =>
                                {
                                    UpdateTrayTooltip(watching, unread, paused);
                                    _miPause.Text = paused ? "恢复自动检查" : "暂停自动检查";
                                    _miDnd.Checked = dnd;
                                    if (_trayIcon.ContextMenuStrip is PerchMenu menu) menu.Dark = dark;
                                });
                            }

                            if (root.TryGetProperty("events", out var evArr) && evArr.ValueKind == JsonValueKind.Array)
                            {
                                foreach (var ev in evArr.EnumerateArray())
                                {
                                    var td = new ToastEventData
                                    {
                                        Category = ev.TryGetProperty("category", out var catEl) ? (catEl.GetString() ?? "video") : "video",
                                        BadgeText = ev.TryGetProperty("badge_text", out var bgEl) ? (bgEl.GetString() ?? "蹲更提醒") : "蹲更提醒",
                                        Title = ev.TryGetProperty("title", out var tEl) ? (tEl.GetString() ?? "Perch") : "Perch",
                                        Body = ev.TryGetProperty("body", out var bEl) ? (bEl.GetString() ?? "") : "",
                                        AvatarUrl = ev.TryGetProperty("avatar_url", out var avEl) ? (avEl.GetString() ?? "") : "",
                                        TargetKey = ev.TryGetProperty("target_key", out var tkEl) ? (tkEl.GetString() ?? "") : "",
                                        PmRuleId = ev.TryGetProperty("pm_rule_id", out var pmEl) ? (pmEl.GetString() ?? "") : "",
                                        AppSourceId = ev.TryGetProperty("app_source_id", out var appEl) ? (appEl.GetString() ?? "") : "",
                                        JumpUrl = ev.TryGetProperty("jump_url", out var juEl) ? (juEl.GetString() ?? "") : "",
                                        Sound = !ev.TryGetProperty("sound", out var sndEl) || sndEl.GetBoolean(),
                                        DurationSec = ev.TryGetProperty("duration_sec", out var durEl) ? durEl.GetInt32() : 8,
                                        DarkTheme = ev.TryGetProperty("theme", out var thEl) && string.Equals(thEl.GetString(), "dark", StringComparison.OrdinalIgnoreCase),
                                    };
                                    if (ev.TryGetProperty("tags", out var tgEl) && tgEl.ValueKind == JsonValueKind.Array)
                                    {
                                        foreach (var item in tgEl.EnumerateArray())
                                        {
                                            string s = item.GetString() ?? "";
                                            if (!string.IsNullOrWhiteSpace(s)) td.Tags.Add(s);
                                        }
                                    }
                                    if (string.Equals(td.Category, "app", StringComparison.OrdinalIgnoreCase))
                                    {
                                        if (dnd && !(ev.TryGetProperty("bypass_dnd", out var bypass) && bypass.GetBoolean()))
                                            continue;
                                        td.JumpUrl = "";
                                    }
                                    if (!IsDisposed)
                                    {
                                        BeginInvoke(() =>
                                        {
                                            _lastToastTargetKey = td.TargetKey;
                                            _lastToastPmRuleId = td.PmRuleId;
                                            _lastToastAppSourceId = td.AppSourceId;
                                            _lastToastJumpUrl = td.JumpUrl;
                                            _toastManager.Show(
                                                td,
                                                _activePort,
                                                _http,
                                                Icon,
                                                onOpenApp: d => ShowMainWindow(d.TargetKey, d.PmRuleId, d.AppSourceId),
                                                onOpenExternal: d =>
                                                {
                                                    if (!string.Equals(d.Category, "app", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrWhiteSpace(d.JumpUrl))
                                                    {
                                                        OpenExternal(d.JumpUrl);
                                                    }
                                                    else
                                                    {
                                                        ShowMainWindow(d.TargetKey, d.PmRuleId, d.AppSourceId);
                                                    }
                                                });
                                        });
                                    }
                                }
                            }
                        }
                    }
                }
                catch (OperationCanceledException) when (_cts.IsCancellationRequested) { break; }
                catch { }
                try { await Task.Delay(2500, _cts.Token); } catch { break; }
            }
        });
    }

    private void UpdateTrayTooltip(int watching, int unread, bool paused)
    {
        string text = paused
            ? $"Perch · 已暂停巡检（{watching} 条）"
            : unread > 0
                ? $"Perch · {unread} 条未读更新！"
                : $"Perch · 正在蹲守 {watching} 条";
        // NotifyIcon.Text hard limit is 63 chars on Windows
        if (text.Length > 63) text = text.Substring(0, 63);
        _trayIcon.Text = text;
    }

    private async Task TriggerScanAllAsync()
    {
        if (_activePort <= 0) return;
        try
        {
            using var content = new StringContent("{\"sync_favs\":true}", Encoding.UTF8, "application/json");
            await _http.PostAsync($"http://127.0.0.1:{_activePort}/api/scan-all", content);
        }
        catch { }
    }

    private async Task ToggleSchedulerPauseAsync()
    {
        if (_activePort <= 0) return;
        try
        {
            bool next = !_schedulerPaused;
            using var content = new StringContent($"{{\"scheduler_paused\":{(next ? "true" : "false")}}}", Encoding.UTF8, "application/json");
            await _http.PostAsync($"http://127.0.0.1:{_activePort}/api/settings", content);
            _schedulerPaused = next;
            _miPause.Text = next ? "恢复自动检查" : "暂停自动检查";
        }
        catch { }
    }

    private async Task SetDesktopDndAsync(bool dnd)
    {
        if (_activePort <= 0) return;
        try
        {
            using var content = new StringContent($"{{\"desktop_dnd\":{(dnd ? "true" : "false")}}}", Encoding.UTF8, "application/json");
            await _http.PostAsync($"http://127.0.0.1:{_activePort}/api/settings", content);
            _desktopDnd = dnd;
            _miDnd.Checked = dnd;
        }
        catch { }
    }

    private static bool IsAutoStartEnabled()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(AutoStartRegPath, false);
            return key?.GetValue(AutoStartRegName) != null;
        }
        catch { return false; }
    }

    private async Task SetAutoStartAsync(bool enable)
    {
        if (ProfileSuffix.Length > 0) return;
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(AutoStartRegPath, true);
            if (key != null)
            {
                if (enable)
                {
                    string exe = Environment.ProcessPath ?? Path.Combine(_appDir, "Perch.exe");
                    key.SetValue(AutoStartRegName, $"\"{exe}\" --minimized");
                }
                else
                {
                    key.DeleteValue(AutoStartRegName, false);
                }
            }
            if (_activePort > 0)
            {
                using var content = new StringContent($"{{\"auto_start\":{(enable ? "true" : "false")}}}", Encoding.UTF8, "application/json");
                await _http.PostAsync($"http://127.0.0.1:{_activePort}/api/settings", content);
            }
        }
        catch { }
    }

    private async Task<bool> ProbeHealthAsync(int port, string instanceId)
    {
        try
        {
            using var resp = await _http.GetAsync($"http://127.0.0.1:{port}/api/health");
            if (!resp.IsSuccessStatusCode) return false;
            string body = await resp.Content.ReadAsStringAsync();
            using var doc = JsonDocument.Parse(body);
            return doc.RootElement.GetProperty("service").GetString() == ServiceSignature &&
                doc.RootElement.GetProperty("instance_id").GetString() == instanceId;
        }
        catch { return false; }
    }

    private static bool IsPortFree(int port)
    {
        try
        {
            using var l = new TcpListener(IPAddress.Loopback, port);
            l.Start();
            l.Stop();
            return true;
        }
        catch { return false; }
    }

    private static int PickEphemeralFreePort()
    {
        using var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int p = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return p;
    }

    private void ShutdownOwnedBackend()
    {
        if (!_ownsBackend) return;
        try
        {
            if (_activePort > 0)
            {
                using var cts = new CancellationTokenSource(800);
                using var req = new HttpRequestMessage(HttpMethod.Post, $"http://127.0.0.1:{_activePort}/api/shutdown")
                {
                    Content = new StringContent("{}", Encoding.UTF8, "application/json")
                };
                _http.SendAsync(req, cts.Token).Wait(800);
            }
        }
        catch { }

        try
        {
            if (_backendProc != null && !_backendProc.HasExited)
            {
                if (!_backendProc.WaitForExit(1000))
                    _backendProc.Kill(entireProcessTree: true);
            }
        }
        catch { }

        if (_jobHandle != IntPtr.Zero)
        {
            NativeWin32.CloseHandle(_jobHandle);
            _jobHandle = IntPtr.Zero;
        }
    }

    private void ShowLoading(string msg)
    {
        if (IsDisposed) return;
        if (InvokeRequired) { BeginInvoke(() => ShowLoading(msg)); return; }
        _statusLabel.Text = msg;
        _errorBox.Visible = false;
        _btnBar.Visible = false;
        _overlayPanel.Visible = true;
        _overlayPanel.BringToFront();
    }

    private void ShowError(string msg, string details)
    {
        if (IsDisposed) return;
        if (InvokeRequired) { BeginInvoke(() => ShowError(msg, details)); return; }
        _statusLabel.Text = msg;
        _errorBox.Text = string.IsNullOrWhiteSpace(details) ? msg : details;
        _errorBox.Visible = true;
        _btnBar.Visible = true;
        _overlayPanel.Visible = true;
        _overlayPanel.BringToFront();
    }

    private void AppendLog(string line)
    {
        lock (_logLock)
        {
            _recentLog.Enqueue(line);
            while (_recentLog.Count > 120) _recentLog.Dequeue();
            try { File.AppendAllText(_logPath, line + Environment.NewLine, Encoding.UTF8); } catch { }
        }
    }

    private string GetRecentLogText()
    {
        lock (_logLock) { return string.Join(Environment.NewLine, _recentLog); }
    }

    private void RestoreWindowBounds()
    {
        Size = new Size(_cfg.Width, _cfg.Height);
        try
        {
            if (!File.Exists(_windowStatePath)) return;
            var st = JsonSerializer.Deserialize<WindowStateData>(File.ReadAllText(_windowStatePath, Encoding.UTF8));
            if (st == null || st.Width < 500 || st.Height < 400) return;
            var rect = new Rectangle(st.X, st.Y, st.Width, st.Height);
            bool visible = false;
            foreach (var scr in Screen.AllScreens)
            {
                if (scr.WorkingArea.IntersectsWith(rect)) { visible = true; break; }
            }
            if (visible)
            {
                StartPosition = FormStartPosition.Manual;
                Location = new Point(st.X, st.Y);
                Size = new Size(st.Width, st.Height);
                if (st.Maximized) WindowState = FormWindowState.Maximized;
            }
        }
        catch { }
    }

    protected override bool ShowWithoutActivation => _noActivate;

    private void SaveWindowBounds()
    {
        try
        {
            Rectangle r = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            var st = new WindowStateData
            {
                X = r.X,
                Y = r.Y,
                Width = r.Width,
                Height = r.Height,
                Maximized = WindowState == FormWindowState.Maximized
            };
            File.WriteAllText(_windowStatePath, JsonSerializer.Serialize(st), Encoding.UTF8);
        }
        catch { }
    }
}

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();

        bool startMinimized = false;
        bool noActivate = false;
        Rectangle? overrideBounds = null;
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            if (string.Equals(a, "--minimized", StringComparison.OrdinalIgnoreCase))
                startMinimized = true;
            else if (string.Equals(a, "--no-activate", StringComparison.OrdinalIgnoreCase))
                noActivate = true;
            else if (string.Equals(a, "--bounds", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
            {
                var parts = args[++i].Split(',');
                if (parts.Length == 4 &&
                    int.TryParse(parts[0], out int bx) &&
                    int.TryParse(parts[1], out int by) &&
                    int.TryParse(parts[2], out int bw) &&
                    int.TryParse(parts[3], out int bh))
                {
                    overrideBounds = new Rectangle(bx, by, bw, bh);
                }
            }
        }

        string appDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        var cfg = LoadConfig(appDir);

        using var mutex = new Mutex(true, "Local\\PerchDesktopApp_v2" + PerchForm.ProfileSuffix, out bool createdNew);
        if (!createdNew)
        {
            TryActivateExisting();
            return;
        }

        Application.Run(new PerchForm(cfg, appDir, startMinimized, noActivate, overrideBounds));
    }

    private static PerchHostConfig LoadConfig(string appDir)
    {
        string cfgPath = Path.Combine(appDir, "perch_host.json");
        try
        {
            if (File.Exists(cfgPath))
            {
                var loaded = JsonSerializer.Deserialize<PerchHostConfig>(File.ReadAllText(cfgPath, Encoding.UTF8));
                if (loaded != null) return loaded;
            }
        }
        catch { }
        return new PerchHostConfig();
    }

    private static void TryActivateExisting()
    {
        try
        {
            using var client = new NamedPipeClientStream(".", PerchForm.PipeName, PipeDirection.Out);
            client.Connect(800);
            using var writer = new StreamWriter(client, Encoding.UTF8) { AutoFlush = true };
            writer.WriteLine("ACTIVATE");
        }
        catch { }
    }
}
