// Baguette magique : les 6 degrés de liberté d'un essai enregistré, 3 rotations et 3 translations.
// Module pur, utilisé par le Rejeu, le « Dernier essai » et le fantôme de la Collecte.
//
// Rotations : vitesses angulaires gx gy gz (°/s), repère baguette, biais retiré si calibré. Fiables.
// Translations : accélération LINÉAIRE (gravité retirée grâce à l'orientation de trajectoire.js), en g,
//   dans le repère baguette (linB) et dans le repère monde (linM). Fiable à quelques centièmes de g près.
// Déplacement : double intégration de linM avec une vitesse nulle imposée au début du mouvement ET à la fin
//   (fin du mouvement, ou fin de la fenêtre si le geste est coupé), la dérive de vitesse étant retirée en
//   rampe. Sans cette correction, un capteur non calibré donne plus d'un mètre de dérive en 2 s (mesuré sur
//   les cercles d'Oscar). Avec : des cercles de 40 à 55 cm, dans le même sens que la rotation. INDICATIF :
//   1° d'erreur d'orientation laisse 0,017 g de gravité, soit 15 à 20 cm d'erreur au bout de 1,5 s.
//   Sans caméra ni capteur externe, aucune position fiable avec un MPU6050.
"use strict";
const Mouvement = (() => {
  const G = 9.81, SEUIL_ROT_DPS = 30, SEUIL_LIN_G = 0.15;
  const norme = (v) => Math.hypot(v[0], v[1], v[2]);

  // d : Trajectoire.preparer(...) (repère baguette, calibration appliquée si fournie)
  // tr : Trajectoire.calculer(d) (Rs : baguette -> monde, +X devant, +Y gauche, +Z haut)
  function analyser(d, tr) {
    const n = d.t.length;
    // norme de la gravité : moyenne au repos du départ (corrige l'offset d'un capteur non calibré, 1,12 g chez Oscar)
    let k0 = 0;
    while (k0 < Math.min(n, 20) && norme(d.g[k0]) < SEUIL_ROT_DPS) k0++;
    const normes = d.a.map(norme);
    const n0 = k0 >= 5 ? normes.slice(0, k0).reduce((s, x) => s + x, 0) / k0
      : [...normes].sort((x, y) => x - y)[Math.floor(n / 2)];
    const linM = [], linB = [];
    for (let k = 0; k < n; k++) {
      const R = tr.Rs[k], a = d.a[k];
      const m = [0, 1, 2].map((i) => R[i][0] * a[0] + R[i][1] * a[1] + R[i][2] * a[2]);
      m[2] -= n0;
      linM.push(m);
      linB.push([0, 1, 2].map((j) => R[0][j] * m[0] + R[1][j] * m[1] + R[2][j] * m[2]));
    }
    // le mouvement : de la première à la dernière ligne qui tourne ou accélère
    const actif = (k) => norme(d.g[k]) > SEUIL_ROT_DPS || norme(linM[k]) > SEUIL_LIN_G;
    let i0 = 0; while (i0 < n && !actif(i0)) i0++;
    let i1 = n - 1; while (i1 > i0 && !actif(i1)) i1--;
    const vide = i0 >= n;
    if (vide) { i0 = 0; i1 = 0; }
    const termine = !vide && i1 < n - 5;
    // vitesse (m/s) puis déplacement (m), repère monde ; rien du tout si aucun mouvement
    const v = d.t.map(() => [0, 0, 0]), p = d.t.map(() => [0, 0, 0]);
    const ie = termine ? i1 : n - 1;
    if (!vide && ie > i0) {
      for (let k = i0 + 1; k <= ie; k++) {
        const dt = d.t[k] - d.t[k - 1];
        for (let i = 0; i < 3; i++) v[k][i] = v[k - 1][i] + (linM[k - 1][i] + linM[k][i]) / 2 * G * dt;
      }
      const vf = v[ie].slice(), T = d.t[ie] - d.t[i0];
      for (let k = i0; k <= ie; k++) {
        const r = (d.t[k] - d.t[i0]) / T;
        for (let i = 0; i < 3; i++) v[k][i] -= vf[i] * r;
      }
    }
    for (let k = 1; k < n; k++) {
      const dt = d.t[k] - d.t[k - 1];
      for (let i = 0; i < 3; i++) p[k][i] = p[k - 1][i] + (v[k - 1][i] + v[k][i]) / 2 * dt;
    }
    const cm = p.map((x) => x.map((y) => y * 100));
    return {
      n0, linB, linM, v, p,
      droite: cm.map((x) => -x[1]), haut: cm.map((x) => x[2]), avant: cm.map((x) => x[0]),   // vue de face, en cm
      i0, i1, vide, termine,
      rotMax: Math.max(...d.g.map(norme)),
      linMax: Math.max(...linM.map(norme)),
      depMax: Math.max(...cm.map(norme)),
      debut: d.t[i0], fin: d.t[i1],
    };
  }

  // lignes brutes [t_us, ax, ay, az, gx, gy, gz] -> tout le calcul (rotations, translations, déplacement)
  function depuisLignes(lignes, cal, rep) {
    const t0 = lignes[0][0];
    const brut = { t: lignes.map((l) => (l[0] - t0) / 1e6), a: lignes.map((l) => [l[1], l[2], l[3]]), g: lignes.map((l) => [l[4], l[5], l[6]]) };
    const d = Trajectoire.preparer(brut, cal, rep), tr = Trajectoire.calculer(d);
    return { d, tr, m: analyser(d, tr) };
  }

  return { analyser, depuisLignes };
})();
if (typeof module !== "undefined") module.exports = Mouvement;
