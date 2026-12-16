#!/usr/bin/env bash
# ============================================================
# yuanji-bench-bg — 后台压测/评测任务管理器
# ============================================================
# 用法：
#   yuanji-bench-bg start <perf|eval 参数...>   后台启动压测/评测（断开 SSH 不中断）
#   yuanji-bench-bg status                      查看全部后台任务状态
#   yuanji-bench-bg logs [job_id]               实时跟踪最新（或指定）任务日志
#   yuanji-bench-bg stop [job_id]               停止最新（或指定）运行中的任务
#   yuanji-bench-bg stop-all                    停止全部运行中的后台任务
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RESULTS_DIR="$SCRIPT_DIR/perf/results"
JOBS_DIR="$RESULTS_DIR/.bg_jobs"
mkdir -p "$JOBS_DIR"

# 优先使用隔离的 perf venv 调起 cli.py
resolve_cli_python() {
    if [[ -n "${THVV_PERF_PYTHON:-}" && -x "${THVV_PERF_PYTHON}" ]]; then
        echo "$THVV_PERF_PYTHON"
    elif [[ -x "$REPO_ROOT/.venv-perf/bin/python" ]]; then
        echo "$REPO_ROOT/.venv-perf/bin/python"
    elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
        echo "$REPO_ROOT/.venv/bin/python"
    else
        command -v python3
    fi
}

usage() {
    cat <<USAGE
yuanji-bench-bg — 后台压测/评测任务管理

用法:
  yuanji-bench-bg start <yuanji-bench 参数...>    后台启动任务（setsid + nohup，断开 SSH 不中断）
    例（性能压测）:
      yuanji-bench-bg start perf bench-all --url http://127.0.0.1:8000/v1/chat/completions --api-key EMPTY --model <model>
    例（质量评测）:
      yuanji-bench-bg start eval bench arxivmath --url http://127.0.0.1:8000/v1/chat/completions --api-key EMPTY --model <model>
  yuanji-bench-bg status                          查看全部后台任务状态
  yuanji-bench-bg logs [job_id]                   实时查看最新（或指定）任务日志
  yuanji-bench-bg stop [job_id]                   停止最新（或指定）运行中的任务
  yuanji-bench-bg stop-all                        停止全部运行中的后台任务
USAGE
}

latest_job() {
    ls -1t "$JOBS_DIR"/*.meta 2>/dev/null | head -n 1 | xargs -r basename -s .meta
}

stop_one_job() {
    local meta_file="$1"
    [[ -f "$meta_file" ]] || return 0
    # shellcheck disable=SC1090
    source "$meta_file"
    if kill -0 "$PID" 2>/dev/null; then
        kill -TERM -- "-$PID" 2>/dev/null || kill -TERM "$PID" 2>/dev/null || true
        local i
        for i in 1 2 3 4 5; do
            kill -0 "$PID" 2>/dev/null || break
            sleep 1
        done
        if kill -0 "$PID" 2>/dev/null; then
            kill -KILL -- "-$PID" 2>/dev/null || kill -KILL "$PID" 2>/dev/null || true
        fi
        echo "  ✓ 已停止后台任务 $JOB_ID (PID=$PID)"
    else
        echo "  - 任务 $JOB_ID (PID=$PID) 已不在运行"
    fi
}

cmd="${1:-help}"
shift || true

case "$cmd" in
    start)
        if [[ $# -eq 0 ]]; then
            usage
            exit 1
        fi
        cli_py=$(resolve_cli_python)
        job_id="bg_$(date +%Y%m%d-%H%M%S)"
        log_file="$RESULTS_DIR/${job_id}.log"
        meta_file="$JOBS_DIR/${job_id}.meta"
        export PATH="$(dirname "$cli_py"):$PATH"
        setsid nohup "$cli_py" "$SCRIPT_DIR/cli.py" "$@" > "$log_file" 2>&1 < /dev/null &
        pid=$!
        {
            printf "JOB_ID=%q\n" "$job_id"
            printf "PID=%q\n" "$pid"
            printf "LOG_FILE=%q\n" "$log_file"
            printf "STARTED_AT=%q\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
            printf "CMD=%q\n" "$*"
        } > "$meta_file"
        echo "✅ 后台任务已启动"
        echo "  Job ID  : $job_id"
        echo "  PID     : $pid"
        echo "  Log     : $log_file"
        echo "  查看日志: yuanji-bench-bg logs $job_id"
        echo "  查看状态: yuanji-bench-bg status"
        echo "  停止任务: yuanji-bench-bg stop $job_id"
        ;;
    status)
        shopt -s nullglob
        metas=("$JOBS_DIR"/*.meta)
        if [[ ${#metas[@]} -eq 0 ]]; then
            echo "暂无后台压测/评测任务。"
            exit 0
        fi
        printf "%-20s %-8s %-10s %-22s %s\n" "JOB_ID" "PID" "STATE" "STARTED_AT" "LOG"
        for m in $(ls -1t "$JOBS_DIR"/*.meta); do
            # shellcheck disable=SC1090
            source "$m"
            if kill -0 "$PID" 2>/dev/null; then
                state="RUNNING"
            else
                state="EXITED"
            fi
            printf "%-20s %-8s %-10s %-22s %s\n" "$JOB_ID" "$PID" "$state" "$STARTED_AT" "$LOG_FILE"
        done
        ;;
    logs)
        jid="${1:-$(latest_job)}"
        if [[ -z "$jid" || ! -f "$JOBS_DIR/${jid}.meta" ]]; then
            echo "未找到任务: ${jid:-无}" >&2
            exit 1
        fi
        # shellcheck disable=SC1090
        source "$JOBS_DIR/${jid}.meta"
        exec tail -n 50 -f "$LOG_FILE"
        ;;
    stop)
        jid="${1:-$(latest_job)}"
        if [[ -z "$jid" || ! -f "$JOBS_DIR/${jid}.meta" ]]; then
            echo "未找到任务: ${jid:-无}" >&2
            exit 1
        fi
        stop_one_job "$JOBS_DIR/${jid}.meta"
        ;;
    stop-all)
        shopt -s nullglob
        metas=("$JOBS_DIR"/*.meta)
        if [[ ${#metas[@]} -eq 0 ]]; then
            echo "  - 暂无记录在案的后台任务"
            exit 0
        fi
        for m in "${metas[@]}"; do
            stop_one_job "$m"
        done
        ;;
    *)
        usage
        ;;
esac
