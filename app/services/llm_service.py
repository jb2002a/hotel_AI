from __future__ import annotations

from functools import lru_cache
from typing import TypeVar

from openai import OpenAI
from pydantic import BaseModel

from app.config.config import LLM_MODEL, LLM_REASONING_EFFORT, LLM_TEMPERATURE

T = TypeVar("T", bound=BaseModel)


@lru_cache(maxsize=1)
def get_openai_client() -> OpenAI:
    """OpenAI 클라이언트를 지연 생성하여 캐싱한다."""
    return OpenAI()


def call_llm_structured(prompt: str, response_model: type[T]) -> T:
    """OpenAI Structured Outputs를 사용해 Pydantic 모델 인스턴스를 반환한다."""
    completion = get_openai_client().chat.completions.parse(
        model=LLM_MODEL,
        temperature=LLM_TEMPERATURE,
        reasoning_effort=LLM_REASONING_EFFORT,
        messages=[{"role": "user", "content": prompt}],
        response_format=response_model,
    )
    parsed = completion.choices[0].message.parsed
    if parsed is None:
        raise ValueError("LLM 응답을 구조화 스키마로 파싱하지 못했습니다.")
    return parsed


def call_llm_text(prompt: str) -> str:
    """OpenAI Chat Completions를 호출해 텍스트 응답을 반환한다."""
    completion = get_openai_client().chat.completions.create(
        model=LLM_MODEL,
        temperature=LLM_TEMPERATURE,
        reasoning_effort=LLM_REASONING_EFFORT,
        messages=[{"role": "user", "content": prompt}],
    )
    return completion.choices[0].message.content or ""
