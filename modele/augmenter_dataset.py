"""
Dataset partagé de la classe (branche data_oscar) : essais RÉELS d'Oscar + essais SYNTHÉTIQUES
dérivés, classe `bruit` simulée, normalisation z-score par axe.

    .venv/bin/python modele/augmenter_dataset.py --sortie data/traite/data_oscar --seed 20261211

Entrées (jamais modifiées) :
  data/brut/oscar/<classe>/oscar_<classe>_NNN.csv + essais.csv   essais réussis (100 Hz, 200 lignes)
  data/rejets/oscar/expe/*.csv                                    31 captures « baguette posée » (ratés expe)

Sorties (format des branches data_paco / data_romain du dépôt Pacotiber/Dataset_mpu_movement) :
  raw/oscar/...                    copie octet pour octet des CSV bruts d'Oscar (essais, rejets, calibrations)
  classes/<classe>/<classe>_NNN.csv  réels d'abord (NNN bas), puis synthétiques ; colonnes
                                   session_id,segment_id,label,sample_idx,t,ax,ay,az,gx,gy,gz
  classes/correspondance.csv       origine de chaque fichier (reel / synthetique), source, paramètres
  normalized/classes/...           mêmes fichiers en z-score par axe
  normalized/normalization.json    moyennes et écarts types (calculés sur les RÉELS seulement)
  normalized/imu_norm.h            mêmes stats pour le firmware (entrée int16 brute du MPU)

Tout est reproductible : même seed -> mêmes fichiers.
"""
import argparse
import csv
import json
import shutil
from pathlib import Path

import numpy as np

CLASSES = ["cercle", "eclair", "triangle", "huit", "expe"]
AXES = ["ax", "ay", "az", "gx", "gy", "gz"]
FS = 100.0
N = 200
LSB = np.array([4096.0] * 3 + [32.8] * 3)      # ±8 g, ±1000 °/s (firmware v1.1.0)
VERSION = "oscar_augment_v1"


# ---------------------------------------------------------------- lecture
def lire(f):
    d = np.loadtxt(f, delimiter=",", skiprows=1)
    assert d.shape == (N, 7), (f, d.shape)
    return d[:, 1:]


def quantifier(x):
    return np.round(x * LSB) / LSB


def ar1(rng, n, k, phi):
    """Bruit AR(1) de variance 1 par colonne (le DLPF 44 Hz corrèle un peu les échantillons voisins)."""
    e = rng.standard_normal((n, k))
    y = np.empty_like(e)
    y[0] = e[0]
    for i in range(1, n):
        y[i] = phi * y[i - 1] + np.sqrt(1 - phi ** 2) * e[i]
    return y


def passe_bas(x, fc):
    """Passe-bas FFT avec miroir aux bords (pas de scipy)."""
    n = len(x)
    xx = np.concatenate([x[::-1], x, x[::-1]])
    F = np.fft.rfft(xx, axis=0)
    f = np.fft.rfftfreq(len(xx), 1 / FS)
    F[f > fc] = 0
    return np.fft.irfft(F, len(xx), axis=0)[n:2 * n]


def rot_mat(v):
    """Matrice de rotation d'un vecteur rotation v (rad), Rodrigues."""
    th = np.linalg.norm(v)
    if th < 1e-12:
        return np.eye(3)
    k = v / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(th) * K + (1 - np.cos(th)) * K @ K


def rot_alea(rng, deg_max):
    ax = rng.standard_normal(3)
    ax /= np.linalg.norm(ax)
    return rot_mat(ax * np.radians(rng.uniform(0, deg_max)))


