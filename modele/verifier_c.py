"""
Vérifie que le code C embarqué (firmware/baguette_inference/baguette_modele.h + modele_baguette.h)
donne les mêmes prédictions que Python, sur de vraies captures ou des synthétiques.
Demande gcc (sudo apt install build-essential si absent).

  python modele/verifier_c.py                 # data/brut + modele/sortie/modele.npz
  python modele/verifier_c.py --synthetique   # fausses données (après entrainer.py --synthetique)
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
sys.path.insert(0, str(ICI))
import pretraitement as pp  # noqa: E402

HARNAIS = r"""
#include <stdio.h>
#include <stdlib.h>
#include "baguette_modele.h"
int main(void) {
  int n;
  static float x[4000][6], w[MODELE_WIN][6], f[MODELE_N_FEATURES], p[MODELE_N_CLASSES];
  while (scanf("%d", &n) == 1) {
    for (int i = 0; i < n; i++) for (int j = 0; j < 6; j++) if (scanf("%f", &x[i][j]) != 1) return 1;
    modele_recentrer((const float (*)[6])x, n, w);
    modele_features((const float (*)[6])w, f);
    int k = modele_predire(f, p);
    printf("%d", k);
    for (int c = 0; c < MODELE_N_CLASSES; c++) printf(" %.6f", p[c]);
    printf("\n");
  }
  return 0;
}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--donnees", default=str(RACINE / "data" / "brut"))
    ap.add_argument("--synthetique", action="store_true")
    ap.add_argument("--modele", default=str(ICI / "sortie" / "modele.npz"))
    ap.add_argument("--header", default=str(RACINE / "firmware" / "baguette_inference" / "modele_baguette.h"))
    ap.add_argument("--n", type=int, default=200, help="nombre de captures testées")
    a = ap.parse_args()
    if not shutil.which("gcc"):
        sys.exit("gcc introuvable : sudo apt install build-essential")

    if a.synthetique:
        import donnees_synthetiques
        a.donnees = str(donnees_synthetiques.generer(Path(tempfile.mkdtemp()) / "synth", par_classe=40, seed=7))
    essais, _ = pp.charger_sessions(a.donnees)
    if not essais:
        sys.exit("aucune capture")
    m = np.load(a.modele)
    rng = np.random.default_rng(0)
    essais = [essais[i] for i in rng.permutation(len(essais))[: a.n]]

    # Entrées : la capture rééchantillonnée, plus une version « embarquée » (tampon de 300 points
    # avec du calme avant et après) pour vérifier que le recentrage retombe au même endroit.
    seqs = []
    for e in essais:
        r = pp.reechantillonner(e["t"], e["x"])
        seqs.append(r)
        calme = np.repeat(r[:1], 60, 0)
        seqs.append(np.vstack([calme, r, np.repeat(r[-1:], 40, 0)]))

    def proba_py(seq):
        f = pp.features(pp.recentrer(seq))
        z = (f - m["mu"]) * m["inv_sigma"]
        h = np.maximum(z @ m["W1"] + m["b1"], 0)
        s = h @ m["W2"] + m["b2"]
        p = np.exp(s - s.max())
        return p / p.sum()

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        shutil.copy(RACINE / "firmware" / "baguette_inference" / "baguette_modele.h", d)
        shutil.copy(a.header, d / "modele_baguette.h")
        (d / "h.c").write_text(HARNAIS)
        subprocess.run(["gcc", "-O2", "-Wall", "-o", str(d / "h"), str(d / "h.c"), "-lm"], check=True)
        entree = "".join(f"{len(s)}\n" + "\n".join(" ".join(f"{v:.6f}" for v in row) for row in s) + "\n" for s in seqs)
        sortie = subprocess.run([str(d / "h")], input=entree, capture_output=True, text=True, check=True).stdout

    ecart, desaccords = 0.0, 0
    for s, ligne in zip(seqs, sortie.strip().splitlines()):
        v = ligne.split()
        pc = np.array([float(x) for x in v[1:]])
        pp_ = proba_py(np.round(s, 6))
        ecart = max(ecart, np.abs(pc - pp_).max())
        desaccords += int(v[0]) != pp_.argmax()
    print(f"{len(seqs)} fenêtres comparées : {desaccords} désaccords de classe, écart max de probabilité {ecart:.2e}")
    if desaccords or ecart > 1e-3:
        sys.exit("ÉCHEC : le C et le Python ne font pas la même chose")
    print("OK : le C embarqué reproduit Python")


if __name__ == "__main__":
    main()
