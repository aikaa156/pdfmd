; Colophon's installer. build.ps1 stages the files and calls Inno Setup with Stage, Version and Compression.
#ifndef Stage
  #error Run build.ps1; it stages the files this script packs.
#endif

[Setup]
AppId={{B0B6C5B2-6C2E-4C0B-9E58-7D0B6B1C3F4A}
AppName=Colophon
AppVersion={#Version}
AppVerName=Colophon {#Version}
AppPublisher=The pdfmd project
AppPublisherURL=https://github.com/aliperdehan/pdfmd
VersionInfoVersion={#Version}
DefaultDirName={autopf}\Colophon
DisableProgramGroupPage=yes
DisableDirPage=no
; For the person who runs it, without an administrator.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
Compression={#Compression}
SolidCompression=yes
#ifdef ReaderOnly
OutputBaseFilename=ColophonReader-{#Version}-x64
#else
OutputBaseFilename=ColophonSetup-{#Version}
#endif
UninstallDisplayIcon={app}\colophon-win.exe
UninstallDisplayName=Colophon
CloseApplications=yes
ChangesAssociations=yes

#ifndef ReaderOnly
[Types]
Name: "full"; Description: "Everything (recommended)"
Name: "custom"; Description: "Choose"; Flags: iscustom

[Components]
Name: "main"; Description: "Colophon, with pdfmd"; Types: full custom; Flags: fixed
Name: "pandoc"; Description: "Pandoc (without it Colophon looks for yours)"; Types: full custom
Name: "typst"; Description: "Typst (without it Colophon looks for yours)"; Types: full custom

#endif
[Tasks]
Name: "openpdf"; Description: "Offer Colophon in Open with for PDF files"
#ifndef ReaderOnly
Name: "openmdz"; Description: "Offer Colophon in Open with for Colophon documents (.mdz)"
#endif
Name: "desktop"; Description: "A shortcut on the desktop"; Flags: unchecked

#ifndef ReaderOnly
; An update takes away what the last version put here, so that no old module and no tool that is no longer chosen stays.
[InstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\licences"

#endif

[Files]
#ifdef ReaderOnly
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
#else
Source: "{#Stage}\*"; Excludes: "\tools"; DestDir: "{app}"; Components: main; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Stage}\tools\pandoc\*"; DestDir: "{app}\tools\pandoc"; Components: pandoc; Flags: ignoreversion
Source: "{#Stage}\tools\typst\*"; DestDir: "{app}\tools\typst"; Components: typst; Flags: ignoreversion

#endif

[Registry]
Root: HKCU; Subkey: "Software\Classes\Colophon.Document.PDF"; ValueType: string; ValueData: "Colophon PDF"; Tasks: openpdf; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Colophon.Document.PDF\shell\open\command"; ValueType: string; ValueData: """{app}\colophon-win.exe"" ""%1"""; Tasks: openpdf
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: none; ValueName: "Colophon.Document.PDF"; Tasks: openpdf; Flags: uninsdeletevalue
#ifndef ReaderOnly
Root: HKCU; Subkey: "Software\Classes\Colophon.Document.MDZ"; ValueType: string; ValueData: "Colophon Document"; Tasks: openmdz; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Colophon.Document.MDZ\shell\open\command"; ValueType: string; ValueData: """{app}\colophon-win.exe"" ""%1"""; Tasks: openmdz
Root: HKCU; Subkey: "Software\Classes\.mdz\OpenWithProgids"; ValueType: none; ValueName: "Colophon.Document.MDZ"; Tasks: openmdz; Flags: uninsdeletevalue
#endif

[Icons]
Name: "{autoprograms}\Colophon"; Filename: "{app}\colophon-win.exe"
Name: "{autodesktop}\Colophon"; Filename: "{app}\colophon-win.exe"; Tasks: desktop

[Run]
Filename: "{app}\colophon-win.exe"; Description: "Start Colophon"; Flags: nowait postinstall skipifsilent

[Code]
const
  Client = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebView2: Boolean;
var
  Found: String;
begin
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\' + Client, 'pv', Found) or RegQueryStringValue(HKCU, 'Software\' + Client, 'pv', Found))
    and (Found <> '') and (Found <> '0.0.0.0');
end;

function InitializeSetup: Boolean;
begin
  Result := IsDotNetInstalled(net48, 0);
  if not Result then begin
    SuppressibleMsgBox('Colophon requires .NET Framework 4.8 or newer.', mbError, MB_OK, IDOK);
    Exit;
  end;
  if not HasWebView2 then
    SuppressibleMsgBox('Colophon shows its page with Microsoft Edge WebView2, which this PC does not have.' + #13#10#13#10 +
      'You can install Colophon now, but it starts only when WebView2 is there. Microsoft offers it at ' +
      'https://developer.microsoft.com/microsoft-edge/webview2 (Evergreen Bootstrapper).', mbInformation, MB_OK, IDOK);
end;
