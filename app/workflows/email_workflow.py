"""호텔 이메일 에이전트 순수 파이썬 워크플로우 (V1).

플로우
------
START
  → email_classification  분류 + actions·policy_queries 추출
  → email_extract         normal만 extract (spam/high는 바로 매니저 승인)
  → prepare_step          actions 기반 retrieve 병렬
  → sql_build_step        예약 SQL 생성
  → reply_draft_step      답변 초안 (business_error 시 no-op)
  → [매니저 승인 대기]
  → send_email_step       승인된 draft 발송
  → END
"""

from typing import Any

from app.errors import BusinessError
from app.schemas.workflow_state import build_approval_payload
from app.workflows.steps import (
    apply_manager_approval,
    email_classification,
    email_extract,
    prepare_step,
    reply_draft_step,
    send_email_step,
    sql_build_step,
)

PRE_APPROVAL_STEPS = (
    email_classification,
    email_extract,
    prepare_step,
    sql_build_step,
    reply_draft_step,
)


def _business_error_update(exc: BusinessError) -> dict[str, Any]:
    return {
        "business_error": {
            "code": exc.code,
            "message": exc.message,
        },
        "manager_errors": [
            {
                "type": "business_error",
                "code": exc.code,
                "message": exc.message,
            }
        ],
    }


def _system_error_update(exc: Exception) -> dict[str, Any]:
    code = exc.__class__.__name__
    message = str(exc) or "예상하지 못한 시스템 오류가 발생했습니다."
    return {
        "business_error": {
            "code": "SYSTEM_ERROR",
            "message": message,
        },
        "manager_errors": [
            {
                "type": "system_error",
                "code": code,
                "message": message,
            }
        ],
    }


def _send_email_safe(state: dict[str, Any]) -> dict[str, Any]:
    """발송 실패 시 예외 전파 없이 state에 에러만 기록하고 종료."""
    try:
        return send_email_step(state)
    except BusinessError as exc:
        return {**_business_error_update(exc), "email_sent": False}
    except Exception as exc:
        return {**_system_error_update(exc), "email_sent": False}


def default_initial_state() -> dict[str, Any]:
    return {
        "email_data": {
            "email_subject": "",
            "email_content": "",
            "sender_email": "",
        },
        "extract_data": None,
        "classification": None,
        "actions": None,
        "policy_queries": None,
        "vector_retrieve_results": None,
        "db_retrieve_results": None,
        "rest_room_retrieve_results": None,
        "action_sqlite": None,
        "draft_response": None,
        "manager_comment": None,
        "business_error": None,
        "manager_errors": None,
    }


def run_until_approval(initial_state: dict[str, Any]) -> dict[str, Any]:
    """매니저 승인 직전 단계까지 워크플로우를 순차 실행한다."""
    state: dict[str, Any] = {**default_initial_state(), **initial_state}

    for step_fn in PRE_APPROVAL_STEPS:
        try:
            update = step_fn(state)
        except BusinessError as exc:
            state.update(_business_error_update(exc))
            break
        except Exception as exc:
            state.update(_system_error_update(exc))
            break

        if update:
            state.update(update)
        if state.get("business_error"):
            break

    return state


def resume_after_approval(
    state: dict[str, Any],
    resume_payload: dict[str, Any],
) -> dict[str, Any]:
    """매니저 승인 데이터를 반영한 뒤 답변 메일 발송까지 완료한다."""
    next_state = dict(state)
    next_state.update(apply_manager_approval(next_state, resume_payload))
    next_state.update(_send_email_safe(next_state))
    return next_state


if __name__ == "__main__":
    # python -m app.workflows.email_workflow
    approval_state = run_until_approval(default_initial_state())
    print(build_approval_payload(approval_state))
    final_state = resume_after_approval(approval_state, {})
    print(build_approval_payload(final_state))
