"""End-to-end demo running all 3 Kaya procurement specialists on the 480 V switchgear package."""

import json
from pathlib import Path

from kaya_procurement.servers.bid_leveling import run_bid_leveling
from kaya_procurement.servers.schedule_risk import run_schedule_risk
from kaya_procurement.servers.spec_compliance import run_compliance_check

DATA_DIR = Path("data/switchgear_480v")
SPEC_PATH = str(DATA_DIR / "spec.md")
PRIMARY_SUBMITTAL_PATH = str(DATA_DIR / "bid_vendor_a.md")
BID_PATHS = [
    str(DATA_DIR / "bid_vendor_a.md"),
    str(DATA_DIR / "bid_vendor_b.md"),
    str(DATA_DIR / "bid_vendor_c.md"),
]


def _fmt_usd(val: float | None) -> str:
    return f"${val:,.0f}" if val is not None else "N/A"


def _print_header(title: str) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")


def main() -> None:
    """Execute the chained 3-specialist procurement pipeline and print telemetry."""
    _print_header("STEP 1: Spec & Submittal Compliance (Vendor A vs. 480V Spec)")
    compliance_res = run_compliance_check(SPEC_PATH, PRIMARY_SUBMITTAL_PATH)
    print(f"Model: {compliance_res.metrics.model}")
    print(f"Review Status: {compliance_res.review_status} (confidence={compliance_res.confidence})")
    print(f"Summary: {compliance_res.data.summary.model_dump()}")
    for f in compliance_res.findings:
        print(f"  - [{f.id}] ({f.status}, conf={f.confidence}) {f.summary}")

    _print_header("STEP 2: Bid Leveling (Vendors A, B, C)")
    compliance_context = json.dumps(
        {
            "summary": compliance_res.data.summary.model_dump(),
            "findings": [
                {"id": f.id, "status": f.status, "summary": f.summary}
                for f in compliance_res.findings
            ],
        }
    )
    leveling_res = run_bid_leveling(
        SPEC_PATH,
        BID_PATHS,
        compliance_summary=compliance_context,
    )
    print(f"Model: {leveling_res.metrics.model}")
    print(f"Review Status: {leveling_res.review_status} (confidence={leveling_res.confidence})")
    print(f"Recommended Vendor: {leveling_res.data.recommended_vendor}")
    print(f"Rationale: {leveling_res.data.recommendation_rationale}")
    for v in leveling_res.data.vendors:
        print(
            f"  - {v.vendor}: base={_fmt_usd(v.base_price_usd)} | "
            f"normalized={_fmt_usd(v.normalized_price_usd)} | "
            f"lead={v.lead_time_weeks}w | exclusions={v.exclusions}"
        )

    _print_header("STEP 3: Delivery & Schedule Risk (Target: 18 weeks ARO)")
    leveling_context = json.dumps(
        {
            "recommended_vendor": leveling_res.data.recommended_vendor,
            "vendors": [
                {
                    "vendor": v.vendor,
                    "lead_time_weeks": v.lead_time_weeks,
                    "exclusions": v.exclusions,
                }
                for v in leveling_res.data.vendors
            ],
        }
    )
    schedule_res = run_schedule_risk(
        SPEC_PATH,
        BID_PATHS,
        target_on_site_weeks=18,
        bid_leveling_summary=leveling_context,
    )
    print(f"Model: {schedule_res.metrics.model}")
    print(f"Review Status: {schedule_res.review_status} (confidence={schedule_res.confidence})")
    print(f"Overall Schedule Risk: {schedule_res.data.overall_risk_level}")
    for item in schedule_res.data.critical_items:
        print(
            f"  #{item.rank} [{item.risk_level.upper()}] {item.item} ({item.vendor}, "
            f"lead={item.lead_time_weeks}w) -> Mitigation: {item.mitigation}"
        )

    _print_header("CHAIN TELEMETRY SUMMARY (Logged to logs/runs.jsonl)")
    results = [compliance_res, leveling_res, schedule_res]
    total_cost = sum(r.metrics.cost_usd for r in results)
    total_latency = sum(r.metrics.latency_ms for r in results)
    for r in results:
        m = r.metrics
        print(
            f"  {r.specialist:<18} | {m.model:<24} | "
            f"in={m.input_tokens:<5} out={m.output_tokens:<5} | "
            f"${m.cost_usd:.6f} | {m.latency_ms:.2f} ms | {r.review_status}"
        )
    print(f"  {'TOTAL':<18} | {'3-agent chain':<24} | {'':<17} | ${total_cost:.6f} | {total_latency:.2f} ms")


if __name__ == "__main__":
    main()
