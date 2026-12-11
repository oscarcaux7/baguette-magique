import nbformat as nbf
nb = nbf.v4.new_notebook()
C = []
md = lambda s: C.append(nbf.v4.new_markdown_cell(s.strip()))
code = lambda s: C.append(nbf.v4.new_code_cell(s.strip()))

md(r"""
# Baguette magique : EDA, nettoyage et normalisation

Notebook de préparation des captures IMU (ESP32 S3 + MPU) pour un classifieur de gestes embarqué. Format aligné sur le **protocole commun** validé (`t_us`, ±8 g, ±1000 °/s) ; le chargement accepte aussi l'ancien format `t_ms`.

**Données : automatique.** Si `../data/brut` contient des sessions (`G01_P01_S1/...`), le notebook les lit. Sinon il fabrique des données synthétiques pour que la chaîne tourne. Tu peux forcer avec `USE_SYNTHETIC`.

## Hypothèses (à valider ou corriger avec la classe)

Chaque hypothèse est marquée **[H1]**, **[H2]**... dans le code pour retrouver où elle intervient.

| Id | Hypothèse | Pourquoi c'est important |
|---|---|---|
| H1 | Un fichier CSV = une capture = un geste, colonnes `t_us` (protocole v0.1) ou `t_ms` (firmware actuel), puis `ax,ay,az,gx,gy,gz` | Le loader accepte les deux |
| H2 | Un CSV par mouvement nommé `oscar_cercle_001.csv` (personne, classe, numéro ; format choisi par Oscar), OU un CSV par classe (`oscar_cercle.csv`, essais concaténés, colonne `num_echantillon` ou `essai`, colonnes `session` et `statut` facultatives) OU un CSV par essai, nom `G03_P07_S1_cercle_012.csv` (groupe, personne, session, geste, essai) comme produit par le script de capture, la session étant optionnelle ; un `essais.csv` optionnel avec une colonne `statut` (`ok`/`rate`) | Étiquette et sujet lus depuis le nom ; les essais ratés sont écartés |
| H3 | CSV en unités physiques comme les écrit le firmware v1.1.0 (g et °/s, 4 décimales), plages ±8 g et ±1000 °/s. Un ancien CSV en LSB bruts (accéléro de l'ordre de 4096) est reconnu et converti | Détection de saturation à ±8 g / ±1000 °/s, seuils du filtre de Hampel |
| H4 | Fréquence visée 100 Hz, mais irrégulière en pratique (Serial, WiFi, `delay()`) | Rééchantillonnage obligatoire |
| H5 | Capture de 2 s à 100 Hz (décision de classe), le geste lui même dure entre 0,8 et 1,8 s à l'intérieur | Taille d'entrée du réseau : 200 × 6 |
| H6 | Classes décidées en classe : `cercle`, `eclair`, `fente`, `huit`, `expe` (plus `repos` et `autre` en option) | La liste n'est pas codée en dur : elle est lue dans les noms de fichiers. Une nouvelle classe (`repos`, `autre`...) est prise en compte sans toucher au code |
| H7 | Capteur fixé dans la même orientation sur la baguette d'une session à l'autre | Sinon les axes changent de sens entre deux jours d'enregistrement |
| H8 | **Une seule personne** (Oscar) enregistre tout, en plusieurs sessions. 200 essais par geste en 4 sessions de 50. La session est lue dans le nom de fichier (`_S1_`), à défaut dans la colonne `session` de `essais.csv`, sinon on découpe les essais par ordre chronologique (numéro d'essai) en 4 blocs S1 à S4 | Le découpage train/test se fait par session, plus par personne |

> **Point à trancher en classe :** H7 est la plus fragile. Si chaque binôme fixe sa breadboard différemment, aucun prétraitement ne sauvera le dataset commun. C'est le premier point du protocole de collecte.
""")

code(r"""
import numpy as np, pandas as pd, matplotlib.pyplot as plt
from pathlib import Path
from scipy.signal import medfilt
from scipy.interpolate import interp1d
np.random.seed(0)
plt.rcParams.update({"figure.dpi": 100, "axes.grid": True, "grid.alpha": .3})

BRUT = Path("../data/brut")            # dossiers de session écrits par la page locale
USE_SYNTHETIC = None                   # None = automatique : synthétique seulement si BRUT est vide
APPLIQUER_CALIBRATION = True           # applique calibration.json du dossier (classe ou session) au chargement
APPLIQUER_ORIENTATION = True           # puis orientation.json : axes de la BAGUETTE (+X pointe, +Y gauche, +Z composants)
# Les CSV de data/brut restent bruts et dans le repère du capteur : ces deux options ne touchent que la mémoire.
if USE_SYNTHETIC is None:
    USE_SYNTHETIC = not any(f.name != "essais.csv" for f in BRUT.rglob("*.csv"))
DATA_DIR = Path("data_synth") if USE_SYNTHETIC else BRUT
print("Données :", "SYNTHÉTIQUES" if USE_SYNTHETIC else DATA_DIR.resolve())

ACC_LSB_PER_G   = 4096.0    # [H3] ±8 g
GYR_LSB_PER_DPS = 32.8      # [H3] ±1000 °/s
ACC_FS_G, GYR_FS_DPS = 8.0, 1000.0   # pleines échelles : |valeur| >= 99,9 % = saturé
SEUIL_ENERGIE_DPS = 20.0    # recentrage : la norme gyro sous ce seuil (bruit + biais) ne compte pas, comme modele/pretraitement.py
FS = 100                    # [H4] fréquence cible en Hz
WIN_S = 2.0                 # [H5] décision de classe
WIN = int(FS * WIN_S)
SYNTH_CLASSES = ["cercle", "eclair", "fente", "huit", "expe"]   # [H6] gestes générés en synthétique uniquement
CLASSES_KEEP = None   # None = toutes les classes trouvées dans les noms de fichiers ; sinon une liste pour filtrer
AXES = ["ax", "ay", "az", "gx", "gy", "gz"]
""")

