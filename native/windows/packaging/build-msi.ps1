<#
.SYNOPSIS
  Build the SkyDive MSI for Windows x64: the client and the bundled brain.

.DESCRIPTION
  1. cargo build --locked --release of skydive-windows.
  2. A standalone CPython (python-build-standalone "install_only" archive for
     x86_64-pc-windows-msvc), checked against the SHA-256 you pass, and its
     licences (tools\release\runtime_licenses.py: the archive must be one
     tools\release\runtime-licenses.json covers; needs zstd on PATH).
  3. The brain's dependencies as wheels from PyPI checked against
     tools\release\brain-lock.txt and brain-lock-windows.txt (pip
     --require-hashes), then the brain itself from this checkout, offline.
  4. WiX Toolset 5 (pinned) builds out\SkyDive-<version>-x64.msi.

  It builds a file. It does not sign, upload or publish anything.
  Not run on a real machine yet (see ..\README.md).

.EXAMPLE
  pwsh native/windows/packaging/build-msi.ps1 -PythonUrl <archive URL> -PythonSha256 <hex>
#>
param(
  [Parameter(Mandatory = $true)] [string] $PythonUrl,
  [Parameter(Mandatory = $true)] [ValidatePattern('^[0-9a-fA-F]{64}$')] [string] $PythonSha256,
  [string] $Version = "0.2.0",
  [string] $WixVersion = "5.0.2"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Here = $PSScriptRoot
$Root = (Resolve-Path -LiteralPath (Join-Path $Here "..\..\..")).Path
$Out = Join-Path $Here "out"
$Stage = Join-Path $Out "stage"

if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "bin"), (Join-Path $Stage "brain") | Out-Null

Write-Host "1/4 client (release)"
# No build-machine paths in the binary: panic locations name the checkout
# and the cargo registry (which holds the user name); map both to neutral names.
$CargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME ".cargo" }
$PreviousRustFlags = $env:RUSTFLAGS
try {
  $env:RUSTFLAGS = "--remap-path-prefix=$Root=skydive --remap-path-prefix=$CargoHome=cargo"
  cargo build --locked --release --manifest-path (Join-Path $Root "native\Cargo.toml") -p skydive-windows --bin skydive-windows
  if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }
} finally {
  $env:RUSTFLAGS = $PreviousRustFlags
}
Copy-Item -LiteralPath (Join-Path $Root "native\target\release\skydive-windows.exe") -Destination (Join-Path $Stage "bin")

Write-Host "2/4 standalone Python, checked"
$Archive = Join-Path $Out "python.tar.gz"
Invoke-WebRequest -Uri $PythonUrl -OutFile $Archive -UseBasicParsing
$Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Archive).Hash
if ($Actual -ne $PythonSha256.ToUpperInvariant()) { throw "Python archive SHA-256 is $Actual, expected $PythonSha256" }
tar -xzf $Archive -C (Join-Path $Stage "brain")
if ($LASTEXITCODE -ne 0) { throw "cannot extract the Python archive" }
$Python = Join-Path $Stage "brain\python\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "the archive has no python\python.exe (use an install_only build)" }
# The runtime's licences: its own LICENSE.txt, and those of the libraries CPython links (OpenSSL,
# SQLite, ...), which only the same build's full archive carries. tools\release\runtime-licenses.json
# pins that archive for each install_only archive it covers; any other -PythonSha256 stops here.
# Needs the zstd command on PATH (the runtime is older than Python 3.14).
& $Python -I -B (Join-Path $Root "tools\release\runtime_licenses.py") bundle --target x86_64-pc-windows-msvc `
  --runtime (Join-Path $Stage "brain\python") --runtime-sha256 $PythonSha256 --cache $Out `
  --out (Join-Path $Stage "THIRD_PARTY_LICENSES-python-runtime.txt")
if ($LASTEXITCODE -ne 0) { throw "cannot write the Python runtime licences" }

Write-Host "3/4 brain: hash-locked dependency wheels from PyPI, then the brain itself offline"
$PyDir = Join-Path $Stage "brain\python"
# The same hash lock as the DMG (tools\release\brain-lock.txt), filtered to
# what installs on Windows, plus the Windows-only pins (brain-lock-windows.txt:
# pywin32, which mcp needs on win32); no pip config file or PIP_* variable from
# this machine.
$Locked = Join-Path $Out "brain-requirements.txt"
$Lines = & $Python -I (Join-Path $Root "tools\release\dmg_brain.py") requirements --platform windows
if ($LASTEXITCODE -ne 0) { throw "cannot list the locked dependencies" }
Set-Content -LiteralPath $Locked -Value $Lines -Encoding ascii
Get-ChildItem Env: | Where-Object { $_.Name -like "PIP_*" } | ForEach-Object { Remove-Item -LiteralPath ("Env:" + $_.Name) }
$env:PIP_CONFIG_FILE = "nul"
$env:PIP_NO_INPUT = "1"
$PipInstall = @("-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-compile",
  "--no-warn-script-location", "--no-deps")
