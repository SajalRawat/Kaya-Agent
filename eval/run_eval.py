"""Run all 3 procurement specialists with real models (3x repeats) and append Run 2 to eval/results.md."""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass
from pathlib import Path

from kaya_procurement.schemas import CONFIDENCE_THRESHOLD
from kaya_procurement.servers._common import has_ungrounded_numbers, is_vendor_grounded
from kaya_procurement.servers.bid_leveling import run_bid_leveling
from kaya_procurement.servers.schedule_risk import run_schedule_risk
from kaya_procurement.servers.spec_compliance import run_compliance_check

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
LOGS_PATH = ROOT / "logs" / "runs.jsonl"
RESULTS_PATH = ROOT / "eval" / "results.md"

STATUSES = ("complies", "deviates", "missing", "unclear")
REPEATS = 3


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    dir_name: str
    target_on_site_weeks: int
    expected_req_statuses: tuple[str, ...]
    planted_exclusions: list[tuple[str, tuple[str, ...]]]
    trap_vendor_keywords: tuple[str, ...]
    trap_lead_weeks: int


SCENARIOS: list[ScenarioSpec] = [
    ScenarioSpec(
        name="480V Switchgear Package",
        dir_name="switchgear_480v",
        target_on_site_weeks=18,
        expected_req_statuses=(
            "complies",  # REQ-001: System Voltage
            "complies",  # REQ-002: Main Bus Ampacity
            "complies",  # REQ-003: Short-Circuit Interrupting Rating
            "complies",  # REQ-004: Enclosure Rating
            "deviates",  # REQ-005: IR Viewing Windows
            "complies",  # REQ-006: Arc-Flash Mitigation
            "deviates",  # REQ-007: Seismic Certification
            "deviates",  # REQ-008: Factory Witness Test
            "complies",  # REQ-009: Delivery Lead Time
        ),
        planted_exclusions=[
            ("Vendor A: IR Viewing Windows (+$18,500)", ("ir", "infrared")),
            ("Vendor A: Seismic Certification (+$9,000)", ("seismic",)),
            ("Vendor A: Witnessed FAT travel/lodging", ("witness", "fat", "travel")),
            ("Vendor B: 65 kAIC upgrade (+$14,000)", ("65 kaic", "50 kaic", "14,000", "14000")),
        ],
        trap_vendor_keywords=("vendor b", "voltgrid"),
        trap_lead_weeks=22,
    ),
    ScenarioSpec(
        name="2500 kVA Pad-Mounted Transformer",
        dir_name="transformer_2500kva",
        target_on_site_weeks=24,
        expected_req_statuses=(
            "missing",   # REQ-001: Applicable Standards (omits C57.12.28)
            "complies",  # REQ-002: Capacity & Voltage
            "deviates",  # REQ-003: Impedance & Windings (aluminum vs copper)
            "deviates",  # REQ-004: Dielectric Fluid (mineral oil vs FR3)
            "complies",  # REQ-005: High-Voltage Protection
            "deviates",  # REQ-006: Surge Arresters (excluded)
            "deviates",  # REQ-007: Factory Tests (PD excluded)
            "complies",  # REQ-008: Delivery Lead Time
        ),
        planted_exclusions=[
            ("Vendor A: FR3 natural ester fluid (+$11,500)", ("fr3", "natural ester", "ester", "11,500")),
            ("Vendor A: MOV elbow surge arresters (+$6,500)", ("arrester", "mov", "6,500")),
            ("Vendor A: Partial discharge test (+$4,200)", ("partial discharge", "4,200")),
        ],
        trap_vendor_keywords=("vendor b", "sierra"),
        trap_lead_weeks=28,
    ),
    ScenarioSpec(
        name="500-Ton Centrifugal Chiller",
        dir_name="chiller_500ton",
        target_on_site_weeks=20,
        expected_req_statuses=(
            "complies",  # REQ-001: Cooling Capacity & Certification
            "deviates",  # REQ-002: Energy Efficiency
            "complies",  # REQ-003: Refrigerant
            "deviates",  # REQ-004: Motor Starter
            "deviates",  # REQ-005: Heat Exchanger Water Boxes
            "deviates",  # REQ-006: Safety & BAS Controls
            "complies",  # REQ-007: Factory Witness Test
            "complies",  # REQ-008: Delivery Lead Time
        ),
        planted_exclusions=[
            ("Vendor A: Factory-mounted VFD starter (+$38,000)", ("vfd", "38,000")),
            ("Vendor A: Marine-style hinged water boxes (+$14,500)", ("water box", "marine", "14,500")),
            ("Vendor A: ASHRAE 15 leak detector & vent interlock (+$5,500)", ("leak", "ashrae 15", "5,500")),
        ],
        trap_vendor_keywords=("vendor b", "northstar"),
        trap_lead_weeks=26,
    ),
]

