using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Media;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PerchHost;

public sealed class ToastEventData
{
    public string Category { get; set; } = "video"; // video | pm | app | test
    public string BadgeText { get; set; } = "蹲更提醒";
    public string Title { get; set; } = "Perch";
    public string Body { get; set; } = "";
    public string AvatarUrl { get; set; } = "";
    public List<string> Tags { get; set; } = new();
    public string TargetKey { get; set; } = "";
    public string PmRuleId { get; set; } = "";
    public string AppSourceId { get; set; } = "";
    public string JumpUrl { get; set; } = "";
    public bool Sound { get; set; } = true;
    public int DurationSec { get; set; } = 8;
    public bool DarkTheme { get; set; } = false;
}

internal static class ToastChimePlayer
{
    private static readonly object _lock = new();
    private static byte[]? _wavBytes;

    public static void PlayGentleChime()
    {
        _ = Task.Run(() =>
        {
            try
            {
                byte[] wav = EnsureWav();
                using var ms = new MemoryStream(wav, writable: false);
                using var sp = new SoundPlayer(ms);
                sp.PlaySync();
            }
            catch { }
        });
    }

    private static byte[] EnsureWav()
    {
        lock (_lock)
        {
            if (_wavBytes != null) return _wavBytes;
            const int sampleRate = 44100;
            const double totalSec = 0.34;
            int totalSamples = (int)(sampleRate * totalSec);
            short[] pcm = new short[totalSamples];

            // Warm two-note soft bell chime: D5 (587.33 Hz) -> A5 (880.0 Hz)
            double[] freqs = { 587.33, 880.0 };
            double[] starts = { 0.0, 0.11 };
            double[] decays = { 10.5, 8.5 };

            for (int i = 0; i < totalSamples; i++)
            {
                double t = i / (double)sampleRate;
                double sample = 0.0;
                for (int n = 0; n < freqs.Length; n++)
                {
                    double dt = t - starts[n];
                    if (dt < 0) continue;
                    double attack = Math.Min(1.0, dt / 0.008);
                    double env = attack * Math.Exp(-decays[n] * dt);
                    double f = freqs[n];
                    double tone = Math.Sin(2.0 * Math.PI * f * dt) * 0.78
                                + Math.Sin(2.0 * Math.PI * (f * 2.0) * dt) * 0.16
                                + Math.Sin(2.0 * Math.PI * (f * 3.0) * dt) * 0.06;
                    sample += env * tone;
                }
                double scaled = Math.Clamp(sample * 0.22, -0.95, 0.95);
                pcm[i] = (short)(scaled * short.MaxValue);
            }

            using var ms = new MemoryStream();
            using var bw = new BinaryWriter(ms);
            int dataBytes = pcm.Length * 2;
            bw.Write("RIFF".ToCharArray());
            bw.Write(36 + dataBytes);
            bw.Write("WAVE".ToCharArray());
            bw.Write("fmt ".ToCharArray());
            bw.Write(16);
            bw.Write((short)1); // PCM
            bw.Write((short)1); // Mono
            bw.Write(sampleRate);
            bw.Write(sampleRate * 2);
            bw.Write((short)2);
            bw.Write((short)16);
            bw.Write("data".ToCharArray());
            bw.Write(dataBytes);
            foreach (short s in pcm) bw.Write(s);
            _wavBytes = ms.ToArray();
            return _wavBytes;
        }
    }
}

internal sealed class ToastCardForm : Form
{
    private const int WS_EX_NOACTIVATE = 0x08000000;
    private const int WS_EX_TOOLWINDOW = 0x00000080;
    private const int WS_EX_TOPMOST = 0x00000008;
    private const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
    private const int DWMWCP_ROUND = 2;

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    private readonly ToastEventData _data;
    internal bool IsApp => _data.Category == "app";
    private readonly Action<ToastEventData> _onOpenApp;
    private readonly Action<ToastEventData> _onOpenExternal;
    private readonly System.Windows.Forms.Timer _tickTimer;
    private readonly int _totalMs;
    private int _elapsedMs = 0;
    private bool _hovered = false;
    private Image? _avatarImg;
    private readonly Icon? _fallbackIcon;

