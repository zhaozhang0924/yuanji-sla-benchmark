#!/usr/bin/env bash
# ============================================================
# THVV / Yuanji SLA Benchmark — 一键启动脚本
# ============================================================
# 用法：
#   bash quickstart.sh setup [options]              # 一键初始化：安装依赖 + 下载数据集 + 预热分词器 + 采集环境信息
#   bash quickstart.sh env-info [--json]            # 采集并打印机器/网络/依赖/数据集环境信息
#   bash quickstart.sh check                        # 环境与配置检查
#   bash quickstart.sh install                      # 安装 perf + eval 全部 Python 依赖
#   bash quickstart.sh perf bench <bucket> [N] [P]  # 单档压测
#   bash quickstart.sh perf bench-all               # 全档位 × 并发梯度压测
#   bash quickstart.sh perf report [args...]        # 补生成报告
#   bash quickstart.sh eval bench <datasets>        # 效果评测
#   bash quickstart.sh eval list                    # 列出支持的数据集
#
# 配置优先级：命令行/环境变量 > configs/.env
#   PROTOCOL=openai      → OpenAI Chat Completions
#   PROTOCOL=anthropic   → Anthropic Messages / Claude 系列
# ============================================================
set -euo pipefail

KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$KIT_DIR"

# ---- 颜色 ----
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# ---- 加载 .env（不覆盖已设置的环境变量，保持 环境变量 > .env 优先级）----
load_env_non_clobber() {
    local f="${1:-configs/.env}"
    [[ -f "$f" ]] || return 0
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

# ---- 检测并安装缺失依赖 ----
ensure_requirements() {
    local req_file="$1"
    local label="$2"
    if [[ ! -f "$req_file" ]]; then
        echo -e "  ${YELLOW}$req_file 不存在，跳过 $label${NC}"
        return 0
    fi
    local missing=()
    local missing_out=""
    missing_out=$(python3 - "$req_file" <<'PY'
import importlib.util
import re
import sys
from importlib import metadata

ALIASES = {
    'evalscope': 'evalscope',
    'transformers': 'transformers',
    'modelscope': 'modelscope',
    'openai': 'openai',
    'httpx': 'httpx',
    'numpy': 'numpy',
    'ijson': 'ijson',
    'matplotlib': 'matplotlib',
    'modelscope-hub': 'modelscope.hub',
    'pydantic-settings': 'pydantic_settings',
    'python-dotenv': 'dotenv',
    'pyyaml': 'yaml',
}


def candidates(name):
    seen, out = set(), []
    for cand in (ALIASES.get(name.lower()), name, name.replace('-', '_'),
                 name.replace('-', '.'), name.lower()):
        if cand and cand not in seen:
            seen.add(cand)
            out.append(cand)
    return out


def importable(name):
    for cand in candidates(name):
        try:
            if importlib.util.find_spec(cand) is not None:
                return True
        except (ImportError, ModuleNotFoundError, ValueError, AttributeError):
            continue
    return False


def installed(name):
    try:
        metadata.distribution(name)
        return True
    except Exception:
        return False


for raw in open(sys.argv[1], encoding='utf-8'):
    line = raw.split('#', 1)[0].strip()
    if not line:
        continue
    pkg = re.sub(r'\[.*?\]', '', line)
    pkg = re.split(r'[<>=!~]', pkg, 1)[0].strip()
    if not pkg:
        continue
    if not importable(pkg) and not installed(pkg):
        print(line)
PY
)
    while IFS= read -r l; do
        [[ -n "$l" ]] && missing+=("$l")
    done <<< "$missing_out"

    if [[ ${#missing[@]} -eq 0 ]]; then
        echo -e "  ${GREEN}✓ $label 依赖已全部安装${NC}"
    else
        echo -e "  ${YELLOW}→ $label 缺少 ${#missing[@]} 个依赖，正在安装...${NC}"
        if python3 -m pip --version &>/dev/null; then
            python3 -m pip install -r "$req_file" -q --root-user-action=ignore || {
                echo -e "  ${RED}✗ $label 依赖安装失败（如遇 externally-managed-environment 请先激活虚拟环境 venv）${NC}"
                return 1
            }
        elif command -v uv &>/dev/null; then
            uv pip install -r "$req_file" -q || {
                echo -e "  ${RED}✗ $label 依赖安装失败（uv pip）${NC}"
                return 1
            }
        else
            echo -e "  ${RED}✗ 未找到 pip 或 uv，请先安装 pip（如 apt-get install -y python3-pip）或创建虚拟环境${NC}"
            return 1
        fi
        echo -e "  ${GREEN}✓ $label 依赖安装成功${NC}"
    fi
}

# ---- 一键初始化（海外/国内新机器拿机即用）----
cmd_setup() {
    local with_eval=0
    local skip_datasets=0
    local skip_tokenizer=0
    local fetch_all=0
    local buckets_arg=""
    local base_url_arg=""
    local env_out="$KIT_DIR/perf/results/env_info.json"

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --with-eval)      with_eval=1; shift ;;
            --skip-datasets)  skip_datasets=1; shift ;;
            --skip-tokenizer) skip_tokenizer=1; shift ;;
            --all)            fetch_all=1; shift ;;
            --buckets)        buckets_arg="${2:-}"; shift 2 ;;
            --base-url)       base_url_arg="${2:-}"; shift 2 ;;
            --env-out)        env_out="${2:-}"; shift 2 ;;
            -h|--help)
                echo "用法: bash quickstart.sh setup [options]"
                echo ""
                echo "选项:"
                echo "  --all                 同时下载 1m 超长档（默认下载 1k~512k 共 8 档）"
                echo "  --buckets \"1k 9k\"     仅下载指定档位数据集"
                echo "  --base-url URL        从自定义镜像基地址下载数据集"
                echo "  --with-eval           同时安装效果评测（eval）依赖"
                echo "  --skip-datasets       跳过数据集下载"
                echo "  --skip-tokenizer      跳过 tokenizer 预下载"
                echo "  --env-out PATH        环境信息 JSON 输出路径（默认 thvv/perf/results/env_info.json）"
                return 0
                ;;
            *)
                echo -e "${RED}未知 setup 参数: $1${NC}" >&2
                return 1
                ;;
        esac
    done

    load_env_non_clobber configs/.env

    echo -e "${BLUE}============================================================${NC}"
    echo -e "${BLUE}  Yuanji SLA Benchmark — 一键环境初始化与数据集下载${NC}"
    echo -e "${BLUE}============================================================${NC}"

    echo -e "\n${BLUE}[1/4] 检查 Python 与安装压测依赖...${NC}"
    if ! command -v python3 &>/dev/null; then
        echo -e "  ${RED}✗ 未找到 python3，请先安装 Python >= 3.10${NC}" >&2
        return 1
    fi
    ensure_requirements "$KIT_DIR/perf/requirements.txt" "性能压测"
    if [[ "$with_eval" -eq 1 ]]; then
        ensure_requirements "$KIT_DIR/eval/requirements.txt" "效果评测"
    fi

    echo -e "\n${BLUE}[2/4] 下载并校验性能压测数据集...${NC}"
    if [[ "$skip_datasets" -eq 1 ]]; then
        echo -e "  ${YELLOW}已跳过数据集下载 (--skip-datasets)${NC}"
    else
        local -a fetch_cmd=(python3 "$KIT_DIR/perf/scripts/fetch_datasets.py" --dataset-dir "$KIT_DIR/perf/datasets_clean")
        if [[ "$fetch_all" -eq 1 ]]; then
            fetch_cmd+=(--all)
        elif [[ -n "$buckets_arg" ]]; then
            # shellcheck disable=SC2206
            fetch_cmd+=(--buckets $buckets_arg)
        fi
        if [[ -n "$base_url_arg" ]]; then
            fetch_cmd+=(--base-url "$base_url_arg")
        fi
        "${fetch_cmd[@]}"
    fi

    echo -e "\n${BLUE}[3/4] 预下载 Tokenizer（自动适配海外 HuggingFace / 国内 ModelScope）...${NC}"
    if [[ "$skip_tokenizer" -eq 1 ]]; then
        echo -e "  ${YELLOW}已跳过 tokenizer 预下载 (--skip-tokenizer)${NC}"
    else
        # 512k/1m 与默认分词器均依赖 zai-org/GLM-4.6
        python3 "$KIT_DIR/perf/scripts/setup_tokenizer.py" "zai-org/GLM-4.6"
        if [[ -n "${TOKENIZER:-}" && "${TOKENIZER}" != "your-org/your-tokenizer" && "${TOKENIZER}" != "zai-org/GLM-4.6" ]]; then
            python3 "$KIT_DIR/perf/scripts/setup_tokenizer.py" "$TOKENIZER"
        fi
    fi

    echo -e "\n${BLUE}[4/4] 采集机器与压测环境信息...${NC}"
    python3 "$KIT_DIR/perf/scripts/collect_env.py" --out "$env_out"

    echo ""
    echo -e "${GREEN}✅ 初始化完成！下一步可直接一条命令开始全量压测：${NC}"
    if [[ -f "/.dockerenv" ]]; then
        echo -e "  docker compose run --rm bench perf bench-all \\"
        echo -e "    --url \"https://你的服务地址/v1/chat/completions\" \\"
        echo -e "    --api-key \"你的密钥\" \\"
        echo -e "    --model \"你的模型名\""
    else
        echo -e "  python3 thvv/cli.py perf bench-all \\"
        echo -e "    --url \"https://你的服务地址/v1/chat/completions\" \\"
        echo -e "    --api-key \"你的密钥\" \\"
        echo -e "    --model \"你的模型名\""
    fi
}