# ---------------------------------------------------------------- modèle capteur estimé sur les vraies données
def estimer_capteur(reels, rejets):
    """Bruit, biais gyro et déformation de l'accéléro (gain + offset par axe) estimés sur les données réelles."""
    R = np.stack(rejets)                                   # baguette posée, immobile
    resid = R - R.mean(1, keepdims=True)
    bruit_std = resid.reshape(-1, 6).std(0)
    phi = float(np.mean([np.corrcoef(resid[:, :-1, k].ravel(), resid[:, 1:, k].ravel())[0, 1] for k in range(6)]))
    biais_gyro = R[:, :, 3:].mean((0, 1))

    # gravité « au repos » : posée (rejets) + 200 premières ms des essais tenus immobiles
    debuts, tremb = [], []
    for c in CLASSES:
        for e in reels[c]:
            if "depart pas immobile" in e["alertes"]:
                continue
            w = e["x"][:20]
            debuts.append(w[:, :3].mean(0))
            tremb.append(w.std(0))
    pts = np.vstack([R[:, :, :3].mean(1), np.array(debuts)])

    # Les orientations au repos sont trop peu variées (presque toujours face en haut) pour ajuster
    # un gain et un offset par axe : on garde un gain global = |a| médian au repos (≈ 1,10 g,
    # l'accéléro n'est pas calibré) et un offset nul.
    na = np.linalg.norm(pts, axis=1)
    k = np.full(3, float(np.median(na)))
    o = np.zeros(3)
    g_dirs_main = np.array(debuts) / np.linalg.norm(debuts, axis=1, keepdims=True)
    tremb = np.median(np.array(tremb), 0)
    return dict(bruit_std=bruit_std, phi=phi, biais_gyro=biais_gyro, gain=k, offset=o,
                g_main=g_dirs_main, tremb_std=tremb,
                norme_repos_std=float(na.std()))


# ---------------------------------------------------------------- classe bruit simulée
def simuler_bruit(rng, cap):
    """Baguette posée ou tenue (immobile, tremblement, petit réajustement lent).

    L'orientation est intégrée depuis la vitesse angulaire simulée : la gravité vue par
    l'accéléro tourne exactement comme le dit le gyro (cohérence physique)."""
    mode = rng.choice(["posee", "tenue", "reajuste"], p=[0.35, 0.45, 0.20])
    if mode == "posee":
        # face composants en haut (mesuré), retournée, sur la tranche : petites inclinaisons de la table
        bases = np.array([[0, 0, 1], [0, 0, -1], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], float)
        g0 = bases[rng.choice(6, p=[0.5, 0.2, 0.075, 0.075, 0.075, 0.075])]
        g0 = rot_alea(rng, 5) @ g0
        omega = np.zeros((N, 3))
        lin = np.zeros((N, 3))
    else:
        # orientation de départ tirée parmi les vraies prises en main d'Oscar, perturbée de ±15°
        g0 = rot_alea(rng, 15) @ cap["g_main"][rng.integers(len(cap["g_main"]))]
        s = cap["tremb_std"] * rng.uniform(0.4, 1.3)
        # tremblement physiologique 6-12 Hz + dérive lente < 1 Hz
        bb = rng.standard_normal((N, 3))
        trem = passe_bas(bb, 12) - passe_bas(bb, 6)          # bande 6-12 Hz
        trem = trem / trem.std(0) * s[3:] * 0.8
        der = passe_bas(rng.standard_normal((N, 3)), 0.8)
        der = der / (der.std(0) + 1e-9) * s[3:] * 0.6
        omega = trem + der                                   # deg/s
        lin = passe_bas(rng.standard_normal((N, 3)), 10)
        lin = lin / lin.std(0) * s[:3] * 0.5                # g, petits à-coups de la main
        if mode == "reajuste":
            # petit mouvement lent : 5 à 25°, pic < 40 °/s (sous le seuil « geste » de 50 °/s)
            ang = rng.uniform(5, 25)
            d = max(rng.uniform(0.5, 1.2), 2 * ang / 40)      # profil sin² : pic = 2·angle/durée < 40 °/s
            t0 = rng.uniform(0, 2 - d)
            t = np.arange(N) / FS
            u = np.clip((t - t0) / d, 0, 1)
            prof = np.where((u > 0) & (u < 1), np.sin(np.pi * u) ** 2, 0)
            ax_ = rng.standard_normal(3)
            ax_ /= np.linalg.norm(ax_)
            omega = omega + np.outer(prof / (prof.sum() / FS), ax_ * ang)
    # intégration de l'orientation : la gravité tourne à l'inverse de la rotation du capteur
    g = np.empty((N, 3))
    gi = g0 / np.linalg.norm(g0)
    for i in range(N):
        g[i] = gi
        gi = rot_mat(-np.radians(omega[i]) / FS) @ gi
    acc = (g + lin) * cap["gain"] + cap["offset"]
    biais = cap["biais_gyro"] + rng.normal(0, 0.4, 3)       # dérive thermique du biais d'une capture à l'autre
    gyr = omega + biais
    x = np.hstack([acc, gyr]) + ar1(rng, N, 6, cap["phi"]) * cap["bruit_std"] * rng.uniform(0.8, 1.5)
    return quantifier(x), {"mode": mode}


