"""Relevance between the user's profile text and job texts, calibrated to 0–1.

Two interchangeable backends:

* TF-IDF cosine (default, no external calls), with IDF computed over the jobs being scored.
* Embeddings from the configured ``EMBEDDING_MODEL`` (any provider, cached per job in
  ``job_embeddings``) when set. Falls back to TF-IDF if the provider fails.

Raw cosine values differ a lot between backends, so each is mapped onto 0–1 with its own
calibration range.
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.embeddings import Embeddings

from app.config import Settings
from app.logging import get_logger
from app.services.job_text import normalize
from app.services.llm_service import LLMNotConfiguredError, ModelSpec, api_key_for, parse_model_spec

log = get_logger(__name__)

_WORD = re.compile(r"[a-z][a-z0-9+#]{2,}")
_STOP = frozenset(
    """the and for with you your our are will this that from have has been not but can all
    any who their they them its into about over more such other than then also may must
    able work working team teams role job position company including include within across
    per using use used new year years experience skills strong good great well based
    und der die das mit für les des pour une avec""".split()
)
# cosine -> 0..1 calibration ranges (below lo = 0, above hi = 1)
# Measured on real listings vs. a typical resume: median cosine ~0.02, p90 ~0.05, p99 ~0.08.
TFIDF_RANGE = (0.01, 0.10)
EMBEDDING_RANGE = (0.45, 0.80)


def _terms(text: str) -> list[str]:
    return [t for t in _WORD.findall(normalize(text)) if t not in _STOP]


def _calibrate(cos: float, lo_hi: tuple[float, float]) -> float:
    lo, hi = lo_hi
    return max(0.0, min(1.0, (cos - lo) / (hi - lo)))


def tfidf_similarities(profile_text: str, job_texts: Sequence[str]) -> list[float]:
    docs = [Counter(_terms(t)) for t in job_texts]
    query = Counter(_terms(profile_text))
    n = len(docs) + 1
    df: Counter[str] = Counter()
    for d in [query, *docs]:
        df.update(d.keys())
    idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}

    def vec(c: Counter[str]) -> dict[str, float]:
        v = {t: (1 + math.log(f)) * idf[t] for t, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    q = vec(query)
    out = []
    for d in docs:
        dv = vec(d)
        cos = sum(w * dv.get(t, 0.0) for t, w in q.items())
        out.append(_calibrate(cos, TFIDF_RANGE))
    return out


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def embedding_similarities(
    profile_vec: Sequence[float], job_vecs: Sequence[Sequence[float]]
) -> list[float]:
    return [_calibrate(cosine(profile_vec, v), EMBEDDING_RANGE) for v in job_vecs]


# --- embeddings provider --------------------------------------------------------------------
def embedding_spec(settings: Settings) -> ModelSpec | None:
    if not settings.embedding_model:
        return None
    return parse_model_spec(settings.embedding_model, settings.llm_provider)


def build_embeddings(settings: Settings, spec: ModelSpec) -> Embeddings:
    key = api_key_for(settings, spec.provider)
    if spec.provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        if not key and not settings.llm_base_url:
            raise LLMNotConfiguredError("No API key configured for embeddings.")
        kwargs: dict[str, Any] = {"model": spec.model, "api_key": key or "not-needed"}
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
            # Non-OpenAI servers (Ollama, vLLM…) expect raw strings, not tiktoken ids.
            kwargs["check_embedding_ctx_length"] = False
        return OpenAIEmbeddings(**kwargs)
    if spec.provider == "google_genai":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        if not key:
            raise LLMNotConfiguredError("No API key configured for embeddings.")
        return GoogleGenerativeAIEmbeddings(model=spec.model, google_api_key=key)  # type: ignore[arg-type]
    raise LLMNotConfiguredError(
        f"Provider '{spec.provider}' has no embeddings API here; use openai (incl. "
        "OpenAI-compatible servers via LLM_BASE_URL) or google_genai."
    )


EmbeddingsFactory = Callable[[Settings, ModelSpec], Embeddings]
# Tests replace this.
embeddings_factory: EmbeddingsFactory = build_embeddings


def job_embedding_text(title: str, company: str | None, description: str | None) -> str:
    return f"{title}\n{company or ''}\n{(description or '')[:3000]}"