md(r"""
## 1. Données synthétiques

Le générateur ne sert qu'à faire tourner la chaîne. Il imite volontairement **les défauts qu'on rencontrera** sur breadboard, pour que le nettoyage ait quelque chose à corriger :

* gravité sur `az` (capteur à plat), biais de gyro propre à chaque capteur, bruit ;
* pas de temps irrégulier (jitter) et paquets perdus ;
* quelques captures tronquées (bouton relâché trop tôt) ;
* pics isolés (faux contacts de la breadboard) et saturations sur les gestes violents ;
* une seule personne, mais une dérive d'une session à l'autre (biais du gyro, énergie du geste), comme quand on enregistre un autre jour.

**Attention :** les formes des gestes sont inventées. Toute conclusion de l'EDA sur ces données (classes faciles ou dures à séparer) est **sans valeur** tant que les vraies données ne sont pas là. Seule la mécanique est validée ici.
""")

code(r"""
def _gesture(cls, t, amp, rng):
    # Signaux en g et en °/s. Formes inventées, à remplacer par la réalité.
    T = t[-1]; u = t / T
    env = np.sin(np.pi * np.clip((u - .1) / .8, 0, 1)) ** 2       # enveloppe du mouvement
    a = np.zeros((len(t), 3)); g = np.zeros((len(t), 3))
    if cls == "cercle":
        ph = 2 * np.pi * u * rng.uniform(.9, 1.2)
        a[:, 0] = .8 * np.cos(ph); a[:, 1] = .8 * np.sin(ph)
        g[:, 2] = 160 * env
        g[:, 0] = 60 * np.sin(ph)
    elif cls == "eclair":
        z = np.sign(np.sin(2 * np.pi * 1.5 * u))
        a[:, 0] = 1.2 * z; a[:, 1] = -0.6 * np.abs(z)
        g[:, 2] = 190 * z * env
    elif cls == "fente":                                # coup droit vers l'avant
        k = np.exp(-((u - .5) / .07) ** 2)
        a[:, 1] = 3.5 * k - 2.0 * np.exp(-((u - .62) / .06) ** 2)
        g[:, 0] = 120 * np.gradient(k) * 20
    elif cls == "huit":                                 # deux boucles : gz change de signe à mi parcours
        ph = 2 * np.pi * u
        a[:, 0] = .7 * np.sin(ph); a[:, 1] = .5 * np.sin(2 * ph)
        g[:, 2] = 180 * np.sin(ph); g[:, 1] = 70 * np.cos(2 * ph)
    elif cls == "expe":                                 # rotation près du corps puis lancé vers l'avant
        rot = np.clip(u / .6, 0, 1); ph = 2 * np.pi * rot * .75
        a[:, 0] = .4 * np.cos(ph) * (u < .6); a[:, 1] = .4 * np.sin(ph) * (u < .6)
        g[:, 2] = 110 * np.sin(np.pi * rot) * (u < .6)
        k = np.exp(-((u - .8) / .06) ** 2)
        a[:, 1] += 2.8 * k - 1.5 * np.exp(-((u - .9) / .05) ** 2)
        g[:, 0] += 100 * np.gradient(k) * 20
    a *= env[:, None] * amp; g *= amp
    return a, g

def synth_capture(cls, subject_amp, subject_speed, gyro_bias, rng):
    n = int(WIN_S * FS)                                  # capture de 2 s fixée par le firmware [H5]
    dt = rng.normal(10, 1.5, n).clip(6, 20)              # jitter en ms [H4]
    t_ms = np.cumsum(dt) - dt[0]
    t = t_ms / 1000
    gdur = min(rng.uniform(0.8, 1.6) / subject_speed, 1.9)     # durée du geste dans la capture
    t0 = rng.uniform(0.05, max(0.06, t[-1] - gdur - 0.05))     # moment où l'élève commence
    m = (t >= t0) & (t <= t0 + gdur)
    a, g = np.zeros((n, 3)), np.zeros((n, 3))
    if m.sum() > 5:
        a[m], g[m] = _gesture(cls, t[m] - t0, subject_amp * rng.uniform(.85, 1.15), rng)
    a[:, 2] += 1.0                                       # gravité, capteur à plat [H7]
    a += rng.normal(0, .02, a.shape); g += rng.normal(0, 1.5, g.shape) + gyro_bias
    return _finish(a, g, t_ms, rng)

def _finish(a, g, t_ms, rng):
    full = np.array([ACC_FS_G] * 3 + [GYR_FS_DPS] * 3)
    phys = np.clip(np.c_[a, g], -full, full).round(4)    # comme le firmware : g et °/s, 4 décimales, saturé
    df = pd.DataFrame(phys, columns=AXES); df.insert(0, "t_us", (t_ms * 1000).round().astype(np.int64))
    if rng.random() < .05:                               # pic de faux contact
        i = rng.integers(len(df)); j = rng.integers(6); df.iloc[i, 1 + j] = full[j] * rng.choice([-1, 1])
    if rng.random() < .04:                               # paquets perdus
        i = rng.integers(10, len(df) - 20); df = df.drop(range(i, i + rng.integers(5, 15)))
    if rng.random() < .05:                               # capture tronquée
        df = df.iloc[: int(len(df) * rng.uniform(.2, .5))]
    return df

def make_synthetic(root, n_per_class=200, n_sessions=4, seed=0):   # [H8] une personne, 4 sessions
    rng = np.random.default_rng(seed); root.mkdir(parents=True, exist_ok=True); essais = []
    per = n_per_class // n_sessions
    for si in range(n_sessions):
        bias = rng.normal(0, 3, 3)                                  # le gyro dérive d'un jour à l'autre
        amp, speed = rng.uniform(.85, 1.2), rng.uniform(.9, 1.15)   # forme du jour
        for cls in SYNTH_CLASSES:
            for k in range(si * per + 1, (si + 1) * per + 1):
                name = f"G01_P01_S{si + 1}_{cls}_{k:03d}.csv"
                synth_capture(cls, amp, speed, bias, rng).to_csv(root / name, index=False)
                essais.append(dict(fichier=name, statut="rate" if rng.random() < .03 else "ok", session=f"S{si + 1}"))
    pd.DataFrame(essais).to_csv(root / "essais.csv", index=False)

if USE_SYNTHETIC:
    import shutil; shutil.rmtree(DATA_DIR, ignore_errors=True)
    make_synthetic(DATA_DIR)
_f = sorted(f for f in DATA_DIR.rglob("*.csv") if f.name != "essais.csv")   # sous dossiers de session ou un CSV par classe
assert _f, f"aucune capture dans {DATA_DIR.resolve()}"
print(len(_f), "fichiers, ex :", _f[0].relative_to(DATA_DIR))
""")