# ---------------------------------------------------------------- augmentation d'un vrai essai
def augmenter(rng, x, cap):
    """Variante plausible d'un vrai geste. Paramètres tirés petits pour rester dans la classe."""
    p = {}
    bg = cap["biais_gyro"]
    a, w = x[:, :3].copy(), x[:, 3:] - bg                  # on retire le biais estimé avant de tourner

    # 1) vitesse : time warping lisse et monotone (le geste est un peu plus rapide ou lent par endroits)
    t = np.arange(N, dtype=float)
    knots = rng.normal(1.0, 0.08, 6)
    vit = np.interp(t, np.linspace(0, N - 1, 6), knots)
    vit = np.clip(vit, 0.8, 1.2)
    tau = np.concatenate([[0], np.cumsum(vit[:-1])])
    tau = tau * (N - 1) / tau[-1] * rng.uniform(0.92, 1.08)  # durée globale ±8 %
    # 2) décalage dans la fenêtre ±10 échantillons (±100 ms)
    dec = int(rng.integers(-10, 11))
    tau = tau - tau.mean() + (N - 1) / 2 + dec
    tau = np.clip(tau, 0, N - 1)                            # bords : on prolonge le premier/dernier échantillon
    a = np.stack([np.interp(tau, t, a[:, k]) for k in range(3)], 1)
    w = np.stack([np.interp(tau, t, w[:, k]) for k in range(3)], 1)
    dtau = np.gradient(tau)
    w = w * dtau[:, None]                                   # aller plus vite = tourner plus vite
    p["vitesse_moy"] = round(float(dtau.mean()), 3)
    p["decalage_ech"] = dec

    # 3) amplitude : ±10 % sur le gyro et sur la partie dynamique de l'accéléro (la gravité ne change pas)
    s = rng.uniform(0.9, 1.1)
    grav = passe_bas(a, 1.5)
    a = grav + (a - grav) * s * dtau.mean() ** 2
    w = w * s
    p["amplitude"] = round(float(s), 3)

    # 4) petite rotation 3D du repère (capteur monté un peu autrement, baguette tenue un peu tournée)
    ang_max = 10.0
    Rm = rot_alea(rng, ang_max)
    a = (a - cap["offset"]) @ Rm.T + cap["offset"]
    w = w @ Rm.T
    p["rotation_deg"] = round(float(np.degrees(np.arccos(np.clip((np.trace(Rm) - 1) / 2, -1, 1)))), 2)

    # 5) biais gyro qui dérive un peu + bruit capteur (même spectre que le vrai bruit)
    bnew = bg + rng.normal(0, 0.4, 3)
    y = np.hstack([a, w + bnew])
    y = y + ar1(rng, N, 6, cap["phi"]) * cap["bruit_std"] * rng.uniform(1.0, 3.0)
    # saturation du capteur
    y[:, :3] = np.clip(y[:, :3], -8, 8 - 1 / 4096)
    y[:, 3:] = np.clip(y[:, 3:], -1000, 1000 - 1 / 32.8)
    return quantifier(y), p


# ---------------------------------------------------------------- écriture
def ecrire(path, session, seg, label, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["session_id", "segment_id", "label", "sample_idx", "t"] + AXES)
        for i in range(N):
            wr.writerow([session, seg, label, i, f"{i / FS:.2f}"] + [f"{v:.4f}" for v in x[i]])


def ecrire_norm(path, session, seg, label, z):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["session_id", "segment_id", "label", "sample_idx", "t"] + AXES)
        for i in range(N):
            wr.writerow([session, seg, label, i, f"{i / FS:.2f}"] + [f"{v:.5f}" for v in z[i]])


