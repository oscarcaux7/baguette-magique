"""
Baguette magique : entraîne un petit classifieur de gestes et l'exporte pour l'ESP32.

Modèle : 52 caractéristiques par fenêtre de 2 s (moyenne, écart type, min, max et moyenne
par quart de fenêtre sur chaque axe, plus normes) -> MLP 52 -> 32 (ReLU) -> classes (softmax).
Uniquement numpy : pas de TensorFlow (pas encore disponible pour Python 3.14), et le modèle
tient en ~8 Ko de float sur l'ESP32 sans TFLite Micro.

Découpage (une seule personne, 4 sessions) :
  test       = dernière session (S4 par défaut), jamais vue avant l'évaluation finale
  validation = l'avant dernière session, sert à choisir le nombre d'époques et le seuil de rejet
  modèle final réentraîné sur toutes les sessions sauf le test

Usage :
  python modele/entrainer.py                          # lit data/brut
  python modele/entrainer.py --synthetique            # fausses données, pour tester la chaîne
  python modele/entrainer.py --calibre                # applique calibration.json de chaque session
Sorties : modele/sortie/rapport.md, modele/sortie/modele.npz,
          firmware/baguette_inference/modele_baguette.h
"""
import argparse
import datetime as dt
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
sys.path.insert(0, str(ICI))
import pretraitement as pp  # noqa: E402


# ------------------------------------------------------------------ MLP numpy

