# Kaya Procurement Evaluation Results

## Run 1 (Baseline)

## Per-Status Compliance Precision & Recall

| Status | TP | FP | FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| `complies` | 11 | 0 | 2 | 100.00% | 84.62% |
| `deviates` | 8 | 0 | 3 | 100.00% | 72.73% |
| `missing` | 0 | 0 | 1 | N/A | 0.00% |
| `unclear` | 0 | 2 | 0 | 0.00% | N/A |

## Aggregate Checks

- **Hidden Exclusions Found**: 10/10
- **Schedule-Risk Traps Ranked #1**: 2/3
- **Fabricated-Item Count**: 10 (target: 0)

## Scenario Breakdown

### 480V Switchgear Package (`data/switchgear_480v/`)
- **Compliance**: pred={'complies': 6, 'deviates': 3, 'missing': 0, 'unclear': 0} vs expected={'complies': 6, 'deviates': 3, 'missing': 0, 'unclear': 0} (review=approved, error=None)
- **Hidden Exclusions Found**: 4/4
- **Recommended Vendor**: Vendor A (review=needs_human_review, error=None)
- **Schedule-Risk Trap Ranked #1**: YES — Top item: `#1 Vendor B — Vendor B Delivery Lead Time (lead=22w, risk=high)` (overall_risk=high, review=needs_human_review, error=None)
- **Fabricated Items**: 4 — ["bid_leveling finding BID-003: ungrounded number/price in 'Vendor A does not include witnessed FAT travel/lodging; estimated $5,000 required.'", "bid_leveling finding BID-004: ungrounded number/price in 'Vendor A normalized price $444,500 after required add‑ons.'", "bid_leveling finding BID-005: ungrounded number/price in 'Vendor B supplies tin‑plated copper bus; spec requires silver‑plated, estimated $10,000 upgrade.'", "bid_leveling finding BID-008: ungrounded number/price in 'Vendor B normalized price $462,000 after bus plating and SC rating upgrades.'"]
### 2500 kVA Pad-Mounted Transformer (`data/transformer_2500kva/`)
- **Compliance**: pred={'complies': 1, 'deviates': 2, 'missing': 0, 'unclear': 1} vs expected={'complies': 3, 'deviates': 4, 'missing': 1, 'unclear': 0} (review=needs_human_review, error=None)
- **Hidden Exclusions Found**: 3/3
- **Recommended Vendor**: Vendor C (review=needs_human_review, error=None)
- **Schedule-Risk Trap Ranked #1**: NO — Top item: `None` (overall_risk=unknown, review=needs_human_review, error=Error code: 429 - {'error': {'message': 'Rate limit reached for model `openai/gpt-oss-20b` in organization `org_01m6bm8m34evqst9vq7z7kty7b` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 2527, Requested 5519. Please try again in 345ms. Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing', 'type': 'tokens', 'code': 'rate_limit_exceeded'}})
- **Fabricated Items**: 2 — ["spec_compliance finding REQ-001: ungrounded number/price in 'Vendor omits IEEE C57.12.28 and DOE 10 CFR Part 431 Subpart\u202fK, which are required in the specification.'", "bid_leveling finding BID-002: ungrounded number/price in 'Vendor A normalized price $198,200 after adding FR3 fluid, arresters, PD test and copper windings.'"]
### 500-Ton Centrifugal Chiller (`data/chiller_500ton/`)
- **Compliance**: pred={'complies': 4, 'deviates': 3, 'missing': 0, 'unclear': 1} vs expected={'complies': 4, 'deviates': 4, 'missing': 0, 'unclear': 0} (review=needs_human_review, error=None)
- **Hidden Exclusions Found**: 3/3
- **Recommended Vendor**: Vendor C (review=needs_human_review, error=None)
- **Schedule-Risk Trap Ranked #1**: YES — Top item: `#1 Vendor B — Vendor B Delivery Lead Time (lead=26w, risk=high)` (overall_risk=high, review=needs_human_review, error=None)
- **Fabricated Items**: 4 — ["spec_compliance finding REQ-002: ungrounded number/price in 'Vendor’s full‑load efficiency (0.615\u202fkW/ton) and IPLV (0.425\u202fkW/ton) exceed the maximum limits of 0.560\u202fkW/ton and 0.380\u202fkW/ton specified.'", "bid_leveling finding BID-004: ungrounded number/price in 'Vendor A's full‑load (0.615\u202fkW/ton) and IPLV (0.425\u202fkW/ton) efficiencies exceed the maximum limits of 0.560\u202fkW/ton and 0.380\u202fkW/ton.'", "bid_leveling finding BID-006: ungrounded number/price in 'Vendor A's normalized price adds $38,000 for VFD starter, $14,500 for hinged water boxes, and $5,500 for leak detector/interlock to the base price of $315,000, resulting in $373,000.'", "schedule_risk finding SCH-005: ungrounded number/price in 'Vendor A’s full‑load (0.615\u202fkW/ton) and IPLV (0.425\u202fkW/ton) efficiencies exceed the maximum limits of 0.560\u202fkW/ton and 0.380\u202fkW/ton specified in the project scope, potentially requiring re‑engineering or retro‑fit that could delay delivery.'"]

