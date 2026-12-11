"""
Baguette magique : dessin du geste a partir d'un CSV enregistre (t_us,ax,ay,az,gx,gy,gz).

Ce qu'on dessine : la DIRECTION de la pointe de la baguette, vue de face, en degres
(a droite / en haut), comme un laser accroche a la pointe. Pas sa position dans l'espace.

Pourquoi pas la position 3D ? Elle demande d'integrer deux fois l'accelero, apres avoir retire
la gravite avec une orientation qui n'est jamais parfaite. Une erreur de 1 degre sur l'orientation
laisse 0,017 g de fausse acceleration, soit 0,5 * 0,17 m/s2 * t^2 : 9 cm d'erreur a 1 s, 34 cm a 2 s,
pour un geste qui fait 30 a 60 cm. Le panneau « derive » de la figure (--derive) le montre sur tes
propres donnees. L'orientation, elle, ne s'integre qu'UNE fois (gyro) : avec le biais gyro de la
calibration, elle derive de quelques degres sur 2 s, et la gravite la recale en roulis et tangage.

Etapes :
  1. calibration.json (biais gyro, offset et echelle accel), dans le repere du capteur, si fournie
  2. orientation.json (matrice capteur -> baguette : +X pointe, +Y gauche, +Z composants), si fournie
  3. orientation initiale depuis la gravite (debut de capture, cap = 0), puis gyro integre
     (Madgwick) ; la gravite ne corrige que quand |a| est proche de 1 g (pas pendant un coup sec)
  4. pointe = R . (1,0,0) dans le monde (Z vers le haut). Sans magnetometre le cap n'a pas de
     reference : on tourne le dessin pour que la direction moyenne de la pointe soit « devant »
  5. dessin : u = azimut vers la droite, v = elevation, en degres

    python modele/trajectoire.py data/brut/cercle/oscar_cercle_001.csv --derive
    python modele/trajectoire.py data/brut --grille 12 --sortie modele/sortie/dessins.png
    python modele/trajectoire.py --demo /tmp/demo     # CSV synthetiques coherents (cercle, huit, ...)

Options --calib et --orientation : chemins des JSON ; sinon on cherche calibration.json et
orientation.json dans le dossier du CSV et ses parents (comme les sessions les copient).
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np

D2R = math.pi / 180
SEUIL_MOUVEMENT_DPS = 30.0   # au dessus, la baguette bouge
TOLERANCE_GRAVITE_G = 0.15   # | |a| - 1 g | sous ce seuil : la gravite peut corriger l'orientation


# ---------------------------------------------------------------- lecture

def lire_csv(chemin):
    """-> t (s, depart 0), a (n,3) en g, g (n,3) en deg/s, dans le repere du capteur."""
    d = np.genfromtxt(chemin, delimiter=",", names=True)
    t = (d["t_us"] - d["t_us"][0]) / 1e6
    a = np.column_stack([d["ax"], d["ay"], d["az"]])
    g = np.column_stack([d["gx"], d["gy"], d["gz"]])
    return t, a, g


def chercher_json(csv, nom, explicite=None):
    if explicite:
        return json.loads(Path(explicite).read_text(encoding="utf-8"))
    for dos in list(Path(csv).resolve().parents)[:4]:
        f = dos / nom
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def preparer(a, g, cal=None, rep=None):
    """Calibration (repere capteur) puis passage au repere baguette."""
    a, g = a.copy(), g.copy()
    if cal:
        a = (a - np.array(cal["accel_offset_g"])) / np.array(cal["accel_echelle"])
        g = g - np.array(cal["gyro_biais_dps"])
    if rep:
        R = np.array(rep["matrice"], dtype=float)
        a, g = a @ R.T, g @ R.T
    return a, g


# ---------------------------------------------------------------- orientation

def quat_depuis_gravite(a):
    """Quaternion (w,x,y,z) baguette -> monde, cap nul, a partir d'un accel au repos."""
    ax, ay, az = a / (np.linalg.norm(a) or 1.0)
    roulis = math.atan2(ay, az)
    tangage = math.atan2(-ax, math.hypot(ay, az))
    cr, sr, cp, sp = math.cos(roulis / 2), math.sin(roulis / 2), math.cos(tangage / 2), math.sin(tangage / 2)
    return np.array([cr * cp, sr * cp, cr * sp, -sr * sp])