class MLP:
    def __init__(self, n_in, n_cache, n_out, seed=0):
        r = np.random.default_rng(seed)
        self.W1 = r.normal(0, np.sqrt(2 / n_in), (n_in, n_cache))
        self.b1 = np.zeros(n_cache)
        self.W2 = r.normal(0, np.sqrt(1 / n_cache), (n_cache, n_out))
        self.b2 = np.zeros(n_out)

    def params(self):
        return [self.W1, self.b1, self.W2, self.b2]

    def proba(self, X):
        h = np.maximum(X @ self.W1 + self.b1, 0)
        z = h @ self.W2 + self.b2
        z -= z.max(1, keepdims=True)
        p = np.exp(z)
        return p / p.sum(1, keepdims=True)

    def entrainer(self, X, y, epoques, lr=3e-3, l2=1e-3, lot=64, seed=0, Xv=None, yv=None):
        r = np.random.default_rng(seed)
        m = [np.zeros_like(p) for p in self.params()]
        v = [np.zeros_like(p) for p in self.params()]
        b1, b2, pas = .9, .999, 0
        Y = np.eye(self.W2.shape[1])[y]
        hist = []
        for ep in range(epoques):
            for i in np.array_split(r.permutation(len(X)), max(1, len(X) // lot)):
                xb, yb = X[i], Y[i]
                # bruit léger en entrée : régularise et simule la variabilité d'un jour à l'autre
                xb = xb + r.normal(0, .05, xb.shape)
                hp = xb @ self.W1 + self.b1
                h = np.maximum(hp, 0)
                z = h @ self.W2 + self.b2
                z -= z.max(1, keepdims=True)
                p = np.exp(z); p /= p.sum(1, keepdims=True)
                dz = (p - yb) / len(xb)
                dh = (dz @ self.W2.T) * (hp > 0)
                grads = [xb.T @ dh + l2 * self.W1, dh.sum(0), h.T @ dz + l2 * self.W2, dz.sum(0)]
                pas += 1
                for k, (prm, g) in enumerate(zip(self.params(), grads)):
                    m[k] = b1 * m[k] + (1 - b1) * g
                    v[k] = b2 * v[k] + (1 - b2) * g * g
                    prm -= lr * (m[k] / (1 - b1 ** pas)) / (np.sqrt(v[k] / (1 - b2 ** pas)) + 1e-8)
            if Xv is not None:
                hist.append((self.proba(Xv).argmax(1) == yv).mean())
        return hist


# ------------------------------------------------------------------ outils

def matrice_confusion(y, p, classes):
    k = len(classes)
    cm = np.zeros((k, k), int)
    for a, b in zip(y, p):
        cm[a, b] += 1
    larg = max(7, max(len(c) for c in classes) + 1)
    s = ["| vrai \\ prédit | " + " | ".join(classes) + " |", "|---" * (k + 1) + "|"]
    for i, c in enumerate(classes):
        s.append(f"| {c} | " + " | ".join(str(x) for x in cm[i]) + " |")
    return cm, "\n".join(s)


def choisir_seuil(p, y, garder=0.95):
    """Plus grand seuil qui garde encore `garder` des prédictions correctes de validation."""
    ok = p.max(1)[p.argmax(1) == y]
    if len(ok) == 0:
        return 0.5
    return float(np.clip(np.quantile(ok, 1 - garder), 0.4, 0.95))


def fmt(v):
    def un(x):
        t = f"{float(x):.7g}"
        if not any(c in t for c in ".eEn"):   # 1 -> 1.0f (un « 1f » ne compile pas en C)
            t += ".0"
        return t + "f"
    return ", ".join(un(x) for x in np.ravel(v))


def ecrire_header(chemin, classes, mu, inv_sigma, mlp, seuil, cal, info, synthetique=False, rep=None):
    K, H, F = len(classes), mlp.W1.shape[1], mlp.W1.shape[0]
    noms = ", ".join(f'"{c}"' for c in classes)
    calib = (f"#define MODELE_CALIBRE 1\n"
             f"static const float CAL_ACCEL_OFFSET_G[3] = {{{fmt(cal['accel_offset_g'])}}};\n"
             f"static const float CAL_ACCEL_ECHELLE[3] = {{{fmt(cal['accel_echelle'])}}};\n"
             f"static const float CAL_GYRO_BIAIS_DPS[3] = {{{fmt(cal['gyro_biais_dps'])}}};\n"
             if cal else "#define MODELE_CALIBRE 0  // entraîné sur les valeurs brutes : ne rien corriger\n")
    calib += (f"#define MODELE_REPERE 1  // v_baguette = REP_R . v_capteur, après calibration\n"
              f"static const float REP_R[9] = {{{fmt(rep['matrice'])}}};\n"
              if rep else "#define MODELE_REPERE 0\n")
    txt = f"""// Généré par modele/entrainer.py le {dt.datetime.now():%Y-%m-%d %H:%M}. Ne pas éditer à la main.
// {info}
#pragma once
#define MODELE_SYNTHETIQUE {int(synthetique)}
#define MODELE_N_CLASSES {K}
#define MODELE_N_FEATURES {F}
#define MODELE_N_CACHE {H}
#define MODELE_WIN {pp.WIN}
#define MODELE_N_SEG {pp.N_SEG}
#define MODELE_SEUIL_ENERGIE_DPS {pp.SEUIL_ENERGIE_DPS:.1f}f
// Probabilité max sous laquelle on répond "inconnu" (réglable à chaud : commande SEUIL 0.8)
#define MODELE_SEUIL_REJET {seuil:.3f}f
static const char *const MODELE_CLASSES[{K}] = {{{noms}}};
{calib}static const float FEAT_MU[{F}] = {{{fmt(mu)}}};
static const float FEAT_INV_SIGMA[{F}] = {{{fmt(inv_sigma)}}};
// W1[f][h] : entrée f vers neurone caché h ; W2[h][k]
static const float W1[{F * H}] = {{{fmt(mlp.W1)}}};
static const float B1[{H}] = {{{fmt(mlp.b1)}}};
static const float W2[{H * K}] = {{{fmt(mlp.W2)}}};
static const float B2[{K}] = {{{fmt(mlp.b2)}}};
"""
    Path(chemin).write_text(txt, encoding="utf-8")


# ------------------------------------------------------------------ programme

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--donnees", default=str(RACINE / "data" / "brut"))
    ap.add_argument("--synthetique", action="store_true", help="génère et utilise de fausses sessions")
    ap.add_argument("--calibre", action="store_true", help="applique calibration.json de chaque dossier")
    ap.add_argument("--repere", action="store_true", help="calibration puis orientation.json : axes de la baguette (implique --calibre)")
    ap.add_argument("--classes", nargs="*", help="sous ensemble de classes (défaut : toutes celles trouvées)")
    ap.add_argument("--test-session", help="session de test (défaut : la dernière)")
    ap.add_argument("--cache", type=int, default=32)
    ap.add_argument("--epoques-max", type=int, default=150)
    ap.add_argument("--garder", type=float, default=0.95, help="part des bonnes réponses de validation au dessus du seuil de rejet")
    ap.add_argument("--sortie", default=str(ICI / "sortie"))
    ap.add_argument("--header", default=str(RACINE / "firmware" / "baguette_inference" / "modele_baguette.h"))
    a = ap.parse_args()

    if a.synthetique:
        import donnees_synthetiques
        a.donnees = str(donnees_synthetiques.generer(Path(tempfile.mkdtemp()) / "synth"))
        print("Données SYNTHÉTIQUES :", a.donnees)
    a.calibre = a.calibre or a.repere
    essais, ecartes = pp.charger_sessions(a.donnees, calibrer=a.calibre, classes=a.classes, repere=a.repere)
    if not essais:
        sys.exit(f"Aucun essai trouvé dans {a.donnees}. Collecte d'abord, ou essaie --synthetique.")
    classes = sorted({e["classe"] for e in essais})
    sessions = sorted({e["session"] for e in essais})
    print(f"{len(essais)} essais ok ({ecartes} écartés), classes {classes}, sessions {sessions}")
    tab = Counter((e["classe"], e["session"]) for e in essais)
    for c in classes:
        print(f"  {c:8s}", "  ".join(f"{s}:{tab[(c, s)]:3d}" for s in sessions))

    X = np.stack([pp.features(pp.fenetre(e["t"], e["x"])) for e in essais])
    y = np.array([classes.index(e["classe"]) for e in essais])
    ses = np.array([e["session"] for e in essais])
    num = np.array([e["essai"] for e in essais])

    avert = []
    if len(sessions) >= 3:
        s_test = a.test_session or sessions[-1]
        s_val = [s for s in sessions if s != s_test][-1]
        te, va = ses == s_test, ses == s_val
        tr = ~te & ~va
        decoupe = f"test = {s_test}, validation = {s_val}, train = les autres"
    else:
        # Pas assez de sessions : découpage chronologique par classe (derniers 20 % en test,
        # 20 % d'avant en validation). Optimiste : les essais voisins se ressemblent.
        rang = np.zeros(len(y))
        for k in range(len(classes)):
            i = np.where(y == k)[0]
            rang[i[np.argsort(num[i])]] = np.linspace(0, 1, len(i), endpoint=False)
        te, va = rang >= .8, (rang >= .6) & (rang < .8)
        tr = ~te & ~va
        decoupe = "chronologique par classe (60/20/20), faute de 3 sessions"
        avert.append("Moins de 3 sessions : le score de test est optimiste (essais du même jour en train et en test).")
    print("Découpage :", decoupe, f"| train {tr.sum()} val {va.sum()} test {te.sum()}")
    for nom, m in [("train", tr), ("validation", va), ("test", te)]:
        manq = [c for k, c in enumerate(classes) if not (y[m] == k).any()]
        if manq:
            avert.append(f"Classes absentes du {nom} : {manq}")

    def normaliser(masque):
        mu = X[masque].mean(0)
        sig = X[masque].std(0) + 1e-6
        return mu, 1 / sig

    # 1) choix du nombre d'époques et du seuil sur la validation
    mu, inv = normaliser(tr)
    Z = (X - mu) * inv
    mlp = MLP(X.shape[1], a.cache, len(classes))
    hist = mlp.entrainer(Z[tr], y[tr], a.epoques_max, Xv=Z[va], yv=y[va])
    lisse = np.convolve(hist, np.ones(5) / 5, mode="same")
    n_ep = int(np.argmax(lisse)) + 1
    n_ep = max(n_ep, 20)
    mlp = MLP(X.shape[1], a.cache, len(classes))
    mlp.entrainer(Z[tr], y[tr], n_ep)
    pv = mlp.proba(Z[va])
    seuil = choisir_seuil(pv, y[va], a.garder)
    acc_val = (pv.argmax(1) == y[va]).mean()
    print(f"Validation : {acc_val:.1%} à {n_ep} époques, seuil de rejet {seuil:.2f}")

    # 2) modèle final sur train + validation
    fin = tr | va
    mu, inv = normaliser(fin)
    Z = (X - mu) * inv
    mlp = MLP(X.shape[1], a.cache, len(classes))
    mlp.entrainer(Z[fin], y[fin], n_ep)

    # 3) évaluation finale sur le test, jamais vu
    pt = mlp.proba(Z[te])
    pred = pt.argmax(1)
    acc = (pred == y[te]).mean()
    acc_train = (mlp.proba(Z[fin]).argmax(1) == y[fin]).mean()
    garde = pt.max(1) >= seuil
    acc_garde = (pred[garde] == y[te][garde]).mean() if garde.any() else float("nan")
    cm, cm_md = matrice_confusion(y[te], pred, classes)

    # baseline : plus proche centroïde dans l'espace des caractéristiques
    cent = np.stack([Z[fin & (y == k)].mean(0) for k in range(len(classes))])
    base = np.argmin(((Z[te][:, None] - cent[None]) ** 2).sum(2), 1)
    acc_base = (base == y[te]).mean()

    print(f"Test : {acc:.1%} (train {acc_train:.1%}, baseline centroïde {acc_base:.1%})")
    print(f"Avec rejet à {seuil:.2f} : {garde.mean():.0%} des essais acceptés, {acc_garde:.1%} justes parmi eux")
    print(cm_md)

    out = Path(a.sortie); out.mkdir(parents=True, exist_ok=True)
    cal = rep = None
    dossiers = sorted({str(Path(e["fichier"]).parent) for e in essais})
    if a.repere:
        reps = {json.dumps(pp.charger_orientation(d)) for d in dossiers}
        rep = pp.charger_orientation(dossiers[-1])
        if rep is None:
            avert.append("--repere demandé mais pas d'orientation.json : header sans repère, le modèle embarqué sera FAUX.")
        elif len(reps) > 1:
            avert.append("Orientations différentes selon les dossiers : le header garde celle du dernier.")
    if a.calibre:
        cals = dossiers
        cal = pp.charger_calibration(sorted(cals)[-1])
        if cal is None:
            avert.append("--calibre demandé mais pas de calibration.json dans la dernière session : header en brut.")
        elif len(cals) > 1:
            avert.append("Le header embarque la calibration du DERNIER dossier : refais-la si tu changes de capteur.")
    np.savez(out / "modele.npz", W1=mlp.W1, b1=mlp.b1, W2=mlp.W2, b2=mlp.b2, mu=mu, inv_sigma=inv,
             classes=np.array(classes), seuil=seuil)
    info = (f"{'SYNTHÉTIQUE, NE PAS FLASHER POUR DE VRAI. ' if a.synthetique else ''}"
            f"Classes {classes}. Test {acc:.1%} sur {te.sum()} essais ({decoupe}).")
    Path(a.header).parent.mkdir(parents=True, exist_ok=True)
    ecrire_header(a.header, classes, mu, inv, mlp, seuil, cal, info, a.synthetique, rep)

    # par classe
    lignes_cl = []
    for k, c in enumerate(classes):
        m = y[te] == k
        rappel = (pred[m] == k).mean() if m.any() else float("nan")
        prec = (y[te][pred == k] == k).mean() if (pred == k).any() else float("nan")
        lignes_cl.append(f"| {c} | {m.sum()} | {rappel:.0%} | {prec:.0%} |")
    courbe = []
    for s in [0, .5, .6, .7, .8, .9, .95]:
        g = pt.max(1) >= s
        courbe.append(f"| {s:.2f} | {g.mean():.0%} | {(pred[g] == y[te][g]).mean() if g.any() else float('nan'):.1%} |")
    rapport = f"""# Rapport d'entraînement, {dt.datetime.now():%Y-%m-%d %H:%M}

{'**DONNÉES SYNTHÉTIQUES : ces chiffres ne valent rien, ils prouvent juste que la chaîne tourne.**' if a.synthetique else ''}

* Données : `{a.donnees}` ({len(essais)} essais ok, {ecartes} écartés), calibration {'appliquée' if a.calibre else 'non appliquée (valeurs brutes)'}, repère {'baguette' if a.repere else 'capteur'}
* Classes : {', '.join(classes)}
* Découpage : {decoupe} (train {tr.sum()}, validation {va.sum()}, test {te.sum()})
* Modèle : MLP {X.shape[1]} → {a.cache} → {len(classes)}, {n_ep} époques, {sum(p.size for p in mlp.params())} paramètres

## Résultats sur le test

| | précision |
|---|---|
| MLP | **{acc:.1%}** |
| MLP sur ses propres données d'entraînement | {acc_train:.1%} |
| Baseline plus proche centroïde | {acc_base:.1%} |
| MLP avec rejet (seuil {seuil:.2f}) | {acc_garde:.1%} sur les {garde.mean():.0%} d'essais acceptés |

Un grand écart entre entraînement et test veut dire que le modèle apprend « le jour » (biais du gyro, forme du moment) plutôt que le geste. Si la baseline fait presque aussi bien que le MLP, le MLP n'apporte rien : garde le plus simple.

### Matrice de confusion

{cm_md}

| classe | essais test | rappel | précision |
|---|---|---|---|
{chr(10).join(lignes_cl)}

### Seuil de rejet (sur le test)

| seuil | essais acceptés | justes parmi eux |
|---|---|---|
{chr(10).join(courbe)}

Le seuil retenu ({seuil:.2f}) a été choisi sur la validation, pas ici : ce tableau sert à vérifier qu'il tient.

## Avertissements

{chr(10).join('* ' + w for w in avert) or '* aucun'}
* Sans classe `repos` ni `autre`, le modèle n'a jamais vu de « non geste » : le seul garde fou embarqué est le déclenchement sur l'énergie gyro et ce seuil. À tester en bougeant la baguette n'importe comment.
"""
    (out / "rapport.md").write_text(rapport, encoding="utf-8")
    print("Écrit :", out / "rapport.md", "|", a.header)
    for w in avert:
        print("ATTENTION :", w)


if __name__ == "__main__":
    main()
