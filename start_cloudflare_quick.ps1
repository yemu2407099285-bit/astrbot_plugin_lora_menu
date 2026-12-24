<#
.SYNOPSIS
  圣翼生图台 · Cloudflare Tunnel 外网穿透一键启动（免域名临时版 Quick Tunnel / 固定域名版通用）

.DESCRIPTION
  1) 没有域名时（默认）：使用 Cloudflare Quick Tunnel，无需注册账号、无需域名，
     生成临时 https://xxxx.trycloudflare.com 地址，手机 5G 不用开 VPN 直接访问！
     注意：每次重启本脚本，临时地址都会变。
  2) 有域名后：加 -Domain "你的域名" -TunnelName "seraph"，即可切到永久固定地址！

  前提：本机 server.mjs 需带 -AllowHosts "*.trycloudflare.com" -TrustedProxies "127.0.0.1" 启动
  （或本脚本加 -RestartServer 自动帮你以远程模式重拉 5179）。
#>
param(
  [string]$LocalUrl = 'http://127.0.0.1:5179',
  [string]$LanIp = '',
  [string]$Domain = '',
  [string]$TunnelName = 'seraph',
  [switch]$RestartServer
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

# 查找 cloudflared
$cf = $null
$cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
if ($cmd) { $cf = $cmd.Source }
if (-not $cf) {
  $cands = @(
    (Join-Path $root '_core\bin\cloudflared.exe'),
    'C:\Program Files (x86)\cloudflared\cloudflared.exe',
    'C:\Program Files\cloudflared\cloudflared.exe',
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe"
  )
  foreach ($c in $cands) { if (Test-Path -LiteralPath $c) { $cf = $c; break } }
}
if (-not $cf) {
  Write-Host '[×] 还没安装 cloudflared。请在 PowerShell 运行：' -ForegroundColor Yellow
  Write-Host '    winget install --id Cloudflare.cloudflared -e' -ForegroundColor Cyan
  Write-Host '  安装完成后重新运行本脚本即可。'
  exit 2
}

$hostParts = @(); if ($LanIp) { $hostParts += $LanIp }; $hostParts += (if ($Domain) { $Domain } else { "*.trycloudflare.com" }); $allowHosts = $hostParts -join ","

if ($RestartServer) {
  Write-Host "正在重启 5179 服务（AllowHosts=$allowHosts, TrustedProxies=127.0.0.1）..." -ForegroundColor Cyan
  $old = Get-NetTCPConnection -LocalPort 5179 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($old -and $old.OwningProcess -gt 0) {
    Stop-Process -Id $old.OwningProcess -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 900
  }
  $startScript = Join-Path $root 'start_remote_server.ps1'
  $srvArgs = @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass',
    '-File', $startScript,
    '-BindHost', '0.0.0.0',
    '-ForceAuth',
    '-AllowHosts', $allowHosts,
    '-TrustedProxies', '127.0.0.1'
  )
  Start-Process powershell.exe -ArgumentList $srvArgs -WindowStyle Minimized | Out-Null
  Start-Sleep -Seconds 2
}

Write-Host ''
if ($Domain) {
  Write-Host "=== 启动固定域名隧道：$Domain -> $LocalUrl ===" -ForegroundColor Green
  Write-Host "手机 App / 浏览器填：https://$Domain" -ForegroundColor Cyan
  & $cf tunnel run --url $LocalUrl $TunnelName
} else {
  Write-Host "=== 启动 Cloudflare 临时外网隧道（免域名）-> $LocalUrl ===" -ForegroundColor Green
  Write-Host '稍等几秒，下面会出现 https://xxxx.trycloudflare.com 地址；' -ForegroundColor Yellow
  Write-Host '把它填进手机 App「服务器地址」（保持本窗口开着就能在外面 5G 用）！' -ForegroundColor Yellow
  Write-Host '注意：每次关掉重开，这个临时地址都会变。买好域名后加 -Domain 即可永久固定。' -ForegroundColor DarkGray
  Write-Host ''
  & $cf tunnel --url $LocalUrl --no-autoupdate
}
