#!/usr/bin/env bash
# ============================================================
# 大模型效果评测一键启动脚本
# ============================================================
# 用法：
#   bash run.sh check                          # 环境检查
#   bash run.sh bench <datasets> [options]     # 跑效果评测
#   bash run.sh list                           # 列出支持的数据集
#
# <datasets> = aime25,gpqa_diamond  或  all
#
# 配置：从上级 configs/.env 读取 API_URL / API_KEY / MODEL_NAME / PROTOCOL
# ============================================================
set -eu

KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$KIT_DIR"

ROOT_DIR="$(cd "$KIT_DIR/.." && pwd)"

# ---- 加载 .env（不覆盖已设置的环境变量）----
load_env_file() {
    local f="$1"
    local line key val
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        [[ "$line" =~ ^[[:space:]]*($|#) ]] && continue
        [[ "$line" != *=* ]] && continue
        key="${line%%=*}"
        val="${line#*=}"
        key="${key#export }"
        key="$(printf '%s' "$key" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
        val="$(printf '%s' "$val" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
        if [[ "$val" =~ ^\"(.*)\"$ ]]; then
            val="${BASH_REMATCH[1]}"
        elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
            val="${BASH_REMATCH[1]}"
        fi
        if [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && [[ -z "${!key:-}" ]]; then
            export "$key=$val"
        fi
    done < "$f"
}

load_env() {
    if [[ -f "$ROOT_DIR/configs/.env" ]]; then
        load_env_file "$ROOT_DIR/configs/.env"
    else
        echo "[warn] configs/.env 不存在，使用环境变量或默认值" >&2
    fi
}
load_env

# 统一变量名
API_URL="${API_URL:-}"
API_KEY="${API_KEY:-}"
MODEL_NAME="${MODEL_NAME:-}"
PROVIDER="${PROVIDER:-unknown}"

# ---- 检测并安装缺失依赖 ----
do_pip_install() {
    local pypi_index="${PIP_INDEX_URL:-${UV_DEFAULT_INDEX:-}}"
    if [[ -z "$pypi_index" && -f "$ROOT_DIR/perf/scripts/net_region.py" ]]; then
        pypi_index=$(python3 "$ROOT_DIR/perf/scripts/net_region.py" --pypi-only 2>/dev/null || true)
    fi
    local -a uv_idx_args=()
    local -a pip_idx_args=()
    if [[ -n "$pypi_index" ]]; then
        uv_idx_args=(--index-url "$pypi_index")
        pip_idx_args=(-i "$pypi_index")
        echo "[deps] 使用 PyPI 镜像源: $pypi_index"
    fi
    if command -v uv >/dev/null 2>&1; then
        uv pip install --python "$(command -v python3)" "${uv_idx_args[@]}" -r requirements.txt && return 0
    elif [[ -x /opt/instance-tools/bin/uv ]]; then
        /opt/instance-tools/bin/uv pip install --python "$(command -v python3)" "${uv_idx_args[@]}" -r requirements.txt && return 0
    fi
    python3 -m pip install "${pip_idx_args[@]}" -r requirements.txt -q --root-user-action=ignore || {
        python3 -m pip install "${pip_idx_args[@]}" -r requirements.txt -q --force-reinstall --root-user-action=ignore || {
            echo "[fail] 依赖安装失败，请手动执行: pip install -r requirements.txt"
            return 1
        }
    }
}

ensure_eval_deps() {
    if [[ "${THVV_EVAL_DEPS_READY:-0}" == "1" ]]; then
        return 0
    fi
    local lock_file="/tmp/ai_evaluagtion_eval_pip_install.lock"
    echo "[deps] 按 requirements.txt 固定版本安装效果评测依赖..."
    (
        # flock 仅 Linux 自带；macOS 无此命令时跳过加锁直接安装
        if command -v flock >/dev/null 2>&1; then
            flock -w 600 9 || { echo "[fail] 等待 pip 安装锁超时"; exit 1; }
        else
            echo "[deps] flock 不可用（macOS?），跳过安装锁，请勿并发执行安装"
        fi
        do_pip_install
    ) 9>"$lock_file"
    echo "[deps] 依赖安装完成"
}

cmd_check() {
    echo "[check] python3..."
    python3 --version
    echo "[check] evalscope..."
    evalscope --version || { echo "[fail] evalscope 未安装：pip install -r requirements.txt"; exit 1; }
    echo "[check] python deps..."
    python3 -c "import yaml" \
        && echo "  OK: PyYAML" \
        || { echo "[fail] 缺少依赖：pip install -r requirements.txt"; exit 1; }
    echo "[check] configs/.env..."
    [[ -f "$ROOT_DIR/configs/.env" ]] && echo "  OK" || echo "  [warn] 不存在"
    echo "[check] API_URL / API_KEY / MODEL_NAME..."
    [[ -n "$API_URL" && -n "$API_KEY" && -n "$MODEL_NAME" ]] \
        && echo "  OK" \
        || echo "  [warn] 缺少 API_URL/API_KEY/MODEL_NAME"
}

cmd_list() {
    python3 scripts/run_eval.py --list-datasets
}

cmd_bench() {
    ensure_eval_deps
    local datasets="${1:-}"
    shift || true

    [[ -z "$datasets" ]] && { echo "用法: bash run.sh bench <datasets> [options]"; echo "  datasets: aime25,gpqa_diamond 或 all"; echo "  bash run.sh list 查看全部"; exit 1; }
    [[ -z "$API_KEY" ]] && { echo "[fail] API_KEY 未设置，请编辑 configs/.env"; exit 1; }
    [[ -z "$API_URL" ]] && { echo "[fail] API_URL 未设置，请编辑 configs/.env"; exit 1; }
    [[ -z "$MODEL_NAME" ]] && { echo "[fail] MODEL_NAME 未设置，请编辑 configs/.env"; exit 1; }

    # API_URL 是完整请求路径，evalscope 需要 base_url（不含 /chat/completions）
    local base_url="$API_URL"
    base_url="${base_url%/chat/completions}"
    base_url="${base_url%/v1/messages}"

    echo "[bench] model=$MODEL_NAME provider=$PROVIDER"
    echo "        base_url=$base_url"
    echo "        datasets=$datasets"
    echo ""

    python3 scripts/run_eval.py \
        --datasets "$datasets" \
        --model_name "$MODEL_NAME" \
        --provider "$PROVIDER" \
        --base_url "$base_url" \
        --api_key "$API_KEY" \
        "$@"
}

main() {
    local sub="${1:-help}"
    shift || true
    case "$sub" in
        check) cmd_check ;;
        bench) cmd_bench "$@" ;;
        list)  cmd_list ;;
        *) sed -n '2,18p' "$0" | grep -E '^# '; exit 0 ;;
    esac
}

main "$@"