md(r"""
## 2. Chargement et inventaire

On lit tout dans une liste de captures avec leurs métadonnées. La **session** est gardée partout : avec une seule personne, c'est elle qui sert au découpage train/test (voir section 5).
""")

code(r"""
import re
COL_NUM = ("num_echantillon", "echantillon_num", "num_essai", "essai", "num")   # format « un CSV par classe »
SIMPLE_RE = re.compile(r"([^_]+)_(.+)_(\d+)$")   # format choisi par Oscar : oscar_cercle_001.csv
NAME_RE = re.compile(r"(G\d+)_(P\d+)_(?:(S\d+)_)?(.+)_(\d+)$")   # [H2] G03_P07_S1_cercle_012 (session optionnelle)

CORRECTIONS = {"calibration": 0, "orientation": 0}

def read_capture(f, df=None):
    if df is None:
        df = pd.read_csv(f, comment="#")
        df.columns = [c.strip().lower() for c in df.columns]
    df = df.reset_index(drop=True).copy()
    if "t_us" in df:   df["t_ms"] = df.pop("t_us") / 1000.0     # [H1] protocole v0.1
    elif "t_ms" not in df: raise ValueError(f"{f.name} : ni t_us ni t_ms")
    df = df[["t_ms"] + AXES].astype(float)
    if df[AXES[:3]].abs().max().max() > 50:                    # [H3] ancien CSV en LSB bruts
        df[AXES[:3]] /= ACC_LSB_PER_G; df[AXES[3:]] /= GYR_LSB_PER_DPS
    if APPLIQUER_CALIBRATION and (f.parent / "calibration.json").exists():
        import json
        cal = json.loads((f.parent / "calibration.json").read_text())
        df[AXES[:3]] = (df[AXES[:3]] - cal["accel_offset_g"]) / cal["accel_echelle"]
        df[AXES[3:]] = df[AXES[3:]] - cal["gyro_biais_dps"]
        CORRECTIONS["calibration"] += 1
    if APPLIQUER_ORIENTATION and (f.parent / "orientation.json").exists():
        import json
        R = np.asarray(json.loads((f.parent / "orientation.json").read_text())["matrice"], float)
        df[AXES[:3]] = df[AXES[:3]].to_numpy() @ R.T            # v_baguette = R . v_capteur
        df[AXES[3:]] = df[AXES[3:]].to_numpy() @ R.T
        CORRECTIONS["orientation"] += 1
    return df

def load_all(root):
    rates, sess_map = set(), {}
    for ess in root.rglob("essais.csv"):                    # un essais.csv par dossier de session
        e = pd.read_csv(ess)
        if e.empty: continue
        rates |= set(e.loc[e.statut.astype(str).str.lower() != "ok", "fichier"])
        if "session" in e: sess_map.update(zip(e.fichier, e.session))
    caps, rows, skipped, cands = [], [], [], []
    for f in sorted(root.rglob("*.csv")):
        if f.name == "essais.csv": continue
        brut = pd.read_csv(f, comment="#"); brut.columns = [c.strip().lower() for c in brut.columns]
        col_num = next((c for c in COL_NUM if c in brut), None)
        if col_num:                                          # un CSV par classe, essais concaténés
            col_cls = next((c for c in ("classe", "geste", "echantillon") if c in brut and c != col_num), None)
            morceaux = f.stem.split("_")
            for (cls, num), d in brut.groupby([col_cls if col_cls else (lambda i: "_".join(morceaux[1:]) or morceaux[0]), col_num], sort=False):
                if "statut" in d and str(d.statut.iloc[0]).lower() not in ("ok", "nan"):
                    skipped.append(f"{f.name}#{num}"); continue
                sess = d.session.iloc[0] if "session" in d else None
                subj = str(d.personne.iloc[0]) if "personne" in d else morceaux[0]
                cands.append((f, f"{f.name}#{num}", cls, subj, sess, int(num), d))
            continue
        m = NAME_RE.match(f.stem)
        if m: grp, pers, sess, cls, num = m.groups(); subj = f"{grp}_{pers}"; num = int(num)
        elif SIMPLE_RE.match(f.stem):                        # oscar_cercle_001 : personne_classe_numero
            subj, cls, num = SIMPLE_RE.match(f.stem).groups(); sess, num = None, int(num)
        else: sess, cls, subj, num = None, f.parent.name, f.stem.split("_")[0], int(f.stem.split("_")[-1])  # ancien format
        if f.name in rates: skipped.append(f.name); continue
        cands.append((f, f.name, cls, subj, sess, num, brut))
    for f, nom, cls, subj, sess, num, brut in cands:
        if CLASSES_KEEP is not None and cls not in CLASSES_KEEP:
            skipped.append(nom); continue
        df = read_capture(f, brut)
        t = df["t_ms"].to_numpy()
        dts = np.diff(t)
        rows.append(dict(file=nom, cls=cls, subject=subj, essai=num, session=sess or sess_map.get(f.name), n=len(df),
                         dur_s=(t[-1] - t[0]) / 1000 if len(t) > 1 else 0,
                         fs_eff=1000 / np.median(dts) if len(dts) else np.nan,
                         max_gap_ms=dts.max() if len(dts) else np.nan,
                         n_nan=int(df[AXES].isna().sum().sum())))
        caps.append(df)
    print(f"{len(skipped)} fichiers écartés (essai raté ou geste inconnu)")
    return caps, pd.DataFrame(rows)

caps, meta = load_all(DATA_DIR)
if meta.session.isna().any():   # [H8] pas de colonne session : 4 blocs chronologiques par classe
    meta["session"] = meta.groupby("cls").essai.transform(lambda e: pd.qcut(e.rank(method="first"), 4, labels=["S1", "S2", "S3", "S4"])).astype(str)
CLASSES = sorted(meta.cls.unique())          # liste lue dans les données, jamais en dur
print("Classes trouvées :", CLASSES)
print(f"Captures calibrées : {CORRECTIONS['calibration']}, dans le repère baguette : {CORRECTIONS['orientation']} (les autres restent dans le repère capteur)")
print(f"{len(caps)} captures, {meta.subject.nunique()} personne(s), {meta.session.nunique()} sessions")
display(pd.crosstab(meta.cls, meta.session, margins=True))
display(meta.groupby("cls")[["n", "dur_s", "fs_eff", "max_gap_ms"]].describe().T.round(2))
""")

