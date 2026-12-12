#Requires -Version 7
# Run from anywhere on Windows: ./deploy.ps1
$ErrorActionPreference = 'Stop'

$repo = $PSScriptRoot

function Backup-Copy {
    param([string]$Source, [string]$Target)
    $parent = Split-Path $Target -Parent
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    if ((Test-Path $Target) -and ((Get-FileHash $Source).Hash -ne (Get-FileHash $Target).Hash)) {
        Copy-Item $Target "$Target.bak" -Force
        Write-Host "backed up: $Target -> $Target.bak"
    }
    Copy-Item $Source $Target -Force
    Write-Host "installed: $Target"
}

Backup-Copy -Source (Join-Path $repo '.wezterm.lua') `
            -Target (Join-Path $env:USERPROFILE '.config\wezterm\wezterm.lua')
Backup-Copy -Source (Join-Path $repo 'starship.toml') `
            -Target (Join-Path $env:USERPROFILE '.config\starship.toml')
Backup-Copy -Source (Join-Path $repo 'pwsh\Microsoft.PowerShell_profile.ps1') `
            -Target $PROFILE

# lazygit (config lives at %LOCALAPPDATA%\lazygit\config.yml)
Backup-Copy -Source (Join-Path $repo 'lazygit\config.yml') `
            -Target (Join-Path $env:LOCALAPPDATA 'lazygit\config.yml')

# git: XDG config merged with ~/.gitconfig (delta pager, aliases, ghq root)
Backup-Copy -Source (Join-Path $repo 'git\config') `
            -Target (Join-Path $env:USERPROFILE '.config\git\config')

# mise: global tool versions (node/python/rust/go/ghq)
Backup-Copy -Source (Join-Path $repo 'mise\config.toml') `
            -Target (Join-Path $env:USERPROFILE '.config\mise\config.toml')

# nvim: LazyVim config (Neovim on Windows reads %LOCALAPPDATA%\nvim)
$nvimTarget = Join-Path $env:LOCALAPPDATA 'nvim'
New-Item -ItemType Directory -Path $nvimTarget -Force | Out-Null
Copy-Item (Join-Path $repo 'nvim\*') $nvimTarget -Recurse -Force
Write-Host "installed: $nvimTarget (LazyVim)"

