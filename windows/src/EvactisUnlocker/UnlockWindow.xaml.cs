using System.Windows;
using System.Windows.Input;
using Evactis.Unlocker.Core;
using Evactis.Unlocker.Core.Drives;
using Evactis.Unlocker.Core.Security;
using Evactis.Unlocker.Windows;

namespace EvactisUnlocker;

public partial class UnlockWindow : Window
{
    private readonly DiskInfo _disk;

    public UnlockWindow(DiskInfo disk, DriveKind kind)
    {
        InitializeComponent();
        _disk = disk;
        // Vendor/product/serial come from the USB device itself: shown as plain text only.
        DriveTitle.Text = disk.Describe();
        DriveSerial.Text = string.IsNullOrEmpty(disk.Serial) ? "no serial number" : disk.Serial;
        DriveHint.Text = kind == DriveKind.PossiblyEvactisWholeDisk
            ? "Windows cannot read this drive. If it is an Evactis drive, enter its password. Never let Windows format it."
            : "Encrypted with Evactis.";
        Loaded += (_, _) => Password.Focus();
    }

    private void Password_KeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter) Unlock_Click(sender, e);
    }

    private async void Unlock_Click(object sender, RoutedEventArgs e)
    {
        if (Password.SecurePassword.Length == 0)
        {
            Status.Text = "Enter the drive password.";
            return;
        }
        SecretBuffer secret;
        try
        {
            secret = PasswordReader.FromSecureString(Password.SecurePassword);
        }
        catch (ArgumentException ex)
        {
            Status.Text = ex.Message;
            return;
        }
        finally
        {
            Password.Clear();
        }

        bool readOnly = ReadOnlyBox.IsChecked == true;
        SetBusy(true, "Checking the password. This takes a few seconds…");
        UnlockOutcome outcome;
        try
        {
            // Key derivation (Argon2id) runs in the driver and takes seconds: keep the UI responsive.
            outcome = await Task.Run(() => App.Current.Service.Unlock(_disk, secret, readOnly));
        }
        finally
        {
            secret.Dispose();
            SetBusy(false, null);
        }

        if (outcome.Status == UnlockStatus.Unlocked && outcome.DriveLetter is char letter)
        {
            App.Current.OnUnlocked(new MountedDrive(letter - 'A', _disk.DiskNumber, _disk.Serial, _disk.Describe()));
            if (outcome.Detail is not null)
                App.Current.Notify("Drive unlocked", outcome.Detail);
            Close();
            return;
        }
        Status.Text = outcome.Message;
        Password.Focus();
    }

    private void SetBusy(bool busy, string? text)
    {
        Busy.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        UnlockButton.IsEnabled = !busy;
        Password.IsEnabled = !busy;
        if (text is not null) Status.Text = text;
    }

    private void Cancel_Click(object sender, RoutedEventArgs e) => Close();
}
