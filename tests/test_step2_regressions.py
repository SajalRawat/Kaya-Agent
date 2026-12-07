"""Regression tests for Step 2: truncation/coverage, Decimal/standard grounding, totals, and Gemini fallback."""

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from groq import GroqError

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD
from kaya_procurement.servers._common import (
    _parse_retry_after_seconds,
    call_groq_json,
    has_ungrounded_numbers,
)
from kaya_procurement.servers.bid_leveling import run_bid_leveling
from kaya_procurement.servers.spec_compliance import run_compliance_check


class SequenceClient:
    """Stub client returning a sequence of (content, finish_reason) tuples."""

    def __init__(self, responses: list[tuple[str, str | None]]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        content, finish_reason = self.responses.pop(0)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=content),
                    finish_reason=finish_reason,
                )
            ],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=60),
        )


def test_truncation_and_coverage_invariant_never_drops_requirements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated finish_reason=length on batch 2 preserves batch 1 and marks batch 2 'Not evaluated'."""
    monkeypatch.setenv("SPEC_COMPLIANCE_BATCH_SIZE", "2")
    spec = tmp_path / "spec.md"
    spec.write_text(
        "# Spec\n- Voltage: 480V\n- Bus: 3000 A\n- Rating: 65 kAIC\n- Enclosure: NEMA 3R\n",
        encoding="utf-8",
    )
    submittal = tmp_path / "submittal.md"
    submittal.write_text(
        "# Submittal\n- Voltage: 480V\n- Bus: 3000 A\n- Rating: 65 kAIC\n- Enclosure: NEMA 3R\n",
        encoding="utf-8",
    )
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    batch1_json = json.dumps(
        {
            "findings": [
                {
                    "id": "REQ-001",
                    "category": "Spec",
                    "status": "complies",
                    "summary": "Matches 480V.",
                    "confidence": 0.95,
                    "sources": [
                        {"document": "spec.md", "location": "L2", "excerpt": "480V"},
                        {"document": "submittal.md", "location": "L2", "excerpt": "480V"},
                    ],
                },
                {
                    "id": "REQ-002",
                    "category": "Spec",
                    "status": "complies",
                    "summary": "Matches 3000 A.",
                    "confidence": 0.95,
                    "sources": [
                        {"document": "spec.md", "location": "L3", "excerpt": "3000 A"},
                        {"document": "submittal.md", "location": "L3", "excerpt": "3000 A"},
                    ],
                },
            ]
        }
    )
    client = SequenceClient([(batch1_json, "stop"), ('{"findings": [{"id": "REQ-003"', "length")])

    res = run_compliance_check(str(spec), str(submittal), client=client, logger=logger)
    assert len(client.calls) == 2
    assert len(res.findings) == 4
    assert [f.id for f in res.findings] == ["REQ-001", "REQ-002", "REQ-003", "REQ-004"]
    assert res.findings[0].status == "complies"
    assert res.findings[1].status == "complies"
    assert res.findings[2].status == "unclear"
    assert res.findings[2].summary.startswith("Not evaluated:")
    assert res.findings[3].status == "unclear"
    assert res.findings[3].summary.startswith("Not evaluated:")
    assert res.review_status == "needs_human_review"
    assert res.confidence == 0.0
    assert res.data.error and "truncated" in res.data.error.lower()


def test_grounding_decimal_and_standard_designation_regressions() -> None:
    """Regressions for all 10 Run 1 flags: Decimal equality, whole standards, and negative checks."""
    transformer_corpus = "IEEE C57.12.00, IEEE C57.12.28, DOE 10 CFR Part 431. Price: $168,000."
    assert not has_ungrounded_numbers(
        "Vendor omits IEEE C57.12.28 and DOE 10 CFR Part 431.",
        transformer_corpus,
    )
    assert has_ungrounded_numbers(
        "Vendor omits IEEE C57.99.99.",
        transformer_corpus,
    )

    chiller_corpus = "Full load 0.560 kW/ton and 0.380 kW/ton IPLV. Bid: 0.615 and 0.425."
    assert not has_ungrounded_numbers(
        "0.615 kW/ton and 0.425 kW/ton exceed 0.560 kW/ton and 0.380 kW/ton.",
        chiller_corpus,
    )
    # Decimal equivalence: 0.56 == 0.560
    assert not has_ungrounded_numbers("Limit is 0.56 kW/ton and 0.38 IPLV.", chiller_corpus)
    # Truly invented decimal or price must still be flagged
    assert has_ungrounded_numbers("Limit is 0.750 kW/ton.", chiller_corpus)
    assert has_ungrounded_numbers("Estimated $5,000 adder.", chiller_corpus)
    assert has_ungrounded_numbers("Estimated $10,000 upgrade.", chiller_corpus)
    assert has_ungrounded_numbers("Normalized $198,200.", transformer_corpus)


def test_bid_leveling_code_computed_totals_and_unpriced_adders(tmp_path: Path) -> None:
    """Code computes leveled totals + formula; unquoted or estimated adders force needs_human_review."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- VFD\n- Marine Water Boxes\n- Witness Test\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text(
        "# Vendor A\n- Base Bid Price: $315,000 USD\n- VFD excluded (+$38,000)\n- Marine water boxes excluded (+$14,500)\n",
        encoding="utf-8",
    )
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    # Case 1: Sourced adders -> code computes $315,000 + $38,000 + $14,500 = $367,500
    sourced_payload = json.dumps(
        {
            "vendors": [
                {
                    "vendor": "Vendor A",
                    "base_price_usd": 315000,
                    "base_price_quote": "Base Bid Price: $315,000 USD",
                    "normalized_price_usd": 999999,  # wrong model arithmetic; must be overwritten!
                    "adders": [
                        {"description": "VFD", "amount_usd": 38000, "status": "priced", "quote": "+$38,000", "document": "bid_a.md"},
                        {"description": "Marine water boxes", "amount_usd": 14500, "status": "priced", "quote": "+$14,500", "document": "bid_a.md"},
                    ],
                    "exclusions": ["VFD (+$38,000)", "Marine water boxes (+$14,500)"],
                    "lead_time_weeks": 17,
                    "notes": "Priced adders only.",
                }
            ],
            "recommended_vendor": "Vendor A",
            "recommendation_rationale": "Only bidder.",
            "findings": [
                {
                    "id": "BID-001",
                    "category": "Normalized Pricing",
                    "status": "exclusion",
                    "summary": "Vendor A base $315,000 with $38,000 and $14,500 adders levels to $367,500.",
                    "confidence": 0.92,
                    "sources": [{"document": "bid_a.md", "location": "L2", "excerpt": "Base Bid Price: $315,000 USD"}],
                }
            ],
        }
    )
    res_ok = run_bid_leveling(
        str(spec), [str(bid_a)], client=SequenceClient([(sourced_payload, "stop")]), logger=logger
    )
    assert res_ok.data.vendors[0].normalized_price_usd == 367500.0
    assert res_ok.data.vendors[0].leveling_formula == "$315,000 + $38,000 + $14,500 = $367,500"
    assert res_ok.review_status == "approved"

    # Case 2: Unpriced adder -> needs_human_review
    unpriced_payload = json.dumps(
        {
            "vendors": [
                {
                    "vendor": "Vendor A",
                    "base_price_usd": 315000,
                    "adders": [
                        {"description": "Witness test", "amount_usd": None, "status": "unpriced", "quote": "excluded", "document": "bid_a.md"}
                    ],
                    "exclusions": ["Witness test (unpriced)"],
                    "lead_time_weeks": 17,
                    "notes": "",
                }
            ],
            "recommended_vendor": "Vendor A",
            "recommendation_rationale": "Needs pricing.",
            "findings": [
                {
                    "id": "BID-001",
                    "category": "Hidden Exclusion",
                    "status": "exclusion",
                    "summary": "Vendor A witness test is unpriced.",
                    "confidence": 0.90,
                    "sources": [{"document": "bid_a.md", "location": "L2", "excerpt": "Base Bid Price: $315,000 USD"}],
                }
            ],
        }
    )
    res_unpriced = run_bid_leveling(
        str(spec), [str(bid_a)], client=SequenceClient([(unpriced_payload, "stop")]), logger=logger
    )
    assert res_unpriced.data.vendors[0].has_unpriced_adders is True
    assert "unpriced" in res_unpriced.data.vendors[0].leveling_formula
    assert res_unpriced.confidence < CONFIDENCE_THRESHOLD
    assert res_unpriced.review_status == "needs_human_review"


