Unicode true
Name "SSSports"
OutFile "..\dist\installers\SSSports-windows-x86_64.exe"
InstallDir "$LOCALAPPDATA\Programs\SSSports"
InstallDirRegKey HKCU "Software\SSSports" "InstallDir"
RequestExecutionLevel user

!include "MUI2.nsh"
!define MUI_ICON "SSSports.ico"
!define MUI_UNICON "SSSports.ico"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"
!insertmacro MUI_LANGUAGE "English"

Section "SSSports"
    SetShellVarContext current
    SetOutPath "$INSTDIR"
    File "..\dist\SSSports.exe"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateShortcut "$SMPROGRAMS\SSSports.lnk" "$INSTDIR\SSSports.exe"
    WriteRegStr HKCU "Software\SSSports" "InstallDir" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports" "DisplayName" "SSSports"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports" "DisplayIcon" "$INSTDIR\SSSports.exe"
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports" "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports" "NoRepair" 1
SectionEnd

Section "Uninstall"
    SetShellVarContext current
    Delete "$SMPROGRAMS\SSSports.lnk"
    Delete "$INSTDIR\SSSports.exe"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\SSSports"
    DeleteRegKey HKCU "Software\SSSports"
SectionEnd
