"""
Vérifie que le C embarqué (firmware/baguette_cnn/cnn_int8.h + modele_cnn.h) donne EXACTEMENT
les mêmes logits int8 que la simulation Python (cnn_geste.inferer_int8), sur les 185 essais
réels, plus une version « embarquée » de chacun (tampon de 300 points avec du calme autour)
pour vérifier que le recentrage retombe au même endroit. Mesure aussi le temps sur le PC.
Demande gcc.

  python modele/verifier_cnn_c.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
sys.path.insert(0, str(ICI))
import cnn_geste as cg  # noqa: E402
import pretraitement as pp  # noqa: E402

HARNAIS = r"""
#include <stdio.h>
#include "cnn_int8.h"
int main(void) {
  int n;
  static float x[4000][6], w[CNN_WIN][6];
  float z[CNN_N_CLASSES];
  while (scanf("%d", &n) == 1) {
    for (int i = 0; i < n; i++) for (int j = 0; j < 6; j++) if (scanf("%f", &x[i][j]) != 1) return 1;
    cnn_recentrer((const float (*)[6])x, n, w);
    int k = cnn_logits((const float (*)[6])w, z);
    printf("%d", k);
    for (int c = 0; c < CNN_N_CLASSES; c++) printf(" %.9g", z[c]);
    printf("\n");
  }
  return 0;
}
"""


def charger_q(f):
    q, mu, sd, _, _ = cg.charger_modele_int8(f)
    return q, mu, sd


def main():
    if not shutil.which("gcc"):
        sys.exit("gcc introuvable : sudo apt install build-essential")
    q, mu, sd = charger_q(ICI / "sortie_cnn" / "modele_cnn.npz")
    d = cg.charger()
    seqs = []
    for i in np.where(d["reel"])[0]:
        x = d["x"][i].astype(np.float64)
        seqs.append(x)
        seqs.append(np.vstack([np.repeat(x[:1], 60, 0), x, np.repeat(x[-1:], 40, 0)]))

    def logits_py(s):
        w = pp.recentrer(s).astype(np.float32)
        z = ((w - mu) / sd).T.astype(np.float32)
        return cg.inferer_int8(q, z)

    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        for f in ["cnn_int8.h", "modele_cnn.h"]:
            shutil.copy(RACINE / "firmware" / "baguette_cnn" / f, t)
        (t / "h.c").write_text(HARNAIS)
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-o", str(t / "h"), str(t / "h.c"), "-lm"], check=True)
        # %.9g : les float32 passent sans perte
        entree = "".join(f"{len(s)}\n" + "\n".join(" ".join(f"{np.float32(v):.9g}" for v in row) for row in s) + "\n"
                         for s in seqs)
        sortie = subprocess.run([str(t / "h")], input=entree, capture_output=True, text=True, check=True).stdout

    ecart, desacc = 0.0, 0
    for s, ligne in zip(seqs, sortie.strip().splitlines()):
        v = ligne.split()
        zc = np.array([float(x) for x in v[1:]], np.float32)
        zp = logits_py(s.astype(np.float32).astype(np.float64))
        ecart = max(ecart, float(np.abs(zc - zp).max()))
        desacc += int(v[0]) != int(zp.argmax())
    print(f"{len(seqs)} fenêtres comparées : {desacc} désaccords de classe, écart max de logit {ecart:.2e}")
    if desacc or ecart > 1e-4:
        sys.exit("ÉCHEC : le C et le Python ne font pas la même chose")
    print("OK : le C int8 reproduit la simulation Python bit pour bit (à l'arrondi float près)")


if __name__ == "__main__":
    main()
