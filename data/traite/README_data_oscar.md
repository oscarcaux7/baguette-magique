# Dataset MPU6050 : mouvements (données d'Oscar)

Données IMU d'Oscar : MPU6050 sur une Seeed XIAO ESP32S3, **100 Hz** (comme la majorité de la classe ; seules `data_paco` et `data_romain` sont à 300 Hz), captures de 2 s, soit **200 lignes** par répétition.

**Ce jeu mélange des répétitions réelles et des répétitions synthétiques.** Chaque fichier dit lequel il est, de trois façons : sa colonne `session_id`, son numéro, et `classes/correspondance.csv`.

## Ce qui est réel et ce qui est simulé

| Classe | Réelles | Synthétiques | Fichiers réels | Fichiers synthétiques |
|---|---|---|---|---|
| bruit | 31 | 169 | `bruit_001` à `bruit_031` | `bruit_032` à `bruit_200` |
| cercle | 34 | 166 | `cercle_001` à `cercle_034` | `cercle_035` à `cercle_200` |
| eclair | 31 | 169 | `eclair_001` à `eclair_031` | `eclair_032` à `eclair_200` |
| expe | 27 | 173 | `expe_001` à `expe_027` | `expe_028` à `expe_200` |
| huit | 26 | 174 | `huit_001` à `huit_026` | `huit_027` à `huit_200` |
| triangle | 36 | 164 | `triangle_001` à `triangle_036` | `triangle_037` à `triangle_200` |
| **total** | **185** | **1015** | | |

* Une répétition **réelle** a un `session_id` de la forme `oscar_20261209T170858` (le lot de collecte), ou `oscar_rejets_20261211T1426` pour les 31 `bruit` réels. Ses valeurs sont exactement celles du CSV brut, seules les colonnes ont été mises au format du dépôt.
* Une répétition **synthétique** a `session_id = oscar_synth_oscar_augment_v1`.
* Les 31 `bruit` réels sont des captures où la baguette était **posée sur la table, sans geste** (une série `expe` ratée du 11 décembre, 14 h 26, réétiquetée `bruit`). Elles ne montrent qu'une seule position : la variété de la classe `bruit` vient surtout de la simulation.

`classes/correspondance.csv` donne pour chaque fichier : `origine` (`reel` ou `synthetique`), `source` (le fichier brut d'origine, dans `raw/`), `methode`, `parametres` (tirage exact de l'augmentation) et `alertes_collecte` (avertissements de la page de collecte pour les réels, par exemple « fin coupée »).

## Comment les synthétiques sont faits

Tout est généré par `scripts/augmenter_dataset.py` avec la graine `20261211` : relancer le script redonne les mêmes fichiers octet pour octet.

**Gestes** (cercle, eclair, expe, huit, triangle) : chaque synthétique est une variante d'un vrai essai d'Oscar, et chaque vrai essai sert le même nombre de fois à un près (4 à 7 fois selon la classe). Transformations, toutes petites pour rester dans la classe :

1. time warping lisse (vitesse locale ×0,8 à ×1,2) et durée globale ±8 % ; le gyro est multiplié par la vitesse locale (aller plus vite, c'est tourner plus vite) ;
2. décalage dans la fenêtre de ±100 ms (bords prolongés) ;
3. amplitude ±10 % sur le gyro et sur la partie dynamique de l'accéléro (la gravité, isolée par un passe-bas à 1,5 Hz, n'est pas mise à l'échelle) ;
4. rotation 3D aléatoire du repère jusqu'à 10° (capteur monté ou baguette tenue un peu autrement), appliquée de la même façon à l'accéléro et au gyro ;
5. biais gyro qui dérive de ±0,4 °/s et bruit capteur ajouté avec le même spectre que le vrai (1 à 3 fois le bruit mesuré) ; quantification au LSB et saturation du capteur.

Contrôle : un plus proche voisin appris sur les seuls réels reclasse 99 à 100 % des synthétiques de chaque geste dans leur classe d'origine, et les statistiques par classe (pics gyro, écarts types) restent à quelques % des réels.

**Bruit** : simulation physique, à partir d'un modèle du capteur mesuré sur les vraies données (bruit, biais gyro, échelle de l'accéléro, tremblement de la main) :

