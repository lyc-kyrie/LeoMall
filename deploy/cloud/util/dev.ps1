# LeoMall 本地 Docker 编排快捷入口（Windows）
#
# 没装 PowerShell 7 时用 powershell -File 代替（脚本兼容 Windows PowerShell 5.1；
# 本文件必须保持 UTF-8 BOM，5.1 才能正确读中文，否则会报字符串未终止）。
#
# 用法：
#   pwsh -File deploy\cloud\util\dev.ps1                    # 起（默认 -Action up）
#   pwsh -File deploy\cloud\util\dev.ps1 status             # 容器状态 + 三个探活
#   pwsh -File deploy\cloud\util\dev.ps1 logs -Service backend
#   pwsh -File deploy\cloud\util\dev.ps1 restart
#   pwsh -File deploy\cloud\util\dev.ps1 rebuild            # 重跑 cloud 前端 + 组装 + 重建镜像
#   pwsh -File deploy\cloud\util\dev.ps1 rebuild -Full      # 连 jar 一起 mvn 打包
#   pwsh -File deploy\cloud\util\dev.ps1 down               # 停（数据保留）
#   pwsh -File deploy\cloud\util\dev.ps1 down -Purge        # 停并删命名卷（需输入 yes）
#
# 前置：Docker Desktop 已启动；首次会从 .env.example 生成 package\.env（随机密钥，80 端口需空闲）
param(
    [ValidateSet('up', 'down', 'restart', 'status', 'logs', 'rebuild')]
    [string]$Action = 'up',
    [switch]$Build,      # up：强制重建镜像
    [switch]$Full,       # rebuild：后端也重新 mvn 打包（默认复用已有 jar）
    [switch]$Purge,      # down：连命名卷一起删
    [string]$Service     # logs：只看某个服务
)
$ErrorActionPreference = 'Stop'

$CloudDir = Split-Path -Parent $PSScriptRoot
$RepoRoot = (Resolve-Path (Join-Path $CloudDir '..\..')).Path
$Pkg = Join-Path $CloudDir 'package'
$ComposeFile = Join-Path $Pkg 'docker-compose.yml'

function Assert-Docker {
    docker info --format '{{.ServerVersion}}' *> $null
    if ($LASTEXITCODE -ne 0) { throw 'Docker 守护进程不可用：请先启动 Docker Desktop 再试。' }
}

function Assert-Package {
    if (-not (Test-Path -LiteralPath $ComposeFile)) {
        throw "缺少 $ComposeFile`n先运行：pwsh -File deploy\cloud\util\package.ps1 -SkipBackend"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Pkg 'leomall\leomall.jar'))) {
        throw "包内缺少 leomall.jar`n先运行：pwsh -File deploy\cloud\util\package.ps1"
    }
}

function Initialize-Env {
    $envFile = Join-Path $Pkg '.env'
    if (Test-Path -LiteralPath $envFile) { return }
    New-Item -ItemType Directory -Force -Path $Pkg | Out-Null
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $hex = {
        param([int]$n)
        $b = New-Object byte[] $n
        $rng.GetBytes($b)
        ($b | ForEach-Object { $_.ToString('x2') }) -join ''
    }
    $root = & $hex 16
    $token = & $hex 32
    $jwt = & $hex 32
    $adminInit = & $hex 12
    $redis = & $hex 16
    $grafana = & $hex 12
    $text = @"
PUBLIC_BASE_URL=http://localhost
MYSQL_ROOT_PASSWORD=$root
MYSQL_APP_PASSWORD=123456
INTERNAL_API_TOKEN=$token
LEOMALL_JWT_SECRET=$jwt
LEOMALL_ADMIN_INIT_PASSWORD=$adminInit
LEOMALL_REDIS_PASSWORD=$redis
GRAFANA_ADMIN_PASSWORD=$grafana
LEOMALL_PAY_MOCK=true
LOCAL_FALLBACK=1
"@
    [IO.File]::WriteAllText($envFile, $text, [Text.UTF8Encoding]::new($false))
    Write-Host "已生成 $envFile（随机令牌 / JWT 密钥；改 LLM 或换口令请直接编辑它）" -ForegroundColor Yellow
}

function Test-Url([string]$url, [string]$label) {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 10
        Write-Host ("  {0,-14} {1}" -f $label, $r.StatusCode) -ForegroundColor Green
    } catch {
        Write-Host ("  {0,-14} 失败：{1}" -f $label, $_.Exception.Message) -ForegroundColor Red
    }
}

