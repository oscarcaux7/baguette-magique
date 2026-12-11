"""
Entraîne le modèle retenu (CNN 1D, 3 convolutions, ~8,7 k paramètres), le quantifie en int8
et écrit l'en-tête C pour firmware/baguette_cnn/.

  1. Validation croisée groupée par essai réel (5 plis) : chaque essai réel est prédit par
     un modèle qui ne l'a jamais vu, ni lui ni aucune de ses variantes synthétiques. On en
     tire la matrice de confusion int8 et le seuil de rejet.
  2. Modèle final entraîné sur tout (réels + synthétiques), sauf --exclure.
  3. Quantification int8, export firmware/baguette_cnn/modele_cnn.h, rapport.

Usage : python modele/entrainer_cnn.py [--exclure expe/expe_024.csv] [--epoques 60]
Sorties : modele/sortie_cnn/{rapport_cnn.md, modele_cnn.npz, modele_cnn.pt}
"""
import argparse
import datetime as dt
import sys
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
sys.path.insert(0, str(ICI))
import cnn_geste as cg  # noqa: E402
import pretraitement as pp  # noqa: E402


def f32(v):
    out = []
    for x in np.ravel(v).astype(np.float32):
        t = f"{float(x):.9g}"
        if not any(c in t for c in ".eEn"):
            t += ".0"
        out.append(t + "f")
    return ", ".join(out)


def ints(v):
    return ", ".join(str(int(x)) for x in np.ravel(v))


def ecrire_header(chemin, q, classes, mu, sd, seuil, info):
    K = len(classes)
    L = [f"// Généré par modele/entrainer_cnn.py le {dt.datetime.now():%Y-%m-%d %H:%M}. Ne pas éditer à la main.",
         f"// {info}", "#pragma once", "#include <stdint.h>",
         f"#define CNN_N_CLASSES {K}", f"#define CNN_WIN {cg.WIN}",
         f"#define CNN_SEUIL_ENERGIE_DPS {pp.SEUIL_ENERGIE_DPS:.1f}",
         f"#define CNN_N_COUCHES {len(q['couches'])}",
         f"#define CNN_N_CANAUX_FIN {q['fc_W'].shape[1]}",
         f"#define CNN_TAMPON {cg.max_act(q)}  // octets par tampon ping-pong (>= plus grande activation)",
         "// Probabilité max sous laquelle on répond \"inconnu\" (réglable à chaud : SEUIL 0.8)",
         f"#define CNN_SEUIL_REJET {seuil:.3f}f",
         f"static const char *const CNN_CLASSES[{K}] = {{{', '.join(chr(34) + c + chr(34) for c in classes)}}};",
         "// z-score par axe, stats des essais RÉELS (data_oscar/normalized/normalization.json)",
         f"static const float CNN_MU[6] = {{{f32(mu)}}};",
         f"static const float CNN_SD[6] = {{{f32(sd)}}};",
         f"static const float CNN_S_IN = {f32(q['s_in'])};",
         "typedef struct { int co, k, pas, pad; const int8_t *W; const int32_t *b; const float *M; } cnn_couche_t;"]
    for i, c in enumerate(q["couches"]):
        L += [f"// couche {i} : W[{c['W'].shape[0]}][{c['W'].shape[1]}][{c['W'].shape[2]}], pas {c['pas']}",
              f"static const int8_t CNN_W{i}[{c['W'].size}] = {{{ints(c['W'])}}};",
              f"static const int32_t CNN_B{i}[{c['b'].size}] = {{{ints(c['b'])}}};",
              f"static const float CNN_M{i}[{c['M'].size}] = {{{f32(c['M'])}}};"]
    couches = ", ".join(f"{{{c['W'].shape[0]}, {c['W'].shape[2]}, {c['pas']}, {c['pad']}, CNN_W{i}, CNN_B{i}, CNN_M{i}}}"
                        for i, c in enumerate(q["couches"]))
    L += [f"static const cnn_couche_t CNN_COUCHES[{len(q['couches'])}] = {{{couches}}};",
          f"static const float CNN_GAP_M = {f32(q['gap_M'])};",
          f"static const int8_t CNN_FC_W[{q['fc_W'].size}] = {{{ints(q['fc_W'])}}};",
          f"static const int32_t CNN_FC_B[{K}] = {{{ints(q['fc_b'])}}};",
          f"static const float CNN_FC_M[{K}] = {{{f32(q['fc_M'])}}};", ""]
    Path(chemin).write_text("\n".join(L), encoding="utf-8")


