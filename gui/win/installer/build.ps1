param(
    [Parameter(Mandatory = $true)][string]$Work,      # a folder for the archives, the staged files and the installer; made if it is not there
    [string]$Iscc = "ISCC.exe",                       # Inno Setup's compiler, 6.6 or newer
    [string]$Python = "python",                       # any Python 3.10 or newer with pip: it only packs pdfmd
    [switch]$Quick                                    # compresses less, for a trial build
)

# Builds ColophonSetup-VERSION.exe: Colophon, and pdfmd with a Python of its own (README.md, "Installer"). The programs that pdfmd can use are not in it:
# Colophon's first window offers them. parts.json says what else goes in. An archive that is not in WORK\archives yet is fetched; each must have the SHA-256 written there.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = "Tls12"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = [IO.Path]::GetFullPath((Join-Path $here "..\..\.."))
$parts = Get-Content -LiteralPath (Join-Path $here "parts.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$Work = [IO.Path]::GetFullPath($Work)
$archives = Join-Path $Work "archives"
$stage = Join-Path $Work "stage"
$marker = Join-Path $Work ".colophon-installer"

if ((Test-Path -LiteralPath $Work) -and -not (Test-Path -LiteralPath $marker) -and (Get-ChildItem -LiteralPath $Work -Force)) {
    throw "Refusing to use ${Work}: it holds files and was not made by this script. Pick a new or empty folder."
}
New-Item -ItemType Directory -Force $archives | Out-Null
Set-Content -LiteralPath $marker -Value "made by gui\win\installer\build.ps1; its stage folder is emptied by every run" -Encoding ASCII

function Clear-Made([string]$folder) {      # only ever a folder of $Work, which carries the marker
    if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force }
}
function Invoke-Checked([string]$what, [scriptblock]$run) {
    & $run | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit status $LASTEXITCODE)." }
}
function Get-Python {
    $file = Join-Path $archives (Split-Path $parts.python.url -Leaf)
    if (-not (Test-Path -LiteralPath $file)) {
        Write-Host "Fetching $($parts.python.url)"
        Invoke-WebRequest $parts.python.url -OutFile $file -UseBasicParsing
    }
    $found = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($found -ne $parts.python.sha256) { throw "$file has the SHA-256 $found, not the one in parts.json. It is not used." }
    $folder = Join-Path $Work "unpacked"
    Clear-Made $folder
    Expand-Archive -LiteralPath $file -DestinationPath $folder
    $folder
}
function Get-Pinned([string]$name) {     # a file for pip, which then takes this version with this SHA-256 and no other
    $file = Join-Path $Work "$name.txt"
    Set-Content -LiteralPath $file -Value "$name==$($parts.$name.version) --hash=sha256:$($parts.$name.sha256)" -Encoding ASCII
    $file
}
function Copy-Licence([string]$name, [string[]]$files) {
    $to = Join-Path $stage "licences\$name"
    New-Item -ItemType Directory -Force $to | Out-Null
    foreach ($file in $files) {
        if (-not (Test-Path -LiteralPath $file)) { throw "The licence $file is missing; the installer must not go out without it." }
        Copy-Item -LiteralPath $file $to
    }
}

# 1 The window and its support libraries (Windows provides .NET Framework 4.8)
Clear-Made $stage
Invoke-Checked "publish.ps1" { powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here "..\publish.ps1") -Output $stage }
Remove-Item -LiteralPath (Join-Path $stage ".colophon-publish")
$version = ((Get-Item (Join-Path $stage "colophon-win.exe")).VersionInfo.ProductVersion -split "[+]")[0]

# 2 Python, closed to every other Python of the PC: its ._pth file names all the folders it looks in
$pythonFrom = Get-Python
$pythonTo = Join-Path $stage "python"
$site = Join-Path $pythonTo "site-packages"
Copy-Item -LiteralPath $pythonFrom $pythonTo -Recurse
$pth = @(Get-ChildItem -LiteralPath $pythonTo -Filter "python*._pth")
if ($pth.Count -ne 1) { throw "The Python archive has $($pth.Count) ._pth files, not one." }
$zip = [IO.Path]::GetFileNameWithoutExtension($pth[0].Name) + ".zip"
[IO.File]::WriteAllLines($pth[0].FullName, @($zip, ".", "site-packages"))

