"""Hosted embedding chain configuration: providers, credentials, timeouts."""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

MODEL = os.getenv("EMBED_MODEL_ID", "Qwen/Qwen3-Embedding-8B")
TIMEOUT = float(os.getenv("EMBED_HOSTED_TIMEOUT", "30.0"))
#: Same chain, same order as ContextCrypto's corpus embedder.
#:
#: WHY THIS MATCHES (2026-11-25): both systems embed into the SAME 4096-dim
#: collections, so a rung that exists in one and not the other is a defect, not a
#: preference. This list previously carried `deepinfra` (402 overdue invoices, and
#: its pinned URL is a bridge gateway with no listener) and `local` (:8004, the
#: RETIRED 4B/2560 lane whose model path no longer exists) — two rungs that could
#: only ever fail or emit the wrong dimensionality. ContextCrypto had already
#: retired both. Keep the two lists identical.
DEFAULT_ORDER = ("siliconflow", "openrouter", "openrouter2", "local8b")
LOCAL_TIMEOUT = float(os.getenv("EMBED_LOCAL_TIMEOUT", "180"))

#: Credential DIRECTORY, supplied by the deployment, never written in source.
#:
#: WHY (2026-11-25): the leak gate blocks our internal path-shape in published
#: files, and hard-coding credential locations here put that shape in every public
#: commit. The deployment owns the location; this module only names the FILES.
_SECRET_DIR = os.getenv("EMBED_SECRET_DIR", "")
_MODEL_DIR = os.getenv("EMBED_MODEL_DIR", "")


def _key_path(name: str, base: str = "") -> str:
    """A credential/model file path, or "" when the deployment did not supply one.

    Empty is not an error: the chain falls through to the next rung and finally
    to the environment variable, which is the supported override everywhere.
    """
    return f"{base.rstrip('/')}/{name}" if base else ""


#: provider -> (base url, model id, credential env var, credential file)
_PROVIDERS: dict[str, tuple[str, str, str, str]] = {
    "siliconflow": (
        "https://api.siliconflow.com/v1/embeddings",
        "Qwen/Qwen3-Embedding-8B",
        "SILICONFLOW_API_KEY",
        _key_path("siliconflow_api_key", _SECRET_DIR),
    ),
    "openrouter": (
        "https://openrouter.ai/api/v1/embeddings",
        "qwen/qwen3-embedding-8b",
        "OPENROUTER_API_KEY",
        # 2026-11-25 FIXED: this rung named the SAME file openrouter2 uses, so the
        # account-1 rung billed account 2 and there was no second account at all.
        # A 429 or exhausted balance took both out at once - the redundancy this
        # chain exists for. Account 1 has its own key file now.
        _key_path("openrouter_api_key", _SECRET_DIR),
    ),
    # 2026-11-19: this rung named `qwen3-embedding-8b` but pointed at the 0.6B
    # MEMORY lane, which serves 1024-dim vectors, so every fallback produced
    # `embedding_dim_mismatch got=1024 want=4096` and the vector was discarded.
    # Corpus collections are *_8b; this rung is the LOCAL 8B lane only, and the
    # old 4B lane is retired (its model path is gone).
    "local8b": (
        "http://127.0.0.1:8004/v1/embeddings",
        "Qwen3-Embedding-8B",
        "LLAMA_EMBED_KEY",
        _key_path("embed-lane.env", _MODEL_DIR),
    ),
    "openrouter2": (
        "https://openrouter.ai/api/v1/embeddings",
        "qwen/qwen3-embedding-8b",
        "OPENROUTER_BACKUP_API_KEY",
        _key_path("openrouter_account2_api_key", _SECRET_DIR),
    ),
}

_KEYS: dict[str, str] = {}
