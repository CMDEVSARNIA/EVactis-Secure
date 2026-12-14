namespace Evactis.Unlocker.Core.VeraCrypt;

public enum VersionVerdict
{
    Supported,
    NotInstalled,
    TooOld,
    NotValidated,
    DriverMismatch,
}

/// <summary>
/// Which installed VeraCrypt releases Evactis Unlocker may drive (Decision D5:
/// fail closed on anything not validated). The driver only reports 0x0126 for
/// every 1.26.x release, so the product version of the installed VeraCrypt is
/// checked as well. Argon2id volumes need 1.26.29 or later.
/// </summary>
public sealed class VersionPolicy
{
    public static readonly Version MinimumForArgon2 = new(1, 26, 29);

    public IReadOnlyCollection<Version> Validated { get; }

    public VersionPolicy(IEnumerable<Version>? validated = null)
    {
        Validated = (validated ?? new[] { new Version(1, 26, 31) }).ToArray();
    }

    public VersionVerdict Check(Version? installedProduct, int? driverVersion)
    {
        if (installedProduct is null || driverVersion is null)
            return VersionVerdict.NotInstalled;
        if (driverVersion != DriverProtocol.DriverVersion126)
            return VersionVerdict.DriverMismatch;
        if (installedProduct < MinimumForArgon2)
            return VersionVerdict.TooOld;
        return Validated.Contains(Normalize(installedProduct)) ? VersionVerdict.Supported : VersionVerdict.NotValidated;
    }

    private static Version Normalize(Version v) => new(v.Major, v.Minor, Math.Max(v.Build, 0));

    public static string Explain(VersionVerdict v) => v switch
    {
        VersionVerdict.Supported => "VeraCrypt is ready.",
        VersionVerdict.NotInstalled => "VeraCrypt is not installed. Install VeraCrypt 1.26.31, then restart Evactis Unlocker.",
        VersionVerdict.TooOld => "The installed VeraCrypt is too old to open Evactis drives. Update to VeraCrypt 1.26.31.",
        VersionVerdict.NotValidated => "This VeraCrypt version has not been tested with Evactis Unlocker. Update Evactis Unlocker.",
        VersionVerdict.DriverMismatch => "The VeraCrypt driver does not match the installed VeraCrypt. Restart Windows, then try again.",
        _ => v.ToString(),
    };
}
