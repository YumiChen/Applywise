"""Provider-agnostic LLM access.

Operators pick providers and models per task through configuration (``.env`` locally, the
backend ConfigMap + ``llm-api-credentials`` Secret in Kubernetes):

    LLM_PROVIDER=openai                       # default provider for unprefixed model names
    LLM_MODEL=gpt-4.1-mini                    # default model for every task
    LLM_MODEL_RESUME_EXTRACTION=anthropic:claude-sonnet-5-5   # optional per-task override
    LLM_BASE_URL=http://ollama:11434/v1       # optional OpenAI-compatible endpoint

The LLM does language work (structuring, drafting) and, optionally, acts as the decision model
that rates how well a job description fits the candidate (match_scoring.py). Validation and the
rule-based parts of scoring never depend on it, and every output that becomes user data is shown
to the user for review first.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models.llm_run import LLMRun

log = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

# Providers whose LangChain integration packages are installed in the image.
SUPPORTED_PROVIDERS = frozenset({"openai", "anthropic", "google_genai"})
_PROVIDER_ALIASES = {"google": "google_genai", "gemini": "google_genai", "claude": "anthropic"}


class LLMTask(StrEnum):
    RESUME_EXTRACTION = "resume_extraction"
    MATCH_SCORING = "match_scoring"
    RESUME_TAILORING = "resume_tailoring"
    QUESTION_ANSWERING = "question_answering"
    COVER_LETTER = "cover_letter"
    JOB_EXTRACTION = "job_extraction"


class LLMNotConfiguredError(Exception):
    """No model (or no credentials) configured for the requested task."""


class LLMCallError(Exception):
    """The provider call failed or returned unusable output. Message is safe to show users."""


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_model_spec(value: str, default_provider: str) -> ModelSpec:
    """Parse ``"model"`` or ``"provider:model"``.

    Only a *known* provider prefix is treated as one, so model names that contain colons
    (e.g. Ollama's ``llama3.1:8b``) are preserved.
    """
    value = value.strip()
    prefix, sep, rest = value.partition(":")
    candidate = _PROVIDER_ALIASES.get(prefix.lower(), prefix.lower())
    if sep and candidate in SUPPORTED_PROVIDERS and rest:
        return ModelSpec(candidate, rest.strip())
    default = _PROVIDER_ALIASES.get(default_provider.lower(), default_provider.lower())
    return ModelSpec(default, value)


def resolve_model_spec(settings: Settings, task: LLMTask) -> ModelSpec | None:
    override = getattr(settings, f"llm_model_{task.value}", None)
    raw = override or settings.llm_model
    if not raw:
        return None
    return parse_model_spec(raw, settings.llm_provider)


def api_key_for(settings: Settings, provider: str) -> str | None:
    specific = {
        "openai": settings.openai_api_key,
        "anthropic": settings.anthropic_api_key,
        "google_genai": settings.google_api_key,
    }.get(provider)
    secret = specific or settings.llm_api_key
    return secret.get_secret_value() if secret else None


def _validate(settings: Settings, spec: ModelSpec) -> str | None:
    """Return the API key to use, or raise if the spec can't work."""
    if spec.provider not in SUPPORTED_PROVIDERS:
        raise LLMNotConfiguredError(
            f"Unsupported LLM provider '{spec.provider}'. Use one of "
            f"{sorted(SUPPORTED_PROVIDERS)}, or 'openai' with LLM_BASE_URL for "
            "OpenAI-compatible APIs."
        )
    key = api_key_for(settings, spec.provider)
    # Self-hosted OpenAI-compatible servers (e.g. Ollama) may not need a key.
    if not key and not (spec.provider == "openai" and settings.llm_base_url):
        raise LLMNotConfiguredError(f"No API key configured for provider '{spec.provider}'.")
    return key


def build_chat_model(settings: Settings, spec: ModelSpec) -> BaseChatModel:
    from langchain.chat_models import init_chat_model

    key = _validate(settings, spec)
    kwargs: dict[str, Any] = {
        "temperature": settings.llm_temperature,
        "timeout": settings.llm_timeout_s,
        "max_retries": settings.llm_max_retries,
    }
    if spec.provider == "openai":
        kwargs["api_key"] = key or "not-needed"
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
    else:
        kwargs["api_key"] = key
    return init_chat_model(spec.model, model_provider=spec.provider, **kwargs)  # type: ignore[return-value]


ChatModelFactory = Callable[[Settings, ModelSpec], BaseChatModel]
# Tests replace this to inject fake models; production always uses build_chat_model.
chat_model_factory: ChatModelFactory = build_chat_model


def task_status(settings: Settings) -> dict[str, dict[str, Any]]:
    """Which AI tasks are usable, and with which model. Contains no secrets."""
    out: dict[str, dict[str, Any]] = {}
    for task in LLMTask:
        spec = resolve_model_spec(settings, task)
        entry: dict[str, Any] = {"enabled": False, "model": str(spec) if spec else None}
        if spec:
            try:
                _validate(settings, spec)
                entry["enabled"] = True
            except LLMNotConfiguredError as exc:
                entry["reason"] = str(exc)
        else:
            entry["reason"] = "No model configured (set LLM_MODEL)."
        out[task.value] = entry
    return out


class LLMService:
    def __init__(self, settings: Settings, db: AsyncSession) -> None:
        self.settings = settings
        self.db = db

    def is_enabled(self, task: LLMTask) -> bool:
        return bool(task_status(self.settings)[task.value]["enabled"])

    async def structured_output(
        self,
        *,
        task: LLMTask,
        schema: type[T],
        system_prompt: str,
        user_prompt: str,
        prompt_version: str,
        user_id: uuid.UUID | None,
    ) -> T:
        """Run a structured-output call and record execution metadata (never the content)."""
        spec = resolve_model_spec(self.settings, task)
        if spec is None:
            raise LLMNotConfiguredError("No model configured (set LLM_MODEL).")
        model = chat_model_factory(self.settings, spec)

        run = LLMRun(
            user_id=user_id,
            task=task.value,
            prompt_version=prompt_version,
            provider=spec.provider,
            model=spec.model,
            status="started",
        )
        started = time.monotonic()
        try:
            runnable = model.with_structured_output(schema, include_raw=True)
            result = await runnable.ainvoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
            )
            if not isinstance(result, dict):
                result = {"parsed": result, "raw": None, "parsing_error": None}
            parsed = result.get("parsed")
            if result.get("parsing_error") or parsed is None:
                raise LLMCallError("The AI model returned output that could not be understood.")
            if isinstance(parsed, dict):
                parsed = schema.model_validate(parsed)
            usage = getattr(result.get("raw"), "usage_metadata", None) or {}
            run.input_tokens = usage.get("input_tokens")
            run.output_tokens = usage.get("output_tokens")
            run.status = "succeeded"
            return parsed  # type: ignore[return-value]
        except LLMCallError as exc:
            run.status = "failed"
            run.error_type = "invalid_output"
            raise exc
        except Exception as exc:
            run.status = "failed"
            run.error_type = type(exc).__name__[:64]
            log.warning("llm_call_failed", task=task.value, model=str(spec), error=run.error_type)
            raise LLMCallError("The AI provider request failed. Please try again later.") from exc
        finally:
            run.latency_ms = int((time.monotonic() - started) * 1000)
            self.db.add(run)
            await self.db.flush()
