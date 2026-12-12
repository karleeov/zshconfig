#Requires -Version 7
# Registers mcp/servers.json with Claude Code (user scope) and pi (global mcp.json).
# Called by deploy.ps1 and by `zsc mcp register`.
#
# Registration goes through each CLI, so ~/.claude.json and ~/.pi/agent/mcp.json are
# never hand-edited. Both paths are idempotent: Claude is re-registered only when the
# stored command differs, and `pi mcp add` replaces by design.
param([string]$Repo = (Split-Path $PSScriptRoot -Parent))

function Register-McpServers {
    $cfgPath = Join-Path $Repo 'mcp\servers.json'
    if (-not (Test-Path $cfgPath)) { return }
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json

    $repoWsl = $null
    $wslHome = $null
    if (Get-Command wsl.exe -ErrorAction SilentlyContinue) {
        $repoWsl = (& wsl.exe -e wslpath -a $Repo 2>$null | Select-Object -First 1)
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
                    if ($existing) { & $claude.Source mcp remove -s user $s.name 2>$null | Out-Null }
                    & $claude.Source mcp add -s user $s.name -- $s.command @mcpArgs
                    if ($LASTEXITCODE -eq 0) {
                        Write-Host "  registered claude: $($s.name)"
                    } else {
                        Write-Host "  WARN    claude: $($s.name) registration failed - run manually:" -ForegroundColor Yellow
                        Write-Host "          claude mcp add -s user $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
                    }
                }
            }
        } else {
            Write-Host "  manual  claude: claude mcp add -s user $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
        }

        if ($pi) {
            & $pi.Source mcp add $s.name --description $s.description -- $s.command @mcpArgs
            if ($LASTEXITCODE -eq 0) {
                Write-Host "  registered pi: $($s.name)"
            } else {
                Write-Host "  WARN    pi: $($s.name) registration failed - run manually:" -ForegroundColor Yellow
                Write-Host "          pi mcp add $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
            }
        } else {
            Write-Host "  manual  pi: pi mcp add $($s.name) -- $($s.command) $($mcpArgs -join ' ')"
        }
    }
}

Register-McpServers