& $Python @PipInstall --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r $Locked
if ($LASTEXITCODE -ne 0) { throw "pip install of the locked dependencies failed" }
# A clean copy, so no stale build\ in the checkout reaches the package; built
# with the setuptools the lock just installed.
$Project = Join-Path $Out "project"
if (Test-Path -LiteralPath $Project) { Remove-Item -LiteralPath $Project -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Project | Out-Null
foreach ($Item in @("engine", "pyproject.toml", "README.md", "LICENSE")) {
  Copy-Item -LiteralPath (Join-Path $Root $Item) -Destination $Project -Recurse
}
Get-ChildItem -LiteralPath $Project -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
& $Python @PipInstall --no-build-isolation --no-index $Project
if ($LASTEXITCODE -ne 0) { throw "pip install of the brain failed" }
& $Python -I -m pip check
if ($LASTEXITCODE -ne 0) { throw "pip check failed" }
# Strip this machine's paths, as the macOS DMG build does:
# - direct_url.json records the checkout this was installed from (file:///...);
# - console-script launchers in Scripts\ embed the build-time python.exe path
#   (the brain runs as `python.exe -m skydive.interfaces.cli`, pip as `python -m pip`);
# - byte-code is compiled once here with the stage folder stripped (-s) and a
#   neutral prefix (-p), and unchecked-hash so it stays valid wherever it lands.
#   -B and -f, as the macOS DMG build does: -I ignores PYTHONDONTWRITEBYTECODE,
#   so the modules compileall and its workers import would be cached with full
#   paths first and then skipped as up to date.
Get-ChildItem -LiteralPath (Join-Path $PyDir "Lib\site-packages") -Recurse -Filter "direct_url.json" | Remove-Item -Force
$Scripts = Join-Path $PyDir "Scripts"
if (Test-Path -LiteralPath $Scripts) { Remove-Item -LiteralPath $Scripts -Recurse -Force }
Get-ChildItem -LiteralPath $PyDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
& $Python -I -B -m compileall -f -q -j 0 --invalidation-mode unchecked-hash -s $PyDir -p "brain\python" (Join-Path $PyDir "Lib")
if ($LASTEXITCODE -ne 0) { throw "compileall failed" }
# mcp too: on Windows its package import loads pywin32 (win32api, win32job).
& $Python -I -B -c "import mcp, skydive, sys; print('brain', skydive.__name__, sys.version)"
if ($LASTEXITCODE -ne 0) { throw "the bundled brain does not import" }
Copy-Item -LiteralPath (Join-Path $Here "skydive-brain.cmd") -Destination $Stage
Copy-Item -LiteralPath (Join-Path $Root "LICENSE") -Destination (Join-Path $Stage "LICENSE.txt")
# The notices and the licence files of every crate compiled into the client
# (THIRD_PARTY_NOTICES.md: obligations).
Copy-Item -LiteralPath (Join-Path $Root "THIRD_PARTY_NOTICES.md") -Destination $Stage
& $Python -I -B (Join-Path $Root "tools\release\rust_licenses.py") bundle --package skydive-windows `
  --target x86_64-pc-windows-msvc --out (Join-Path $Stage "THIRD_PARTY_LICENSES-rust.txt")
if ($LASTEXITCODE -ne 0) { throw "cannot write the Rust crate licences" }

# Nothing in the package may name the checkout or the stage folder: fail the
# build if any file does. The cargo home (the build user's profile) is checked
# in the files we build ourselves: the client, the brain's own package, its
# dist-info and the launcher. Not in the prebuilt PyPI wheels: their Rust
# extensions (cryptography, pydantic-core, rpds-py) are built by their
# maintainers on GitHub-hosted runners and carry that runner's
# C:\Users\runneradmin\.cargo paths, the same string as this runner's cargo
# home but not this machine.
$Needles = @($Root, $Stage) | ForEach-Object { $_; $_.Replace('\', '/') } | Select-Object -Unique
$CargoNeedles = @($CargoHome) | ForEach-Object { $_; $_.Replace('\', '/') } | Select-Object -Unique
$SitePackages = Join-Path $PyDir "Lib\site-packages"
$Own = @(Get-ChildItem -LiteralPath (Join-Path $Stage "bin") -Recurse -File) +
  @(Get-ChildItem -LiteralPath $SitePackages -Directory | Where-Object { $_.Name -eq "skydive" -or $_.Name -like "skydive-*.dist-info" } |
    Get-ChildItem -Recurse -File) +
  @(Get-Item -LiteralPath (Join-Path $Stage "skydive-brain.cmd"))
if ($Own.Count -lt 3) { throw "the files to check for the cargo home were not found" }
$Hits = @(Get-ChildItem -LiteralPath $Stage -Recurse -File | Select-String -SimpleMatch -Pattern $Needles -List) +
  @($Own | Select-String -SimpleMatch -Pattern $CargoNeedles -List)
if ($Hits) {
  $Hits | ForEach-Object { Write-Host "build path in: $($_.Path)" }
  throw "build-machine paths left in the package (see above)"
}

Write-Host "4/4 MSI (WiX $WixVersion)"
# Keep each pin in its own directory so changing -WixVersion or building
# another release cannot silently reuse the previous wix.exe.
$Tools = Join-Path $Out ("tools\wix-" + [Uri]::EscapeDataString($WixVersion))
if (-not (Test-Path -LiteralPath (Join-Path $Tools "wix.exe"))) {
  dotnet tool install --tool-path $Tools wix --version $WixVersion
  if ($LASTEXITCODE -ne 0) { throw "cannot install WiX $WixVersion" }
}
$Msi = Join-Path $Out "SkyDive-$Version-x64.msi"
& (Join-Path $Tools "wix.exe") build (Join-Path $Here "SkyDive.wxs") -arch x64 -d "Version=$Version" -d "StageDir=$Stage" -o $Msi
if ($LASTEXITCODE -ne 0) { throw "wix build failed" }

$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Msi).Hash
Write-Host "built $Msi"
Write-Host "sha256 $Hash"
Write-Host "Not signed and not published. Install for a test with: msiexec /i `"$Msi`""