def madgwick(q, gyr, acc, dt, beta):
    """Meme filtre que collecte/web/orientation.js. gyr en rad/s, acc en g (normalise ici)."""
    q0, q1, q2, q3 = q
    gx, gy, gz = gyr
    d = 0.5 * np.array([-q1 * gx - q2 * gy - q3 * gz,
                        q0 * gx + q2 * gz - q3 * gy,
                        q0 * gy - q1 * gz + q3 * gx,
                        q0 * gz + q1 * gy - q2 * gx])
    n = np.linalg.norm(acc)
    if beta > 0 and n > 0:
        ax, ay, az = acc / n
        f = np.array([2 * (q1 * q3 - q0 * q2) - ax,
                      2 * (q0 * q1 + q2 * q3) - ay,
                      2 * (0.5 - q1 * q1 - q2 * q2) - az])
        J = np.array([[-2 * q2, 2 * q3, -2 * q0, 2 * q1],
                      [2 * q1, 2 * q0, 2 * q3, 2 * q2],
                      [0, -4 * q1, -4 * q2, 0]])
        s = J.T @ f
        ns = np.linalg.norm(s)
        if ns > 0:
            d -= beta * s / ns
    q = q + d * dt
    return q / np.linalg.norm(q)


def matrice(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def orientations(t, a, g, beta=0.05):
    """Matrices baguette -> monde (n,3,3)."""
    bouge = np.linalg.norm(g, axis=1) > SEUIL_MOUVEMENT_DPS
    i0 = int(np.argmax(bouge)) if bouge.any() else len(t)
    repos = a[:max(1, min(i0, 20))]          # debut immobile (ou au pire le premier echantillon)
    q = quat_depuis_gravite(repos.mean(axis=0))
    Rs = np.empty((len(t), 3, 3))
    for k in range(len(t)):
        if k:
            dt = t[k] - t[k - 1]
            if not 0 < dt < 0.1:
                dt = 0.01
            calme = abs(np.linalg.norm(a[k]) - 1) < TOLERANCE_GRAVITE_G
            q = madgwick(q, g[k] * D2R, a[k], dt, beta if calme else 0.0)
        Rs[k] = matrice(q)
    return Rs


# ---------------------------------------------------------------- dessin

def pointe_2d(Rs):
    """Direction de la pointe -> (u, v) en degres : u vers la droite, v vers le haut.
    Le cap est choisi pour que la direction moyenne de la pointe soit droit devant."""
    p = Rs[:, :, 0]                                   # (n,3) : +X baguette dans le monde
    m = p.mean(axis=0)
    cap0 = math.atan2(m[1], m[0]) if math.hypot(m[0], m[1]) > 0.05 else 0.0
    az = np.unwrap(np.arctan2(p[:, 1], p[:, 0]) - cap0)
    az = (az + np.pi) % (2 * np.pi) - np.pi if abs(az.mean()) > np.pi else az
    el = np.arcsin(np.clip(p[:, 2], -1, 1))
    return -az / D2R, el / D2R                         # +Y monde = gauche, donc u = -azimut


def position_double_integration(t, a, Rs):
    """La voie a NE PAS suivre, pour la montrer : position (n,3) en m, meme repere que pointe_2d."""
    aw = np.einsum("nij,nj->ni", Rs, a) - np.array([0, 0, 1.0])
    aw *= 9.81
    dt = np.diff(t, prepend=t[0])
    v = np.cumsum(aw * dt[:, None], axis=0)
    return np.cumsum(v * dt[:, None], axis=0)


def tracer(csv, cal=None, rep=None, beta=0.05):
    t, a, g = lire_csv(csv)
    a, g = preparer(a, g, cal, rep)
    Rs = orientations(t, a, g, beta)
    u, v = pointe_2d(Rs)
    return {"t": t, "u": u, "v": v, "Rs": Rs, "a": a, "g": g}


# ---------------------------------------------------------------- figures

def _ligne_temps(ax, u, v, t, cmap="viridis", lw=2.0, alpha=1.0):
    from matplotlib.collections import LineCollection
    pts = np.column_stack([u, v]).reshape(-1, 1, 2)
    lc = LineCollection(np.concatenate([pts[:-1], pts[1:]], axis=1), cmap=cmap, lw=lw, alpha=alpha)
    lc.set_array(t[:-1])
    ax.add_collection(lc)
    ax.plot(u[0], v[0], "o", ms=5, color="#2bb673")
    ax.plot(u[-1], v[-1], "s", ms=5, color="#e5484d")
    return lc


def figure_un(csv, cal, rep, derive, sortie):
    import matplotlib.pyplot as plt
    r = tracer(csv, cal, rep)
    n = 2 if derive else 1
    fig, axs = plt.subplots(1, n, figsize=(5.5 * n, 5), squeeze=False)
    ax = axs[0, 0]
    lc = _ligne_temps(ax, r["u"], r["v"], r["t"])
    ax.set_aspect("equal"); ax.autoscale()
    ax.set_xlabel("vers la droite (deg)"); ax.set_ylabel("vers le haut (deg)")
    ax.set_title(f"{Path(csv).name}\npointe de la baguette, vue de face")
    fig.colorbar(lc, ax=ax, label="temps (s)", shrink=.8)
    if derive:
        p = position_double_integration(r["t"], r["a"], r["Rs"])
        m = r["Rs"][:, :, 0].mean(axis=0); c0 = math.atan2(m[1], m[0])
        x = -(-math.sin(c0) * p[:, 0] + math.cos(c0) * p[:, 1]) * 100   # droite, en cm
        z = p[:, 2] * 100
        ax2 = axs[0, 1]
        _ligne_temps(ax2, x, z, r["t"], cmap="magma")
        ax2.set_aspect("equal"); ax2.autoscale()
        ax2.set_xlabel("vers la droite (cm)"); ax2.set_ylabel("vers le haut (cm)")
        fin = np.linalg.norm(p[-1]) * 100
        ax2.set_title(f"position par double integration (derive)\n{fin:.0f} cm du depart a la fin")
    fig.tight_layout()
    _sauver(fig, sortie)


def figure_grille(dossier, n_par_classe, cal_explicite, rep_explicite, sortie):
    """Une case par classe, n essais superposes, recentres sur leur point de depart."""
    import matplotlib.pyplot as plt
    fichiers = sorted(Path(dossier).rglob("*.csv"))
    fichiers = [f for f in fichiers if f.name not in ("essais.csv",)]
    par_classe = {}
    for f in fichiers:
        cls = _classe(f)
        if cls:
            par_classe.setdefault(cls, []).append(f)
    if not par_classe:
        raise SystemExit(f"aucun CSV de geste sous {dossier}")
    classes = sorted(par_classe)
    fig, axs = plt.subplots(1, len(classes), figsize=(3.6 * len(classes), 3.8), squeeze=False)
    for ax, cls in zip(axs[0], classes):
        choix = par_classe[cls]
        pas = max(1, len(choix) // n_par_classe)
        for f in choix[::pas][:n_par_classe]:
            r = tracer(f, chercher_json(f, "calibration.json", cal_explicite),
                       chercher_json(f, "orientation.json", rep_explicite))
            ax.plot(r["u"] - r["u"][0], r["v"] - r["v"][0], lw=1, alpha=.6)
        ax.plot(0, 0, "o", color="#2bb673", ms=5)
        ax.set_aspect("equal"); ax.set_title(f"{cls} ({len(choix)} essais)")
        ax.set_xlabel("droite (deg)")
    axs[0, 0].set_ylabel("haut (deg)")
    fig.suptitle("Dessin de la pointe, essais superposes (depart = point vert)")
    fig.tight_layout()
    _sauver(fig, sortie)


def _classe(f):
    """oscar_cercle_001.csv -> cercle ; G03_P07_S1_cercle_012.csv -> cercle."""
    morceaux = f.stem.split("_")
    return morceaux[-2] if len(morceaux) >= 2 and morceaux[-1].isdigit() else None


def _sauver(fig, sortie):
    import matplotlib.pyplot as plt
    if sortie:
        Path(sortie).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(sortie, dpi=130)
        print("Figure :", sortie)
    else:
        plt.show()


# ---------------------------------------------------------------- demo coherente

def _quat_mul(p, q):
    w1, x1, y1, z1 = p; w2, x2, y2, z2 = q
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


def _quat_cap_elev(cap, elev):
    """Pointe vers (cap, elevation), roulis nul : q = Rz(cap) Ry(-elev)."""
    qz = np.array([math.cos(cap / 2), 0, 0, math.sin(cap / 2)])
    qy = np.array([math.cos(-elev / 2), 0, math.sin(-elev / 2), 0])
    return _quat_mul(qz, qy)


FORMES = {
    # (u_droite, v_haut) en degres en fonction de s dans [0,1]
    "cercle": lambda s: (25 * np.sin(2 * np.pi * s), 25 * np.cos(2 * np.pi * s)),
    "huit": lambda s: (30 * np.sin(2 * np.pi * s), 18 * np.sin(4 * np.pi * s)),
    "triangle": lambda s: (np.interp(s, [0, 1/3, 2/3, 1], [0, 25, -25, 0]), np.interp(s, [0, 1/3, 2/3, 1], [25, -18, -18, 25])),
    "eclair": lambda s: (np.interp(s, [0, .33, .66, 1], [-15, 15, -15, 15]), np.interp(s, [0, 1], [30, -30])),
}


def demo(sortie, seed=0, cap0_deg=37.0):
    """CSV synthetiques PHYSIQUEMENT coherents : on fixe la trajectoire de la pointe, on en deduit
    le gyro et l'accelero (gravite + un peu d'acceleration du bras), avec bruit et biais gyro.
    Sert a verifier que le dessin retrouve la forme (cap de depart quelconque : cap0_deg)."""
    rng = np.random.default_rng(seed)
    sortie = Path(sortie)
    n, dt = 200, 0.01
    t = np.arange(n) * dt
    s = np.clip((t - 0.3) / 1.4, 0, 1)
    s = s * s * (3 - 2 * s)                                  # depart et arrivee en douceur
    for nom, forme in FORMES.items():
        u, v = forme(s)
        q = [_quat_cap_elev(cap0_deg * D2R - u[k] * D2R, 10 * D2R + v[k] * D2R) for k in range(n)]
        gyr = np.zeros((n, 3)); acc = np.zeros((n, 3))
        for k in range(n):
            if k < n - 1:
                dq = _quat_mul(q[k] * np.array([1, -1, -1, -1]), q[k + 1])
                gyr[k] = 2 * dq[1:] / dt / D2R * np.sign(dq[0])
            else:
                gyr[k] = gyr[k - 1]
            R = matrice(q[k])
            lin = 0.4 * np.array([math.sin(7 * t[k]), math.cos(5 * t[k]), 0]) * (0 < s[k] < 1)
            acc[k] = R.T @ (np.array([0, 0, 1.0]) + lin)
        gyr += rng.normal(0, 0.8, gyr.shape)
        acc += rng.normal(0, 0.01, acc.shape)
        dos = sortie / nom
        dos.mkdir(parents=True, exist_ok=True)
        f = dos / f"demo_{nom}_001.csv"
        with open(f, "w") as fh:
            fh.write("t_us,ax,ay,az,gx,gy,gz\n")
            for k in range(n):
                fh.write(f"{int(t[k] * 1e6)},{acc[k,0]:.4f},{acc[k,1]:.4f},{acc[k,2]:.4f},"
                         f"{gyr[k,0]:.3f},{gyr[k,1]:.3f},{gyr[k,2]:.3f}\n")
        r = tracer(f)
        cu, cv = r["u"] - r["u"].mean(), r["v"] - r["v"].mean()
        vu, vv = u - u.mean(), v - v.mean()
        err = np.sqrt(np.mean((cu - vu) ** 2 + (cv - vv) ** 2))
        print(f"{f} : ecart moyen dessin / vraie forme = {err:.1f} deg")
    return sortie


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("chemin", nargs="?", help="un CSV, ou un dossier avec --grille")
    p.add_argument("--calib"); p.add_argument("--orientation")
    p.add_argument("--derive", action="store_true", help="ajoute la position par double integration")
    p.add_argument("--grille", type=int, metavar="N", help="dossier : N essais superposes par classe")
    p.add_argument("--sortie", help="PNG ; sinon fenetre")
    p.add_argument("--demo", metavar="DOSSIER", help="ecrit des CSV synthetiques coherents et les verifie")
    a = p.parse_args()
    if a.demo:
        demo(a.demo)
    elif a.chemin and a.grille:
        figure_grille(a.chemin, a.grille, a.calib, a.orientation, a.sortie)
    elif a.chemin:
        figure_un(a.chemin, chercher_json(a.chemin, "calibration.json", a.calib),
                  chercher_json(a.chemin, "orientation.json", a.orientation), a.derive, a.sortie)
    else:
        p.print_help()