    private Rectangle _avatarRect;
    private Rectangle _closeRect;
    private Rectangle _titleRect;
    private Rectangle _bodyRect;
    private Rectangle _tagRect;
    private Rectangle _btnOpenRect;
    private Rectangle _btnJumpRect;
    private int _accentBarW;
    private int _tx;
    private int _contentW;
    private int _badgeY;
    private int _badgeH;
    private int _badgeMaxW;
    private int _badgePadX;
    private int _badgeRadius;
    private int _metaOffsetX;
    private int _metaY;
    private int _metaW;
    private int _metaH;
    private int _btnRadius;
    private int _progH;
    private int _hoverBtn = 0; // 0=none, 1=close, 2=open, 3=jump

    private float DpiScale => DeviceDpi > 0 ? DeviceDpi / 96f : 1f;
    private int S(float px) => (int)Math.Round(px * DpiScale);

    public ToastCardForm(
        Rectangle workArea,
        ToastEventData data,
        int port,
        HttpClient http,
        Icon? fallbackIcon,
        Action<ToastEventData> onOpenApp,
        Action<ToastEventData> onOpenExternal)
    {
        _data = data;
        _fallbackIcon = fallbackIcon;
        _onOpenApp = onOpenApp;
        _onOpenExternal = onOpenExternal;
        _totalMs = Math.Clamp(data.DurationSec, 4, 20) * 1000;

        // Create the native handle well inside the destination monitor, even
        // when its taskbar sits below the primary display's physical bounds.
        StartPosition = FormStartPosition.Manual;
        Location = new Point(workArea.Left + workArea.Width / 2, workArea.Top + workArea.Height / 2);
        AutoScaleMode = AutoScaleMode.None;
        ControlBox = false;
        Text = "";
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        DoubleBuffered = true;
        Cursor = Cursors.Hand;
        ComputeLayout(resizeForm: true);

        HandleCreated += (_, _) =>
        {
            try
            {
                int pref = DWMWCP_ROUND;
                DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref pref, sizeof(int));
            }
            catch { }
        };

        _tickTimer = new System.Windows.Forms.Timer { Interval = 50 };
        _tickTimer.Tick += (_, _) =>
        {
            if (!_hovered)
            {
                _elapsedMs += 50;
                if (_elapsedMs >= _totalMs)
                {
                    _tickTimer.Stop();
                    Close();
                    return;
                }
                int stripH = Math.Max(5, S(5));
                Invalidate(new Rectangle(0, ClientSize.Height - stripH, ClientSize.Width, stripH));
            }
        };
        _tickTimer.Start();

        MouseEnter += (_, _) => { _hovered = true; };
        MouseLeave += (_, _) => { _hovered = false; _hoverBtn = 0; Invalidate(); };
        MouseMove += (_, e) =>
        {
            int next = _closeRect.Contains(e.Location) ? 1
                     : _btnOpenRect.Contains(e.Location) ? 2
                     : (!_btnJumpRect.IsEmpty && _btnJumpRect.Contains(e.Location)) ? 3
                     : 0;
            if (next != _hoverBtn)
            {
                _hoverBtn = next;
                Invalidate();
            }
        };
        MouseClick += (_, e) =>
        {
            if (e.Button != MouseButtons.Left) return;
            if (_closeRect.Contains(e.Location))
            {
                Close();
                return;
            }
            if (!_btnJumpRect.IsEmpty && _btnJumpRect.Contains(e.Location))
            {
                _onOpenExternal(_data);
                Close();
                return;
            }
            _onOpenApp(_data);
            Close();
        };

        FormClosed += (_, _) =>
        {
            _tickTimer.Stop();
            _tickTimer.Dispose();
            _avatarImg?.Dispose();
            _avatarImg = null;
        };

