# =====================================================================
# C4 备份恢复演练脚本（本地隔离实例，Windows + Docker Desktop + pwsh 7）
# 2026-12-21 首次演练通过：39 表逐表 COUNT(*) 零差异，见
# docs/acceptance/restore-drill-2026-12-21.md。
#
# 流程对齐 deploy/cloud/backup.sh：
#   隔离源实例导入生产初始化 SQL → --single-transaction 一致性导出
#   → gzip 完整性 + Dump completed 双校验 → 隔离目标实例恢复（计时）
#   → 表清单/逐表行数/金额抽样比对 → 销毁两个隔离实例。
#
# 用法：pwsh -File deploy\cloud\util\restore-drill.ps1 [-RepoRoot <仓库根>]
# 安全：容器无端口映射、一次性口令、演练后强制删除；不触碰任何既有容器。
# =====================================================================
param(
  [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
)
$ErrorActionPreference = 'Stop'
$pw = 'Drill' + (Get-Date -Format 'yyyyMMddHHmmss') + 'x7Qm'  # 一次性隔离口令
$src = 'leomall-drill-src'
$dst = 'leomall-drill-dst'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$work = Join-Path $env:TEMP "leomall-drill-$stamp"
New-Item -ItemType Directory -Path $work | Out-Null
$t0 = Get-Date

function Wait-MySql($name) {
  # 注意：mysqladmin ping 在鉴权失败时也返回 0（服务存活即 alive），
  # 必须用真实鉴权查询探活，否则会在 entrypoint 初始化阶段提前放行。
  for ($i = 0; $i -lt 60; $i++) {
    docker exec $name mysql -uroot -p"$pw" -N -e "SELECT 1" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { return }
    Start-Sleep -Seconds 2
  }
  throw "$name 未在 120s 内就绪"
}

docker rm -f $src $dst 2>$null | Out-Null

"== 1. 起隔离源实例并导入生产初始化 SQL =="
$initSql = Join-Path $RepoRoot 'deploy\cloud\package\db\init-sql\leomall.sql'
if (-not (Test-Path $initSql)) { throw "缺少 $initSql（先跑 package.ps1 生成部署包）" }
docker run -d --name $src -e MYSQL_ROOT_PASSWORD=$pw mysql:8.0 `
  --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci | Out-Null
Wait-MySql $src
docker cp $initSql "${src}:/tmp/init.sql"
docker exec $src sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" < /tmp/init.sql'
if ($LASTEXITCODE -ne 0) { throw '初始化 SQL 导入失败' }
"源实例就绪+导入耗时: $([math]::Round(((Get-Date) - $t0).TotalSeconds,1))s"

"== 2. backup.sh 同款一致性导出 + gzip 双校验 =="
$tDump = Get-Date
docker exec $src sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers --events --databases leomall | gzip > /tmp/backup.sql.gz'
if ($LASTEXITCODE -ne 0) { throw 'mysqldump 导出失败' }
docker exec $src sh -c 'gzip -t /tmp/backup.sql.gz'
if ($LASTEXITCODE -ne 0) { throw 'gzip 完整性校验失败' }
docker exec $src sh -c "zcat /tmp/backup.sql.gz | tail -n 5 | grep -q 'Dump completed'"
if ($LASTEXITCODE -ne 0) { throw '缺少 Dump completed 标记' }
docker cp "${src}:/tmp/backup.sql.gz" "$work\backup.sql.gz"
$gzSize = (Get-Item "$work\backup.sql.gz").Length
$dumpSec = ((Get-Date) - $tDump).TotalSeconds
"导出+校验耗时: $([math]::Round($dumpSec,1))s, 备份体积: $gzSize bytes"

"== 3. 起隔离目标实例并恢复（计时=RTO 主体） =="
docker run -d --name $dst -e MYSQL_ROOT_PASSWORD=$pw mysql:8.0 `
  --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci | Out-Null
Wait-MySql $dst
$tRestore = Get-Date
docker cp "$work\backup.sql.gz" "${dst}:/tmp/backup.sql.gz"
docker exec $dst sh -c 'gunzip -c /tmp/backup.sql.gz | mysql -uroot -p"$MYSQL_ROOT_PASSWORD"'
if ($LASTEXITCODE -ne 0) { throw '恢复失败' }
$restoreSec = ((Get-Date) - $tRestore).TotalSeconds
"恢复耗时: $([math]::Round($restoreSec,1))s"

"== 4. 精确比对：表数 + 逐表 COUNT(*) + 金额抽样 =="
$q = "SELECT table_name FROM information_schema.tables WHERE table_schema='leomall' AND table_type='BASE TABLE' ORDER BY table_name"
$tables = docker exec $src mysql -uroot -p"$pw" -N -e $q
$tablesDst = docker exec $dst mysql -uroot -p"$pw" -N -e $q
"源表数: $($tables.Count)  目标表数: $($tablesDst.Count)"
if (Compare-Object $tables $tablesDst) { throw '表清单不一致' }
$diff = 0
foreach ($t in $tables) {
  $a = docker exec $src mysql -uroot -p"$pw" -N -e "SELECT COUNT(*) FROM leomall.$t"
  $b = docker exec $dst mysql -uroot -p"$pw" -N -e "SELECT COUNT(*) FROM leomall.$t"
  if ($a -ne $b) { "DIFF $t src=$a dst=$b"; $diff++ }
}
"逐表行数比对: $($tables.Count) 表, 差异 $diff"
foreach ($sq in @(
  "SELECT COUNT(*), COALESCE(SUM(retail_price),0) FROM leomall.leomall_goods",
  "SELECT COUNT(*), COALESCE(SUM(actual_price),0) FROM leomall.leomall_order",
  "SELECT COUNT(*), COALESCE(SUM(discount),0) FROM leomall.leomall_coupon")) {
  $a = docker exec $src mysql -uroot -p"$pw" -N -e $sq
  $b = docker exec $dst mysql -uroot -p"$pw" -N -e $sq
  "抽样 [$sq] src=$a dst=$b $(if($a -eq $b){'OK'}else{'DIFF'})"
  if ($a -ne $b) { $diff++ }
}
$totalSec = ((Get-Date) - $t0).TotalSeconds
"== 5. 清理隔离实例 =="
docker rm -f $src $dst | Out-Null
Remove-Item -Recurse -Force $work
"RESULT: tables=$($tables.Count) diff=$diff dump=$([math]::Round($dumpSec,1))s restore=$([math]::Round($restoreSec,1))s total=$([math]::Round($totalSec,1))s gz=$gzSize"
if ($diff -gt 0) { exit 1 } else { exit 0 }