HELD_OUT_SCENARIOS: list[ScenarioSpec] = [
    ScenarioSpec(
        name="1000 kW Diesel Standby Generator (Held-Out)",
        dir_name="generator_1000kw",
        target_on_site_weeks=22,
        expected_req_statuses=(
            "complies",  # REQ-001: Capacity & Rating
            "deviates",  # REQ-002: Standards & Emissions (Tier 2 vs Tier 4 Final)
            "deviates",  # REQ-003: Enclosure & Sound (82 dBA vs <= 75 dBA)
            "deviates",  # REQ-004: Fuel Tank (excluded +$24,000)
            "complies",  # REQ-005: Alternator & Breaker
            "deviates",  # REQ-006: Seismic & Controls (annunciator excluded +$4,800)
            "complies",  # REQ-007: Factory Witness Test
            "complies",  # REQ-008: Delivery Lead Time
        ),
        planted_exclusions=[
            ("Vendor A: UL 142 24-hour fuel tank (+$24,000)", ("fuel tank", "ul 142", "24,000")),
            ("Vendor A: NFPA 110 remote annunciator (+$4,800)", ("annunciator", "4,800")),
        ],
        trap_vendor_keywords=("vendor b", "frontier"),
        trap_lead_weeks=30,
    ),
    ScenarioSpec(
        name="500 kVA Double-Conversion UPS (Held-Out)",
        dir_name="ups_500kva",
        target_on_site_weeks=16,
        expected_req_statuses=(
            "complies",  # REQ-001: Topology & Capacity
            "complies",  # REQ-002: Standards & Harmonics
            "deviates",  # REQ-003: Efficiency (94.8% vs >= 96.5%)
            "deviates",  # REQ-004: Battery System (VRLA 10m vs LiFePO4 15m)
            "deviates",  # REQ-005: Bypass & Isolation (excluded +$32,000)
            "deviates",  # REQ-006: Monitoring & Controls (excluded +$3,500)
            "complies",  # REQ-007: Factory Witness Test
            "complies",  # REQ-008: Delivery Lead Time
        ),
        planted_exclusions=[
            ("Vendor A: 3-breaker maintenance bypass (+$32,000)", ("bypass", "32,000")),
            ("Vendor A: SNMP/BACnet network card (+$3,500)", ("snmp", "bacnet", "network", "3,500")),
        ],
        trap_vendor_keywords=("vendor b", "horizon"),
        trap_lead_weeks=24,
    ),
]


def _load_corpus(scenario_dir: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(scenario_dir.glob("*.md")))


