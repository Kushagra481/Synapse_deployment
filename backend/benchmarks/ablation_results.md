# Synapse ranking ablation and token baseline

Generated 2026-12-07 11:46 UTC by `scripts/run_ablation.py`.

- Repository: `contextos` at `6e2a589c8188` with uncommitted changes
- Cases: 20 from `synapse_self_cases.json`; top-k = 10
- Index: 146 files, 677 symbols, 797 resolved call/inheritance edges, 1.7 s
- Not measured here: embeddings (`semantic`) and Neo4j import neighbours (`graph_import`), which need external services, and Jev reranking.

## Ranking ablations

| Configuration | Recall@10 | MRR | nDCG@10 | Cases better / worse MRR than hybrid |
|---|---:|---:|---:|---:|
| lexical only | 0.38 | 0.100 | 0.135 | 0 / 0 |
| hybrid (default) | 0.38 | 0.100 | 0.135 | baseline |
| hybrid - exact symbol | 0.38 | 0.100 | 0.135 | 0 / 0 |
| hybrid + call graph (experimental) | 0.35 | 0.205 | 0.171 | 5 / 4 |
| hybrid + call graph - exact symbol | 0.35 | 0.205 | 0.171 | 5 / 4 |

## Token baseline (median per case)

| Context given to an agent | Est. tokens | Answer file included |
|---|---:|---:|
| Whole repository | 192,619 | 100% |
| Every file containing a query keyword | 149,975 | 100% |
| Full text of the answer files (oracle) | 1,865 | 100% |
| Synapse default hybrid top-10 symbols | 11,830 | 40% |

The oracle row needs the answer to be known in advance; it is a lower bound for whole-file context, not a
realistic strategy. Tokens are ceil(characters / 4). This measures payload size only.

## Per-case results (default hybrid)

| Case | MRR | Synapse tokens | Grep tokens (files) | Answer in top-k |
|---|---:|---:|---:|---:|
| revoke sessions after password change | 0.00 | 11,960 | 155,055 (80) | no |
| remote url validation | 0.11 | 12,887 | 154,905 (88) | yes |
| queue indexing job | 0.00 | 15,136 | 162,193 (111) | no |
| resolve call targets | 0.00 | 15,597 | 146,804 (77) | no |
| architecture summary | 0.50 | 11,193 | 135,091 (59) | yes |
| junit parsing | 0.50 | 14,010 | 131,466 (76) | yes |
| session diff capture | 0.12 | 15,710 | 160,967 (93) | yes |
| password hashing | 0.00 | 11,172 | 47,758 (24) | no |
| signup throttling | 0.00 | 8,829 | 182,658 (120) | no |
| fact soft delete | 0.12 | 12,348 | 117,034 (69) | yes |
| budget packing | 0.20 | 13,102 | 162,929 (89) | yes |
| retention windows | 0.00 | 10,966 | 151,473 (81) | no |
| mcp handoff tool | 0.00 | 11,701 | 124,029 (79) | no |
| invitation check | 0.11 | 9,825 | 154,761 (80) | yes |
| project access check | 0.00 | 11,385 | 184,112 (112) | no |
| graph cleanup | 0.00 | 10,801 | 153,115 (101) | no |
| fact conflicts | 0.33 | 11,014 | 114,432 (61) | yes |
| interrupted jobs | 0.00 | 12,789 | 102,463 (55) | no |
| secret detection | 0.00 | 13,953 | 148,477 (86) | no |
| token signing | 0.00 | 9,456 | 100,344 (44) | no |

## Caveats

- The default case file labels Synapse's own code and was written by the same authors, so it is a
  self-evaluation, not an independent benchmark. Bring your own case file with `--cases`.
- One repository and a small number of queries; differences of one or two cases are noise.
