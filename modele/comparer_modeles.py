"""
Compare les candidats sur des essais RÉELS uniquement, sans fuite des synthétiques.

Règles (sinon les scores sont gonflés) :
  * on ne teste QUE sur des essais réels ;
  * un essai réel en test emmène avec lui toutes ses variantes synthétiques : aucune n'est
    dans l'entraînement de ce pli (découpage groupé par essai source) ;
  * hyperparamètres fixés d'avance, identiques pour tous les plis.

Quatre épreuves :
  A. validation croisée groupée stratifiée (5 plis x répétitions) ;
  B. inter-jours : cercle, éclair, triangle ont été faits le 9 ET le 11 déc. : on entraîne
     sans les réels d'un jour (ni leurs variantes) et on teste sur ce jour ;
  C. robustesse : les modèles de A testés sur leurs essais de test perturbés (rotation de
     la prise 25°, geste 30 % plus lent ou plus rapide, décalage de 0,4 s, bruit x3) ;
  D. le piège : découpage aléatoire des 1200 fichiers sans groupes, pour montrer l'inflation.

Usage : python modele/comparer_modeles.py [--repetitions 2] [--rapide]
Sortie : modele/sortie_cnn/comparaison.json et comparaison.md
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
import cnn_geste as cg  # noqa: E402
import pretraitement as pp  # noqa: E402
from entrainer import MLP  # noqa: E402

CANDS = ["feat_mlp", "cnn1d", "cnn1d_int8", "dstcn", "gru", "cnn1d_reels_seuls"]
PERTURB = {
    "rotation 25°": dict(rot_deg=25),
    "lent x0,7": dict(vitesse=0.7),
    "rapide x1,3": dict(vitesse=1.3),
    "décalé 0,4 s": dict(decal=40),
    "bruit x3": dict(bruit=3.0),
}


def cm(y, p, k):
    m = np.zeros((k, k), int)
    for a, b in zip(y, p):
        m[a, b] += 1
    return m


class Banc:
    def __init__(self, d, epoques):
        self.d, self.ep = d, epoques
        self.K = len(d["classes"])
        self.mu, self.sd = cg.stats_norm()
        self.Xz = self.norm(d["x"])
        self.F = np.stack([pp.features(w) for w in d["x"]])
        self.taille = {}

    def norm(self, x):
        return ((x - self.mu) / self.sd).transpose(0, 2, 1).astype(np.float32).copy()

    def entrainer(self, tr, seed, cands=CANDS):
        d, K = self.d, self.K
        mods = {}
        if "feat_mlp" in cands:
            m_f, s_f = self.F[tr].mean(0), self.F[tr].std(0) + 1e-6
            mlp = MLP(self.F.shape[1], 32, K, seed=seed)
            mlp.entrainer((self.F[tr] - m_f) / s_f, d["y"][tr], 80, seed=seed)
            mods["feat_mlp"] = lambda x, mlp=mlp, m_f=m_f, s_f=s_f: mlp.proba(
                (np.stack([pp.features(w) for w in x]) - m_f) / s_f).argmax(1)
            self.taille["feat_mlp"] = f"{sum(p.size for p in mlp.params())} param."
        for nom in ["cnn1d", "dstcn", "gru"]:
            if nom not in cands:
                continue
            m = cg.entrainer_torch(nom, self.Xz[tr], d["y"][tr], K, self.ep, seed=seed)
            mods[nom] = lambda x, m=m: cg.predire_torch(m, self.norm(x)).argmax(1)
            self.taille[nom] = f"{cg.n_params(m)} param."
            if nom == "cnn1d" and "cnn1d_int8" in cands:
                convs, fc = cg.fusionner_cnn(m)
                q = cg.quantifier(convs, fc, self.Xz[tr & d["reel"]])
                mods["cnn1d_int8"] = lambda x, q=q: np.array([cg.inferer_int8(q, z).argmax() for z in self.norm(x)])
                self.taille["cnn1d_int8"] = f"{cg.taille_int8(q)} o"
        if "cnn1d_reels_seuls" in cands:
            trr = tr & d["reel"]
            m = cg.entrainer_torch("cnn1d", self.Xz[trr], d["y"][trr], K, self.ep * 4, seed=seed)
            mods["cnn1d_reels_seuls"] = lambda x, m=m: cg.predire_torch(m, self.norm(x)).argmax(1)
        return mods


def resumer(res, K):
    out = {}
    for c, r in res.items():
        if not r["y"]:
            continue
        y, p = np.array(r["y"]), np.array(r["p"])
        M = cm(y, p, K)
        rap = M.diagonal() / np.maximum(M.sum(1), 1)
        pre = M.diagonal() / np.maximum(M.sum(0), 1)
        ok = M.sum(1) > 0
        f1 = np.mean((2 * rap * pre / np.maximum(rap + pre, 1e-9))[ok])
        acc = np.array(r["acc"])
        out[c] = dict(acc=float((y == p).mean()), acc_plis_std=float(acc.std()), f1=float(f1),
                      n=int(len(y)), erreurs=int((y != p).sum()), confusion=M.tolist())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plis", type=int, default=5)
    ap.add_argument("--repetitions", type=int, default=2)
    ap.add_argument("--epoques", type=int, default=60)
    ap.add_argument("--rapide", action="store_true", help="1 répétition, 20 époques (test de la chaîne)")
    ap.add_argument("--sortie", default=str(ICI / "sortie_cnn"))
    a = ap.parse_args()
    if a.rapide:
        a.repetitions, a.epoques = 1, 20
    import torch
    torch.set_num_threads(8)

    d = cg.charger()
    b = Banc(d, a.epoques)
    K = len(d["classes"])
    print(f"{len(d['y'])} fichiers, {d['reel'].sum()} réels, classes {d['classes']}")
    vide = lambda: {c: dict(y=[], p=[], acc=[]) for c in CANDS}  # noqa: E731
    resA, resB = vide(), vide()
    resC = {k: vide() for k in PERTURB}
    t0 = time.time()

    def noter(res, nom, yt, pred):
        res[nom]["y"] += yt.tolist()
        res[nom]["p"] += pred.tolist()
        res[nom]["acc"].append(float((pred == yt).mean()))

    # A et C
    for rep in range(a.repetitions):
        for f, (tr, te) in enumerate(cg.plis_groupes(d, a.plis, seed=rep)):
            mods = b.entrainer(tr, seed=rep)
            yt = d["y"][te]
            r = np.random.default_rng(100 * rep + f)
            xp = {k: np.stack([cg.perturber(x, r, **v) for x in d["x"][te]]) for k, v in PERTURB.items()}
            for nom, fn in mods.items():
                noter(resA, nom, yt, fn(d["x"][te]))
                for k in PERTURB:
                    noter(resC[k], nom, yt, fn(xp[k]))
            print(f"A rep {rep} pli {f} : " + "  ".join(f"{c} {resA[c]['acc'][-1]:.0%}" for c in mods)
                  + f"  ({time.time() - t0:.0f} s)")

    # B inter-jours
    plis_j, cl_multi = cg.plis_jour(d)
    for rep in range(a.repetitions):
        for tr, te, j in plis_j:
            mods = b.entrainer(tr, seed=rep)
            for nom, fn in mods.items():
                noter(resB, nom, d["y"][te], fn(d["x"][te]))
            print(f"B rep {rep} test {j} : " + "  ".join(f"{c} {resB[c]['acc'][-1]:.0%}" for c in mods))

    # D le piège
    r = np.random.default_rng(0)
    fuite = []
    for rep in range(a.repetitions):
        perm = r.permutation(len(d["y"]))
        te = np.zeros(len(d["y"]), bool)
        te[perm[: len(perm) // 5]] = True
        m = cg.entrainer_torch("cnn1d", b.Xz[~te], d["y"][~te], K, a.epoques, seed=rep)
        fuite.append(float((cg.predire_torch(m, b.Xz[te]).argmax(1) == d["y"][te]).mean()))

    sA, sB = resumer(resA, K), resumer(resB, K)
    sC = {k: resumer(v, K) for k, v in resC.items()}
    out = Path(a.sortie)
    out.mkdir(parents=True, exist_ok=True)
    resume = dict(classes=d["classes"], plis=a.plis, repetitions=a.repetitions, epoques=a.epoques,
                  A_groupe=sA, B_inter_jours=sB, B_classes=cl_multi, C_robustesse=sC,
                  D_fuite_split_aleatoire=float(np.mean(fuite)), tailles=b.taille)
    (out / "comparaison.json").write_text(json.dumps(resume, indent=1, ensure_ascii=False), encoding="utf-8")

    L = ["| candidat | taille | A groupé (réels) | B inter-jours | C robustesse (moy.) | pire perturbation |",
         "|---|---|---|---|---|---|"]
    for c in CANDS:
        rob = {k: sC[k][c]["acc"] for k in PERTURB}
        pire = min(rob, key=rob.get)
        L.append(f"| {c} | {b.taille.get(c, 'idem cnn1d')} | {sA[c]['acc']:.1%} ({sA[c]['erreurs']}/{sA[c]['n']} err.) "
                 f"| {sB[c]['acc']:.1%} ({sB[c]['erreurs']}/{sB[c]['n']}) | {np.mean(list(rob.values())):.1%} "
                 f"| {pire} {rob[pire]:.0%} |")
    L += ["", "Robustesse détaillée :", "", "| candidat | " + " | ".join(PERTURB) + " |",
          "|---" * (len(PERTURB) + 1) + "|"]
    for c in CANDS:
        L.append(f"| {c} | " + " | ".join(f"{sC[k][c]['acc']:.0%}" for k in PERTURB) + " |")
    L += ["", f"D. Découpage aléatoire NON groupé, test mêlant synthétiques (à ne pas faire) : {np.mean(fuite):.1%}"]
    txt = "\n".join(L) + "\n"
    (out / "comparaison.md").write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
