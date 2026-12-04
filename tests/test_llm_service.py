"""Tests for OpenAI LLM service configuration and parameters."""

from unittest.mock import MagicMock, patch

from pydantic import BaseModel

from app.config import config
from app.services import llm_service


class _SampleResponse(BaseModel):
    answer: str


def test_default_llm_config():
    assert config.LLM_MODEL == "gpt-5.6-luna"
    assert config.LLM_TEMPERATURE == 0.0
    assert config.LLM_REASONING_EFFORT == "none"


def test_call_llm_structured_passes_model_temperature_and_reasoning_effort():
    parsed_instance = _SampleResponse(answer="ok")
    mock_completion = MagicMock()
    mock_completion.choices = [MagicMock(message=MagicMock(parsed=parsed_instance))]
    mock_client = MagicMock()
    mock_client.chat.completions.parse.return_value = mock_completion

    with patch.object(llm_service, "get_openai_client", return_value=mock_client):
        result = llm_service.call_llm_structured("hello", _SampleResponse)

    assert result == parsed_instance
    mock_client.chat.completions.parse.assert_called_once_with(
        model="gpt-5.6-luna",
        temperature=0.0,
        reasoning_effort="none",
        messages=[{"role": "user", "content": "hello"}],
        response_format=_SampleResponse,
    )


def test_call_llm_text_passes_model_temperature_and_reasoning_effort():
    mock_completion = MagicMock()
    mock_completion.choices = [MagicMock(message=MagicMock(content="reply"))]
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = mock_completion

    with patch.object(llm_service, "get_openai_client", return_value=mock_client):
        result = llm_service.call_llm_text("hello")

    assert result == "reply"
    mock_client.chat.completions.create.assert_called_once_with(
        model="gpt-5.6-luna",
        temperature=0.0,
        reasoning_effort="none",
        messages=[{"role": "user", "content": "hello"}],
    )
