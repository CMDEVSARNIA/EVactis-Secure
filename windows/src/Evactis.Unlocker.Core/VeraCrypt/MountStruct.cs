using System.Buffers.Binary;
using System.Text;

namespace Evactis.Unlocker.Core.VeraCrypt;

/// <summary>What to mount, and how. Only options Evactis uses are exposed.</summary>
public sealed record MountRequest
{
    /// <summary>NT device path, e.g. \Device\Harddisk2\Partition1.</summary>
    public required string VolumePath { get; init; }

    /// <summary>Drive letter number: 0 = A ... 25 = Z.</summary>
    public required int DriveNumber { get; init; }

    public Prf Prf { get; init; } = Prf.Argon2;
    public bool ReadOnly { get; init; }

    /// <summary>Mount as removable medium: Windows then disables write caching (safer on unplug).</summary>
    public bool Removable { get; init; } = true;

    public bool ExclusiveAccess { get; init; } = true;
    public bool UseBackupHeader { get; init; }
    public uint BytesPerSector { get; init; } = 512;
    public uint BytesPerPhysicalSector { get; init; } = 512;
    public uint MaximumTransferLength { get; init; } = 65536;
    public uint MaximumPhysicalPages { get; init; } = 17;
    public uint AlignmentMask { get; init; }
}

public sealed record MountResult(
    DriverError Code,
    int RawCode,
    bool FilesystemDirty,
    bool ReadOnlyAfterAccessDenied,
    bool ReadOnlyAfterWriteProtected,
    bool IsNtfs,
    bool MasterKeyVulnerable);

/// <summary>Serializes MOUNT_STRUCT / UNMOUNT_STRUCT exactly as the driver expects.</summary>
public static class MountStruct
{
    /// <summary>
    /// Write a MOUNT_STRUCT into <paramref name="dest"/> (exactly MountLayout.Size bytes,
    /// normally a PinnedBuffer). The password is copied in; the caller must zero
    /// <paramref name="dest"/> after the driver call (the driver also burns its copy).
    /// </summary>
    public static void Write(Span<byte> dest, MountRequest r, ReadOnlySpan<byte> passwordUtf8)
    {
        if (dest.Length != MountLayout.Size)
            throw new ArgumentException($"MOUNT_STRUCT buffer must be {MountLayout.Size} bytes.");
        if (passwordUtf8.Length is 0 or > DriverProtocol.MaxPasswordBytes)
            throw new ArgumentException("Password must be 1 to 128 bytes.");
        if (r.DriveNumber is < 0 or > 25)
            throw new ArgumentOutOfRangeException(nameof(r), "Drive number must be 0..25.");
        if (string.IsNullOrEmpty(r.VolumePath) || r.VolumePath.Length >= DriverProtocol.MaxPathChars
            || r.VolumePath.Contains('\0', StringComparison.Ordinal))
            throw new ArgumentException("Invalid volume path.");
        if (!r.VolumePath.StartsWith(@"\Device\Harddisk", StringComparison.Ordinal))
            throw new ArgumentException("Evactis only mounts whole disks or partitions (\\Device\\HarddiskN\\PartitionM).");

        dest.Clear();
        Encoding.Unicode.GetBytes(r.VolumePath, dest.Slice(MountLayout.Volume, (DriverProtocol.MaxPathChars - 1) * 2));

        I32(dest, MountLayout.PasswordLength, passwordUtf8.Length);
        passwordUtf8.CopyTo(dest.Slice(MountLayout.PasswordText, DriverProtocol.MaxPasswordBytes));

        Bool(dest, MountLayout.Cache, false);              // never cache passwords in the driver
        I32(dest, MountLayout.DosDriveNo, r.DriveNumber);
        U32(dest, MountLayout.BytesPerSector, r.BytesPerSector);
        Bool(dest, MountLayout.MountReadOnly, r.ReadOnly);
        Bool(dest, MountLayout.MountRemovable, r.Removable);
        Bool(dest, MountLayout.ExclusiveAccess, r.ExclusiveAccess);
        Bool(dest, MountLayout.MountManager, true);         // driver creates the drive letter
        Bool(dest, MountLayout.PreserveTimestamp, true);
        Bool(dest, MountLayout.UseBackupHeader, r.UseBackupHeader);
        I32(dest, MountLayout.Pkcs5Prf, (int)r.Prf);
        U32(dest, MountLayout.BytesPerPhysicalSector, r.BytesPerPhysicalSector);
        I32(dest, MountLayout.VolumePim, 0);                // default PIM
        U32(dest, MountLayout.MaximumTransferLength, r.MaximumTransferLength);
        U32(dest, MountLayout.MaximumPhysicalPages, r.MaximumPhysicalPages);
        U32(dest, MountLayout.AlignmentMask, r.AlignmentMask);
        // Everything else (hidden-volume protection, system-encryption scope,
        // favourites, label, PIM caching) stays zero = off.
    }

    public static MountResult Read(ReadOnlySpan<byte> src)
    {
        if (src.Length != MountLayout.Size)
            throw new ArgumentException("Bad MOUNT_STRUCT size.");
        int code = BinaryPrimitives.ReadInt32LittleEndian(src[MountLayout.ReturnCode..]);
        return new MountResult(
            Enum.IsDefined(typeof(DriverError), code) ? (DriverError)code : DriverError.OsError,
            code,
            ReadBool(src, MountLayout.FilesystemDirty),
            ReadBool(src, MountLayout.ReadOnlyAfterAccessDenied),
            ReadBool(src, MountLayout.ReadOnlyAfterDeviceWriteProtected),
            ReadBool(src, MountLayout.IsNtfs),
            ReadBool(src, MountLayout.VolumeMasterKeyVulnerable));
    }

    public static void WriteUnmount(Span<byte> dest, int driveNumber, bool ignoreOpenFiles)
    {
        if (dest.Length != UnmountLayout.Size)
            throw new ArgumentException($"UNMOUNT_STRUCT buffer must be {UnmountLayout.Size} bytes.");
        if (driveNumber is < 0 or > 25)
            throw new ArgumentOutOfRangeException(nameof(driveNumber));
        dest.Clear();
        I32(dest, UnmountLayout.DosDriveNo, driveNumber);
        Bool(dest, UnmountLayout.IgnoreOpenFiles, ignoreOpenFiles);
    }

    public static DriverError ReadUnmount(ReadOnlySpan<byte> src)
    {
        int code = BinaryPrimitives.ReadInt32LittleEndian(src[UnmountLayout.ReturnCode..]);
        return Enum.IsDefined(typeof(DriverError), code) ? (DriverError)code : DriverError.OsError;
    }

    private static void I32(Span<byte> d, int off, int v) => BinaryPrimitives.WriteInt32LittleEndian(d[off..], v);
    private static void U32(Span<byte> d, int off, uint v) => BinaryPrimitives.WriteUInt32LittleEndian(d[off..], v);
    private static void Bool(Span<byte> d, int off, bool v) => I32(d, off, v ? 1 : 0);
    private static bool ReadBool(ReadOnlySpan<byte> s, int off) => BinaryPrimitives.ReadInt32LittleEndian(s[off..]) != 0;
}
