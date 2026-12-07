"""Shared helpers for Groq-backed procurement FastMCP specialist servers."""

import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol

import httpx
from groq import Groq, GroqError, RateLimitError
from pydantic import ValidationError

from kaya_procurement.metrics import estimate_cost_usd
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD, AgentResult, Finding, RunMetrics, Source

PROVIDER_NAME = "groq"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)
EXPECTED_RUN_ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    GroqError,
    httpx.HTTPError,
    ValidationError,
    json.JSONDecodeError,
)

_STANDARD_TOKEN_RE = re.compile(r"\b(?:[A-Za-z]+\d+(?:\.\d+){1,}|\d+(?:\.\d+){2,})\b")


class TruncatedOutputError(ValueError):
    """Raised when an LLM response is truncated due to token limits."""


class ChatClient(Protocol):
    """Minimal structural interface for chat completion clients."""

    chat: Any


class SharedTPMLimiter:
    """Thread-safe sliding-window token-per-minute limiter shared across specialists."""

    def __init__(self, default_tpm: int = 7000) -> None:
        self._default_tpm = default_tpm
        self._lock = threading.Lock()
        self._windows: dict[str, deque[tuple[float, int]]] = defaultdict(deque)

    def _limit(self) -> int:
        return int(os.getenv("GROQ_TPM_LIMIT", str(self._default_tpm)))

    def wait_if_needed(self, model: str, est_tokens: int) -> None:
        """Sleep until estimated tokens fit within the 60s per-model TPM budget."""
        limit = self._limit()
        if limit <= 0:
            return
        while True:
            with self._lock:
                now = time.monotonic()
                q = self._windows[model]
                while q and now - q[0][0] >= 60.0:
                    q.popleft()
                used = sum(tok for _, tok in q)
                if used + est_tokens <= limit or not q:
                    return
                wait_s = max(0.05, 60.0 - (now - q[0][0]) + 0.05)
            time.sleep(min(wait_s, 15.0))

    def record(self, model: str, total_tokens: int) -> None:
        """Record actual token consumption for a model."""
        if total_tokens <= 0:
            return
        with self._lock:
            now = time.monotonic()
            q = self._windows[model]
            while q and now - q[0][0] >= 60.0:
                q.popleft()
            q.append((now, total_tokens))


TPM_LIMITER = SharedTPMLimiter()


def _normalize_whitespace(text: str) -> str:
    """Collapse all whitespace runs to single spaces and lowercase for comparison."""
    return " ".join(text.split()).lower()


def _to_decimal(token: str) -> Decimal | None:
    """Convert a numeric string to Decimal for exact value comparison (0.560 == 0.56)."""
    try:
        return Decimal(token)
    except InvalidOperation:
        return None


def _extract_standard_tokens(text: str) -> set[str]:
    """Extract whole standard designations such as C57.12.28 or C37.20.1."""
    return {m.group(0).lower() for m in _STANDARD_TOKEN_RE.finditer(text)}


def _extract_grounding_decimals(text: str) -> set[Decimal]:
    """Extract dollar amounts and significant numbers as normalized Decimals."""
    without_ids = re.sub(r"\b(?:REQ|BID|SCH)-\d+\b|\bL\d+\b", " ", text)
    without_stds = _STANDARD_TOKEN_RE.sub(" ", without_ids)
    cleaned = re.sub(r"(?<=\d),(?=\d)", "", without_stds)

    decimals: set[Decimal] = set()
    for n in re.findall(r"\$\s*(\d+(?:\.\d+)?)", cleaned):
        d = _to_decimal(n)
        if d is not None:
            decimals.add(d)
    for n in re.findall(r"(?<![A-Za-z\d.])(\d+(?:\.\d+)?)(?!\d)", cleaned):
        if "." in n or len(n.split(".")[0]) >= 2:
            d = _to_decimal(n)
            if d is not None:
                decimals.add(d)
    return decimals


