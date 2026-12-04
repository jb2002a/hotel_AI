"""Tests for pure-Python RAG utilities, ChromaVectorStore, and local EM eval."""

import chromadb

from app.evaluation.run_em_eval import eval_em
from app.rag.policy_bootstrap import load_policy_documents_from_docx
from app.rag.split_vector import _split_markdown_by_headers
from app.schemas.workflow_state import PolicyDocument
from app.services.vector_store_service import ChromaVectorStore


def test_load_policy_documents_from_docx():
    docs = load_policy_documents_from_docx()
    assert len(docs) > 0
    assert all(isinstance(doc, PolicyDocument) for doc in docs)
    assert all(doc.page_content.strip() for doc in docs)
    assert all(doc.metadata.get("source") == "호텔 이용 및 환불 규정집.docx" for doc in docs)


def test_split_markdown_by_headers():
    md = (
        "# 체크인 규정\n"
        "체크인은 15:00입니다.\n"
        "## 레이트 체크아웃\n"
        "추가 요금이 발생합니다.\n"
        "# 환불 규정\n"
        "7일 전 무료 취소."
    )
    docs = _split_markdown_by_headers(md)
    assert len(docs) == 3
    assert docs[0].metadata == {"Header 1": "체크인 규정"}
    assert docs[1].metadata == {"Header 1": "체크인 규정", "Header 2": "레이트 체크아웃"}
    assert docs[2].metadata == {"Header 1": "환불 규정"}
    assert "체크인은 15:00입니다." in docs[0].page_content


def test_chroma_vector_store_add_search_and_reset(tmp_path):
    def fake_embed(texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            if "환불" in text or "취소" in text:
                vectors.append([1.0, 0.0, 0.0])
            elif "조식" in text:
                vectors.append([0.0, 1.0, 0.0])
            else:
                vectors.append([0.0, 0.0, 1.0])
        return vectors

    client = chromadb.PersistentClient(path=str(tmp_path / "chroma"))
    store = ChromaVectorStore(
        client=client,
        collection_name="test_policy",
        embed_fn=fake_embed,
    )
    assert store.count() == 0

    store.add_documents(
        [
            PolicyDocument(page_content="체크인 7일 전 무료 취소 및 환불 가능", metadata={}),
            PolicyDocument(page_content="조식 뷔페는 오전 7시부터 운영", metadata={"section": "dining"}),
        ]
    )
    assert store.count() == 2

    hits = store.similarity_search("환불 규정 알려주세요", k=1)
    assert len(hits) == 1
    assert isinstance(hits[0], PolicyDocument)
    assert "환불" in hits[0].page_content

    store.reset_collection()
    assert store.count() == 0


def test_eval_em_metrics():
    ref = {
        "intents": ["reservation_create", "policy_qna"],
        "plan_actions": ["retrieve_rest_rooms", "reservation_create", "vector_retrieve"],
        "classification": {"category": "normal", "urgency": "normal"},
        "expected_outcome": {"should_succeed": True, "business_error_code": None},
        "extract_data": {"name": "김철수", "check_in": "2026-08-01", "check_out": "2026-08-03"},
    }
    pred = {
        "intents": ["reservation_create", "policy_qna"],
        "plan_actions": ["vector_retrieve", "retrieve_rest_rooms", "reservation_create"],
        "classification": {"category": "normal", "urgency": "normal"},
        "expected_outcome": {"should_succeed": True, "business_error_code": None},
        "extract_data": {"name": "다른이름", "check_in": "2026-08-01", "check_out": "2026-08-03"},
    }
    scores = eval_em(pred, ref)
    assert scores == {
        "intent_match": 1.0,
        "category_match": 1.0,
        "urgency_match": 1.0,
        "plan_match": 1.0,
        "extract_match": 1.0,
        "outcome_match": 1.0,
    }

    partial_pred = {
        "intents": ["reservation_create"],
        "plan_actions": ["retrieve_rest_rooms", "reservation_create"],
        "classification": {"category": "normal", "urgency": "high"},
        "expected_outcome": {"should_succeed": False, "business_error_code": "NO_VACANCY"},
        "extract_data": {"name": None, "check_in": "2026-08-01", "check_out": None},
    }
    partial_scores = eval_em(partial_pred, ref)
    assert partial_scores == {
        "intent_match": 0.5,
        "category_match": 1.0,
        "urgency_match": 0.0,
        "plan_match": 0.0,
        "extract_match": 0.0,
        "outcome_match": 0.0,
    }
