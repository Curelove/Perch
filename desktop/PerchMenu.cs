using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;

internal sealed class PerchMenu : ContextMenuStrip
{
    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
    internal bool Dark;

    public PerchMenu(bool dark)
    {
        Dark = dark;
        Font = new Font("Microsoft YaHei UI", 9.5f);
        ShowImageMargin = false;
        ShowCheckMargin = true;
        DropShadowEnabled = true;
    }

    private int Unit(int pixels) => LogicalToDeviceUnits(pixels);
    internal void Prepare()
    {
        Padding = new Padding(Unit(3), Unit(5), Unit(3), Unit(5));
        foreach (ToolStripItem item in Items)
            if (item is ToolStripMenuItem)
                item.Padding = new Padding(Unit(3), Unit(6), Unit(23), Unit(6));
        Renderer = SystemInformation.HighContrast ? new ToolStripSystemRenderer() : new FlatRenderer(this);
    }

    protected override void OnOpening(System.ComponentModel.CancelEventArgs e)
    {
        Prepare();
        base.OnOpening(e);
    }
    protected override void OnOpened(EventArgs e)
    {
        if (OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22000))
        {
            int corners = 2, dark = Dark ? 1 : 0;
            DwmSetWindowAttribute(Handle, 33, ref corners, sizeof(int));
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
        }
        base.OnOpened(e);
    }
    private sealed class FlatRenderer(PerchMenu menu) : ToolStripRenderer
    {
        private Color Ink => menu.Dark ? Color.FromArgb(248,245,242) : Color.FromArgb(41,36,33);
        private Color Line => menu.Dark ? Color.FromArgb(68,66,64) : Color.FromArgb(229,226,223);
        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e) =>
            e.Graphics.Clear(menu.Dark ? Color.FromArgb(36,35,34) : Color.FromArgb(253,252,251));
        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            using var p = new Pen(Line);
            e.Graphics.DrawRectangle(p, 0, 0, menu.Width - 1, menu.Height - 1);
        }
        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            using var p = new Pen(Line);
            int y = e.Item.Height / 2, edge = menu.Unit(8);
            e.Graphics.DrawLine(p, edge, y, e.Item.Width-edge, y);
        }
        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            if (!e.Item.Selected || !e.Item.Enabled) return;
            using var brush = new SolidBrush(menu.Dark ? Color.FromArgb(60,58,56) : Color.FromArgb(237,234,231));
            float d = menu.Unit(9), w = Math.Min(e.Item.Width, menu.Width) - menu.Unit(6), h = e.Item.Height-1;
            using var shape = new GraphicsPath();
            shape.AddArc(2,1,d,d,180,90);
            shape.AddArc(w-d,1,d,d,270,90);
            shape.AddArc(w-d,h-d,d,d,0,90);
            shape.AddArc(2,h-d,d,d,90,90);
            shape.CloseFigure();
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            e.Graphics.FillPath(brush, shape);
        }
        protected override void OnRenderItemCheck(ToolStripItemImageRenderEventArgs e) { }
        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            if (e.Item is ToolStripMenuItem { Checked: true })
            {
                int cy = e.Item.Height / 2;
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using var p = new Pen(menu.Dark ? Color.Salmon : Color.FromArgb(183,61,47), menu.Unit(2));
                e.Graphics.DrawLines(p, new Point[] {new(menu.Unit(10),cy), new(menu.Unit(14),cy+menu.Unit(4)), new(menu.Unit(21),cy-menu.Unit(4))});
            }
            var rect = new Rectangle(menu.Unit(31),0,e.Item.Width-menu.Unit(37),e.Item.Height);
            TextRenderer.DrawText(e.Graphics, e.Text, e.TextFont, rect, e.Item.Enabled ? Ink : SystemColors.GrayText,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
        }
    }
}
