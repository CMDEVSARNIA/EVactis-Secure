using System.Buffers.Binary;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using Evactis.Unlocker.Core;
using Evactis.Unlocker.Core.Drives;
using Evactis.Unlocker.Core.Security;
using Evactis.Unlocker.Core.VeraCrypt;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using static Evactis.Unlocker.Windows.NativeMethods;

namespace Evactis.Unlocker.Windows;

/// <summary>Talks to the installed, unmodified VeraCrypt driver (Decision D5).</summary>
public sealed class VeraCryptDriver : IVeraCryptDriver
{
    private static SafeFileHandle? Open()
    {
        // Same as VeraCrypt.exe: access 0, shared. Mount/unmount are FILE_ANY_ACCESS IOCTLs.
        var h = CreateFileW(DriverProtocol.DevicePath, 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                            IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
        if (h.IsInvalid)
        {
            h.Dispose();
            return null;
        }
        return h;
    }

    public int? GetDriverVersion()
    {
        using var h = Open();
        if (h is null) return null;
        var outBuf = new byte[4];
        return DeviceIoControl(h, DriverProtocol.IoctlGetDriverVersion, null, 0, outBuf, 4, out _, IntPtr.Zero)
            ? BinaryPrimitives.ReadInt32LittleEndian(outBuf)
            : null;
    }

    public void Mount(byte[] mountStruct) => Call(DriverProtocol.IoctlMountVolume, mountStruct);

    public void Unmount(byte[] unmountStruct) => Call(DriverProtocol.IoctlUnmountVolume, unmountStruct);

    private static void Call(uint code, byte[] buffer)
    {
        using var h = Open() ?? throw new InvalidOperationException("The VeraCrypt driver is not running.");
        // In and out share the same pinned buffer, exactly like VeraCrypt.exe.
        if (!DeviceIoControl(h, code, buffer, buffer.Length, buffer, buffer.Length, out _, IntPtr.Zero))
            throw new IOException("VeraCrypt driver call failed.", new Win32Exception(Marshal.GetLastWin32Error()));
    }
}

/// <summary>Finds the installed VeraCrypt version (registry first, then the executable).</summary>
public sealed class VeraCryptInstallation : IVeraCryptInstallation
{
    public Version? ProductVersion { get; } = Detect();

    private static Version? Detect()
    {
        foreach (var key in new[] { @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VeraCrypt" })
        {
            using var k = Registry.LocalMachine.OpenSubKey(key);
            if (k?.GetValue("DisplayVersion") is string s && Version.TryParse(s, out var v))
                return v;
        }
        var exe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "VeraCrypt", "VeraCrypt.exe");
        if (File.Exists(exe))
        {
            var info = FileVersionInfo.GetVersionInfo(exe);
            if (Version.TryParse(info.ProductVersion?.Split(' ')[0], out var v))
                return v;
        }
        return null;
    }
}

/// <summary>Drive letters and Explorer notifications, as VeraCrypt.exe does after mounting.</summary>
public sealed class SystemDrives : ISystemDrives
{
    public uint UsedDriveLetters() => GetLogicalDrives();

    public void NotifyDriveArrived(int driveNumber) => Broadcast(DBT_DEVICEARRIVAL, SHCNE_DRIVEADD, driveNumber);

    public void NotifyDriveRemoved(int driveNumber) => Broadcast(DBT_DEVICEREMOVECOMPLETE, SHCNE_DRIVEREMOVED, driveNumber);

    private static void Broadcast(int message, int shellEvent, int driveNumber)
    {
        SHChangeNotify(shellEvent, SHCNF_PATHW, $"{DriveLetters.ToLetter(driveNumber)}:\\", IntPtr.Zero);
        var dbv = new DEV_BROADCAST_VOLUME
        {
            dbcv_size = Marshal.SizeOf<DEV_BROADCAST_VOLUME>(),
            dbcv_devicetype = DBT_DEVTYP_VOLUME,
            dbcv_unitmask = 1u << driveNumber,
        };
        SendMessageTimeoutW(HWND_BROADCAST, WM_DEVICECHANGE, message, ref dbv, SMTO_ABORTIFHUNG, 100, out _);
    }
}

/// <summary>Enumerates physical disks without administrator rights.</summary>
public static class DiskEnumerator
{
    public static IReadOnlyList<DiskInfo> List(int maxDisks = 32)
    {
        var result = new List<DiskInfo>();
        for (int n = 0; n < maxDisks; n++)
        {
            var d = TryRead(n);
            if (d is not null) result.Add(d);
        }
        return result;
    }

