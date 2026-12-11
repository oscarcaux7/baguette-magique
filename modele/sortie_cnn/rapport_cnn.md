# CNN 1D int8, rapport d'entraînement (2026-12-11 16:54)

* Données : `data/traite/data_oscar` (1200 fichiers, dont 185 réels) ; exclus de l'entraînement : expe/expe_024.csv (et leurs variantes), mais gardés dans le test.
* Prétraitement : fenêtre 2 s recentrée sur l'énergie gyro, z-score par axe (stats des réels).
* Architecture : Conv1d 6→16 (k7, pas 2) → Conv1d 16→32 (k5, pas 2) → Conv1d 32→32 (k5, pas 2), BatchNorm fusionnée, ReLU, moyenne globale, dense 32→6. 8710 paramètres.
* int8 : poids par canal, activations par tenseur, calibration sur les réels du train. **9240 octets de poids**, 3200 octets de tampons d'activations, 323392 multiplications-accumulations par inférence.

## Évaluation honnête : validation croisée groupée, 5 plis, essais réels seulement

Chaque essai réel est prédit par un modèle entraîné sans lui ni ses variantes synthétiques.

| | précision |
|---|---|
| CNN int8 (ce qui tourne sur la carte) | **99.5%** (1 erreurs sur 185) |
| même CNN en float | 99.5% |
| modèle final sur ses propres données (optimiste, pour info) | 99.5% |

### Matrice de confusion (int8, hors pli)

| vrai \ prédit | bruit | cercle | eclair | expe | huit | triangle | rappel |
|---|---|---|---|---|---|---|---|
| **bruit** | 31 | · | · | · | · | · | 100% |
| **cercle** | · | 34 | · | · | · | · | 100% |
| **eclair** | · | · | 31 | · | · | · | 100% |
| **expe** | 1 | · | · | 26 | · | · | 96% |
| **huit** | · | · | · | · | 26 | · | 100% |
| **triangle** | · | · | · | · | · | 36 | 100% |
| précision | 97% | 100% | 100% | 100% | 100% | 100% | |

Erreurs : `expe/expe_024.csv` → bruit (p=0.94)

### Seuil de rejet

Seuil exporté **0.65** (choix d'Oscar, réglable à chaud avec SEUIL ; celui qui garderait 99% des bonnes réponses hors pli serait 0.80) : 100% des essais acceptés, 99.5% justes parmi eux.

| seuil | essais acceptés | justes parmi eux |
|---|---|---|
| 0.0 | 100% | 99.5% |
| 0.4 | 100% | 99.5% |
| 0.5 | 100% | 99.5% |
| 0.6 | 100% | 99.5% |
| 0.7 | 100% | 99.5% |
| 0.8 | 99% | 99.5% |
| 0.9 | 99% | 99.5% |
