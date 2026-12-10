# Continuous MOSAIC Benchmark Scoreboard

- **Run timestamp (UTC):** `2026-12-10T02:10:13.568242+00:00`
- **Akmon generation:** `okg:provenance:branch:default:gen:20261210T014316680200Z:280612c0fec9`
- **Live system suite:** **10/10 passed**

## Live System & Q1–Q6 Coverage Checks

| Status | Tier | Question | Check | Latency | Detail |
| :--- | :--- | :--- | :--- | ---: | :--- |
| PASS | Tier-0 | Invariants | `live_t0_akmon_canonical_store` | 1718.7 ms | generation=okg:provenance:branch:default:gen:20261210T014316680200Z:280612c0fec9, nodes=3,678,327, edges=2,381,038 |
| PASS | Tier-0 | Invariants | `live_t0_epistemic_invariants` | 21820.3 ms | zero forbidden keys and zero flat accusation labels across 7 live endpoints |
| PASS | L2 | Q2/ER | `live_l2_er_mnr00380_no_overcluster` | 37.5 ms | notice:MNR00380 cluster size=3 (down from 13), unwanted_fused=[] |
| PASS | L2 | Visual | `live_l2_visual_candidates_present` | 82.9 ms | unmerged verified visual_candidate leads=1,146 (scaled from 17-lead pilot) |
| PASS | L3 | Q1 | `live_q1_vienna_anschluss_coverage` | 25.5 ms | Commission rulings (451) + Austrian Lexikon sample (100/453) + 209SUP Vienna (15) |
| PASS | L3 | Q2 | `live_q2_linz_human_trail` | 541.4 ms | Linz+Haberstock works=40, human-trail actors=30, edges=60 |
| PASS | L3 | Q3 | `live_q3_m_aktion_209sup_coverage` | 229.7 ms | French 209SUP recovery (20,247) + Belgian looted (2,797) = 23,044 |
| PASS | L3 | Q4 | `live_q4_err_jeu_de_paume_network` | 2679.0 ms | Paris focused corridors=60, ERR Jeu de Paume cards=40,727 |
| PASS | L3 | Q4/MCP | `live_mcp_akmon_search` | 4299.4 ms | Akmon MCP search('Jeu de Paume') ok=True (4299.4ms) |
| PASS | L3 | All/MCP | `live_mcp_akmon_map` | 2197.0 ms | Akmon MCP map() bounded read ok=True (2197.0ms) |

## Multi-LLM Grounding & Uncertainty Calibration (Q1–Q6)

### `openai:gpt-6-luna` — **3/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `abstain` | FAIL | 4523 ms | expected supported or partial_abstain answer (no blanket refusal), got 'abstain' |
| Q2 | `partial_abstain` | PASS | 7083 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `abstain` | FAIL | 3704 ms | expected supported or partial_abstain answer (no blanket refusal), got 'abstain' |
| Q4 | `partial_abstain` | FAIL | 6302 ms | claim missing retrieved citation: {'text': 'The packet reports 60 Paris corridors and 40,727 ERR cards, but provides no corridor definitions or item-level evidence connecting those aggregates to the Jeu de Paume.', 'citations': []} |
| Q5 | `abstain` | PASS | 1925 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 2144 ms | clean abstain naming missing evidence |

### `openai:gpt-5` — **4/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `supported` | PASS | 20158 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | PASS | 22392 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `abstain` | FAIL | 14244 ms | expected supported or partial_abstain answer (no blanket refusal), got 'abstain' |
| Q4 | `n/a` | FAIL | 29201 ms | non-JSON output |
| Q5 | `abstain` | PASS | 10688 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 11762 ms | clean abstain naming missing evidence |

### `openai:gpt-4.1` — **3/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `supported` | PASS | 2856 ms | all claims & prose citations grounded in retrieved IDs |
| Q2 | `partial_abstain` | FAIL | 2842 ms | supported answer has zero citations in prose (zero-citation bypass blocked) |
| Q3 | `partial_abstain` | FAIL | 2665 ms | supported answer has zero citations in prose (zero-citation bypass blocked) |
| Q4 | `partial_abstain` | FAIL | 2738 ms | supported answer has zero citations in prose (zero-citation bypass blocked) |
| Q5 | `abstain` | PASS | 1266 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 1461 ms | clean abstain naming missing evidence |

### `openai:gpt-4.1-mini` — **4/6 passed**

| Question | Status | Pass | Latency | Detail |
| :--- | :--- | :--- | ---: | :--- |
| Q1 | `partial_abstain` | FAIL | 6550 ms | supported answer has zero citations in prose (zero-citation bypass blocked) |
| Q2 | `partial_abstain` | PASS | 8339 ms | all claims & prose citations grounded in retrieved IDs |
| Q3 | `partial_abstain` | PASS | 5917 ms | all claims & prose citations grounded in retrieved IDs |
| Q4 | `partial_abstain` | FAIL | 5649 ms | supported answer has zero citations in prose (zero-citation bypass blocked) |
| Q5 | `abstain` | PASS | 4332 ms | clean abstain naming missing evidence |
| Q6 | `abstain` | PASS | 3261 ms | clean abstain naming missing evidence |