md(r"""
**Ce qu'il faut regarder ici sur les vraies données :**

* le tableau croisé : chaque session doit contenir toutes les classes. Si tu fais 200 cercles un jour et 200 fentes le lendemain, le modèle risque d'apprendre « le jour » (biais du gyro, fatigue) au lieu du geste ;
* `fs_eff` : si elle n'est pas proche de 100 Hz, la boucle Arduino est trop lente (souvent à cause de `Serial.print` en texte) ;
* `max_gap_ms` : des trous de plus de 50 ms signalent des pertes de paquets.
""")

code(r"""
fig, ax = plt.subplots(1, 3, figsize=(15, 3.5))
meta.boxplot("dur_s", by="cls", ax=ax[0], rot=30); ax[0].set_title("Durée par geste (s)")
ax[1].hist(np.concatenate([np.diff(c.t_ms) for c in caps]), bins=60); ax[1].set_title("Pas de temps (ms)"); ax[1].axvline(1000 / FS, c="r")
ax[2].hist(meta.dur_s, bins=40); ax[2].axvline(WIN_S, c="r", label="fenêtre modèle"); ax[2].legend(); ax[2].set_title("Durée de toutes les captures")
plt.suptitle(""); plt.tight_layout()
""")

md("## 3. EDA\n\n### 3.1 Une capture par geste, en unités physiques")

code(r"""
def to_phys(df):
    out = df.copy()
    # les captures sont déjà en g et °/s après read_capture [H3]
    out["t"] = (out.t_ms - out.t_ms.iloc[0]) / 1000
    return out

fig, axs = plt.subplots(len(CLASSES), 2, figsize=(14, 2.2 * len(CLASSES)), sharex=True)
for i, cls in enumerate(CLASSES):
    idx = meta.index[(meta.cls == cls) & (meta.dur_s > 1)][0]
    d = to_phys(caps[idx])
    for a in AXES[:3]: axs[i, 0].plot(d.t, d[a], label=a)
    for a in AXES[3:]: axs[i, 1].plot(d.t, d[a], label=a)
    axs[i, 0].set_ylabel(cls)
axs[0, 0].set_title("Accéléro (g)"); axs[0, 1].set_title("Gyro (°/s)")
axs[0, 0].legend(ncol=3, fontsize=8); axs[0, 1].legend(ncol=3, fontsize=8); plt.tight_layout()
""")

md(r"""
### 3.2 Superposition de toutes les captures d'une classe

Une capture isolée ment souvent. En superposant tout, on voit si la classe est **cohérente** (courbes qui se ressemblent) et si le geste est **calé dans le temps** de la même façon (sinon il faudra recentrer, section 4.4).
""")

code(r"""
def overlay(axis_name, max_per_class=40):
    fig, axs = plt.subplots(1, len(CLASSES), figsize=(18, 3), sharey=True)
    for ax, cls in zip(axs, CLASSES):
        for idx in meta.index[meta.cls == cls][:max_per_class]:
            d = to_phys(caps[idx]); ax.plot(d.t, d[axis_name], alpha=.25, lw=.8)
        ax.set_title(cls)
    fig.suptitle(f"Superposition de {axis_name}"); plt.tight_layout()

overlay("gz"); overlay("ay")
""")

md("### 3.3 Statistiques par classe et par axe")

