"""
Monkey-patching for 12 LLM frameworks.
Auto-detects installed packages; silently skips missing ones.
Each patch wraps the framework's completion method with emit().
"""
from __future__ import annotations

import functools
import time
from typing import Any, Callable, Dict, Optional, Set

from token_governor.exceptions import PatchError
from token_governor.logging_config import get_logger

logger = get_logger("token_governor.patch")

_patched: Set[str] = set()
_originals: Dict[str, Any] = {}


def _get_governor() -> Any:
    from token_governor.governor import governor
    return governor


# ── Utility ───────────────────────────────────────────────────────────────────

def _extract_usage(response: Any) -> tuple[int, int]:
    """Best-effort token extraction from various SDK response shapes."""
    # OpenAI / Groq / Mistral
    if hasattr(response, "usage") and response.usage is not None:
        u = response.usage
        return (
            getattr(u, "prompt_tokens", 0) or getattr(u, "input_tokens", 0),
            getattr(u, "completion_tokens", 0) or getattr(u, "output_tokens", 0),
        )
    # Anthropic
    if hasattr(response, "usage"):
        u = response.usage
        return getattr(u, "input_tokens", 0), getattr(u, "output_tokens", 0)
    return 0, 0


def _make_sync_wrapper(
    original: Callable[..., Any],
    framework: str,
    model_extractor: Callable[..., str],
    task_type: str = "generation",
) -> Callable[..., Any]:
    @functools.wraps(original)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        response = original(*args, **kwargs)
        latency_ms = (time.perf_counter() - t0) * 1000
        try:
            in_tok, out_tok = _extract_usage(response)
            model = model_extractor(*args, **kwargs)
            _get_governor().emit(
                in_tokens=in_tok,
                out_tokens=out_tok,
                model=model,
                framework=framework,
                latency_ms=latency_ms,
                task_type=task_type,
            )
        except Exception as exc:
            logger.debug("emit_failed", framework=framework, error=str(exc))
        return response
    return wrapper


def _make_async_wrapper(
    original: Callable[..., Any],
    framework: str,
    model_extractor: Callable[..., str],
    task_type: str = "generation",
) -> Callable[..., Any]:
    @functools.wraps(original)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        response = await original(*args, **kwargs)
        latency_ms = (time.perf_counter() - t0) * 1000
        try:
            in_tok, out_tok = _extract_usage(response)
            model = model_extractor(*args, **kwargs)
            _get_governor().emit(
                in_tokens=in_tok,
                out_tokens=out_tok,
                model=model,
                framework=framework,
                latency_ms=latency_ms,
                task_type=task_type,
            )
        except Exception as exc:
            logger.debug("emit_failed_async", framework=framework, error=str(exc))
        return response
    return wrapper


# ── Per-framework patches ─────────────────────────────────────────────────────

def _patch_anthropic() -> None:
    try:
        import anthropic
    except ImportError:
        return

    client_cls = anthropic.Anthropic
    if hasattr(client_cls.messages, "_tg_patched"):
        return

    orig = client_cls.messages.__class__.create

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        return str(kwargs.get("model", "claude-sonnet-4-5"))

    client_cls.messages.__class__.create = _make_sync_wrapper(orig, "anthropic", _model)
    client_cls.messages.__class__.create._tg_patched = True  # type: ignore[attr-defined]

    # Async client
    try:
        async_cls = anthropic.AsyncAnthropic
        orig_async = async_cls.messages.__class__.create
        async_cls.messages.__class__.create = _make_async_wrapper(orig_async, "anthropic", _model)
    except AttributeError:
        pass

    _patched.add("anthropic")
    logger.info("patched", framework="anthropic")


def _patch_openai() -> None:
    try:
        import openai
    except ImportError:
        return

    try:
        orig = openai.resources.chat.completions.Completions.create

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return str(kwargs.get("model", "gpt-4o"))

        openai.resources.chat.completions.Completions.create = _make_sync_wrapper(
            orig, "openai", _model
        )

        # Async
        orig_async = openai.resources.chat.AsyncCompletions.create
        openai.resources.chat.AsyncCompletions.create = _make_async_wrapper(
            orig_async, "openai", _model
        )
    except AttributeError as exc:
        raise PatchError("openai", exc) from exc

    _patched.add("openai")
    logger.info("patched", framework="openai")


def _patch_langchain() -> None:
    try:
        from langchain_core.language_models.chat_models import BaseChatModel
    except ImportError:
        return

    if hasattr(BaseChatModel.invoke, "_tg_patched"):
        return

    orig_invoke = BaseChatModel.invoke

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        return getattr(self, "model_name", getattr(self, "model", "unknown"))

    wrapped = _make_sync_wrapper(orig_invoke, "langchain", _model)
    wrapped._tg_patched = True  # type: ignore[attr-defined]
    BaseChatModel.invoke = wrapped  # type: ignore[method-assign]

    _patched.add("langchain")
    logger.info("patched", framework="langchain")


def _patch_crewai() -> None:
    try:
        from crewai import Agent
    except ImportError:
        return

    if hasattr(Agent.execute_task, "_tg_patched"):
        return

    orig = Agent.execute_task

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        llm = getattr(self, "llm", None)
        return getattr(llm, "model_name", "unknown") if llm else "unknown"

    wrapped = _make_sync_wrapper(orig, "crewai", _model, task_type="tool")
    wrapped._tg_patched = True  # type: ignore[attr-defined]
    Agent.execute_task = wrapped  # type: ignore[method-assign]

    _patched.add("crewai")
    logger.info("patched", framework="crewai")


