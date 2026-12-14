using System.Buffers.Binary;
using System.Text;
using Evactis.Unlocker.Core.Drives;
using Evactis.Unlocker.Core.Security;
using Evactis.Unlocker.Core.VeraCrypt;
using Xunit;

namespace Evactis.Unlocker.Core.Tests;

public class UnlockServiceTests
{
    private sealed class FakeDriver : IVeraCryptDriver
    {
        public int? Version { get; set; } = 0x0126;
        public int ReturnCode { get; set; }
        public byte[]? SeenDuringCall { get; private set; }
        public byte[]? BufferRef { get; private set; }
        public int UnmountCode { get; set; }
        public int? GetDriverVersion() => Version;

        public void Mount(byte[] mountStruct)
        {
            SeenDuringCall = (byte[])mountStruct.Clone();
            BufferRef = mountStruct;
            BinaryPrimitives.WriteInt32LittleEndian(mountStruct.AsSpan(MountLayout.ReturnCode), ReturnCode);
        }

        public void Unmount(byte[] unmountStruct) =>
            BinaryPrimitives.WriteInt32LittleEndian(unmountStruct.AsSpan(UnmountLayout.ReturnCode), UnmountCode);
    }

    private sealed class FakeInstall(Version? v) : IVeraCryptInstallation
    {
        public Version? ProductVersion => v;
    }

    private sealed class FakeSystem : ISystemDrives
    {
        public uint Used { get; set; } = 0b111;   // A, B, C
        public List<string> Notes { get; } = new();
        public uint UsedDriveLetters() => Used;
        public void NotifyDriveArrived(int d) => Notes.Add("arrived " + DriveLetters.ToLetter(d));
        public void NotifyDriveRemoved(int d) => Notes.Add("removed " + DriveLetters.ToLetter(d));
    }

    private static DiskInfo LayoutB(bool usb = true) => new(2, usb, "SanDisk", "Ultra", "4C53", 16_000_000_000,
        PartitionStyle.Mbr, new[] { new PartitionInfo(1, 1 << 20, 15_998_951_424, 0xDA) });

    private static (UnlockService svc, FakeDriver drv, FakeSystem sys) Make(Version? vc = null, int? driverVersion = 0x0126)
    {
        var drv = new FakeDriver { Version = driverVersion };
        var sys = new FakeSystem();
        return (new UnlockService(drv, new FakeInstall(vc ?? new Version(1, 26, 31)), sys), drv, sys);
    }

    [Fact]
    public void Unlock_success_mounts_partition_picks_letter_notifies_and_wipes_buffer()
    {
        var (svc, drv, sys) = Make();
        using var pw = SecretBuffer.FromChars("Correct-Horse-Battery-42".AsSpan(), 128);
        var r = svc.Unlock(LayoutB(), pw);
        Assert.Equal(UnlockStatus.Unlocked, r.Status);
        Assert.Equal('Z', r.DriveLetter);
        Assert.Equal(new[] { "arrived Z" }, sys.Notes);
        var path = Encoding.Unicode.GetString(drv.SeenDuringCall!, MountLayout.Volume, 2 * 28);
        Assert.Equal(@"\Device\Harddisk2\Partition1", path);
        // The password was in the buffer during the call...
        Assert.Contains(drv.SeenDuringCall!.AsSpan(MountLayout.PasswordText, 24).ToArray(), b => b != 0);
        // ...and the very same buffer is all zeros afterwards.
        Assert.True(Array.TrueForAll(drv.BufferRef!, b => b == 0));
    }

    [Fact]
    public void Whole_disk_candidate_uses_partition0()
    {
        var (svc, drv, _) = Make();
        var raw = LayoutB() with { Style = PartitionStyle.Raw, Partitions = Array.Empty<PartitionInfo>() };
        using var pw = SecretBuffer.FromChars("pw".AsSpan(), 128);
        svc.Unlock(raw, pw);
        Assert.StartsWith(@"\Device\Harddisk2\Partition0", Encoding.Unicode.GetString(drv.SeenDuringCall!, MountLayout.Volume, 60));
    }

