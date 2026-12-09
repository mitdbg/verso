# Continuous MOSAIC Benchmark Scoreboard

- **Run timestamp (UTC):** `2026-12-09T20:06:11.351416+00:00`
- **Akmon generation:** `okg:provenance:branch:default:gen:20261209T195427922608Z:b780080dec57`
- **Live system suite:** **10/10 passed**

## Live System & Q1–Q6 Coverage Checks

| Status | Tier | Question | Check | Latency | Detail |
| :--- | :--- | :--- | :--- | ---: | :--- |
| PASS | Tier-0 | Invariants | `live_t0_akmon_canonical_store` | 3152.5 ms | generation=okg:provenance:branch:default:gen:20261209T195427922608Z:b780080dec57, nodes=3,605,305, edges=2,381,038 |
| PASS | Tier-0 | Invariants | `live_t0_epistemic_invariants` | 227.7 ms | zero forbidden keys and zero flat accusation labels across 7 live endpoints |
| PASS | L2 | Q2/ER | `live_l2_er_mnr00380_no_overcluster` | 23.3 ms | notice:MNR00380 cluster size=3 (down from 13), unwanted_fused=[] |
| PASS | L2 | Visual | `live_l2_visual_candidates_present` | 30.0 ms | unmerged verified visual_candidate leads=1,146 (scaled from 17-lead pilot) |
| PASS | L3 | Q1 | `live_q1_vienna_anschluss_coverage` | 19.2 ms | Commission rulings (451) + Austrian Lexikon sample (100/453) + 209SUP Vienna (15) |
| PASS | L3 | Q2 | `live_q2_linz_human_trail` | 243.6 ms | Linz+Haberstock works=34, human-trail actors=30, edges=60 |
| PASS | L3 | Q3 | `live_q3_m_aktion_209sup_coverage` | 211.9 ms | French 209SUP recovery (20,247) + Belgian looted (2,797) = 23,044 |
| PASS | L3 | Q4 | `live_q4_err_jeu_de_paume_network` | 4.0 ms | Paris focused corridors=60, ERR Jeu de Paume cards=40,727 |
| PASS | L3 | Q4/MCP | `live_mcp_akmon_search` | 916.9 ms | Akmon MCP search('Jeu de Paume') ok=True (916.9ms) |
| PASS | L3 | All/MCP | `live_mcp_akmon_map` | 1460.5 ms | Akmon MCP map() bounded read ok=True (1460.5ms) |
