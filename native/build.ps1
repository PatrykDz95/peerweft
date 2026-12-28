# Build and test the native application. Run from a Windows x64 developer prompt
# with Blood, LLVM and Python 3.12 with requirements.txt.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path "$PSScriptRoot/.."
$work = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid())
$out = Join-Path $root 'build/PeerweftBlood'
python "$PSScriptRoot/stage.py" windows $work
if ($LASTEXITCODE) { throw 'Staging failed' }
Push-Location $work
try {
    foreach ($lib in 'libssl','libcrypto') {
        lib.exe /nologo /machine:x64 "/def:$lib.def" "/out:imports/$lib.lib"
        if ($LASTEXITCODE) { throw "Cannot create import library for $lib" }
    }
    blood check
    if ($LASTEXITCODE) { throw 'Check failed' }
    blood test --engine vm
    if ($LASTEXITCODE) { throw 'Tests failed' }
    blood build peerweft.main -o PeerweftBlood.exe
    if ($LASTEXITCODE) { throw 'Build failed' }
    mt.exe -nologo -manifest "$PSScriptRoot/app.manifest" "-outputresource:PeerweftBlood.exe;1"
    if ($LASTEXITCODE) { throw 'Cannot add the manifest' }
    New-Item -ItemType Directory -Force $out | Out-Null
    Copy-Item PeerweftBlood.exe $out -Force
    # OpenSSL and the C runtime of the Python installation.
    foreach ($dll in 'libssl-3.dll','libcrypto-3.dll') { Copy-Item "$env:pythonLocation/DLLs/$dll" $out -Force }
    Copy-Item "$env:pythonLocation/vcruntime140.dll" $out -Force
    Copy-Item "$PSScriptRoot/CZYTAJ.txt","$PSScriptRoot/THIRD-PARTY.txt","$root/LICENSE" $out -Force
    dumpbin.exe /nologo /dependents "$out/PeerweftBlood.exe" | Select-String '\.dll' | ForEach-Object { $_.Line.Trim() }
    dumpbin.exe /nologo /headers "$out/PeerweftBlood.exe" |
        Select-String 'subsystem|Dynamic base|NX compatible|High Entropy' | ForEach-Object { $_.Line.Trim() }
    $env:PW_WASM = '1'
    $env:PW_LOOP = '1'
    python "$PSScriptRoot/check.py" "$out/PeerweftBlood.exe"
    if ($LASTEXITCODE) { throw 'Worker checks failed' }
    python "$PSScriptRoot/window_check.py" "$out/PeerweftBlood.exe"
    if ($LASTEXITCODE) { throw 'Window checks failed' }
    Get-FileHash "$out/*" | Format-Table Hash,@{n='File';e={Split-Path $_.Path -Leaf}} -AutoSize
} finally {
    Pop-Location
    Remove-Item -Recurse -Force -LiteralPath $work
}
