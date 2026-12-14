namespace Evactis.Unlocker.Core.VeraCrypt;

/// <summary>
/// The VeraCrypt 1.26.x Windows driver interface, as defined in VeraCrypt's
/// src/Common/Apidrvr.h (all structures under #pragma pack(1)). Offsets are
/// verified against a golden layout generated from those headers by
/// windows/tools/vc_struct_layout.py with the mingw-w64 x64 compiler.
/// </summary>
public static class DriverProtocol
{
    /// <summary>Win32 path of the VeraCrypt root device (WIN32_ROOT_PREFIX).</summary>
    public const string DevicePath = @"\\.\VeraCrypt";

    /// <summary>VERSION_NUM reported by TC_IOCTL_GET_DRIVER_VERSION for every 1.26.x release.</summary>
    public const int DriverVersion126 = 0x0126;

    public const int MaxPasswordBytes = 128;   // MAX_PASSWORD (UTF-8 bytes)
    public const int MaxPathChars = 260;       // TC_MAX_PATH, includes the terminator
    public const int MaxLabelChars = 33;

    // TC_IOCTL(CODE) = CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800 + CODE, METHOD_BUFFERED, FILE_ANY_ACCESS)
    public static uint Ioctl(int code) => (0x22u << 16) | (0u << 14) | ((uint)(0x800 + code) << 2) | 0u;

    public static readonly uint IoctlGetDriverVersion = Ioctl(1);
    public static readonly uint IoctlMountVolume = Ioctl(3);
    public static readonly uint IoctlUnmountVolume = Ioctl(4);
    public static readonly uint IoctlGetMountedVolumes = Ioctl(6);
    public static readonly uint IoctlGetVolumeProperties = Ioctl(7);
}

/// <summary>Header key derivation identifiers (enum in src/Common/Crypto.h).</summary>
public enum Prf
{
    Autodetect = 0,
    Sha512 = 1,
    Whirlpool = 2,
    Sha256 = 3,
    Blake2s = 4,
    Streebog = 5,
    Argon2 = 6,
}

/// <summary>Driver return codes (ERR_* in src/Common/Tcdefs.h) that the Unlocker handles.</summary>
public enum DriverError
{
    Success = 0,
    OsError = 1,
    PasswordWrong = 3,
    DriveNotFound = 5,
    FilesOpen = 6,
    VolumeAlreadyMounted = 21,
    AccessDenied = 26,
    UserAbort = 33,
}

/// <summary>Byte offsets inside MOUNT_STRUCT (982 bytes, packed).</summary>
public static class MountLayout
{
    public const int Size = 982;
    public const int ReturnCode = 0;
    public const int FilesystemDirty = 4;
    public const int ReadOnlyAfterAccessDenied = 8;
    public const int ReadOnlyAfterDeviceWriteProtected = 12;
    public const int Volume = 16;                        // wchar_t[260]
    public const int PasswordLength = 536;               // Password.Length (uint32)
    public const int PasswordText = 540;                 // Password.Text[129]
    public const int PasswordStructSize = 136;
    public const int Cache = 672;
    public const int DosDriveNo = 676;
    public const int BytesPerSector = 680;
    public const int MountReadOnly = 684;
    public const int MountRemovable = 688;
    public const int ExclusiveAccess = 692;
    public const int MountManager = 696;
    public const int PreserveTimestamp = 700;
    public const int PartitionInInactiveSysEncScope = 704;
    public const int PartitionInInactiveSysEncScopeDriveNo = 708;
    public const int SystemFavorite = 712;
    public const int ProtectHiddenVolume = 716;
    public const int ProtectedHidVolPassword = 720;      // Password (136)
    public const int UseBackupHeader = 856;
    public const int RecoveryMode = 860;
    public const int Pkcs5Prf = 864;
    public const int ProtectedHidVolPkcs5Prf = 868;
    public const int ReadOnlyAfterPartialSysEnc = 872;
    public const int BytesPerPhysicalSector = 876;
    public const int VolumePim = 880;
    public const int ProtectedHidVolPim = 884;
    public const int Label = 888;                        // wchar_t[33]
    public const int IsNtfs = 954;
    public const int DriverSetLabel = 958;
    public const int CachePim = 962;
    public const int MaximumTransferLength = 966;
    public const int MaximumPhysicalPages = 970;
    public const int AlignmentMask = 974;
    public const int VolumeMasterKeyVulnerable = 978;
}

/// <summary>Byte offsets inside UNMOUNT_STRUCT (16 bytes, packed).</summary>
public static class UnmountLayout
{
    public const int Size = 16;
    public const int DosDriveNo = 0;
    public const int IgnoreOpenFiles = 4;
    public const int HiddenVolumeProtectionTriggered = 8;
    public const int ReturnCode = 12;
}
