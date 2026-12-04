from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.api import mock_loader, workflow_runner
from app.api.schemas import (
    InboxEmailSummary,
    MockEmailSummary,
    StartCustomRunRequest,
    StartEmailRunRequest,
    StartRunRequest,
    SubmitApprovalRequest,
)
from app.config.config import frontend_origins
from app.services import email_service

app = FastAPI(title="Hotel AI Manager Approval API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/mock-emails", response_model=list[MockEmailSummary])
def list_mock_emails() -> list[MockEmailSummary]:
    return [MockEmailSummary(**row) for row in mock_loader.load_mock_emails()]


@app.get("/inbox-emails", response_model=list[InboxEmailSummary])
def list_inbox_emails() -> list[InboxEmailSummary]:
    try:
        return [
            InboxEmailSummary(**row) for row in email_service.list_inbox_emails()
        ]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/runs/from-email")
def start_run_from_email(body: StartEmailRunRequest) -> dict:
    try:
        email_record = email_service.get_email_by_uid(body.uid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if email_record is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown or ineligible inbox email uid: {body.uid}",
        )

    initial_state = email_service.build_initial_state_from_email(email_record)
    email_id = email_record.get("message_id") or f"imap:{body.uid}"
    try:
        return workflow_runner.start_run(email_id, initial_state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/runs")
def start_run(body: StartRunRequest) -> dict:
    sample = mock_loader.get_mock_email_by_id(body.email_id)
    if sample is None:
        raise HTTPException(status_code=404, detail=f"Unknown email_id: {body.email_id}")

    initial_state = mock_loader.build_initial_state_from_mock(sample)
    try:
        return workflow_runner.start_run(body.email_id, initial_state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/runs/custom")
def start_custom_run(body: StartCustomRunRequest) -> dict:
    subject = body.subject.strip()
    email_body = body.body.strip()
    sender_email = body.sender_email.strip()
    if not subject or not email_body or not sender_email:
        raise HTTPException(
            status_code=422,
            detail="subject, body, sender_email은 비어 있을 수 없습니다.",
        )

    initial_state = mock_loader.build_initial_state_from_custom(
        subject=subject,
        body=email_body,
        sender_email=sender_email,
    )
    try:
        return workflow_runner.start_run(f"custom:{sender_email}", initial_state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/runs/{thread_id}")
def get_run(thread_id: str) -> dict:
    run = workflow_runner.get_run(thread_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Unknown thread_id: {thread_id}")
    return run


@app.post("/runs/{thread_id}/submit")
def submit_run(thread_id: str, body: SubmitApprovalRequest) -> dict:
    try:
        return workflow_runner.submit_run(
            thread_id=thread_id,
            email_data=body.email_data.model_dump() if body.email_data else None,
            classification=body.classification.model_dump()
            if body.classification
            else None,
            extract_data=body.extract_data.model_dump() if body.extract_data else None,
            draft_response=body.draft_response,
            action_sqlite=body.action_sqlite.model_dump(),
            manager_comment=body.manager_comment,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
