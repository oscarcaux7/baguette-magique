| candidat | taille | A groupé (réels) | B inter-jours | C robustesse (moy.) | pire perturbation |
|---|---|---|---|---|---|
| feat_mlp | 1894 param. | 98.9% (4/370 err.) | 95.0% (10/202) | 97.5% | rapide x1,3 95% |
| cnn1d | 8710 param. | 99.2% (3/370 err.) | 96.0% (8/202) | 99.0% | rotation 25° 98% |
| cnn1d_int8 | 9240 o | 99.2% (3/370 err.) | 96.0% (8/202) | 99.1% | rotation 25° 98% |
| dstcn | 6470 param. | 99.2% (3/370 err.) | 96.0% (8/202) | 99.1% | rotation 25° 99% |
| gru | 4038 param. | 99.2% (3/370 err.) | 89.1% (22/202) | 92.5% | rotation 25° 86% |
| cnn1d_reels_seuls | idem cnn1d | 98.9% (4/370 err.) | 96.0% (8/202) | 96.1% | rotation 25° 85% |

Robustesse détaillée :

| candidat | rotation 25° | lent x0,7 | rapide x1,3 | décalé 0,4 s | bruit x3 |
|---|---|---|---|---|---|
| feat_mlp | 98% | 97% | 95% | 99% | 99% |
| cnn1d | 98% | 99% | 99% | 99% | 99% |
| cnn1d_int8 | 98% | 99% | 99% | 99% | 99% |
| dstcn | 99% | 99% | 99% | 99% | 99% |
| gru | 86% | 89% | 98% | 90% | 99% |
| cnn1d_reels_seuls | 85% | 99% | 99% | 99% | 99% |

D. Découpage aléatoire NON groupé, test mêlant synthétiques (à ne pas faire) : 99.8%
