# Recall at the candidate-pool size (MovieLens 1M, test window)

Same models, settings and seeds as offline_eval.md; only k changes. The app's generators each return 24 candidates at the default limit, so Recall@24 is the retrieval-stage number.

## Recall@10

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.0525 | 0.0760 | 0.0502 | 0.0521 |
| item-item CF | 0.0557 | 0.0760 | 0.0489 | 0.0558 |
| BPR-MF | 0.0572 ± 0.0011 | 0.0760 ± 0.0000 | 0.0604 ± 0.0026 | 0.0563 ± 0.0014 |
| two-tower | 0.0583 ± 0.0006 | 0.0682 ± 0.0007 | 0.0696 ± 0.0014 | 0.0570 ± 0.0006 |

## Recall@24

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.1031 | 0.1451 | 0.1168 | 0.1007 |
| item-item CF | 0.0998 | 0.1451 | 0.0989 | 0.0987 |
| BPR-MF | 0.1106 ± 0.0014 | 0.1451 ± 0.0000 | 0.1173 ± 0.0039 | 0.1090 ± 0.0012 |
| two-tower | 0.1055 ± 0.0034 | 0.1405 ± 0.0062 | 0.1210 ± 0.0049 | 0.1031 ± 0.0032 |

## Recall@50

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.1744 | 0.2365 | 0.2066 | 0.1697 |
| item-item CF | 0.1604 | 0.2365 | 0.1718 | 0.1573 |
| BPR-MF | 0.1851 ± 0.0011 | 0.2365 ± 0.0000 | 0.2054 ± 0.0040 | 0.1817 ± 0.0010 |
| two-tower | 0.1748 ± 0.0010 | 0.2337 ± 0.0044 | 0.1986 ± 0.0081 | 0.1710 ± 0.0003 |

Recall@10 vs offline_eval.json: popularity 0.0525 vs 0.0525; item-item CF 0.0557 vs 0.0557; BPR-MF 0.0572 vs 0.0572; two-tower 0.0583 vs 0.0583.
± is the standard deviation over training seeds.