# 3 pdfmd and its one library, packed with the setuptools of parts.json: left alone, pip would fetch the newest one and run it. It is packed from an export of the last commit: in the checkout, setuptools would also pack modules
# that an earlier build left in its build folder.
$source = Join-Path $Work "source"
Clear-Made $source
Invoke-Checked "exporting pdfmd" { git -C $root archive --format=zip -o "$source.zip" HEAD }
Expand-Archive -LiteralPath "$source.zip" -DestinationPath $source -Force
if (git -C $root status --porcelain) { Write-Warning "The checkout has changes that are not committed; pdfmd is packed without them." }
$wheels = Join-Path $Work "wheels"
Clear-Made $wheels
$tools = Join-Path $Work "tools"
Clear-Made $tools
$pinned = Get-Pinned "setuptools"
Invoke-Checked "fetching setuptools" { & $Python -m pip install --quiet --disable-pip-version-check --no-deps --only-binary :all: --require-hashes --target $tools -r $pinned }
$before = $env:PYTHONPATH
$env:PYTHONPATH = $tools
try { Invoke-Checked "packing pdfmd" { & $Python -m pip wheel --quiet --disable-pip-version-check --no-deps --no-index --no-build-isolation --wheel-dir $wheels $source } }
finally { $env:PYTHONPATH = $before }
$pinned = Get-Pinned "pypdf"
Invoke-Checked "fetching pypdf" { & $Python -m pip download --quiet --disable-pip-version-check --no-deps --only-binary :all: --require-hashes --dest $wheels -r $pinned }
$packed = (Get-ChildItem -LiteralPath $wheels -Filter *.whl).FullName
Invoke-Checked "installing pdfmd" { & $Python -m pip install --quiet --disable-pip-version-check --no-deps --no-index --no-compile --target $site $packed }
Clear-Made (Join-Path $site "bin")      # programs that start the Python of this build PC
Invoke-Checked "compiling pdfmd" { & (Join-Path $pythonTo "python.exe") -m compileall -q --invalidation-mode unchecked-hash $site }

Invoke-Checked "making the Explorer template" { & (Join-Path $pythonTo "python.exe") -X utf8 (Join-Path $here "new_document.py") (Join-Path $stage "Colophon.mdz") }

# 4 The licences
$dotnet = Split-Path (Get-Command dotnet).Source
$packages = Join-Path ((& dotnet nuget locals global-packages --list) -replace "^.*?global-packages:\s*", "") "microsoft.web.webview2"
$project = Get-Content (Join-Path $here "..\ColophonWin.csproj") -Raw
$webview = (Get-ChildItem -LiteralPath $packages -Directory | Where-Object { $project -match [regex]::Escape("Version=`"$($_.Name)`"") }).FullName
Copy-Licence "Colophon and pdfmd" @("LICENSE-MIT", "LICENSE-APACHE" | ForEach-Object { Join-Path $root $_ })
Copy-Licence "Python" @(Join-Path $pythonFrom "LICENSE.txt")
Copy-Licence "pypdf" @((Get-ChildItem -LiteralPath $site -Recurse -File | Where-Object { $_.FullName -match "pypdf-.*dist-info.*LICENSE" }).FullName)
Copy-Licence "NET" @((Join-Path $dotnet "LICENSE.txt"), (Join-Path $dotnet "ThirdPartyNotices.txt"))
Copy-Licence "WebView2" @((Join-Path $webview "LICENSE.txt"), (Join-Path $webview "NOTICE.txt"))
$about = Get-Content -LiteralPath (Join-Path $here "licences.txt") -Raw -Encoding UTF8
foreach ($name in "python", "pypdf") { $about = $about.Replace("{$name}", $parts.$name.version) }
[IO.File]::WriteAllText((Join-Path $stage "licences\README.txt"), $about)

# 5 Microsoft's small program that fetches WebView2, for a PC without it
$bootstrapper = Join-Path $Work "MicrosoftEdgeWebview2Setup.exe"
Invoke-WebRequest $parts.webview2.url -OutFile $bootstrapper -UseBasicParsing
$signature = Get-AuthenticodeSignature -LiteralPath $bootstrapper
if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notlike "*$($parts.webview2.signer)*") {
    throw "$bootstrapper is not signed by Microsoft ($($signature.Status)). It is not used."
}

# 6 The installer
$compression = if ($Quick) { "lzma2/fast" } else { "lzma2/max" }
Invoke-Checked "Inno Setup" { & $Iscc /Qp "/DStage=$stage" "/DVersion=$version" "/DCompression=$compression" "/DBootstrapper=$bootstrapper" "/O$(Join-Path $Work 'out')" (Join-Path $here "colophon.iss") }
$setup = Get-Item (Join-Path $Work "out\ColophonSetup-$version.exe")
Write-Host ("{0}`nInstalled: {1:N0} MB   Installer: {2:N1} MB   SHA-256: {3}" -f $setup.FullName,
    ((Get-ChildItem -LiteralPath $stage -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), ($setup.Length / 1MB), (Get-FileHash $setup.FullName).Hash.ToLower())
