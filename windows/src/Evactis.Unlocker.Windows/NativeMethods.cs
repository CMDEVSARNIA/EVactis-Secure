using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Evactis.Unlocker.Windows;

/// <summary>
/// Win32 declarations. Structure offsets and IOCTL codes were verified against
/// the mingw-w64 Windows headers (windows/tools/winioctl_layout.c).
/// All storage IOCTLs used here are FILE_ANY_ACCESS, so a zero-access handle
/// is enough: no administrator rights needed.
/// </summary>
internal static class NativeMethods
{
    internal const uint IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400;
    internal const uint IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0;
    internal const uint IOCTL_DISK_GET_DRIVE_LAYOUT_EX = 0x00070050;
    internal const uint IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080;

    // STORAGE_DEVICE_DESCRIPTOR
    internal const int SDD_RemovableMedia = 10, SDD_VendorIdOffset = 12, SDD_ProductIdOffset = 16,
        SDD_SerialNumberOffset = 24, SDD_BusType = 28;
    internal const int BusTypeUsb = 7;
    internal const int StoragePropertyQuerySize = 12;

    // DISK_GEOMETRY_EX
    internal const int DGE_DiskSize = 24;

    // DRIVE_LAYOUT_INFORMATION_EX / PARTITION_INFORMATION_EX
    internal const int DLI_PartitionCount = 4, DLI_PartitionEntry = 48, PIE_Size = 144,
        PIE_StartingOffset = 8, PIE_PartitionLength = 16, PIE_PartitionNumber = 24, PIE_MbrPartitionType = 32;
    internal const int PARTITION_STYLE_MBR = 0, PARTITION_STYLE_GPT = 1, PARTITION_STYLE_RAW = 2;

    internal const uint FILE_SHARE_READ = 1, FILE_SHARE_WRITE = 2, OPEN_EXISTING = 3;

    internal const int WM_DEVICECHANGE = 0x0219;
    internal const int DBT_DEVICEARRIVAL = 0x8000, DBT_DEVICEREMOVEPENDING = 0x8003, DBT_DEVICEREMOVECOMPLETE = 0x8004;
    internal const int DBT_DEVTYP_VOLUME = 2, DBT_DEVTYP_DEVICEINTERFACE = 5;
    internal const int SHCNE_DRIVEREMOVED = 0x00000080, SHCNE_DRIVEADD = 0x00000100;
    internal const uint SHCNF_PATHW = 0x0005;
    internal const uint SMTO_ABORTIFHUNG = 0x0002;
    internal static readonly IntPtr HWND_BROADCAST = new(0xFFFF);
    internal const int DEVICE_NOTIFY_WINDOW_HANDLE = 0;

    /// <summary>GUID_DEVINTERFACE_DISK</summary>
    internal static readonly Guid GuidDevinterfaceDisk = new("53f56307-b6bf-11d0-94f2-00a0c91efb8b");

    [StructLayout(LayoutKind.Sequential)]
    internal struct DEV_BROADCAST_VOLUME
    {
        public int dbcv_size;
        public int dbcv_devicetype;
        public int dbcv_reserved;
        public uint dbcv_unitmask;
        public short dbcv_flags;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    internal struct DEV_BROADCAST_DEVICEINTERFACE
    {
        public int dbcc_size;
        public int dbcc_devicetype;
        public int dbcc_reserved;
        public Guid dbcc_classguid;
        public short dbcc_name;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    internal static extern SafeFileHandle CreateFileW(string lpFileName, uint dwDesiredAccess, uint dwShareMode,
        IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool DeviceIoControl(SafeFileHandle hDevice, uint dwIoControlCode,
        byte[]? lpInBuffer, int nInBufferSize, byte[]? lpOutBuffer, int nOutBufferSize,
        out int lpBytesReturned, IntPtr lpOverlapped);

    [DllImport("kernel32.dll")]
    internal static extern uint GetLogicalDrives();

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    internal static extern void SHChangeNotify(int wEventId, uint uFlags, string dwItem1, IntPtr dwItem2);

    [DllImport("user32.dll", SetLastError = true)]
    internal static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, int msg, IntPtr wParam, ref DEV_BROADCAST_VOLUME lParam,
        uint fuFlags, uint uTimeout, out IntPtr lpdwResult);

    [DllImport("user32.dll", SetLastError = true)]
    internal static extern IntPtr RegisterDeviceNotificationW(IntPtr hRecipient, ref DEV_BROADCAST_DEVICEINTERFACE filter, int flags);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    internal static extern bool UnregisterDeviceNotification(IntPtr handle);
}
