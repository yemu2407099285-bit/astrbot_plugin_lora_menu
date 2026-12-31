<#
.SYNOPSIS
  启动已有的 Cloudflare 命名隧道。先配置口令、隧道和允许访问的域名。
  -CheckOnly 仅检查依赖和配置文件位置，不启动服务或连接外网。
#>
param(
  [string]$AllowHosts = $env:LORA_MENU_ALLOW_HOSTS,
  [string]$Tunnel = $env:LORA_MENU_TUNNEL,
  [string]$Config = $env:LORA_MENU_TUNNEL_CONFIG,
  [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $Tunnel) { $Tunnel = 'seraph' }
if (-not $Config) { $Config = Join-Path $env:USERPROFILE '.cloudflared\config.yml' }

function Resolve-SeraphProgram([string]$Name, [string]$Override, [string[]]$Candidates) {
  if ($Override) {
    if (Test-Path -LiteralPath $Override -PathType Leaf) { return (Get-Item -LiteralPath $Override).FullName }
    throw "指定的 $Name 路径无效，请检查对应环境变量。"
  }
  $cmd = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  foreach ($file in $Candidates) {
    if ($file -and (Test-Path -LiteralPath $file -PathType Leaf)) { return $file }
  }
  throw "找不到 $Name，请先安装并加入 PATH，或按 REMOTE_ACCESS.md 指定路径。"
}

$node = Resolve-SeraphProgram 'node.exe' $env:LORA_MENU_NODE @("$env:USERPROFILE\.astrbot_launcher\components\nodejs\node.exe")
$py = Resolve-SeraphProgram 'python.exe' $env:LORA_MENU_PYTHON @()
$cf = Resolve-SeraphProgram 'cloudflared.exe' $env:LORA_MENU_CLOUDFLARED @(
  (Join-Path $root '_core\bin\cloudflared.exe'),
  "$env:ProgramFiles\cloudflared\cloudflared.exe",
  'C:\Program Files (x86)\cloudflared\cloudflared.exe',
  "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe"
)
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) { throw '未找到隧道配置文件，请设置 LORA_MENU_TUNNEL_CONFIG。' }
if ($Tunnel -notmatch '^[a-zA-Z0-9][a-zA-Z0-9_.-]*$') { throw '请指定有效的隧道名称或 ID。' }
if (-not $AllowHosts -and -not $CheckOnly) { $AllowHosts = Read-Host '请输入实际隧道域名（不带 https://，多个域名用逗号分隔）' }
$names = @(([string]$AllowHosts).Split(',') | ForEach-Object { $_.Trim() })
foreach ($name in $names) {
  if ($name -notmatch '^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]+$' -or $name -match '(^|\.)example\.(com|org|net)$') {
    throw '请通过 -AllowHosts 或 LORA_MENU_ALLOW_HOSTS 填写实际隧道域名，不可使用示例地址。'
  }
}
$srv = Join-Path $root 'start_remote_server.ps1'
$bridge = Join-Path $root '_core\prompt_craft_bridge.py'
$roulDir = Join-Path $root '_core\roulette'
foreach ($file in @($srv, $bridge, (Join-Path $roulDir 'server.mjs'))) {
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "插件文件缺失 $file" }
}
# 与主服务共用目录解析，确保检查和实际启动读取相同的认证配置。
$paths = & $node (Join-Path $root '_core\remote-auth.mjs') print-paths | ConvertFrom-Json
if (-not $paths.ok) { throw '无法解析插件数据目录。' }
if (-not $env:LORA_MENU_PASSWORD -and -not ($env:LORA_MENU_PASSWORD_FILE -and (Test-Path -LiteralPath $env:LORA_MENU_PASSWORD_FILE -PathType Leaf)) -and -not (Test-Path -LiteralPath $paths.authFile -PathType Leaf)) {
  throw '尚未设置口令，请先运行 .\start_remote_server.ps1 -SetupPassword。'
}
if ($CheckOnly) {
  Write-Output 'PASS 远程启动路径检查完成。未验证隧道连通性和口令内容。'
  return
}

