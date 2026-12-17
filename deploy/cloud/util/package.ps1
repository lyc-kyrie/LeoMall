# LeoMall 云端部署包组装脚本（在开发机 Windows / pwsh 7 上运行）
#
# 用法（仓库任意位置）：
#   pwsh -File deploy\cloud\util\package.ps1                  # 全量：前端 + 后端 + 组装
#   pwsh -File deploy\cloud\util\package.ps1 -ExportCatalog   # 额外从本机 MySQL 重新导出商品快照
#   pwsh -File deploy\cloud\util\package.ps1 -SkipFrontend    # 跳过前端构建（复用已有 dist）
#   pwsh -File deploy\cloud\util\package.ps1 -SkipBackend     # 跳过后端构建（复用已有 jar）
#
# 产物：deploy\cloud\package\  —— 整个目录上传到服务器 /opt/leomall 即可 compose up
# 依赖：Node 18+、JDK 17 + Maven、（可选 -ExportCatalog 时）uv + mysql 客户端 + 本机 MySQL
param(
    [switch]$SkipFrontend,
    [switch]$SkipBackend,
    [switch]$ExportCatalog,
    # 仅本地 dev.ps1 使用：保留 package\.env 与 db\data 等本地运行产物。
    # 生成给服务器上传的部署包时不要加，配合 -PurgeLocalArtifacts 清除残留。
    [switch]$KeepLocalEnv,
    # 清理 package 目录中遗留的本地 .env / db\data / 日志 / *.bak 后再产出部署包（F-07）
    [switch]$PurgeLocalArtifacts
)
$ErrorActionPreference = 'Stop'

$CloudDir = Split-Path -Parent $PSScriptRoot                 # deploy\cloud
$RepoRoot = (Resolve-Path (Join-Path $CloudDir '..\..')).Path # 仓库根
$Pkg      = Join-Path $CloudDir 'package'
Write-Host "仓库根：$RepoRoot`n输出包：$Pkg"

# ---------- 1. 前端构建（cloud 模式：同源相对 API 路径） ----------
if (-not $SkipFrontend) {
    foreach ($app in @('admin', 'h5')) {
        $dir = Join-Path $RepoRoot $app
        Write-Host "`n===== 构建 $app ====="
        Push-Location $dir
        try {
            if (-not (Test-Path -LiteralPath (Join-Path $dir 'node_modules'))) {
                & npm install
                if ($LASTEXITCODE -ne 0) { throw "$app npm install 失败" }
            }
            # 前端已从 vue-cli 迁移到 Vite（vite.config.mjs + .env.cloud）；
            # 有本地 vite 就用 vite，否则退回旧的 vue-cli（兼容未迁移的分支）
            $vite = Join-Path $dir 'node_modules\.bin\vite.cmd'
            if (Test-Path -LiteralPath $vite) {
                & $vite build --mode cloud
            } else {
                $env:NODE_OPTIONS = '--openssl-legacy-provider'   # Node 18+ 跑 webpack4 必需
                & npx --no-install vue-cli-service build --mode cloud
            }
            if ($LASTEXITCODE -ne 0) { throw "$app 前端构建失败" }
        } finally { Pop-Location }
    }
}

# ---------- 2. 后端构建 ----------
if (-not $SkipBackend) {
    Write-Host "`n===== 构建后端（需 JDK 17） ====="
    Push-Location (Join-Path $RepoRoot 'server')
    try {
        if (Test-Path Env:SERVER__PORT) { Remove-Item Env:SERVER__PORT }
        & mvn clean package -DskipTests
        if ($LASTEXITCODE -ne 0) { throw 'Maven 构建失败' }
    } finally { Pop-Location }
}

# ---------- 3. 商品快照 ----------
$AgentDir = Join-Path $RepoRoot 'agent'
if ($ExportCatalog) {
    Write-Host "`n===== 从本机 MySQL 导出商品快照 ====="
    Push-Location $AgentDir
    try {
        & uv run python scripts/export_leomall_catalog.py
        if ($LASTEXITCODE -ne 0) { throw '商品快照导出失败（确认 MySQL 已启动、LEOMALL_MYSQL_* 环境变量正确）' }
    } finally { Pop-Location }
}
$Catalog = Join-Path $AgentDir 'data\leomall_catalog.json'
if (-not (Test-Path -LiteralPath $Catalog)) {
    throw "缺少商品快照 $Catalog；先运行 agent 导出脚本或加 -ExportCatalog"
}

# ---------- 4. 组装上传包 ----------
Write-Host "`n===== 组装 package/ ====="
foreach ($sub in @('leomall', 'www', 'agent', 'agent-data', 'db\init-sql', 'db\conf.d', 'nginx')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Pkg $sub) | Out-Null
}

