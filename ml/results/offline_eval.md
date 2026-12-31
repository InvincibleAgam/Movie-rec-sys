# Offline evaluation (MovieLens 1M, k=10)

Global time-based split. Validation: fit before 2000-12-02, evaluate until 2000-12-29. Test: fit before 2000-12-29, evaluate on everything after. Relevant = a future rating >= 4. Users are bucketed by ratings before the test cutoff. Cold users fall back to popularity for item-item CF and BPR-MF.

## Recall@10 (test window)

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.0525 | 0.0760 | 0.0502 | 0.0521 |
| item-item CF | 0.0557 | 0.0760 | 0.0489 | 0.0558 |
| BPR-MF | 0.0572 ± 0.0011 | 0.0760 ± 0.0000 | 0.0604 ± 0.0026 | 0.0563 ± 0.0014 |
| two-tower | 0.0583 ± 0.0006 | 0.0682 ± 0.0007 | 0.0696 ± 0.0014 | 0.0570 ± 0.0006 |

## NDCG@10 (test window)

| model | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity | 0.2071 | 0.4588 | 0.2456 | 0.1966 |
| item-item CF | 0.2050 | 0.4588 | 0.2259 | 0.1961 |
| BPR-MF | 0.2203 ± 0.0022 | 0.4588 ± 0.0000 | 0.2651 ± 0.0018 | 0.2096 ± 0.0025 |
| two-tower | 0.1845 ± 0.0026 | 0.4261 ± 0.0101 | 0.2586 ± 0.0096 | 0.1709 ± 0.0032 |

## Settings picked on the validation window

- item-item CF: neighbors=50
- BPR-MF: epochs=4
- two-tower: epochs=7

± is the standard deviation over training seeds.
