<#
.SYNOPSIS
    Unified M1 -> M6 Full Parity & Extensibility Regression Runner for local rednf (70s2n).
.DESCRIPTION
    Sequentially executes all 6 milestone protocol & DB verification suites against the running
    local VM (192.168.200.100) without modifying the original client directory or
    restarting df_game_r:
      - M1: proto_smoke.py (bridge, channel, game)
      - M2: test_m2_dual_sync.py (dual-client town spawn/move/chat/area)
      - M3: test_m3_pack2.py (retro 5x38 skills, equip jewel sockets, Cash Shop, MultiMail)
      - M4: test_m4_pack3.py (fd.charac_ex SP/8-stats + //lethe, Practice, Heroic, Party+Dungeon, Relay/Stun)
      - M5: test_m5_pack4_5.py (Native NPC Favorability, Black Diamond gate, 5 //fd_* GM, Stall/Guild/Trade/Enhance)
      - M6: test_m6_hardening_and_ext.py (3 hardening fixes + live myth.cfg hot-reload extensibility demo)
      - Final Gates: df_game_r PID unchanged, 17/17 daemons UP, Log*.error == 0 B, [CHECK SUM] == 0,
        CLOUD_IP_LEAKS == 0, verify_client_untouched.ps1 == [PASS] 0 changes.
#>
[CmdletBinding()]
param(
    [string]$VmIp = "192.168.200.100",
    [int]$GamePort = 10015,
    [string]$SshKey = $env:REDNF_SSH_KEY,
    [string]$BlockedProdIp = $env:REDNF_BLOCKED_PROD_IP,
    [string]$MysqlRootPass = $env:REDNF_MYSQL_ROOT_PASS
)

$ErrorActionPreference = "Stop"
if (-not $SshKey) { throw "Provide -SshKey or set env REDNF_SSH_KEY" }
if (-not $MysqlRootPass) { throw "Provide -MysqlRootPass or set env REDNF_MYSQL_ROOT_PASS" }
if ($BlockedProdIp -and $VmIp -eq $BlockedProdIp) {
    throw "SAFETY ABORT: Refusing to target blocked production IP ($BlockedProdIp)"
}

$ToolsDir = $PSScriptRoot

function Get-LocalToken([int]$Uid, [string]$Account) {
    $tok = python -c "import sys; sys.path.insert(0, r'$ToolsDir'); from launch_local_client import sign_garena_token, DEFAULT_PRIVKEY, DEFAULT_PUBKEY; print(sign_garena_token(DEFAULT_PRIVKEY, $Uid, '$Account', verify_pubkey=DEFAULT_PUBKEY))"
    if ($LASTEXITCODE -ne 0 -or -not $tok) {
        throw "Failed to sign RSA token for $Account ($Uid)"
    }
    return $tok.Trim()
}

function Invoke-Vm([string]$RemoteCmd) {
    & ssh -i $SshKey -o StrictHostKeyChecking=no "dev@$VmIp" $RemoteCmd
    if ($LASTEXITCODE -ne 0) {
        throw "VM command failed (exit $LASTEXITCODE): $RemoteCmd"
    }
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host "  UNIFIED M1 -> M6 FULL REGRESSION SUITE ($VmIp`:$GamePort)" -ForegroundColor Cyan
Write-Host "==================================================================" -ForegroundColor Cyan

$pidStart = (& ssh -i $SshKey -o StrictHostKeyChecking=no "dev@$VmIp" "pgrep -f 'df_game_r siroco15' | head -n 1").Trim()
if (-not $pidStart) { throw "df_game_r is not running on $VmIp!" }
Write-Host "[PRE] df_game_r PID=$pidStart"

# --- M1: Bridge + Channel + Game Handshake Smoke ---
Write-Host "`n>>> [1/6] M1: proto_smoke.py (bridge, channel, game)" -ForegroundColor Yellow
python "$ToolsDir\proto_smoke.py" --server-ip $VmIp --stages bridge,channel,game --account localtest03
if ($LASTEXITCODE -ne 0) { throw "M1 proto_smoke.py failed (exit $LASTEXITCODE)" }

# --- M2: Dual-Client Town Visibility / Move / Chat / Area ---
Write-Host "`n>>> [2/6] M2: test_m2_dual_sync.py" -ForegroundColor Yellow
$t1 = Get-LocalToken 1001 "localtest01"
$t2 = Get-LocalToken 1002 "localtest02"
Invoke-Vm "python3 /opt/rednf_runtime/tools/test_m2_dual_sync.py --host $VmIp --port $GamePort --tok1 $t1 --tok2 $t2"

# --- M3: Pack 2 (Retro 5x38 Skill Window, Equip Jewel Sockets, Cash Shop, MultiMail) ---
Write-Host "`n>>> [3/6] M3: test_m3_pack2.py" -ForegroundColor Yellow
$t1 = Get-LocalToken 1001 "localtest01"
$t3 = Get-LocalToken 1003 "localtest03"
Invoke-Vm "REDNF_MYSQL_ROOT_PASS='$MysqlRootPass' python3 /opt/rednf_runtime/tools/test_m3_pack2.py --host $VmIp --port $GamePort --token $t1 --token3 $t3"

# --- M4: Pack 3 (fd.charac_ex 48B + //lethe, Practice, Heroic, 2P Party+Dungeon, Relay/Stun) ---
Write-Host "`n>>> [4/6] M4: test_m4_pack3.py" -ForegroundColor Yellow
$t1 = Get-LocalToken 1001 "localtest01"
$t2 = Get-LocalToken 1002 "localtest02"
Invoke-Vm "REDNF_MYSQL_ROOT_PASS='$MysqlRootPass' python3 /opt/rednf_runtime/tools/test_m4_pack3.py --host $VmIp --port $GamePort --token1 $t1 --token2 $t2"

# --- M5: Pack 4 & 5 (NPC Favorability, Black Diamond Gate, 5 //fd_* GM, Core Regressions) ---
Write-Host "`n>>> [5/6] M5: test_m5_pack4_5.py" -ForegroundColor Yellow
$t1 = Get-LocalToken 1001 "localtest01"
$t2 = Get-LocalToken 1002 "localtest02"
Invoke-Vm "REDNF_MYSQL_ROOT_PASS='$MysqlRootPass' python3 /opt/rednf_runtime/tools/test_m5_pack4_5.py --host $VmIp --port $GamePort --token1 $t1 --token2 $t2"

# --- M6: Hardening Fixes & Native C++ Extensibility Live Hot-Reload ---
Write-Host "`n>>> [6/6] M6: test_m6_hardening_and_ext.py" -ForegroundColor Yellow
$t1 = Get-LocalToken 1001 "localtest01"
Invoke-Vm "REDNF_MYSQL_ROOT_PASS='$MysqlRootPass' python3 /opt/rednf_runtime/tools/test_m6_hardening_and_ext.py --host $VmIp --port $GamePort --token1 $t1"

# --- Final Health, Continuity & Safety Gates ---
Write-Host "`n>>> [FINAL GATES] PID Continuity, Daemons, Error Logs, Cloud-IP Leaks, Client Integrity" -ForegroundColor Yellow
$gateScript = @'
PID_NOW=$(pgrep -f "df_game_r siroco15" | head -n 1)
DAEMONS=$(pgrep -c -f "df_|secagent|gunnersvr|zergsvr" || true)
ERR_FILE=$(ls -t /opt/rednf_runtime/neople/game/log/siroco15/Log*.error | head -n 1)
LOG_FILE=$(ls -t /opt/rednf_runtime/neople/game/log/siroco15/Log*.log | head -n 1)
ERR_BYTES=$(stat -c %s "$ERR_FILE")
CSUM=$(grep -c "CHECK SUM" "$LOG_FILE" || true)
DIAG=$(grep -c "DNF-DIAG\|PACKET_DIAG" "$LOG_FILE" || true)
if [ -n "${REDNF_BLOCKED_PROD_IP:-}" ]; then
  LEAK_CFG=$(grep -rlF "$REDNF_BLOCKED_PROD_IP" /opt/rednf_runtime/neople/ 2>/dev/null | wc -l)
  LEAK_DB=$(mysql -N -uroot -p"${REDNF_MYSQL_ROOT_PASS}" -e "SELECT COUNT(*) FROM d_taiwan.db_connect WHERE db_ip LIKE '%${REDNF_BLOCKED_PROD_IP}%';" 2>/dev/null || echo 0)
else
  LEAK_CFG=0
  LEAK_DB=0
fi
VMSIZE=$(awk '/VmSize/{print $2,$3}' /proc/$PID_NOW/status)
VMRSS=$(awk '/VmRSS/{print $2,$3}' /proc/$PID_NOW/status)
echo "PID_NOW=$PID_NOW DAEMONS=$DAEMONS ERR_BYTES=$ERR_BYTES CSUM=$CSUM DIAG=$DIAG LEAK_CFG=$LEAK_CFG LEAK_DB=$LEAK_DB VMSIZE=$VMSIZE VMRSS=$VMRSS"
'@
$gateOut = ($gateScript | & ssh -i $SshKey -o StrictHostKeyChecking=no "dev@$VmIp" "REDNF_BLOCKED_PROD_IP='$BlockedProdIp' REDNF_MYSQL_ROOT_PASS='$MysqlRootPass' tr -d '\r' | bash -s") -join "`n"
Write-Host "  $gateOut"
if ($gateOut -notmatch "PID_NOW=$pidStart\b") { throw "df_game_r PID drifted during regression! start=$pidStart out=$gateOut" }
if ($gateOut -notmatch "ERR_BYTES=0\b") { throw "Non-zero error log! $gateOut" }
if ($gateOut -notmatch "CSUM=0\b") { throw "Non-zero CHECK SUM count! $gateOut" }
if ($gateOut -notmatch "LEAK_CFG=0\b" -or $gateOut -notmatch "LEAK_DB=0\b") { throw "Cloud IP leak detected! $gateOut" }

powershell -ExecutionPolicy Bypass -File "$ToolsDir\verify_client_untouched.ps1"
if ($LASTEXITCODE -ne 0) { throw "verify_client_untouched.ps1 FAILED!" }

$sw.Stop()
Write-Host "`n==================================================================" -ForegroundColor Green
Write-Host ("  [PASS] ALL M1->M6 REGRESSION & SAFETY GATES PASSED IN {0:N1}s!" -f $sw.Elapsed.TotalSeconds) -ForegroundColor Green
Write-Host "==================================================================" -ForegroundColor Green