# 编排与配置
Copy-Item -LiteralPath (Join-Path $CloudDir 'docker-compose.yml') -Destination $Pkg
Copy-Item -LiteralPath (Join-Path $CloudDir '.env.example')     -Destination $Pkg
Copy-Item -LiteralPath (Join-Path $CloudDir 'nginx\leomall.conf')       -Destination (Join-Path $Pkg 'nginx')
Copy-Item -LiteralPath (Join-Path $CloudDir 'nginx\leomall-shared.conf') -Destination (Join-Path $Pkg 'nginx')
Copy-Item -LiteralPath (Join-Path $CloudDir 'nginx\leomall-tls.conf')    -Destination (Join-Path $Pkg 'nginx')
# 证书目录只带说明与忽略规则；真实证书/私钥只在服务器保存，绝不从开发机打包
$certsDest = Join-Path $Pkg 'nginx\certs'
if (Test-Path -LiteralPath $certsDest) { Remove-Item -LiteralPath $certsDest -Recurse -Force }
New-Item -ItemType Directory -Force -Path $certsDest | Out-Null
foreach ($f in @('README.md', '.gitignore')) {
    $srcF = Join-Path $CloudDir "nginx\certs\$f"
    if (Test-Path -LiteralPath $srcF) { Copy-Item -LiteralPath $srcF -Destination $certsDest }
}
Copy-Item -LiteralPath (Join-Path $CloudDir 'leomall\Dockerfile') -Destination (Join-Path $Pkg 'leomall')
Copy-Item -LiteralPath (Join-Path $CloudDir 'db\conf.d\my.cnf')   -Destination (Join-Path $Pkg 'db\conf.d')
# B3：应用账号口令覆盖脚本（强制 LF，Linux 容器内可执行）
$initSh = [IO.File]::ReadAllText((Join-Path $CloudDir 'db\init-app-user.sh')) -replace "`r`n", "`n"
[IO.File]::WriteAllText((Join-Path $Pkg 'db\init-sql\zz-init-app-user.sh'), $initSh, [Text.UTF8Encoding]::new($false))
# B6：观测栈配置（Prometheus 规则/Grafana/Alertmanager）与定时备份脚本
$obsDest = Join-Path $Pkg 'observability'
if (Test-Path -LiteralPath $obsDest) { Remove-Item -LiteralPath $obsDest -Recurse -Force }
Copy-Item -LiteralPath (Join-Path $CloudDir 'observability') -Destination $obsDest -Recurse
# observability\secrets：只保留 README.md 与 .gitignore，不把本地 163 授权码打进部署包
$obsSecrets = Join-Path $obsDest 'secrets'
if (Test-Path -LiteralPath $obsSecrets) {
    Get-ChildItem -LiteralPath $obsSecrets -Force |
        Where-Object { $_.Name -notin @('README.md', '.gitignore') } |
        Remove-Item -Recurse -Force
}
$backupSh = [IO.File]::ReadAllText((Join-Path $CloudDir 'backup.sh')) -replace "`r`n", "`n"
[IO.File]::WriteAllText((Join-Path $Pkg 'backup.sh'), $backupSh, [Text.UTF8Encoding]::new($false))

# 后端 jar
$Jar = Get-ChildItem -LiteralPath (Join-Path $RepoRoot 'server\leomall-all\target') -Filter 'leomall-all-*-exec.jar' |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $Jar) { throw '找不到 leomall-all-*-exec.jar，先完成后端构建' }
Copy-Item -LiteralPath $Jar.FullName -Destination (Join-Path $Pkg 'leomall\leomall.jar')

# 前端产物
foreach ($app in @('admin', 'h5')) {
    $dist = Join-Path $RepoRoot "$app\dist"
    if (-not (Test-Path -LiteralPath $dist)) { throw "缺少 $dist，先完成前端构建" }
    $dest = Join-Path $Pkg "www\$app"
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Copy-Item -LiteralPath $dist -Destination $dest -Recurse
}

# Agent 源码（Dockerfile 构建所需最小子集，不带 .venv / data / tests）
foreach ($item in @('app', 'knowledge')) {
    $dest = Join-Path $Pkg "agent\$item"
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Copy-Item -LiteralPath (Join-Path $AgentDir $item) -Destination $dest -Recurse
}
foreach ($file in @('pyproject.toml', 'uv.lock', 'README.md', 'Dockerfile', '.python-version')) {
    Copy-Item -LiteralPath (Join-Path $AgentDir $file) -Destination (Join-Path $Pkg 'agent')
}
Get-ChildItem -LiteralPath (Join-Path $Pkg 'agent') -Recurse -Directory -Filter '__pycache__' |
    Remove-Item -Recurse -Force

