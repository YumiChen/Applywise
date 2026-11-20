import pytest
from pydantic import SecretStr

from app.config import Settings
from app.services.llm_service import (
    LLMNotConfiguredError,
    LLMTask,
    ModelSpec,
    _validate,
    api_key_for,
    build_chat_model,
    parse_model_spec,
    resolve_model_spec,
    task_status,
)


def settings(**kw) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(app_secret="x", **kw)


@pytest.mark.parametrize(
    ("value", "default", "expected"),
    [
        ("gpt-4.1-mini", "openai", ModelSpec("openai", "gpt-4.1-mini")),
        ("anthropic:claude-sonnet-5-5", "openai", ModelSpec("anthropic", "claude-sonnet-5-5")),
        ("google:gemini-2.5-flash", "openai", ModelSpec("google_genai", "gemini-2.5-flash")),
        # Ollama-style names contain colons that are NOT provider prefixes.
        ("llama3.1:8b", "openai", ModelSpec("openai", "llama3.1:8b")),
        ("claude-haiku-5-5", "anthropic", ModelSpec("anthropic", "claude-haiku-5-5")),
    ],
)
def test_parse_model_spec(value: str, default: str, expected: ModelSpec) -> None:
    assert parse_model_spec(value, default) == expected


def test_per_task_override_and_fallback() -> None:
    s = settings(
        llm_model="gpt-4.1-mini", llm_model_resume_extraction="anthropic:claude-sonnet-5-5"
    )
    assert resolve_model_spec(s, LLMTask.RESUME_EXTRACTION) == ModelSpec(
        "anthropic", "claude-sonnet-5-5"
    )
    assert resolve_model_spec(s, LLMTask.MATCH_SCORING) == ModelSpec("openai", "gpt-4.1-mini")
    assert resolve_model_spec(settings(), LLMTask.MATCH_SCORING) is None


def test_api_key_precedence() -> None:
    s = settings(llm_api_key=SecretStr("generic"), anthropic_api_key=SecretStr("ant"))
    assert api_key_for(s, "anthropic") == "ant"
    assert api_key_for(s, "openai") == "generic"
    assert api_key_for(settings(), "openai") is None


def test_missing_key_and_unsupported_provider() -> None:
    with pytest.raises(LLMNotConfiguredError, match="No API key"):
        _validate(settings(), ModelSpec("openai", "gpt-4.1-mini"))
    with pytest.raises(LLMNotConfiguredError, match="Unsupported"):
        _validate(settings(llm_api_key=SecretStr("k")), ModelSpec("cohere", "x"))


def test_openai_compatible_endpoint_without_key() -> None:
    s = settings(llm_model="llama3.1:8b", llm_base_url="http://ollama:11434/v1")
    model = build_chat_model(s, resolve_model_spec(s, LLMTask.RESUME_EXTRACTION))  # type: ignore[arg-type]
    assert type(model).__name__ == "ChatOpenAI"
    assert model.openai_api_base == "http://ollama:11434/v1"  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("spec", "cls"),
    [
        ("openai:gpt-4.1-mini", "ChatOpenAI"),
        ("anthropic:claude-sonnet-5-5", "ChatAnthropic"),
        ("google_genai:gemini-2.5-flash", "ChatGoogleGenerativeAI"),
    ],
)
def test_builds_each_provider_offline(spec: str, cls: str) -> None:
    s = settings(llm_model=spec, llm_api_key=SecretStr("k"))
    model = build_chat_model(s, resolve_model_spec(s, LLMTask.RESUME_EXTRACTION))  # type: ignore[arg-type]
    assert type(model).__name__ == cls


def test_task_status_reports_without_secrets() -> None:
    s = settings(
        llm_model="gpt-4.1-mini",
        openai_api_key=SecretStr("sk-very-secret"),
        llm_model_resume_tailoring="anthropic:claude-sonnet-5-5",
    )
    status = task_status(s)
    assert status["resume_extraction"] == {"enabled": True, "model": "openai:gpt-4.1-mini"}
    assert status["resume_tailoring"]["enabled"] is False  # no Anthropic key
    assert "sk-very-secret" not in repr(status)


def test_empty_env_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # docker compose passes `${LLM_MODEL:-}` through as an empty string.
    for var in ("LLM_MODEL", "LLM_BASE_URL", "OPENAI_API_KEY", "LLM_MODEL_RESUME_EXTRACTION"):
        monkeypatch.setenv(var, "")
    s = Settings(_env_file=None, app_secret="x" * 32)  # type: ignore[call-arg]
    assert s.llm_model is None
    assert s.llm_base_url is None
    assert s.openai_api_key is None
    status = task_status(s)
    assert status["resume_extraction"]["enabled"] is False
