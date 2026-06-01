# requires -RunAsAdministrator
<#
.SYNOPSIS
    配置笔记本A（S7服务器端）的网线直连网络参数
.DESCRIPTION
    - 自动查找以太网适配器
    - 设置静态IP: 192.168.10.1/24
    - 关闭该网卡的防火墙（仅专用/域配置文件）
    - 放行 S7(102) 和 HTTP(8080) 端口
    - 显示笔记本B的配置参数
.NOTES
    必须以管理员身份运行 PowerShell 才能执行本脚本
    右键 PowerShell -> 以管理员身份运行 -> 输入: .\setup_direct_link.ps1
#>

$ErrorActionPreference = "Stop"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " S7-1500 网线直连网络配置工具" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# --- 1. 查找以太网适配器 ---
Write-Host "[1/4] 正在查找以太网适配器..." -ForegroundColor Yellow
$adapters = Get-NetAdapter -Physical | Where-Object { $_.InterfaceDescription -notmatch "Wi-Fi|Wireless|蓝牙|Bluetooth|Loopback" -and $_.Status -eq "Up" }

if (-not $adapters) {
    $adapters = Get-NetAdapter -Physical | Where-Object { $_.InterfaceDescription -notmatch "Wi-Fi|Wireless|蓝牙|Bluetooth|Loopback" }
}

if (-not $adapters) {
    Write-Host "错误: 未找到以太网适配器，请检查网线是否已插入" -ForegroundColor Red
    exit 1
}

# 如果有多个，让用户选择
if ($adapters.Count -gt 1) {
    Write-Host "找到多个有线网卡，请选择要配置的一个:" -ForegroundColor Yellow
    for ($i = 0; $i -lt $adapters.Count; $i++) {
        Write-Host "  [$i] $($adapters[$i].Name) - $($adapters[$i].InterfaceDescription)" -ForegroundColor White
    }
    $selection = Read-Host "请输入编号"
    $adapter = $adapters[[int]$selection]
} else {
    $adapter = $adapters
}

Write-Host "选中网卡: $($adapter.Name)" -ForegroundColor Green
Write-Host ""

# --- 2. 设置静态IP ---
Write-Host "[2/4] 正在配置静态IP (192.168.10.1/24)..." -ForegroundColor Yellow

# 先移除现有IP配置
$existingIPs = Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue
if ($existingIPs) {
    foreach ($ip in $existingIPs) {
        Remove-NetIPAddress -InterfaceIndex $adapter.ifIndex -IPAddress $ip.IPAddress -Confirm:$false -ErrorAction SilentlyContinue
    }
}

# 设置静态IP
New-NetIPAddress -InterfaceIndex $adapter.ifIndex -IPAddress "192.168.10.1" -PrefixLength 24 | Out-Null

# 移除现有DNS（直连不需要）
Set-DnsClientServerAddress -InterfaceIndex $adapter.ifIndex -ResetServerAddresses -ErrorAction SilentlyContinue

Write-Host "静态IP已设置: 192.168.10.1 / 255.255.255.0" -ForegroundColor Green
Write-Host ""

# --- 3. 防火墙配置 ---
Write-Host "[3/4] 正在配置防火墙规则..." -ForegroundColor Yellow

# 删除旧规则（如果存在）
Remove-NetFirewallRule -DisplayName "S7-1500-PLC-Sim" -ErrorAction SilentlyContinue
Remove-NetFirewallRule -DisplayName "S7-HTTP-Gateway" -ErrorAction SilentlyContinue

# 添加新规则
New-NetFirewallRule -DisplayName "S7-1500-PLC-Sim" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 102 -Profile Any | Out-Null
New-NetFirewallRule -DisplayName "S7-HTTP-Gateway" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8080 -Profile Any | Out-Null

Write-Host "防火墙规则已添加: TCP 102 (S7), TCP 8080 (HTTP)" -ForegroundColor Green
Write-Host ""

# --- 4. 验证 ---
Write-Host "[4/4] 验证配置..." -ForegroundColor Yellow
$verifyIP = Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 | Select-Object -First 1
Write-Host "当前IP: $($verifyIP.IPAddress)/$($verifyIP.PrefixLength)" -ForegroundColor Cyan

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " 配置完成！" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ""
Write-Host "笔记本A (本机) 配置:" -ForegroundColor White
Write-Host "  IP地址:  192.168.10.1" -ForegroundColor Cyan
Write-Host "  子网掩码: 255.255.255.0" -ForegroundColor Cyan
Write-Host "  网关:    (留空)" -ForegroundColor Cyan
Write-Host ""
Write-Host "笔记本B 需要配置:" -ForegroundColor White
Write-Host "  IP地址:  192.168.10.2" -ForegroundColor Yellow
Write-Host "  子网掩码: 255.255.255.0" -ForegroundColor Yellow
Write-Host "  网关:    (留空)" -ForegroundColor Yellow
Write-Host ""
Write-Host "LabVIEW / 上位机连接参数:" -ForegroundColor White
Write-Host "  PLC IP:     192.168.10.1" -ForegroundColor Magenta
Write-Host "  HTTP 网关:  http://192.168.10.1:8080" -ForegroundColor Magenta
Write-Host "  Rack:       0" -ForegroundColor Magenta
Write-Host "  Slot:       0" -ForegroundColor Magenta
Write-Host ""
Write-Host "下一步:" -ForegroundColor White
Write-Host "  1. 用网线连接两台电脑" -ForegroundColor Gray
Write-Host "  2. 在笔记本B 上手动设置IP为 192.168.10.2/24" -ForegroundColor Gray
Write-Host "  3. 在笔记本B 上 ping 192.168.10.1 测试连通性" -ForegroundColor Gray
Write-Host "  4. 启动 s7_monitor.py，确认显示 IP 为 192.168.10.1" -ForegroundColor Gray
Write-Host ""

Read-Host "按 Enter 键退出"