    [Theory]
    [InlineData(3, UnlockStatus.WrongPasswordOrNotEvactis)]
    [InlineData(21, UnlockStatus.AlreadyUnlocked)]
    [InlineData(5, UnlockStatus.NoFreeDriveLetter)]
    [InlineData(26, UnlockStatus.AccessDenied)]
    [InlineData(77, UnlockStatus.Failed)]
    public void Driver_errors_map_to_outcomes(int code, UnlockStatus expected)
    {
        var (svc, drv, sys) = Make();
        drv.ReturnCode = code;
        using var pw = SecretBuffer.FromChars("pw".AsSpan(), 128);
        Assert.Equal(expected, svc.Unlock(LayoutB(), pw).Status);
        Assert.Empty(sys.Notes);
    }

    [Fact]
    public void Non_usb_and_ordinary_drives_are_never_mounted()
    {
        var (svc, drv, _) = Make();
        using var pw = SecretBuffer.FromChars("pw".AsSpan(), 128);
        Assert.Equal(UnlockStatus.NotACandidate, svc.Unlock(LayoutB(usb: false), pw).Status);
        var plain = LayoutB() with { Partitions = new[] { new PartitionInfo(1, 1 << 20, 1000, 0x07) } };
        Assert.Equal(UnlockStatus.NotACandidate, svc.Unlock(plain, pw).Status);
        Assert.Null(drv.SeenDuringCall);
    }

    [Theory]
    [InlineData(null, 0x0126, VersionVerdict.NotInstalled)]
    [InlineData("1.26.31", null, VersionVerdict.NotInstalled)]
    [InlineData("1.26.20", 0x0126, VersionVerdict.TooOld)]
    [InlineData("1.26.35", 0x0126, VersionVerdict.NotValidated)]
    [InlineData("1.26.31", 0x0127, VersionVerdict.DriverMismatch)]
    [InlineData("1.26.31", 0x0126, VersionVerdict.Supported)]
    public void Version_policy_fails_closed(string? product, int? driver, VersionVerdict expected)
    {
        Assert.Equal(expected, new VersionPolicy().Check(product is null ? null : Version.Parse(product), driver));
    }

    [Fact]
    public void Unsupported_veracrypt_never_reaches_the_driver()
    {
        var (svc, drv, _) = Make(new Version(1, 25, 9));
        using var pw = SecretBuffer.FromChars("pw".AsSpan(), 128);
        var r = svc.Unlock(LayoutB(), pw);
        Assert.Equal(UnlockStatus.VeraCryptUnavailable, r.Status);
        Assert.Contains("too old", r.Message, StringComparison.Ordinal);
        Assert.Null(drv.SeenDuringCall);
    }

    [Fact]
    public void Lock_maps_files_open_and_notifies_on_success()
    {
        var (svc, drv, sys) = Make();
        drv.UnmountCode = 6;
        Assert.Equal(LockStatus.FilesOpen, svc.Lock(25));
        Assert.Empty(sys.Notes);
        drv.UnmountCode = 0;
        Assert.Equal(LockStatus.Locked, svc.Lock(25, force: true));
        Assert.Equal(new[] { "removed Z" }, sys.Notes);
    }

    [Fact]
    public void Classifier_and_letters()
    {
        Assert.Equal(DriveKind.EvactisPartition, DriveClassifier.Classify(LayoutB()));
        Assert.Equal(DriveKind.NotUsb, DriveClassifier.Classify(LayoutB(usb: false)));
        var two = LayoutB() with { Partitions = new[] { new PartitionInfo(1, 0, 10, 0xDA), new PartitionInfo(2, 10, 10, 0xDA) } };
        Assert.Equal(DriveKind.Ordinary, DriveClassifier.Classify(two));
        Assert.Equal(DriveKind.Ordinary, DriveClassifier.Classify(LayoutB() with { Style = PartitionStyle.Gpt }));
        Assert.Equal(25, DriveLetters.PickFree(0b111));
        Assert.Equal(24, DriveLetters.PickFree(0b111 | (1u << 25)));
        Assert.Equal(10, DriveLetters.PickFree(0b111, preferred: 10));
        Assert.Equal(25, DriveLetters.PickFree(0b111, preferred: 2));          // C: never
        Assert.Null(DriveLetters.PickFree(0x03FFFFFF));
    }
}