# ---- 采集环境信息 ----
cmd_env_info() {
    load_env_non_clobber configs/.env
    python3 "$KIT_DIR/perf/scripts/collect_env.py" "$@"
}

# ---- 环境检查 ----
cmd_check() {
    load_env_non_clobber configs/.env
    echo -e "${BLUE}=== 环境检查 ===${NC}"

    echo -n "  Python3: "
    if command -v python3 &>/dev/null; then
        echo -e "${GREEN}$(python3 --version)${NC}"
    else
        echo -e "${RED}未安装${NC}"
        return 1
    fi

    echo -n "  pip: "
    if python3 -m pip --version &>/dev/null; then
        echo -e "${GREEN}OK${NC}"
    elif command -v uv &>/dev/null; then
        echo -e "${GREEN}uv 可用（替代 pip）${NC}"
    else
        echo -e "${YELLOW}未安装（安装依赖时需要 python3-pip 或 uv）${NC}"
    fi

    echo -n "  evalscope: "
    if evalscope --version &>/dev/null 2>&1; then
        echo -e "${GREEN}OK${NC}"
    else
        echo -e "${YELLOW}未安装（性能压测需要，运行 bash thvv/quickstart.sh setup）${NC}"
    fi

    echo -n "  matplotlib: "
    if python3 -c "import matplotlib" 2>/dev/null; then
        echo -e "${GREEN}OK${NC}"
    else
        echo -e "${YELLOW}未安装（可选，TPM 趋势图需要）${NC}"
    fi

    echo ""
    echo -e "${BLUE}--- 配置检查 ---${NC}"
    if [[ -f configs/.env ]]; then
        echo -e "  configs/.env: ${GREEN}已存在${NC}"
    else
        echo -e "  configs/.env: ${YELLOW}未创建（可直接通过环境变量或 CLI 参数传入，也可 cp configs/env.example configs/.env）${NC}"
    fi
    [[ -n "${API_URL:-}" ]] && echo -e "    API_URL: ${GREEN}${API_URL}${NC}" || echo -e "    API_URL: ${YELLOW}未设置${NC}"
    [[ -n "${API_KEY:-}" ]] && echo -e "    API_KEY: ${GREEN}已设置${NC}" || echo -e "    API_KEY: ${YELLOW}未设置${NC}"
    [[ -n "${MODEL_NAME:-}" ]] && echo -e "    MODEL_NAME: ${GREEN}${MODEL_NAME}${NC}" || echo -e "    MODEL_NAME: ${YELLOW}未设置${NC}"
    [[ -n "${TOKENIZER:-}" ]] && echo -e "    TOKENIZER: ${GREEN}${TOKENIZER}${NC}" || echo -e "    TOKENIZER: ${YELLOW}未设置（按 MODEL_NAME 自动推断）${NC}"
    case "${PROTOCOL:-openai}" in
        openai)    echo -e "    PROTOCOL: ${GREEN}openai${NC}" ;;
        anthropic) echo -e "    PROTOCOL: ${GREEN}anthropic${NC}（Claude 系列）" ;;
        *)         echo -e "    PROTOCOL: ${RED}非法值 ${PROTOCOL}（必须为 openai 或 anthropic）${NC}" ;;
    esac

    echo ""
    echo -e "${BLUE}--- 数据集检查 ---${NC}"
    python3 "$KIT_DIR/perf/scripts/fetch_datasets.py" --dataset-dir "$KIT_DIR/perf/datasets_clean" --all --check-only || true
}

