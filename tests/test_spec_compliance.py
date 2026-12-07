"""Tests and fixture evaluations for the Spec & Submittal Compliance specialist."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values, load_dotenv

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD
from kaya_procurement.servers.spec_compliance import (
    DEFAULT_MODEL_NAME,
    PROVIDER_NAME,
    run_compliance_check,
)

FIXTURES_DIR = Path(__file__).parent / "eval_fixtures"
EVAL_CASES = sorted(p for p in FIXTURES_DIR.iterdir() if p.is_dir())


class FakeGroqClient:
    """Minimal Groq client stub that captures prompts and returns a JSON payload."""

    def __init__(self, payload: dict, prompt_tokens: int = 420, completion_tokens: int = 180) -> None:
        self.payload = payload
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.captured_calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.captured_calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.payload)))],
            usage=SimpleNamespace(
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
            ),
        )


def test_at_least_five_eval_cases_exist() -> None:
    """Verify the eval set includes at least 5 fixture cases."""
    assert len(EVAL_CASES) >= 5


@pytest.mark.parametrize("case_dir", EVAL_CASES, ids=lambda p: p.name)
def test_eval_fixture_cases(case_dir: Path, tmp_path: Path) -> None:
    """Run each eval fixture through run_compliance_check and verify contract & expectations."""
    spec_path = case_dir / "spec.md"
    submittal_path = case_dir / "submittal.md"
    expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

    fake_client = FakeGroqClient({"findings": expected["findings"]})
    log_file = tmp_path / "runs.jsonl"
    logger = RunLogger(log_path=log_file)

    result = run_compliance_check(
        str(spec_path),
        str(submittal_path),
        client=fake_client,
        logger=logger,
    )

    # Prompt must include both documents (not hardcoded answers)
    assert len(fake_client.captured_calls) == 1
    sent_messages = fake_client.captured_calls[0]["messages"]
    user_msg = sent_messages[1]["content"]
    assert "spec.md" in user_msg
    assert "submittal.md" in user_msg

    # Verify AgentResult contract
    assert result.specialist == "spec_compliance"
    assert result.review_status == expected["expected_review_status"]
    if "min_confidence" in expected:
        assert result.confidence >= expected["min_confidence"]
    if "max_confidence" in expected:
        assert result.confidence <= expected["max_confidence"]

    # Every finding must cite at least one source
    assert len(result.findings) == len(expected["findings"])
    for finding in result.findings:
        assert len(finding.sources) >= 1
        for src in finding.sources:
            assert src.document
            assert src.location

    # Summary counts match expected
    assert result.data.summary.model_dump() == expected["expected_summary"]
    assert result.data.total_requirements == len(expected["findings"])
    assert result.data.error is None

    # RunLogger recorded provider and metrics
    assert result.metrics.provider == PROVIDER_NAME
    assert result.metrics.model == DEFAULT_MODEL_NAME
    assert result.metrics.input_tokens == 420
    assert result.metrics.output_tokens == 180
    assert result.metrics.cost_usd > 0.0
    assert result.metrics.latency_ms >= 0.0

    logged_lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(logged_lines) == 1
    record = json.loads(logged_lines[0])
    assert record["provider"] == PROVIDER_NAME
    assert record["model"] == DEFAULT_MODEL_NAME
    assert record["specialist"] == "spec_compliance"
    assert record["review_status"] == expected["expected_review_status"]


def test_unclear_finding_forces_needs_human_review_even_if_llm_overconfident(tmp_path: Path) -> None:
    """An 'unclear' finding must be capped below CONFIDENCE_THRESHOLD and trigger human review."""
    case_dir = FIXTURES_DIR / "case_01_full_compliance"
    payload = {
        "findings": [
            {
                "id": "REQ-001",
                "category": "Metering",
                "status": "unclear",
                "summary": "Metering protocol is ambiguous.",
                "confidence": 0.92,
                "sources": [
                    {"document": "spec.md", "location": "L1", "excerpt": "Voltage"},
                    {"document": "submittal.md", "location": "L1", "excerpt": "TBD"},
                ],
            }
        ]
    }
    fake_client = FakeGroqClient(payload)
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    result = run_compliance_check(
        str(case_dir / "spec.md"),
        str(case_dir / "submittal.md"),
        client=fake_client,
        logger=logger,
    )

    assert result.findings[0].confidence < CONFIDENCE_THRESHOLD
    assert result.confidence < CONFIDENCE_THRESHOLD
    assert result.review_status == "needs_human_review"


def test_missing_file_returns_needs_human_review(tmp_path: Path) -> None:
    """Missing input files return a valid AgentResult with confidence=0.0 and needs_human_review."""
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")
    result = run_compliance_check(
        str(tmp_path / "nonexistent_spec.md"),
        str(tmp_path / "nonexistent_submittal.md"),
        logger=logger,
    )

    assert result.confidence == 0.0
    assert result.review_status == "needs_human_review"
    assert result.data.error is not None
    assert "not found" in result.data.error.lower()


def test_missing_api_key_returns_needs_human_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Missing GROQ_API_KEY returns a valid AgentResult with error instead of crashing."""
    case_dir = FIXTURES_DIR / "case_01_full_compliance"
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(
        "kaya_procurement.servers.spec_compliance.load_dotenv",
        lambda *args, **kwargs: False,
    )
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    result = run_compliance_check(
        str(case_dir / "spec.md"),
        str(case_dir / "submittal.md"),
        logger=logger,
    )

    assert result.confidence == 0.0
    assert result.review_status == "needs_human_review"
    assert result.data.error is not None
    assert "GROQ_API_KEY" in result.data.error