def has_ungrounded_numbers(
    text: str,
    corpus: str,
    extra_allowed: set[str] | None = None,
) -> bool:
    """Return True if text contains standards, prices, or numbers absent from corpus."""
    text_stds = _extract_standard_tokens(text)
    if text_stds:
        corpus_lower = corpus.lower()
        if any(std not in corpus_lower for std in text_stds):
            return True

    text_nums = _extract_grounding_decimals(text)
    if not text_nums:
        return False

    corpus_without_stds = _STANDARD_TOKEN_RE.sub(" ", corpus)
    cleaned_corpus = re.sub(r"(?<=\d),(?=\d)", "", corpus_without_stds)
    corpus_nums: set[Decimal] = set()
    for n in re.findall(r"\d+(?:\.\d+)?", cleaned_corpus):
        d = _to_decimal(n)
        if d is not None:
            corpus_nums.add(d)

    if extra_allowed:
        for n in extra_allowed:
            d = _to_decimal(re.sub(r"(?<=\d),(?=\d)", "", str(n)))
            if d is not None:
                corpus_nums.add(d)

    return not text_nums.issubset(corpus_nums)


def is_vendor_grounded(vendor: str, corpus: str) -> bool:
    """Return True if a vendor name appears in the source corpus (case/space-normalized)."""
    norm_vendor = _normalize_whitespace(vendor)
    if not norm_vendor or norm_vendor == "all":
        return True
    return norm_vendor in _normalize_whitespace(corpus)


def load_document(path: Path) -> tuple[str, str]:
    """Read a non-empty UTF-8 document and return (raw_text, line_indexed_text)."""
    if path.suffix.lower() == ".pdf":
        raise ValueError(f"Malformed or unsupported PDF document: {path.name}")
    try:
        raw_text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Malformed or unreadable UTF-8 document: {path.name}") from exc
    if not raw_text.strip():
        raise ValueError(f"Document is empty: {path.name}")
    lines = raw_text.splitlines()
    indexed = "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))
    return raw_text, indexed


def load_indexed_document(path: Path) -> str:
    """Read a UTF-8 document and prefix each line with its 1-based line number."""
    _, indexed = load_document(path)
    return indexed


def load_spec_and_bids(
    spec_path: str,
    bid_paths: list[str],
) -> tuple[Path, str, list[tuple[str, str]], dict[str, str]]:
    """Validate and load a specification and non-empty list of vendor bid documents."""
    spec_file = Path(spec_path)
    if not spec_file.is_file():
        raise FileNotFoundError(f"Specification file not found: {spec_path}")
    if not bid_paths:
        raise ValueError("At least one bid_path is required.")

    spec_raw, spec_indexed = load_document(spec_file)
    doc_texts: dict[str, str] = {spec_file.name: spec_raw}
    bids_indexed: list[tuple[str, str]] = []
    for bp in bid_paths:
        bid_file = Path(bp)
        if not bid_file.is_file():
            raise FileNotFoundError(f"Bid file not found: {bp}")
        bid_raw, bid_indexed = load_document(bid_file)
        doc_texts[bid_file.name] = bid_raw
        bids_indexed.append((bid_file.name, bid_indexed))
    return spec_file, spec_indexed, bids_indexed, doc_texts


def format_bid_blocks(bids_indexed: list[tuple[str, str]]) -> str:
    """Format indexed bid documents for inclusion in a specialist user prompt."""
    return "\n\n".join(
        f"Vendor Bid Document ({name}):\n---\n{content}\n---"
        for name, content in bids_indexed
    )


def verify_quote(quote: str | None, corpus: str) -> bool:
    """Return True if quote is empty or appears in corpus (whitespace-normalized)."""
    if not quote or not quote.strip():
        return True
    return _normalize_whitespace(quote) in _normalize_whitespace(corpus)


def format_prior_result(prior_result: AgentResult[Any] | dict[str, Any] | str | None) -> str | None:
    """Serialize a compact summary of a previous specialist's AgentResult for prompt context."""
    if prior_result is None:
        return None
    if isinstance(prior_result, str):
        return prior_result
    if isinstance(prior_result, AgentResult):
        compact = {
            "specialist": prior_result.specialist,
            "review_status": prior_result.review_status,
            "confidence": prior_result.confidence,
            "findings": [
                {"id": f.id, "status": f.status, "summary": f.summary}
                for f in prior_result.findings
            ],
            "data": prior_result.data.model_dump() if hasattr(prior_result.data, "model_dump") else prior_result.data,
        }
        return json.dumps(compact)
    if isinstance(prior_result, dict):
        return json.dumps(prior_result)
    raise ValueError("Prior specialist result must be an AgentResult, dict, or string.")