    public static DiskInfo? TryRead(int diskNumber)
    {
        using var h = CreateFileW($@"\\.\PhysicalDrive{diskNumber}", 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                  IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
        if (h.IsInvalid) return null;

        var query = new byte[StoragePropertyQuerySize];            // StorageDeviceProperty, PropertyStandardQuery
        var desc = new byte[1024];
        if (!DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, query, query.Length, desc, desc.Length, out int got, IntPtr.Zero))
            return null;
        bool usb = BinaryPrimitives.ReadInt32LittleEndian(desc.AsSpan(SDD_BusType)) == BusTypeUsb;
        string Str(int offField)
        {
            int off = BinaryPrimitives.ReadInt32LittleEndian(desc.AsSpan(offField));
            if (off <= 0 || off >= got) return "";
            int end = Array.IndexOf(desc, (byte)0, off);
            return Encoding.ASCII.GetString(desc, off, (end < 0 ? got : end) - off).Trim();
        }

        var geo = new byte[256];
        long size = DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, null, 0, geo, geo.Length, out _, IntPtr.Zero)
            ? BinaryPrimitives.ReadInt64LittleEndian(geo.AsSpan(DGE_DiskSize))
            : 0;

        var style = PartitionStyle.Raw;
        var parts = new List<PartitionInfo>();
        var layout = new byte[DLI_PartitionEntry + 128 * PIE_Size];
        if (DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, null, 0, layout, layout.Length, out _, IntPtr.Zero))
        {
            int st = BinaryPrimitives.ReadInt32LittleEndian(layout);
            style = st switch { PARTITION_STYLE_MBR => PartitionStyle.Mbr, PARTITION_STYLE_GPT => PartitionStyle.Gpt, _ => PartitionStyle.Raw };
            int count = Math.Min(BinaryPrimitives.ReadInt32LittleEndian(layout.AsSpan(DLI_PartitionCount)), 128);
            for (int i = 0; i < count; i++)
            {
                var e = layout.AsSpan(DLI_PartitionEntry + i * PIE_Size, PIE_Size);
                parts.Add(new PartitionInfo(
                    BinaryPrimitives.ReadInt32LittleEndian(e[PIE_PartitionNumber..]),
                    BinaryPrimitives.ReadInt64LittleEndian(e[PIE_StartingOffset..]),
                    BinaryPrimitives.ReadInt64LittleEndian(e[PIE_PartitionLength..]),
                    style == PartitionStyle.Mbr ? e[PIE_MbrPartitionType] : (byte)0));
            }
        }
        return new DiskInfo(diskNumber, usb, Str(SDD_VendorIdOffset), Str(SDD_ProductIdOffset),
                            Str(SDD_SerialNumberOffset), size, style, parts);
    }
}

/// <summary>Converts a WPF PasswordBox SecureString to a SecretBuffer without creating a string.</summary>
public static class PasswordReader
{
    public static SecretBuffer FromSecureString(SecureString secure)
    {
        ArgumentNullException.ThrowIfNull(secure);
        IntPtr p = Marshal.SecureStringToGlobalAllocUnicode(secure);
        var chars = GC.AllocateArray<char>(secure.Length, pinned: true);
        try
        {
            Marshal.Copy(p, chars, 0, secure.Length);
            return SecretBuffer.FromChars(chars, DriverProtocol.MaxPasswordBytes);
        }
        finally
        {
            Array.Clear(chars);
            Marshal.ZeroFreeGlobalAllocUnicode(p);
        }
    }
}

/// <summary>Disk arrival/removal notifications for a window (WM_DEVICECHANGE).</summary>
public static class DeviceNotifications
{
    public const int WmDeviceChange = NativeMethods.WM_DEVICECHANGE;
    public const int DeviceArrival = NativeMethods.DBT_DEVICEARRIVAL;
    public const int DeviceRemoveComplete = NativeMethods.DBT_DEVICEREMOVECOMPLETE;

    /// <summary>Register a window for GUID_DEVINTERFACE_DISK arrivals and removals.</summary>
    public static IntPtr RegisterForDisks(IntPtr hwnd)
    {
        var filter = new DEV_BROADCAST_DEVICEINTERFACE
        {
            dbcc_size = Marshal.SizeOf<DEV_BROADCAST_DEVICEINTERFACE>(),
            dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE,
            dbcc_classguid = GuidDevinterfaceDisk,
        };
        IntPtr h = RegisterDeviceNotificationW(hwnd, ref filter, DEVICE_NOTIFY_WINDOW_HANDLE);
        if (h == IntPtr.Zero)
            throw new Win32Exception(Marshal.GetLastWin32Error());
        return h;
    }

    public static void Unregister(IntPtr handle) => UnregisterDeviceNotification(handle);
}
