from typing import Any

from app.schemas.workflow_state import EmailAgentState


def apply_manager_approval(
    state: EmailAgentState, resume_payload: dict[str, Any]
) -> dict[str, Any]:
    """매니저 승인·수정 입력을 워크플로우 상태 업데이트로 변환한다."""
    updated_state: dict[str, Any] = {"business_error": None, "manager_errors": []}

    if "email_data" in resume_payload and resume_payload["email_data"] is not None:
        updated_state["email_data"] = resume_payload["email_data"]
    if "extract_data" in resume_payload:
        updated_state["extract_data"] = resume_payload["extract_data"]
    if (
        "classification" in resume_payload
        and resume_payload["classification"] is not None
    ):
        classification = {
            **(state.get("classification") or {}),
            **resume_payload["classification"],
        }
        updated_state["classification"] = classification
        if "actions" in classification:
            updated_state["actions"] = classification["actions"]
    if "draft_response" in resume_payload:
        updated_state["draft_response"] = resume_payload["draft_response"]
    if "action_sqlite" in resume_payload:
        updated_state["action_sqlite"] = resume_payload["action_sqlite"]
    if "manager_comment" in resume_payload:
        updated_state["manager_comment"] = resume_payload["manager_comment"]

    return updated_state
