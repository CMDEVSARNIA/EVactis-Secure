; EVACTIS Unlocker installer (NSIS 3, Unicode).
;
; Per-user install, no administrator rights: the app runs as the user
; (asInvoker) and needs none. Builds on Linux or Windows:
;   makensis -DVERSION=0.5.0 -DPUBLISH=<dotnet publish dir> -DOUTFILE=<setup.exe> EvactisUnlocker.nsi
;
; Silent install for IT rollouts: setup.exe /S  (uninstall: Uninstall.exe /S).
; Prerequisites are checked, never installed silently:
;   - .NET 8 Desktop Runtime (x64): the app cannot start without it.
;   - VeraCrypt 1.26.31: installs the driver the Unlocker uses. VeraCrypt's own
;     installer needs administrator rights and the user's consent.

Target amd64-unicode     ; 64-bit installer: the app is x64-only
ManifestDPIAware true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!ifndef VERSION
  !error "pass -DVERSION=x.y.z"
!endif
!ifndef PUBLISH
  !error "pass -DPUBLISH=<dotnet publish output directory>"
!endif
!ifndef OUTFILE
  !define OUTFILE "EvactisUnlocker-${VERSION}-setup.exe"
!endif
!ifndef VC_REQUIRED
  !define VC_REQUIRED "1.26.31"
!endif

!define APP      "EVACTIS Unlocker"
!define EXE      "EvactisUnlocker.exe"
!define COMPANY  "EVACTIS"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EvactisUnlocker"
!define RUN_KEY    "Software\Microsoft\Windows\CurrentVersion\Run"
!define DOTNET_URL "https://dotnet.microsoft.com/download/dotnet/8.0"
!define VC_URL     "https://www.veracrypt.fr/en/Downloads.html"

Name "${APP}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\EVACTIS Unlocker"
InstallDirRegKey HKCU "${UNINST_KEY}" "InstallLocation"
BrandingText "${APP} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "CompanyName" "${COMPANY}"
VIAddVersionKey "FileDescription" "${APP} setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "${COMPANY}"

!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "LogicLib.nsh"

!define MUI_ICON   "../src/EvactisUnlocker/Assets/evactis.ico"
!define MUI_UNICON "../src/EvactisUnlocker/Assets/evactis.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP   "welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "welcome.bmp"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP   "header.bmp"
!define MUI_HEADERIMAGE_UNBITMAP "header.bmp"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "Install ${APP} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "${APP} opens EVACTIS-encrypted USB drives on this computer with a password. It never creates, formats or erases drives; that is done only on the EVACTIS Station.$\r$\n$\r$\nIt needs VeraCrypt ${VC_REQUIRED} and the .NET 8 Desktop Runtime. Setup checks for both.$\r$\n$\r$\nNo administrator rights are needed."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Start ${APP} now"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; ------------------------------------------------------------------ checks

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "${APP} needs 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "${APP} needs Windows 10 or Windows 11." /SD IDOK
    Abort
  ${EndIf}
  Call CheckDotNet
  Call CheckVeraCrypt
FunctionEnd

Function CheckDotNet
  ; The x64 shared framework folder for WindowsDesktop 8.x.
  ClearErrors
  FindFirst $0 $1 "$PROGRAMFILES64\dotnet\shared\Microsoft.WindowsDesktop.App\8.*"
  StrCmp $1 "" 0 found
  FindClose $0
  MessageBox MB_YESNO|MB_ICONEXCLAMATION "The .NET 8 Desktop Runtime (x64) is not installed. ${APP} cannot start without it.$\r$\n$\r$\nOpen Microsoft's download page now? Setup continues either way; install the runtime before starting ${APP}." /SD IDNO IDNO done
  ExecShell "open" "${DOTNET_URL}"
  Goto done
  found:
  FindClose $0
  done:
FunctionEnd

Function CheckVeraCrypt
  SetRegView 64
  ReadRegStr $0 HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\VeraCrypt" "DisplayVersion"
  SetRegView lastused
  StrCmp $0 "" missing
  StrCmp $0 "${VC_REQUIRED}" done
  MessageBox MB_OK|MB_ICONEXCLAMATION "VeraCrypt $0 is installed. ${APP} ${VERSION} has been checked against VeraCrypt ${VC_REQUIRED} only, and will refuse to unlock drives with any other version until that version has been validated.$\r$\n$\r$\nSetup continues." /SD IDOK
  Goto done
  missing:
  MessageBox MB_YESNO|MB_ICONEXCLAMATION "VeraCrypt is not installed. ${APP} uses VeraCrypt's driver to open drives, and refuses to unlock until VeraCrypt ${VC_REQUIRED} is installed.$\r$\n$\r$\nOpen the official VeraCrypt download page now? Setup continues either way." /SD IDNO IDNO done
  ExecShell "open" "${VC_URL}"
  done:
FunctionEnd

; The running app locks its files. Ask the user to exit it (it may hold
; unlocked drives, which it locks properly on exit) rather than killing it.
!macro WAIT_FOR_EXIT un
Function ${un}WaitForExit
  IfFileExists "$INSTDIR\${EXE}" 0 done
  retry:
  ClearErrors
  FileOpen $0 "$INSTDIR\${EXE}" a
  IfErrors 0 closed
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "${APP} is running. Right-click its icon in the notification area and choose Exit (it locks any unlocked drives first), then choose Retry." /SD IDCANCEL IDRETRY retry
  Abort
  closed:
  FileClose $0
  done:
FunctionEnd
!macroend
!insertmacro WAIT_FOR_EXIT ""
!insertmacro WAIT_FOR_EXIT "un."

; ---------------------------------------------------------------- sections

Section "${APP}" SecApp
  SectionIn RO
  Call WaitForExit
  SetOutPath "$INSTDIR"
  File "${PUBLISH}/${EXE}"
  File "${PUBLISH}/*.dll"
  File "${PUBLISH}/*.json"
  SetOutPath "$INSTDIR\Licenses"
  File "${PUBLISH}/Licenses/*.*"
  SetOutPath "$INSTDIR"

  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${EXE}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr   HKCU "${UNINST_KEY}" "Publisher" "${COMPANY}"
  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr   HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr   HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr   HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" 1200
SectionEnd

Section "Start when I sign in" SecAutostart
  ; In the notification area, ready to unlock a drive when it is plugged in.
  WriteRegStr HKCU "${RUN_KEY}" "EVACTIS Unlocker" '"$INSTDIR\${EXE}" --background'
SectionEnd

Section /o "Desktop shortcut" SecDesktop
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApp} "The Unlocker app, its Start menu shortcut and uninstaller."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecAutostart} "Start in the notification area when you sign in, so a plugged-in EVACTIS drive asks for its password straight away."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "Add a shortcut to the desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; --------------------------------------------------------------- uninstall

Section "Uninstall"
  Call un.WaitForExit
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\*.dll"
  Delete "$INSTDIR\*.json"
  RMDir /r "$INSTDIR\Licenses"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  DeleteRegValue HKCU "${RUN_KEY}" "EVACTIS Unlocker"
  DeleteRegKey HKCU "${UNINST_KEY}"
  ; VeraCrypt and the .NET runtime are left alone: other software may use them.
SectionEnd