def md_confusion(M, classes):
    s = ["| vrai \\ prédit | " + " | ".join(classes) + " | rappel |", "|---" * (len(classes) + 2) + "|"]
    for i, c in enumerate(classes):
        s.append(f"| **{c}** | " + " | ".join(str(x) if x else "·" for x in M[i])
                 + f" | {M[i, i] / max(M[i].sum(), 1):.0%} |")
    pre = M.diagonal() / np.maximum(M.sum(0), 1)
    s.append("| précision | " + " | ".join(f"{p:.0%}" for p in pre) + " | |")
    return "\n".join(s)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--epoques", type=int, default=60)
    ap.add_argument("--plis", type=int, default=5)
    ap.add_argument("--exclure", nargs="*", default=["expe/expe_024.csv"],
                    help="essais réels exclus de l'ENTRAÎNEMENT (avec leurs variantes) ; ils restent dans le test")
    ap.add_argument("--seuil", type=float, default=0.65,
                    help="seuil de rejet exporté (0,65 choisi par Oscar le 11 déc. ; le seuil calculé sur les plis reste dans le rapport)")
    ap.add_argument("--garder", type=float, default=0.99, help="part des bonnes réponses au dessus du seuil de rejet")
    ap.add_argument("--sortie", default=str(ICI / "sortie_cnn"))
    ap.add_argument("--header", default=str(RACINE / "firmware" / "baguette_cnn" / "modele_cnn.h"))
    a = ap.parse_args()
    import torch
    torch.set_num_threads(8)

    d = cg.charger()
    classes, K = d["classes"], len(d["classes"])
    mu, sd = cg.stats_norm()
    Xz = ((d["x"] - mu) / sd).transpose(0, 2, 1).astype(np.float32).copy()
    g_excl = set(d["groupe"][np.isin(d["fichier"], a.exclure)])
    exclu = np.isin(d["groupe"], list(g_excl))
    print(f"{len(d['y'])} fichiers ({d['reel'].sum()} réels) ; exclus de l'entraînement : {exclu.sum()} "
          f"fichiers ({', '.join(a.exclure) or 'aucun'} et variantes)")

    # 1) prédictions hors pli sur chaque essai réel
    P = np.zeros((len(d["y"]), K), np.float32)
    P_f = np.zeros_like(P)
    for f, (tr, te) in enumerate(cg.plis_groupes(d, a.plis, seed=0)):
        tr = tr & ~exclu
        m = cg.entrainer_torch("cnn1d", Xz[tr], d["y"][tr], K, a.epoques, seed=f)
        convs, fc = cg.fusionner_cnn(m)
        q = cg.quantifier(convs, fc, Xz[tr & d["reel"]])
        P[te] = cg.softmax(np.stack([cg.inferer_int8(q, x) for x in Xz[te]]))
        P_f[te] = cg.predire_torch(m, Xz[te])
        print(f"pli {f} : int8 {(P[te].argmax(1) == d['y'][te]).mean():.1%}  float {(P_f[te].argmax(1) == d['y'][te]).mean():.1%}")
    R = d["reel"]
    y, pred, pmax = d["y"][R], P[R].argmax(1), P[R].max(1)
    acc, acc_f = (pred == y).mean(), (P_f[R].argmax(1) == y).mean()
    M = np.zeros((K, K), int)
    for u, v in zip(y, pred):
        M[u, v] += 1
    ok = pmax[pred == y]
    seuil_calcule = float(np.clip(np.quantile(ok, 1 - a.garder), 0.3, 0.8))
    seuil = a.seuil
    garde = pmax >= seuil
    erreurs = [(d["fichier"][R][i], classes[pred[i]], float(pmax[i])) for i in np.where(pred != y)[0]]

    # 2) modèle final
    tr = ~exclu
    m = cg.entrainer_torch("cnn1d", Xz[tr], d["y"][tr], K, a.epoques, seed=0)
    convs, fc = cg.fusionner_cnn(m)
    q = cg.quantifier(convs, fc, Xz[tr & R])
    acc_train = (np.array([cg.inferer_int8(q, x).argmax() for x in Xz[R]]) == d["y"][R]).mean()

    out = Path(a.sortie)
    out.mkdir(parents=True, exist_ok=True)
    torch.save(m.state_dict(), out / "modele_cnn.pt")
    np.savez(out / "modele_cnn.npz", s_in=q["s_in"], gap_M=q["gap_M"], fc_W=q["fc_W"], fc_b=q["fc_b"],
             fc_M=q["fc_M"], classes=np.array(classes), seuil=seuil, mu=mu, sd=sd,
             **{f"W{i}": c["W"] for i, c in enumerate(q["couches"])},
             **{f"b{i}": c["b"] for i, c in enumerate(q["couches"])},
             **{f"M{i}": c["M"] for i, c in enumerate(q["couches"])},
             **{f"geo{i}": np.array([c["pas"], c["pad"]]) for i, c in enumerate(q["couches"])})
    info = (f"CNN 1D int8, classes {classes}. Validation croisée groupée sur {R.sum()} essais réels : "
            f"{acc:.1%} (int8).")
    Path(a.header).parent.mkdir(parents=True, exist_ok=True)
    ecrire_header(a.header, q, classes, mu, sd, seuil, info)
    taille, ram, nmac = cg.taille_int8(q), cg.ram_int8(q), cg.macs(q)

    courbe = []
    for s in [0, .4, .5, .6, .7, .8, .9]:
        g = pmax >= s
        courbe.append(f"| {s:.1f} | {g.mean():.0%} | {(pred[g] == y[g]).mean() if g.any() else float('nan'):.1%} |")
    rapport = f"""# CNN 1D int8, rapport d'entraînement ({dt.datetime.now():%Y-%m-%d %H:%M})

* Données : `data/traite/data_oscar` ({len(d['y'])} fichiers, dont {R.sum()} réels) ; exclus de l'entraînement : {', '.join(a.exclure) or 'aucun'} (et leurs variantes), mais gardés dans le test.
* Prétraitement : fenêtre 2 s recentrée sur l'énergie gyro, z-score par axe (stats des réels).
* Architecture : Conv1d 6→16 (k7, pas 2) → Conv1d 16→32 (k5, pas 2) → Conv1d 32→32 (k5, pas 2), BatchNorm fusionnée, ReLU, moyenne globale, dense 32→{K}. {cg.n_params(m)} paramètres.
* int8 : poids par canal, activations par tenseur, calibration sur les réels du train. **{taille} octets de poids**, {ram} octets de tampons d'activations, {nmac} multiplications-accumulations par inférence.

## Évaluation honnête : validation croisée groupée, {a.plis} plis, essais réels seulement

Chaque essai réel est prédit par un modèle entraîné sans lui ni ses variantes synthétiques.

| | précision |
|---|---|
| CNN int8 (ce qui tourne sur la carte) | **{acc:.1%}** ({(pred != y).sum()} erreurs sur {len(y)}) |
| même CNN en float | {acc_f:.1%} |
| modèle final sur ses propres données (optimiste, pour info) | {acc_train:.1%} |

### Matrice de confusion (int8, hors pli)

{md_confusion(M, classes)}

Erreurs : {'; '.join(f'`{f}` → {c} (p={p:.2f})' for f, c, p in erreurs) or 'aucune'}

### Seuil de rejet

Seuil exporté **{seuil:.2f}** (`--seuil`, réglable à chaud avec SEUIL ; celui qui garderait {a.garder:.0%} des bonnes réponses hors pli serait {seuil_calcule:.2f}) : {garde.mean():.0%} des essais acceptés, {(pred[garde] == y[garde]).mean():.1%} justes parmi eux.

| seuil | essais acceptés | justes parmi eux |
|---|---|---|
{chr(10).join(courbe)}
"""
    (out / "rapport_cnn.md").write_text(rapport, encoding="utf-8")
    print(rapport)
    print("Écrit :", out / "rapport_cnn.md", "|", a.header)


if __name__ == "__main__":
    main()
