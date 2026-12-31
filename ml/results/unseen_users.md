# Users the models never trained on (MovieLens 1M, k=10)

Test: fit before 2000-12-29, evaluate after. The 1188 evaluated users are split into 2 groups; each model trains without one group (on 85.5% of the fit ratings), scores that group as unseen users, and scores the next group as seen users. Epochs from results/offline_eval.json: {'bpr': 4, 'two_tower': 7}. Fold-in steps picked on validation: 400. Seeds completed: 3.

## Recall@10 (test window)

| arm | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity, trained without the user | 0.0524 ± 0.0000 | 0.0733 ± 0.0000 | 0.0522 ± 0.0000 | 0.0518 ± 0.0000 |
| BPR-MF, user in training (learned vector) | 0.0572 ± 0.0009 | 0.0733 ± 0.0000 | 0.0587 ± 0.0022 | 0.0566 ± 0.0008 |
| BPR-MF, user not in training (fold-in) | 0.0590 ± 0.0014 | 0.0733 ± 0.0000 | 0.0626 ± 0.0019 | 0.0582 ± 0.0014 |
| BPR-MF, user not in training, 0 fold-in steps (~ item bias only) | 0.0619 ± 0.0014 | 0.0733 ± 0.0000 | 0.0529 ± 0.0010 | 0.0625 ± 0.0015 |
| two-tower, user in training | 0.0549 ± 0.0010 | 0.0706 ± 0.0019 | 0.0699 ± 0.0026 | 0.0531 ± 0.0014 |
| two-tower, user not in training | 0.0545 ± 0.0014 | 0.0677 ± 0.0011 | 0.0686 ± 0.0041 | 0.0529 ± 0.0013 |
| two-tower, user not in training, no demographics (as serve.py) | 0.0528 ± 0.0031 | 0.0728 ± 0.0039 | 0.0682 ± 0.0011 | 0.0508 ± 0.0034 |

## NDCG@10 (test window)

| arm | all (n=1188) | cold (0) (n=29) | sparse (1-19) (n=99) | active (20+) (n=1060) |
|---|---|---|---|---|
| popularity, trained without the user | 0.2054 ± 0.0000 | 0.4539 ± 0.0000 | 0.2460 ± 0.0000 | 0.1948 ± 0.0000 |
| BPR-MF, user in training (learned vector) | 0.2183 ± 0.0012 | 0.4539 ± 0.0000 | 0.2594 ± 0.0057 | 0.2080 ± 0.0013 |
| BPR-MF, user not in training (fold-in) | 0.2199 ± 0.0027 | 0.4539 ± 0.0000 | 0.2697 ± 0.0032 | 0.2088 ± 0.0027 |
| BPR-MF, user not in training, 0 fold-in steps (~ item bias only) | 0.1790 ± 0.0033 | 0.4539 ± 0.0000 | 0.2122 ± 0.0050 | 0.1683 ± 0.0034 |
| two-tower, user in training | 0.1823 ± 0.0005 | 0.4369 ± 0.0058 | 0.2596 ± 0.0057 | 0.1682 ± 0.0005 |
| two-tower, user not in training | 0.1825 ± 0.0009 | 0.4153 ± 0.0052 | 0.2479 ± 0.0126 | 0.1701 ± 0.0007 |
| two-tower, user not in training, no demographics (as serve.py) | 0.1751 ± 0.0020 | 0.4487 ± 0.0098 | 0.2427 ± 0.0067 | 0.1613 ± 0.0019 |

Validation Recall@10 by fold-in steps (unseen users; 0 is the item-bias-only reference, not a candidate): 0: 0.0737, 25: 0.0632, 50: 0.0625, 100: 0.0621, 200: 0.0638, 400: 0.0640, 800: 0.0633, 1600: 0.0623, 3200: 0.0614.

± is the standard deviation over training seeds. Cold users have no history: BPR gives them popularity, the two-tower model embeds an empty history.
