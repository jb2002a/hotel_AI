"""로컬 Golden Dataset(mail_dataset.jsonl) 기반 EM 평가 스크립트."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from dotenv import load_dotenv

load_dotenv(override=True)

from app.config.config import BASE_DIR, EM_EVAL_INDICES, EM_EVAL_OUT_DIR, LLM_MODEL
from app.workflows import run_until_approval

DEFAULT_DATASET_PATH = BASE_DIR / "resources" / "mail_dataset.jsonl"
METRIC_KEYS = (
    "action_match",
    "classification_match",
    "outcome_match",
    "policy_queries_presence_match",
    "extract_match",
)


def _actions_for_eval(data: dict) -> set[str]:
    return set(data.get("actions") or [])


def _normalize_extract(data: dict | None) -> dict:
    if not data:
        return {"name": None, "check_in": None, "check_out": None}
    return {
        "name": data.get("name"),
        "check_in": data.get("check_in"),
        "check_out": data.get("check_out"),
    }


def _has_policy_queries(data: dict) -> bool:
    return bool(data.get("policy_queries"))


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

    return {
        "actions": list(state.get("actions") or []),
        "policy_queries": list(state.get("policy_queries") or []),
        "classification": {
            "category": clf.get("category"),
            "urgency": clf.get("urgency"),
        },
        "expected_outcome": {
            "should_succeed": business_error is None,
            "business_error_code": (business_error or {}).get("code"),
        },
        "extract_data": state.get("extract_data"),
    }


def eval_em(outputs: dict, reference_outputs: dict) -> dict[str, float]:
    """예측 출력과 정답 간의 5개 EM 메트릭 점수를 계산한다."""
    clf_p = outputs.get("classification") or {}
    clf_r = reference_outputs.get("classification") or {}
    out_p = outputs.get("expected_outcome") or {}
    out_r = reference_outputs.get("expected_outcome") or {}

    action_score = float(
        _actions_for_eval(outputs) == _actions_for_eval(reference_outputs)
    )
    extract_score = float(
        _normalize_extract(outputs.get("extract_data"))
        == _normalize_extract(reference_outputs.get("extract_data"))
    )
    classification_score = (
        0.5 * int(clf_p.get("category") == clf_r.get("category"))
        + 0.5 * int(clf_p.get("urgency") == clf_r.get("urgency"))
    )
    outcome_score = (
        0.5 * int(out_p.get("should_succeed") == out_r.get("should_succeed"))
        + 0.5 * int(out_p.get("business_error_code") == out_r.get("business_error_code"))
    )
    policy_queries_presence_score = float(
        _has_policy_queries(outputs) == _has_policy_queries(reference_outputs)
    )

    return {
        "action_match": action_score,
        "classification_match": classification_score,
        "outcome_match": outcome_score,
        "policy_queries_presence_match": policy_queries_presence_score,
        "extract_match": extract_score,
    }


def evaluate_sample(record: dict[str, Any]) -> dict[str, Any]:
    prediction = target(record["input"])
    reference = record["ground_truth"]
    scores = eval_em(prediction, reference)
    return {
        "id": record.get("id", ""),
        "input": record["input"],
        "reference": reference,
        "prediction": prediction,
        "scores": scores,
    }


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

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        results = list(executor.map(evaluate_sample, records))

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

    print("\n[EM Evaluation Summary]")
    for key in METRIC_KEYS:
        fail_count = sum(1 for r in results if r["scores"][key] < 1.0)
        print(f"  {key:<32} avg={averages[key]:.4f}  failures={fail_count}")
    print(f"  Total failures (<1.0): {len(failures)} / {len(results)}")

    resolved_out = output_path or (
        EM_EVAL_OUT_DIR / f"eval_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "model": LLM_MODEL,
        "total": len(results),
        "averages": averages,
        "failure_count": len(failures),
        "failures": failures,
    }
    with resolved_out.open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"Saved report to: {resolved_out}")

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
