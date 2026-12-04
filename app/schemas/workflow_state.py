# V1 플로우
# email_extract -> intent_classifier(actions 고정) -> prepare(retrieve + sql) -> reply_draft -> manager_approval -> send_email

from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from pydantic import BaseModel


@dataclass
class PolicyDocument:
    """정책 RAG 검색 문서 단위."""

    page_content: str
    metadata: dict[str, Any] = field(default_factory=dict)


IntentLiteral = Literal[
    "policy_qna",
    "booking_lookup",
    "reservation_create",
    "reservation_update",
    "reservation_delete",
    "payment_invoice",
    "promotion_pricing",
    "special_request",
    "complaint_or_incident",
    "out_of_scope",
    "unclear",
]


GraphActionLiteral = Literal[
    "vector_retrieve",
    "db_retrieve",
    "retrieve_rest_rooms",
    "reservation_create",
    "reservation_update",
    "reservation_delete",
]

# EmailClassification.intents Literal과 1:1 대응
INTENT_ACTION_MAP: dict[str, list[GraphActionLiteral]] = {
    "policy_qna": ["vector_retrieve"],
    "booking_lookup": ["db_retrieve"],
    "reservation_create": ["retrieve_rest_rooms", "reservation_create"],
    "reservation_update": ["db_retrieve", "reservation_update"],
    "reservation_delete": ["db_retrieve", "reservation_delete"],
    "payment_invoice": ["vector_retrieve"],
    "promotion_pricing": ["vector_retrieve"],
    "special_request": ["vector_retrieve"],
    "complaint_or_incident": ["vector_retrieve"],
    "out_of_scope": [],
    "unclear": [],
}


class EmailClassificationSchema(BaseModel):
    """이메일 분류 Structured Output 스키마."""

    intents: list[IntentLiteral]
    category: Literal["normal", "spam"]
    urgency: Literal["normal", "high"]


class ExtractDataSchema(BaseModel):
    """예약 정보 추출 Structured Output 스키마."""

    name: str | None
    check_in: str | None
    check_out: str | None


# 고객의 이메일 데이터 래퍼
class EmailData(TypedDict):
    email_subject: str
    email_content: str
    sender_email: str


# intent 분류 결과
class EmailClassification(TypedDict):
    intents: list[IntentLiteral]
    category: Literal["normal", "spam"]
    urgency: Literal["normal", "high"]


class ActionSQLite(TypedDict):
    create_sql: str
    update_sql: str
    delete_sql: str


# SQLite 회원/예약 조회 최소 래퍼
class ExtractData(TypedDict):
    name: str | None
    check_in: str | None
    check_out: str | None


class BusinessErrorPayload(TypedDict):
    code: str
    message: str


class ManagerClassification(TypedDict):
    category: Literal["normal", "spam"] | None
    urgency: Literal["normal", "high"] | None
    actions: list[str]


class ManagerError(TypedDict):
    type: str
    code: str
    message: str


class ManagerApprovalPayload(TypedDict):
    email_data: EmailData
    classification: ManagerClassification
    extract_data: ExtractData | None
    vector_retrieve_results: list[str]
    draft_response: str | None
    action_sqlite: ActionSQLite | None
    errors: list[ManagerError]


class EmailAgentState(TypedDict):
    # 고객의 이메일 데이터
    email_data: EmailData

    # 예약 액션 추출 데이터
    extract_data: ExtractData | None

    # 이메일 분류 결과
    classification: EmailClassification | None

    # intent 기반 고정 액션 목록 (intent_classifier에서 설정)
    actions: list[GraphActionLiteral] | None

    # 벡터 스토어 검색 결과
    vector_retrieve_results: list[PolicyDocument] | None

    # SQLite 회원/예약 조회 결과
    db_retrieve_results: dict[str, Any] | None

    # 남은 객실 조회 결과
    rest_room_retrieve_results: dict[str, int] | None

    # 예약 액션 SQL 생성 결과
    action_sqlite: ActionSQLite | None

    # 생성된 내용
    draft_response: str | None

    # 매니저 코멘트 (승인 submit 시 설정)
    manager_comment: str | None

    # 업무 예외 상태 (승인/검토 라우팅용)
    business_error: BusinessErrorPayload | None

    # 매니저에게 표시할 에러 목록
    manager_errors: list[ManagerError] | None


def _build_manager_errors(state: EmailAgentState) -> list[ManagerError]:
    manager_errors = state.get("manager_errors")
    if manager_errors:
        return list(manager_errors)

    errors: list[ManagerError] = []
    business_error = state.get("business_error")
    if business_error:
        errors.append(
            {
                "type": "business_error",
                "code": business_error["code"],
                "message": business_error["message"],
            }
        )
    return errors


def _build_manager_classification(state: EmailAgentState) -> ManagerClassification:
    classification = state.get("classification") or {}
    actions_raw = state.get("actions")
    actions = list(actions_raw) if isinstance(actions_raw, list) else []
    return {
        "category": classification.get("category"),
        "urgency": classification.get("urgency"),
        "actions": actions,
    }


def _build_manager_email_data(state: EmailAgentState) -> EmailData:
    email_data = state.get("email_data")
    if email_data:
        return email_data
    return {
        "email_subject": "",
        "email_content": "",
        "sender_email": "",
    }


def build_approval_payload(state: EmailAgentState) -> ManagerApprovalPayload:
    """UI/승인 화면용 매니저 승인 스냅샷. state에 중복 저장하지 않는다."""
    vector_results = state.get("vector_retrieve_results") or []
    return {
        "email_data": _build_manager_email_data(state),
        "classification": _build_manager_classification(state),
        "extract_data": state.get("extract_data"),
        "vector_retrieve_results": [doc.page_content for doc in vector_results],
        "draft_response": state.get("draft_response"),
        "action_sqlite": state.get("action_sqlite"),
        "errors": _build_manager_errors(state),
    }
