# claude-hivemind installer for Windows. Run in PowerShell:
#   irm https://mop4r.github.io/claude-hivemind/install.ps1 | iex
#
# 1. Checks Windows, git and Python 3.11+ (offers to install Python with winget if it is missing).
# 2. Downloads the latest claude-hivemind release from GitHub and checks it against the SHA-256 that GitHub
#    publishes for it; nothing is extracted if it does not match.
# 3. Puts it in ~\.claude-hivemind\app and opens hivemind.py, the setup wizard, which asks before changing anything.
# Nothing else is sent anywhere. Read this file before running it if you like: it is short on purpose.
# Everything runs inside one script block, so nothing is left behind in your PowerShell session, and a failure
# prints one line in red instead of closing the window.

& {
    $ErrorActionPreference = 'Stop'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $Pt = (Get-Culture).Name -like 'pt*'
    function Say([string]$en, [string]$pt) { if ($Pt) { Write-Host $pt } else { Write-Host $en } }
    function Fail([string]$en, [string]$pt) { throw $(if ($Pt) { $pt } else { $en }) }

    $Api = 'https://api.github.com/repos/mop4r/claude-hivemind/releases/latest'
    $Base = if ($env:HIVEMIND_HOME) { $env:HIVEMIND_HOME } else { Join-Path $HOME '.claude-hivemind' }
    $Dest = Join-Path $Base 'app'
    $Keep = @('scripts', 'README.md', 'README.pt-BR.md', 'LICENSE', 'HOW-IT-WORKS.md', 'SECURITY.md')

    function Test-Python([string]$exe) {
        # stdin closed and a time limit: a candidate that asks something (or hangs) does not block the installer
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $exe
        $extra = if ((Split-Path $exe -Leaf) -eq 'py.exe') { '-3 ' } else { '' }
        $psi.Arguments = $extra + '-c "import sys; print(sys.executable); print(int(sys.version_info >= (3, 11)))"'
        $psi.UseShellExecute = $false
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.CreateNoWindow = $true
        try { $p = [System.Diagnostics.Process]::Start($psi) } catch { return $null }
        $p.StandardInput.Close()
        if (-not $p.WaitForExit(15000)) {
            taskkill /PID $p.Id /T /F | Out-Null
            return $null
        }
        $linhas = $p.StandardOutput.ReadToEnd().Trim() -split "`r?`n"
        if ($p.ExitCode -eq 0 -and $linhas.Count -ge 2 -and $linhas[1].Trim() -eq '1') { return $linhas[0].Trim() }
        return $null
    }

    function Find-Python {
        # Each candidate is run: the WindowsApps folder may hold the real py.exe (Python Install Manager) or only
        # the Store shortcut, which just returns an error when given arguments.
        $candidatos = @()
        $candidatos += Get-Command py, python, python3 -All -ErrorAction SilentlyContinue | ForEach-Object { $_.Source }
        foreach ($padrao in "$env:LOCALAPPDATA\Python\pythoncore-3*\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe") {
            $candidatos += Get-ChildItem $padrao -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $_.FullName }
        }
        foreach ($exe in ($candidatos | Select-Object -Unique)) {
            $saida = Test-Python $exe
            if ($saida) { return $saida }
        }
        return $null
    }

    function Get-Python {
        $python = Find-Python
        if ($python) { return $python }
        Say 'Python 3.11 or newer was not found.' 'Python 3.11 ou mais novo nao foi encontrado.'
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail 'Install Python from https://www.python.org/downloads/ and run this command again.' 'Instale o Python em https://www.python.org/downloads/ e rode este comando de novo.'
        }
        $resp = Read-Host $(if ($Pt) { 'Instalar o Python 3.12 agora pelo winget (oficial da Microsoft)? [S/n]' } else { 'Install Python 3.12 now with winget (Microsoft official)? [Y/n]' })
        if ($resp -and $resp.Trim().ToLower()[0] -notin @('s', 'y')) {
            Fail 'claude-hivemind needs Python. Nothing was installed.' 'O claude-hivemind precisa do Python. Nada foi instalado.'
        }
        winget install --exact --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        $python = Find-Python
        if (-not $python) { Fail 'Python was installed but python.exe was not found. Open a new PowerShell and run again.' 'O Python foi instalado, mas nao achei o python.exe. Abra um PowerShell novo e rode de novo.' }
        return $python
    }

    function Test-Git {
        if (Get-Command git -ErrorAction SilentlyContinue) { return }
        Say 'git was not found.' 'O git nao foi encontrado.'
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail 'Install git from https://git-scm.com/downloads and run this command again.' 'Instale o git em https://git-scm.com/downloads e rode este comando de novo.'
        }
        $resp = Read-Host $(if ($Pt) { 'Instalar o git agora pelo winget? [S/n]' } else { 'Install git now with winget? [Y/n]' })
        if ($resp -and $resp.Trim().ToLower()[0] -notin @('s', 'y')) {
            Fail 'claude-hivemind needs git. Nothing was installed.' 'O claude-hivemind precisa do git. Nada foi instalado.'
        }
        winget install --exact --id Git.Git --scope user --accept-package-agreements --accept-source-agreements
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail 'git was installed but is not on the PATH yet. Open a new PowerShell and run again.' 'O git foi instalado, mas ainda nao esta no PATH. Abra um PowerShell novo e rode de novo.' }
    }

    function Expand-Package([string]$zip) {
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("claude-hivemind-" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmp | Out-Null
        try {
            Expand-Archive -Path $zip -DestinationPath $tmp
            $raiz = Join-Path $tmp 'claude-hivemind'
            if (-not (Test-Path (Join-Path $raiz 'scripts\hivemind.py'))) { Fail 'Package does not look like claude-hivemind. Nothing was installed.' 'Pacote sem a estrutura do claude-hivemind. Nada foi instalado.' }
            New-Item -ItemType Directory -Force -Path $Dest | Out-Null
            foreach ($item in $Keep) {
                $origem = Join-Path $raiz $item
                if (Test-Path $origem) { Copy-Item -Path $origem -Destination $Dest -Recurse -Force }
            }
            Say "Installed in $Dest" "Instalado em $Dest"
        } finally {
            Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        }
    }

    function Install-Package {
        if ($env:HIVEMIND_PACKAGE) {
            # local package (tests before a release): no SHA-256 from GitHub to compare
            Say "Using the local package $env:HIVEMIND_PACKAGE (not verified against a release)." "Usando o pacote local $env:HIVEMIND_PACKAGE (sem conferir com uma release)."
            Expand-Package $env:HIVEMIND_PACKAGE
            return
        }
        Say 'Downloading the latest version from GitHub...' 'Baixando a versao mais nova do GitHub...'
        $rel = Invoke-RestMethod -Uri $Api -Headers @{ 'User-Agent' = 'claude-hivemind-installer'; 'Accept' = 'application/vnd.github+json' } -TimeoutSec 30
        $asset = $rel.assets | Where-Object { $_.name -match '^claude-hivemind-v?\d+\.\d+\.\d+\.zip$' } | Select-Object -First 1
        if (-not $asset -or $asset.digest -notmatch '^sha256:([0-9a-f]{64})$') {
            Fail 'The latest release has no package with a SHA-256. Nothing was installed.' 'A release mais nova nao traz o pacote com SHA-256. Nada foi instalado.'
        }
        $esperado = $Matches[1]
        if ($asset.browser_download_url -notlike 'https://github.com/*') { Fail 'Package URL is not on GitHub. Nothing was installed.' 'Endereco do pacote fora do GitHub. Nada foi instalado.' }
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("claude-hivemind-" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmp | Out-Null
        try {
            $zip = Join-Path $tmp $asset.name
            Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing -TimeoutSec 120
            $hash = (Get-FileHash -Algorithm SHA256 -Path $zip).Hash.ToLower()
            if ($hash -ne $esperado) { Fail 'The downloaded package does not match the release SHA-256. Nothing was installed.' 'O pacote baixado nao confere com o SHA-256 da release. Nada foi instalado.' }
            Say "Package $($rel.tag_name) verified (SHA-256)." "Pacote $($rel.tag_name) conferido (SHA-256)."
            Expand-Package $zip
        } finally {
            Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        }
    }

    try {
        Say 'claude-hivemind: the same Claude Code on all your PCs.' 'claude-hivemind: o mesmo Claude Code em todos os seus PCs.'
        if ([Environment]::OSVersion.Version.Major -lt 10) { Fail 'claude-hivemind needs Windows 10 or 11.' 'O claude-hivemind precisa do Windows 10 ou 11.' }
        Test-Git
        $Python = Get-Python
        Say "Python: $Python" "Python: $Python"
        if (Test-Path (Join-Path $Dest '.git')) {
            Say "Already installed with git in $Dest (update with git pull). Opening claude-hivemind..." "Ja instalado com git em $Dest (atualize com git pull). Abrindo o claude-hivemind..."
        } else {
            Install-Package
        }
        & $Python -I (Join-Path $Dest 'scripts\hivemind.py')
    } catch {
        Write-Host ""
        Write-Host $_.Exception.Message -ForegroundColor Red
    }
}