def get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def _parse_retry_after_seconds(exc: Exception) -> float | None:
    """Extract retry-after delay in seconds from HTTP headers or Groq error message."""
    resp = getattr(exc, "response", None)
    if resp is not None:
        header_val = getattr(resp, "headers", {}).get("retry-after")
        if header_val:
            try:
                return max(0.1, float(header_val))
            except ValueError:
                pass
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s)", str(exc), re.IGNORECASE)
    if match:
        val = float(match.group(1))
        return max(0.1, val / 1000.0 if match.group(2).lower() == "ms" else val)
    return None


def _call_gemini_json(
    messages: list[dict[str, str]],
    state: dict[str, float | int | str],
    gemini_api_key: str,
) -> str:
    """Fallback to Gemini REST API (temperature=0.0, JSON output) when Groq fails."""
    gemini_model = os.getenv("GEMINI_FALLBACK_MODEL", DEFAULT_GEMINI_MODEL)
    timeout_s = float(os.getenv("GROQ_TIMEOUT_SECONDS", "30.0"))
    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    user_parts = [m["content"] for m in messages if m.get("role") != "system"]
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": "\n\n".join(user_parts)}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent"
    resp = httpx.post(
        url,
        params={"key": gemini_api_key},
        json=payload,
        timeout=timeout_s,
    )
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini response contained no candidates.")
    candidate = candidates[0]
    if candidate.get("finishReason") == "MAX_TOKENS":
        raise TruncatedOutputError("Gemini output truncated (finishReason=MAX_TOKENS).")

    usage = data.get("usageMetadata") or {}
    in_tok = int(usage.get("promptTokenCount") or 0)
    out_tok = int(usage.get("candidatesTokenCount") or 0)
    state["provider"] = "gemini"
    state["model"] = gemini_model
    state["input_tokens"] = int(state.get("input_tokens", 0)) + in_tok
    state["output_tokens"] = int(state.get("output_tokens", 0)) + out_tok

    parts = (candidate.get("content") or {}).get("parts") or []
    return "".join(str(p.get("text") or "") for p in parts) or "{}"


def _invoke_chat_completion(
    chat_client: ChatClient,
    model_name: str,
    messages: list[dict[str, str]],
    state: dict[str, float | int | str],
    timeout_s: float,
    *,
    record_tpm: bool = False,
) -> str:
    """Execute one JSON-mode chat completion, check truncation, and record token usage."""
    response = chat_client.chat.completions.create(
        model=model_name,
        messages=messages,
        temperature=0.0,
        response_format={"type": "json_object"},
        timeout=timeout_s,
    )
    if not getattr(response, "choices", None):
        raise ValueError("LLM response contained no choices.")
    choice = response.choices[0]
    if getattr(choice, "finish_reason", None) == "length":
        raise TruncatedOutputError("LLM output truncated (finish_reason=length).")
    if response.usage is not None:
        in_tok = int(response.usage.prompt_tokens or 0)
        out_tok = int(response.usage.completion_tokens or 0)
        state["input_tokens"] = int(state.get("input_tokens", 0)) + in_tok
        state["output_tokens"] = int(state.get("output_tokens", 0)) + out_tok
        if record_tpm:
            TPM_LIMITER.record(model_name, in_tok + out_tok)
    return choice.message.content or "{}"


