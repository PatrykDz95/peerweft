# Test only. Use OpenSSL 3 from the reference Python install on a clean Windows x64 runner.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path "$PSScriptRoot/../.."
$work = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))
$bin = Join-Path $env:pythonLocation DLLs
Push-Location $work
try {
    Copy-Item "$PSScriptRoot/client.blood","$PSScriptRoot/tls.blood","$PSScriptRoot/sink.blood","$PSScriptRoot/consent.blood","$PSScriptRoot/source.blood" .
    Copy-Item "$PSScriptRoot/profile.blood","$root/experiments/windows/storage.blood" .
    Copy-Item "$PSScriptRoot/combined.blood.in" entry.blood
    Copy-Item "$PSScriptRoot/publish.windows.blood.in" publish.blood
    foreach ($module in 'host','worker','question','text','drop') { Copy-Item "$root/experiments/windows/$module.blood" . }
    $win = Get-Content -Raw "$root/experiments/windows/package.blood"
    $symbols = [regex]::Match($win, 'symbols: \[(.*)\]').Groups[1].Value
    $manifest = Get-Content -Raw "$PSScriptRoot/package.blood"
    $manifest.Replace('"pw_*"', $symbols).Replace('"renameat2"', '"MoveFileExW","CreateFileW","WriteFile"').Replace('"libssl"', '"user32","kernel32","shell32","libssl"') |
        Set-Content -Encoding utf8NoBOM package.blood
    foreach ($module in 'engine','main','map','policy','protocol','hash') {
        $src = Get-Content -Raw -Encoding utf8 "$root/$module.blood"
        $src -replace '(?m)^@export\("[a-zA-Z0-9_]+"\)\r?\n', '' |
            Set-Content -NoNewline -Encoding utf8NoBOM "$module.blood"
    }
    # Generate import libraries from only the functions bound by the client.
    New-Item -ItemType Directory imports | Out-Null
    $symbols = Select-String -Path tls.blood -Pattern '= "([A-Za-z0-9_]+)"$' |
        ForEach-Object { $_.Matches[0].Groups[1].Value }
    foreach ($lib in 'libssl','libcrypto') {
        $dll = "$lib-3.dll"
        Copy-Item "$bin/$dll" .
        $exports = $symbols | Where-Object { ($_ -match '^(SSL_|TLS_)') -eq ($lib -eq 'libssl') }
        @("LIBRARY $dll", 'EXPORTS') + $exports | Set-Content "$lib.def" -Encoding ascii
        lib.exe /nologo /machine:x64 "/def:$lib.def" "/out:imports/$lib.lib"
        if ($LASTEXITCODE) { throw "Cannot create import library for $dll" }
    }
    blood check
    if ($LASTEXITCODE) { throw 'TLS check failed' }
    blood test --engine vm
    if ($LASTEXITCODE) { throw 'TLS tests failed' }
    blood build peerweft.main -o client.exe
    if ($LASTEXITCODE) { throw 'TLS build failed' }
    $env:PW_WASM = '1'
    $env:PW_LOOP = '1'
    python "$PSScriptRoot/interop.py" "$work/client.exe"
    if ($LASTEXITCODE) { throw 'TLS interoperability failed' }
} finally {
    Pop-Location
    Remove-Item -Recurse -Force $work
}
