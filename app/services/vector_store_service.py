from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

import chromadb

from app.config.config import (
    CHROMA_COLLECTION_NAME,
    CHROMA_DB_PATH,
    EMBEDDING_PROVIDER,
    EMBEDING_MODEL,
    OPENAI_EMBEDDING_MODEL,
)
from app.schemas.workflow_state import PolicyDocument
from app.services.llm_service import get_openai_client


@lru_cache(maxsize=1)
def _get_hf_model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(EMBEDING_MODEL)


def _embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    provider = EMBEDDING_PROVIDER
    if provider == "openai":
        response = get_openai_client().embeddings.create(
            model=OPENAI_EMBEDDING_MODEL,
            input=texts,
        )
        return [item.embedding for item in response.data]
    if provider == "huggingface":
        model = _get_hf_model()
        return model.encode(texts).tolist()
    raise ValueError(
        f"지원하지 않는 EMBEDDING_PROVIDER={provider!r}. "
        "openai 또는 huggingface 를 사용하세요."
    )


def _normalize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    cleaned = {
        str(k): v for k, v in (metadata or {}).items() if v is not None
    }
    return cleaned or {"source": "policy"}


class ChromaVectorStore:
    """ChromaDB 컬렉션을 직접 감싸는 경량 벡터 스토어."""

    def __init__(
        self,
        client: chromadb.ClientAPI,
        collection_name: str,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    ) -> None:
        self._client = client
        self._collection_name = collection_name
        self._embed_fn = embed_fn or _embed_texts
        self._collection = self._client.get_or_create_collection(name=collection_name)

    def count(self) -> int:
        return int(self._collection.count())

    def reset_collection(self) -> None:
        try:
            self._client.delete_collection(name=self._collection_name)
        except Exception:
            pass
        self._collection = self._client.get_or_create_collection(
            name=self._collection_name
        )

    def add_documents(self, documents: list[PolicyDocument]) -> None:
        if not documents:
            return
        texts = [doc.page_content for doc in documents]
        metadatas = [_normalize_metadata(doc.metadata) for doc in documents]
        embeddings = self._embed_fn(texts)
        ids = [str(uuid4()) for _ in documents]
        self._collection.add(
            ids=ids,
            documents=texts,
            embeddings=embeddings,
            metadatas=metadatas,
        )

    def similarity_search(self, query: str, k: int = 3) -> list[PolicyDocument]:
        total = self.count()
        if total == 0:
            return []
        query_embedding = self._embed_fn([query])[0]
        result = self._collection.query(
            query_embeddings=[query_embedding],
            n_results=min(k, total),
        )
        docs = (result.get("documents") or [[]])[0]
        metas = (result.get("metadatas") or [[]])[0]
        return [
            PolicyDocument(page_content=text, metadata=dict(meta or {}))
            for text, meta in zip(docs, metas)
        ]


def _collection_is_empty(vector_store: ChromaVectorStore) -> bool:
    try:
        return vector_store.count() == 0
    except Exception:
        return True


def _ensure_policy_index(vector_store: ChromaVectorStore) -> None:
    if not _collection_is_empty(vector_store):
        return
    from app.rag.policy_bootstrap import load_policy_documents_from_docx

    documents = load_policy_documents_from_docx()
    if not documents:
        raise RuntimeError("정책 문서 청크가 비어 있어 인덱스를 만들 수 없습니다.")
    vector_store.add_documents(documents=documents)


@lru_cache(maxsize=1)
def get_vector_store_from_chroma() -> ChromaVectorStore:
    Path(CHROMA_DB_PATH).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=CHROMA_DB_PATH)
    vector_store = ChromaVectorStore(
        client=client,
        collection_name=CHROMA_COLLECTION_NAME,
    )
    _ensure_policy_index(vector_store)
    return vector_store
