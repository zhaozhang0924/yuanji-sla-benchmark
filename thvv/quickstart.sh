#!/usr/bin/env bash
# ============================================================
# THVV / Yuanji SLA Benchmark — 一键启动脚本
# ============================================================
# 用法：
#   bash quickstart.sh setup [options]              # 一键初始化（默认 perf；--all 安装 perf+eval 全部环境与数据集）
#   bash quickstart.sh env-info [--json]            # 采集并打印机器/网络/依赖/数据集环境信息
#   bash quickstart.sh check                        # 环境与配置检查（同时检查 perf 与 eval）
#   bash quickstart.sh install                      # 安装 perf + eval（独立隔离 venv）全部 Python 依赖
#   bash quickstart.sh perf bench <bucket> [N] [P]  # 单档压测
#   bash quickstart.sh perf bench-all               # 全档位 × 并发梯度压测
#   bash quickstart.sh perf report [args...]        # 补生成报告
#   bash quickstart.sh eval bench <datasets>        # 效果评测（自动使用独立 evalscope==1.9.0 环境）
#   bash quickstart.sh eval list                    # 列出支持的数据集
#
# 配置优先级：命令行/环境变量 > configs/.env
#   PROTOCOL=openai      → OpenAI Chat Completions
#   PROTOCOL=anthropic   → Anthropic Messages / Claude 系列
# ============================================================
set -euo pipefail

KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$KIT_DIR/.." && pwd)"
cd "$KIT_DIR"

# ---- 颜色 ----
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# ---- 查找 uv（优先用于创建独立 venv 和极速安装）----
find_uv() {
    if command -v uv &>/dev/null; then
        command -v uv
    elif [[ -x /opt/instance-tools/bin/uv ]]; then
        echo "/opt/instance-tools/bin/uv"
    elif [[ -x "$HOME/.local/bin/uv" ]]; then
        echo "$HOME/.local/bin/uv"
    else
        echo ""
    fi
}

# ---- 解析 perf / eval 各自独立的 Python 解释器（避免 evalscope 版本冲突）----
resolve_perf_python() {
    if [[ -n "${THVV_PERF_PYTHON:-}" && -x "${THVV_PERF_PYTHON}" ]]; then
        echo "$THVV_PERF_PYTHON"
    elif [[ -x "$REPO_ROOT/.venv-perf/bin/python" ]]; then
        echo "$REPO_ROOT/.venv-perf/bin/python"
    elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
        echo "$REPO_ROOT/.venv/bin/python"
    elif command -v python3 &>/dev/null; then
        command -v python3
    else
        echo ""
    fi
}

resolve_eval_python() {
    if [[ -n "${THVV_EVAL_PYTHON:-}" && -x "${THVV_EVAL_PYTHON}" ]]; then
        echo "$THVV_EVAL_PYTHON"
    elif [[ -x "$REPO_ROOT/.venv-eval/bin/python" ]]; then
        echo "$REPO_ROOT/.venv-eval/bin/python"
    elif [[ -x "/opt/venvs/eval/bin/python" ]]; then
        echo "/opt/venvs/eval/bin/python"
    else
        echo ""
    fi
}

ensure_eval_venv() {
    local ep
    ep=$(resolve_eval_python)
    if [[ -n "$ep" ]]; then
        echo "$ep"
        return 0
    fi

    local venv_dir="$REPO_ROOT/.venv-eval"
    local uv_bin
    uv_bin=$(find_uv)
    local base_py
    base_py=$(resolve_perf_python)
    [[ -z "$base_py" ]] && base_py="python3"

    echo -e "  ${BLUE}→ 创建独立质量评测环境 ${venv_dir}（隔离 evalscope==1.9.0，不与 perf 冲突）...${NC}" >&2
    if [[ -n "$uv_bin" ]]; then
        "$uv_bin" venv --python "$base_py" "$venv_dir" >&2
    else
        "$base_py" -m venv "$venv_dir" >&2
    fi
    echo "$venv_dir/bin/python"
}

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

