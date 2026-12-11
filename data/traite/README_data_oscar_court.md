# Données d'Oscar

MPU6050 sur une Seeed XIAO ESP32S3, **100 Hz**, répétitions de **2 s** (200 lignes).

| Classe | Répétitions |
|---|---|
| bruit | 200 |
| cercle | 200 |
| eclair | 200 |
| expe | 200 |
| huit | 200 |
| triangle | 200 |

`bruit` : aucun geste (baguette posée ou tenue immobile).

## Organisation

- `classes/<classe>/<classe>_NNN.csv` : une répétition par fichier, **non normalisée**.
- `normalized/classes/<classe>/<classe>_NNN.csv` : les mêmes fichiers, **z-score par axe** (moyenne 0, écart type 1).
- `normalized/normalization.json` et `normalized/imu_norm.h` : moyennes et écarts types utilisés (JSON, et en-tête C pour le firmware).
- `raw/oscar/` : CSV bruts d'origine de la collecte.
- `classes/correspondance.csv` : jeu incluant de l'augmentation de données ; l'origine de chaque répétition y est indiquée.
- `scripts/augmenter_dataset.py` : script de génération (graine 20261211).

## Colonnes

`session_id, segment_id, label, sample_idx, t, ax, ay, az, gx, gy, gz`

- `t` en secondes depuis le début de la répétition.
- `ax, ay, az` en g (plage ±8 g), `gx, gy, gz` en °/s (plage ±1000 °/s).
- Axes du capteur, non calibré (gyro avec son biais).
