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
    public string Category { get; set; } = "video"; // video | pm | test
    public string BadgeText { get; set; } = "蹲更提醒";
    public string Title { get; set; } = "Perch";
    public string Body { get; set; } = "";
    public string AvatarUrl { get; set; } = "";
    public List<string> Tags { get; set; } = new();
    public string TargetKey { get; set; } = "";
    public string PmRuleId { get; set; } = "";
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
    private readonly Action<ToastEventData> _onOpenApp;
    private readonly Action<ToastEventData> _onOpenExternal;
    private readonly System.Windows.Forms.Timer _tickTimer;
    private readonly int _totalMs;
    private int _elapsedMs = 0;
    private bool _hovered = false;
    private Image? _avatarImg;
    private readonly Icon? _fallbackIcon;

    private Rectangle _closeRect;
    private Rectangle _btnOpenRect;
    private Rectangle _btnJumpRect;
    private int _hoverBtn = 0; // 0=none, 1=close, 2=open, 3=jump

    public ToastCardForm(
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

        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        DoubleBuffered = true;
        ClientSize = new Size(392, string.IsNullOrWhiteSpace(BuildTagLine()) ? 142 : 162);
        Cursor = Cursors.Hand;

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
                Invalidate(new Rectangle(0, ClientSize.Height - 5, ClientSize.Width, 5));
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
            g.FillRectangle(barBrush, 0, 0, 4, h);

        // Subtle outer border
        using (var borderPen = new Pen(border, 1f))
            g.DrawRectangle(borderPen, 0, 0, w - 1, h - 1);

        // Circular avatar (44x44)
        var avRect = new Rectangle(16, 16, 44, 44);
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
        _closeRect = new Rectangle(w - 32, 10, 22, 22);
        if (_hoverBtn == 1)
        {
            using var hb = new SolidBrush(btnHover);
            g.FillEllipse(hb, _closeRect);
        }
        using (var xPen = new Pen(muted, 1.5f))
        {
            g.DrawLine(xPen, _closeRect.X + 6, _closeRect.Y + 6, _closeRect.Right - 6, _closeRect.Bottom - 6);
            g.DrawLine(xPen, _closeRect.Right - 6, _closeRect.Y + 6, _closeRect.X + 6, _closeRect.Bottom - 6);
        }

        // Badge pill + timestamp
        int tx = 72;
        int contentW = w - tx - 16;
        using var fBadge = new Font("Microsoft YaHei UI", 8.2f, FontStyle.Bold);
        using var fTitle = new Font("Microsoft YaHei UI", 10f, FontStyle.Bold);
        using var fBody = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Regular);
        using var fMeta = new Font("Microsoft YaHei UI", 8f, FontStyle.Regular);
        using var fBtn = new Font("Microsoft YaHei UI", 8.5f, FontStyle.Bold);

        string badge = string.IsNullOrWhiteSpace(_data.BadgeText) ? "Perch" : _data.BadgeText;
        var badgeSize = TextRenderer.MeasureText(badge, fBadge);
        var badgeRect = new Rectangle(tx, 14, Math.Min(160, badgeSize.Width + 10), 20);
        using (var bp = CreateRoundedRect(badgeRect, 5))
        using (var bb = new SolidBrush(accentSoft))
            g.FillPath(bb, bp);
        TextRenderer.DrawText(g, badge, fBadge, badgeRect, accent, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);

        TextRenderer.DrawText(g, "刚刚", fMeta, new Rectangle(badgeRect.Right + 8, 15, 60, 18), muted, TextFormatFlags.Left | TextFormatFlags.VerticalCenter);

        // Title
        var titleRect = new Rectangle(tx, 38, contentW - 14, 22);
        TextRenderer.DrawText(g, _data.Title, fTitle, titleRect, ink, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);

        // Body (2 lines)
        var bodyRect = new Rectangle(tx, 62, contentW, 38);
        TextRenderer.DrawText(g, _data.Body, fBody, bodyRect, ink2, TextFormatFlags.Left | TextFormatFlags.WordBreak | TextFormatFlags.EndEllipsis);

        // Optional matched reason tags
        string tagLine = BuildTagLine();
        int btnY = h - 38;
        if (!string.IsNullOrWhiteSpace(tagLine))
        {
            var tagRect = new Rectangle(tx, 102, contentW, 18);
            TextRenderer.DrawText(g, tagLine, fMeta, tagRect, muted, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        }

        // Action buttons
        _btnOpenRect = new Rectangle(tx, btnY, 84, 26);
        using (var p1 = CreateRoundedRect(_btnOpenRect, 6))
        using (var b1 = new SolidBrush(_hoverBtn == 2 ? ControlPaint.Dark(accent, 0.08f) : accent))
            g.FillPath(b1, p1);
        TextRenderer.DrawText(g, "打开查看", fBtn, _btnOpenRect, Color.White, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);

        if (!string.IsNullOrWhiteSpace(_data.JumpUrl))
        {
            string jumpLabel = _data.Category == "pm" ? "去 B 站回复" : "去 B 站看";
            _btnJumpRect = new Rectangle(_btnOpenRect.Right + 8, btnY, 90, 26);
            using (var p2 = CreateRoundedRect(_btnJumpRect, 6))
            using (var b2 = new SolidBrush(_hoverBtn == 3 ? btnHover : btnBg))
                g.FillPath(b2, p2);
            using (var p2b = CreateRoundedRect(_btnJumpRect, 6))
            using (var pen2 = new Pen(border, 1f))
                g.DrawPath(pen2, p2b);
            TextRenderer.DrawText(g, jumpLabel, fBtn, _btnJumpRect, ink, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        }
        else
        {
            _btnJumpRect = Rectangle.Empty;
        }

        // Thin progress countdown strip at bottom
        double frac = Math.Clamp(1.0 - (_elapsedMs / (double)_totalMs), 0.0, 1.0);
        int progW = (int)((w - 4) * frac);
        if (progW > 0)
        {
            using var pb = new SolidBrush(Color.FromArgb(140, accent));
            g.FillRectangle(pb, 4, h - 3, progW, 3);
        }
    }

    private static GraphicsPath CreateRoundedRect(Rectangle r, int radius)
    {
        var path = new GraphicsPath();
        int d = radius * 2;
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

    public void Show(
        ToastEventData data,
        int port,
        HttpClient http,
        Icon? fallbackIcon,
        Action<ToastEventData> onOpenApp,
        Action<ToastEventData> onOpenExternal)
    {
        while (_active.Count >= MaxVisible)
        {
            var oldest = _active[0];
            _active.RemoveAt(0);
            try { oldest.Close(); } catch { }
        }

        var card = new ToastCardForm(data, port, http, fallbackIcon, onOpenApp, onOpenExternal);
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

    private void Reflow()
    {
        var area = Screen.PrimaryScreen?.WorkingArea ?? new Rectangle(0, 0, 1920, 1040);
        int curBottom = area.Bottom - MarginBottom;
        for (int i = _active.Count - 1; i >= 0; i--)
        {
            var c = _active[i];
            if (c.IsDisposed) continue;
            int x = area.Right - c.Width - MarginRight;
            int y = curBottom - c.Height;
            c.Location = new Point(x, y);
            curBottom = y - CardGap;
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
