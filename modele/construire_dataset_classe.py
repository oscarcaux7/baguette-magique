"""Construit le dataset de classe unifie a partir du depot Pacotiber/Dataset_mpu_movement.

Toutes les repetitions sont ramenees au meme format :
  200 echantillons a 100 Hz (2 s), colonnes ax ay az (g) gx gy gz (deg/s), axes capteur.

Usage :
  python modele/construire_dataset_classe.py --sources <dossier extrait du depot> --sortie data/classe

<dossier sources> doit contenir (extrait avec git archive, voir data/classe/README.md) :
  main/{paco,romain,aude}/classes, main/mahel, main/jolann   (branche main)
  paul/100hz/classes                                         (branche data_paul)
  maxime/<classe>/...                                        (branche data_maxime)
  valentin/valentin/...                                      (fork valentinbndt, branche ajout-valentin)
Les donnees d'Oscar sont lues en local dans data/traite/data_oscar/classes (brut, non normalise).

Seul numpy est requis.
"""
import argparse
import csv
import json
import shutil
from collections import defaultdict
from pathlib import Path

import numpy as np

AXES = ["ax", "ay", "az", "gx", "gy", "gz"]
CLASSES = ["bruit", "cercle", "eclair", "expe", "huit", "triangle"]
N = 200          # echantillons par repetition
FS = 100         # Hz
CLIP_G, CLIP_DPS = 2.0, 250.0   # plus petite plage de la classe (Paco, Romain)
RACINE = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- lecture
def lire_csv(path):
    """Renvoie un tableau (n, 6) dans l'ordre AXES, quel que soit le nom des colonnes."""
    with open(path, newline="") as f:
        r = csv.reader(f)
        tete = [c.strip().lower() for c in next(r)]
        lignes = [l for l in r if l]
    idx = []
    for a in AXES:
        cands = [i for i, c in enumerate(tete) if c == a or c.startswith(a + "_")]
        if not cands:
            raise ValueError(f"{path}: colonne {a} absente ({tete})")
        idx.append(cands[0])
    return np.array([[float(l[i]) for i in idx] for l in lignes], dtype=np.float64)


