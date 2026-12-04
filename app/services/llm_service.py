from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterator, TypeVar

from openai import OpenAI
from pydantic import BaseModel

from app.config.config import LLM_MODEL, LLM_REASONING_EFFORT, LLM_TEMPERATURE

T = TypeVar("T", bound=BaseModel)


@dataclass
class TokenUsageStats:
    """단일 실행 컨텍스트 내 LLM 토큰 사용량 누적기."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0

    def add(self, usage: object | None) -> None:
        self.llm_calls += 1
        if usage is None:
            return
        self.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
        self.completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
        self.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "llm_calls": self.llm_calls,
        }


_TOKEN_USAGE_CTX: ContextVar[TokenUsageStats | None] = ContextVar(
    "token_usage_ctx", default=None
)


@contextmanager
def track_token_usage() -> Iterator[TokenUsageStats]:
    """컨텍스트 내 LLM 호출의 토큰 사용량을 수집한다."""
    stats = TokenUsageStats()
    token = _TOKEN_USAGE_CTX.set(stats)
    try:
        yield stats
    finally:
        _TOKEN_USAGE_CTX.reset(token)


def _record_usage(completion: object) -> None:
    stats = _TOKEN_USAGE_CTX.get()
    if stats is not None:
        stats.add(getattr(completion, "usage", None))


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
    _record_usage(completion)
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
    _record_usage(completion)
    return completion.choices[0].message.content or ""