# agent skills: vendored set -> the canonical shared store %USERPROFILE%\.agents\skills
# (read natively by pi, Kimi CLI, OpenCode; Claude Code + Copilot CLI reach it
# through the ~/.claude/skills junction that `zsc skills install` creates).
# Backups go OUTSIDE the store dir, so stale copies are never indexed as skills.
$skillsSrc = Join-Path $repo 'skills'
function Sync-Skills {
    param([string]$TargetRoot)
    $bakRoot = "$TargetRoot.bak"
    New-Item -ItemType Directory -Path $TargetRoot -Force | Out-Null
    foreach ($src in (Get-ChildItem $skillsSrc -Directory)) {
        $dst = Join-Path $TargetRoot $src.Name
        if ((Test-Path $dst) -and (& $DirHash $src.FullName) -ne (& $DirHash $dst)) {
            New-Item -ItemType Directory -Path $bakRoot -Force | Out-Null
            if (Test-Path (Join-Path $bakRoot $src.Name)) { Remove-Item (Join-Path $bakRoot $src.Name) -Recurse -Force }
            Copy-Item $dst (Join-Path $bakRoot $src.Name) -Recurse -Force
            Write-Host "backed up: $dst -> $bakRoot\$($src.Name)"
        }
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        Copy-Item $src.FullName $dst -Recurse -Force
        Write-Host "installed: $dst"
    }
}
if (Test-Path $skillsSrc) {
    $DirHash = {
        param([string]$Path)
        (Get-ChildItem $Path -Recurse -File | Sort-Object FullName |
            ForEach-Object { '{0}:{1}' -f $_.FullName.Substring($Path.Length + 1), (Get-FileHash $_.FullName).Hash }) -join '|'
    }
    Sync-Skills (Join-Path $env:USERPROFILE '.agents\skills')  # canonical store (pi/Kimi/OpenCode native; Claude Code via junction)
}
# zsc CLI shim: %USERPROFILE%\bin\zsc.cmd on PATH
$binDir = Join-Path $env:USERPROFILE 'bin'
New-Item -ItemType Directory -Path $binDir -Force | Out-Null
$shimPath = Join-Path $binDir 'zsc.cmd'
Set-Content -Path $shimPath -Value "@pwsh -NoProfile -ExecutionPolicy Bypass -File `"$repo\bin\zsc.ps1`" %*" -Encoding Ascii
$key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
$curPath = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
if ($curPath -notlike "*$binDir*") {
    $key.SetValue('Path', ($curPath.TrimEnd(';') + ";$binDir"), [Microsoft.Win32.RegistryValueKind]::ExpandString)
    [Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path', 'User'), 'User')
    Write-Host "PATH updated: $binDir (new terminals only)"
}
$key.Close()
Write-Host "installed: $shimPath"

# MCP servers (mcp/servers.json) -> Claude Code (user scope) + pi (global mcp.json).
# Registration goes through each CLI, so ~/.claude.json and ~/.pi/agent/mcp.json are
# never hand-edited. Both paths are idempotent: Claude is re-registered only when the
# stored command differs, and `pi mcp add` replaces by design.
function Register-McpServers {
    $cfgPath = Join-Path $repo 'mcp\servers.json'
    if (-not (Test-Path $cfgPath)) { return }
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json

    $repoWsl = $null
    $wslHome = $null
    if (Get-Command wsl.exe -ErrorAction SilentlyContinue) {
        $repoWsl = (& wsl.exe -e wslpath -a $repo 2>$null | Select-Object -First 1)
        $wslHome = (& wsl.exe -e bash -lc 'printf %s "$HOME"' 2>$null | Select-Object -First 1)
    }

    $claude = Get-Command claude -ErrorAction SilentlyContinue
    $pi = Get-Command pi -ErrorAction SilentlyContinue
    $claudeServers = $null
    $claudeCfgPath = Join-Path $env:USERPROFILE '.claude.json'
    if ($claude -and (Test-Path $claudeCfgPath)) {
        try { $claudeServers = (Get-Content $claudeCfgPath -Raw | ConvertFrom-Json).mcpServers } catch { $claudeServers = $null }
    }

    foreach ($s in $cfg.servers) {
        $mcpArgs = @($s.args)
        if (($mcpArgs -join ' ') -match '\{\{') {
            if (-not $repoWsl -or -not $wslHome) {
                Write-Host "  skip    $($s.name): WSL unavailable - register it manually later" -ForegroundColor Yellow
                continue
            }
            $mcpArgs = @($mcpArgs | ForEach-Object {
                $_.Replace('{{REPO_WSL}}', $repoWsl).Replace('{{WSL_HOME}}', $wslHome)
            })
            $venvPy = "$wslHome/.local/share/zsc/mcp-venv/bin/python"
            & wsl.exe -e $venvPy -c 'import fastmcp' 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Host "  note    $($s.name): fastmcp is not importable by $venvPy - run 'zsc pentest' inside WSL first" -ForegroundColor Yellow
            }
        }

        if ($claude) {
            if (($s.PSObject.Properties.Name -contains 'claude') -and -not $s.claude) {
                Write-Host "  skip    claude: $($s.name) ($($s.note))"
            } else {
                $prop = if ($claudeServers) { $claudeServers.PSObject.Properties[$s.name] } else { $null }
                $existing = if ($prop) { $prop.Value } else { $null }
                $desired = "$($s.command) $($mcpArgs -join ' ')"
                $current = if ($existing) { "$($existing.command) $(@($existing.args) -join ' ')" } else { '' }
                if ($existing -and $current -eq $desired) {
                    Write-Host "  ok      claude: $($s.name) (already registered)"
                } else {
                    try {
                        if ($existing) { & $claude.Source mcp remove -s user $s.name 2>$null | Out-Null }
                        & $claude.Source mcp add -s user $s.name -- $s.command @mcpArgs
                        Write-Host "  registered claude: $($s.name)"
                    } catch {
                        Write-Host "  WARN    claude: $($s.name) - $($_.Exception.Message)" -ForegroundColor Yellow
                    }
                }
            }
        } else {
            Write-Host "  manual  claude: claude mcp add -s user $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
        }

        if ($pi) {
            try {
                & $pi.Source mcp add $s.name --description $s.description -- $s.command @mcpArgs
                Write-Host "  registered pi: $($s.name)"
            } catch {
                Write-Host "  WARN    pi: $($s.name) - $($_.Exception.Message)" -ForegroundColor Yellow
            }
        } else {
            Write-Host "  manual  pi: pi mcp add $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
        }
    }
}
Register-McpServers

Write-Host ''
Write-Host 'done. restart your terminal.'