def test_gemini_fallback_and_retry_after_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Groq failure falls back to Gemini when GEMINI_API_KEY is set; retry-after is parsed."""
    assert _parse_retry_after_seconds(Exception("Please try again in 345ms.")) == pytest.approx(0.345)
    assert _parse_retry_after_seconds(Exception("Please try again in 4.5s.")) == pytest.approx(4.5)

    monkeypatch.setenv("GROQ_API_KEY", "dummy-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini")

    class FailingGroq:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._fail))

        def _fail(self, **kwargs):
            raise GroqError("simulated groq outage")

    monkeypatch.setattr("kaya_procurement.servers._common.Groq", FailingGroq)

    captured_gemini: list[dict] = []

    def fake_httpx_post(url, params=None, json=None, timeout=None):
        captured_gemini.append({"url": url, "json": json})
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": '{"findings": []}'}]},
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 12},
            },
        )

    monkeypatch.setattr("kaya_procurement.servers._common.httpx.post", fake_httpx_post)

    state: dict[str, float | int | str] = {
        "provider": "groq",
        "model": "openai/gpt-oss-20b",
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0.0,
    }
    out = call_groq_json("openai/gpt-oss-20b", [{"role": "user", "content": "hi"}], state)
    assert out == '{"findings": []}'
    assert state["provider"] == "gemini"
    assert state["input_tokens"] == 50
    assert state["output_tokens"] == 12
    assert captured_gemini[0]["json"]["generationConfig"]["temperature"] == 0.0


def test_bid_leveling_verifies_quotes_and_free_text_fields(tmp_path: Path) -> None:
    """Fake adder quotes or invented numbers in notes/rationale force needs_human_review."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- VFD\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text("# Vendor A\n- Base Bid Price: $315,000 USD\n- VFD excluded (+$38,000)\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    # Fabricated quote on adder even though amount_usd happens to match
    bad_quote_payload = json.dumps(
        {
            "vendors": [
                {
                    "vendor": "Vendor A",
                    "base_price_usd": 315000,
                    "base_price_quote": "Base Bid Price: $315,000 USD",
                    "adders": [
                        {
                            "description": "VFD",
                            "amount_usd": 38000,
                            "status": "priced",
                            "quote": "THIS QUOTE DOES NOT EXIST",
                            "document": "bid_a.md",
                        }
                    ],
                    "exclusions": [],
                    "lead_time_weeks": None,
                    "notes": "",
                }
            ],
            "recommended_vendor": "Vendor A",
            "recommendation_rationale": "Lowest.",
            "findings": [
                {
                    "id": "BID-001",
                    "category": "Pricing",
                    "status": "aligned",
                    "summary": "Vendor A base $315,000.",
                    "confidence": 0.95,
                    "sources": [{"document": "bid_a.md", "location": "L2", "excerpt": "Base Bid Price: $315,000 USD"}],
                }
            ],
        }
    )
    res = run_bid_leveling(
        str(spec), [str(bid_a)], client=SequenceClient([(bad_quote_payload, "stop")]), logger=logger
    )
    assert res.data.vendors[0].adders[0].status == "unpriced"
    assert res.review_status == "needs_human_review"


