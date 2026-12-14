namespace Evactis.Unlocker.Core.Drives;

public enum PartitionStyle { Raw, Mbr, Gpt }

public sealed record PartitionInfo(int Number, long Offset, long Length, byte MbrType);

/// <summary>A physical disk as Windows reports it (no admin rights needed to gather this).</summary>
public sealed record DiskInfo(
    int DiskNumber,
    bool IsUsb,
    string Vendor,
    string Product,
    string Serial,
    long SizeBytes,
    PartitionStyle Style,
    IReadOnlyList<PartitionInfo> Partitions)
{
    public string Describe() =>
        $"{(Vendor + " " + Product).Trim()} ({SizeBytes / 1_000_000_000.0:0.#} GB)";
}

public enum DriveKind
{
    /// <summary>Not a USB disk: never offered.</summary>
    NotUsb,
    /// <summary>Evactis layout B: MBR with one 0xDA partition hosting the volume.</summary>
    EvactisPartition,
    /// <summary>No partition table at all: possibly an Evactis whole-device volume (layout A).</summary>
    PossiblyEvactisWholeDisk,
    /// <summary>An ordinary drive: nothing for Evactis to do.</summary>
    Ordinary,
}

public static class DriveClassifier
{
    public const byte EvactisPartitionType = 0xDA;

    public static DriveKind Classify(DiskInfo d)
    {
        if (!d.IsUsb) return DriveKind.NotUsb;
        if (d.Style == PartitionStyle.Raw) return DriveKind.PossiblyEvactisWholeDisk;
        var used = d.Partitions.Where(p => p.Length > 0).ToList();
        if (d.Style == PartitionStyle.Mbr && used.Count == 1 && used[0].MbrType == EvactisPartitionType)
            return DriveKind.EvactisPartition;
        return DriveKind.Ordinary;
    }

    /// <summary>NT path VeraCrypt should open, or null if this disk is not a candidate.</summary>
    public static string? VolumePath(DiskInfo d) => Classify(d) switch
    {
        DriveKind.EvactisPartition => $@"\Device\Harddisk{d.DiskNumber}\Partition{d.Partitions.First(p => p.Length > 0).Number}",
        DriveKind.PossiblyEvactisWholeDisk => $@"\Device\Harddisk{d.DiskNumber}\Partition0",
        _ => null,
    };
}

public static class DriveLetters
{
    /// <summary>
    /// Choose a free drive letter from the GetLogicalDrives() bitmask, from Z
    /// downwards, so mounted Evactis drives do not take the letters Windows
    /// gives newly inserted sticks. A, B and C are never used.
    /// </summary>
    public static int? PickFree(uint usedMask, int? preferred = null)
    {
        if (preferred is >= 3 and <= 25 && (usedMask & (1u << preferred.Value)) == 0)
            return preferred;
        for (int i = 25; i >= 3; i--)
            if ((usedMask & (1u << i)) == 0)
                return i;
        return null;
    }

    public static char ToLetter(int driveNumber) => (char)('A' + driveNumber);
}
