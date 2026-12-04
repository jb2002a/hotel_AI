"""Tests for pure-Python RAG utilities, ChromaVectorStore, and local EM eval."""

import json
from types import SimpleNamespace

import chromadb

from app.evaluation import run_em_eval
from app.evaluation.run_em_eval import append_eval_history, eval_em
from app.rag.policy_bootstrap import load_policy_documents_from_docx
from app.rag.split_vector import _split_markdown_by_headers
from app.schemas.workflow_state import PolicyDocument
from app.services.llm_service import _record_usage, track_token_usage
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
        "classification_match": 1.0,
        "action_match": 1.0,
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
        "classification_match": 0.0,
        "action_match": 0.0,
        "extract_match": 0.0,
        "outcome_match": 0.0,
    }


def test_track_token_usage_accumulates_calls():
    with track_token_usage() as stats:
        _record_usage(
            SimpleNamespace(
                usage=SimpleNamespace(
                    prompt_tokens=100, completion_tokens=25, total_tokens=125
                )
            )
        )
        _record_usage(
            SimpleNamespace(
                usage=SimpleNamespace(
                    prompt_tokens=50, completion_tokens=15, total_tokens=65
                )
            )
        )
    assert stats.to_dict() == {
        "prompt_tokens": 150,
        "completion_tokens": 40,
        "total_tokens": 190,
        "llm_calls": 2,
    }


def test_run_evaluation_updates_master_history(tmp_path, monkeypatch):
    dataset_path = tmp_path / "dataset.jsonl"
    sample = {
        "id": "sample_1",
        "input": {
            "subject": "예약 문의",
            "body": "예약 부탁드립니다.",
            "sender_email": "guest@example.com",
        },
        "ground_truth": {
            "intents": ["reservation_create"],
            "plan_actions": ["reservation_create"],
            "classification": {"category": "normal", "urgency": "normal"},
            "expected_outcome": {"should_succeed": True, "business_error_code": None},
            "extract_data": {"name": "홍길동", "check_in": "2026-08-01", "check_out": "2026-08-02"},
        },
    }
    dataset_path.write_text(json.dumps(sample, ensure_ascii=False) + "\n", encoding="utf-8")

    def fake_target(_inputs):
        _record_usage(
            SimpleNamespace(
                usage=SimpleNamespace(
                    prompt_tokens=200, completion_tokens=50, total_tokens=250
                )
            )
        )
        return sample["ground_truth"]

    monkeypatch.setattr(run_em_eval, "target", fake_target)

    out1 = tmp_path / "eval" / "eval_run1.json"
    summary1 = run_em_eval.run_evaluation(
        dataset_path=dataset_path,
        indices=None,
        max_workers=1,
        output_path=out1,
    )
    assert summary1["total"] == 1
    assert summary1["all_pass_rate"] == 1.0
    assert summary1["elapsed_seconds"] >= 0.0
    assert summary1["token_usage"] == {
        "prompt_tokens": 200,
        "completion_tokens": 50,
        "total_tokens": 250,
        "llm_calls": 1,
    }

    out2 = tmp_path / "eval" / "eval_run2.json"
    run_em_eval.run_evaluation(
        dataset_path=dataset_path,
        indices=None,
        max_workers=1,
        output_path=out2,
    )

    history_json = tmp_path / "eval" / "eval_history.json"
    history_md = tmp_path / "eval" / "eval_history.md"
    assert history_json.exists()
    assert history_md.exists()

    entries = json.loads(history_json.read_text(encoding="utf-8"))
    assert len(entries) == 2
    assert [e["round"] for e in entries] == [1, 2]
    assert entries[0]["report_file"] == "eval_run1.json"
    assert entries[1]["report_file"] == "eval_run2.json"

    md_text = history_md.read_text(encoding="utf-8")
    assert "eval_run1.json" in md_text
    assert "eval_run2.json" in md_text
    assert "250 (200 / 50)" in md_text
    assert "100.00% (1/1)" in md_text