def test_strict_id_match_does_not_relabel_hallucinated_req_id(tmp_path: Path) -> None:
    """A mismatched REQ-999 ID must not be silently relabeled to REQ-002."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- Voltage: 480V\n- Bus: 3000 A\n", encoding="utf-8")
    sub = tmp_path / "sub.md"
    sub.write_text("# Sub\n- Voltage: 480V\n- Bus: 3000 A\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    payload = json.dumps(
        {
            "findings": [
                {
                    "id": "REQ-001",
                    "category": "Spec",
                    "status": "complies",
                    "summary": "Matches 480V.",
                    "confidence": 0.95,
                    "sources": [
                        {"document": "spec.md", "location": "L2", "excerpt": "480V"},
                        {"document": "sub.md", "location": "L2", "excerpt": "480V"},
                    ],
                },
                {
                    "id": "REQ-999",
                    "category": "Spec",
                    "status": "complies",
                    "summary": "Matches 3000 A.",
                    "confidence": 0.95,
                    "sources": [
                        {"document": "spec.md", "location": "L3", "excerpt": "3000 A"},
                        {"document": "sub.md", "location": "L3", "excerpt": "3000 A"},
                    ],
                },
            ]
        }
    )
    res = run_compliance_check(
        str(spec), str(sub), client=SequenceClient([(payload, "stop")]), logger=logger
    )
    assert res.findings[1].id == "REQ-002"
    assert res.findings[1].summary.startswith("Not evaluated:")
    assert res.review_status == "needs_human_review"


def test_gemini_fallback_when_groq_key_missing_and_error_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing GROQ_API_KEY falls back to GEMINI_API_KEY if set; errors are logged to runs.jsonl."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini")

    def fake_httpx_post(url, params=None, json=None, timeout=None):
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"findings": []}'}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
            },
        )

    monkeypatch.setattr("kaya_procurement.servers._common.httpx.post", fake_httpx_post)
    state: dict[str, float | int | str] = {
        "provider": "groq",
        "model": "openai/gpt-oss-20b",
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0.0,
    }
    assert call_groq_json("openai/gpt-oss-20b", [{"role": "user", "content": "hi"}], state) == '{"findings": []}'
    assert state["provider"] == "gemini"

    log_path = tmp_path / "runs.jsonl"
    logger = RunLogger(log_path=log_path)
    run_compliance_check(str(tmp_path / "missing.md"), str(tmp_path / "missing2.md"), logger=logger)
    logged = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert "error" in logged and "not found" in logged["error"].lower()
