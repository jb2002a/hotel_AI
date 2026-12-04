"""Tests for pure-Python email workflow and approval runner."""

import json
from unittest.mock import MagicMock, patch

import pytest

from app.api import workflow_runner
from app.errors import BusinessError
from app.schemas.workflow_state import PolicyDocument
from app.workflows import email_workflow


def _base_email_state() -> dict:
    return {
        "email_data": {
            "email_subject": "객실 예약 문의",
            "email_content": "2026-08-01 ~ 2026-08-03 예약 원합니다.",
            "sender_email": "guest@example.com",
        }
    }


def test_workflow_runner_start_get_and_submit_flow():
    doc = PolicyDocument(page_content="체크인 15:00", metadata={"source": "policy.docx"})
    pre_approval_state = {
        **email_workflow.default_initial_state(),
        **_base_email_state(),
        "classification": {"category": "normal", "urgency": "normal", "intents": ["reservation_create"]},
        "actions": ["retrieve_rest_rooms", "reservation_create"],
        "extract_data": {"name": "홍길동", "check_in": "2026-08-01", "check_out": "2026-08-03"},
        "vector_retrieve_results": [doc],
        "draft_response": "draft",
        "action_sqlite": {"create_sql": "INSERT ...", "update_sql": "", "delete_sql": ""},
    }
    completed_state = {
        **pre_approval_state,
        "draft_response": "edited draft",
        "manager_comment": "ok",
        "email_sent": True,
    }

    with (
        patch.object(workflow_runner, "run_until_approval", return_value=pre_approval_state),
        patch.object(workflow_runner, "resume_after_approval", return_value=completed_state) as mock_resume,
    ):
        start = workflow_runner.start_run("sample_001", _base_email_state())
        assert start["status"] == "waiting_approval"
        assert start["approval_payload"]["vector_retrieve_results"] == ["체크인 15:00"]

        # GET /runs/{thread_id} 반환용 메타데이터가 JSON 직렬화 가능해야 함
        run_meta = workflow_runner.get_run(start["thread_id"])
        assert run_meta is not None
        json.dumps(run_meta, ensure_ascii=False)

        submit = workflow_runner.submit_run(
            start["thread_id"],
            email_data=pre_approval_state["email_data"],
            classification={"category": "normal", "urgency": "normal", "actions": ["reservation_create"]},
            extract_data=pre_approval_state["extract_data"],
            draft_response="edited draft",
            action_sqlite=pre_approval_state["action_sqlite"],
            manager_comment="ok",
        )
        assert submit["status"] == "completed"
        assert submit["result"]["draft_response"] == "edited draft"
        assert submit["result"]["email_sent"] is True
        assert submit["result"]["vector_retrieve_results"] == [
            {"page_content": "체크인 15:00", "metadata": {"source": "policy.docx"}}
        ]
        mock_resume.assert_called_once()


def test_workflow_runner_errors_on_unknown_and_duplicate_submit():
    with pytest.raises(KeyError):
        workflow_runner.submit_run(
            "nonexistent-thread",
            email_data=None,
            classification=None,
            extract_data=None,
            draft_response="",
            action_sqlite={"create_sql": "", "update_sql": "", "delete_sql": ""},
            manager_comment="",
        )

    pre_state = {**email_workflow.default_initial_state(), **_base_email_state()}
    with (
        patch.object(workflow_runner, "run_until_approval", return_value=pre_state),
        patch.object(workflow_runner, "resume_after_approval", return_value={**pre_state, "email_sent": True}),
    ):
        start = workflow_runner.start_run("sample_002", _base_email_state())
        workflow_runner.submit_run(
            start["thread_id"],
            email_data=pre_state["email_data"],
            classification=None,
            extract_data=None,
            draft_response="ok",
            action_sqlite={"create_sql": "", "update_sql": "", "delete_sql": ""},
            manager_comment="",
        )
        with pytest.raises(ValueError, match="waiting for approval"):
            workflow_runner.submit_run(
                start["thread_id"],
                email_data=pre_state["email_data"],
                classification=None,
                extract_data=None,
                draft_response="ok",
                action_sqlite={"create_sql": "", "update_sql": "", "delete_sql": ""},
                manager_comment="",
            )


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("SPAM", "스팸으로 분류된 이메일입니다."),
        ("HIGH_URGENCY", "긴급 이메일로 분류되어 매니저 승인으로 바로 이동합니다."),
    ],
)
def test_run_until_approval_short_circuits_on_spam_or_high_urgency(code: str, message: str):
    step1 = MagicMock(return_value={"extract_data": {"name": None, "check_in": None, "check_out": None}})
    step2 = MagicMock(
        return_value={
            "classification": {
                "category": "spam" if code == "SPAM" else "normal",
                "urgency": "high" if code == "HIGH_URGENCY" else "normal",
                "intents": [],
            },
            "actions": [],
            "business_error": {"code": code, "message": message},
        }
    )
    step3 = MagicMock()

    with patch.object(email_workflow, "PRE_APPROVAL_STEPS", (step1, step2, step3)):
        result = email_workflow.run_until_approval(_base_email_state())

    assert result["business_error"] == {"code": code, "message": message}
    step1.assert_called_once()
    step2.assert_called_once()
    step3.assert_not_called()


def test_pre_approval_steps_order_matches_baseline():
    step_names = [fn.__name__ for fn in email_workflow.PRE_APPROVAL_STEPS]
    assert step_names == [
        "email_extract",
        "intent_classifier",
        "prepare_step",
        "reply_draft_step",
    ]


def test_run_until_approval_captures_business_and_system_errors():
    def raise_biz(_state):
        raise BusinessError("예약 없음", code="BOOKING_NOT_FOUND")

    def raise_sys(_state):
        raise RuntimeError("unexpected failure")

    next_step = MagicMock()

    with patch.object(email_workflow, "PRE_APPROVAL_STEPS", (raise_biz, next_step)):
        biz_state = email_workflow.run_until_approval(_base_email_state())
    assert biz_state["business_error"] == {"code": "BOOKING_NOT_FOUND", "message": "예약 없음"}
    assert biz_state["manager_errors"][0]["type"] == "business_error"
    next_step.assert_not_called()

    with patch.object(email_workflow, "PRE_APPROVAL_STEPS", (raise_sys, next_step)):
        sys_state = email_workflow.run_until_approval(_base_email_state())
    assert sys_state["business_error"]["code"] == "SYSTEM_ERROR"
    assert sys_state["manager_errors"][0]["type"] == "system_error"
    assert sys_state["manager_errors"][0]["code"] == "RuntimeError"
    next_step.assert_not_called()


def test_resume_after_approval_records_error_when_send_fails():
    state = {**email_workflow.default_initial_state(), **_base_email_state()}
    with patch.object(
        email_workflow,
        "send_email_step",
        side_effect=BusinessError("SMTP env missing", code="BUSINESS_ERROR"),
    ):
        final_state = email_workflow.resume_after_approval(
            state,
            {"draft_response": "reply", "manager_comment": "approved"},
        )

    assert final_state["email_sent"] is False
    assert final_state["draft_response"] == "reply"
    assert final_state["manager_comment"] == "approved"
    assert final_state["business_error"]["message"] == "SMTP env missing"
