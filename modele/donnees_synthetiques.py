"""
Génère de FAUSSES captures au format de la collecte (oscar_cercle_001.csv, un CSV par mouvement), pour tester la chaîne d'entraînement et l'export avant d'avoir de vraies données.

Les formes des gestes sont inventées (mêmes formes que le notebook). Un score obtenu sur
ces données ne dit RIEN sur la difficulté réelle des gestes.

    python modele/donnees_synthetiques.py --sortie /tmp/synth --par-classe 200
"""
import argparse
from pathlib import Path

import numpy as np

CLASSES = ["cercle", "eclair", "triangle", "huit", "expe"]   # fente remplacée par triangle (9 déc.)


def _geste(cls, t, amp):
    u = t / t[-1]
    env = np.sin(np.pi * np.clip((u - .1) / .8, 0, 1)) ** 2
    a = np.zeros((len(t), 3)); g = np.zeros((len(t), 3))
    if cls == "cercle":
        ph = 2 * np.pi * u
        a[:, 0] = .8 * np.cos(ph); a[:, 1] = .8 * np.sin(ph); g[:, 2] = 160 * env; g[:, 0] = 60 * np.sin(ph)
    elif cls == "eclair":
        z = np.sign(np.sin(2 * np.pi * 1.5 * u))
        a[:, 0] = 1.2 * z; a[:, 1] = -.6 * np.abs(z); g[:, 2] = 190 * z * env
    elif cls == "triangle":             # pointe en haut, départ au sommet, antihoraire : 3 traits droits
        k = np.minimum((3 * u).astype(int), 2)
        th = np.radians(np.array([-60.0, 180.0, 60.0]))[k]
        v = 170 * np.sin(np.pi * ((3 * u) % 1))
        g[:, 2] = v * np.cos(th); g[:, 1] = v * np.sin(th)
        coin = sum(np.exp(-((u - c) / .03) ** 2) for c in (1 / 3, 2 / 3))
        a[:, 0] = 1.5 * coin * np.cos(th); a[:, 1] = 1.5 * coin * np.sin(th)
    elif cls == "huit":
        ph = 2 * np.pi * u
        a[:, 0] = .7 * np.sin(ph); a[:, 1] = .5 * np.sin(2 * ph); g[:, 2] = 180 * np.sin(ph); g[:, 1] = 70 * np.cos(2 * ph)
    elif cls == "expe":
        rot = np.clip(u / .6, 0, 1); ph = 2 * np.pi * rot * .75
        a[:, 0] = .4 * np.cos(ph) * (u < .6); a[:, 1] = .4 * np.sin(ph) * (u < .6)
        g[:, 2] = 110 * np.sin(np.pi * rot) * (u < .6)
        k = np.exp(-((u - .8) / .06) ** 2)
        a[:, 1] += 2.8 * k - 1.5 * np.exp(-((u - .9) / .05) ** 2); g[:, 0] += 100 * np.gradient(k) * 20
    elif cls == "repos":
        pass
    a *= env[:, None] * amp; g *= amp
    return a, g


def capture(cls, amp, vitesse, biais, rng, n=200):
    dt = rng.normal(10, .3, n).clip(8, 12)
    t = np.cumsum(dt) / 1000; t -= t[0]
    d = min(rng.uniform(.8, 1.6) / vitesse, 1.9)
    t0 = rng.uniform(.05, max(.06, t[-1] - d - .05))
    m = (t >= t0) & (t <= t0 + d)
    a, g = np.zeros((n, 3)), np.zeros((n, 3))
    if m.sum() > 5:
        a[m], g[m] = _geste(cls, t[m] - t0, amp * rng.uniform(.85, 1.15))
    a[:, 2] += 1.12                     # comme le capteur d'Oscar : norme brute 1,12 g au repos
    a += rng.normal(0, .02, a.shape); g += rng.normal(0, 1.5, g.shape) + biais
    a = a.clip(-8, 8); g = g.clip(-1000, 1000)
    return (t * 1e6).round().astype(int), a, g


def generer(sortie, par_classe=200, n_sessions=4, classes=CLASSES, seed=0):
    """Format choisi par Oscar (9 déc.) : un CSV par mouvement, oscar_cercle_001.csv, dans un dossier
    par classe. Numéros dans l'ordre d'enregistrement ; 4 « jours » simulés de par_classe/4 essais."""
    rng = np.random.default_rng(seed)
    sortie = Path(sortie)
    per = par_classe // n_sessions
    for s in range(n_sessions):
        biais = rng.normal(0, 3, 3)
        amp, vit = rng.uniform(.85, 1.2), rng.uniform(.9, 1.15)
        for cls in classes:
            dos = sortie / cls
            dos.mkdir(parents=True, exist_ok=True)
            for num in range(s * per + 1, (s + 1) * per + 1):
                t, a, g = capture(cls, amp, vit, biais, rng)
                with open(dos / f"oscar_{cls}_{num:03d}.csv", "w") as fh:
                    fh.write("t_us,ax,ay,az,gx,gy,gz\n")
                    for i in range(len(t)):
                        fh.write(f"{t[i]},{a[i,0]:.4f},{a[i,1]:.4f},{a[i,2]:.4f},{g[i,0]:.4f},{g[i,1]:.4f},{g[i,2]:.4f}\n")
    return sortie


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sortie", required=True)
    p.add_argument("--par-classe", type=int, default=200)
    p.add_argument("--avec-repos", action="store_true")
    a = p.parse_args()
    cl = CLASSES + (["repos"] if a.avec_repos else [])
    print("Écrit dans", generer(a.sortie, a.par_classe, classes=cl))
