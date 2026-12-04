"""로컬 EM 평가 파이프라인을 실행한다."""

from dotenv import load_dotenv

load_dotenv(override=True)

from app.evaluation.run_em_eval import run_evaluation


def run_pipeline() -> dict:
    print("=== 로컬 EM 평가 실행 ===")
    summary = run_evaluation()
    print("\n=== 파이프라인 완료 ===")
    return summary


if __name__ == "__main__":
    # python -m app.evaluation.run_eval_pipeline
    run_pipeline()
