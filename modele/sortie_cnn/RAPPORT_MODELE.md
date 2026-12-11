# Baguette magique : choix et entraînement du modèle de gestes (11 déc. 2026)

**En bref.** Modèle retenu : un petit CNN 1D écrit et entraîné ici (aucun modèle pré-entraîné), quantifié en int8 avec un moteur C fait main. 9,2 Ko de poids, 3,2 Ko de RAM d'activations, environ 0,32 million de multiplications par geste. Sur les 185 essais réels, évalués sans aucune fuite des synthétiques, il fait **99,5 %** (1 erreur, et c'est l'étiquette qui est fausse). Le C est identique à Python au bit près, et le sketch compile pour la XIAO ESP32S3 (318 Ko de flash, 15 %).

**Mais soyons francs :** ce jeu est trop facile pour départager les architectures. Une seule personne, deux jours, 154 gestes réels, et tous les candidats tombent entre 99 et 99,5 %. Ce chiffre ne prédit pas ce qui se passera dans la main de quelqu'un d'autre. Le vrai test, c'est le dataset de la classe en laissant une personne de côté.

## 1. Ce que dit la littérature (recherche web)

* **CNN 1D contre LSTM sur ESP32.** Une étude de 2026 sur cinq jeux de capteurs trouve que le CNN 1D est aussi précis ou meilleur que le LSTM (environ 95 % contre 89 %). Il prend 35 % de RAM en moins et passe de 2 s à 28 ms d'inférence. Le passage en int8 ne coûte presque rien au CNN, mais fait nettement chuter le LSTM. [arXiv 2603.04860](https://arxiv.org/html/2603.04860v1)
* **LSTM sur microcontrôleur pour les gestes.** C'est faisable (418 ms pour 4 s de signal sur un STM32L4), mais lent. [Sensors 2025](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12197242/)
* **TCN, convolutions dilatées et depthwise.** Elles sont compactes et efficaces pour les séries temporelles. Je n'ai trouvé aucun banc d'essai TCN publié sur geste IMU et MCU. [revue ML sur MCU](https://arxiv.org/pdf/2205.14550)
* **Caractéristiques et arbre ou petit réseau.** C'est souvent le meilleur choix quand il y a peu de données. Le CNN prend l'avantage surtout quand les données augmentent. [EMG/IMU 2025](https://arxiv.org/html/2512.07997)
* **ESP32S3.** TFLite Micro avec ESP-NN est la voie officielle ([tutoriel Espressif](https://developer.espressif.com/blog/2026/04/gesture-recognition-based-on-tflite/)). Ici je ne l'utilise pas : TensorFlow n'est pas nécessaire, et un réseau de 3 convolutions s'écrit en 100 lignes de C qu'on peut vérifier contre Python.

## 2. Protocole d'évaluation (le point qui compte)

* On teste **uniquement sur des essais réels**.
* Le découpage est **groupé par essai source**. Quand un essai réel est en test, ses 4 à 7 variantes synthétiques sortent toutes de l'entraînement (colonne `source` de `correspondance.csv`, avec une assertion dans le code).
* Les hyperparamètres sont fixés d'avance et identiques pour tous les plis.
* Quatre épreuves (`modele/comparer_modeles.py`, 5 plis × 2 répétitions) :
  * **A.** Validation croisée groupée.
  * **B.** Inter-jours : cercle, éclair et triangle ont été faits le 9 et le 11 déc. On entraîne sans les réels d'un jour, puis on teste sur ce jour-là.
  * **C.** Robustesse : les essais de test sont perturbés (prise tournée de 25°, geste 30 % plus lent ou plus rapide, décalé de 0,4 s, bruit ×3).
  * **D.** Le piège : un découpage aléatoire des 1200 fichiers, sans groupes.

## 3. Résultats

| candidat | taille | A groupé (370 prédictions) | B inter-jours | C robustesse | pire cas |
|---|---|---|---|---|---|
| caractéristiques + MLP (l'ancien) | 1 894 param. | 98,9 % | 95,0 % | 97,5 % | rapide 95 % |
| **CNN 1D (retenu)** | 8 710 param. | 99,2 % | 96,0 % | 99,0 % | rotation 98 % |
| CNN 1D **int8** | 9 240 octets | 99,2 % | 96,0 % | 99,1 % | rotation 98 % |
| TCN depthwise separable | 6 470 param. | 99,2 % | 96,0 % | 99,1 % | rotation 99 % |
| GRU 32 | 4 038 param. | 99,2 % | 89,1 % | 92,5 % | rotation 86 % |
| CNN 1D sans synthétiques | 8 710 param. | 98,9 % | 96,0 % | 96,1 % | rotation 85 % |
| *découpage aléatoire non groupé (faux)* | | *99,8 %* | | | |

Ce qu'on en tire :

1. **Sur des données propres, tout se vaut.** Les erreurs de A et de B sont les mêmes pour tous les modèles : ce sont les essais, pas les architectures, qui posent problème.
2. **Le GRU est le premier écarté.** Il perd 7 points en inter-jours et s'effondre quand on tourne la prise. Il est aussi le plus lent et le plus fragile en int8, comme le dit la littérature.
3. **Les synthétiques ne gonflent pas le score A, ils servent à la robustesse.** Sans eux, le CNN tombe à 85 % quand la prise est tournée de 25°. C'est leur vraie valeur.
4. **Le piège D ne gonfle que de 0,6 point ici**, parce que le jeu est facile. Sur le jeu de la classe, l'écart sera bien plus grand. Garde le découpage groupé.
5. **Le CNN contre le TCN : égalité.** Je retiens le CNN, plus simple à passer en int8 (pas de connexions résiduelles à requantifier). Le TCN reste le plan B si le test « une personne de côté » demande plus de champ réceptif.

## 4. Modèle retenu (`modele/entrainer_cnn.py`)

Conv1d 6→16 (k7, pas 2) → Conv1d 16→32 (k5, pas 2) → Conv1d 32→32 (k5, pas 2), puis BatchNorm (fusionnée), ReLU, moyenne globale et une couche dense 32→6. Entrée : fenêtre de 2 s recentrée sur l'énergie gyro, z-score avec les stats des réels.

Validation croisée groupée, 5 plis, **int8, essais réels seulement** :

| vrai \ prédit | bruit | cercle | eclair | expe | huit | triangle | rappel |
|---|---|---|---|---|---|---|---|
| **bruit** | 31 | · | · | · | · | · | 100% |
| **cercle** | · | 34 | · | · | · | · | 100% |
| **eclair** | · | · | 31 | · | · | · | 100% |
| **expe** | 1 | · | · | 26 | · | · | 96% |
| **huit** | · | · | · | · | 26 | · | 100% |
| **triangle** | · | · | · | · | · | 36 | 100% |

La seule erreur, `expe_024`, est un essai **sans geste** : la rotation ne dépasse jamais 57 °/s, alors que tes vrais gestes vont de 70 à 500 °/s. Le modèle a raison de dire « bruit ». Je l'ai sorti de l'entraînement avec ses variantes (`--exclure`), mais je le garde dans le test. Le seuil de rejet est fixé à 0,65 (choix d'Oscar) : réglable en vrai avec `SEUIL` ou dans l'onglet Test modèle.

## 5. Ce qui m'inquiète (à challenger)

* **Sur-apprentissage.** Avec 154 gestes réels d'une seule personne, le modèle apprend *ta* façon de faire. Les 4 erreurs inter-jours viennent toutes de la séance mixte du 11 déc. à 14 h 31 (un cercle et trois triangles pris pour des huits ou des éclairs, avec une confiance de 0,36 à 0,48). Ton propre style bouge d'un jour à l'autre, et quelqu'un d'autre bougera encore plus.
* **La classe `bruit` réelle est trop facile.** Les 31 essais réels sont tous « posée sur la table ». Le 100 % sur `bruit` ne dit rien sur une baguette agitée au hasard. Il faut collecter du vrai « n'importe quoi » à la main.
* **Le déclenchement embarqué.** Certains de tes cercles plafonnent à 70-95 °/s : avec `DEPART 80`, l'ancien firmware en aurait raté. Le nouveau démarre à 50 °/s, comme la page de collecte.
* **La latence n'est pas mesurée sur la carte** (elle n'était pas branchée). Mon estimation est de quelques millisecondes pour 0,32 M de multiplications à 240 MHz. `VERBEUX` affiche le vrai temps en µs.

## 6. Fichiers

* `modele/cnn_geste.py` : données et groupes, plis, candidats, quantification int8 simulée.
* `modele/comparer_modeles.py` : le banc A, B, C, D → `sortie_cnn/comparaison.md`.
* `modele/entrainer_cnn.py` : modèle final, rapport, export → `firmware/baguette_cnn/modele_cnn.h`.
* `modele/verifier_cnn_c.py` : compile le C avec gcc et compare 370 fenêtres. Résultat : 0 désaccord, écart de logit 0.
* `firmware/baguette_cnn/` : `baguette_cnn.ino`, `cnn_int8.h` (moteur), `modele_cnn.h` (généré).
* Il faut PyTorch pour entraîner : `.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu`.

Pour flasher :

```bash
~/.local/share/arduino_applab_workspace/resources/arduino/arduino-cli/arduino-cli --config-file ~/.arduinoIDE/arduino-cli.yaml compile --upload -p /dev/ttyACM0 --fqbn esp32:esp32:XIAO_ESP32S3_Plus:USBMode=hwcdc,CDCOnBoot=default firmware/baguette_cnn
```