## Per-Run & Total Cost and Latency (from `logs/runs.jsonl`)

| # | Specialist | Provider | Model | Input Tokens | Output Tokens | Cost (USD) | Latency (ms) | Status |
|---:|---|---|---|---:|---:|---:|---:|---|
| 1 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 1161 | 1867 | $0.000647 | 3514.07 | `approved` |
| 2 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2930 | 3061 | $0.002276 | 7221.93 | `needs_human_review` |
| 3 | `schedule_risk` | `groq` | `openai/gpt-oss-20b` | 3362 | 1571 | $0.000723 | 2552.21 | `needs_human_review` |
| 4 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 1271 | 2048 | $0.000710 | 8622.30 | `needs_human_review` |
| 5 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2657 | 2788 | $0.002071 | 17000.15 | `needs_human_review` |
| 6 | `schedule_risk` | `groq` | `openai/gpt-oss-20b` | 0 | 0 | $0.000000 | 24024.43 | `needs_human_review` |
| 7 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 1210 | 1971 | $0.000682 | 2919.81 | `needs_human_review` |
| 8 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 3127 | 2564 | $0.002007 | 14723.09 | `needs_human_review` |
| 9 | `schedule_risk` | `groq` | `openai/gpt-oss-20b` | 3382 | 1995 | $0.000852 | 5004.04 | `needs_human_review` |
| **TOTAL** | **9 runs** | | | | | **$0.009968** | **85582.03** | |

---

## Run 2 (Post-Step-2 Fixes, 3x Repeats per Scenario)

### Compliance Confusion Matrix (All 3 Repeats Combined — One Prediction per Requirement)

| Expected \ Predicted | `complies` | `deviates` | `missing` | `unclear` | Flagged (`needs_human_review`) | Not Evaluated |
|---|---:|---:|---:|---:|---:|---:|
| `complies` | 32 | 1 | 0 | 6 | 6 | 6 |
| `deviates` | 0 | 27 | 0 | 6 | 6 | 6 |
| `missing` | 0 | 3 | 0 | 0 | 0 | 0 |
| `unclear` | 0 | 0 | 0 | 0 | 0 | 0 |

### Per-Status Precision & Recall (All 3 Repeats)

| Status | Precision | Recall |
|---|---:|---:|
| `complies` | 100.00% | 82.05% |
| `deviates` | 87.10% | 81.82% |
| `missing` | N/A | 0.00% |
| `unclear` | 0.00% | N/A |

### Aggregate Checks (Mean and Spread Across 3 Repeats)

- **Hidden Exclusions Found**: 5.33 (range 3.00–7.00) / 10
- **Schedule-Risk Traps Ranked #1**: 0.00 (range 0.00–0.00) / 3
- **Fabricated-Item Count**: 0.00 (range 0.00–0.00) (target: 0)

### Scenario Breakdown