# 商品快照
Copy-Item -LiteralPath $Catalog -Destination (Join-Path $Pkg 'agent-data\leomall_catalog.json')

# 数据库初始化脚本（合并为一个文件；UTF-8 无 BOM，MySQL 才能正确解析首行）
$SqlParts = foreach ($name in @('leomall_schema.sql', 'leomall_table.sql', 'leomall_data.sql')) {
    [IO.File]::ReadAllText((Join-Path $RepoRoot "sql\$name"), [Text.Encoding]::UTF8)
}
[IO.File]::WriteAllText(
    (Join-Path $Pkg 'db\init-sql\leomall.sql'),
    ($SqlParts -join "`n"),
    [Text.UTF8Encoding]::new($false)
)

# 包内说明与忽略规则
[IO.File]::WriteAllText((Join-Path $Pkg '.gitignore'), "*`n!.gitignore`n", [Text.UTF8Encoding]::new($false))

# ---------- 5. F-07：部署包禁止携带本地密钥与运行数据 ----------
# 旧问题：package\ 里遗留着本地 dev 的 .env（含真实 LLM Key / 弱 DB 口令）、
# db\data（本地 MySQL 数据文件）、leomall\logs 及 *.bak*，整目录 scp/压缩即外泄。
if (-not $KeepLocalEnv) {
    $staleEnv = @(Get-ChildItem -LiteralPath $Pkg -Force -File -Filter '.env*' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne '.env.example' })
    $staleDirs = @('db\data', 'leomall\logs') | Where-Object { Test-Path -LiteralPath (Join-Path $Pkg $_) }
    # 按路径从长到短删除：先删子文件再删父目录，避免目录先被删后子项报路径不存在
    $staleBackups = @(Get-ChildItem -LiteralPath $Pkg -Recurse -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '\.bak(-|$)|\.orig$' } |
        Sort-Object { $_.FullName.Length } -Descending)
    # 证书目录与告警授权码目录：除说明文件外一律视为敏感残留
    $staleCerts = @(Get-ChildItem -LiteralPath (Join-Path $Pkg 'nginx\certs') -Force -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notin @('README.md', '.gitignore') })
    $staleSecrets = @(Get-ChildItem -LiteralPath (Join-Path $Pkg 'observability\secrets') -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notin @('README.md', '.gitignore') })
    if ($staleEnv.Count -gt 0 -or $staleDirs.Count -gt 0 -or $staleBackups.Count -gt 0 -or $staleCerts.Count -gt 0 -or $staleSecrets.Count -gt 0) {
        if ($PurgeLocalArtifacts) {
            foreach ($f in $staleEnv)   { Remove-Item -LiteralPath $f.FullName -Force }
            foreach ($d in $staleDirs)  { Remove-Item -LiteralPath (Join-Path $Pkg $d) -Recurse -Force }
            foreach ($b in $staleBackups) { Remove-Item -LiteralPath $b.FullName -Recurse -Force }
            foreach ($c in $staleCerts) { Remove-Item -LiteralPath $c.FullName -Force }
            foreach ($s in $staleSecrets) { Remove-Item -LiteralPath $s.FullName -Recurse -Force }
            Write-Host '已清理部署包内的本地 .env / db\data / 日志 / *.bak / 证书与授权码残留' -ForegroundColor Yellow
        } else {
            $names = @($staleEnv | ForEach-Object { $_.Name }) + @($staleDirs) + @($staleBackups | ForEach-Object { $_.Name }) + @($staleCerts | ForEach-Object { $_.Name }) + @($staleSecrets | ForEach-Object { $_.Name })
            throw "部署包目录残留本地开发产物：$($names -join '、')。上传前请加 -PurgeLocalArtifacts 自动清理，或加 -KeepLocalEnv 仅供本地 dev 使用"
        }
    }
    # 兜底断言：任何密钥形态文件都不允许留在待上传目录
    $leak = @(Get-ChildItem -LiteralPath $Pkg -Force -File -Filter '.env*' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne '.env.example' })
    if ($leak.Count -gt 0) { throw "部署包仍含 .env 文件：$($leak.Name -join '、')" }
}

$sizeMB = [math]::Round((Get-ChildItem -LiteralPath $Pkg -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host @"

===== 完成：$Pkg（$sizeMB MB） =====
下一步：
  1. 上传整包到服务器：
     scp -r "$Pkg" ubuntu@<服务器IP>:/opt/leomall
  2. 服务器上：cd /opt/leomall && cp .env.example .env && vim .env
  3. docker compose up -d --build
  详细步骤见 deploy/cloud/README.md
"@