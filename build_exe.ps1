[CmdletBinding()]
param([switch] $SkipInstall)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$BuildDir = Join-Path $Root 'build'
$DistDir = Join-Path $Root 'dist'
$Name = 'CCNA Final Exam Solver'
$ArchiveName = 'CCNA-Final-Exam-Solver-v1.0.0-win64.zip'
$GuiDir = Join-Path $DistDir $Name
$Stage = Join-Path $BuildDir ('stage-' + [Guid]::NewGuid().ToString('N'))
$StagedApp = Join-Path $Stage $Name
$StagedSolver = Join-Path $Stage 'solve_now'
$StagedArchive = Join-Path $Stage $ArchiveName

function Invoke-ProjectPython {
    & $Python @args
    if ($LASTEXITCODE -ne 0) { throw "Python exited with code $LASTEXITCODE ($($args[0]))" }
}

function Assert-OutputPath([string] $Path, [string] $Parent) {
    $pathPrefix = [IO.Path]::GetFullPath($Parent).TrimEnd('\') + '\'
    if (-not [IO.Path]::GetFullPath($Path).StartsWith($pathPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Unexpected output location: $Path"
    }
    if ((Test-Path -LiteralPath $Path) -and ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Build paths must be ordinary directories or files: $Path"
    }
}

Push-Location $Root
try {
    if (-not (Test-Path -LiteralPath $Python)) {
        if ($SkipInstall) { throw 'Run without -SkipInstall first to create .venv.' }
        & python -m venv (Join-Path $Root '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create the Python virtual environment.' }
    }
    if (-not $SkipInstall) {
        Invoke-ProjectPython -m pip install --disable-pip-version-check -r requirements.txt 'pyinstaller>=6.10,<7'
    }
    Invoke-ProjectPython -c "import platform,struct,sys; sys.exit(0 if sys.platform=='win32' and struct.calcsize('P')==8 and platform.machine().upper() in {'AMD64','X86_64'} else 'Use x64 Python on Windows')"
    Invoke-ProjectPython -m pip check
    Invoke-ProjectPython build_answers.py --audit
    Invoke-ProjectPython solve_now.py --verify
    Invoke-ProjectPython gui.py --smoke-test

    Assert-OutputPath $BuildDir $Root
    Assert-OutputPath $DistDir $Root
    Assert-OutputPath $GuiDir $DistDir
    Assert-OutputPath $Stage $BuildDir
    New-Item -ItemType Directory -Path $Stage, $DistDir -Force | Out-Null
    $Common = @('--noconfirm', '--clean', '--onedir', '--log-level', 'WARN',
                '--distpath', $Stage, '--specpath', (Join-Path $BuildDir 'spec'),
                '--icon', (Join-Path $Root 'assets\final.ico'))

    Write-Host 'Building the iframe-only console solver...'
    $SolverArgs = @('--console', '--python-option', 'u', '--name', 'solve_now',
                    '--workpath', (Join-Path $BuildDir 'solver'),
                    '--collect-all', 'rapidfuzz', '--collect-data', 'jsonschema_specifications',
                    (Join-Path $Root 'solve_now.py'))
    Invoke-ProjectPython -m PyInstaller @Common @SolverArgs

    Write-Host 'Building the CustomTkinter dashboard...'
    $GuiArgs = @('--windowed', '--name', $Name, '--workpath', (Join-Path $BuildDir 'gui'),
                 '--version-file', (Join-Path $Root 'assets\version_info.txt'),
                 '--add-data', ((Join-Path $Root 'data\answers.json') + ';data'),
                 '--add-data', ((Join-Path $Root 'data\answers.schema.json') + ';data'),
                 '--add-data', ((Join-Path $Root 'assets\final.ico') + ';assets'),
                 '--collect-all', 'customtkinter', (Join-Path $Root 'gui.py'))
    Invoke-ProjectPython -m PyInstaller @Common @GuiArgs

    Assert-OutputPath $StagedSolver $Stage
    Assert-OutputPath $StagedApp $Stage
    Move-Item -LiteralPath $StagedSolver -Destination (Join-Path $StagedApp 'solver')
    Copy-Item -LiteralPath (Join-Path $Root 'README.md') -Destination $StagedApp
    Invoke-ProjectPython scripts\package_release.py $StagedApp $StagedArchive

    # Publish only after the extracted ZIP passes. Never package a previous runtime.
    if (Test-Path -LiteralPath $GuiDir) {
        $Previous = Join-Path $Stage 'previous'
        Assert-OutputPath $Previous $Stage
        Move-Item -LiteralPath $GuiDir -Destination $Previous
        $ExistingLogs = Join-Path $Previous 'runtime'
        if (Test-Path -LiteralPath $ExistingLogs) {
            Assert-OutputPath $ExistingLogs $Previous
            Copy-Item -LiteralPath $ExistingLogs -Destination $StagedApp -Recurse
        }
        Write-Host "Previous local build retained at $Previous"
    }
    Move-Item -LiteralPath $StagedApp -Destination $GuiDir
    foreach ($file in @($ArchiveName, "$ArchiveName.sha256")) {
        $destination = Join-Path $DistDir $file
        Assert-OutputPath $destination $DistDir
        Move-Item -LiteralPath (Join-Path $Stage $file) -Destination $destination -Force
    }
    Write-Host "GUI: $GuiDir\$Name.exe"
    Write-Host "ZIP: $DistDir\$ArchiveName"
}
finally {
    Pop-Location
}
