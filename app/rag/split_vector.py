import asyncio
import re

from app.schemas.workflow_state import PolicyDocument
from app.services.vector_store_service import get_vector_store_from_chroma

_HEADER_RE = re.compile(r"^(#{1,3})\s+(.*)$")
_HEADER_KEYS = {1: "Header 1", 2: "Header 2", 3: "Header 3"}


def _split_markdown_by_headers(markdown_text: str) -> list[PolicyDocument]:
    """마크다운 텍스트를 #, ##, ### 헤더 기준으로 PolicyDocument 리스트로 분할한다."""
    documents: list[PolicyDocument] = []
    current_headers: dict[str, str] = {}
    current_lines: list[str] = []

    def _flush() -> None:
        content = "\n".join(current_lines).strip()
        if not content:
            return
        metadata = dict(current_headers) if current_headers else {"source": "markdown"}
        documents.append(PolicyDocument(page_content=content, metadata=metadata))

    for line in markdown_text.splitlines():
        match = _HEADER_RE.match(line.strip())
        if match:
            _flush()
            current_lines = [line]
            level = len(match.group(1))
            title = match.group(2).strip()
            for lvl in range(level, 4):
                current_headers.pop(_HEADER_KEYS[lvl], None)
            current_headers[_HEADER_KEYS[level]] = title
        else:
            current_lines.append(line)

    _flush()
    return documents


async def split_markdown_document() -> list[PolicyDocument]:
    from app.rag.parsing import parsing_pipeline

    markdown_document = await parsing_pipeline()
    return _split_markdown_by_headers(markdown_document)


def save_chunks_to_chroma(documents: list[PolicyDocument]) -> None:
    vector_store = get_vector_store_from_chroma()
    # WARINING!!! -> 현재 임시용으로 매번 컬렉션을 리셋함, 실사용에서는 해제
    vector_store.reset_collection()
    vector_store.add_documents(documents=documents)
    print(f"Saved Done, Total saved nodes: {vector_store.count()}")


async def split_and_save_pipeline() -> None:
    documents = await split_markdown_document()
    save_chunks_to_chroma(documents)


if __name__ == "__main__":
    # python -m app.rag.split_vector
    asyncio.run(split_and_save_pipeline())
