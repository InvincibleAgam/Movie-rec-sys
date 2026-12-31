# Offline evaluation (MovieLens 1M, k=10)

Global time-based split. Validation: fit before 2000-12-02, evaluate until 2000-12-29. Test: fit before 2000-12-29, evaluate on everything after. Relevant = a future rating >= 4. Users are bucketed by ratings before the test cutoff. Cold users fall back to popularity for item-item CF and BPR-MF.

## Recall@10 (test window)

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.0525 | 0.0760 | 0.0502 | 0.0521 |
| item-item CF | 0.0557 | 0.0760 | 0.0489 | 0.0558 |
| BPR-MF | 0.0572 ± 0.0011 | 0.0760 ± 0.0000 | 0.0604 ± 0.0026 | 0.0563 ± 0.0014 |
| two-tower | 0.0552 ± 0.0030 | 0.0736 ± 0.0020 | 0.0679 ± 0.0050 | 0.0535 ± 0.0030 |

## NDCG@10 (test window)

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.2071 | 0.4588 | 0.2456 | 0.1966 |
| item-item CF | 0.2050 | 0.4588 | 0.2259 | 0.1961 |
| BPR-MF | 0.2203 ± 0.0022 | 0.4588 ± 0.0000 | 0.2651 ± 0.0018 | 0.2096 ± 0.0025 |
| two-tower | 0.1819 ± 0.0032 | 0.4602 ± 0.0088 | 0.2539 ± 0.0075 | 0.1676 ± 0.0031 |

## Settings picked on the validation window

- item-item CF: neighbors=50
- BPR-MF: epochs=4
- two-tower: epochs=6

Settings were chosen by validation Recall@10 (warm users).
± is the standard deviation over training seeds.
