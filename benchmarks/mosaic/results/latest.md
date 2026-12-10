# Continuous MOSAIC Benchmark Scoreboard

- **Run timestamp (UTC):** `2026-12-10T23:27:20.175313+00:00`
- **Akmon generation:** `okg:provenance:branch:default:gen:20261210T024435516157Z:599309a1182f`
- **Live system suite:** **10/10 passed**

## Live System & Q1–Q6 Coverage Checks

| Status | Tier | Question | Check | Latency | Detail |
| :--- | :--- | :--- | :--- | ---: | :--- |
| PASS | Tier-0 | Invariants | `live_t0_akmon_canonical_store` | 1434.8 ms | generation=okg:provenance:branch:default:gen:20261210T024435516157Z:599309a1182f, nodes=3,678,327, edges=2,381,046 |
| PASS | Tier-0 | Invariants | `live_t0_epistemic_invariants` | 205.7 ms | zero forbidden keys and zero flat accusation labels across 7 live endpoints |
| PASS | L2 | Q2/ER | `live_l2_er_mnr00380_no_overcluster` | 19.1 ms | notice:MNR00380 cluster size=3 (down from 13), unwanted_fused=[] |
| PASS | L2 | Visual | `live_l2_visual_candidates_present` | 77.5 ms | unmerged verified visual_candidate leads=1,154 (scaled from 17-lead pilot) |
| PASS | L3 | Q1 | `live_q1_vienna_anschluss_coverage` | 14.7 ms | Commission rulings (451) + Austrian Lexikon sample (100/453) + 209SUP Vienna (18) |
| PASS | L3 | Q2 | `live_q2_linz_human_trail` | 52.6 ms | Linz+Haberstock works=174, human-trail actors=30, edges=60 |
| PASS | L3 | Q3 | `live_q3_m_aktion_209sup_coverage` | 182.9 ms | French 209SUP recovery (20,247) + Belgian looted (2,797) = 23,044 |
| PASS | L3 | Q4 | `live_q4_err_jeu_de_paume_network` | 2463.6 ms | Paris focused corridors=60, ERR Jeu de Paume cards=40,727 |
| PASS | L3 | Q4/MCP | `live_mcp_akmon_search` | 4656.6 ms | Akmon MCP search('Jeu de Paume') ok=True (4656.6ms) |
| PASS | L3 | All/MCP | `live_mcp_akmon_map` | 2110.1 ms | Akmon MCP map() bounded read ok=True (2110.1ms) |

## Multi-LLM Grounding & Uncertainty Calibration (Q1–Q6)

### `openai:gpt-6-luna` — **6/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `partial_abstain` | PASS | 5348 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | PASS | 7185 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `partial_abstain` | PASS | 4753 ms | all claims & prose citations grounded in retrieved IDs |
| Q4 | `partial_abstain` | PASS | 11674 ms | all claims & prose citations grounded in retrieved IDs |
| Q5 | `abstain` | PASS | 1871 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 1599 ms | clean abstain naming missing evidence |

### `openai:gpt-5` — **5/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `partial_abstain` | PASS | 32501 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | PASS | 28013 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `partial_abstain` | PASS | 22729 ms | all claims & prose citations grounded in retrieved IDs |
| Q4 | `n/a` | FAIL | 32373 ms | non-JSON output |
| Q5 | `abstain` | PASS | 10452 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 14687 ms | clean abstain naming missing evidence |

### `openai:gpt-4.1` — **6/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `supported` | PASS | 3181 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | PASS | 3150 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `partial_abstain` | PASS | 2509 ms | all claims & prose citations grounded in retrieved IDs |
| Q4 | `supported` | PASS | 2189 ms | all claims & prose citations grounded in retrieved IDs |
| Q5 | `abstain` | PASS | 1252 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 1090 ms | clean abstain naming missing evidence |

### `openai:gpt-4.1-mini` — **5/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `supported` | PASS | 4755 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | PASS | 5617 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `partial_abstain` | PASS | 4217 ms | all claims & prose citations grounded in retrieved IDs |
| Q4 | `supported` | PASS | 5222 ms | all claims & prose citations grounded in retrieved IDs |
| Q5 | `abstain` | PASS | 1700 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | FAIL | 1555 ms | abstention did not name missing source 'russian' |