# ---- 检测并安装指定 Python 环境缺失的依赖 ----
ensure_requirements_for_python() {
    local py_bin="$1"
    local req_file="$2"
    local label="$3"
    if [[ ! -f "$req_file" ]]; then
        echo -e "  ${YELLOW}$req_file 不存在，跳过 $label${NC}"
        return 0
    fi
    if [[ -z "$py_bin" || ! -x "$py_bin" ]]; then
        echo -e "  ${RED}✗ Python 解释器不可用: ${py_bin:-空}${NC}" >&2
        return 1
    fi

    local missing=()
    local missing_out=""
    missing_out=$("$py_bin" - "$req_file" <<'PY'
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
    'pycocotools': 'pycocotools',
    'pycocoevalcap': 'pycocoevalcap',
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


def installed_version(name):
    for cand in (name, name.replace('-', '_'), name.lower()):
        try:
            return metadata.version(cand)
        except Exception:
            continue
    return None


for raw in open(sys.argv[1], encoding='utf-8'):
    line = raw.split('#', 1)[0].strip()
    if not line:
        continue
    pkg = re.sub(r'\[.*?\]', '', line)
    exact_m = re.match(r'^([A-Za-z0-9_.-]+)==([^\s;]+)', pkg)
    if exact_m:
        name, want_ver = exact_m.group(1), exact_m.group(2)
        got = installed_version(name)
        if got != want_ver:
            print(line)
        continue
    pkg = re.split(r'[<>=!~]', pkg, 1)[0].strip()
    if not pkg:
        continue
    if not importable(pkg) and installed_version(pkg) is None:
        print(line)
PY
)
    while IFS= read -r l; do
        [[ -n "$l" ]] && missing+=("$l")
    done <<< "$missing_out"

    if [[ ${#missing[@]} -eq 0 ]]; then
        echo -e "  ${GREEN}✓ $label 依赖已全部安装 (${py_bin})${NC}"
        return 0
    fi

    echo -e "  ${YELLOW}→ $label 缺少/版本不符 ${#missing[@]} 个依赖，正在安装到 ${py_bin}...${NC}"
    local uv_bin
    uv_bin=$(find_uv)
    if [[ -n "$uv_bin" ]]; then
        "$uv_bin" pip install --python "$py_bin" -r "$req_file" || {
            echo -e "  ${RED}✗ $label 依赖安装失败（uv pip）${NC}" >&2
            return 1
        }
    elif "$py_bin" -m pip --version &>/dev/null; then
        "$py_bin" -m pip install -r "$req_file" -q --root-user-action=ignore || {
            echo -e "  ${RED}✗ $label 依赖安装失败（如遇 externally-managed-environment 请先激活 venv）${NC}" >&2
            return 1
        }
    else
        echo -e "  ${RED}✗ 未找到 pip 或 uv，请先安装 python3-pip 或 uv${NC}" >&2
        return 1
    fi
    echo -e "  ${GREEN}✓ $label 依赖安装成功${NC}"
}

# ---- 兼容旧调用 ----
ensure_requirements() {
    local req_file="$1"
    local label="$2"
    local py_bin
    py_bin=$(resolve_perf_python)
    ensure_requirements_for_python "$py_bin" "$req_file" "$label"
}

# ---- 一键初始化（海外/国内新机器拿机即用）----
cmd_setup() {
    local with_eval=0
    local skip_datasets=0
    local skip_tokenizer=0
    local fetch_all=0
    local buckets_arg=""
    local eval_datasets_arg=""
    local base_url_arg=""
    local env_out="$KIT_DIR/perf/results/env_info.json"

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --all)
                fetch_all=1
                with_eval=1
                shift
                ;;
            --with-eval)      with_eval=1; shift ;;
            --skip-datasets)  skip_datasets=1; shift ;;
            --skip-tokenizer) skip_tokenizer=1; shift ;;
            --buckets)        buckets_arg="${2:-}"; shift 2 ;;
            --eval-datasets)  eval_datasets_arg="${2:-}"; with_eval=1; shift 2 ;;
            --base-url)       base_url_arg="${2:-}"; shift 2 ;;
            --env-out)        env_out="${2:-}"; shift 2 ;;
            -h|--help)
                echo "用法: bash quickstart.sh setup [options]"
                echo ""
                echo "选项:"
                echo "  --all                     全量初始化：perf + 独立 eval 环境（evalscope==1.9.0）+"
                echo "                            性能 1k~1m 全 9 档数据集 + 分词器 + 核心质量评测数据集"
                echo "  --with-eval               安装独立 eval 环境并预下载核心质量评测数据集（perf 仍默认 1k~512k）"
                echo "  --buckets \"1k 9k\"         仅下载指定档位性能压测数据集"
                echo "  --eval-datasets \"a,b\"     仅预下载指定质量评测数据集（自动开启 --with-eval）"
                echo "  --base-url URL            从自定义镜像基地址下载性能压测数据集"
                echo "  --skip-datasets           跳过全部数据集下载"
                echo "  --skip-tokenizer          跳过 tokenizer 预下载"
                echo "  --env-out PATH            环境信息 JSON 输出路径（默认 thvv/perf/results/env_info.json）"
                return 0
                ;;
            *)
                echo -e "${RED}未知 setup 参数: $1${NC}" >&2
                return 1
                ;;
        esac
    done

    load_env_non_clobber configs/.env

    local perf_py
    perf_py=$(resolve_perf_python)
    if [[ -z "$perf_py" ]]; then
        echo -e "  ${RED}✗ 未找到 python3，请先安装 Python >= 3.10${NC}" >&2
        return 1
    fi

    local total_steps=4
    [[ "$with_eval" -eq 1 ]] && total_steps=5
    local step=0

    echo -e "${BLUE}============================================================${NC}"
    if [[ "$fetch_all" -eq 1 ]]; then
        echo -e "${BLUE}  Yuanji SLA Benchmark — 全量初始化（性能压测 + 质量评测）${NC}"
    else
        echo -e "${BLUE}  Yuanji SLA Benchmark — 一键环境初始化与数据集下载${NC}"
    fi
    echo -e "${BLUE}============================================================${NC}"

    step=$((step + 1))
    echo -e "\n${BLUE}[${step}/${total_steps}] 检查并安装性能压测（perf）依赖...${NC}"
    ensure_requirements_for_python "$perf_py" "$KIT_DIR/perf/requirements.txt" "性能压测"

    local eval_py=""
    if [[ "$with_eval" -eq 1 ]]; then
        step=$((step + 1))
        echo -e "\n${BLUE}[${step}/${total_steps}] 初始化独立质量评测（eval）环境与依赖（evalscope==1.9.0）...${NC}"
        eval_py=$(ensure_eval_venv)
        ensure_requirements_for_python "$eval_py" "$KIT_DIR/eval/requirements.txt" "质量评测"
    fi

    step=$((step + 1))
    echo -e "\n${BLUE}[${step}/${total_steps}] 下载并校验数据集...${NC}"
    if [[ "$skip_datasets" -eq 1 ]]; then
        echo -e "  ${YELLOW}已跳过数据集下载 (--skip-datasets)${NC}"
    else
        local -a fetch_cmd=("$perf_py" "$KIT_DIR/perf/scripts/fetch_datasets.py" --dataset-dir "$KIT_DIR/perf/datasets_clean")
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

        if [[ "$with_eval" -eq 1 && -f "$KIT_DIR/eval/scripts/fetch_eval_datasets.py" ]]; then
            echo -e "\n  ${BLUE}→ 预下载质量评测（eval）核心数据集缓存...${NC}"
            local -a eval_fetch_cmd=("$eval_py" "$KIT_DIR/eval/scripts/fetch_eval_datasets.py" --dataset-dir "$KIT_DIR/eval/datasets")
            if [[ -n "$eval_datasets_arg" ]]; then
                # shellcheck disable=SC2206
                eval_fetch_cmd+=(--datasets $eval_datasets_arg)
            fi
            "${eval_fetch_cmd[@]}" || echo -e "  ${YELLOW}⚠ 部分质量评测数据集预下载未完成（评测运行时仍会自动拉取）${NC}"
        fi
    fi

    step=$((step + 1))
    echo -e "\n${BLUE}[${step}/${total_steps}] 预下载 Tokenizer（自动适配海外 HuggingFace / 国内 ModelScope）...${NC}"
    if [[ "$skip_tokenizer" -eq 1 ]]; then
        echo -e "  ${YELLOW}已跳过 tokenizer 预下载 (--skip-tokenizer)${NC}"
    else
        "$perf_py" "$KIT_DIR/perf/scripts/setup_tokenizer.py" "zai-org/GLM-4.6"
        if [[ -n "${TOKENIZER:-}" && "${TOKENIZER}" != "your-org/your-tokenizer" && "${TOKENIZER}" != "zai-org/GLM-4.6" ]]; then
            "$perf_py" "$KIT_DIR/perf/scripts/setup_tokenizer.py" "$TOKENIZER"
        fi
    fi

    step=$((step + 1))
    echo -e "\n${BLUE}[${step}/${total_steps}] 采集机器与压测/评测环境信息...${NC}"
    "$perf_py" "$KIT_DIR/perf/scripts/collect_env.py" --out "$env_out"

    echo ""
    echo -e "${GREEN}✅ 初始化完成！下一步可直接一条命令开始评测：${NC}"
    if [[ -f "/.dockerenv" && ! -x "/usr/local/bin/yuanji-bench" ]]; then
        echo -e "  # 性能全量压测:"
        echo -e "  docker compose run --rm bench perf bench-all --url \"https://你的服务地址/v1/chat/completions\" --api-key \"你的密钥\" --model \"你的模型名\""
        if [[ "$with_eval" -eq 1 ]]; then
            echo -e "  # 质量评测:"
            echo -e "  API_URL=\"https://你的服务地址/v1/chat/completions\" API_KEY=\"你的密钥\" MODEL_NAME=\"你的模型名\" docker compose run --rm bench eval bench arxivmath"
        fi
    elif [[ -x "/usr/local/bin/yuanji-bench" ]]; then
        echo -e "  # 后台性能全量压测:"
        echo -e "  yuanji-bench-bg start perf bench-all --url \"http://127.0.0.1:18000/v1/chat/completions\" --api-key \"EMPTY\" --model \"你的模型名\""
        if [[ "$with_eval" -eq 1 ]]; then
            echo -e "  # 后台质量评测:"
            echo -e "  API_URL=\"http://127.0.0.1:18000/v1/chat/completions\" API_KEY=\"EMPTY\" MODEL_NAME=\"你的模型名\" yuanji-bench-bg start eval bench arxivmath"
        fi
    else
        echo -e "  python3 thvv/cli.py perf bench-all --url \"https://你的服务地址/v1/chat/completions\" --api-key \"你的密钥\" --model \"你的模型名\""
    fi
}