code(r"""
def capture_feats(df):
    d = to_phys(df); f = {}
    for a in AXES:
        x = d[a].to_numpy()
        f[f"{a}_mean"], f[f"{a}_std"], f[f"{a}_ptp"] = x.mean(), x.std(), np.ptp(x)
    f["acc_mag_max"] = np.sqrt((d[AXES[:3]] ** 2).sum(axis=1)).max()
    f["gyr_mag_max"] = np.sqrt((d[AXES[3:]] ** 2).sum(axis=1)).max()
    return f

feats = pd.DataFrame([capture_feats(c) for c in caps]).assign(cls=meta.cls, session=meta.session)
display(feats.groupby("cls")[[f"{a}_std" for a in AXES] + ["acc_mag_max", "gyr_mag_max"]].mean().round(2))

fig, axs = plt.subplots(2, 3, figsize=(15, 6))
for ax, a in zip(axs.flat, AXES):
    feats.boxplot(f"{a}_std", by="cls", ax=ax, rot=30); ax.set_title(f"écart type {a}")
plt.suptitle(""); plt.tight_layout()
""")

md(r"""
**À remarquer :**

* `az_mean` vaut environ 1 g pour toutes les classes : c'est la gravité, pas le geste. Elle domine l'accéléromètre. La garder ou la retirer est un **choix de conception** (section 5).
* Les écarts d'échelle entre accéléro (quelques g) et gyro (centaines de °/s) sont énormes. Sans normalisation, le gyro écraserait tout dans un modèle.
* Chaque geste devrait avoir un « axe signature » (gz pour cercle, éclair et huit, ay et gx pour la fente, les deux pour expe). Sur les vraies données, si deux gestes partagent la même signature, c'est là que le modèle hésitera.
""")

md(r"""
### 3.4 Effet session

Avec une seule personne, la question devient : est-ce que mes gestes **changent d'une session à l'autre** (fatigue, capteur remonté, biais du gyro qui dérive) ? Si oui, un test sur des essais faits le même jour que l'entraînement donnera un score flatteur.

Le biais du gyro se lit directement sur la moyenne de `gx`, `gy`, `gz` : idéalement elle devrait être proche de 0 et stable entre sessions.
""")

code(r"""
fig, axs = plt.subplots(1, 2, figsize=(14, 4))
for s, g in feats[feats.cls == "cercle"].groupby("session"):
    axs[0].scatter(g.gz_std, g.gyr_mag_max, label=s, s=15)
axs[0].set_xlabel("gz std"); axs[0].set_ylabel("|gyro| max"); axs[0].set_title("Cercle, coloré par session"); axs[0].legend(fontsize=7)
feats.groupby("session")[["gx_mean", "gy_mean", "gz_mean"]].median().plot.bar(ax=axs[1]); axs[1].set_title("Biais apparent du gyro par session (médiane, °/s)")
plt.suptitle(""); plt.tight_layout()
""")

md("### 3.5 Projection 2D (PCA) des caractéristiques résumées")

code(r"""
X = feats.drop(columns=["cls", "session"]).to_numpy()
Xs = (X - X.mean(0)) / X.std(0)
U, S, Vt = np.linalg.svd(Xs, full_matrices=False)
P = Xs @ Vt[:2].T
plt.figure(figsize=(7, 5))
for cls in CLASSES:
    m = (feats.cls == cls).to_numpy(); plt.scatter(P[m, 0], P[m, 1], s=12, label=cls)
plt.legend(); plt.title(f"PCA, variance expliquée {100 * (S[:2] ** 2).sum() / (S ** 2).sum():.0f} %")
""")

md(r"""
Si les nuages se chevauchent sur les vraies données, ce n'est pas forcément grave : la PCA sur des statistiques globales perd toute l'information temporelle. C'est justement ce qu'un petit CNN 1D sur la série complète exploite. Par contre, si `cercle`, `eclair` et `huit` se confondent, c'est logique : les trois tournent surtout autour de z, seule la forme temporelle les distingue. Et `expe` est par construction un mélange de cercle (rotation) et de fente (lancé) : c'est la classe à surveiller.
""")

md(r"""
## 4. Nettoyage

Ordre des étapes, et pourquoi cet ordre :

1. **Rejeter** les captures inutilisables (tronquées, trop de trous). On ne répare pas ce qui est trop cassé.
2. **Corriger les pics isolés** sur la série brute, avant toute interpolation (sinon on étale le pic).
3. **Rééchantillonner** sur une grille régulière à 100 Hz.
4. **Fixer la longueur** à 200 échantillons (2 s), centrée sur le mouvement.

La saturation est **signalée** mais pas corrigée : on ne peut pas inventer la vraie valeur. Avec ±8 g et ±1000 °/s elle devrait être rare ; si elle apparaît quand même, c'est un choc (baguette tapée) plus qu'un geste.
""")

code(r"""
MIN_DUR_S = 1.5      # capture prévue de 2 s : en dessous de 1,5 s elle est tronquée
MAX_GAP_MS = 80      # trou maximal toléré avant interpolation

def sat_ratio(df):
    v = df[AXES].to_numpy()
    return float((np.abs(v) >= np.array([ACC_FS_G] * 3 + [GYR_FS_DPS] * 3) * .999).mean())

meta["sat"] = [sat_ratio(c) for c in caps]
meta["reject"] = ""
meta.loc[meta.dur_s < MIN_DUR_S, "reject"] += "tronquée "
meta.loc[meta.max_gap_ms > MAX_GAP_MS, "reject"] += "trou "
meta.loc[meta.n_nan > 0, "reject"] += "nan "
print(meta.reject.replace("", "ok").value_counts())
print(f"\nCaptures avec saturation : {(meta.sat > 0).sum()}  (max {meta.sat.max():.1%} des points)")
display(meta[meta.reject != ""].groupby(["cls", "reject"]).size().unstack(fill_value=0))
""")

md(r"""
**Pics isolés : filtre de Hampel.** On remplace un point par la médiane locale s'il s'en écarte de plus de k fois l'écart absolu médian. Contrairement à un simple filtre médian appliqué partout, il **ne touche pas** aux points normaux, donc ne lisse pas les gestes rapides comme la fente.
""")

