using System.Buffers.Binary;
using System.Reflection;
using System.Text;
using System.Text.Json;
using Evactis.Unlocker.Core.Security;
using Evactis.Unlocker.Core.VeraCrypt;
using Xunit;

namespace Evactis.Unlocker.Core.Tests;

public class DriverProtocolTests
{
    private static Dictionary<string, Dictionary<string, int>> Golden()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "vc-1.26.31-layout.json");
        return JsonSerializer.Deserialize<Dictionary<string, Dictionary<string, int>>>(File.ReadAllText(path))!;
    }

    // C# constant name -> VeraCrypt field name (MOUNT_STRUCT)
    private static readonly Dictionary<string, string> MountMap = new()
    {
        ["Size"] = "__size", ["ReturnCode"] = "nReturnCode", ["FilesystemDirty"] = "FilesystemDirty",
        ["ReadOnlyAfterAccessDenied"] = "VolumeMountedReadOnlyAfterAccessDenied",
        ["ReadOnlyAfterDeviceWriteProtected"] = "VolumeMountedReadOnlyAfterDeviceWriteProtected",
        ["Volume"] = "wszVolume", ["PasswordLength"] = "VolumePassword", ["Cache"] = "bCache",
        ["DosDriveNo"] = "nDosDriveNo", ["BytesPerSector"] = "BytesPerSector", ["MountReadOnly"] = "bMountReadOnly",
        ["MountRemovable"] = "bMountRemovable", ["ExclusiveAccess"] = "bExclusiveAccess",
        ["MountManager"] = "bMountManager", ["PreserveTimestamp"] = "bPreserveTimestamp",
        ["PartitionInInactiveSysEncScope"] = "bPartitionInInactiveSysEncScope",
        ["PartitionInInactiveSysEncScopeDriveNo"] = "nPartitionInInactiveSysEncScopeDriveNo",
        ["SystemFavorite"] = "SystemFavorite", ["ProtectHiddenVolume"] = "bProtectHiddenVolume",
        ["ProtectedHidVolPassword"] = "ProtectedHidVolPassword", ["UseBackupHeader"] = "UseBackupHeader",
        ["RecoveryMode"] = "RecoveryMode", ["Pkcs5Prf"] = "pkcs5_prf", ["ProtectedHidVolPkcs5Prf"] = "ProtectedHidVolPkcs5Prf",
        ["ReadOnlyAfterPartialSysEnc"] = "VolumeMountedReadOnlyAfterPartialSysEnc",
        ["BytesPerPhysicalSector"] = "BytesPerPhysicalSector", ["VolumePim"] = "VolumePim",
        ["ProtectedHidVolPim"] = "ProtectedHidVolPim", ["Label"] = "wszLabel", ["IsNtfs"] = "bIsNTFS",
        ["DriverSetLabel"] = "bDriverSetLabel", ["CachePim"] = "bCachePim",
        ["MaximumTransferLength"] = "MaximumTransferLength", ["MaximumPhysicalPages"] = "MaximumPhysicalPages",
        ["AlignmentMask"] = "AlignmentMask", ["VolumeMasterKeyVulnerable"] = "VolumeMasterKeyVulnerable",
    };

    [Fact]
    public void Every_MOUNT_STRUCT_offset_matches_VeraCrypt_headers()
    {
        var golden = Golden()["MOUNT_STRUCT"];
        var consts = typeof(MountLayout).GetFields(BindingFlags.Public | BindingFlags.Static)
            .ToDictionary(f => f.Name, f => (int)f.GetRawConstantValue()!);
        foreach (var (cs, vc) in MountMap)
            Assert.True(golden[vc] == consts[cs], $"{cs}: C# {consts[cs]} != VeraCrypt {golden[vc]}");
        // every golden field is covered (nothing silently ignored)
        Assert.Equal(golden.Count, MountMap.Count);
        Assert.Equal(MountLayout.PasswordText, golden["VolumePassword"] + Golden()["Password"]["Text"]);
        Assert.Equal(MountLayout.PasswordStructSize, Golden()["Password"]["__size"]);
    }

    [Fact]
    public void UNMOUNT_STRUCT_offsets_match()
    {
        var g = Golden()["UNMOUNT_STRUCT"];
        Assert.Equal(UnmountLayout.Size, g["__size"]);
        Assert.Equal(UnmountLayout.DosDriveNo, g["nDosDriveNo"]);
        Assert.Equal(UnmountLayout.IgnoreOpenFiles, g["ignoreOpenFiles"]);
        Assert.Equal(UnmountLayout.HiddenVolumeProtectionTriggered, g["HiddenVolumeProtectionTriggered"]);
        Assert.Equal(UnmountLayout.ReturnCode, g["nReturnCode"]);
    }

    [Fact]
    public void Ioctl_codes_match_CTL_CODE()
    {
        Assert.Equal(0x222004u, DriverProtocol.IoctlGetDriverVersion);
        Assert.Equal(0x22200Cu, DriverProtocol.IoctlMountVolume);
        Assert.Equal(0x222010u, DriverProtocol.IoctlUnmountVolume);
    }

    private static MountRequest Req(int drive = 23) => new()
    {
        VolumePath = @"\Device\Harddisk2\Partition1",
        DriveNumber = drive,
    };

    [Fact]
    public void Write_places_every_field()
    {
        var buf = new byte[MountLayout.Size];
        var pw = Encoding.UTF8.GetBytes("Correct-Horse-Battery-42");
        MountStruct.Write(buf, Req(), pw);

        string path = Encoding.Unicode.GetString(buf, MountLayout.Volume, 2 * @"\Device\Harddisk2\Partition1".Length);
        Assert.Equal(@"\Device\Harddisk2\Partition1", path);
        Assert.Equal(0, BitConverter.ToInt16(buf, MountLayout.Volume + 2 * path.Length));   // terminated
        Assert.Equal(pw.Length, BinaryPrimitives.ReadInt32LittleEndian(buf.AsSpan(MountLayout.PasswordLength)));
        Assert.True(buf.AsSpan(MountLayout.PasswordText, pw.Length).SequenceEqual(pw));
        Assert.Equal(0, buf[MountLayout.PasswordText + pw.Length]);                           // rest of Text zero
        Assert.Equal(23, BitConverter.ToInt32(buf, MountLayout.DosDriveNo));
        Assert.Equal((int)Prf.Argon2, BitConverter.ToInt32(buf, MountLayout.Pkcs5Prf));
        Assert.Equal(6, (int)Prf.Argon2);
        Assert.Equal(1, BitConverter.ToInt32(buf, MountLayout.MountRemovable));   // removable: no write cache
        Assert.Equal(1, BitConverter.ToInt32(buf, MountLayout.MountManager));
        Assert.Equal(1, BitConverter.ToInt32(buf, MountLayout.ExclusiveAccess));
        Assert.Equal(0, BitConverter.ToInt32(buf, MountLayout.Cache));            // never cache passwords
        Assert.Equal(0, BitConverter.ToInt32(buf, MountLayout.CachePim));
        Assert.Equal(0, BitConverter.ToInt32(buf, MountLayout.ProtectHiddenVolume));
        Assert.Equal(0, BitConverter.ToInt32(buf, MountLayout.ProtectedHidVolPassword));
        Assert.Equal(512, BitConverter.ToInt32(buf, MountLayout.BytesPerSector));
        Assert.Equal(0, BitConverter.ToInt32(buf, MountLayout.VolumePim));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(26)]
    public void Write_rejects_bad_drive_numbers(int drive)
    {
        Assert.ThrowsAny<ArgumentException>(() =>
            MountStruct.Write(new byte[MountLayout.Size], Req(drive), "x"u8));
    }

    [Theory]
    [InlineData(@"C:\secret.hc")]
    [InlineData(@"\??\C:\x")]
    [InlineData(@"\Device\Harddisk1\Partition1" + "\0" + "x")]
    [InlineData("")]
    public void Write_rejects_non_disk_paths(string path)
    {
        Assert.ThrowsAny<ArgumentException>(() =>
            MountStruct.Write(new byte[MountLayout.Size], Req() with { VolumePath = path }, "x"u8));
    }

    [Fact]
    public void Write_rejects_long_paths_and_passwords()
    {
        var longPath = @"\Device\Harddisk1\" + new string('P', 260);
        Assert.Throws<ArgumentException>(() => MountStruct.Write(new byte[MountLayout.Size], Req() with { VolumePath = longPath }, "x"u8));
        Assert.Throws<ArgumentException>(() => MountStruct.Write(new byte[MountLayout.Size], Req(), new byte[129]));
        Assert.Throws<ArgumentException>(() => MountStruct.Write(new byte[MountLayout.Size], Req(), ReadOnlySpan<byte>.Empty));
        Assert.Throws<ArgumentException>(() => MountStruct.Write(new byte[981], Req(), "x"u8));
    }

    [Fact]
    public void Read_interprets_driver_results()
    {
        var buf = new byte[MountLayout.Size];
        BinaryPrimitives.WriteInt32LittleEndian(buf.AsSpan(MountLayout.ReturnCode), 3);
        BinaryPrimitives.WriteInt32LittleEndian(buf.AsSpan(MountLayout.FilesystemDirty), 1);
        var r = MountStruct.Read(buf);
        Assert.Equal(DriverError.PasswordWrong, r.Code);
        Assert.True(r.FilesystemDirty);
        BinaryPrimitives.WriteInt32LittleEndian(buf.AsSpan(MountLayout.ReturnCode), 9999);
        Assert.Equal(DriverError.OsError, MountStruct.Read(buf).Code);
        Assert.Equal(9999, MountStruct.Read(buf).RawCode);
    }

    [Fact]
    public void SecretBuffer_encodes_utf8_and_wipes()
    {
        var s = SecretBuffer.FromChars("Résumé-日本-Pass".AsSpan(), 128);
        Assert.Equal(Encoding.UTF8.GetBytes("Résumé-日本-Pass"), s.Span.ToArray());
        s.Dispose();
        Assert.True(s.IsWiped());
        Assert.Throws<ObjectDisposedException>(() => s.Span.Length);
    }

    [Fact]
    public void SecretBuffer_limits()
    {
        Assert.Throws<ArgumentException>(() => SecretBuffer.FromChars(new string('é', 65).AsSpan(), 128)); // 130 bytes
        Assert.Throws<ArgumentException>(() => SecretBuffer.FromChars("a\0b".AsSpan(), 128));
        Assert.Throws<ArgumentException>(() => SecretBuffer.FromChars(ReadOnlySpan<char>.Empty, 128));
        Assert.Throws<ArgumentException>(() => SecretBuffer.FromChars("\ud800x".AsSpan(), 128));      // lone surrogate
    }
}
