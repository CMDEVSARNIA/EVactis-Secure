using Evactis.Unlocker.Core.Drives;
using Evactis.Unlocker.Core.Security;
using Evactis.Unlocker.Core.VeraCrypt;

namespace Evactis.Unlocker.Core;

/// <summary>Access to the VeraCrypt driver. Implemented with DeviceIoControl on Windows.</summary>
public interface IVeraCryptDriver
{
    /// <summary>Null when the driver is not installed or not running.</summary>
    int? GetDriverVersion();

    /// <summary>Send TC_IOCTL_MOUNT_VOLUME; the buffer is input and output.</summary>
    void Mount(byte[] mountStruct);

    /// <summary>Send TC_IOCTL_UNMOUNT_VOLUME; the buffer is input and output.</summary>
    void Unmount(byte[] unmountStruct);
}

public interface IVeraCryptInstallation
{
    Version? ProductVersion { get; }
}

public interface ISystemDrives
{
    uint UsedDriveLetters();
    void NotifyDriveArrived(int driveNumber);
    void NotifyDriveRemoved(int driveNumber);
}

public enum UnlockStatus
{
    Unlocked,
    WrongPasswordOrNotEvactis,
    NotACandidate,
    AlreadyUnlocked,
    NoFreeDriveLetter,
    VeraCryptUnavailable,
    AccessDenied,
    Failed,
}

public sealed record UnlockOutcome(UnlockStatus Status, char? DriveLetter = null, string? Detail = null)
{
    public string Message => Status switch
    {
        UnlockStatus.Unlocked => $"Unlocked as drive {DriveLetter}:",
        // VeraCrypt cannot tell these apart, by design.
        UnlockStatus.WrongPasswordOrNotEvactis => "Wrong password, or this is not an Evactis drive.",
        UnlockStatus.NotACandidate => "This drive is not an Evactis drive.",
        UnlockStatus.AlreadyUnlocked => "This drive is already unlocked.",
        UnlockStatus.NoFreeDriveLetter => "No free drive letter is available.",
        UnlockStatus.VeraCryptUnavailable => Detail ?? "VeraCrypt is not available.",
        UnlockStatus.AccessDenied => "Windows denied access to the drive. Close programs using it and try again.",
        _ => "The drive could not be unlocked" + (Detail is null ? "." : $" ({Detail})."),
    };
}

public enum LockStatus { Locked, FilesOpen, NotMounted, Failed }

/// <summary>Unlock and lock Evactis drives through the installed VeraCrypt driver.</summary>
public sealed class UnlockService
{
    private readonly IVeraCryptDriver _driver;
    private readonly IVeraCryptInstallation _install;
    private readonly ISystemDrives _system;
    private readonly VersionPolicy _policy;

    public UnlockService(IVeraCryptDriver driver, IVeraCryptInstallation install, ISystemDrives system,
                         VersionPolicy? policy = null)
    {
        _driver = driver;
        _install = install;
        _system = system;
        _policy = policy ?? new VersionPolicy();
    }

    public VersionVerdict CheckVeraCrypt() => _policy.Check(_install.ProductVersion, _driver.GetDriverVersion());

    public UnlockOutcome Unlock(DiskInfo disk, SecretBuffer password, bool readOnly = false, int? preferredDrive = null)
    {
        var verdict = CheckVeraCrypt();
        if (verdict != VersionVerdict.Supported)
            return new UnlockOutcome(UnlockStatus.VeraCryptUnavailable, Detail: VersionPolicy.Explain(verdict));

        string? path = DriveClassifier.VolumePath(disk);
        if (path is null)
            return new UnlockOutcome(UnlockStatus.NotACandidate);

        int? drive = DriveLetters.PickFree(_system.UsedDriveLetters(), preferredDrive);
        if (drive is null)
            return new UnlockOutcome(UnlockStatus.NoFreeDriveLetter);

        var request = new MountRequest { VolumePath = path, DriveNumber = drive.Value, ReadOnly = readOnly };
        MountResult result;
        using (var buf = new PinnedBuffer(MountLayout.Size))
        {
            MountStruct.Write(buf.Span, request, password.Span);
            try
            {
                _driver.Mount(buf.Array);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException)
            {
                return new UnlockOutcome(UnlockStatus.Failed, Detail: e.Message);
            }
            result = MountStruct.Read(buf.Span);
        }   // buffer (with the password) zeroed here

        switch (result.Code)
        {
            case DriverError.Success:
                _system.NotifyDriveArrived(drive.Value);
                return new UnlockOutcome(UnlockStatus.Unlocked, DriveLetters.ToLetter(drive.Value),
                    result.FilesystemDirty ? "The file system needs checking (it was not locked properly last time)." : null);
            case DriverError.PasswordWrong:
                return new UnlockOutcome(UnlockStatus.WrongPasswordOrNotEvactis);
            case DriverError.VolumeAlreadyMounted:
                return new UnlockOutcome(UnlockStatus.AlreadyUnlocked);
            case DriverError.DriveNotFound:
                return new UnlockOutcome(UnlockStatus.NoFreeDriveLetter);
            case DriverError.AccessDenied:
                return new UnlockOutcome(UnlockStatus.AccessDenied);
            default:
                return new UnlockOutcome(UnlockStatus.Failed, Detail: $"VeraCrypt error {result.RawCode}");
        }
    }

    /// <summary>Dismount. With force=false, open files make it fail with FilesOpen.</summary>
    public LockStatus Lock(int driveNumber, bool force = false)
    {
        var buf = new byte[UnmountLayout.Size];
        MountStruct.WriteUnmount(buf, driveNumber, force);
        try
        {
            _driver.Unmount(buf);
        }
        catch (Exception e) when (e is IOException or InvalidOperationException)
        {
            return LockStatus.Failed;
        }
        var code = MountStruct.ReadUnmount(buf);
        switch (code)
        {
            case DriverError.Success:
                _system.NotifyDriveRemoved(driveNumber);
                return LockStatus.Locked;
            case DriverError.FilesOpen:
                return LockStatus.FilesOpen;
            case DriverError.DriveNotFound:
                return LockStatus.NotMounted;
            default:
                return LockStatus.Failed;
        }
    }
}
