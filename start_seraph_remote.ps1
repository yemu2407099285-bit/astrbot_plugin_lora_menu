<#
.SYNOPSIS
  圣翼生图台 · 一键独立启动「电脑 + 手机 5G 外网（https://example.com）」
  双击运行「启动手机远程生图台.bat」或直接运行本脚本。
  跑在独立窗口里：关掉 Antigravity 也能一直用，只要电脑开着、本窗口最小化即可！
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cf = Join-Path $root '_core\bin\cloudflared.exe'
$cfg = Join-Path $env:USERPROFILE '.cloudflared\config.yml'
$node = if ($env:LORA_MENU_NODE) { $env:LORA_MENU_NODE } else { 'node.exe' }
$py = if ($env:LORA_MENU_PYTHON) { $env:LORA_MENU_PYTHON } else { 'python.exe' }
$dataDir = Resolve-Path (Join-Path $root '..\..\plugin_data\astrbot_plugin_lora_menu') -ErrorAction SilentlyContinue

if (-not (Test-Path -LiteralPath $cf)) {
  Write-Host "[×] 找不到 $cf" -ForegroundColor Red; exit 1
}
if (-not (Test-Path -LiteralPath $cfg)) {
  Write-Host "[×] 找不到 $cfg" -ForegroundColor Red; exit 1
}
if (-not (Test-Path -LiteralPath $node)) {
  $cmdNode = Get-Command node.exe -ErrorAction SilentlyContinue
  if ($cmdNode) { $node = $cmdNode.Source }
}

Write-Host '=== 圣翼生图台 · 独立远程启动器 ===' -ForegroundColor Cyan
Write-Host ''

# 0) 构图工坊本地桥（127.0.0.1:5189）
$pcAlive = $false
try { $ph = Invoke-RestMethod 'http://127.0.0.1:5189/health' -TimeoutSec 2; if ($ph.ok) { $pcAlive = $true } } catch {}
if (-not $pcAlive) {
  $bridge = Join-Path $root '_core\prompt_craft_bridge.py'
  if ((Test-Path -LiteralPath $py) -and (Test-Path -LiteralPath $bridge)) {
    Write-Host '正在启动构图工坊本地桥（127.0.0.1:5189）...' -ForegroundColor Cyan
    Start-Process -FilePath $py -ArgumentList @($bridge) -WindowStyle Minimized | Out-Null
    Start-Sleep -Seconds 1
  }
} else {
  Write-Host '[OK] 构图工坊本地桥 5189 已在运行' -ForegroundColor Green
}

# 1) LoRA 轮盘（127.0.0.1:3010，挂载正式数据目录）
$roulAlive = $false
try { $rh = Invoke-RestMethod 'http://127.0.0.1:3010/api/instances' -TimeoutSec 2; if ($rh.instances -and $rh.active) { $roulAlive = $true } } catch {}
if (-not $roulAlive) {
  $roulDir = Join-Path $root '_core\roulette'
  if ((Test-Path -LiteralPath $node) -and (Test-Path -LiteralPath (Join-Path $roulDir 'server.mjs'))) {
    if ($dataDir) {
      $env:ROULETTE_DATA_DIR = Join-Path $dataDir.Path 'roulette\data'
      $env:ROULETTE_IMG_DIR  = Join-Path $dataDir.Path 'roulette\images'
    }
    Write-Host '正在启动 LoRA 轮盘（127.0.0.1:3010，正式数据目录）...' -ForegroundColor Cyan
    Start-Process -FilePath $node -ArgumentList @('server.mjs') -WorkingDirectory $roulDir -WindowStyle Minimized | Out-Null
    Start-Sleep -Seconds 1
  }
} else {
  Write-Host '[OK] LoRA 轮盘 3010 已在运行' -ForegroundColor Green
}

# 2) 主生图服务（0.0.0.0:5179，白名单 + 强制口令登录 + 构图工坊/轮盘）
$alive = $false
try {
  $h = Invoke-RestMethod 'http://127.0.0.1:5179/api/health' -TimeoutSec 2
  if ($h.ok) { $alive = $true }
} catch {}
if (-not $alive) {
  Write-Host '正在启动 5179 生图服务（example.com 白名单 + 强制口令登录）...' -ForegroundColor Cyan
  $srv = Join-Path $root 'start_remote_server.ps1'
  Start-Process powershell.exe -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $srv,
    '-BindHost', '0.0.0.0',
    '-ForceAuth',
    '-EnableStudioModules',
    '-AllowHosts', 'example.com,draw.example.com',
    '-TrustedProxies', '127.0.0.1'
  ) -WindowStyle Minimized | Out-Null
  Start-Sleep -Seconds 2
} else {
  Write-Host '[OK] 5179 主生图服务已在运行' -ForegroundColor Green
}

# 3) Cloudflare 固定隧道（只走 IPv4 更快重连 + 意外退出自动重拉）
Write-Host ''
Write-Host '=== 正在连接外网隧道：https://example.com ===' -ForegroundColor Green
Write-Host '• 关掉 Antigravity 不影响这里，保持本窗口最小化即可！' -ForegroundColor Yellow
Write-Host '• 建议在 Clash Verge 里打开「TUN 模式」，可避免国内宽带直连 Cloudflare 报 1033。' -ForegroundColor Yellow
Write-Host ''

# 若已有旧的 cloudflared 进程在跑，避免重复抢连接
$oldCf = Get-Process cloudflared -ErrorAction SilentlyContinue
if ($oldCf) {
  Write-Host "[!] 检测到已有 cloudflared 进程（PID: $($oldCf.Id -join ',')），先关闭旧进程再接管..." -ForegroundColor Yellow
  $oldCf | Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 1
}

while ($true) {
  & $cf tunnel --config $cfg --edge-ip-version 4 --no-autoupdate run seraph
  Write-Host ''
  Write-Host '[!] 隧道意外退出，5 秒后自动重连（按 Ctrl+C 可彻底停止）...' -ForegroundColor Yellow
  Start-Sleep -Seconds 5
}
