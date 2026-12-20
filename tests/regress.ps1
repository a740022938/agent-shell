# 本地回归：一条命令把该跑的都跑一遍。
#
#   .\tests\regress.ps1            只跑本地组（不花一分钱、不联网）
#   .\tests\regress.ps1 -Cloud     连云端脚本一起跑（会消耗线上余额，想清楚再敲）
#   .\tests\regress.ps1 -Only resume,verify    只跑某几个（按文件名匹配）
#   .\tests\regress.ps1 -Smoke     跑完再补一刀「真机冒烟」：真窗口 + 真模型 + 看退出码
#
# 为什么要有这个：跳过名单写在人脑子里，迟早漏。漏一个云端脚本，
# 一晚上就把线上余额烧掉一截（真发生过）。名单写进脚本，机器替你记。
param(
    [switch]$Cloud,
    [switch]$Smoke,
    [string[]]$Only = @()
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

# 跑前先记一份临时目录的名单：跑完只删「这一趟新冒出来的」。
# 不记的话，85 个脚本每跑一次就在 TEMP 里留几十个目录，跑几十次就是几百个，
# 谁也不会没事去清它——所以让脚本自己收。
$tmpRoot = $env:TEMP
if (-not $tmpRoot -or -not (Test-Path -LiteralPath $tmpRoot)) { $tmpRoot = $env:TMP }
$tempBefore = @()
if ($tmpRoot -and (Test-Path -LiteralPath $tmpRoot)) {
    $tempBefore = @(Get-ChildItem -LiteralPath $tmpRoot -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

# data\flows 是用户自己的流程库（进了库的资产），测试写进去就是脏了两处：
# 用户面板里多一条假流程、git status 里多一个 ??。所以也记名单，跑完只删新冒的。
$flowsDir = Join-Path $root "data\flows"
$flowsBefore = @()
if (Test-Path -LiteralPath $flowsDir) {
    $flowsBefore = @(Get-ChildItem -LiteralPath $flowsDir -File -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

# data\attachments 同理：测试截个图、存张图就落一张按哈希命名的孤儿，
# 界面上的「没人认领」多半就是这么攒出来的。记名单，跑完只删新冒的。
$attDir = Join-Path $root "data\attachments"
$attBefore = @()
if (Test-Path -LiteralPath $attDir) {
    $attBefore = @(Get-ChildItem -LiteralPath $attDir -File -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

$py = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "找不到 venv，先把环境装好：$py" -ForegroundColor Red
    exit 2
}

# 日志也得改道（这条是 2026-12-21 补的）：测试会**故意**造错误——模型返 500、
# 命令失败、收尾落盘失败——这些句子以前原样写进 data\logs\agent-YYYYMMDD.log，
# 跟真运行混在一起。真出问题时翻日志，半屏是 mock 的账。
# 这一趟的日志、任务账（jobs.json）、跑批产物全落到临时目录，跑完连目录一起删。
$logTmp = Join-Path $tmpRoot ("agent-logs-test-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $logTmp -Force | Out-Null
$env:AGENT_LOG_DIR = $logTmp

# 会连云端、会烧 token 的，默认一律不碰
$cloudScripts = @(
    "test_deepseek.py",
    "test_deepseek_plan.py",
    "test_deepseek_tools.py",
    "test_deepseek_thinking.py",
    "test_restore_live.py"
)

# -Only 允许 "resume,verify" 这种写法
$picks = @()
foreach ($o in $Only) {
    $picks += ($o -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}

$files = @(Get-ChildItem (Join-Path $root "tests") -Filter "test_*.py" | Sort-Object Name)
if (-not $Cloud) {
    $files = @($files | Where-Object { $cloudScripts -notcontains $_.Name })
}
if ($picks.Count -gt 0) {
    $files = @($files | Where-Object {
        $n = $_.Name
        @($picks | Where-Object { $n -like "*$_*" }).Count -gt 0
    })
}

Write-Host ""
Write-Host "本地回归：$($files.Count) 个脚本" -ForegroundColor Cyan
if ($Cloud) { Write-Host "  · -Cloud 已开：会连云端，会花钱" -ForegroundColor Yellow }
Write-Host ""

$bad = @()
$t0 = Get-Date
foreach ($f in $files) {
    $out = & $py -X utf8 $f.FullName 2>&1
    $code = $LASTEXITCODE
    $txt = ($out -join "`n")
    $tail = (@($out) | Where-Object { "$_".Trim() } | Select-Object -Last 1)

    $n = [regex]::Match($txt, "FAIL\s*(\d+)")
    # 只看两个硬信号：进程退出码、明确的 FAIL 计数。
    # 别拿 "Traceback" 当失败依据——有脚本专门测异常分支，正文里就会打印堆栈
    # （test_browser.py 就是），真崩了进程必然非 0 退出，跑不掉。
    $failed = ($code -ne 0) -or ($n.Success -and [int]$n.Groups[1].Value -gt 0)

    if ($failed) {
        $bad += $f.Name
        Write-Host ("  FAIL  {0}  {1}" -f $f.Name, $tail) -ForegroundColor Red
    } else {
        Write-Host ("  ok    {0}  {1}" -f $f.Name, $tail) -ForegroundColor DarkGray
    }
}

# 可选：真机冒烟。88 个脚本都是无头跑，验不出「测试全绿、进程退出却崩了」
# 这类 Qt/COM 生命周期的问题（以前真踩过 0xC0000005）。要真窗口 + 真模型，
# 所以默认不跑，-Smoke 才跑；引擎没起它自己会打印「跳过」并退 0。
$smokeName = $null
if ($Smoke) {
    Write-Host ""
    Write-Host "— 真机冒烟（真窗口 + 真模型 + 看退出码）—" -ForegroundColor Cyan
    $smokePy = Join-Path $root "scripts\try_smoke_live.py"
    $smokeOut = & $py -X utf8 $smokePy 2>&1
    $smokeCode = $LASTEXITCODE
    $smokeTail = (@($smokeOut) | Where-Object { "$_".Trim() } | Select-Object -Last 1)
    $smokeName = "scripts\try_smoke_live.py"
    if ($smokeCode -ne 0) {
        $bad += $smokeName
        Write-Host ("  FAIL  {0}  {1}" -f $smokeName, $smokeTail) -ForegroundColor Red
    } else {
        Write-Host ("  ok    {0}  {1}" -f $smokeName, $smokeTail) -ForegroundColor DarkGray
    }
}

# 收尾：把这一趟测试自己建的临时目录清掉（锁住的跳过，不报错）
$cleaned = 0
if ($tmpRoot -and (Test-Path -LiteralPath $tmpRoot)) {
    foreach ($it in @(Get-ChildItem -LiteralPath $tmpRoot -ErrorAction SilentlyContinue)) {
        if ($tempBefore -contains $it.Name) { continue }
        Remove-Item -LiteralPath $it.FullName -Recurse -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $it.FullName)) { $cleaned++ }
    }
}

# 流程库里这一趟新冒出来的 .json 也收掉（同名旧文件不动，那是用户自己的）
if (Test-Path -LiteralPath $flowsDir) {
    foreach ($f in @(Get-ChildItem -LiteralPath $flowsDir -File -ErrorAction SilentlyContinue)) {
        if ($flowsBefore -contains $f.Name) { continue }
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $f.FullName)) { $cleaned++ }
    }
}

# 附件库里这一趟新冒出来的图也收掉（跑前就在的一张不碰）
if (Test-Path -LiteralPath $attDir) {
    foreach ($f in @(Get-ChildItem -LiteralPath $attDir -File -ErrorAction SilentlyContinue)) {
        if ($attBefore -contains $f.Name) { continue }
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $f.FullName)) { $cleaned++ }
    }
}

$sec = [int]((Get-Date) - $t0).TotalSeconds
$total = $files.Count + $(if ($smokeName) { 1 } else { 0 })
$smokeNote = $(if ($smokeName) { "（含真机冒烟）" } else { "" })
Write-Host ""
if ($bad.Count -eq 0) {
    Write-Host "全绿：$total 个脚本$smokeNote，用时 ${sec}s，清掉 $cleaned 项测试残留" -ForegroundColor Green
    exit 0
}
Write-Host "有失败（$($bad.Count) 个，用时 ${sec}s，清掉 $cleaned 项测试残留）：" -ForegroundColor Red
$bad | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
exit 1