def test_single_document_citation_triggers_needs_human_review(tmp_path: Path) -> None:
    """A finding citing only one document must be capped below CONFIDENCE_THRESHOLD."""
    case_dir = FIXTURES_DIR / "case_01_full_compliance"
    payload = {
        "findings": [
            {
                "id": "REQ-001",
                "category": "Electrical Ratings",
                "status": "complies",
                "summary": "Matches 480V rating.",
                "confidence": 0.95,
                "sources": [
                    {"document": "spec.md", "location": "L4", "excerpt": "480Y/277V"},
                ],
            }
        ]
    }
    fake_client = FakeGroqClient(payload)
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    result = run_compliance_check(
        str(case_dir / "spec.md"),
        str(case_dir / "submittal.md"),
        client=fake_client,
        logger=logger,
    )

    assert result.findings[0].confidence < CONFIDENCE_THRESHOLD
    assert result.confidence < CONFIDENCE_THRESHOLD
    assert result.review_status == "needs_human_review"


def _has_groq_api_key() -> bool:
    """Check environment or .env without mutating os.environ during collection."""
    if os.getenv("GROQ_API_KEY"):
        return True
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.is_file():
        return bool(dotenv_values(env_file).get("GROQ_API_KEY"))
    return False


@pytest.mark.live
@pytest.mark.skipif(
    not _has_groq_api_key(),
    reason="GROQ_API_KEY not set in environment or .env",
)
def test_live_groq_eval_smoke(tmp_path: Path) -> None:
    """Live smoke test against Groq API on the mixed package case when GROQ_API_KEY is set."""
    load_dotenv()
    case_dir = FIXTURES_DIR / "case_05_mixed_package"
    logger = RunLogger(log_path=tmp_path / "live_runs.jsonl")

    result = run_compliance_check(
        str(case_dir / "spec.md"),
        str(case_dir / "submittal.md"),
        logger=logger,
    )

    assert result.data.error is None
    assert len(result.findings) >= 4
    assert result.data.summary.complies >= 1
    assert result.data.summary.deviates >= 1
    assert result.data.summary.missing >= 1
    assert result.data.summary.unclear >= 1
    assert result.review_status == "needs_human_review"
    for finding in result.findings:
        cited_docs = {s.document for s in finding.sources}
        assert "spec.md" in cited_docs
        assert "submittal.md" in cited_docs
        assert 0.0 <= finding.confidence <= 1.0
    assert result.metrics.provider == PROVIDER_NAME
    assert result.metrics.input_tokens > 0
    assert result.metrics.output_tokens > 0