function Show-Status {
    Set-Location $Pkg
    docker compose ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'
    Write-Host "`n探活：" -ForegroundColor Cyan
    Test-Url 'http://localhost/' 'H5'
    Test-Url 'http://localhost/admin/' 'Admin'
    try {
        $api = Invoke-RestMethod -Uri 'http://localhost/leomall/wx/index/index' -TimeoutSec 10
        Write-Host ("  {0,-14} errno={1}" -f 'API', $api.errno) -ForegroundColor Green
    } catch {
        Write-Host ("  {0,-14} 失败：{1}" -f 'API', $_.Exception.Message) -ForegroundColor Red
    }
    $agent = docker ps --format '{{.Names}}' | Where-Object { $_ -eq 'leomall-agent' }
    if ($agent) {
        # 容器重建瞬间会连不上，重试几次；5.1 下 native stderr 会抛 NativeCommandError，用 2>&1 吞掉
        $probe = "import os,urllib.request,json;r=urllib.request.Request('http://127.0.0.1:8000/health/detail',headers={'X-Internal-Token':os.environ['INTERNAL_API_TOKEN']});d=json.load(urllib.request.urlopen(r,timeout=3));print('model=%s catalog=%s local_fallback=%s'%(d.get('model'),d.get('catalog_count'),d.get('local_fallback')))"
        $line = $null
        for ($i = 0; $i -lt 5 -and -not $line; $i++) {
            $out = (docker exec leomall-agent python -c $probe 2>&1 | Out-String)
            $hit = ($out -split "\r?\n" | Where-Object { $_ -match 'model=' } | Select-Object -First 1)
            if ($hit) { $line = $hit.Trim() }
            elseif ($i -lt 4) { Start-Sleep -Seconds 2 }
        }
        if ($line) {
            Write-Host ("  {0,-14} {1}" -f 'Agent', $line) -ForegroundColor Green
        } else {
            Write-Host ("  {0,-14} 未就绪（容器可能正在启动，稍后重试 status）" -f 'Agent') -ForegroundColor Yellow
        }
    }
}

function Invoke-Up([bool]$withBuild) {
    Assert-Docker
    Assert-Package
    Initialize-Env
    $nginxUp = docker ps --filter 'name=leomall-nginx' --format '{{.Names}}' | Where-Object { $_ -eq 'leomall-nginx' }
    if (-not $nginxUp) {
        $p80 = Get-NetTCPConnection -LocalPort 80 -State Listen -ErrorAction SilentlyContinue
        if ($p80) {
            $owners = ($p80.OwningProcess | Sort-Object -Unique) -join ', '
            throw "80 端口被 PID $owners 占用：nginx 起不来。先停掉占用者，或改 compose 里 nginx 的映射端口。"
        }
    }
    Set-Location $Pkg
    $composeArgs = @('compose', 'up', '-d')
    if ($withBuild) { $composeArgs += '--build' }
    & docker @composeArgs
    if ($LASTEXITCODE -ne 0) { throw 'docker compose up 失败，用 dev.ps1 logs 看具体服务日志' }
    Show-Status
    Write-Host "`nH5 http://localhost/    Admin http://localhost/admin/（H5 演示账号 user123/user123；后台账号 admin，口令见 package\.env 的 LEOMALL_ADMIN_INIT_PASSWORD；内测演示不收款）" -ForegroundColor Cyan
}

switch ($Action) {
    'up' {
        Invoke-Up ([bool]$Build)
    }
    'rebuild' {
        $pkgArgs = @('-File', (Join-Path $PSScriptRoot 'package.ps1'), '-KeepLocalEnv')
        if (-not $Full) { $pkgArgs += '-SkipBackend' }
        # 优先 PowerShell 7；没装 pwsh 时回退到当前宿主（Windows PowerShell 5.1 同样可用）
        $psExe = (Get-Command pwsh -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        if (-not $psExe) { $psExe = (Get-Process -Id $PID).Path }
        & $psExe @pkgArgs
        if ($LASTEXITCODE -ne 0) { throw 'package.ps1 构建失败，先修上面的报错' }
        Invoke-Up $true
    }
    'down' {
        Assert-Package
        Set-Location $Pkg
        if ($Purge) {
            $answer = Read-Host '将删除命名卷（agent-data / redis-data / kafka-data）；db\data 目录仍保留。输入 yes 继续'
            if ($answer -ne 'yes') { Write-Host '已取消'; break }
            docker compose down -v
        } else {
            docker compose down
        }
        Write-Host '已停止；数据目录保留，再次 up 即可恢复。' -ForegroundColor Cyan
    }
    'restart' {
        Assert-Package
        Set-Location $Pkg
        docker compose restart
        Show-Status
    }
    'status' {
        Assert-Package
        Show-Status
    }
    'logs' {
        Assert-Package
        Set-Location $Pkg
        $logsArgs = @('compose', 'logs', '-f', '--tail', '100')
        if ($Service) { $logsArgs += $Service }
        & docker @logsArgs
    }
}
