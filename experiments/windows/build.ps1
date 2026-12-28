# Run from a Windows x64 developer prompt with Blood and LLVM available.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path "$PSScriptRoot/../.."
$work = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))
$target = Join-Path $root 'build/PeerweftNative.exe'
New-Item -ItemType Directory -Force "$root/build" | Out-Null
Push-Location $work
try {
    Copy-Item "$PSScriptRoot/*.blood" .
    foreach ($module in 'engine','main','map','policy','protocol','hash') {
        # Only the shared library needs C exports. In an executable Blood
        # restricts calls to exported symbols from ordinary helper functions.
        $src = Get-Content -Raw -Encoding utf8 "$root/$module.blood"
        $src -replace '(?m)^@export\("[a-zA-Z0-9_]+"\)\r?\n', '' |
            Set-Content -NoNewline -Encoding utf8NoBOM "$module.blood"
    }
    blood check
    if ($LASTEXITCODE) { throw 'Blood check failed' }
    blood test --engine vm
    if ($LASTEXITCODE) { throw 'Blood tests failed' }
    blood build peerweft.main -o PeerweftNative.exe
    if ($LASTEXITCODE) { throw 'Build failed' }
    $app = Start-Process -FilePath "$work/PeerweftNative.exe" -ArgumentList '--smoke' -PassThru
    if (!$app.WaitForExit(30000)) { $app.Kill(); throw 'Smoke test timed out' }
    if ($app.ExitCode -ne 0) { throw "Smoke failure $($app.ExitCode)" }
    Copy-Item PeerweftNative.exe $target -Force
    Get-FileHash $target
} finally {
    Pop-Location
    Remove-Item -Recurse -Force $work
}
