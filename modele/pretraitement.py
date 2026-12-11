"""
Baguette magique : chargement des sessions et prétraitement commun à l'entraînement
et à l'inférence embarquée.

Règle d'or : tout ce qui est fait ici doit être refait À L'IDENTIQUE sur l'ESP32
(firmware/baguette_inference/baguette_modele.h). Si tu changes une fonction de ce
fichier, change la version C et relance `python modele/verifier_c.py`.

Formats lus :
0) un CSV par mouvement nommé personne_classe_numero.csv (oscar_cercle_001.csv, choix d'Oscar
   le 9 déc.), dans n'importe quel sous dossier ; session lue dans essais.csv si elle y est,
   sinon 4 blocs chronologiques par classe (numéros 1 à 50 = S1, etc.)
1) un CSV par classe (demande d'Oscar, 9 déc.) : oscar_cercle.csv, essais à la suite avec une
   colonne qui les numérote (num_echantillon, essai...) ; colonnes session et statut facultatives
   (sans session, les essais sont rangés en 4 blocs chronologiques S1 à S4).
2) protocole v0.1, un CSV par essai (écrit par capture_geste.py) :
  data/brut/G03_P07_S1/G03_P07_S1_cercle_012.csv   colonnes t_us,ax,ay,az,gx,gy,gz
  ax..az en g, gx..gz en °/s (le firmware convertit déjà, 4 décimales)
  essais.csv (fichier, geste, essai, statut ok/rate) dans chaque dossier de session
  calibration.json (optionnel) dans chaque dossier de session
"""
import csv
import json
import re
from pathlib import Path

import numpy as np

FS = 100                 # Hz, protocole
WIN = 200                # 2 s
SEUIL_ENERGIE_DPS = 20.0 # en dessous, la norme gyro ne compte pas dans le recentrage (bruit + biais)
N_SEG = 4                # moyennes par quart de fenêtre : garde un peu de l'ordre temporel
AXES = ["ax", "ay", "az", "gx", "gy", "gz"]

NOM_RE = re.compile(r"(G\d+)_(P\d+)_(?:(S\d+)_)?(.+)_(\d+)$")
NOM_SIMPLE_RE = re.compile(r"([^_]+)_(.+)_(\d+)$")   # oscar_cercle_001 : personne_classe_numero


# ------------------------------------------------------------------ chargement

def lire_csv(f):
    """Renvoie (t en s, x (n, 6) en g et °/s). Accepte aussi d'anciens CSV en LSB bruts."""
    with open(f, newline="", encoding="utf-8") as fh:
        lignes = [l for l in fh if l.strip() and not l.startswith("#")]
    r = csv.reader(lignes)
    tete = [c.strip().lower() for c in next(r)]
    data = np.array([[float(v) for v in row] for row in r if len(row) == len(tete)], dtype=float)
    if data.size == 0:
        return np.zeros(0), np.zeros((0, 6))
    col = {c: i for i, c in enumerate(tete)}
    if "t_us" in col:
        t = data[:, col["t_us"]] / 1e6
    elif "t_ms" in col:
        t = data[:, col["t_ms"]] / 1e3
    else:
        raise ValueError(f"{f} : ni t_us ni t_ms")
    x = data[:, [col[a] for a in AXES]]
    # Garde-fou : un CSV en LSB bruts (ancien firmware) a des accélérations de l'ordre de 4096
    if np.abs(x[:, :3]).max() > 50:
        x = x / np.array([4096.0] * 3 + [32.8] * 3)
    return t, x


def charger_calibration(dossier):
    f = Path(dossier) / "calibration.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def appliquer_calibration(x, cal):
    if cal is None:
        return x
    y = x.copy()
    y[:, :3] = (y[:, :3] - np.asarray(cal["accel_offset_g"])) / np.asarray(cal["accel_echelle"])
    y[:, 3:] = y[:, 3:] - np.asarray(cal["gyro_biais_dps"])
    return y


