# Baguette magique : guide détaillé (collecte, calibration, entraînement)

> This guide is the original (French) README of the project, kept as is. The English summary is in the [README](../README.md).


Reconnaissance de gestes embarquée : ESP32 S3 + MPU6050 (ITG/MPU) sur breadboard. Projet de classe.

Protocole de collecte commun v0.1 : https://claude.ai/artifact/BwiTXCfaZKoLWJkhXsXjCm

## Arborescence

| Dossier | Contenu |
|---|---|
| `firmware/baguette_collecte/` | Sketch Arduino de collecte (v1.1.0, Wire seul, DevKit ou XIAO) |
| `firmware/baguette_inference/` | Sketch de reconnaissance embarquée (déclenchement sur le gyro, MLP, seuil de rejet) ; `modele_baguette.h` est généré par `modele/entrainer.py` |
| `modele/` | `entrainer.py` (MLP numpy sur 52 caractéristiques, test sur la dernière session, export C), `verifier_c.py` (le C donne les mêmes probabilités que Python), `pretraitement.py` (partagé), `donnees_synthetiques.py` |
| `collecte/` | `interface_web.py` (page locale : temps réel, calibration, repère, collecte, revue, rejeu ; la page est dans `web/`, l'orientation et les rotations dans `web/trajectoire.js`, les translations dans `web/mouvement.js`, le rejeu dans `web/rejeu.js`), `capture_geste.py` (collecte en ligne de commande, format commun de la classe), `baguette_commun.py`, `calibration.py` et `repere.py` (code partagé), `simulateur_carte.py` |
| `data/brut/` | Les essais réussis, un CSV par mouvement : `oscar/cercle/oscar_cercle_001.csv` (CSV toujours bruts) |
| `data/rejets/` | Essais ratés ou annulés, hors de `data/brut` (jamais lus par l'entraînement) |
| `data/calibration/` | Une calibration JSON et un repère JSON par capteur et par passage |
| `data/traite/` | Sorties du notebook (dataset nettoyé, normalisation) |
| `notebooks/` | EDA, nettoyage, normalisation (`make_nb.py` régénère le notebook) |
| `docs/` | Protocole, `calibration.md` (méthode commune), schémas, notes |

## Câblage

| MPU6050 (GY-521) | ESP32 S3 DevKit | Seeed XIAO ESP32S3 |
|---|---|---|
| VCC | 3V3 | 3V3 |
| GND | GND | GND |
| SDA | GPIO8 | GPIO8 = pastille D9 (ou GPIO5 = D4) |
| SCL | GPIO9 | GPIO9 = pastille D10 (ou GPIO6 = D5) |
| AD0 | GND (adresse 0x68) | GND (adresse 0x68) |

Le firmware v1.1.0 essaie GPIO8/9 puis GPIO5/6, affiche un scan I2C au démarrage (`# I2C sda=8 scl=9 : 0x68`) et `INFO` donne le brochage retenu.
Sur la XIAO, attention à ne pas confondre les pastilles (D9 = GPIO8, D10 = GPIO9 ; D8 = GPIO7).

## Protocole (résumé)

* 6 axes (ax ay az en g, gx gy gz en °/s), 100 Hz, captures de 2 s (200 lignes)
* Plages : ±8 g, ±1000 °/s, DLPF 44 Hz, horodatage `micros()` remis à 0 à chaque essai
* Classes validées : `cercle`, `eclair`, `triangle`, `huit`, `expe` (rotation près du corps puis lancer du bras vers l'avant). `triangle` remplace `fente` depuis le 2026-12-09 : toujours le même sens de rotation et le même coin de départ, sinon ce sont deux gestes pour le modèle (et il ressemble à un cercle aux coins près : surveiller la confusion)
* `repos` et `autre` : recommandées, pas encore validées (option `--avec-negatifs`)
* 200 essais ok par classe, en 4 sessions (S1 à S4) de 50, ordre aléatoire, pause de 30 s tous les 10
* Repère de la baguette : **+X vers la pointe** (le bout où est le MPU), **+Z côté composants**, **+Y à gauche** quand la pointe est devant soi. Mesuré, pas supposé : voir Calibration plus bas.
* Nommage choisi par Oscar (seul à enregistrer, baguette = breadboard) : un CSV par mouvement, `personne_classe_num.csv`
  ```
  data/brut/oscar/profil.json                       profil, carte, capteur, support, record d'affilée
  data/brut/oscar/cercle/oscar_cercle_001.csv ... oscar_cercle_200.csv
  data/brut/oscar/cercle/essais.csv                 fichier, classe, num_echantillon, session (S1..S4), statut, horodatage,
                                                    calibration et orientation actives, alertes qualité
  data/brut/oscar/cercle/calibration.json           copie de la dernière calibration utilisée
  data/brut/oscar/cercle/orientation.json           copie du dernier repère capteur -> baguette
  ```
  Seuls les essais réussis portent un numéro (001 à 200 sans trou ; un numéro libéré par « annuler » est repris). Les CSV restent dans les axes **du capteur** ; `orientation.json` dit comment passer à ceux de la baguette (permutation signée, sans perte).
* Découpage train/test par session (une seule personne) : la session S(k+1) ne s'ouvre que quand toutes les classes ont fini S(k), ce qui force à mélanger les classes dans le temps
* `capture_geste.py` garde le format commun de la classe (`G03_P07_S1/G03_P07_S1_cercle_012.csv`), que le notebook et `entrainer.py` lisent aussi

## Utilisation

1. Flasher `firmware/baguette_collecte/baguette_collecte.ino`. Commandes série : `INFO`, `ESSAI [n]`, `STOP`.
   * Arduino IDE, menu Outils : carte `XIAO_ESP32S3_PLUS` (ou `XIAO_ESP32S3`, ou `ESP32S3 Dev Module` pour la DevKit), **USB Mode = Hardware CDC and JTAG**, **USB CDC On Boot = Enabled**. Sans ça, `/dev/ttyACM0` apparaît quand même (c'est la puce USB de l'ESP32 S3) mais la carte ne répond pas à `INFO`.
   * En ligne de commande (core esp32 4.0.0) :
     ```
     arduino-cli compile --upload -p /dev/ttyACM0 --fqbn "esp32:esp32:XIAO_ESP32S3_Plus:USBMode=hwcdc,CDCOnBoot=default" firmware/baguette_collecte
     ```
     Piège : le code interne de l'option est inversé selon la carte. Sur les XIAO, `CDCOnBoot=default` veut dire Enabled et `CDCOnBoot=cdc` veut dire Disabled ; sur `esp32:esp32:esp32s3` (DevKit), c'est l'inverse.
   * Contrôle : au démarrage la carte écrit `# I2C sda=8 scl=9 : 0x68`, `# WHO_AM_I=0x68`, `# INFO firmware=v1.1.0 ...`, `# PRET`.
2. Lancer la page locale (Linux) :
   ```
   bash lancer_interface.sh
   ```
   (crée `.venv` au premier lancement, arrête un ancien serveur resté ouvert ; ailleurs : `pip install -r collecte/requirements.txt` puis `python collecte/interface_web.py`)
   puis ouvrir http://127.0.0.1:5000 (elle n'écoute que sur ta machine).
   * **Temps réel** : choisir le port (`/dev/ttyACM0` sous Linux, `COMx` sous Windows), Connecter. Les 6 axes défilent, bruts ou calibrés, dans le repère de la baguette (case « repère baguette ») ou du capteur. La vue 3D dessine la breadboard : XIAO et câble au manche, MPU à la pointe.
   * **Calibration** :
     1. **Repère de la baguette** (une fois par montage) : « pointe vers le plafond » puis « à plat, composants en haut », 2 s immobile chacune, puis « Calculer et sauver le repère ». La page reconnaît l'axe du capteur qui voit la gravité : le sens de soudure du MPU n'a pas d'importance. Écrit `data/calibration/orientation_MPU-01_<date>.json`.
     2. **Calibration** : gyro (3 s immobile) puis les 6 positions, « Calculer et sauver ». Chaque pose est reconnue et rangée sous l'axe du capteur qui voit la gravité, et les consignes sont traduites en poses de la baguette dès que le repère existe. Les deux poses du repère comptent déjà. Voir `docs/calibration.md`. À refaire au moins pour le gyro (3 s) à chaque séance.
   * **Collecte** : un onglet par classe et un onglet Mélange, chacun avec son anneau de progression vers 200. Niveaux 1 à 4 = sessions S1 à S4 (50 par classe) ; une classe qui a fini sa part du niveau attend les autres. Compteurs « d'affilée » (essais ok sans raté), record, aujourd'hui, total ; paliers à 10, 25, 50, 75, 100… avec confettis et sons, niveau débloqué en fanfare. Dans un onglet de classe : **série de N** (5, 10, 20 ou 50) ou un essai seul. Dans Mélange (le mode à privilégier) : **batch** « N par classe × M manches », ordre tiré au sort dans chaque manche. Chaque essai s'enchaîne seul : préparation, 3 2 1 avec bips, GO (2 s), revue. Le **rythme** se choisit à côté du bouton : éclair (~2 s de temps mort entre deux prises), rapide (~3 s, par défaut), normal, calme, ou perso dans les réglages ; jamais moins de 0,5 s de préparation pour revenir immobile, et les pauses de 30 s tous les 10 essais restent. Sans alerte bloquante il est validé seul à la fin de la revue, sinon marqué raté et refait plus loin. Le flux défile en fond de la scène, la fenêtre enregistrée y est surlignée et le dernier essai ok de la même classe s'affiche en fantôme. « Annuler le dernier ok » envoie un essai validé trop vite dans `data/rejets`. Clavier : Espace = lancer / pause / reprise, Entrée = ok, X = raté, E = un essai, Échap = arrêter, 0 à 9 ou flèches = onglet. Profil (oscar, main, ids, support), classes et rythme dans « Réglages ».
   * **Revue** : une carte par essai réussi du dernier batch (ou d'une série, ou des essais seuls d'un jour), avec le dessin des 3 rotations, celui des 3 translations, les mesures et les alertes du contrôle qualité. « Garder » ou « Rejeter » sur chaque carte, puis « Rejeter la sélection » déplace les fichiers dans `data/rejets` (rien n'est effacé ; les numéros libérés sont repris par les prochains essais ok). Les essais « pas de geste » sont proposés au rejet d'office. Le batch est noté dans la colonne `lot` de `essais.csv`.
   * **6 axes partout** : chaque vue montre les 3 rotations (gyroscope, repère baguette) ET les 3 translations, c'est à dire l'accélération du bras sans la gravité (`R·a − |a| au repos`, avec l'orientation du filtre de Madgwick), fiable à quelques centièmes de g. Le déplacement en cm affiché vient de deux intégrations avec une vitesse forcée à zéro au début et à la fin du mouvement : il donne la forme et le sens du geste du bras, **pas une position** (1° d'erreur d'orientation laisse 0,017 g de gravité, soit 15 à 20 cm d'erreur en 1,5 s ; bien plus sans calibration gyro). Les CSV restent bruts : ce calcul est refait à l'affichage.
   * **Rejeu** : les gestes enregistrés, listés par classe directement depuis `data/brut/oscar/<classe>/` (pas de fichier à glisser). Clic sur un numéro : rejouer le geste en dessin (direction de la pointe vue de face, comme un laser sur un mur) et en 3D ; Maj+clic : l'ajouter à la superposition ; « 10 derniers superposés » pour vérifier qu'un geste garde le même sens et le même départ. Chaque geste est rejoué avec la calibration et le repère notés dans son `essais.csv`. Les noms de fichiers sous « Dernier essai » (Collecte) ouvrent aussi le rejeu. Un CSV d'ailleurs s'ouvre dans « Ouvrir un CSV d'ailleurs » ; `/web/rejeu.html` reste la page seule (même module `rejeu.js`).
3. Ou collecter en ligne de commande (format commun de la classe, mêmes contrôles qualité) :
   ```
   python collecte/capture_geste.py --port /dev/ttyACM0 --groupe 3 --personne 7 --session 1 --main droite \
       --id-carte ESP-03 --id-capteur MPU-03 --sortie data/brut
   ```
4. Sans carte : `python collecte/simulateur_carte.py` affiche un port `/dev/pts/N` (Linux, macOS) à donner à la page ou au script. `--montage tourne` simule un MPU soudé tourné de 90° pour tester le repère.
5. Analyser : ouvrir `notebooks/baguette_eda_nettoyage_normalisation.ipynb`. Il lit `data/brut` tout seul (`oscar/<classe>/oscar_cercle_001.csv`, ou l'ancien format par session), sinon il tourne sur des données synthétiques. Par défaut il applique `calibration.json` puis `orientation.json` de chaque dossier (axes de la baguette) ; `APPLIQUER_CALIBRATION` et `APPLIQUER_ORIENTATION` à `False` pour voir le brut.
6. Entraîner et embarquer :
   ```
   .venv/bin/pip install -r modele/requirements.txt        # numpy seulement
   .venv/bin/python modele/entrainer.py                    # lit data/brut, test = dernière session (S4)
   .venv/bin/python modele/entrainer.py --repere           # variante : calibration + axes baguette, embarqués dans le header
   .venv/bin/python modele/verifier_c.py                   # demande gcc
   arduino-cli compile --upload -p /dev/ttyACM0 --fqbn "esp32:esp32:XIAO_ESP32S3_Plus:USBMode=hwcdc,CDCOnBoot=default" firmware/baguette_inference
   ```
   Le rapport est dans `modele/sortie/rapport.md` (précision, matrice de confusion, baseline, effet du seuil de rejet). La carte écrit `# GESTE cercle p=0.97` ou `# INCONNU (...)` et allume sa LED. Commandes : `INFO`, `SEUIL 0.8`, `DEPART 80`, `VERBEUX`. Pour recollecter, reflasher `baguette_collecte`.
   Sans vraies données, `entrainer.py --synthetique` fait tourner toute la chaîne (le header produit le dit et la carte l'affiche au démarrage).

## État

* 2026-12-09 : firmware v1.1.0 flashé et testé sur une XIAO ESP32S3 Plus + GY-521 (WHO_AM_I 0x68 sur GPIO8/9) : `INFO`, `ESSAI` et flux temps réel de la page à 100 Hz, écarts de 10 ms, sans trou. Session de collecte complète et `capture_geste.py` pas encore essayés sur le vrai matériel.
* Ce capteur, posé immobile, donne une norme brute d'accéléro de 1,12 g (az ≈ 1,12). Depuis le 9 déc., le contrôle du départ immobile (`baguette_commun.controle_depart`) ne compare plus |a| brut à 1 g : il regarde sur les 200 premières ms la rotation moyenne (< 15 °/s, biais retiré si calibration) et la stabilité de |a| (écart type < 0,05 g), et compare |a| à 1 g seulement après calibration. Ces seuils sont à valider sur de vraies données ; ce sont des avertissements, jamais un raté automatique.
* 2026-12-09, vers 15 h 14 : le MPU a renvoyé des lignes à 0 partout par intermittence pendant que la carte bougeait, puis l'USB s'est déconnecté. Signe d'un faux contact (alimentation 3V3 ou GND du GY-521 sur la breadboard) : le MPU redémarre en veille et le firmware lit des zéros. Le contrôle qualité marque ces essais (« lignes à 0 partout »).
* Page : le flux est envoyé à la page dès qu'une ligne arrive (et non plus par paquets toutes les 50 ms) et les courbes défilent en continu. Mesuré sur le ThinkPad (Chrome, simulateur) : 0 % d'images figées contre 67 % avant, âge moyen d'un échantillon à la réception 6 ms contre 29 ms.
* Le firmware n'a pas changé pour la page : le flux temps réel enchaîne des `ESSAI 6000`.
* 2026-12-09 : collecte par classe, repère de la baguette et nommage `oscar_cercle_001.csv` testés sur le simulateur avec un MPU tourné de 90° (repère retrouvé : x_baguette = -y_capteur ; offsets, échelles et biais du capteur retrouvés à 0,001 près ; série de 10 et batch mélangé écrits au bon format) et relus par `modele/pretraitement.charger_sessions` (session lue dans `essais.csv`, ratés exclus). Pas encore fait sur la vraie carte : les 2 poses du repère.
* Le modèle et le firmware d'inférence travaillent dans les axes du capteur (CSV bruts) : ça ne change rien tant que le MPU reste soudé pareil. Pour l'EDA dans les axes de la baguette, `repere.appliquer(lignes, orientation)` ou une simple permutation des colonnes avec `orientation.json`.
* Le notebook applique la calibration et le repère baguette au chargement (9 déc.) ; les CSV restent bruts.
* 2026-12-09, premiers vrais cercles d'Oscar (rejeu) : tous dans le même sens (horaire vu de face), mais `oscar_cercle_004` ne contenait aucun geste (16 °/s au pic contre 94 à 243 pour les autres) et 6 sur 10 tournaient encore à plus de 60 °/s dans les 100 dernières ms : le geste démarre 0,4 à 0,7 s après GO et finit coupé. Ajouté au contrôle qualité : « pas de geste » (ni rotation > 50 °/s ni translation > 0,25 g, bloquant ; la translation est approchée par l'écart de |a| à sa valeur de repos) et « fin coupée » (encore > 60 °/s ou > 0,25 g d'écart sur les 100 dernières ms, avertissement). Un geste enregistré par erreur s'envoie aux rejets depuis l'onglet Rejeu.
* `notebooks/imu_norm_synthetique.h` vient des données synthétiques : ne pas le flasher tel quel.
* Le notebook supposait des CSV en LSB bruts alors que le firmware écrit des g et des °/s, et il ne lisait pas les sous dossiers de session : corrigé le 9 déc. (vérifié sur des sessions au format réel).
* `firmware/baguette_inference/` : vérifié en C sur PC (mêmes prédictions que Python, 0 désaccord sur 394 fenêtres), pas encore compilé pour l'ESP32 ni testé sur la carte. Le `modele_baguette.h` livré vient de données synthétiques.
