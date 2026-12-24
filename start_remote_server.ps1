<#
.SYNOPSIS
  绘图终端（lora menu）安全远程接入独立启动脚本 —— 不用打开 AstrBot 界面也能起 _core\server.mjs。

.DESCRIPTION
  默认（什么参数都不带）就是原来的 127.0.0.1 本机模式，和 AstrBot 桌面端行为完全一致。
  要让手机 / 另一台电脑连进来，必须同时做两件事：
    1) 把监听地址设成非回环（-BindHost 0.0.0.0 或 Tailscale IP）—— 此时 server.mjs 会强制口令登录，
       没配口令直接拒绝启动（禁止无密码裸奔）；
    2) 把手机实际使用的 Host / 域名填进 -AllowHosts（逗号分隔，防 DNS Rebinding）。
  口令规则统一为 12–256 位、无换行（remote-auth.mjs: validatePassword），-SetupPassword 会调用它。
  认证文件路径不在这里自己拼：统一由 `node remote-auth.mjs print-paths` 解析（与 server 同源）：
    LORA_MENU_AUTH_FILE → LORA_MENU_DATA 下 remote-auth.json → AstrBot 正式 plugin_data 目录 → 旧回落。
  经过 Cloudflare Tunnel 等反代时，必须显式把反代地址加进 -TrustedProxies，否则 X-Forwarded-* 一律不采信。

.EXAMPLE
  # 1) 只在本机用（默认，跟以前完全一样）
  .\start_remote_server.ps1

.EXAMPLE
  # 2) Tailscale 方式：先在这台电脑上 `tailscale ip -4` 得到 100.x.y.z
  $env:LORA_MENU_PASSWORD = '你的长口令（12–256 位）'
  .\start_remote_server.ps1 -BindHost 0.0.0.0 -AllowHosts "100.x.y.z"

.EXAMPLE
  # 3) Cloudflare Tunnel / 反向代理 HTTPS 域名：隧道把 https 转给本机 127.0.0.1:5179
  #    -ForceAuth 让本机绑定也强制口令登录；-TrustedProxies 127.0.0.1 才信 cloudflared 的 X-Forwarded-*
  .\start_remote_server.ps1 -ForceAuth -AllowHosts "seraph.example.com" -TrustedProxies "127.0.0.1"

.EXAMPLE
  # 4) 第一次用：生成 remote-auth.json（scrypt + 独立随机盐，只存 hash 不存明文；路径与服务端相同）
  .\start_remote_server.ps1 -SetupPassword
#>