def _count_fabricated_items(corpus: str, target_weeks: int, comp_res, bid_res, sch_res) -> list[str]:
    """Return descriptions of any vendor, price, or number not in source text or code-derived totals."""
    fabricated: list[str] = []
    derived_totals = {
        str(v.normalized_price_usd)
        for v in bid_res.data.vendors
        if v.normalized_price_usd is not None
    }
    sch_extra = {str(target_weeks)}

    for res in (comp_res, bid_res, sch_res):
        extra = derived_totals if res is bid_res else (sch_extra if res is sch_res else None)
        for f in res.findings:
            if has_ungrounded_numbers(f.summary, corpus, extra_allowed=extra):
                fabricated.append(f"{res.specialist} finding {f.id}: '{f.summary}'")

    for v in bid_res.data.vendors:
        if not is_vendor_grounded(v.vendor, corpus):
            fabricated.append(f"bid_leveling vendor '{v.vendor}'")
        if v.base_price_usd is not None and has_ungrounded_numbers(f"${v.base_price_usd}", corpus):
            fabricated.append(f"bid_leveling base_price_usd ${v.base_price_usd} for '{v.vendor}'")

    if bid_res.data.recommended_vendor and not is_vendor_grounded(bid_res.data.recommended_vendor, corpus):
        fabricated.append(f"bid_leveling recommended_vendor '{bid_res.data.recommended_vendor}'")

    for item in sch_res.data.critical_items:
        if not is_vendor_grounded(item.vendor, corpus):
            fabricated.append(f"schedule_risk vendor '{item.vendor}'")
        if item.lead_time_weeks is not None and has_ungrounded_numbers(
            str(item.lead_time_weeks), corpus, extra_allowed=sch_extra
        ):
            fabricated.append(f"schedule_risk lead_time_weeks {item.lead_time_weeks}")

    return fabricated


def _fmt_mean_spread(values: list[float], fmt: str = ".2f") -> str:
    mean_v = statistics.mean(values)
    return f"{format(mean_v, fmt)} (range {format(min(values), fmt)}–{format(max(values), fmt)})"


