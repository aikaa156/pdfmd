param(
    [Parameter(Mandatory = $true)][string]$Setup,     # ColophonSetup-VERSION.exe
    [Parameter(Mandatory = $true)][string]$Logs       # a folder for what was written
)

# Installs Colophon without a window, runs the installed one's own checks, updates it and removes it. For a PC of the tests: it takes away the Colophon that is
# installed there, so it refuses to start where there is one.
$ErrorActionPreference = "Stop"
$app = Join-Path $env:LOCALAPPDATA "Programs\Colophon"
if (Test-Path -LiteralPath $app) { throw "Colophon is installed in $app already. This script would remove it." }
New-Item -ItemType Directory -Force $Logs | Out-Null
$failed = @()

function Invoke-Setup([string]$file, [string]$name, [string[]]$more) {
    $run = Start-Process -FilePath $file -ArgumentList (@("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$(Join-Path $Logs "$name.log")`"") + $more) -Wait -PassThru
    if ($run.ExitCode -ne 0) { throw "$name ended with status $($run.ExitCode)" }
}
function Confirm-That([string]$what, [bool]$is) {
    Write-Host ("{0}  {1}" -f $(if ($is) { "ok  " } else { "FAIL" }), $what)
    if (-not $is) { $script:failed += $what }
}
function Test-Offered([string]$ending) {
    $key = Get-Item -LiteralPath "HKCU:\Software\Classes\.$ending\OpenWithProgids" -ErrorAction SilentlyContinue
    ($null -ne $key) -and ($key.GetValueNames() -contains "Colophon.File.$ending")
}

function Test-Refused([string]$name, [string[]]$more) {
    $run = Start-Process -FilePath $Setup -ArgumentList (@("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$(Join-Path $Logs "$name.log")`"") + $more) -Wait -PassThru
    $run.ExitCode -ne 0
}

# Somebody else's folder, with a python folder in it
$theirs = Join-Path $Logs "theirs"
New-Item -ItemType Directory -Force (Join-Path $theirs "python") | Out-Null
Set-Content -LiteralPath (Join-Path $theirs "python\mine.py") -Value "x"
Confirm-That "it does not go into another folder" ((Test-Refused "other-folder" @("/DIR=`"$theirs`"")) -and (Test-Path -LiteralPath (Join-Path $theirs "python\mine.py")) -and -not (Test-Path -LiteralPath (Join-Path $theirs "colophon-win.exe")))

$newKey = "HKCU:\Software\Classes\.mdz\ShellNew"
function Get-ColophonTemplatePath {
    $key = Get-Item -LiteralPath $newKey -ErrorAction SilentlyContinue
    if ($key) { $key.GetValue("FileName") }
}

Invoke-Setup $Setup "install" @()
$template = Join-Path $app "Colophon.mdz"
Confirm-That "New copies the installed document" (((Get-ColophonTemplatePath) -eq $template) -and (Test-Path -LiteralPath $template))
$exe = Join-Path $app "colophon-win.exe"
Confirm-That "it is in the person's own folder" (Test-Path -LiteralPath $exe)
Confirm-That "the first ticks: .md and .pdf are offered, .txt is not" ((Test-Offered "md") -and (Test-Offered "markdown") -and (Test-Offered "pdf") -and -not (Test-Offered "txt"))
Confirm-That "a double click on .mdz opens it" ((Get-Item -LiteralPath "HKCU:\Software\Classes\.mdz").GetValue("") -eq "Colophon.File.mdz")
Confirm-That "Pandoc and Typst are not inside" (-not (Get-ChildItem -LiteralPath $app -Recurse -File | Where-Object { $_.Name -match '^(pandoc|typst|tectonic|git)\.exe$' }))
Confirm-That "each type has its icon" (Test-Path -LiteralPath (Get-Item -LiteralPath "HKCU:\Software\Classes\Colophon.File.md\DefaultIcon").GetValue(""))
Confirm-That "the licences are there" (Test-Path -LiteralPath (Join-Path $app "licences\Python\LICENSE.txt"))

# Its own checks, with the pdfmd and the Python that were installed
foreach ($check in "selftest", "smoke-setup", "smoke-unsaved", "smoke-mdz") {
    $log = Join-Path $Logs "$check.txt"
    $env:COLOPHON_SMOKE_LOG = $log
    $run = Start-Process -FilePath $exe -ArgumentList "--$check" -PassThru -RedirectStandardOutput (Join-Path $Logs "$check.out.txt") -RedirectStandardError (Join-Path $Logs "$check.err.txt")
    $null = $run.Handle                     # without it the exit status is lost
    $ended = $run.WaitForExit(600000)
    if (-not $ended) { $run.Kill() }
    foreach ($file in $log, (Join-Path $Logs "$check.out.txt"), (Join-Path $Logs "$check.err.txt")) { if ((Test-Path -LiteralPath $file) -and (Get-Item -LiteralPath $file).Length) { Get-Content -LiteralPath $file -Encoding UTF8; break } }
    Confirm-That "--$check" ($ended -and $run.ExitCode -eq 0)
}
$env:COLOPHON_SMOKE_LOG = $null

# An update: what an old version left goes, and a type that is not ticked any more is taken back
Set-Content -LiteralPath (Join-Path $app "python\site-packages\old_module.py") -Value "x"
$open = New-Object System.Threading.Mutex($false, "ColophonIsOpen")      # as Colophon does while it is open
Confirm-That "no update while Colophon is open" ((Test-Refused "open" @()) -and (Test-Path -LiteralPath (Join-Path $app "python\site-packages\old_module.py")))
$open.Dispose()
Invoke-Setup $Setup "update" @("/TASKS=`"text,text\md,plain,plain\txt`"")
Confirm-That "unticking .mdz removes New" (-not (Get-ColophonTemplatePath))
$mdz = Get-Item -LiteralPath "HKCU:\Software\Classes\.mdz" -ErrorAction SilentlyContinue
Confirm-That "without its tick, .mdz points at nothing of Colophon's" (-not (Test-Offered "mdz") -and (($null -eq $mdz) -or -not $mdz.GetValue("")))
Confirm-That "an update takes old modules away" (-not (Test-Path -LiteralPath (Join-Path $app "python\site-packages\old_module.py")))
Confirm-That "other ticks: .txt came, .pdf went, .md stayed" ((Test-Offered "txt") -and (Test-Offered "md") -and -not (Test-Offered "pdf") -and -not (Test-Path "HKCU:\Software\Classes\Colophon.File.pdf"))

Invoke-Setup $Setup "restore-mdz" @("/TASKS=text,text\mdz")
Confirm-That "ticking .mdz again restores New" ((Get-ColophonTemplatePath) -eq $template)
$remover = Get-ChildItem -LiteralPath $app -Filter "unins*.exe" | Select-Object -First 1
Invoke-Setup $remover.FullName "remove" @()
for ($i = 0; $i -lt 60 -and (Test-Path -LiteralPath $app); $i++) { Start-Sleep -Milliseconds 500 }      # it goes on in a copy of itself
Confirm-That "removed, with its folder" (-not (Test-Path -LiteralPath $app))
Confirm-That "nothing is offered any more" (-not (Test-Offered "md") -and -not (Test-Offered "txt") -and -not (Test-Path "HKCU:\Software\Classes\Colophon.File.md"))
Confirm-That "uninstall removes New" (-not (Get-ColophonTemplatePath))
$left = Get-Item -LiteralPath "HKCU:\Software\Classes\.mdz" -ErrorAction SilentlyContinue
Confirm-That "nor for a double click" (($null -eq $left) -or -not $left.GetValue(""))

if ($failed.Count) { throw "$($failed.Count) failed: $($failed -join '; ')" }