COL_NUM = ("num_echantillon", "echantillon_num", "num_essai", "essai", "num")
COL_CLASSE = ("classe", "geste", "echantillon")


def _lire_table(f):
    with open(f, newline="", encoding="utf-8") as fh:
        lignes = [l for l in fh if l.strip() and not l.startswith("#")]
    r = csv.DictReader(lignes)
    r.fieldnames = [c.strip().lower() for c in r.fieldnames]
    return r.fieldnames, list(r)


def charger_concatene(f, tete, rows):
    """Format « un CSV par classe » (oscar_cercle.csv) : toutes les lignes des essais à la suite,
    une colonne qui numérote l'essai (num_echantillon, essai...). La classe vient d'une colonne
    classe/geste si elle existe, sinon du nom du fichier (ce qui suit la personne).
    Renvoie une liste d'essais (classe, session, essai, t, x)."""
    col_num = next(c for c in COL_NUM if c in tete)
    col_cls = next((c for c in COL_CLASSE if c in tete and c != col_num), None)
    morceaux = Path(f).stem.split("_")
    cls_fichier = "_".join(morceaux[1:]) if len(morceaux) > 1 else morceaux[0]
    par_essai = {}
    for row in rows:
        if row.get("statut", "ok").strip().lower() not in ("ok", ""):
            continue
        cle = (row[col_cls] if col_cls else cls_fichier, row[col_num])
        par_essai.setdefault(cle, []).append(row)
    out = []
    for (cls, num), rs in par_essai.items():
        tcol = "t_us" if "t_us" in tete else "t_ms"
        t = np.array([float(r[tcol]) for r in rs]) / (1e6 if tcol == "t_us" else 1e3)
        x = np.array([[float(r[a]) for a in AXES] for r in rs])
        if np.abs(x[:, :3]).max() > 50:
            x = x / np.array([4096.0] * 3 + [32.8] * 3)
        sess = rs[0].get("session") or None
        try:
            num = int(float(num))
        except ValueError:
            num = len(out)
        out.append(dict(classe=cls, session=sess, essai=num, t=t, x=x))
    return out


def _sessions_chronologiques(essais, n=4):
    """Sans session connue : 4 blocs chronologiques par classe (S1 à S4), par numéro d'essai."""
    for cls in {e["classe"] for e in essais}:
        es = sorted((e for e in essais if e["classe"] == cls and not e["session"]), key=lambda e: e["essai"])
        for i, e in enumerate(es):
            e["session"] = f"S{1 + i * n // len(es)}"


def charger_orientation(dossier):
    """orientation.json écrit par la page (collecte/repere.py) : v_baguette = matrice . v_capteur."""
    f = Path(dossier) / "orientation.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def appliquer_orientation(x, rep):
    if rep is None:
        return x
    R = np.asarray(rep["matrice"], dtype=float)
    y = x.copy()
    y[:, :3] = x[:, :3] @ R.T
    y[:, 3:] = x[:, 3:] @ R.T
    return y