        if (!string.IsNullOrWhiteSpace(data.AvatarUrl) && port > 0)
        {
            _ = LoadAvatarAsync(http, port, data.AvatarUrl);
        }
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.ExStyle |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
            return cp;
        }
    }

    private string BuildTagLine()
    {
        if (_data.Tags == null || _data.Tags.Count == 0) return "";
        return string.Join(" · ", _data.Tags);
    }

    private void ComputeLayout(bool resizeForm = true)
    {
        bool hasTags = !string.IsNullOrWhiteSpace(BuildTagLine());
        if (resizeForm)
        {
            Size target = new Size(S(392), S(hasTags ? 162 : 142));
            if (Size != target)
                Size = target;
        }

        int w = ClientSize.Width;
        int h = ClientSize.Height;

        _accentBarW = Math.Max(3, S(4));
        _avatarRect = new Rectangle(S(16), S(16), S(44), S(44));
        _closeRect = new Rectangle(w - S(32), S(10), S(22), S(22));
        _tx = S(72);
        _contentW = Math.Max(S(120), w - _tx - S(16));

        _badgeY = S(14);
        _badgeH = S(20);
        _badgeMaxW = S(160);
        _badgePadX = S(10);
        _badgeRadius = Math.Max(3, S(5));

        _metaOffsetX = S(8);
        _metaY = S(15);
        _metaW = S(60);
        _metaH = S(18);

        _titleRect = new Rectangle(_tx, S(38), Math.Max(S(80), _contentW - S(14)), S(22));
        _bodyRect = new Rectangle(_tx, S(62), _contentW, S(38));
        _tagRect = new Rectangle(_tx, S(102), _contentW, S(18));

        int btnY = h - S(38);
        int btnH = S(26);
        _btnRadius = Math.Max(3, S(6));
        _progH = Math.Max(2, S(3));

        bool isApp = string.Equals(_data.Category, "app", StringComparison.OrdinalIgnoreCase);
        _btnOpenRect = new Rectangle(_tx, btnY, S(isApp ? 92 : 84), btnH);
        if (!isApp && !string.IsNullOrWhiteSpace(_data.JumpUrl))
        {
            _btnJumpRect = new Rectangle(_btnOpenRect.Right + S(8), btnY, S(90), btnH);
        }
        else
        {
            _btnJumpRect = Rectangle.Empty;
        }
    }

    protected override void OnLoad(EventArgs e)
    {
        base.OnLoad(e);
        ComputeLayout(resizeForm: true);
    }

    protected override void OnDpiChanged(DpiChangedEventArgs e)
    {
        base.OnDpiChanged(e);
        ComputeLayout(resizeForm: true);
        Invalidate();
    }

    private async Task LoadAvatarAsync(HttpClient http, int port, string rawUrl)
    {
        try
        {
            string url = $"http://127.0.0.1:{port}/api/image?url={Uri.EscapeDataString(rawUrl)}";
            byte[] bytes = await http.GetByteArrayAsync(url);
            using var ms = new MemoryStream(bytes);
            using var loaded = Image.FromStream(ms);
            var bmp = new Bitmap(loaded);
            if (!IsDisposed)
            {
                BeginInvoke(() =>
                {
                    if (IsDisposed) { bmp.Dispose(); return; }
                    _avatarImg?.Dispose();
                    _avatarImg = bmp;
                    Invalidate();
                });
            }
            else
            {
                bmp.Dispose();
            }
        }
        catch { }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        ComputeLayout(resizeForm: false);
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;

        bool dark = _data.DarkTheme;
        Color bg = dark ? Color.FromArgb(36, 29, 26) : Color.FromArgb(255, 253, 249);
        Color border = dark ? Color.FromArgb(64, 52, 46) : Color.FromArgb(225, 213, 196);
        Color ink = dark ? Color.FromArgb(242, 233, 223) : Color.FromArgb(42, 30, 27);
        Color ink2 = dark ? Color.FromArgb(205, 191, 178) : Color.FromArgb(92, 78, 71);
        Color muted = dark ? Color.FromArgb(154, 139, 128) : Color.FromArgb(138, 123, 113);
        Color accent = dark ? Color.FromArgb(224, 101, 75) : Color.FromArgb(200, 70, 55);
        Color accentSoft = dark ? Color.FromArgb(52, 34, 30) : Color.FromArgb(249, 236, 232);
        Color btnBg = dark ? Color.FromArgb(48, 39, 35) : Color.FromArgb(245, 240, 231);
        Color btnHover = dark ? Color.FromArgb(62, 51, 46) : Color.FromArgb(236, 228, 215);

        int w = ClientSize.Width;
        int h = ClientSize.Height;

        using (var bgBrush = new SolidBrush(bg))
            g.FillRectangle(bgBrush, 0, 0, w, h);

        // Left warm accent bar
        using (var barBrush = new SolidBrush(accent))
            g.FillRectangle(barBrush, 0, 0, _accentBarW, h);

        // Subtle outer border
        using (var borderPen = new Pen(border, 1f))
            g.DrawRectangle(borderPen, 0, 0, w - 1, h - 1);

        // Circular avatar
        var avRect = _avatarRect;
        if (_avatarImg != null)
        {
            using var path = new GraphicsPath();
            path.AddEllipse(avRect);
            var state = g.Save();
            g.SetClip(path);
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.DrawImage(_avatarImg, avRect);
            g.Restore(state);
            using var ring = new Pen(border, 1f);
            g.DrawEllipse(ring, avRect);
        }
        else
        {
            using var path = new GraphicsPath();
            path.AddEllipse(avRect);
            var state = g.Save();
            g.SetClip(path);
            using (var avBg = new SolidBrush(accent))
                g.FillEllipse(avBg, avRect);
            if (_fallbackIcon != null)
            {
                using var icoBmp = _fallbackIcon.ToBitmap();
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.DrawImage(icoBmp, avRect);
            }
            g.Restore(state);
        }

        // Top-right close button
        if (_hoverBtn == 1)
        {
            using var hb = new SolidBrush(btnHover);
            g.FillEllipse(hb, _closeRect);
        }
        int xPad = Math.Max(4, S(6));
        using (var xPen = new Pen(muted, Math.Max(1.2f, 1.5f * DpiScale)))
        {
            g.DrawLine(xPen, _closeRect.X + xPad, _closeRect.Y + xPad, _closeRect.Right - xPad, _closeRect.Bottom - xPad);
            g.DrawLine(xPen, _closeRect.Right - xPad, _closeRect.Y + xPad, _closeRect.X + xPad, _closeRect.Bottom - xPad);
        }

        // Badge pill + timestamp
        // Match text to the same monitor as the card, not the primary display's GDI DPI.
        Font CardFont(float points, FontStyle style = FontStyle.Regular) =>
            new("Microsoft YaHei UI", points * DeviceDpi / 72f, style, GraphicsUnit.Pixel);
        using var fBadge = CardFont(8.2f, FontStyle.Bold);
        using var fTitle = CardFont(10f, FontStyle.Bold);
        using var fBody = CardFont(8.8f);
        using var fMeta = CardFont(8f);
        using var fBtn = CardFont(8.5f, FontStyle.Bold);

        string badge = string.IsNullOrWhiteSpace(_data.BadgeText) ? "Perch" : _data.BadgeText;
        var badgeSize = TextRenderer.MeasureText(
            g,
            badge,
            fBadge,
            new Size(int.MaxValue, int.MaxValue),
            TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);
        var badgeRect = new Rectangle(_tx, _badgeY, Math.Min(_badgeMaxW, badgeSize.Width + _badgePadX), _badgeH);
        using (var bp = CreateRoundedRect(badgeRect, _badgeRadius))
        using (var bb = new SolidBrush(accentSoft))
            g.FillPath(bb, bp);
        TextRenderer.DrawText(
            g,
            badge,
            fBadge,
            badgeRect,
            accent,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);

        TextRenderer.DrawText(
            g,
            "刚刚",
            fMeta,
            new Rectangle(badgeRect.Right + _metaOffsetX, _metaY, _metaW, _metaH),
            muted,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);

        // Title
        TextRenderer.DrawText(
            g,
            _data.Title,
            fTitle,
            _titleRect,
            ink,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);

        // Body (2 lines)
        TextRenderer.DrawText(
            g,
            _data.Body,
            fBody,
            _bodyRect,
            ink2,
            TextFormatFlags.Left | TextFormatFlags.WordBreak | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);

        // Optional matched reason tags
        string tagLine = BuildTagLine();
        if (!string.IsNullOrWhiteSpace(tagLine))
        {
            TextRenderer.DrawText(
                g,
                tagLine,
                fMeta,
                _tagRect,
                muted,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
        }

        // Action buttons
        bool isApp = string.Equals(_data.Category, "app", StringComparison.OrdinalIgnoreCase);
        using (var p1 = CreateRoundedRect(_btnOpenRect, _btnRadius))
        using (var b1 = new SolidBrush(_hoverBtn == 2 ? ControlPaint.Dark(accent, 0.08f) : accent))
            g.FillPath(b1, p1);
        TextRenderer.DrawText(
            g,
            isApp ? "打开 Perch" : "打开查看",
            fBtn,
            _btnOpenRect,
            Color.White,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);

        if (!_btnJumpRect.IsEmpty)
        {
            string jumpLabel = _data.Category == "pm" ? "去 B 站回复" : "去 B 站看";
            using (var p2 = CreateRoundedRect(_btnJumpRect, _btnRadius))
            using (var b2 = new SolidBrush(_hoverBtn == 3 ? btnHover : btnBg))
                g.FillPath(b2, p2);
            using (var p2b = CreateRoundedRect(_btnJumpRect, _btnRadius))
            using (var pen2 = new Pen(border, 1f))
                g.DrawPath(pen2, p2b);
            TextRenderer.DrawText(
                g,
                jumpLabel,
                fBtn,
                _btnJumpRect,
                ink,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }

        // Thin progress countdown strip at bottom
        double frac = Math.Clamp(1.0 - (_elapsedMs / (double)_totalMs), 0.0, 1.0);
        int progW = (int)((w - _accentBarW) * frac);
        if (progW > 0)
        {
            using var pb = new SolidBrush(Color.FromArgb(140, accent));
            g.FillRectangle(pb, _accentBarW, h - _progH, progW, _progH);
        }
    }

    private static GraphicsPath CreateRoundedRect(Rectangle r, int radius)
    {
        var path = new GraphicsPath();
        int rad = Math.Max(1, Math.Min(radius, Math.Min(r.Width, r.Height) / 2));
        int d = rad * 2;
        path.AddArc(r.X, r.Y, d, d, 180, 90);
        path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
}

internal sealed class ToastCardManager
{
    private readonly List<ToastCardForm> _active = new();
    private const int MarginRight = 18;
    private const int MarginBottom = 18;
    private const int CardGap = 10;
    private const int MaxVisible = 3;
    private readonly Rectangle? _displayBounds;

    public ToastCardManager(Rectangle? displayBounds) => _displayBounds = displayBounds;

    public void Show(
        ToastEventData data,
        int port,
        HttpClient http,
        Icon? fallbackIcon,
        Action<ToastEventData> onOpenApp,
        Action<ToastEventData> onOpenExternal)
    {
        if (_active.Count >= MaxVisible)
        {
            // Keep Bilibili's three slots available even during an app burst.
            int index = _active.FindIndex(card => card.IsApp);
            if (index < 0 && data.Category == "app") return;
            var victim = _active[Math.Max(0, index)];
            victim.Close();
        }

        var card = new ToastCardForm(WorkArea, data, port, http, fallbackIcon, onOpenApp, onOpenExternal);
        _ = card.Handle;
        card.SizeChanged += (_, _) => Reflow();
        card.FormClosed += (_, _) =>
        {
            _active.Remove(card);
            Reflow();
        };
        _active.Add(card);
        Reflow();
        card.Show();
        if (data.Sound) ToastChimePlayer.PlayGentleChime();
    }

    private Rectangle WorkArea => (_displayBounds.HasValue ? Screen.FromRectangle(_displayBounds.Value) :
        Screen.PrimaryScreen)?.WorkingArea ?? SystemInformation.WorkingArea;

    private void Reflow()
    {
        var area = WorkArea;
        float baseScale = _active.Count > 0 && !_active[0].IsDisposed && _active[0].DeviceDpi > 0
            ? _active[0].DeviceDpi / 96f
            : 1f;
        int marginRight = (int)Math.Round(MarginRight * baseScale);
        int marginBottom = (int)Math.Round(MarginBottom * baseScale);
        int cardGap = (int)Math.Round(CardGap * baseScale);
        int curBottom = area.Bottom - marginBottom;
        for (int i = _active.Count - 1; i >= 0; i--)
        {
            var c = _active[i];
            if (c.IsDisposed) continue;
            int x = area.Right - c.Width - marginRight;
            int y = curBottom - c.Height;
            c.Location = new Point(x, y);
            curBottom = y - cardGap;
        }
    }

    public void CloseAll()
    {
        foreach (var c in _active.ToArray())
        {
            try { c.Close(); } catch { }
        }
        _active.Clear();
    }
}