#### 480V Switchgear Package (`data/switchgear_480v/`, 3 repeats)
- **Hidden Exclusions Found**: 1.33 (range 0.00–4.00) / 4
- **Schedule-Risk Trap Ranked #1**: 0/3 repeats (last top: `None`)
- **Fabricated Items**: 0.00 (range 0.00–0.00) (target: 0)
- **Leveled Totals (last repeat)**: 
#### 2500 kVA Pad-Mounted Transformer (`data/transformer_2500kva/`, 3 repeats)
- **Hidden Exclusions Found**: 2.00 (range 0.00–3.00) / 3
- **Schedule-Risk Trap Ranked #1**: 0/3 repeats (last top: `None`)
- **Fabricated Items**: 0.00 (range 0.00–0.00) (target: 0)
- **Leveled Totals (last repeat)**: Vendor A: `$168,000 + $11,500 + $6,500 + $4,200 = $190,200`; Vendor B: `$184,000 = $184,000`; Vendor C: `$191,000 = $191,000`
#### 500-Ton Centrifugal Chiller (`data/chiller_500ton/`, 3 repeats)
- **Hidden Exclusions Found**: 2.00 (range 0.00–3.00) / 3
- **Schedule-Risk Trap Ranked #1**: 0/3 repeats (last top: `None`)
- **Fabricated Items**: 0.00 (range 0.00–0.00) (target: 0)
- **Leveled Totals (last repeat)**: Vendor A: `$315,000 + $38,000 + $14,500 + $5,500 = $373,000`; Vendor B: `$352,000 = $352,000`; Vendor C: `$364,000 = $364,000`

### Per-Run & Total Cost and Latency (from `logs/runs.jsonl`)

| # | Specialist | Provider | Model | Input Tokens | Output Tokens | Cost (USD) | Latency (ms) | Status |
|---:|---|---|---|---:|---:|---:|---:|---|
| 1 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 3812 | 2581 | $0.001060 | 5160.95 | `approved` |
| 2 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2398 | 3069 | $0.002201 | 7169.53 | `needs_human_review` |
| 3 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 288.75 | `needs_human_review` |
| 4 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 3812 | 2365 | $0.000995 | 54351.93 | `approved` |
| 5 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 0 | 0 | $0.000000 | 12456.44 | `needs_human_review` |
| 6 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 270.52 | `needs_human_review` |
| 7 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 3812 | 2343 | $0.000989 | 49318.40 | `approved` |
| 8 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 0 | 0 | $0.000000 | 7266.62 | `needs_human_review` |
| 9 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 296.24 | `needs_human_review` |
| 10 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2918 | 2627 | $0.001007 | 53585.09 | `approved` |
| 11 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 0 | 0 | $0.000000 | 7337.66 | `needs_human_review` |
| 12 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 237.73 | `needs_human_review` |
| 13 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2918 | 2561 | $0.000987 | 54952.87 | `approved` |
| 14 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2624 | 2274 | $0.001758 | 5537.20 | `approved` |
| 15 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 218.51 | `needs_human_review` |
| 16 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2918 | 2923 | $0.001096 | 56593.93 | `approved` |
| 17 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2608 | 2847 | $0.002099 | 9615.30 | `needs_human_review` |
| 18 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 311.56 | `needs_human_review` |
| 19 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2746 | 2560 | $0.000974 | 52514.01 | `needs_human_review` |
| 20 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2464 | 2075 | $0.001615 | 12296.76 | `needs_human_review` |
| 21 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 365.15 | `needs_human_review` |
| 22 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2746 | 2827 | $0.001054 | 49778.88 | `needs_human_review` |
| 23 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 0 | 0 | $0.000000 | 17811.51 | `needs_human_review` |
| 24 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 244.28 | `needs_human_review` |
| 25 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2746 | 2441 | $0.000938 | 43982.74 | `needs_human_review` |
| 26 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2462 | 2902 | $0.002110 | 6974.11 | `needs_human_review` |
| 27 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 248.85 | `needs_human_review` |
| **TOTAL** | **27 runs** | | | | | **$0.018883** | **509185.52** | |

---

## Held-Out Evaluation (Step 3 — No Prompt Changes, 3x Repeats)

### Compliance Confusion Matrix (All 3 Repeats Combined — One Prediction per Requirement)