# ---- 安装依赖（先检测再安装）----
cmd_install() {
    echo -e "${BLUE}=== 安装依赖 ===${NC}"

    echo -e "${BLUE}[1/2] 性能压测依赖...${NC}"
    ensure_requirements "$KIT_DIR/perf/requirements.txt" "性能压测"

    echo -e "${BLUE}[2/2] 效果评测依赖...${NC}"
    ensure_requirements "$KIT_DIR/eval/requirements.txt" "效果评测"

    echo -e "${GREEN}✅ 依赖检查完成${NC}"
}

# ---- 性能压测 ----
cmd_perf() {
    echo -e "${BLUE}=== 性能压测 ===${NC}"
    if [[ ! -f perf/run.sh ]]; then
        echo -e "${RED}perf/run.sh 不存在${NC}"
        return 1
    fi
    # 环境变量优先于 configs/.env
    load_env_non_clobber configs/.env
    case "${PROTOCOL:-openai}" in
        openai|anthropic) ;;
        *)
            echo -e "${RED}✗ PROTOCOL 仅支持 openai 或 anthropic，当前 PROTOCOL=${PROTOCOL:-未设置}${NC}"
            return 1
            ;;
    esac
    ensure_requirements "$KIT_DIR/perf/requirements.txt" "性能压测"
    cd perf
    bash run.sh "$@"
}

