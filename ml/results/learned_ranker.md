# Learned ranker over four retrievers (MovieLens 1M, k=10)

Candidates: the top 50 from each retriever, merged. The ranker trains on warm validation users (fit before 2000-12-02) with liked-in-window labels and is scored on test users (fit before 2000-12-29). Retriever settings from offline_eval.json: {'bpr': 4, 'two_tower': 7, 'neighbors': 50}. Cold users get popularity in every merged arm. Seeds completed: 3.

## Recall@10 (test window)

| arm | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.0525 ± 0.0000 | 0.0760 ± 0.0000 | 0.0502 ± 0.0000 | 0.0521 ± 0.0000 |
| item-item CF | 0.0557 ± 0.0000 | 0.0760 ± 0.0000 | 0.0489 ± 0.0000 | 0.0558 ± 0.0000 |
| BPR-MF | 0.0572 ± 0.0011 | 0.0760 ± 0.0000 | 0.0604 ± 0.0026 | 0.0563 ± 0.0014 |
| two-tower | 0.0583 ± 0.0006 | 0.0682 ± 0.0007 | 0.0696 ± 0.0014 | 0.0570 ± 0.0006 |
| reciprocal rank fusion (untrained) | 0.0600 ± 0.0006 | 0.0760 ± 0.0000 | 0.0629 ± 0.0020 | 0.0592 ± 0.0006 |
| learned linear | 0.0658 ± 0.0013 | 0.0760 ± 0.0000 | 0.0669 ± 0.0013 | 0.0654 ± 0.0013 |
| learned linear, no two-tower | 0.0593 ± 0.0061 | 0.0760 ± 0.0000 | 0.0632 ± 0.0030 | 0.0584 ± 0.0069 |
| learned linear, no BPR-MF | 0.0646 ± 0.0025 | 0.0760 ± 0.0000 | 0.0661 ± 0.0014 | 0.0642 ± 0.0029 |
| learned MLP | 0.0703 ± 0.0013 | 0.0760 ± 0.0000 | 0.0710 ± 0.0021 | 0.0701 ± 0.0015 |
| learned MLP, no two-tower | 0.0598 ± 0.0051 | 0.0760 ± 0.0000 | 0.0637 ± 0.0032 | 0.0590 ± 0.0054 |
| learned MLP, no BPR-MF | 0.0677 ± 0.0039 | 0.0760 ± 0.0000 | 0.0687 ± 0.0022 | 0.0674 ± 0.0045 |

## NDCG@10 (test window)

| arm | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.2071 ± 0.0000 | 0.4588 ± 0.0000 | 0.2456 ± 0.0000 | 0.1966 ± 0.0000 |
| item-item CF | 0.2050 ± 0.0000 | 0.4588 ± 0.0000 | 0.2259 ± 0.0000 | 0.1961 ± 0.0000 |
| BPR-MF | 0.2203 ± 0.0022 | 0.4588 ± 0.0000 | 0.2651 ± 0.0018 | 0.2096 ± 0.0025 |
| two-tower | 0.1845 ± 0.0026 | 0.4261 ± 0.0101 | 0.2586 ± 0.0096 | 0.1709 ± 0.0032 |
| reciprocal rank fusion (untrained) | 0.2239 ± 0.0016 | 0.4588 ± 0.0000 | 0.2628 ± 0.0035 | 0.2138 ± 0.0017 |
| learned linear | 0.2139 ± 0.0036 | 0.4588 ± 0.0000 | 0.2727 ± 0.0038 | 0.2018 ± 0.0039 |
| learned linear, no two-tower | 0.2003 ± 0.0109 | 0.4588 ± 0.0000 | 0.2648 ± 0.0027 | 0.1872 ± 0.0122 |
| learned linear, no BPR-MF | 0.2058 ± 0.0021 | 0.4588 ± 0.0000 | 0.2711 ± 0.0068 | 0.1928 ± 0.0023 |
| learned MLP | 0.2074 ± 0.0025 | 0.4588 ± 0.0000 | 0.2666 ± 0.0062 | 0.1950 ± 0.0024 |
| learned MLP, no two-tower | 0.2071 ± 0.0052 | 0.4588 ± 0.0000 | 0.2619 ± 0.0034 | 0.1951 ± 0.0061 |
| learned MLP, no BPR-MF | 0.2078 ± 0.0068 | 0.4588 ± 0.0000 | 0.2697 ± 0.0096 | 0.1952 ± 0.0084 |

## Candidate pool recall (warm test users)

Share of each user's liked movies that reach the merged pool: the ceiling for any ranker.

- all four: 0.2936
- without two-tower: 0.2431
- without BPR-MF: 0.2800

## Learned linear weights (standardised features, mean over seeds)

- log popularity: +0.311
- two-tower score: +0.295
- release year: +0.234
- BPR score: +0.192
- item-item CF score: -0.183
- BPR 1/rank: +0.092
- two-tower 1/rank: +0.060
- popularity 1/rank: -0.058
- genre match: +0.054
- item-item CF 1/rank: +0.029
- log history length: +0.002

± is the standard deviation over seeds (retriever training and ranker initialisation).