def _patch_llama_index() -> None:
    try:
        from llama_index.core.llms import LLM
    except ImportError:
        return

    if hasattr(LLM.complete, "_tg_patched"):
        return

    orig = LLM.complete

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        return getattr(self, "model", "unknown")

    wrapped = _make_sync_wrapper(orig, "llama_index", _model)
    wrapped._tg_patched = True  # type: ignore[attr-defined]
    LLM.complete = wrapped  # type: ignore[method-assign]

    _patched.add("llama_index")
    logger.info("patched", framework="llama_index")


def _patch_dspy() -> None:
    try:
        import dspy
    except ImportError:
        return

    try:
        orig = dspy.LM.__call__
        if hasattr(orig, "_tg_patched"):
            return

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return getattr(self, "model", "unknown")

        wrapped = _make_sync_wrapper(orig, "dspy", _model)
        wrapped._tg_patched = True  # type: ignore[attr-defined]
        dspy.LM.__call__ = wrapped  # type: ignore[method-assign]
        _patched.add("dspy")
        logger.info("patched", framework="dspy")
    except AttributeError:
        pass


def _patch_google() -> None:
    try:
        import google.generativeai as genai
    except ImportError:
        return

    try:
        orig = genai.GenerativeModel.generate_content

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return getattr(self, "model_name", "gemini-1.5-pro")

        genai.GenerativeModel.generate_content = _make_sync_wrapper(
            orig, "google", _model
        )
        _patched.add("google")
        logger.info("patched", framework="google")
    except AttributeError:
        pass


def _patch_groq() -> None:
    try:
        from groq import Groq
    except ImportError:
        return

    try:
        orig = Groq.chat.completions.__class__.create

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return str(kwargs.get("model", "llama3-70b-8192"))

        Groq.chat.completions.__class__.create = _make_sync_wrapper(orig, "groq", _model)
        _patched.add("groq")
        logger.info("patched", framework="groq")
    except AttributeError:
        pass


def _patch_mistral() -> None:
    try:
        from mistralai import Mistral
    except ImportError:
        return

    try:
        orig = Mistral.chat.complete

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return str(kwargs.get("model", "mistral-large-latest"))

        Mistral.chat.complete = _make_sync_wrapper(orig, "mistral", _model)
        _patched.add("mistral")
        logger.info("patched", framework="mistral")
    except AttributeError:
        pass


def _patch_autogen() -> None:
    try:
        from autogen import AssistantAgent
    except ImportError:
        return

    if hasattr(AssistantAgent.generate_reply, "_tg_patched"):
        return

    orig = AssistantAgent.generate_reply

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        cfg = getattr(self, "llm_config", {}) or {}
        cfgs = cfg.get("config_list", [{}])
        return str(cfgs[0].get("model", "gpt-4o")) if cfgs else "gpt-4o"

    wrapped = _make_sync_wrapper(orig, "autogen", _model)
    wrapped._tg_patched = True  # type: ignore[attr-defined]
    AssistantAgent.generate_reply = wrapped  # type: ignore[method-assign]

    _patched.add("autogen")
    logger.info("patched", framework="autogen")


def _patch_haystack() -> None:
    try:
        from haystack.components.generators import OpenAIGenerator
    except ImportError:
        return

    if hasattr(OpenAIGenerator.run, "_tg_patched"):
        return

    orig = OpenAIGenerator.run

    def _model(self: Any, *args: Any, **kwargs: Any) -> str:
        return getattr(self, "model", "gpt-4o-mini")

    wrapped = _make_sync_wrapper(orig, "haystack", _model)
    wrapped._tg_patched = True  # type: ignore[attr-defined]
    OpenAIGenerator.run = wrapped  # type: ignore[method-assign]

    _patched.add("haystack")
    logger.info("patched", framework="haystack")


def _patch_cohere() -> None:
    try:
        import cohere
    except ImportError:
        return

    try:
        orig = cohere.Client.chat

        def _model(self: Any, *args: Any, **kwargs: Any) -> str:
            return str(kwargs.get("model", "command-r-plus"))

        cohere.Client.chat = _make_sync_wrapper(orig, "cohere", _model)
        _patched.add("cohere")
        logger.info("patched", framework="cohere")
    except AttributeError:
        pass


# ── Public API ────────────────────────────────────────────────────────────────

_ALL_PATCHERS: list[Callable[[], None]] = [
    _patch_anthropic,
    _patch_openai,
    _patch_langchain,
    _patch_crewai,
    _patch_llama_index,
    _patch_dspy,
    _patch_google,
    _patch_groq,
    _patch_mistral,
    _patch_autogen,
    _patch_haystack,
    _patch_cohere,
]


def patch_all() -> Set[str]:
    """
    Patch all installed LLM frameworks.
    Returns set of successfully patched framework names.
    """
    for patcher in _ALL_PATCHERS:
        try:
            patcher()
        except PatchError as exc:
            logger.warning("patch_failed", framework=exc.framework, error=str(exc.cause))
        except Exception as exc:
            logger.warning("patch_unexpected_error", error=str(exc))
    return set(_patched)


def unpatch_all() -> None:
    """Restore original methods (useful in tests)."""
    for original_key, original_fn in _originals.items():
        parts = original_key.split(".")
        try:
            obj = __import__(parts[0])
            for part in parts[1:-1]:
                obj = getattr(obj, part)
            setattr(obj, parts[-1], original_fn)
        except Exception:
            pass
    _patched.clear()
    _originals.clear()
    logger.info("all_frameworks_unpatched")


def patched_frameworks() -> Set[str]:
    return set(_patched)
