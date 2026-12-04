"""로컬 Golden Dataset(mail_dataset.jsonl) 기반 EM 평가 스크립트 (4개 핵심 메트릭)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any

from dotenv import load_dotenv

load_dotenv(override=True)

from app.config.config import BASE_DIR, EM_EVAL_INDICES, EM_EVAL_OUT_DIR, LLM_MODEL
from app.services.llm_service import track_token_usage
from app.workflows import run_until_approval

DEFAULT_DATASET_PATH = BASE_DIR / "resources" / "mail_dataset.jsonl"
HISTORY_JSON_NAME = "eval_history.json"
HISTORY_MD_NAME = "eval_history.md"
METRIC_KEYS = (
    "classification_match",
    "action_match",
    "extract_match",
    "outcome_match",
)


def _extract_for_eval(data: dict | None) -> dict | None:
    if data is None:
        return None
    return {"check_in": data.get("check_in"), "check_out": data.get("check_out")}


def target(inputs: dict) -> dict:
    """단일 이메일 입력으로 승인 직전까지 워크플로우를 실행해 평가 출력을 만든다."""
    state = run_until_approval(
        {
            "email_data": {
                "email_subject": inputs["subject"],
                "email_content": inputs["body"],
                "sender_email": inputs["sender_email"],
            }
        }
    )
    clf = state.get("classification") or {}
    business_error = state.get("business_error")
    intents: list = clf.get("intents") or []

    return {
        "intents": intents,
        "classification": {
            "category": clf.get("category"),
            "urgency": clf.get("urgency"),
        },
        "expected_outcome": {
            "should_succeed": business_error is None,
            "business_error_code": (business_error or {}).get("code"),
        },
        "extract_data": state.get("extract_data"),
        "plan_actions": list(state.get("actions") or []),
    }


def eval_em(outputs: dict, reference_outputs: dict) -> dict[str, float]:
    """예측 출력과 정답 간의 4개 EM 메트릭 점수를 계산한다."""
    clf_p = outputs.get("classification") or {}
    clf_r = reference_outputs.get("classification") or {}
    out_p = outputs.get("expected_outcome") or {}
    out_r = reference_outputs.get("expected_outcome") or {}

    return {
        "classification_match": float(
            int(
                clf_p.get("category") == clf_r.get("category")
                and clf_p.get("urgency") == clf_r.get("urgency")
            )
        ),
        "action_match": float(
            int(
                set(outputs.get("plan_actions") or [])
                == set(reference_outputs.get("plan_actions") or [])
            )
        ),
        "extract_match": float(
            int(
                _extract_for_eval(outputs.get("extract_data"))
                == _extract_for_eval(reference_outputs.get("extract_data"))
            )
        ),
        "outcome_match": float(
            int(out_p.get("should_succeed") == out_r.get("should_succeed"))
        ),
    }


def evaluate_sample(record: dict[str, Any]) -> dict[str, Any]:
    with track_token_usage() as usage:
        prediction = target(record["input"])
    reference = record["ground_truth"]
    scores = eval_em(prediction, reference)
    return {
        "id": record.get("id", ""),
        "input": record["input"],
        "reference": reference,
        "prediction": prediction,
        "scores": scores,
        "token_usage": usage.to_dict(),
    }


def _aggregate_token_usage(results: list[dict[str, Any]]) -> dict[str, int]:
    keys = ("prompt_tokens", "completion_tokens", "total_tokens", "llm_calls")
    return {
        key: sum(int((r.get("token_usage") or {}).get(key, 0)) for r in results)
        for key in keys
    }


def _format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds:.2f}s"
    minutes, rem = divmod(seconds, 60)
    return f"{int(minutes)}m {rem:.1f}s"


def _format_tokens(token_usage: dict[str, int] | None) -> str:
    if not token_usage:
        return "-"
    total = token_usage.get("total_tokens", 0)
    prompt = token_usage.get("prompt_tokens", 0)
    completion = token_usage.get("completion_tokens", 0)
    return f"{total:,} ({prompt:,} / {completion:,})"


def _format_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.2f}%"


def render_eval_history_markdown(entries: list[dict[str, Any]]) -> str:
    """회차별 평가 기록 목록을 마크다운 표로 렌더링한다."""
    lines = [
        "# Eval 실행 기록지 (Master Evaluation Log)",
        "",
        "| 회차 | 실행 시각 | 모델 | 샘플 수 | 소요시간 | 총 토큰 (입력 / 출력) | 전체 통과율 | classification | action | extract | outcome | 실패 건수 | 리포트 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for entry in entries:
        total = entry.get("total", 0)
        all_pass_count = entry.get("all_pass_count")
        all_pass_rate = entry.get("all_pass_rate")
        pass_cell = (
            f"{_format_pct(all_pass_rate)} ({all_pass_count}/{total})"
            if all_pass_count is not None and total
            else _format_pct(all_pass_rate)
        )
        averages = entry.get("averages") or {}
        report_file = entry.get("report_file") or ""
        report_cell = f"[{report_file}](./{report_file})" if report_file else "-"
        lines.append(
            "| "
            + " | ".join(
                [
                    str(entry.get("round", "-")),
                    str(entry.get("timestamp", "-")),
                    f"`{entry.get('model', '-')}`",
                    str(total),
                    _format_duration(entry.get("elapsed_seconds")),
                    _format_tokens(entry.get("token_usage")),
                    pass_cell,
                    _format_pct(averages.get("classification_match")),
                    _format_pct(averages.get("action_match")),
                    _format_pct(averages.get("extract_match")),
                    _format_pct(averages.get("outcome_match")),
                    str(entry.get("failure_count", "-")),
                    report_cell,
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def append_eval_history(
    summary: dict[str, Any],
    report_path: Path,
    history_dir: Path | None = None,
) -> tuple[Path, Path]:
    """총 eval 기록지(JSON + Markdown)에 이번 회차 결과를 기록한다."""
    target_dir = history_dir or report_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    history_json_path = target_dir / HISTORY_JSON_NAME
    history_md_path = target_dir / HISTORY_MD_NAME

    entries: list[dict[str, Any]] = []
    if history_json_path.exists():
        loaded = json.loads(history_json_path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            entries = loaded

    total = int(summary.get("total", 0))
    failure_count = int(summary.get("failure_count", 0))
    all_pass_count = max(0, total - failure_count)
    all_pass_rate = round(all_pass_count / total, 4) if total else 0.0
    report_name = report_path.name

    existing_idx = next(
        (i for i, e in enumerate(entries) if e.get("report_file") == report_name),
        None,
    )
    round_num = (
        entries[existing_idx]["round"]
        if existing_idx is not None
        else max((int(e.get("round", 0)) for e in entries), default=0) + 1
    )

    new_entry = {
        "round": round_num,
        "timestamp": summary.get("timestamp")
        or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model": summary.get("model"),
        "total": total,
        "elapsed_seconds": summary.get("elapsed_seconds"),
        "token_usage": summary.get("token_usage"),
        "all_pass_count": all_pass_count,
        "all_pass_rate": summary.get("all_pass_rate", all_pass_rate),
        "averages": summary.get("averages") or {},
        "failure_count": failure_count,
        "report_file": report_name,
    }

    if existing_idx is not None:
        entries[existing_idx] = new_entry
    else:
        entries.append(new_entry)

    history_json_path.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    history_md_path.write_text(
        render_eval_history_markdown(entries),
        encoding="utf-8",
    )
    return history_json_path, history_md_path


def _load_dataset(
    dataset_path: Path,
    indices: list[int] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with dataset_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if indices is not None:
        index_set = set(indices)
        rows = [row for idx, row in enumerate(rows) if idx in index_set]
    if limit is not None:
        rows = rows[:limit]
    return rows


def run_evaluation(
    dataset_path: Path = DEFAULT_DATASET_PATH,
    indices: list[int] | None = EM_EVAL_INDICES,
    max_workers: int = 4,
    limit: int | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """로컬 JSONL 데이터셋으로 EM 평가를 실행하고 요약·실패 케이스를 저장한다."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    records = _load_dataset(dataset_path, indices=indices, limit=limit)
    print(f"Using LLM: {LLM_MODEL} | Samples: {len(records)}")

    if not records:
        return {"total": 0, "averages": {}, "failures": []}

    started_at = datetime.now()
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        results = list(executor.map(evaluate_sample, records))
    elapsed_seconds = round(time.perf_counter() - t0, 2)

    token_usage = _aggregate_token_usage(results)
    averages = {
        key: round(sum(r["scores"][key] for r in results) / len(results), 4)
        for key in METRIC_KEYS
    }
    failures = [
        {
            **r,
            "failed_metrics": {
                k: v for k, v in r["scores"].items() if v < 1.0
            },
        }
        for r in results
        if any(v < 1.0 for v in r["scores"].values())
    ]
    all_pass_count = len(results) - len(failures)
    all_pass_rate = round(all_pass_count / len(results), 4)

    print("\n[EM Evaluation Summary]")
    for key in METRIC_KEYS:
        fail_count = sum(1 for r in results if r["scores"][key] < 1.0)
        print(f"  {key:<32} avg={averages[key]:.4f}  failures={fail_count}")
    print(f"  All-metric pass rate: {all_pass_rate:.4f} ({all_pass_count} / {len(results)})")
    print(f"  Total failures (<1.0): {len(failures)} / {len(results)}")
    print(f"  Elapsed: {_format_duration(elapsed_seconds)}")
    print(f"  Tokens: {_format_tokens(token_usage)} (calls={token_usage['llm_calls']})")

    resolved_out = output_path or (
        EM_EVAL_OUT_DIR / f"eval_{started_at.strftime('%Y%m%d_%H%M%S')}.json"
    )
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "timestamp": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "model": LLM_MODEL,
        "total": len(results),
        "elapsed_seconds": elapsed_seconds,
        "token_usage": token_usage,
        "all_pass_count": all_pass_count,
        "all_pass_rate": all_pass_rate,
        "averages": averages,
        "failure_count": len(failures),
        "failures": failures,
    }
    with resolved_out.open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"Saved report to: {resolved_out}")

    history_json, history_md = append_eval_history(summary, resolved_out)
    print(f"Updated eval history: {history_md} ({history_json})")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="로컬 EM 평가를 실행합니다.")
    parser.add_argument("--limit", type=int, default=None, help="평가할 최대 샘플 수")
    parser.add_argument("--workers", type=int, default=4, help="병렬 워커 수")
    parser.add_argument("--output", type=str, default=None, help="결과 JSON 저장 경로")
    args = parser.parse_args()

    run_evaluation(
        max_workers=args.workers,
        limit=args.limit,
        output_path=Path(args.output) if args.output else None,
    )


if __name__ == "__main__":
    # python -m app.evaluation.run_em_eval
    main()
