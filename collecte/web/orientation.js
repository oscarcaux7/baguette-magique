// Baguette magique : orientation 3D (filtre de Madgwick 6 axes) et rendu dans un cube, en canvas 2D pur.
// Les échantillons arrivent déjà dans le repère de la baguette (+X pointe, +Y gauche, +Z composants) quand
// il est mesuré (voir majRepere dans app.js), sinon dans celui du capteur. Repère monde : Z vers le haut.
// La baguette dessinée est celle d'Oscar : une breadboard, la XIAO et son câble USB au manche, le MPU à la pointe.
// Sans magnétomètre, le cap (lacet) n'a aucune référence absolue : il dérive, d'où le bouton de remise à zéro.
// Translations : l'accélération linéaire (gravité retirée avec l'orientation) est calculée à chaque échantillon
// (pousser la renvoie, repère baguette). Le déplacement dessiné est une double intégration AVEC FUITE : il suit
// un geste puis revient au centre en une seconde environ. Il montre le sens d'une translation, pas une position.
"use strict";
const Orientation = (() => {
  const D2R = Math.PI / 180;
  let q = [1, 0, 0, 0];
  let biais = [0, 0, 0];        // biais gyro en °/s : celui de la calibration, puis affiné à l'arrêt
  let biaisCal = null;
  let tPrec = null, rapide = 150;  // premiers échantillons : convergence rapide sur la gravité
  let az = 1.0, el = 0.4;    // vue
  let n0 = null;             // norme de |a| au repos : 1 g si calibré, 1,12 g en brut sur le capteur d'Oscar
  let lin = [0, 0, 0];       // accélération linéaire, repère baguette (g)
  let vit = [0, 0, 0], dep = [0, 0, 0];   // vitesse (m/s) et déplacement (m) avec fuite, repère monde

  function majMadgwick(gx, gy, gz, ax, ay, az_, dt, beta) {
    let [q0, q1, q2, q3] = q;
    let d0 = 0.5 * (-q1 * gx - q2 * gy - q3 * gz);
    let d1 = 0.5 * (q0 * gx + q2 * gz - q3 * gy);
    let d2 = 0.5 * (q0 * gy - q1 * gz + q3 * gx);
    let d3 = 0.5 * (q0 * gz + q1 * gy - q2 * gx);
    const n = Math.hypot(ax, ay, az_);
    if (n > 0) {
      ax /= n; ay /= n; az_ /= n;
      const _2q0 = 2 * q0, _2q1 = 2 * q1, _2q2 = 2 * q2, _2q3 = 2 * q3, _4q0 = 4 * q0, _4q1 = 4 * q1, _4q2 = 4 * q2;
      const _8q1 = 8 * q1, _8q2 = 8 * q2, q0q0 = q0 * q0, q1q1 = q1 * q1, q2q2 = q2 * q2, q3q3 = q3 * q3;
      let s0 = _4q0 * q2q2 + _2q2 * ax + _4q0 * q1q1 - _2q1 * ay;
      let s1 = _4q1 * q3q3 - _2q3 * ax + 4 * q0q0 * q1 - _2q0 * ay - _4q1 + _8q1 * q1q1 + _8q1 * q2q2 + _4q1 * az_;
      let s2 = 4 * q0q0 * q2 + _2q0 * ax + _4q2 * q3q3 - _2q3 * ay - _4q2 + _8q2 * q1q1 + _8q2 * q2q2 + _4q2 * az_;
      let s3 = 4 * q1q1 * q3 - _2q1 * ax + 4 * q2q2 * q3 - _2q2 * ay;
      const ns = Math.hypot(s0, s1, s2, s3);
      if (ns > 0) { d0 -= beta * s0 / ns; d1 -= beta * s1 / ns; d2 -= beta * s2 / ns; d3 -= beta * s3 / ns; }
    }
    q0 += d0 * dt; q1 += d1 * dt; q2 += d2 * dt; q3 += d3 * dt;
    const nq = Math.hypot(q0, q1, q2, q3);
    q = [q0 / nq, q1 / nq, q2 / nq, q3 / nq];
  }

  // p = [seq, t, ax, ay, az, gx, gy, gz] BRUTS ; la calibration est appliquée ici
  function pousser(p, cal) {
    if (cal && cal !== biaisCal) { biaisCal = cal; biais = cal.gyro_biais_dps.slice(); }
    let a = [p[2], p[3], p[4]];
    if (cal) a = a.map((v, i) => (v - cal.accel_offset_g[i]) / cal.accel_echelle[i]);
    const g = [p[5] - biais[0], p[6] - biais[1], p[7] - biais[2]];
    let dt = tPrec === null ? 0.01 : p[1] - tPrec;
    tPrec = p[1];
    if (!(dt > 0 && dt < 0.1)) dt = 0.01;   // reprise du flux toutes les 60 s : pas de saut
    const na = Math.hypot(...a);
    if (n0 === null) n0 = cal ? 1 : na;
    // À l'arrêt (norme ≈ celle du repos, gyro faible) on affine doucement le biais gyro : limite la dérive du cap
    const immobile = Math.abs(na - n0) < 0.03 && Math.hypot(...g) < 3;
    if (immobile) for (let i = 0; i < 3; i++) biais[i] += 0.002 * g[i];
    if (Math.hypot(...g) < 8 && Math.abs(na - n0) < 0.05) n0 += 0.02 * (na - n0);
    const beta = rapide > 0 ? (rapide--, 2.5) : 0.1;
    majMadgwick(g[0] * D2R, g[1] * D2R, g[2] * D2R, a[0], a[1], a[2], dt, beta);
    // translation : gravité retirée dans le repère monde, puis ramenée dans le repère baguette
    const R = matrice();
    const m = [0, 1, 2].map((i) => R[i][0] * a[0] + R[i][1] * a[1] + R[i][2] * a[2]);
    m[2] -= n0;
    lin = [0, 1, 2].map((j) => R[0][j] * m[0] + R[1][j] * m[1] + R[2][j] * m[2]);
    const fv = Math.exp(-dt / 0.35), fp = Math.exp(-dt / 0.6);
    for (let i = 0; i < 3; i++) {
      const am = Math.abs(m[i]) < 0.03 ? 0 : m[i];   // zone morte : le bruit et l'offset ne font pas dériver au repos
      vit[i] = vit[i] * fv + am * 9.81 * dt;
      dep[i] = dep[i] * fp + vit[i] * dt;
    }
    return lin;
  }

  function zero() { q = [1, 0, 0, 0]; rapide = 60; vit = [0, 0, 0]; dep = [0, 0, 0]; }

  function matrice() {
    const [w, x, y, z] = q;
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]];
  }
  function angles() {
    const [w, x, y, z] = q;
    return {
      roulis: Math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)) / D2R,
      tangage: Math.asin(Math.max(-1, Math.min(1, 2 * (w * y - z * x)))) / D2R,
      lacet: Math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)) / D2R,
    };
  }

  // ------------------------------------------------------------ rendu
  function projeteur(W, H) {
    const ca = Math.cos(az), sa = Math.sin(az), ce = Math.cos(el), se = Math.sin(el);
    const F = 6, ech = Math.min(W, H) * 0.95;
    return ([x, y, z]) => {
      const x1 = ca * x + sa * y, y1 = -sa * x + ca * y;
      const prof = x1 * ce - z * se, haut = x1 * se + z * ce;
      const k = F / (F + prof);
      return [W / 2 - y1 * k * ech / 4.8, H / 2 + 0.04 * H - haut * k * ech / 4.8, prof];
    };
  }

  function dessiner(canvas, couleurs) {
    const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W) return;
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) { canvas.width = W * dpr; canvas.height = H * dpr; }
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
    const P = projeteur(W, H), L = 1.5;
    const trait = (a, b, coul, ep = 1) => { const A = P(a), B = P(b); c.strokeStyle = coul; c.lineWidth = ep; c.beginPath(); c.moveTo(A[0], A[1]); c.lineTo(B[0], B[1]); c.stroke(); };

    // sol quadrillé et arêtes du cube
    for (let i = -L; i <= L + 1e-9; i += L / 3) { trait([i, -L, -L], [i, L, -L], "#272d3b"); trait([-L, i, -L], [L, i, -L], "#272d3b"); }
    const s = [-L, L];
    for (const a of s) for (const b of s) {
      trait([a, b, -L], [a, b, L], "#2a3040"); trait([a, -L, b], [a, L, b], "#2a3040"); trait([-L, a, b], [L, a, b], "#2a3040");
    }
    // repère monde discret : direction "devant" (+X) au sol
    trait([0, 0, -L], [L, 0, -L], "rgba(139,156,255,.35)", 1.5);

    const R = matrice();
    const rot = (v) => [0, 1, 2].map((i) => R[i][0] * v[0] + R[i][1] * v[1] + R[i][2] * v[2]);
    // Translation : 1 unité = 6,3 cm (la breadboard fait 2,6 unités pour 16,5 cm), compressée pour rester dans le cube
    const off = dep.map((x) => 1.1 * Math.tanh((x * 100 / 6.3) / 1.1));
    const place = (v) => { const r = rot(v); return [r[0] + off[0], r[1] + off[1], r[2] + off[2]]; };
    // Direction de la caméra (profondeur croissante) : une face est vue si sa normale pointe vers nous
    const vue = [Math.cos(el) * Math.cos(az), Math.cos(el) * Math.sin(az), -Math.sin(el)];
    // Pavés [x0, x1, y0, y1, z0, z1] dans le repère de la baguette, couleurs dessus / côtés / dessous
    const BOITES = [
      { b: [-1.3, 1.3, -0.4, 0.4, -0.07, 0.07], haut: "#d9dce3", cote: "#aeb3bf", bas: "#8d93a1", pointe: couleurs[0] },   // breadboard
      { b: [-1.24, -0.74, -0.2, 0.2, 0.07, 0.15], haut: "#1e2533", cote: "#121722", bas: "#121722" },                       // XIAO
      { b: [-1.55, -1.24, -0.08, 0.08, 0.08, 0.14], haut: "#9aa1ad", cote: "#6b7280", bas: "#6b7280" },                     // câble USB
      { b: [0.58, 1.02, -0.25, 0.25, 0.07, 0.12], haut: "#2f6bf0", cote: "#1e4fc0", bas: "#1e4fc0" },                       // MPU (GY-521)
    ];
    // Peintre en deux couches : les composants sont posés sur la face +Z de la breadboard, donc dessinés
    // après elle si on voit cette face, avant elle sinon (trier toutes les faces ensemble échoue : la grande
    // face de la carte a un centre plus proche que la XIAO alors qu'elle est derrière).
    const couches = [[], []];
    BOITES.forEach(({ b, haut, cote, bas, pointe }, ib) => {
      const faces = couches[ib ? 1 : 0];
      const [x0, x1, y0, y1, z0, z1] = b;
      const P8 = [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]].map(place);
      for (const [idx, n, coul] of [[[4, 5, 6, 7], [0, 0, 1], haut], [[0, 3, 2, 1], [0, 0, -1], bas], [[1, 2, 6, 5], [1, 0, 0], pointe || cote],
        [[0, 4, 7, 3], [-1, 0, 0], cote], [[3, 7, 6, 2], [0, 1, 0], cote], [[0, 1, 5, 4], [0, -1, 0], cote]]) {
        const nw = rot(n);
        if (nw[0] * vue[0] + nw[1] * vue[1] + nw[2] * vue[2] >= 0) continue;   // face de dos
        const pts = idx.map((k) => P(P8[k]));
        faces.push({ pts, coul, prof: pts.reduce((a, p) => a + p[2], 0) / 4 });
      }
    });
    const nz = rot([0, 0, 1]), dessus = nz[0] * vue[0] + nz[1] * vue[1] + nz[2] * vue[2] < 0;
    // ombre au sol de la breadboard
    const [x0, x1, y0, y1] = BOITES[0].b;
    c.fillStyle = "rgba(0,0,0,.35)"; c.beginPath();
    [[x0, y0, 0], [x1, y0, 0], [x1, y1, 0], [x0, y1, 0]].map(place).forEach((v, k) => { const p = P([v[0], v[1], -L]); k ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]); });
    c.fill();
    const ordre = dessus ? couches : [couches[1], couches[0]];
    for (const f of ordre.flatMap((l) => l.sort((a, b) => b.prof - a.prof))) {
      c.fillStyle = f.coul; c.strokeStyle = "rgba(0,0,0,.25)"; c.lineWidth = 1; c.beginPath();
      f.pts.forEach((p, k) => (k ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]))); c.closePath(); c.fill(); c.stroke();
    }
    // axes, partant du MPU
    const o = place([0.8, 0, 0.12]);
    [[0.95, 0, 0], [0, 0.6, 0], [0, 0, 0.6]].forEach((ax, k) => {
      const r = rot(ax), b = [o[0] + r[0], o[1] + r[1], o[2] + r[2]]; trait(o, b, couleurs[k], 2);
      const pb = P(b); c.fillStyle = couleurs[k]; c.font = "11px ui-monospace, monospace"; c.fillText("XYZ"[k], pb[0] + 4, pb[1] - 4);
    });
  }

  function installerSouris(canvas) {
    let glisse = null;
    canvas.addEventListener("pointerdown", (e) => { glisse = [e.clientX, e.clientY, az, el]; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing"; });
    canvas.addEventListener("pointermove", (e) => {
      if (!glisse) return;
      az = glisse[2] - (e.clientX - glisse[0]) * 0.01;
      el = Math.max(-0.2, Math.min(1.4, glisse[3] + (e.clientY - glisse[1]) * 0.01));
    });
    canvas.addEventListener("pointerup", () => { glisse = null; canvas.style.cursor = "grab"; });
  }

  return { pousser, zero, angles, dessiner, installerSouris, lineaire: () => lin, deplacement: () => dep, _etat: () => ({ q, biais, n0 }) };
})();
if (typeof module !== "undefined") module.exports = Orientation;