def call_groq_json(
    model_name: str,
    messages: list[dict[str, str]],
    state: dict[str, float | int | str],
    client: ChatClient | None = None,
) -> str:
    """Invoke Groq JSON-mode chat completion with TPM limiting, retry-after, and Gemini fallback."""
    timeout_s = float(os.getenv("GROQ_TIMEOUT_SECONDS", "30.0"))
    est_tokens = sum(len(m.get("content", "")) for m in messages) // 4 + 800

    if client is not None:
        return _invoke_chat_completion(client, model_name, messages, state, timeout_s)

    gemini_key = os.getenv("GEMINI_API_KEY")
    if not os.getenv("GROQ_API_KEY"):
        if gemini_key:
            return _call_gemini_json(messages, state, gemini_key)
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")

    groq_client = get_groq_client()
    last_exc: Exception | None = None
    for attempt in range(2):
        TPM_LIMITER.wait_if_needed(model_name, est_tokens)
        try:
            return _invoke_chat_completion(
                groq_client,
                model_name,
                messages,
                state,
                timeout_s,
                record_tpm=True,
            )
        except RateLimitError as exc:
            last_exc = exc
            if attempt == 0:
                delay = _parse_retry_after_seconds(exc) or 2.0
                time.sleep(min(delay + 0.2, 30.0))
                continue
        except (GroqError, httpx.HTTPError) as exc:
            last_exc = exc
            break

    if gemini_key:
        return _call_gemini_json(messages, state, gemini_key)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Groq completion failed without an exception.")


def parse_json_object(raw_content: str) -> dict[str, Any]:
    """Parse raw LLM output and ensure it is a JSON object (dict)."""
    payload = json.loads(raw_content)
    if not isinstance(payload, dict):
        raise ValueError("LLM response JSON must be a JSON object.")
    return payload


def _verify_sources(sources: list[Source], doc_texts: dict[str, str] | None) -> bool:
    """Return True if all cited documents exist and all quoted excerpts appear in them."""
    if doc_texts is None:
        return True
    for src in sources:
        doc_text = doc_texts.get(src.document)
        if doc_text is None:
            return False
        if src.excerpt and src.excerpt.strip():
            if _normalize_whitespace(src.excerpt) not in _normalize_whitespace(doc_text):
                return False
    return True


def parse_findings_list(
    raw_findings: object,
    valid_statuses: tuple[str, ...],
    default_prefix: str,
    required_docs: set[str] | None = None,
    doc_texts: dict[str, str] | None = None,
    extra_allowed_numbers: set[str] | None = None,
) -> list[Finding]:
    """Validate and normalize raw LLM finding dicts into Finding models."""
    if not isinstance(raw_findings, list):
        raise ValueError("LLM response JSON must contain a 'findings' list.")

    combined_corpus = "\n".join(doc_texts.values()) if doc_texts is not None else ""
    findings: list[Finding] = []
    for idx, item in enumerate(raw_findings, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Finding #{idx} must be a JSON object.")

        status_raw = str(item.get("status", "unclear")).strip().lower()
        status = status_raw if status_raw in valid_statuses else "unclear"
        summary = str(item.get("summary") or "No summary provided.")

        sources = [Source.model_validate(s) for s in (item.get("sources") or [])]
        missing_required_docs = bool(
            required_docs and not required_docs.issubset({s.document for s in sources})
        )
        quote_failed = not _verify_sources(sources, doc_texts)
        ungrounded_nums = bool(
            doc_texts is not None
            and has_ungrounded_numbers(summary, combined_corpus, extra_allowed=extra_allowed_numbers)
        )

        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0))))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Finding #{idx} has invalid confidence value.") from exc

        if quote_failed or ungrounded_nums:
            status = "unclear"
            confidence = min(confidence, UNCLEAR_CONFIDENCE_CAP)
        elif (status == "unclear" or missing_required_docs) and confidence >= CONFIDENCE_THRESHOLD:
            confidence = UNCLEAR_CONFIDENCE_CAP

        findings.append(
            Finding(
                id=str(item.get("id") or f"{default_prefix}-{idx:03d}"),
                category=str(item.get("category") or "General"),
                status=status,
                summary=summary,
                confidence=round(confidence, 4),
                sources=sources,
            )
        )
    return findings


def build_metrics(model_name: str, state: dict[str, float | int | str]) -> RunMetrics:
    """Build RunMetrics from a RunLogger.track state dict."""
    input_tokens = int(state["input_tokens"])
    output_tokens = int(state["output_tokens"])
    actual_model = str(state["model"])
    return RunMetrics(
        provider=str(state["provider"]),
        model=actual_model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost_usd(actual_model, input_tokens, output_tokens),
        latency_ms=float(state["latency_ms"]),
    )
