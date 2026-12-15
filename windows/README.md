# Evactis Unlocker (Windows)

| Project | Target | Purpose |
|---|---|---|
| `src/Evactis.Unlocker.Core` | net8.0 (any OS) | VeraCrypt driver protocol, secret buffers, drive classification, unlock orchestration |
| `src/Evactis.Unlocker.Windows` | net8.0-windows | DeviceIoControl to `\\.\VeraCrypt`, disk enumeration, shell notifications |
| `src/EvactisUnlocker` | net8.0-windows, WPF | Tray app, password prompt, drives window |
| `tests/Evactis.Unlocker.Core.Tests` | net8.0 | xUnit, including the golden struct-layout test |
| `tools/` | — | Layout probes against VeraCrypt and Windows headers (mingw-w64) |

## Build

On Windows (Visual Studio 2022 or the .NET 8 SDK):

```powershell
dotnet test tests/Evactis.Unlocker.Core.Tests
dotnet publish src/EvactisUnlocker -c Release -r win-x64 --self-contained false
```

Installer: `scripts/build-release.sh --windows-only` builds `EvactisUnlocker-<v>-setup.exe` with NSIS (`installer/EvactisUnlocker.nsi`): per-user, no administrator rights, prerequisite checks, start at sign-in, uninstaller, silent `/S`. See [docs/release.md](../docs/release.md).

On Linux, the Core tests run with any .NET 8 SDK. Building the WPF app needs **Microsoft's** SDK (`dotnet-install.sh`); Ubuntu's `dotnet-sdk-8.0` package lacks the Windows Desktop targets. `EnableWindowsTargeting` is set in `Directory.Build.props`.

## Re-validating for a new VeraCrypt release

```bash
python3 tools/vc_struct_layout.py <VeraCrypt-src>/src tests/Evactis.Unlocker.Core.Tests/vc-<version>-layout.json
```

Point the test at the new file and run it. Only if every offset still matches, add the version to `VersionPolicy`'s validated list.

See [docs/phase5-windows.md](../docs/phase5-windows.md) for the design, the evidence, and the Windows test plan.
