using System.Windows;
using Evactis.Unlocker.Core;
using Evactis.Unlocker.Core.VeraCrypt;

namespace EvactisUnlocker;

public partial class DrivesWindow : Window
{
    private static DrivesWindow? _open;

    public DrivesWindow()
    {
        InitializeComponent();
        Closed += (_, _) => _open = null;
        Refresh();
    }

    public static void ShowSingle()
    {
        _open ??= new DrivesWindow();
        _open.Show();
        _open.Activate();
    }

    public static void RefreshIfOpen() => _open?.Refresh();

    private void Refresh()
    {
        List.ItemsSource = null;
        List.ItemsSource = App.Current.Mounted.ToList();
        Empty.Visibility = App.Current.Mounted.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        var verdict = App.Current.Service.CheckVeraCrypt();
        VeraCryptStatus.Text = VersionPolicy.Explain(verdict);
    }

    private void Lock_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.Tag is not MountedDrive m) return;
        var status = App.Current.Service.Lock(m.DriveNumber);
        if (status == LockStatus.FilesOpen)
        {
            var answer = MessageBox.Show(
                $"Files on {m.Letter} are still open. Close them and choose Cancel to try again,\n" +
                "or choose OK to lock anyway (unsaved changes in open files will be lost).",
                "Files are open", MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel);
            if (answer != MessageBoxResult.OK) return;
            status = App.Current.Service.Lock(m.DriveNumber, force: true);
        }
        if (status is LockStatus.Locked or LockStatus.NotMounted)
        {
            App.Current.Mounted.Remove(m);
            App.Current.Notify("Drive locked", $"{m.Description} is locked. You can unplug it safely once Windows says so.");
        }
        else
        {
            MessageBox.Show("The drive could not be locked. Close programs using it and try again.", "Evactis Unlocker",
                            MessageBoxButton.OK, MessageBoxImage.Error);
        }
        Refresh();
    }

    private void Rescan_Click(object sender, RoutedEventArgs e) => App.Current.ScanForEvactisDrives();
}