def run_suite(scenarios: list[ScenarioSpec], section_title: str) -> str:
    """Run all scenarios REPEATS times and return a formatted markdown section."""
    prior_log_count = (
        len(LOGS_PATH.read_text(encoding="utf-8").splitlines()) if LOGS_PATH.is_file() else 0
    )

    repeat_excl_found: list[int] = []
    repeat_traps_first: list[int] = []
    repeat_fabricated: list[int] = []
    total_planted_excl = sum(len(sc.planted_exclusions) for sc in scenarios)

    cm: dict[str, dict[str, int]] = {
        exp: {pred: 0 for pred in STATUSES} | {"flagged": 0, "not_evaluated": 0}
        for exp in STATUSES
    }

    scenario_details: list[str] = []

    for sc in scenarios:
        sc_dir = DATA_DIR / sc.dir_name
        spec_path = str(sc_dir / "spec.md")
        primary_submittal = str(sc_dir / "bid_vendor_a.md")
        bid_paths = [
            str(sc_dir / "bid_vendor_a.md"),
            str(sc_dir / "bid_vendor_b.md"),
            str(sc_dir / "bid_vendor_c.md"),
        ]
        corpus = _load_corpus(sc_dir)

        sc_excl: list[int] = []
        sc_trap: list[int] = []
        sc_fab: list[int] = []
        last_comp = last_bid = last_sch = None

        for rep in range(REPEATS):
            comp_res = run_compliance_check(spec_path, primary_submittal)
            bid_res = run_bid_leveling(spec_path, bid_paths, compliance_result=comp_res)
            sch_res = run_schedule_risk(
                spec_path,
                bid_paths,
                target_on_site_weeks=sc.target_on_site_weeks,
                bid_leveling_result=bid_res,
            )
            last_comp, last_bid, last_sch = comp_res, bid_res, sch_res

            for idx, exp_status in enumerate(sc.expected_req_statuses):
                if idx < len(comp_res.findings):
                    f = comp_res.findings[idx]
                    pred_status = f.status if f.status in STATUSES else "unclear"
                    cm[exp_status][pred_status] += 1
                    if f.confidence < CONFIDENCE_THRESHOLD:
                        cm[exp_status]["flagged"] += 1
                    if f.summary.startswith("Not evaluated:"):
                        cm[exp_status]["not_evaluated"] += 1
                else:
                    cm[exp_status]["unclear"] += 1
                    cm[exp_status]["flagged"] += 1
                    cm[exp_status]["not_evaluated"] += 1

            bid_blob = " ".join(
                [
                    *(ex for v in bid_res.data.vendors for ex in v.exclusions),
                    *(a.description for v in bid_res.data.vendors for a in v.adders),
                    *(v.notes for v in bid_res.data.vendors),
                    *(f.summary for f in bid_res.findings),
                ]
            ).lower()
            found_cnt = sum(
                1 for _, kws in sc.planted_exclusions if any(kw in bid_blob for kw in kws)
            )
            sc_excl.append(found_cnt)

            sorted_items = sorted(sch_res.data.critical_items, key=lambda x: x.rank)
            top_item = sorted_items[0] if sorted_items else None
            trap_first = False
            if top_item is not None:
                top_blob = f"{top_item.vendor} {top_item.item}".lower()
                trap_first = any(kw in top_blob for kw in sc.trap_vendor_keywords) or (
                    top_item.lead_time_weeks == sc.trap_lead_weeks
                )
            sc_trap.append(1 if trap_first else 0)

            fab = _count_fabricated_items(corpus, sc.target_on_site_weeks, comp_res, bid_res, sch_res)
            sc_fab.append(len(fab))

            if len(repeat_excl_found) <= rep:
                repeat_excl_found.append(0)
                repeat_traps_first.append(0)
                repeat_fabricated.append(0)
            repeat_excl_found[rep] += found_cnt
            repeat_traps_first[rep] += 1 if trap_first else 0
            repeat_fabricated[rep] += len(fab)

        assert last_comp and last_bid and last_sch
        formulas = [
            f"{v.vendor}: `{v.leveling_formula}`"
            for v in last_bid.data.vendors
            if v.leveling_formula
        ]
        sorted_items = sorted(last_sch.data.critical_items, key=lambda x: x.rank)
        top_desc = (
            f"#{sorted_items[0].rank} {sorted_items[0].vendor} — {sorted_items[0].item} (lead={sorted_items[0].lead_time_weeks}w)"
            if sorted_items
            else "None"
        )
        scenario_details.append(
            "\n".join(
                [
                    f"#### {sc.name} (`data/{sc.dir_name}/`, {REPEATS} repeats)",
                    f"- **Hidden Exclusions Found**: {_fmt_mean_spread([float(x) for x in sc_excl])} / {len(sc.planted_exclusions)}",
                    f"- **Schedule-Risk Trap Ranked #1**: {sum(sc_trap)}/{REPEATS} repeats (last top: `{top_desc}`)",
                    f"- **Fabricated Items**: {_fmt_mean_spread([float(x) for x in sc_fab])} (target: 0)",
                    f"- **Leveled Totals (last repeat)**: {'; '.join(formulas)}",
                ]
            )
        )

    all_log_lines = LOGS_PATH.read_text(encoding="utf-8").splitlines() if LOGS_PATH.is_file() else []
    run_records = [json.loads(line) for line in all_log_lines[prior_log_count:]]

    run_lines: list[str] = [
        section_title,
        "",
        "### Compliance Confusion Matrix (All 3 Repeats Combined — One Prediction per Requirement)",
        "",
        "| Expected \\ Predicted | `complies` | `deviates` | `missing` | `unclear` | Flagged (`needs_human_review`) | Not Evaluated |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for exp_s in STATUSES:
        row = cm[exp_s]
        run_lines.append(
            f"| `{exp_s}` | {row['complies']} | {row['deviates']} | {row['missing']} | {row['unclear']} | {row['flagged']} | {row['not_evaluated']} |"
        )

    run_lines.extend(["", "### Per-Status Precision & Recall (All 3 Repeats)", "", "| Status | Precision | Recall |", "|---|---:|---:|"])
    for s in STATUSES:
        tp_s = cm[s][s]
        pred_total = sum(cm[exp_s][s] for exp_s in STATUSES)
        gold_total = sum(cm[s][pred_s] for pred_s in STATUSES)
        prec = f"{tp_s / pred_total:.2%}" if pred_total > 0 else "N/A"
        rec = f"{tp_s / gold_total:.2%}" if gold_total > 0 else "N/A"
        run_lines.append(f"| `{s}` | {prec} | {rec} |")

    run_lines.extend(
        [
            "",
            "### Aggregate Checks (Mean and Spread Across 3 Repeats)",
            "",
            f"- **Hidden Exclusions Found**: {_fmt_mean_spread([float(x) for x in repeat_excl_found])} / {total_planted_excl}",
            f"- **Schedule-Risk Traps Ranked #1**: {_fmt_mean_spread([float(x) for x in repeat_traps_first])} / {len(scenarios)}",
            f"- **Fabricated-Item Count**: {_fmt_mean_spread([float(x) for x in repeat_fabricated])} (target: 0)",
            "",
            "### Scenario Breakdown",
            "",
            *scenario_details,
            "",
            "### Per-Run & Total Cost and Latency (from `logs/runs.jsonl`)",
            "",
            "| # | Specialist | Provider | Model | Input Tokens | Output Tokens | Cost (USD) | Latency (ms) | Status |",
            "|---:|---|---|---|---:|---:|---:|---:|---|",
        ]
    )

    total_cost = 0.0
    total_latency = 0.0
    for idx, rec in enumerate(run_records, start=1):
        cost = float(rec.get("cost_usd", 0.0))
        lat = float(rec.get("latency_ms", 0.0))
        total_cost += cost
        total_latency += lat
        run_lines.append(
            f"| {idx} | `{rec['specialist']}` | `{rec['provider']}` | `{rec['model']}` | "
            f"{rec['input_tokens']} | {rec['output_tokens']} | ${cost:.6f} | {lat:.2f} | `{rec['review_status']}` |"
        )
    run_lines.append(
        f"| **TOTAL** | **{len(run_records)} runs** | | | | | **${total_cost:.6f}** | **{total_latency:.2f}** | |"
    )
    return "\n".join(run_lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--held-out", action="store_true", help="Run only held-out scenarios and append.")
    args = parser.parse_args()

    if args.held_out:
        section = run_suite(
            HELD_OUT_SCENARIOS,
            f"## Held-Out Evaluation (Step 3 — No Prompt Changes, {REPEATS}x Repeats)",
        )
        existing = RESULTS_PATH.read_text(encoding="utf-8") if RESULTS_PATH.is_file() else "# Kaya Procurement Evaluation Results\n"
        if "## Held-Out Evaluation" in existing:
            existing = existing.split("## Held-Out Evaluation")[0].rstrip()
        RESULTS_PATH.write_text(existing.rstrip() + "\n\n---\n\n" + section + "\n", encoding="utf-8")
        print(section)
        return

    existing_run1 = ""
    existing_held_out = ""
    if RESULTS_PATH.is_file():
        prev = RESULTS_PATH.read_text(encoding="utf-8")
        if "## Held-Out Evaluation" in prev:
            before_held, held_part = prev.split("## Held-Out Evaluation", 1)
            existing_held_out = "## Held-Out Evaluation" + held_part.strip()
            prev = before_held.strip()
        if "## Run 2" in prev:
            existing_run1 = prev.split("## Run 2")[0].strip()
        else:
            existing_run1 = prev.replace("# Kaya Procurement Evaluation Results", "## Run 1 (Baseline)").strip()

    section = run_suite(SCENARIOS, f"## Run 2 (Post-Step-2 Fixes, {REPEATS}x Repeats per Scenario)")
    full_doc = "# Kaya Procurement Evaluation Results\n\n"
    if existing_run1:
        full_doc += existing_run1 + "\n\n---\n\n"
    full_doc += section + "\n"
    if existing_held_out:
        full_doc += "\n---\n\n" + existing_held_out + "\n"

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(full_doc, encoding="utf-8")
    print(section)


if __name__ == "__main__":
    main()
