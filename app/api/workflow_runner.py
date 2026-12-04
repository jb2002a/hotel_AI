import uuid
from typing import Any

from app.schemas.workflow_state import build_approval_payload
from app.workflows import resume_after_approval, run_until_approval

# thread_id -> JSON 직렬화 가능한 실행 메타데이터
_runs: dict[str, dict[str, Any]] = {}
# thread_id -> 승인 대기/완료 상태의 원본 워크플로우 state
_states: dict[str, dict[str, Any]] = {}


def _serialize_state(result: dict) -> dict:
    """Return JSON-serializable workflow state."""
    out: dict[str, Any] = {}
    for key, value in result.items():
        if key == "vector_retrieve_results" and value:
            out[key] = [
                {
                    "page_content": doc.page_content,
                    "metadata": getattr(doc, "metadata", {}),
                }
                for doc in value
            ]
            continue
        out[key] = value
    return out


def start_run(email_id: str, initial_state: dict) -> dict:
    thread_id = str(uuid.uuid4())
    state = run_until_approval(initial_state)
    approval_payload = build_approval_payload(state)

    _states[thread_id] = state
    _runs[thread_id] = {
        "thread_id": thread_id,
        "email_id": email_id,
        "status": "waiting_approval",
        "approval_payload": approval_payload,
        "result": None,
    }

    return {
        "thread_id": thread_id,
        "status": "waiting_approval",
        "approval_payload": approval_payload,
        "result": None,
    }


def submit_run(
    thread_id: str,
    email_data: dict[str, str] | None,
    classification: dict[str, Any] | None,
    extract_data: dict[str, str | None] | None,
    draft_response: str,
    action_sqlite: dict[str, str],
    manager_comment: str,
) -> dict:
    if thread_id not in _runs or thread_id not in _states:
        raise KeyError(f"Unknown thread_id: {thread_id}")

    run = _runs[thread_id]
    if run["status"] != "waiting_approval":
        raise ValueError(f"Run is not waiting for approval: {run['status']}")

    resume_payload = {
        "email_data": email_data,
        "classification": classification,
        "extract_data": extract_data,
        "draft_response": draft_response,
        "action_sqlite": action_sqlite,
        "manager_comment": manager_comment,
    }

    result = resume_after_approval(_states[thread_id], resume_payload)
    final_state = _serialize_state(result)

    _states[thread_id] = result
    run["status"] = "completed"
    run["result"] = final_state
    run["approval_payload"] = build_approval_payload(result)

    return {
        "thread_id": thread_id,
        "status": "completed",
        "result": final_state,
    }


def get_run(thread_id: str) -> dict | None:
    return _runs.get(thread_id)