def charger_sessions(racine, calibrer=False, classes=None, repere=False):
    """calibrer : applique calibration.json du dossier ; repere : puis orientation.json
    (axes de la baguette : +X pointe, +Y gauche, +Z composants)."""
    """Parcourt racine récursivement. Renvoie une liste de dict
    (fichier, classe, session, essai, t, x) pour les essais 'ok'."""
    racine = Path(racine)
    statut, session_csv, essais = {}, {}, []
    # essais.csv peut être à côté des CSV ou au dessus (data/brut/oscar/essais.csv) : clé = nom du fichier
    for e in racine.rglob("essais.csv"):
        with open(e, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                statut[Path(row["fichier"]).name] = row.get("statut", "ok").strip().lower()
                if row.get("session"):
                    session_csv[Path(row["fichier"]).name] = row["session"].strip()
    ecartes = 0
    for f in sorted(racine.rglob("*.csv")):
        if f.name == "essais.csv":
            continue
        tete, rows = _lire_table(f)
        if any(c in tete for c in COL_NUM):          # format concaténé, un fichier par classe
            for e in charger_concatene(f, tete, rows):
                if (classes and e["classe"] not in classes) or len(e["t"]) < 0.8 * FS:
                    ecartes += 1
                    continue
                if calibrer:
                    e["x"] = appliquer_calibration(e["x"], charger_calibration(f.parent))
                if repere:
                    e["x"] = appliquer_orientation(e["x"], charger_orientation(f.parent))
                essais.append(dict(fichier=str(f), **e))
            continue
        m = NOM_RE.match(f.stem)
        if m:
            _, _, sess, cls, num = m.groups()
        else:
            m = NOM_SIMPLE_RE.match(f.stem)
            if not m:
                continue
            _, cls, num = m.groups()
            sess = None                       # pas de session dans le nom : blocs chronologiques
        if statut.get(f.name, "ok") != "ok" or (classes and cls not in classes):
            ecartes += 1
            continue
        t, x = lire_csv(f)
        if len(t) < 0.8 * FS:            # capture tronquée (< 0,8 s) : même règle que le notebook
            ecartes += 1
            continue
        if calibrer:
            x = appliquer_calibration(x, charger_calibration(f.parent))
        if repere:
            x = appliquer_orientation(x, charger_orientation(f.parent))
        sess = sess or session_csv.get(f.name)
        essais.append(dict(fichier=str(f), classe=cls, session=sess, essai=int(num), t=t, x=x))
    _sessions_chronologiques(essais)
    return essais, ecartes


# ------------------------------------------------------------------ prétraitement (identique en C)

def reechantillonner(t, x):
    """Grille régulière de 10 ms par interpolation linéaire (rattrape le jitter et les trous courts)."""
    t = t - t[0]
    t, idx = np.unique(t, return_index=True)
    x = x[idx]
    grille = np.arange(0, t[-1] + 1e-9, 1 / FS)
    return np.column_stack([np.interp(grille, t, x[:, j]) for j in range(6)])


def recentrer(x, win=WIN):
    """Fenêtre de `win` points centrée sur le barycentre de l'énergie gyro au dessus du seuil.
    Bords complétés en répétant la première ou la dernière valeur (jamais des zéros)."""
    n = len(x)
    e = np.sqrt((x[:, 3:] ** 2).sum(1)) - SEUIL_ENERGIE_DPS
    e = np.maximum(e, 0)
    s = e.sum()
    c = int(np.floor((e * np.arange(n)).sum() / s + 0.5)) if s > 0 else n // 2
    debut = c - win // 2
    idx = np.clip(np.arange(debut, debut + win), 0, n - 1)
    return x[idx]


def fenetre(t, x):
    return recentrer(reechantillonner(t, x))


def noms_features():
    noms = []
    for a in AXES:
        noms += [f"{a}_moy", f"{a}_std", f"{a}_min", f"{a}_max"] + [f"{a}_q{k + 1}" for k in range(N_SEG)]
    return noms + ["g_norme_moy", "g_norme_max", "a_norme_std", "a_norme_max"]


def features(w):
    """w : (WIN, 6). 52 caractéristiques, dans cet ordre exact (le C fait la même chose)."""
    f = []
    seg = WIN // N_SEG
    for j in range(6):
        v = w[:, j]
        m = v.mean()
        f += [m, np.sqrt(((v - m) ** 2).mean()), v.min(), v.max()]
        f += [v[k * seg:(k + 1) * seg].mean() for k in range(N_SEG)]
    gn = np.sqrt((w[:, 3:] ** 2).sum(1))
    an = np.sqrt((w[:, :3] ** 2).sum(1))
    am = an.mean()
    f += [gn.mean(), gn.max(), np.sqrt(((an - am) ** 2).mean()), an.max()]
    return np.array(f)


N_FEATURES = len(noms_features())