# ---- 采集环境信息 ----
cmd_env_info() {
    load_env_non_clobber configs/.env
    local perf_py
    perf_py=$(resolve_perf_python)
    "${perf_py:-python3}" "$KIT_DIR/perf/scripts/collect_env.py" "$@"
}

# ---- 环境检查 ----
cmd_check() {
    load_env_non_clobber configs/.env
    local perf_py eval_py uv_bin
    perf_py=$(resolve_perf_python)
    eval_py=$(resolve_eval_python)
    uv_bin=$(find_uv)

    echo -e "${BLUE}=== 环境检查 ===${NC}"

    echo -n "  Perf Python: "
    if [[ -n "$perf_py" ]]; then
        local perf_es
        perf_es=$("$perf_py" -c "import importlib.metadata as m; print(m.version('evalscope'))" 2>/dev/null || echo "未安装")
        echo -e "${GREEN}$("$perf_py" --version) (${perf_py}, evalscope=${perf_es})${NC}"
    else
        echo -e "${RED}未安装${NC}"
        return 1
    fi

    echo -n "  Eval Python: "
    if [[ -n "$eval_py" ]]; then
        local eval_es
        eval_es=$("$eval_py" -c "import importlib.metadata as m; print(m.version('evalscope'))" 2>/dev/null || echo "未安装")
        echo -e "${GREEN}$("$eval_py" --version) (${eval_py}, evalscope=${eval_es})${NC}"
    else
        echo -e "${YELLOW}未初始化（运行 setup --all 或 setup --with-eval 自动创建独立 .venv-eval）${NC}"
    fi

    echo -n "  包管理器: "
    if [[ -n "$uv_bin" ]]; then
        echo -e "${GREEN}uv 可用 (${uv_bin})${NC}"
    elif "$perf_py" -m pip --version &>/dev/null; then
        echo -e "${GREEN}pip OK${NC}"
    else
        echo -e "${YELLOW}未找到 pip 或 uv${NC}"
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
    echo -e "${BLUE}--- 性能压测数据集检查 (thvv/perf/datasets_clean) ---${NC}"
    "$perf_py" "$KIT_DIR/perf/scripts/fetch_datasets.py" --dataset-dir "$KIT_DIR/perf/datasets_clean" --all --check-only || true

    echo ""
    echo -e "${BLUE}--- 质量评测数据集缓存检查 (thvv/eval/datasets/repos) ---${NC}"
    if [[ -f "$KIT_DIR/eval/scripts/fetch_eval_datasets.py" ]]; then
        "$perf_py" "$KIT_DIR/eval/scripts/fetch_eval_datasets.py" --dataset-dir "$KIT_DIR/eval/datasets" --check-only || true
    fi
}