param(
  [string]$BindHost = '',
  [string]$AllowHosts = '',
  [int]$Port = 0,
  [string]$TrustedProxies = '',
  [switch]$ForceAuth,
  [switch]$EnableStudioModules,
  [switch]$SetupPassword,
  [switch]$SetupPasswordFromStdin,
  [switch]$PrintPaths
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$server = Join-Path $root '_core\server.mjs'
$authModule = Join-Path $root '_core\remote-auth.mjs'

if (-not (Test-Path -LiteralPath $server)) {
  Write-Host "[×] 找不到 $server —— 请在 astrbot_plugin_lora_menu 插件根目录运行本脚本。" -ForegroundColor Red
  exit 1
}

# ---------- 找 Node（先找，-SetupPassword 要用它做 scrypt） ----------
$nodeCandidates = @()
if ($env:LORA_MENU_NODE) { $nodeCandidates += $env:LORA_MENU_NODE }
try { $nc = Get-Command node -ErrorAction SilentlyContinue; if ($nc) { $nodeCandidates += $nc.Source } } catch {}
$node = $null
foreach ($c in $nodeCandidates) { if ($c -and (Test-Path -LiteralPath $c)) { $node = $c; break } }
if (-not $node) { Write-Host '[×] 找不到 Node.js：请设置 $env:LORA_MENU_NODE 指向 node.exe。' -ForegroundColor Red; exit 1 }

# ---------- 统一路径解析：与 server.mjs 同源，禁止脚本自己拼默认路径（P0-1） ----------
$pathsRaw = & $node $authModule print-paths 2>$null
try { $paths = $pathsRaw | ConvertFrom-Json } catch { $paths = $null }
if (-not $paths -or -not $paths.ok -or -not $paths.authFile) {
  Write-Host ('[×] 无法解析认证文件路径：' + $pathsRaw); exit 1
}
$dataDir = [string]$paths.dataDir
$authFile = [string]$paths.authFile

if ($PrintPaths) { Write-Output ($pathsRaw | Out-String).Trim(); exit 0 }

# ---------- -SetupPassword：写 remote-auth.json（scrypt + 独立随机盐，只存 hash） ----------
if ($SetupPassword) {
  if ($SetupPasswordFromStdin) {
    try { [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}
    $plain = [Console]::In.ReadLine()
  } else {
    $sec = Read-Host '输入新的访问口令（12–256 位，输入不回显）' -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $plain = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
  }
  # P0-2：PS5.1 管道默认 us-ascii 会损坏中文。用 ProcessStartInfo 直接把 UTF-8 字节写进 Node stdin（无文本临时文件）。
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $node
  $psi.Arguments = '"' + $authModule + '" hash-password'
  $psi.UseShellExecute = $false
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.CreateNoWindow = $true
  $p = [System.Diagnostics.Process]::Start($psi)
  $pwBytes = [System.Text.Encoding]::UTF8.GetBytes($plain)
  $p.StandardInput.BaseStream.Write($pwBytes, 0, $pwBytes.Length)
  $p.StandardInput.BaseStream.Flush(); $p.StandardInput.Close()
  $out = $p.StandardOutput.ReadToEnd(); $err = $p.StandardError.ReadToEnd(); $p.WaitForExit()
  if ($p.ExitCode -ne 0) { Write-Host ('[×] 口令处理失败：' + $err) -ForegroundColor Red; exit 1 }
  try { $r = $out | ConvertFrom-Json } catch { $r = $null }
  if (-not $r -or -not $r.ok) { Write-Host ('[×] 口令不合规：' + $(if ($r) { $r.error } else { $out })) -ForegroundColor Red; exit 1 }
  $obj = @{ passwordScrypt = $r.passwordScrypt; sessionHours = 12; maxSessions = 32; updatedAt = (Get-Date).ToString('s') }
  $dir = Split-Path -Parent $authFile
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  [System.IO.File]::WriteAllText($authFile, ($obj | ConvertTo-Json -Depth 3), (New-Object System.Text.UTF8Encoding($false)))
  Write-Host "[√] 已写入 $authFile（scrypt + 独立随机盐，不存明文；与 server 同一路径）" -ForegroundColor Green
  exit 0
}

# ---------- 参数 → 环境变量 ----------
if (-not $BindHost) { $BindHost = if ($env:LORA_MENU_HOST) { $env:LORA_MENU_HOST } else { '127.0.0.1' } }
if (-not $AllowHosts) { $AllowHosts = $env:LORA_MENU_ALLOW_HOSTS }
if (-not $TrustedProxies) { $TrustedProxies = $env:LORA_MENU_TRUSTED_PROXIES }
$env:LORA_MENU_HOST = $BindHost
if ($AllowHosts) { $env:LORA_MENU_ALLOW_HOSTS = $AllowHosts } else { Remove-Item Env:LORA_MENU_ALLOW_HOSTS -ErrorAction SilentlyContinue }
if ($TrustedProxies) { $env:LORA_MENU_TRUSTED_PROXIES = $TrustedProxies } else { Remove-Item Env:LORA_MENU_TRUSTED_PROXIES -ErrorAction SilentlyContinue }
if ($Port -gt 0 -and $Port -le 65535) { $env:LORA_MENU_PORT = [string]$Port }
if ($ForceAuth) { $env:LORA_MENU_REQUIRE_AUTH = '1' }
if ($EnableStudioModules) { $env:LORA_MENU_ENABLE_STUDIO_MODULES = '1' } else { Remove-Item Env:LORA_MENU_ENABLE_STUDIO_MODULES -ErrorAction SilentlyContinue }

$loopback = @('127.0.0.1', 'localhost', '::1', '[::1]') -contains $BindHost.ToLower()
$hasPasswordFile = $env:LORA_MENU_PASSWORD_FILE -and (Test-Path -LiteralPath $env:LORA_MENU_PASSWORD_FILE)
$authOn = (-not $loopback) -or $ForceAuth -or [bool]$env:LORA_MENU_PASSWORD -or $hasPasswordFile -or (Test-Path -LiteralPath $authFile)

if (-not $loopback -and -not $env:LORA_MENU_PASSWORD -and -not $hasPasswordFile -and -not (Test-Path -LiteralPath $authFile)) {
  Write-Host '[×] 已拒绝启动：你设置了非本机监听地址，但还没有配置口令。' -ForegroundColor Red
  Write-Host '    请先运行：.\start_remote_server.ps1 -SetupPassword' -ForegroundColor Yellow
  Write-Host '    或设置环境变量：$env:LORA_MENU_PASSWORD = ''你的长口令''' -ForegroundColor Yellow
  exit 1
}

Write-Host ''
Write-Host '=== 圣翼生图台 · 安全远程接入启动 ===' -ForegroundColor Cyan
Write-Host "  监听地址: $BindHost"
Write-Host "  数据目录: $dataDir"
Write-Host "  认证文件: $authFile"
Write-Host "  Host 白名单: $(if ($AllowHosts) { $AllowHosts } else { '（未设置，只有本机可用）' })"
Write-Host "  可信代理: $(if ($TrustedProxies) { $TrustedProxies } else { '无（X-Forwarded-* 一律不采信）' })"
Write-Host "  口令登录: $(if ($authOn) { '已启用（scrypt 口令 + HttpOnly Cookie 会话）' } else { '未启用（127.0.0.1 本机模式）' })"

if ($loopback -and -not $ForceAuth) {
  Write-Host '  当前是本机模式：只在 127.0.0.1 上监听，和 AstrBot 桌面端原来的行为一样。' -ForegroundColor DarkGray
} else {
  Write-Host @'

  Tailscale 用法（推荐，手机装 Tailscale 并登录同一 tailnet）：
    1) 电脑上：tailscale ip -4  → 得到本机 100.x.y.z
    2) .\start_remote_server.ps1 -BindHost 0.0.0.0 -AllowHosts "100.x.y.z"
    3) 手机浏览器/APK 里填：http://100.x.y.z:5179
  Cloudflare Tunnel / HTTPS 域名用法：
    1) cloudflared tunnel login; cloudflared tunnel create seraph
    2) cloudflared tunnel route dns seraph seraph.example.com
    3) cloudflared tunnel run --url http://127.0.0.1:5179 seraph
    4) .\start_remote_server.ps1 -ForceAuth -AllowHosts "seraph.example.com" -TrustedProxies "127.0.0.1"
  ⚠ 只允许白名单 Host；不要把 8188（ComfyUI）转发到公网，本服务也从不代理它的任意路径。
'@ -ForegroundColor DarkGray
}

Write-Host "  Node: $node"
Write-Host ''
& $node $server
exit $LASTEXITCODE