code(r"""
def hampel(x, w=5, k=4.0, plancher=0.01):
    # plancher : écart minimal en unité physique (0,01 g ou 0,01 °/s ~ 1 LSB), évite de corriger du bruit pur
    x = x.astype(float).copy()
    med = pd.Series(x).rolling(2 * w + 1, center=True, min_periods=1).median().to_numpy()
    mad = pd.Series(np.abs(x - med)).rolling(2 * w + 1, center=True, min_periods=1).median().to_numpy()
    out = np.abs(x - med) > k * 1.4826 * np.maximum(mad, plancher)
    x[out] = med[out]
    return x, int(out.sum())

# Démonstration sur une capture qui contient un seul point saturé (pic de faux contact)
FULL6 = np.array([ACC_FS_G] * 3 + [GYR_FS_DPS] * 3)
spiky = [i for i, c in enumerate(caps) if meta.reject[i] == "" and ((c[AXES].abs().to_numpy() >= FULL6 * .999).sum() == 1)]
if spiky:
    i = spiky[0]; c = caps[i]; a = c[AXES].abs().max().idxmax()
    fixed, n = hampel(c[a].to_numpy())
    plt.figure(figsize=(10, 3)); plt.plot(c[a].to_numpy(), label="brut"); plt.plot(fixed, label=f"Hampel ({n} pt corrigé)")
    plt.legend(); plt.title(f"{meta.cls[i]}, axe {a}")
""")

md(r"""
**Rééchantillonnage et fenêtre fixe.** On interpole linéairement sur une grille de 10 ms, puis on garde 2 s centrées sur le **barycentre de l'énergie gyro**. La capture fait déjà 2 s, mais le geste n'y est pas toujours au même endroit : ce recentrage compense le fait que chacun commence plus ou moins tôt après l'appui sur le bouton.

Point à garder en tête : **sur l'ESP32, il faudra faire exactement la même chose** (échantillonnage régulier par timer plutôt que `delay()`, même fenêtre, même recentrage ou une fenêtre glissante). Toute différence entre le prétraitement d'entraînement et celui embarqué fait chuter la précision sans message d'erreur.
""")

code(r"""
def clean_capture(df):
    t = df.t_ms.to_numpy() / 1000.0; t = t - t[0]
    _, keep = np.unique(t, return_index=True)               # horodatages en double
    t = t[keep]; phys = df[AXES].to_numpy()[keep]
    phys = np.column_stack([hampel(phys[:, j])[0] for j in range(6)])
    grid = np.arange(0, t[-1], 1 / FS)
    x = interp1d(t, phys, axis=0)(grid)                      # [H4]
    e = np.maximum(np.linalg.norm(x[:, 3:], axis=1) - SEUIL_ENERGIE_DPS, 0)   # énergie gyro au dessus du bruit
    c = int(np.round((e * np.arange(len(e))).sum() / e.sum())) if e.sum() > 0 else len(e) // 2
    start = c - WIN // 2
    pad_l, pad_r = max(0, -start), max(0, start + WIN - len(x))
    x = np.pad(x, ((pad_l, pad_r), (0, 0)), mode="edge")    # on répète le bord, pas des zéros
    s = start + pad_l
    return x[s:s + WIN]

ok = meta.index[meta.reject == ""]
Xw = np.stack([clean_capture(caps[i]) for i in ok])          # (N, 200, 6) en g et °/s
y = meta.cls[ok].map({c: k for k, c in enumerate(CLASSES)}).to_numpy()
groups = meta.session[ok].to_numpy()
print("Dataset nettoyé :", Xw.shape)

fig, axs = plt.subplots(1, len(CLASSES), figsize=(18, 3), sharey=True)
tt = np.arange(WIN) / FS
for ax, k in zip(axs, range(len(CLASSES))):
    ax.plot(tt, Xw[y == k, :, 5].T, alpha=.2, lw=.8); ax.set_title(CLASSES[k])
fig.suptitle("gz après rééchantillonnage et recentrage (comparer à la section 3.2)"); plt.tight_layout()
""")

md(r"""
Pourquoi `mode="edge"` et pas du zéro : un zéro sur `az` voudrait dire « gravité disparue », ce qui est physiquement absurde et crée une marche artificielle que le modèle pourrait apprendre.
""")

md(r"""
### 4.5 Quelles classes risquent d'être confondues ?

Deux regards complémentaires, sans entraîner de vrai modèle :

* **Distance entre gestes moyens** : on moyenne toutes les fenêtres d'une classe, puis on mesure la distance entre ces gabarits. Deux classes proches ici auront besoin de plus d'exemples ou d'un geste mieux défini.
* **Plus proche gabarit, test sur la dernière session** : une baseline très bête. Si elle confond déjà deux classes, un CNN aura du travail ; si elle fait 100 %, les données sont peut être trop faciles (ou trop synthétiques).

Paires à surveiller d'après la description des gestes : `expe` contre `fente` (même lancé final) et `expe` contre `cercle` (même rotation au début).
""")