function Get-SeraphStatus([string]$Url) {
  try { return Invoke-RestMethod -Uri $Url -TimeoutSec 2 } catch { return $null }
}
function Wait-SeraphService([string]$Url, [string]$Service) {
  for ($i = 0; $i -lt 30; $i++) {
    $state = Get-SeraphStatus $Url
    if ($state) { return $state }
    Start-Sleep -Milliseconds 500
  }
  throw "$Service 未就绪，已停止连接隧道。请检查端口和运行环境。"
}
$mainUrl = 'http://127.0.0.1:5179/api/health'
$main = Get-SeraphStatus $mainUrl
if ($main -and ($main.name -ne 'lora-menu' -or $main.authRequired -ne $true -or $main.studioModules -ne $true)) {
  throw '5179 已有服务运行，但未确认口令保护和扩展模块。请先检查端口占用，当前服务保持不变。'
}
$env:LORA_MENU_NODE = $node
$env:LORA_MENU_PYTHON = $py
$env:LORA_MENU_DATA = $paths.dataDir
$env:LORA_MENU_ALLOW_HOSTS = $names -join ','
$env:LORA_MENU_PORT = '5179'
$env:PROMPT_CRAFT_BRIDGE_PORT = '5189'
$env:LORA_ROULETTE_PORT = '3010'
$pcUrl = 'http://127.0.0.1:5189/health'
if (-not (Get-SeraphStatus $pcUrl)) {
  Start-Process -FilePath $py -ArgumentList ('"' + $bridge + '"') -WorkingDirectory $root -WindowStyle Hidden
}
if ((Wait-SeraphService $pcUrl '构图工坊').name -ne 'prompt-craft-bridge') { throw '5189 不是构图工坊服务。' }

$roulUrl = 'http://127.0.0.1:3010/api/instances'
if (-not (Get-SeraphStatus $roulUrl)) {
  $env:ROULETTE_DATA_DIR = Join-Path $paths.dataDir 'roulette\data'
  $env:ROULETTE_IMG_DIR = Join-Path $paths.dataDir 'roulette\images'
  $env:HOST = '127.0.0.1'
  $env:PORT = '3010'
  if ($env:LORA_MENU_COMFY) { $env:COMFY = $env:LORA_MENU_COMFY }
  if ($env:LORA_MENU_LORAS) { $env:ROULETTE_LORA_DIR = $env:LORA_MENU_LORAS }
  Start-Process -FilePath $node -ArgumentList 'server.mjs' -WorkingDirectory $roulDir -WindowStyle Hidden
}
if (-not (Wait-SeraphService $roulUrl 'LoRA 轮盘').instances) { throw '3010 不是轮盘服务。' }

if (-not $main) {
  $launch = '-NoProfile -File "' + $srv + '" -BindHost 127.0.0.1 -ForceAuth -EnableStudioModules -TrustedProxies 127.0.0.1'
  Start-Process -FilePath 'powershell.exe' -ArgumentList $launch -WorkingDirectory $root -WindowStyle Hidden
}
$main = Wait-SeraphService $mainUrl '生图台'
if ($main.name -ne 'lora-menu' -or $main.authRequired -ne $true -or $main.studioModules -ne $true) {
  throw '未确认服务身份、口令保护和扩展模块，已停止连接隧道。'
}
Write-Host "正在启动隧道 $Tunnel，允许域名 $env:LORA_MENU_ALLOW_HOSTS"
# 不接管或终止用户已有的其他隧道。
while ($true) {
  & $cf tunnel --config $Config --edge-ip-version 4 --no-autoupdate run $Tunnel
  Write-Host '隧道已退出，5 秒后重试。按 Ctrl+C 停止。' -ForegroundColor Yellow
  Start-Sleep -Seconds 5
}
