using System.Diagnostics;
using System.Windows;
using System.Windows.Interop;
using Evactis.Unlocker.Core;
using Evactis.Unlocker.Core.Drives;
using Evactis.Unlocker.Core.VeraCrypt;
using Evactis.Unlocker.Windows;
using Forms = System.Windows.Forms;

namespace EvactisUnlocker;

/// <summary>A drive Evactis Unlocker has mounted in this session.</summary>
public sealed record MountedDrive(int DriveNumber, int DiskNumber, string Serial, string Description)
{
    public string Letter => $"{DriveLetters.ToLetter(DriveNumber)}:";
}

public partial class App : Application
{
    private Mutex? _single;
    private EventWaitHandle? _showRequest;
    private Forms.NotifyIcon? _tray;
    private HwndSource? _watcher;
    private IntPtr _notifyHandle;
    private readonly HashSet<int> _promptedDisks = new();

    internal UnlockService Service { get; } =
        new(new VeraCryptDriver(), new VeraCryptInstallation(), new SystemDrives());

    internal List<MountedDrive> Mounted { get; } = new();

    internal static new App Current => (App)Application.Current;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        _single = new Mutex(true, @"Local\EvactisUnlocker", out bool first);
        // A second launch (Start menu, desktop shortcut) asks the running copy
        // to show its drives window instead of silently exiting.
        _showRequest = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\EvactisUnlocker.Show");
        if (!first)
        {
            _showRequest.Set();
            Shutdown();
            return;
        }
        var listener = new Thread(() =>
        {
            while (_showRequest.WaitOne())
                Dispatcher.BeginInvoke(new Action(ShowDrives));
        }) { IsBackground = true, Name = "show-request" };
        listener.Start();
        // "--background": started at sign-in, stay in the notification area.
        bool background = e.Args.Contains("--background", StringComparer.OrdinalIgnoreCase);

        _tray = new Forms.NotifyIcon
        {
            Icon = LoadBrandIcon(),
            Text = "Evactis Unlocker",
            Visible = true,
            ContextMenuStrip = new Forms.ContextMenuStrip(),
        };
        _tray.ContextMenuStrip.Items.Add("Evactis drives…", null, (_, _) => ShowDrives());
        _tray.ContextMenuStrip.Items.Add("Exit", null, (_, _) => ExitApp());
        _tray.DoubleClick += (_, _) => ShowDrives();

        StartDeviceWatcher();

        var verdict = Service.CheckVeraCrypt();
        if (verdict != VersionVerdict.Supported)
            Notify("Evactis Unlocker needs attention", VersionPolicy.Explain(verdict));

        ScanForEvactisDrives();
        if (!background)
            ShowDrives();
    }

    private static System.Drawing.Icon LoadBrandIcon()
    {
        var info = GetResourceStream(new Uri("pack://application:,,,/Assets/evactis.ico"));
        using var s = info.Stream;
        return new System.Drawing.Icon(s, Forms.SystemInformation.SmallIconSize);
    }

    // ------------------------------------------------------------- devices

    private void StartDeviceWatcher()
    {
        var p = new HwndSourceParameters("EvactisUnlockerDeviceWatcher") { Width = 0, Height = 0, WindowStyle = 0 };
        _watcher = new HwndSource(p);
        _watcher.AddHook(WndProc);
        _notifyHandle = DeviceNotifications.RegisterForDisks(_watcher.Handle);
    }

    private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        if (msg == DeviceNotifications.WmDeviceChange)
        {
            int evt = wParam.ToInt32();
            if (evt == DeviceNotifications.DeviceArrival)
                Dispatcher.BeginInvoke(ScanForEvactisDrives);
            else if (evt == DeviceNotifications.DeviceRemoveComplete)
                Dispatcher.BeginInvoke(HandleRemovals);
        }
        return IntPtr.Zero;
    }

    /// <summary>Offer to unlock each newly seen Evactis candidate once.</summary>
    internal void ScanForEvactisDrives()
    {
        var disks = DiskEnumerator.List();
        _promptedDisks.IntersectWith(disks.Select(d => d.DiskNumber));
        foreach (var d in disks)
        {
            var kind = DriveClassifier.Classify(d);
            if (kind is not (DriveKind.EvactisPartition or DriveKind.PossiblyEvactisWholeDisk))
                continue;
            if (Mounted.Any(m => m.DiskNumber == d.DiskNumber) || !_promptedDisks.Add(d.DiskNumber))
                continue;
            new UnlockWindow(d, kind).Show();
        }
    }

    /// <summary>A drive was unplugged: dismount anything we had mounted from it.</summary>
    private void HandleRemovals()
    {
        var present = DiskEnumerator.List().Select(d => (d.DiskNumber, d.Serial)).ToHashSet();
        foreach (var m in Mounted.Where(m => !present.Contains((m.DiskNumber, m.Serial))).ToList())
        {
            Service.Lock(m.DriveNumber, force: true);
            Mounted.Remove(m);
            Notify("Drive removed without locking",
                   $"{m.Description} ({m.Letter}) was unplugged while unlocked. Recently saved changes may be incomplete. Always lock before unplugging.");
        }
        DrivesWindow.RefreshIfOpen();
    }

    // ----------------------------------------------------------------- UI

    internal void OnUnlocked(MountedDrive m)
    {
        Mounted.Add(m);
        DrivesWindow.RefreshIfOpen();
        Process.Start(new ProcessStartInfo("explorer.exe", $"{m.Letter}\\") { UseShellExecute = true });
    }

    internal void Notify(string title, string text) =>
        _tray?.ShowBalloonTip(8000, title, text, Forms.ToolTipIcon.Info);

    private static void ShowDrives() => DrivesWindow.ShowSingle();

    private void ExitApp()
    {
        if (Mounted.Count > 0 &&
            MessageBox.Show("Evactis drives are still unlocked. Lock them all and exit?", "Evactis Unlocker",
                            MessageBoxButton.OKCancel, MessageBoxImage.Warning) != MessageBoxResult.OK)
            return;
        foreach (var m in Mounted.ToList())
            if (Service.Lock(m.DriveNumber) == LockStatus.Locked) Mounted.Remove(m);
        if (Mounted.Count > 0)
        {
            MessageBox.Show("Some drives have open files and are still unlocked. Close the files, then exit again.",
                            "Evactis Unlocker", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        Shutdown();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        if (_notifyHandle != IntPtr.Zero) DeviceNotifications.Unregister(_notifyHandle);
        _watcher?.Dispose();
        if (_tray is not null) { _tray.Visible = false; _tray.Dispose(); }
        _single?.Dispose();
        base.OnExit(e);
    }
}
