# Calibration du MPU6050 : méthode commune

À proposer à la classe pour qu'elle soit **identique pour tous**. Code : `collecte/calibration.py`, interface : onglet Calibration de la page locale.

## Ce qu'on corrige, et ce qu'on ne corrige pas

```
a_cal = (a_brut - accel_offset_g) / accel_echelle      (par axe x, y, z)
g_cal =  g_brut - gyro_biais_dps
```

* **Biais gyro** : au repos, un MPU6050 lit souvent 1 à 3 °/s au lieu de 0. Il dérive avec la température et d'un jour à l'autre.
* **Offset et échelle de l'accéléromètre** : quelques centièmes de g d'offset, 1 à 3 % d'erreur d'échelle selon les modules.
* Pas corrigé : le désalignement entre axes, la dérive en température pendant la séance, le montage de travers sur la règle. Ce sont des effets plus petits ou qu'on traite autrement (le repère de la baguette, mesuré à part, dit comment le module est monté).

## Mode opératoire

1. Brancher, laisser chauffer 2 à 3 minutes (le biais gyro bouge pendant la mise en température).
2. **Gyro** : baguette posée, on ne touche à rien, 3 s. Mesure refusée si ça bouge (écart type gyro > 1,5 °/s ou accel > 0,03 g).
3. **Accéléro, 6 positions** : chaque axe vers le haut puis vers le bas, 2 s chacune, immobile (appuyer contre un livre ou un mur pour être vraiment droit).

| code | pose |
|---|---|
| z+ | à plat, puce vers le haut |
| z− | à plat, puce vers le bas |
| x+ | debout, pointe vers le plafond |
| x− | debout, pointe vers le sol |
| y+ | sur la tranche, bord gauche en haut |
| y− | sur la tranche, bord droit en haut |

   Pour chaque axe : `offset = (m₊ + m₋) / 2` et `échelle = (m₊ − m₋) / 2`. Cette formule ne suppose pas que la table est horizontale : une petite inclinaison se compense entre les deux poses.
4. La page reconnaît l'axe du capteur qui voit la gravité et range la pose à sa place : le module peut être soudé dans n'importe quel sens. Le passage aux axes de la baguette (+X pointe, +Y gauche, +Z composants) est un fichier à part, `orientation_<id_capteur>_<date>.json`, mesuré avec deux poses (pointe vers le plafond, à plat composants en haut) dans la carte « Repère de la baguette ». Une fois le repère mesuré, les consignes des 6 positions sont données en poses de la baguette.
5. Contrôle : la norme corrigée de chaque pose doit valoir 1,000 g à ±0,01 près.

Méthodes de secours : **une seule pose** (à plat de préférence, échelle laissée à 1, table supposée horizontale) et **gyro seul** (refait le biais gyro en gardant l'accéléro de la dernière calibration du même capteur). Le minimum conseillé : 6 positions une fois par capteur, puis gyro seul au début de chaque séance.

## Où c'est stocké, et pourquoi les CSV restent bruts

* `data/calibration/MPU-03_20261209T131500.json` : une calibration par fichier, jamais réécrite. Il contient les coefficients, les mesures brutes de chaque pose, la méthode, les plages du capteur et la formule.
* À l'ouverture d'une session, la dernière calibration du capteur est **copiée** dans le dossier de session (`calibration.json`) et référencée dans `session.json` (`"calibration": {"origine": ..., "appliquee_aux_csv": false}`).
* Les CSV de `data/brut/` restent exactement ce que le firmware a envoyé. Raisons : une calibration ratée ou une méthode qui change ne détruit aucune donnée ; tout le monde a le même format brut quel que soit son niveau de soin ; et on peut comparer avec et sans calibration dans le notebook.
* Dans le notebook : `calibration.appliquer_session(dossier_session, X)` applique la calibration d'une session à un tableau `(n, 7)` avant la normalisation.

## Point à trancher avec la classe

Si le modèle est entraîné sur des données calibrées, **la carte doit appliquer la même correction en embarqué**, avec les coefficients de son propre capteur. Ça veut dire un fichier de constantes par carte dans le firmware d'inférence. Si la classe ne veut pas gérer ça, il vaut mieux entraîner sur les données brutes et compter sur la normalisation et la variété des capteurs (une dizaine de modules différents dans la classe, c'est justement une bonne augmentation de données).