# ---- 效果评测 ----
cmd_eval() {
    echo -e "${BLUE}=== 效果评测 ===${NC}"
    if [[ ! -f eval/run.sh ]]; then
        echo -e "${RED}eval/run.sh 不存在${NC}"
        return 1
    fi
    ensure_requirements "$KIT_DIR/eval/requirements.txt" "效果评测"
    load_env_non_clobber configs/.env
    cd "$KIT_DIR/eval"
    bash run.sh "$@"
}

# ---- 主入口 ----
main() {
    local sub="${1:-}"
    if [[ -z "$sub" ]]; then
        echo "THVV / Yuanji SLA Benchmark — 用法:"
        echo "  bash quickstart.sh setup [options]              一键初始化（装依赖 + 下数据集 + 预热分词器 + 采环境信息）"
        echo "  bash quickstart.sh env-info [--json]            采集机器/网络/依赖/数据集环境信息"
        echo "  bash quickstart.sh check                        环境与配置检查"
        echo "  bash quickstart.sh install                      安装 perf + eval 全部依赖"
        echo "  bash quickstart.sh perf bench <bucket> [N] [P]  单档压测"
        echo "  bash quickstart.sh perf bench-all               全档位 × 并发梯度压测"
        echo "  bash quickstart.sh perf report [args...]        补生成报告"
        echo "  bash quickstart.sh eval bench <datasets>        效果评测"
        echo "  bash quickstart.sh eval list                    列出支持的数据集"
        echo ""
        echo "协议: 通过环境变量或 configs/.env 设置 PROTOCOL=openai 或 anthropic"
        exit 0
    fi
    shift || true
    case "$sub" in
        setup)    cmd_setup "$@" ;;
        env-info) cmd_env_info "$@" ;;
        check)    cmd_check "$@" ;;
        install)  cmd_install "$@" ;;
        perf)     cmd_perf "$@" ;;
        eval)     cmd_eval "$@" ;;
        -h|--help|help)
            echo "THVV / Yuanji SLA Benchmark — 一键启动脚本"
            echo ""
            echo "用法: bash quickstart.sh <command> [args...]"
            echo ""
            echo "命令:"
            echo "  setup        一键初始化：装依赖 + 自动下载 LFS 数据集 + 预下载 tokenizer + 采集环境信息"
            echo "  env-info     采集机器硬件、系统、网络区域、依赖及数据集状态（支持 --json / --out）"
            echo "  check        环境与配置检查"
            echo "  install      安装 perf + eval 全部依赖"
            echo "  perf         进入性能压测（支持 openai / anthropic 协议）"
            echo "    bench <bucket> [N] [P]   单档压测（如 bench 1k 20 1）"
            echo "    bench-all                全档位 × 并发梯度压测（1k~512k）"
            echo "    report                   补生成报告"
            echo "  eval         效果评测（18 个数据集）"
            echo "    bench <datasets>         单/多数据集评测（如 arxivmath,gpqa_diamond）"
            echo "    list                     列出支持的数据集"
            echo ""
            echo "配置优先级: 环境变量 > configs/.env"
            exit 0
            ;;
        *)
            echo "未知命令: $sub"
            echo "可用命令: setup, env-info, check, install, perf, eval"
            echo "详细用法: bash quickstart.sh --help"
            exit 1
            ;;
    esac
}

main "$@"