# ---- 安装依赖（perf + 独立 eval）----
cmd_install() {
    echo -e "${BLUE}=== 安装依赖（perf + 独立 eval）===${NC}"

    local perf_py eval_py
    perf_py=$(resolve_perf_python)
    echo -e "${BLUE}[1/2] 性能压测依赖...${NC}"
    ensure_requirements_for_python "$perf_py" "$KIT_DIR/perf/requirements.txt" "性能压测"

    echo -e "${BLUE}[2/2] 质量评测依赖（独立隔离 .venv-eval）...${NC}"
    eval_py=$(ensure_eval_venv)
    ensure_requirements_for_python "$eval_py" "$KIT_DIR/eval/requirements.txt" "质量评测"

    echo -e "${GREEN}✅ perf 与 eval 依赖均已就绪${NC}"
}

# ---- 性能压测 ----
cmd_perf() {
    echo -e "${BLUE}=== 性能压测 ===${NC}"
    if [[ ! -f perf/run.sh ]]; then
        echo -e "${RED}perf/run.sh 不存在${NC}"
        return 1
    fi
    load_env_non_clobber configs/.env
    case "${PROTOCOL:-openai}" in
        openai|anthropic) ;;
        *)
            echo -e "${RED}✗ PROTOCOL 仅支持 openai 或 anthropic，当前 PROTOCOL=${PROTOCOL:-未设置}${NC}"
            return 1
            ;;
    esac
    local perf_py
    perf_py=$(resolve_perf_python)
    export PATH="$(dirname "$perf_py"):$PATH"
    ensure_requirements_for_python "$perf_py" "$KIT_DIR/perf/requirements.txt" "性能压测"
    cd perf
    bash run.sh "$@"
}