def lire_table(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- signal
def passe_bas(x, fs, fc, taps=61):
    """FIR fenetre de Hamming, phase nulle (convolution centree, bords par repetition)."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * fc / fs * n) * np.hamming(taps)
    h /= h.sum()
    p = taps // 2
    xp = np.pad(x, ((p, p), (0, 0)), mode="edge")
    return np.stack([np.convolve(xp[:, k], h, mode="valid") for k in range(x.shape[1])], 1)


def fenetre(x, longueur):
    """Ramene x a `longueur` echantillons : fenetre de plus forte rotation si trop long, bord repete si trop court."""
    n = len(x)
    if n == longueur:
        return x, "exacte"
    if n < longueur:
        return np.pad(x, ((0, longueur - n), (0, 0)), mode="edge"), f"completee ({n} -> {longueur})"
    e = np.abs(x[:, 3:]).sum(1)
    c = np.concatenate([[0], np.cumsum(e)])
    s = c[longueur:] - c[:-longueur]
    d = int(np.argmax(s))
    return x[d:d + longueur], f"fenetre max rotation ({n} ech, debut {d})"


def vers_100hz(x, fs):
    if fs == 100:
        return fenetre(x, N)
    assert fs == 300
    x, note = fenetre(x, 3 * N)
    y = passe_bas(x, 300, 40.0)[::3]
    return y, "300 Hz -> passe-bas 40 Hz + decimation 3 ; " + note


def aligner_gravite(x, n0=10):
    """Tourne la repetition pour que la gravite moyenne des n0 premiers echantillons soit sur +Z."""
    g = x[:n0, :3].mean(0)
    g = g / (np.linalg.norm(g) + 1e-12)
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(g, z)
    s, c = np.linalg.norm(v), float(g @ z)
    if s < 1e-9:
        R = np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    else:
        k = v / s
        K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        R = np.eye(3) + s * K + (1 - c) * K @ K
    return np.concatenate([x[:, :3] @ R.T, x[:, 3:] @ R.T], 1)


# ---------------------------------------------------------------- sources
def src_oscar():
    d = RACINE / "data/traite/data_oscar/classes"
    for row in lire_table(d / "correspondance.csv"):
        classe = row["fichier"].split("/")[0]
        x = lire_csv(d / row["fichier"])
        yield dict(classe=classe, x=x, fs=100, origine=row["origine"], session=row["session_id"],
                   parent=row["source"] if row["origine"] == "synthetique" else "",
                   source="local data/traite/data_oscar/classes/" + row["fichier"],
                   conversion="brut local (ni normalise ni calibre)", plage="+-8 g, +-1000 deg/s")


def src_300hz(S, personne, plage):
    d = S / "main" / personne / "classes"
    for row in lire_table(d / "correspondance.csv"):
        classe = row["fichier"].split("/")[0]
        yield dict(classe=classe, x=lire_csv(d / row["fichier"]), fs=300,
                   origine=row.get("origine", "reel"), session=row.get("session_id", ""), parent="",
                   source=f"main:{personne}/classes/{row['fichier']}", conversion="brut", plage=plage)


def src_paul(S):
    d = S / "paul/100hz/classes"
    for row in lire_table(d / "correspondance.csv"):
        classe = row["fichier"].split("/")[0]
        yield dict(classe=classe, x=lire_csv(d / row["fichier"]), fs=100, origine=row["origine"],
                   session=row["session_id"], parent=row.get("source", ""),
                   source=f"data_paul:100hz/classes/{row['fichier']}", conversion="brut",
                   plage="+-4 g, +-500 deg/s")


def src_mahel(S):
    d = S / "main/mahel"
    stats = defaultdict(dict)
    for r in lire_table(d / "normalization_stats.csv"):
        stats[r["file"]][r["axis"]] = (float(r["mean"]), float(r["std"]))
    for row in lire_table(d / "metadata.csv"):
        z = lire_csv(d / row["file"])
        st = stats[row["file"]]
        mu = np.array([st[a][0] for a in AXES]); sd = np.array([st[a][1] for a in AXES])
        sd = np.where(sd == 0, 1.0, sd)
        origine = {"real": "reel", "synthetic": "synthetique"}[row["source_type"]]
        yield dict(classe=row["class"], x=z * sd + mu, fs=100, origine=origine, session="mahel",
                   parent=row.get("parent_file", ""), source="main:mahel/" + row["file"],
                   conversion="z-score par fichier inverse avec normalization_stats.csv (deja 100 Hz)",
                   plage="?")


def src_maxime(S):
    d = S / "maxime"
    js = json.loads((d / "normalization.json").read_text())
    mu = np.array([js["mean"][a] for a in AXES]); sd = np.array([js["std"][a] for a in AXES])
    for f in sorted(d.glob("*/*.csv")):
        classe = f.parent.name
        yield dict(classe=classe, x=lire_csv(f) * sd + mu, fs=100, origine="inconnu", session="maxime",
                   parent="", source=f"data_maxime:{classe}/{f.name}",
                   conversion="z-score global inverse avec normalization.json ; deja ecrete +-2 g/+-250 deg/s "
                              "et tourne (gravite de depart sur +Z)", plage="+-8 g, +-2000 deg/s (ecrete)")


def src_valentin(S):
    d = S / "valentin/valentin"
    stats = {r["fichier"]: r for r in lire_table(d / "normalization_stats.csv")}
    unit = {"ax": "g", "ay": "g", "az": "g", "gx": "dps", "gy": "dps", "gz": "dps"}
    for row in lire_table(d / "metadata.csv"):
        st = stats[row["fichier"]]
        mu = np.array([float(st[f"moy_{a}_{unit[a]}"]) for a in AXES])
        sd = np.array([float(st[f"ect_{a}_{unit[a]}"]) for a in AXES])
        yield dict(classe=row["classe"], x=lire_csv(d / row["fichier"]) * sd + mu, fs=100,
                   origine=row["type"], session="valentin",
                   parent=row["geste_origine"] if row["type"] == "synthetique" else "",
                   source=f"valentinbndt/ajout-valentin:valentin/{row['fichier']}",
                   conversion="z-score global inverse avec normalization_stats.csv ; gyro sans biais",
                   plage="+-8 g, +-1000 deg/s")


# ---------------------------------------------------------------- main
def ecrire_csv(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(AXES)
        for l in x:
            w.writerow([f"{v:.5f}" for v in l])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True, type=Path)
    ap.add_argument("--jolann", action="store_true", help="ajoute Jolann a la variante par fichier")
    ap.add_argument("--sortie", default=RACINE / "data/classe", type=Path)
    a = ap.parse_args()
    S, out = a.sources, a.sortie
    for sous in ("brut", "normalise", "normalise_par_fichier"):
        if (out / sous).exists():
            shutil.rmtree(out / sous)
    out.mkdir(parents=True, exist_ok=True)

    sources = {
        "oscar": src_oscar(),
        "paco": src_300hz(S, "paco", "+-2 g, +-250 deg/s"),
        "romain": src_300hz(S, "romain", "+-2 g, +-250 deg/s"),
        "aude": src_300hz(S, "aude", "+-4 g, +-500 deg/s"),
        "paul": src_paul(S),
        "mahel": src_mahel(S),
        "maxime": src_maxime(S),
        "valentin": src_valentin(S),
    }
    lignes, X, compte = [], [], defaultdict(int)
    for personne, gen in sources.items():
        for r in gen:
            if r["classe"] not in CLASSES:
                raise ValueError(f"classe inconnue {r['classe']} chez {personne}")
            if not np.isfinite(r["x"]).all():
                print("non fini, ignore :", r["source"]); continue
            y, note = vers_100hz(r["x"], r["fs"])
            compte[(personne, r["classe"])] += 1
            num = compte[(personne, r["classe"])]
            fichier = f"{personne}/{r['classe']}/{personne}_{r['classe']}_{num:04d}.csv"
            lignes.append(dict(fichier=fichier, personne=personne, classe=r["classe"], origine=r["origine"],
                               session=r["session"], parent=r["parent"], freq_origine=r["fs"],
                               plage_capteur=r["plage"], n_origine=len(r["x"]),
                               conversion=r["conversion"] + " ; " + note, source=r["source"]))
            X.append(y)
    X = np.stack(X).astype(np.float32)
    lim = np.array([CLIP_G] * 3 + [CLIP_DPS] * 3, dtype=np.float32)
    Xc = np.clip(X, -lim, lim)
    sature = (np.abs(X) >= lim * 0.999).any(2).mean(1)   # part des echantillons a la limite ou au dela
    for l, s in zip(lignes, sature):
        l["part_satureee"] = f"{s:.3f}"

    reel = np.array([l["origine"] == "reel" for l in lignes])
    mu = Xc[reel].reshape(-1, 6).mean(0); sd = Xc[reel].reshape(-1, 6).std(0)
    Xn = (Xc - mu) / sd
    Xa = np.stack([aligner_gravite(x) for x in Xc]).astype(np.float32)
    mua = Xa[reel].reshape(-1, 6).mean(0); sda = Xa[reel].reshape(-1, 6).std(0)
    Xan = (Xa - mua) / sda

    for l, xb, xn in zip(lignes, X, Xn):
        ecrire_csv(out / "brut" / l["fichier"], xb)
        ecrire_csv(out / "normalise" / l["fichier"], xn)
    with open(out / "index.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0]))
        w.writeheader(); w.writerows(lignes)
    norm = dict(methode="z = (clip(x) - moyenne) / ecart_type, par axe",
                ecretage=dict(acc_g=CLIP_G, gyro_dps=CLIP_DPS),
                calcule_sur=f"{int(reel.sum())} repetitions reelles (origine == reel), toutes personnes",
                mean=dict(zip(AXES, map(float, mu))), std=dict(zip(AXES, map(float, sd))),
                aligne_gravite=dict(mean=dict(zip(AXES, map(float, mua))), std=dict(zip(AXES, map(float, sda)))),
                frequence_hz=FS, echantillons=N)
    (out / "normalisation.json").write_text(json.dumps(norm, indent=2, ensure_ascii=False))
    np.savez_compressed(out / "dataset_classe.npz", X_brut=X, X_norm=Xn.astype(np.float32),
                        X_aligne_norm=Xan.astype(np.float32),
                        classe=np.array([l["classe"] for l in lignes]),
                        personne=np.array([l["personne"] for l in lignes]),
                        origine=np.array([l["origine"] for l in lignes]),
                        fichier=np.array([l["fichier"] for l in lignes]), classes=np.array(CLASSES))
    ecrire_resume(out, lignes, X)
    par_fichier(S, out, lignes, Xc, a.jolann)
    print(len(lignes), "repetitions ecrites dans", out)


def par_fichier(S, out, lignes, Xc, jolann=False):
    """Variante ou chaque fichier est normalise seul (z-score par axe dans le fichier).
    C'est le seul format commun possible avec Jolann, dont le brut n'est pas publie.
    Perd la gravite et l'amplitude relative des gestes."""
    def z(x):
        sd = x.std(0)
        return (x - x.mean(0)) / np.where(sd < 1e-6, 1.0, sd)
    lig = [dict(l) for l in lignes]
    Xf = [z(x) for x in Xc]
    d = S / "main/jolann"
    compte = defaultdict(int)
    for f in (sorted(d.glob("jolann_*.csv")) if jolann else []):
        classe = f.name.split("_")[1]
        if classe not in CLASSES:
            raise ValueError(f"classe inconnue {classe} chez jolann")
        x = lire_csv(f)
        y, note = fenetre(x, N)
        compte[classe] += 1
        fichier = f"jolann/{classe}/jolann_{classe}_{compte[classe]:04d}.csv"
        lig.append(dict(fichier=fichier, personne="jolann", classe=classe, origine="inconnu", session="jolann",
                        parent="", freq_origine="?", plage_capteur="?", n_origine=len(x),
                        conversion="deja normalise par fichier par Jolann (stats non publiees) ; " + note,
                        source="main:jolann/" + f.name, part_satureee=""))
        Xf.append(y)
    Xf = np.stack(Xf).astype(np.float32)
    for l, x in zip(lig, Xf):
        ecrire_csv(out / "normalise_par_fichier" / l["fichier"], x)
    with open(out / "index_par_fichier.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(lig[0]))
        w.writeheader(); w.writerows(lig)
    np.savez_compressed(out / "dataset_classe_par_fichier.npz", X=Xf,
                        classe=np.array([l["classe"] for l in lig]),
                        personne=np.array([l["personne"] for l in lig]),
                        origine=np.array([l["origine"] for l in lig]),
                        fichier=np.array([l["fichier"] for l in lig]), classes=np.array(CLASSES))
    print(len(lig), "repetitions dans la variante normalisee par fichier", "(Jolann compris)" if jolann else "(sans Jolann)")


def ecrire_resume(out, lignes, X):
    P = np.array([l["personne"] for l in lignes]); C = np.array([l["classe"] for l in lignes])
    O = np.array([l["origine"] for l in lignes])
    lim = np.array([CLIP_G] * 3 + [CLIP_DPS] * 3)
    t = ["# Résumé du dataset de classe", "",
         f"{len(lignes)} répétitions, 100 Hz, 200 échantillons, ax..az en g, gx..gz en °/s.", "",
         "## Par personne et par classe (réel / synthétique / origine inconnue)", "",
         "| Personne | " + " | ".join(CLASSES) + " | Total | Réel | Synth. | Inconnu |",
         "|---|" + "---:|" * (len(CLASSES) + 4)]
    pers = list(dict.fromkeys(P))
    for p in pers + ["TOTAL"]:
        m = np.ones(len(P), bool) if p == "TOTAL" else P == p
        cel = []
        for c in CLASSES:
            mc = m & (C == c)
            r = int((mc & (O == "reel")).sum())
            cel.append(f"{int(mc.sum())} ({r})" if mc.sum() else "·")
        t.append(f"| {p} | " + " | ".join(cel) + f" | {int(m.sum())} | {int((m & (O == 'reel')).sum())} | "
                 f"{int((m & (O == 'synthetique')).sum())} | {int((m & (O == 'inconnu')).sum())} |")
    t += ["", "Entre parenthèses : nombre de répétitions réelles.", "",
          "## Capteur et signal par personne", "",
          "| Personne | Fréq. d'origine | Plage capteur | |g| au départ (médiane) | Gravité de départ moyenne (x, y, z) "
          "| Biais gyro au départ (°/s) | Pic gyro médian (°/s) | Échantillons hors ±2 g / ±250 °/s |",
          "|---|---|---|---:|---|---|---:|---:|"]
    for p in pers:
        m = P == p; x = X[m]; l0 = next(l for l in lignes if l["personne"] == p)
        g0 = x[:, :10, :3].mean(1); n = np.linalg.norm(g0, axis=1)
        gd = (g0 / n[:, None]).mean(0); gb = x[:, :10, 3:].mean(1).mean(0)
        pk = np.median(np.abs(x[:, :, 3:]).max((1, 2)))
        hors = (np.abs(x) > lim).any(2).mean()
        t.append(f"| {p} | {l0['freq_origine']} Hz | {l0['plage_capteur']} | {np.median(n):.2f} g | "
                 f"({gd[0]:+.2f}, {gd[1]:+.2f}, {gd[2]:+.2f}) | ({gb[0]:+.1f}, {gb[1]:+.1f}, {gb[2]:+.1f}) | "
                 f"{pk:.0f} | {100 * hors:.1f} % |")
    t += ["", "Une gravité de départ moyenne de norme proche de 1 veut dire que la personne tient toujours le capteur "
          "pareil ; une norme faible (Paco) veut dire que l'orientation change d'une séance à l'autre.", ""]
    (out / "RESUME.md").write_text("\n".join(t) + "\n")


if __name__ == "__main__":
    main()
