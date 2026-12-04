"""정책 문서에서 Chroma 인덱스를 부트스트랩한다 (배포용, LlamaCloud 불필요)."""

from __future__ import annotations

from app.config.config import DOCX_DATA_PATH
from app.schemas.workflow_state import PolicyDocument


def _merge_splits(
    splits: list[str],
    separator: str,
    chunk_size: int,
    chunk_overlap: int,
) -> list[str]:
    """분할된 텍스트 조각들을 chunk_size와 overlap 규칙에 맞게 병합한다."""
    docs: list[str] = []
    current_parts: list[str] = []
    current_len = 0
    sep_len = len(separator)

    for piece in splits:
        piece_len = len(piece)
        added_len = piece_len + (sep_len if current_parts else 0)
        if current_parts and current_len + added_len > chunk_size:
            doc = separator.join(current_parts).strip()
            if doc:
                docs.append(doc)
            while current_parts and (
                current_len > chunk_overlap
                or (current_len + piece_len + sep_len > chunk_size and current_len > 0)
            ):
                removed = current_parts.pop(0)
                current_len -= len(removed) + (sep_len if current_parts else 0)
        current_parts.append(piece)
        current_len += piece_len + (sep_len if len(current_parts) > 1 else 0)

    if current_parts:
        doc = separator.join(current_parts).strip()
        if doc:
            docs.append(doc)
    return docs


def _split_text_recursive(
    text: str,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
    separators: tuple[str, ...] = ("\n\n", "\n", ". ", " ", ""),
) -> list[str]:
    """지정된 구분자 우선순위에 따라 텍스트를 재귀적으로 분할한다."""
    if len(text) <= chunk_size:
        stripped = text.strip()
        return [stripped] if stripped else []

    separator = separators[-1]
    next_separators: tuple[str, ...] = ()
    for idx, candidate in enumerate(separators):
        if candidate == "" or candidate in text:
            separator = candidate
            next_separators = separators[idx + 1 :]
            break

    if separator == "":
        step = max(1, chunk_size - chunk_overlap)
        return [
            chunk.strip()
            for i in range(0, len(text), step)
            if (chunk := text[i : i + chunk_size]).strip()
        ]

    raw_splits = [part for part in text.split(separator) if part]
    good_splits: list[str] = []
    final_chunks: list[str] = []

    for piece in raw_splits:
        if len(piece) < chunk_size:
            good_splits.append(piece)
        else:
            if good_splits:
                final_chunks.extend(
                    _merge_splits(good_splits, separator, chunk_size, chunk_overlap)
                )
                good_splits = []
            if not next_separators:
                final_chunks.append(piece.strip())
            else:
                final_chunks.extend(
                    _split_text_recursive(
                        piece, chunk_size, chunk_overlap, next_separators
                    )
                )

    if good_splits:
        final_chunks.extend(
            _merge_splits(good_splits, separator, chunk_size, chunk_overlap)
        )

    return final_chunks


def load_policy_documents_from_docx() -> list[PolicyDocument]:
    """docx를 단락 단위로 읽어 PolicyDocument 목록을 만든다."""
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:
        raise RuntimeError(
            "python-docx가 필요합니다. pip install python-docx"
        ) from exc

    if not DOCX_DATA_PATH.is_file():
        raise FileNotFoundError(f"정책 문서가 없습니다: {DOCX_DATA_PATH}")

    doc = DocxDocument(str(DOCX_DATA_PATH))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    if not paragraphs:
        raise ValueError(f"정책 문서에 텍스트가 없습니다: {DOCX_DATA_PATH}")

    full_text = "\n\n".join(paragraphs)
    chunks = _split_text_recursive(full_text, chunk_size=800, chunk_overlap=120)
    return [
        PolicyDocument(
            page_content=chunk,
            metadata={"source": DOCX_DATA_PATH.name, "chunk_index": index},
        )
        for index, chunk in enumerate(chunks)
    ]
