#!/usr/bin/env bash
set -euo pipefail

N=/opt/rednf_runtime/neople
LOGD=/opt/rednf_runtime/logs
VM_IP="${REDNF_VM_IP:-$VM_IP}"
SHMFIX="$N/game/libtss_shmfix.so"
mkdir -p "$LOGD"

svc() {
    local name="$1" dir="$2"; shift 2
    ( cd "$dir" && rm -f pid/*.pid && setsid "$@" >>"$LOGD/$name.out" 2>&1 < /dev/null & )
    echo "[ctl] started $name"
}

wait_tcp() {
    local host="$1" port="$2" max="${3:-30}"
    for _ in $(seq 1 "$max"); do
        if nc -z "$host" "$port" 2>/dev/null; then
            echo "[ctl] $host:$port ready"
            return 0
        fi
        sleep 1
    done
    echo "[ctl] WARN: timeout waiting for $host:$port"
    return 1
}

term_wait() {
    local pat="$1" t="${2:-60}"
    pkill -TERM -f "$pat" 2>/dev/null || return 0
    for _ in $(seq 1 "$t"); do
        pgrep -f "$pat" >/dev/null 2>&1 || return 0
        sleep 1
    done
    echo "[ctl] $pat did not exit in ${t}s, sending KILL"
    pkill -KILL -f "$pat" 2>/dev/null || true
}

start_secagent() {
    ( cd "$N/secsvr/zergsvr" && rm -f secagent.pid && setsid env LD_PRELOAD="$SHMFIX" ./secagent >>"$LOGD/secagent.out" 2>&1 < /dev/null & )
    echo "[ctl] started secagent"
}


stop_game_graceful() {
    local wait_s="${1:-20}"
    if pgrep -x df_game_r >/dev/null 2>&1; then
        echo "[ctl] Sending SIGUSR2 to df_game_r (graceful save + 7-thread join)..."
        pkill -USR2 -x df_game_r || true
        for ((i=0; i<wait_s; i++)); do
            pgrep -x df_game_r >/dev/null 2>&1 || { echo "[ctl] df_game_r exited cleanly via SIGUSR2 (${i}s)."; return 0; }
            sleep 1
        done
        echo "[ctl] SIGUSR2 wait elapsed; falling back to term_wait..."
        term_wait 'df_game_r' 15
    fi
}

case "${1:-status}" in
start)
    rm -f "$LOGD"/*.out
    rm -f "$N"/secsvr/zergsvr/*.MMAP "$N"/secsvr/gunnersvr/*.MMAP /dev/shm/ZERG_* /dev/shm/TSS_* /dev/shm/sec_tss_sdk_bus_*
    # 1. Core infrastructure daemons (exact dependency order)
    svc stun       "$N/stun"       ./df_stun_r start
    svc monitor    "$N/monitor"    ./df_monitor_r mnt_siroco start
    svc manager    "$N/manager"    ./df_manager_r manager start
    svc relay      "$N/relay"      ./df_relay_r relay_200 start
    svc bridge     "$N/bridge"     ./df_bridge_r bridge start
    wait_tcp 127.0.0.1 7000 30
    svc channel    "$N/channel"    ./df_channel_r channel start
    wait_tcp $VM_IP 7001 30 || wait_tcp 127.0.0.1 7001 10 || true

    svc dbmw_mnt   "$N/dbmw_mnt"   ./df_dbmw_r dbmw_mnt_siroco start
    svc dbmw_stat  "$N/dbmw_stat"  ./df_dbmw_r dbmw_stat_siroco start
    svc dbmw_guild "$N/dbmw_guild" ./df_dbmw_r dbmw_gld_siroco start
    sleep 2

    svc guild      "$N/guild"      ./df_guild_r gld_siroco start
    svc statics    "$N/statics"    ./df_statics_r stat_siroco start
    svc coserver   "$N/coserver"   ./df_coserver_r coserver start
    svc community  "$N/community"  ./df_community_r community start
    sleep 2

    # 2. secsvr (gunnersvr -> zergsvr -> secagent) with LD_PRELOAD=libtss_shmfix.so
    ( cd "$N/secsvr/gunnersvr" && setsid env LD_PRELOAD="$SHMFIX" ./gunnersvr -t30 -i1 >>"$LOGD/gunnersvr.out" 2>&1 < /dev/null & )
    echo "[ctl] started gunnersvr"
    ( cd "$N/secsvr/zergsvr" && setsid env LD_PRELOAD="$SHMFIX" ./zergsvr -t30 -i1 >>"$LOGD/zergsvr.out" 2>&1 < /dev/null & )
    echo "[ctl] started zergsvr"
    wait_tcp 127.0.0.1 9000 15 || true
    start_secagent
    sleep 2

    # 3. Game channel siroco15
    ( cd "$N/game" && rm -f pid/siroco15.pid && \
      setsid env LD_PRELOAD="$SHMFIX" LD_LIBRARY_PATH="$N/game" \
      ./df_game_r siroco15 start >>"$LOGD/game_siroco15.out" 2>&1 < /dev/null & )
    echo "[ctl] started df_game_r siroco15 (loading 233MB Script.pvf, please wait ~30-60s)..."

    # Wait for TCP 10015 (up to 120s for 3093-package Script.pvf + taiwan_prod sync)
    wait_tcp $VM_IP 10015 120 || wait_tcp 127.0.0.1 10015 10 || true

    # Ensure secagent survived game shm creation (re-launch once if needed, per rednf dnfctl.sh)
    sleep 2
    if ! pgrep -x secagent >/dev/null 2>&1; then
        echo "[ctl] secagent exited during shm init; restarting secagent..."
        start_secagent
        sleep 2
    fi
    ;;

stop)
    echo "[ctl] Stopping df_game_r gracefully (SIGUSR2 first for clean save + thread join)..."
    stop_game_graceful 25
    for p in df_community_r df_coserver_r df_statics_r df_guild_r df_point_r df_auction_r \
             df_dbmw_r df_channel_r df_bridge_r df_relay_r df_manager_r df_monitor_r df_stun_r \
             secagent zergsvr gunnersvr; do
        term_wait "$p" 20
    done
    echo "[ctl] All daemons stopped."
    ;;

restart-game)
    stop_game_graceful 25
    ( cd "$N/game" && rm -f pid/siroco15.pid && \
      setsid env LD_PRELOAD="$SHMFIX" LD_LIBRARY_PATH="$N/game" \
      ./df_game_r siroco15 start >>"$LOGD/game_siroco15.out" 2>&1 < /dev/null & )
    wait_tcp $VM_IP 10015 120 || true
    pgrep -x secagent >/dev/null 2>&1 || start_secagent
    ;;

status)
    echo "=== PROCESSES ==="
    ps -eo pid,etime,rss,args | grep -E 'df_|gunnersvr|zergsvr|secagent' | grep -v grep || true
    echo "=== LISTENING PORTS ==="
    ss -tulnp | grep -E ':(7000|7001|7200|8200|9000|10015|20015|20203|20303|20403|2311|2312|2313|30015|30303|30403|30503|30703|31100|40403)\b' || true
    echo "=== /dev/shm ==="
    ls -lh /dev/shm/ 2>/dev/null || true
    ;;
esac
