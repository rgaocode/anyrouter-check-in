#!/bin/bash
# ============================================================================
# AnyRouter Check-In — Docker Entrypoint
# ============================================================================
# 以定时循环方式运行签到脚本。默认每 6 小时执行一轮。
# 环境变量 CHECKIN_INTERVAL 控制间隔（单位：小时）。
# 传递 once 参数执行单轮后退出（docker compose run checkin once）。
# ============================================================================

set -euo pipefail

# ── 配置 ──────────────────────────────────────────────────────────────
INTERVAL_HOURS="${CHECKIN_INTERVAL:-6}"
KEEPALIVE_MINUTES="${CHECKIN_KEEPALIVE_MINUTES:-0}"
DATA_DIR="/app/checkin_data"
# 需要跨容器重启保留的状态文件（会链接到持久化卷）
PERSIST_FILES=("balance_hash.txt" "cookies_state.json" "refresh_state.json")

# ── 日志 ──────────────────────────────────────────────────────────────
log_info()  { echo "[INFO]  $(date '+%Y-%m-%d %T') $*"; }
log_warn()  { echo "[WARN]  $(date '+%Y-%m-%d %T') $*"; }
log_error() { echo "[ERROR] $(date '+%Y-%m-%d %T') $*"; }

# ── 数据目录初始化 ───────────────────────────────────────────────────
init_data_dir() {
    if [ ! -d "$DATA_DIR" ]; then
        mkdir -p "$DATA_DIR"
        log_info "Created data directory: $DATA_DIR"
    fi
    # 将需要持久化的状态文件链接到卷（balance_hash.txt / cookies_state.json）
    local file
    for file in "${PERSIST_FILES[@]}"; do
        if [ ! -L "/app/${file}" ]; then
            mv -f "/app/${file}" "${DATA_DIR}/${file}" 2>/dev/null || true
            ln -sf "${DATA_DIR}/${file}" "/app/${file}"
            log_info "Linked ${file} to volume"
        fi
    done
}

# ── 环境检查 ──────────────────────────────────────────────────────────
check_env() {
    if [ -z "${ANYROUTER_ACCOUNTS:-}" ]; then
        log_error "ANYROUTER_ACCOUNTS is not set! Check your .env file."
        return 1
    fi
    local config_len
    config_len=$(echo "$ANYROUTER_ACCOUNTS" | wc -c)
    log_info "ANYROUTER_ACCOUNTS: configured (${config_len} chars)"
}

# ── 执行一轮签到 ──────────────────────────────────────────────────────
run_checkin() {
    local rc=0
    log_info ""
    log_info "=========================================="
    log_info "Check-in round starting..."
    log_info "=========================================="

    cd /app
    python checkin.py "$@" || rc=$?

    if [ $rc -ne 0 ]; then
        log_warn "Check-in completed with exit code $rc"
    else
        log_info "Check-in completed successfully"
    fi
    return $rc
}

# ── 主循环 ────────────────────────────────────────────────────────────
main_loop() {
    log_info "Docker container started"
    log_info "Data directory: $DATA_DIR"
    log_info "Check-in interval: ${INTERVAL_HOURS}h (set CHECKIN_INTERVAL to change)"
    log_info ""

    init_data_dir

    while true; do
        run_checkin || true

        local sleep_seconds=$((INTERVAL_HOURS * 3600))
        log_info "Next round in ${INTERVAL_HOURS}h (sleeping ${sleep_seconds}s)"
        echo ""
        sleep "$sleep_seconds"
    done
}

# ── 令牌保活循环 ──────────────────────────────────────────────────────
# refresh token 会轮换 / 闲置失效，单独按短周期续期，与签到间隔解耦
keepalive_loop() {
    local sleep_seconds=$((KEEPALIVE_MINUTES * 60))
    log_info "Token keep-alive enabled: every ${KEEPALIVE_MINUTES}min (refresh-only mode)"
    while true; do
        python checkin.py refresh-only || log_warn "keep-alive round failed"
        sleep "$sleep_seconds"
    done
}

# ── 入口 ──────────────────────────────────────────────────────────────
check_env || exit $?

if [ "${1:-}" = "once" ]; then
    log_info "Single-run mode"
    run_checkin
    exit $?
fi

init_data_dir

if [ "${KEEPALIVE_MINUTES}" -gt 0 ]; then
    keepalive_loop &
fi

main_loop