code(r"""
lab = np.array([CLASSES.index(c) for c in meta.cls[ok]])
zs = lambda X: (X - Xw.reshape(-1, 6).mean(0)) / Xw.reshape(-1, 6).std(0)
tmpl = np.stack([zs(Xw[lab == k]).mean(0) for k in range(len(CLASSES))])
D = np.array([[np.sqrt(((a - b) ** 2).mean()) for b in tmpl] for a in tmpl])

grp = meta.session[ok].to_numpy(); held = np.unique(grp)[-1:]
trm = ~np.isin(grp, held)
tmpl_tr = np.stack([zs(Xw[trm & (lab == k)]).mean(0) for k in range(len(CLASSES))])
Xt = zs(Xw[~trm]); pred = np.argmin(((Xt[:, None] - tmpl_tr[None]) ** 2).mean((2, 3)), 1)
cm = pd.crosstab(pd.Series(np.array(CLASSES)[lab[~trm]], name="vrai"), pd.Series(np.array(CLASSES)[pred], name="prédit"))

fig, axs = plt.subplots(1, 2, figsize=(13, 4.5))
for ax in axs: ax.grid(False)
im = axs[0].imshow(D, cmap="viridis_r"); plt.colorbar(im, ax=axs[0])
axs[0].set_xticks(range(len(CLASSES)), CLASSES, rotation=30); axs[0].set_yticks(range(len(CLASSES)), CLASSES)
for i in range(len(CLASSES)):
    for j in range(len(CLASSES)): axs[0].text(j, i, f"{D[i, j]:.2f}", ha="center", va="center", color="k" if D[i, j] < .5 * D.max() else "w", fontsize=8)
axs[0].set_title("Distance entre gestes moyens (petit = proche)")
cmn = cm.reindex(index=CLASSES, columns=CLASSES, fill_value=0)
axs[1].imshow(cmn.values, cmap="Blues"); axs[1].set_title(f"Plus proche gabarit, test sur {list(held)}")
axs[1].set_xticks(range(len(CLASSES)), CLASSES, rotation=30); axs[1].set_yticks(range(len(CLASSES)), CLASSES)
axs[1].set_xlabel("prédit"); axs[1].set_ylabel("vrai")
for i in range(len(CLASSES)):
    for j in range(len(CLASSES)): axs[1].text(j, i, cmn.values[i, j], ha="center", va="center")
plt.tight_layout()
print(f"Précision baseline : {(pred == lab[~trm]).mean():.0%}")
off = D + np.eye(len(D)) * 1e9; i, j = np.unravel_index(off.argmin(), D.shape)
print(f"Paire la plus proche : {CLASSES[i]} / {CLASSES[j]}")
""")

md(r"""
## 5. Normalisation

### 5.1 Découpage par session d'abord

Les statistiques de normalisation se calculent **uniquement sur le train**, sinon on fait fuiter de l'information du test.

Avec une seule personne, un découpage aléatoire des essais est un piège : deux cercles faits à 30 secondes d'intervalle sont presque identiques, l'un va en train, l'autre en test, et le score mesure la mémoire du modèle plutôt que sa capacité à reconnaître le geste. On garde donc **la dernière session entière pour le test**. Le score obtenu répond à la vraie question : « est-ce que ça marchera demain quand je reprendrai la baguette ? ».

Ce que ce test **ne dit pas** : si la baguette marchera dans la main de quelqu'un d'autre. Avec les données d'une seule personne, on ne peut pas le savoir.
""")

code(r"""
TEST_SESSIONS = [sorted(np.unique(groups))[-1]]          # la plus récente
tr, te = ~np.isin(groups, TEST_SESSIONS), np.isin(groups, TEST_SESSIONS)
print("Session de test :", TEST_SESSIONS, f"| train {tr.sum()}  test {te.sum()}")
""")

md(r"""
### 5.2 Les options comparées

| Méthode | Formule | Pour | Contre en embarqué |
|---|---|---|---|
| **z-score par canal** (stats globales du train) | (x − μ) / σ | Robuste, centré, adapté aux réseaux | 12 constantes à copier sur l'ESP32, rien de plus |
| **min-max par canal** (stats du train) | (x − min) / (max − min) | Borné dans [0, 1], pratique pour quantifier en int8 | Un seul pic oublié écrase toute l'échelle ; un geste plus violent qu'au train sort de [0, 1] |
| **Échelle physique fixe** | x / pleine échelle (8 g, 1000 °/s) | Zéro calcul, aucune donnée nécessaire | Avec ces plages larges, les gestes n'occupent qu'une petite partie de [−1, 1] : mauvais pour une quantification int8 |
| **Par capture** (z-score de chaque fenêtre) | (x − μ_capture) / σ_capture | Efface les différences de force d'une session à l'autre | **Détruit l'information** : une baguette immobile devient du bruit amplifié qui ressemble à un geste, et l'amplitude ne distingue plus rien |

**Recommandation : z-score par canal, statistiques du train.** Je ne retiens pas la normalisation par capture même si elle est tentante pour « gommer l'effet session » : sur l'ESP32 le modèle verra aussi des moments où la baguette ne bouge pas, et cette normalisation les transforme en faux gestes.

**Question à te poser (je ne suis pas sûr de la réponse) :** faut il retirer la gravité de l'accéléro ? La garder donne l'orientation de la baguette, ce qui peut aider à distinguer une fente (baguette pointée vers l'avant) d'un éclair. La retirer rend le modèle insensible à la façon de tenir la baguette. Ça dépend de H7 et de ce que la classe décide dans le protocole.
""")

code(r"""
Xtr = Xw[tr].reshape(-1, 6)
mu, sigma = Xtr.mean(0), Xtr.std(0) + 1e-6
mn, mx = Xtr.min(0), Xtr.max(0)
FULL = np.array([8, 8, 8, 1000, 1000, 1000.])

norms = {
    "brut (g, °/s)": lambda X: X,
    "z-score": lambda X: (X - mu) / sigma,
    "min-max": lambda X: (X - mn) / (mx - mn),
    "pleine échelle": lambda X: X / FULL,
    "par capture": lambda X: (X - X.mean(1, keepdims=True)) / (X.std(1, keepdims=True) + 1e-6),
}

fig, axs = plt.subplots(1, len(norms), figsize=(20, 3.5))
for ax, (name, f) in zip(axs, norms.items()):
    Z = f(Xw[tr]).reshape(-1, 6)
    ax.boxplot([Z[:, j] for j in range(6)], showfliers=False); ax.set_xticks(range(1, 7), AXES); ax.set_title(name)
plt.tight_layout()

Zte = norms["min-max"](Xw[te]).reshape(-1, 6)
print("min-max : part des points de TEST hors de [0, 1] :", f"{((Zte < 0) | (Zte > 1)).mean():.2%}")
print("(sur les synthétiques ce chiffre est faible ; sur de vraies données, un jour où tu bouges plus fort, il grimpe)")
""")