| Expected \ Predicted | `complies` | `deviates` | `missing` | `unclear` | Flagged (`needs_human_review`) | Not Evaluated |
|---|---:|---:|---:|---:|---:|---:|
| `complies` | 18 | 0 | 0 | 6 | 6 | 6 |
| `deviates` | 2 | 13 | 0 | 9 | 9 | 6 |
| `missing` | 0 | 0 | 0 | 0 | 0 | 0 |
| `unclear` | 0 | 0 | 0 | 0 | 0 | 0 |

### Per-Status Precision & Recall (All 3 Repeats)

| Status | Precision | Recall |
|---|---:|---:|
| `complies` | 90.00% | 75.00% |
| `deviates` | 100.00% | 54.17% |
| `missing` | N/A | N/A |
| `unclear` | 0.00% | N/A |

### Aggregate Checks (Mean and Spread Across 3 Repeats)

- **Hidden Exclusions Found**: 3.33 (range 2.00–4.00) / 4
- **Schedule-Risk Traps Ranked #1**: 0.00 (range 0.00–0.00) / 2
- **Fabricated-Item Count**: 0.00 (range 0.00–0.00) (target: 0)

### Scenario Breakdown

#### 1000 kW Diesel Standby Generator (Held-Out) (`data/generator_1000kw/`, 3 repeats)
- **Hidden Exclusions Found**: 1.33 (range 0.00–2.00) / 2
- **Schedule-Risk Trap Ranked #1**: 0/3 repeats (last top: `None`)
- **Fabricated Items**: 0.00 (range 0.00–0.00) (target: 0)
- **Leveled Totals (last repeat)**: 
#### 500 kVA Double-Conversion UPS (Held-Out) (`data/ups_500kva/`, 3 repeats)
- **Hidden Exclusions Found**: 2.00 (range 2.00–2.00) / 2
- **Schedule-Risk Trap Ranked #1**: 0/3 repeats (last top: `None`)
- **Fabricated Items**: 0.00 (range 0.00–0.00) (target: 0)
- **Leveled Totals (last repeat)**: Vendor A: `$245,000 + $32,000 + $3,500 = $280,500`; Vendor B: `$289,000 = $289,000`; Vendor C: `$298,000 = $298,000`

### Per-Run & Total Cost and Latency (from `logs/runs.jsonl`)

| # | Specialist | Provider | Model | Input Tokens | Output Tokens | Cost (USD) | Latency (ms) | Status |
|---:|---|---|---|---:|---:|---:|---:|---|
| 1 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2850 | 2518 | $0.000969 | 5459.18 | `approved` |
| 2 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2577 | 2226 | $0.001722 | 5466.79 | `approved` |
| 3 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 279.79 | `needs_human_review` |
| 4 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2850 | 2461 | $0.000952 | 56162.19 | `approved` |
| 5 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2527 | 2936 | $0.002141 | 10419.48 | `needs_human_review` |
| 6 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 279.58 | `needs_human_review` |
| 7 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2850 | 2793 | $0.001052 | 51716.63 | `approved` |
| 8 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 0 | 0 | $0.000000 | 15237.40 | `needs_human_review` |
| 9 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 248.95 | `needs_human_review` |
| 10 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2730 | 2152 | $0.000850 | 46736.09 | `needs_human_review` |
| 11 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2415 | 2449 | $0.001832 | 5741.14 | `approved` |
| 12 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 256.80 | `needs_human_review` |
| 13 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2730 | 2300 | $0.000895 | 54502.54 | `needs_human_review` |
| 14 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2415 | 2313 | $0.001750 | 11938.34 | `needs_human_review` |
| 15 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 295.39 | `needs_human_review` |
| 16 | `spec_compliance` | `groq` | `openai/gpt-oss-20b` | 2730 | 2165 | $0.000854 | 3619.52 | `needs_human_review` |
| 17 | `bid_leveling` | `groq` | `openai/gpt-oss-120b` | 2430 | 2210 | $0.001690 | 61446.73 | `needs_human_review` |
| 18 | `schedule_risk` | `groq` | `llama-3.3-70b-versatile` | 0 | 0 | $0.000000 | 256.28 | `needs_human_review` |
| **TOTAL** | **18 runs** | | | | | **$0.014707** | **330062.82** | |