def main():
    ap = argparse.ArgumentParser()
    racine = Path(__file__).resolve().parents[1]
    ap.add_argument("--brut", default=racine / "data/brut/oscar", type=Path)
    ap.add_argument("--rejets", default=racine / "data/rejets/oscar", type=Path)
    ap.add_argument("--calibration", default=racine / "data/calibration", type=Path)
    ap.add_argument("--sortie", default=racine / "data/traite/data_oscar", type=Path)
    ap.add_argument("--par-classe", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261211)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    out = a.sortie
    if out.exists():
        shutil.rmtree(out)

    # -- vrais essais
    reels = {}
    for c in CLASSES:
        rows = list(csv.DictReader(open(a.brut / c / "essais.csv", encoding="utf-8")))
        reels[c] = [dict(fichier=r["fichier"], lot=r["lot"], num=int(r["num_echantillon"]),
                         alertes=r["alertes"], x=lire(a.brut / c / r["fichier"]))
                    for r in rows if r["statut"] == "ok"]
    rejets_f = sorted((a.rejets / "expe").glob("*.csv"))
    rejets = [lire(f) for f in rejets_f]
    cap = estimer_capteur(reels, rejets)

    corr = []
    data = {}          # (classe, nom) -> x, pour la normalisation
    # -- gestes : réels puis synthétiques jusqu'à par-classe
    for c in CLASSES:
        n = 0
        for e in reels[c]:
            n += 1
            nom = f"{c}_{n:03d}.csv"
            sess = f"oscar_{e['lot']}"
            ecrire(out / "classes" / c / nom, sess, e["num"], c, e["x"])
            data[(c, nom, sess, e["num"])] = e["x"]
            corr.append(dict(fichier=f"{c}/{nom}", session_id=sess, segment_id=e["num"], origine="reel",
                             source=f"raw/oscar/brut/{c}/{e['fichier']}", methode="aucune (copie du brut)",
                             parametres="", alertes_collecte=e["alertes"]))
        i = 0
        while n < a.par_classe:
            src = reels[c][i % len(reels[c])]     # chaque vrai essai sert le même nombre de fois (±1)
            i += 1
            x, p = augmenter(rng, src["x"], cap)
            n += 1
            nom = f"{c}_{n:03d}.csv"
            sess = f"oscar_synth_{VERSION}"
            ecrire(out / "classes" / c / nom, sess, n, c, x)
            data[(c, nom, sess, n)] = x
            corr.append(dict(fichier=f"{c}/{nom}", session_id=sess, segment_id=n, origine="synthetique",
                             source=f"raw/oscar/brut/{c}/{src['fichier']}",
                             methode="time warping + decalage + amplitude + rotation 3D + biais gyro + bruit capteur",
                             parametres=json.dumps(p), alertes_collecte=""))

    # -- bruit : vraies captures « baguette posée » puis simulation
    c = "bruit"
    n = 0
    for f, x in zip(rejets_f, rejets):
        n += 1
        nom = f"{c}_{n:03d}.csv"
        sess = "oscar_rejets_20261211T1426"
        ecrire(out / "classes" / c / nom, sess, n, c, x)
        data[(c, nom, sess, n)] = x
        corr.append(dict(fichier=f"{c}/{nom}", session_id=sess, segment_id=n, origine="reel",
                         source=f"raw/oscar/rejets/expe/{f.name}",
                         methode="aucune : capture expe ratee (baguette posee, aucun geste), reetiquetee bruit",
                         parametres="", alertes_collecte="signal plat, pas de geste"))
    while n < a.par_classe:
        x, p = simuler_bruit(rng, cap)
        n += 1
        nom = f"{c}_{n:03d}.csv"
        sess = f"oscar_synth_{VERSION}"
        ecrire(out / "classes" / c / nom, sess, n, c, x)
        data[(c, nom, sess, n)] = x
        corr.append(dict(fichier=f"{c}/{nom}", session_id=sess, segment_id=n, origine="synthetique",
                         source="simulation (modele capteur estime sur les vraies donnees)",
                         methode="simulation physique : gravite + rotation integree + tremblement + biais + bruit",
                         parametres=json.dumps(p), alertes_collecte=""))

    with open(out / "classes" / "correspondance.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(corr[0].keys()))
        wr.writeheader()
        wr.writerows(corr)

    # -- normalisation : stats sur les RÉELS seulement (les synthétiques sont dérivés des réels)
    reel_set = {r["fichier"] for r in corr if r["origine"] == "reel"}
    Xr = np.vstack([x for (c, nom, _, _), x in data.items() if f"{c}/{nom}" in reel_set])
    mu, sd = Xr.mean(0), Xr.std(0)
    Xall = np.vstack(list(data.values()))
    for (c, nom, sess, seg), x in data.items():
        ecrire_norm(out / "normalized" / "classes" / c / nom, sess, seg, c, (x - mu) / sd)
    norm = {
        "methode": "z-score par axe : z = (x - moyenne) / ecart_type",
        "source": f"essais REELS d'Oscar seulement ({len(reel_set)} fichiers, {len(Xr)} echantillons), capteur brut non calibre, axes du capteur",
        "unites_avant": {k: ("g" if k[0] == "a" else "deg/s") for k in AXES},
        "mean": {k: float(v) for k, v in zip(AXES, mu)},
        "std": {k: float(v) for k, v in zip(AXES, sd)},
        "controle_tout_le_jeu": {"mean_z": {k: round(float(v), 4) for k, v in zip(AXES, ((Xall - mu) / sd).mean(0))},
                                 "std_z": {k: round(float(v), 4) for k, v in zip(AXES, ((Xall - mu) / sd).std(0))}},
        "attention": "Les branches data_paco et data_romain utilisent la normalisation de Romain : pour melanger les jeux, renormaliser classes/ (brut) avec une seule et meme paire moyenne/ecart type.",
    }
    (out / "normalized").mkdir(parents=True, exist_ok=True)
    (out / "normalized" / "normalization.json").write_text(json.dumps(norm, indent=2, ensure_ascii=False), encoding="utf-8")
    h = ["// Généré par modele/augmenter_dataset.py (seed %d). Ne pas éditer à la main." % a.seed,
         "// Stats calculées sur les essais RÉELS d'Oscar (capteur brut, axes du capteur, non calibré).",
         "// Entrée attendue : valeurs brutes int16 du MPU (±8 g, ±1000 °/s), ordre ax ay az gx gy gz.",
         "#pragma once",
         "#define IMU_FS_HZ 100",
         "#define IMU_WIN 200",
         "static const float IMU_LSB[6]       = {%s};" % ", ".join(f"{v:.6f}f" for v in LSB),
         "static const float IMU_MU[6]        = {%s};" % ", ".join(f"{v:.6f}f" for v in mu),
         "static const float IMU_INV_SIGMA[6] = {%s};" % ", ".join(f"{1 / v:.6f}f" for v in sd),
         "static inline float imu_norm(int16_t raw, int ch) {",
         "    return ((float)raw / IMU_LSB[ch] - IMU_MU[ch]) * IMU_INV_SIGMA[ch];",
         "}", ""]
    (out / "normalized" / "imu_norm.h").write_text("\n".join(h), encoding="utf-8")

    # -- brut d'Oscar copié tel quel
    shutil.copytree(a.brut, out / "raw" / "oscar" / "brut")
    shutil.copytree(a.rejets, out / "raw" / "oscar" / "rejets")
    shutil.copytree(a.calibration, out / "raw" / "oscar" / "calibration")

    meta = {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in cap.items() if k != "g_main"}
    meta["nb_orientations_main"] = int(len(cap["g_main"]))
    (out / "modele_capteur.json").write_text(json.dumps({"seed": a.seed, "version": VERSION, "capteur_estime": meta},
                                                        indent=2), encoding="utf-8")
    from collections import Counter
    print(Counter((r["fichier"].split("/")[0], r["origine"]) for r in corr))
    print(json.dumps(meta, indent=1))
    print("mu", np.round(mu, 4), "sd", np.round(sd, 4))


if __name__ == "__main__":
    main()