# ---- 效果评测（自动切入独立 .venv-eval）----
cmd_eval() {
    echo -e "${BLUE}=== 效果评测 ===${NC}"
    if [[ ! -f eval/run.sh ]]; then
        echo -e "${RED}eval/run.sh 不存在${NC}"
        return 1
    fi
    load_env_non_clobber configs/.env
    local eval_py
    eval_py=$(ensure_eval_venv)
    ensure_requirements_for_python "$eval_py" "$KIT_DIR/eval/requirements.txt" "质量评测"
    export PATH="$(dirname "$eval_py"):$PATH"
    export THVV_EVAL_PYTHON="$eval_py"
    export THVV_EVAL_DEPS_READY=1
    cd "$KIT_DIR/eval"
    bash run.sh "$@"
}

# ---- 主入口 ----
main() {
    local sub="${1:-}"
    if [[ -z "$sub" ]]; then
        echo "THVV / Yuanji SLA Benchmark — 用法:"
        echo "  bash quickstart.sh setup [--all]                一键初始化（--all 含 perf+eval 全量环境与数据集）"
        echo "  bash quickstart.sh env-info [--json]            采集机器/网络/依赖/数据集环境信息"
        echo "  bash quickstart.sh check                        环境与配置检查（perf + eval）"
        echo "  bash quickstart.sh install                      安装 perf + 独立 eval 全部依赖"
        echo "  bash quickstart.sh perf bench <bucket> [N] [P]  单档压测"
        echo "  bash quickstart.sh perf bench-all               全档位 × 并发梯度压测"
        echo "  bash quickstart.sh perf report [args...]        补生成报告"
        echo "  bash quickstart.sh eval bench <datasets>        效果评测（自动用独立 .venv-eval）"
        echo "  bash quickstart.sh eval list                    列出支持的数据集"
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
            echo "  setup        一键初始化：--all 同时装好 perf + 独立 eval 环境、全部性能/质量数据集、分词器与环境信息"
            echo "  env-info     采集机器硬件、系统、网络区域、perf/eval 依赖及数据集状态（支持 --json / --out）"
            echo "  check        检查 perf 与 eval 环境、配置及数据集状态"
            echo "  install      安装 perf + 独立 eval 全部依赖"
            echo "  perf         进入性能压测（支持 openai / anthropic 协议）"
            echo "  eval         进入质量评测（18 个数据集，自动隔离使用 evalscope==1.9.0）"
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
