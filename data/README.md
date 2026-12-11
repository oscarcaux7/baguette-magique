# Données

* `brut/` : les essais réussis, un CSV par mouvement, écrits par la page locale : `oscar/cercle/oscar_cercle_001.csv` à `oscar_cercle_200.csv`, avec dans chaque dossier de classe `essais.csv` (session S1 à S4, horodatage, calibration et repère actifs, alertes), `calibration.json` et `orientation.json` (copies), et `oscar/profil.json`. `capture_geste.py` écrit encore le format commun de la classe (`G03_P07_S1/...`). Les CSV sont bruts (axes du capteur, jamais calibrés). Ne jamais les modifier à la main.
* `rejets/` : essais ratés ou annulés (`oscar/cercle/oscar_cercle_rejet_<date>.csv`, journal `oscar/rejets.csv`). Hors de `brut/` pour que l'entraînement ne les lise jamais ; gardés pour l'analyse des ratés.
* `calibration/` : une calibration JSON par capteur et par passage (`MPU-01_20261209T131500.json`) et un repère capteur -> baguette (`orientation_MPU-01_20261209T131000.json`), jamais réécrits.
* `traite/` : ce que produit le notebook (`dataset_clean.npz`, statistiques de normalisation, `imu_norm.h`).