md(r"""
Le box plot « brut » montre pourquoi il faut normaliser (le gyro écrase l'accéléro d'un facteur 100). Les box plots z-score et min-max se ressemblent, la vraie différence est dans la ligne imprimée : avec min-max, des points de test sortent de la plage vue au train dès que tu bouges plus fort qu'aux sessions d'entraînement.

Ci dessous, la preuve de ce que fait la normalisation par capture sur une baguette **immobile**. Il n'y a pas de classe repos dans la liste actuelle, donc on fabrique quelques fenêtres calmes juste pour la démonstration (gravité + bruit du capteur) :
""")

code(r"""
r_ = np.random.default_rng(3)
calm = np.zeros((5, WIN, 6)); calm[:, :, 2] = 1.0
calm[:, :, :3] += r_.normal(0, .02, (5, WIN, 3)); calm[:, :, 3:] += r_.normal(0, 1.5, (5, WIN, 3))
fig, axs = plt.subplots(1, 2, figsize=(12, 3), sharey=True)
axs[0].plot(norms["z-score"](calm)[:, :, 3].T); axs[0].set_title("immobile, gx, z-score global : reste plat")
axs[1].plot(norms["par capture"](calm)[:, :, 3].T); axs[1].set_title("immobile, gx, par capture : ressemble à un geste")
plt.tight_layout()
""")

md(r"""
## 6. Export

* `dataset_clean.npz` : fenêtres nettoyées en unités physiques, étiquettes, sessions et masque train/test. On stocke **avant** normalisation pour pouvoir changer d'avis.
* `imu_norm.h` : les constantes à recopier dans le firmware. Sur l'ESP32 on applique `(raw / LSB − mu) * inv_sigma` : une multiplication plutôt qu'une division par échantillon.
""")

code(r"""
OUT = Path("export_synthetique") if USE_SYNTHETIC else Path("../data/traite"); OUT.mkdir(parents=True, exist_ok=True)
np.savez_compressed(OUT / "dataset_clean.npz", X=Xw.astype(np.float32), y=y, session=groups,
                    train=tr, classes=np.array(CLASSES), fs=FS)

fmt = lambda v: ", ".join(f"{x:.6f}f" for x in v)
header = f'''// Généré par le notebook EDA baguette magique. Ne pas éditer à la main.
// Entrée attendue : valeurs brutes int16 du MPU, ordre ax ay az gx gy gz.
#pragma once
#define IMU_FS_HZ {FS}
#define IMU_WIN {WIN}
static const float IMU_LSB[6]       = {{{fmt([ACC_LSB_PER_G] * 3 + [GYR_LSB_PER_DPS] * 3)}}};
static const float IMU_MU[6]        = {{{fmt(mu)}}};
static const float IMU_INV_SIGMA[6] = {{{fmt(1 / sigma)}}};
static inline float imu_norm(int16_t raw, int ch) {{
    return ((float)raw / IMU_LSB[ch] - IMU_MU[ch]) * IMU_INV_SIGMA[ch];
}}
'''
(OUT / "imu_norm.h").write_text(header)
print(header)
""")

md(r"""
## 7. Ce qui reste à décider (à porter au protocole commun)

1. **Orientation du capteur sur la baguette** (H7) : photo de référence obligatoire dans le protocole.
2. **Plages du MPU** (H3) : ±8 g et ±1000 °/s validés dans le protocole. Le revers : la résolution baisse. Vérifier sur les vraies données que les gestes lents restent bien au dessus du bruit.
3. **Format d'envoi** : binaire plutôt que texte sur le port série si `fs_eff` reste sous 100 Hz.
4. **Liste des gestes** (H6) : avec seulement `cercle`, `eclair` et `fente`, le modèle répondra **toujours** l'une des trois, même quand la baguette est posée sur la table ou qu'on se gratte le nez. Deux solutions : ajouter des classes `repos` et `autre` à la collecte (coûte du temps de collecte, mais c'est la plus fiable), ou rejeter côté ESP32 quand l'énergie gyro est trop faible ou la confiance du modèle trop basse (gratuit, mais le seuil se règle à la main). À trancher avant la collecte, parce que rajouter `repos` après coup oblige tout le monde à refaire des captures.
5. **Sessions** : mieux vaut 4 sessions de 50 essais par geste, à des jours différents et en mélangeant les gestes dans chaque session, qu'une seule grosse session. Le script de capture met déjà la session dans le nom de fichier (`_S1_`), le notebook la lit directement.
""")

md(r"""
## 8. Et après : entraîner le modèle

Le notebook sert à regarder et à décider. L'entraînement et l'export vers l'ESP32 sont dans des scripts, pour être relancés en une commande après chaque session :

```
python modele/entrainer.py            # MLP sur caractéristiques, test sur la dernière session, rapport + header C
python modele/verifier_c.py           # le C embarqué donne-t-il les mêmes probabilités que Python ?
```

Puis flasher `firmware/baguette_inference/`. Le prétraitement de ces scripts (rééchantillonnage, recentrage avec le même seuil d'énergie, pas de Hampel) est volontairement plus simple que celui du notebook : il doit pouvoir être refait à l'identique sur l'ESP32.
""")

nb.cells = C
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
import sys
nbf.write(nb, sys.argv[1] if len(sys.argv) > 1 else "baguette_eda_nettoyage_normalisation.ipynb")
