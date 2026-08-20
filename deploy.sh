#!/bin/bash
# ============================================================================
# AnyRouter Check-In — 部署到远程 Docker 服务器
# ============================================================================
# 前提：目标服务器 192.168.16.31 已配置 SSH 免密登录（用户 rgao）
# 部署路径：/home/rgao/docker/anyrouter-check-in
# ============================================================================
# 用法：
#   ./deploy.sh              # 完整部署（同步文件 + 构建 + 启动）
#   ./deploy.sh --files      # 仅同步文件
#   ./deploy.sh --logs       # 查看容器实时日志
#   ./deploy.sh --restart    # 仅重启容器
# ============================================================================

set -euo pipefail

# ── 配置 ──────────────────────────────────────────────────────────────
REMOTE_HOST="192.168.16.31"
REMOTE_DIR="/home/rgao/docker/anyrouter-check-in"

# ── 颜色输出 ──────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

log_info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
log_ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }

# ── 远程执行命令 ───────────────────────────────────────────
# 直接使用 ssh 主机名，登录用户由 ~/.ssh/config 决定
remote_exec() {
    log_info "Remote> $*"
    ssh "$REMOTE_HOST" "$@"
}

# ── 同步文件到远程服务器 ───────────────────────────────
sync_files() {
    log_info "Syncing project files to ${REMOTE_HOST}:${REMOTE_DIR}..."

    ssh "$REMOTE_HOST" "mkdir -p '${REMOTE_DIR}'"

    if command -v rsync >/dev/null 2>&1; then
        rsync -avz --delete \
            --exclude='.git/' \
            --exclude='.venv/' \
            --exclude='__pycache__/' \
            --exclude='*.pyc' \
            --exclude='.pytest_cache/' \
            --exclude='.mypy_cache/' \
            --exclude='.ruff_cache/' \
            --exclude='htmlcov/' \
            --exclude='.coverage' \
            --exclude='checkin_screenshots/' \
            --exclude='.idea/' \
            --exclude='.vscode/' \
            --exclude='.atomcode/' \
            --exclude='.inscode/' \
            --exclude='balance_hash.txt' \
            ./ \
            "${REMOTE_HOST}:${REMOTE_DIR}/"
    else
        log_warn "rsync not found, falling back to tar-over-ssh"
        tar \
            --exclude='.git' \
            --exclude='.venv' \
            --exclude='__pycache__' \
            --exclude='*.pyc' \
            --exclude='.pytest_cache' \
            --exclude='.mypy_cache' \
            --exclude='.ruff_cache' \
            --exclude='htmlcov' \
            --exclude='.coverage' \
            --exclude='checkin_screenshots' \
            --exclude='.idea' \
            --exclude='.vscode' \
            --exclude='.atomcode' \
            --exclude='.inscode' \
            --exclude='balance_hash.txt' \
            -czf - . | ssh "$REMOTE_HOST" "tar xzf - -C '${REMOTE_DIR}'"
    fi

    log_ok "File sync complete!"
}

# ── 在远程构建并启动容器 ─────────────────────────────
docker_compile() {
    log_info "Building & starting Docker container on remote..."
    remote_exec "cd '${REMOTE_DIR}' && docker compose up -d --build"
    log_ok "Container launched!"
}

# ── 查看远程容器日志 ─────────────────────────────────────
docker_logs() {
    log_info "Tailing logs from remote container..."
    remote_exec "cd '${REMOTE_DIR}' && docker compose logs -f"
}

# ── 重启远程容器 ───────────────────────────────────────
docker_restart() {
    log_info "Restarting container..."
    remote_exec "cd '${REMOTE_DIR}' && docker compose restart"
    log_ok "Container restarted!"
}

# ── 检查本地 .env 文件 ───────────────────────
init_env() {
    if [ ! -f ".env" ]; then
        if [ -f ".env.docker.example" ]; then
            cp ".env.docker.example" ".env"
            log_warn ".env 文件已从 .env.docker.example 创建"
            echo "请先编辑 .env 文件填写真实配置，然后重新运行 ./deploy.sh"
            exit 0
        else
            log_error "缺少 .env 文件！"
            echo "请先创建 .env 文件，参考 .env.docker.example 或 README.md"
            exit 1
        fi
    fi
}

# ── 帮助 ─────────────────────────────────────────────
help() {
    echo "AnyRouter Check-in Docker 部署脚本"
    echo ""
    echo "用法: $0 [选项]"
    echo ""
    echo "选项:"
    echo "  (无)         完整流程：同步文件 → 构建 → 启动"
    echo "  --files      仅同步文件（不构建启动）"
    echo "  --logs,-l    查看容器日志"
    echo "  --restart,-r 重启容器"
    echo "  --help,-h    显示本帮助"
    echo ""
    echo "示例:"
    echo "  $0           # 部署到 ${REMOTE_HOST}"
    echo "  $0 --files   # 代码变更后只推送文件"
    echo "  $0 --logs    # 查看日志"
}

# ── 主入口 ─────────────────────────────────────────────
main() {
    local action="${1:-full}"

    case "$action" in
        --files|files)
            init_env
            sync_files
            ;;
        --logs|logs|-l)
            docker_logs
            ;;
        --restart|restart|-r)
            docker_restart
            ;;
        --help|help|-h)
            help
            ;;
        *)
            init_env
            sync_files
            docker_compile
            ;;
    esac

    log_ok "Done!"
}

main "$@"