* `posee` (35 %) : face composants en haut, retournée ou sur la tranche, table inclinée jusqu'à 5° ;
* `tenue` (45 %) : orientation tirée parmi 121 vraies prises en main d'Oscar (début immobile des essais) ±15°, tremblement 6 à 12 Hz et dérive lente, à l'amplitude mesurée au début des essais (environ 1,7 °/s et 0,02 g) ;
* `reajuste` (20 %) : comme `tenue`, plus un petit mouvement lent de 5 à 25° à moins de 40 °/s, sous le seuil « geste » de la collecte (50 °/s).

La gravité vue par l'accéléro tourne exactement comme l'indique le gyro simulé (orientation intégrée). Le modèle de capteur estimé est dans `modele_capteur.json`.

## Organisation

- `raw/oscar/brut/` : les CSV bruts d'Oscar, copiés **sans aucune modification** (`oscar_<classe>_NNN.csv`, colonnes `t_us,ax,ay,az,gx,gy,gz`), avec `essais.csv` (session, horodatage, alertes) et `orientation.json` par classe.
- `raw/oscar/rejets/` : les essais ratés, dont les 31 captures « baguette posée » ; `rejets.csv` dit pourquoi.
- `raw/oscar/calibration/` : repères capteur vers baguette mesurés.
- `classes/<classe>/<classe>_NNN.csv` : une répétition par fichier, **non normalisée**.
- `classes/correspondance.csv` : origine de chaque fichier.
- `normalized/classes/<classe>/<classe>_NNN.csv` : les mêmes fichiers en z-score par axe.
- `normalized/normalization.json` et `normalized/imu_norm.h` : moyennes et écarts types (JSON et en-tête C pour le firmware).
- `scripts/augmenter_dataset.py` : le script de génération.

## Colonnes

| Colonne | Contenu |
|---|---|
| `session_id`, `segment_id`, `label`, `sample_idx` | séance (lot de collecte, ou `oscar_synth_...`), numéro de l'essai, classe, index de l'échantillon |
| `t` | temps en secondes depuis le début de la répétition (0 à 1,99 s) |
| `ax`, `ay`, `az` | accélération en g (plage ±8 g) |
| `gx`, `gy`, `gz` | vitesse angulaire en °/s (plage ±1000 °/s) |

## Différences avec les autres branches (à lire avant de mélanger)

* **Fréquence** : 100 Hz ici comme chez la plupart des autres ; seules `data_paco` et `data_romain` sont à 300 Hz et doivent être rééchantillonnées avant d'être mélangées à celles-ci.
* **Capteur non calibré** : les axes sont ceux du capteur (pas ceux de la baguette), le gyro garde son biais (environ −4,0 / +0,8 / −0,2 °/s) et l'accéléro lit environ 1,10 g au repos. Le repère vers la baguette est dans `raw/oscar/calibration/` (x_baguette = y_capteur, y_baguette = −x_capteur, z_baguette = z_capteur).
* **Plages** : ±8 g et ±1000 °/s (±2 g et ±250 °/s chez Paco).
* **Normalisation** : ici, moyennes et écarts types calculés sur les **185 répétitions réelles d'Oscar seulement** (pas sur les synthétiques, qui en dérivent). Les branches `data_paco` et `data_romain` utilisent la normalisation de Romain : pour mélanger les jeux, repartir de `classes/` (brut) et appliquer une seule et même paire moyenne/écart type.

| Axe | Moyenne | Écart-type |
|---|---|---|
| ax (g) | 0.07439 | 0.38966 |
| ay (g) | 0.09275 | 0.29139 |
| az (g) | 1.01071 | 0.55812 |
| gx (°/s) | -10.3587 | 80.0913 |
| gy (°/s) | -4.9245 | 34.8836 |
| gz (°/s) | -0.2196 | 57.0124 |

Sur l'ensemble réel + synthétique, les z-scores ont une moyenne de −0,11 à +0,14 et un écart type de 1,03 à 1,16 : c'est normal, la classe `bruit` simulée pèse plus que dans les réels.

## Limites

* Les synthétiques n'ajoutent pas de **nouvelle information sur le geste** : ce sont des variantes des 154 gestes réels d'une seule personne. Pour évaluer un modèle, garder un test fait **uniquement de réels**, et ne jamais mettre dans le test un réel dont une variante synthétique est dans l'entraînement (colonne `source` de `correspondance.csv`).
* Certains réels portent des alertes de collecte (« fin coupée », « départ pas immobile ») : ils sont gardés, l'alerte est recopiée dans `correspondance.csv`.
