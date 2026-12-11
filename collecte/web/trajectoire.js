// Baguette magique : dessin du geste (direction de la pointe vue de face), même calcul que modele/trajectoire.py.
// Module pur, sans état global : utilisable par rejeu.html (CSV enregistré) et plus tard par le temps réel.
// On ne dessine PAS la position 3D (double intégration de l'accéléro : dérive de plusieurs dizaines de cm en 2 s),
// mais la direction de la pointe : le gyro ne s'intègre qu'une fois et la gravité recale roulis et tangage.
"use strict";
const Trajectoire = (() => {
  const D2R = Math.PI / 180;
  const SEUIL_MOUVEMENT_DPS = 30, TOLERANCE_GRAVITE_G = 0.15;

  // texte CSV "t_us,ax,ay,az,gx,gy,gz" -> {t (s), a [[g]], g [[°/s]]} dans le repère du capteur
  function lireCsv(texte) {
    const lignes = texte.trim().split(/\r?\n/);
    const tete = lignes[0].split(",").map((s) => s.trim());
    const idx = ["t_us", "ax", "ay", "az", "gx", "gy", "gz"].map((n) => tete.indexOf(n));
    if (idx.some((i) => i < 0)) throw new Error("colonnes attendues : t_us,ax,ay,az,gx,gy,gz");
    const t = [], a = [], g = [];
    for (const l of lignes.slice(1)) {
      const v = l.split(",").map(Number);
      if (v.length < tete.length || v.some(Number.isNaN)) continue;
      t.push(v[idx[0]] / 1e6); a.push([v[idx[1]], v[idx[2]], v[idx[3]]]); g.push([v[idx[4]], v[idx[5]], v[idx[6]]]);
    }
    const t0 = t[0];
    return { t: t.map((x) => x - t0), a, g };
  }

  // calibration (repère capteur) puis matrice capteur -> baguette (orientation.json)
  function preparer(d, cal, rep) {
    const R = rep && rep.matrice;
    const tourne = (v) => (R ? [0, 1, 2].map((i) => R[i][0] * v[0] + R[i][1] * v[1] + R[i][2] * v[2]) : v);
    const a = d.a.map((v) => tourne(cal ? v.map((x, i) => (x - cal.accel_offset_g[i]) / cal.accel_echelle[i]) : v));
    const g = d.g.map((v) => tourne(cal ? v.map((x, i) => x - cal.gyro_biais_dps[i]) : v));
    return { t: d.t, a, g };
  }

  function quatGravite([ax, ay, az]) {
    const n = Math.hypot(ax, ay, az) || 1; ax /= n; ay /= n; az /= n;
    const r = Math.atan2(ay, az) / 2, p = Math.atan2(-ax, Math.hypot(ay, az)) / 2;
    return [Math.cos(r) * Math.cos(p), Math.sin(r) * Math.cos(p), Math.cos(r) * Math.sin(p), -Math.sin(r) * Math.sin(p)];
  }

  function madgwick(q, [gx, gy, gz], acc, dt, beta) {
    const [q0, q1, q2, q3] = q;
    let d = [0.5 * (-q1 * gx - q2 * gy - q3 * gz), 0.5 * (q0 * gx + q2 * gz - q3 * gy),
             0.5 * (q0 * gy - q1 * gz + q3 * gx), 0.5 * (q0 * gz + q1 * gy - q2 * gx)];
    const n = Math.hypot(...acc);
    if (beta > 0 && n > 0) {
      const [ax, ay, az] = acc.map((x) => x / n);
      const f = [2 * (q1 * q3 - q0 * q2) - ax, 2 * (q0 * q1 + q2 * q3) - ay, 2 * (0.5 - q1 * q1 - q2 * q2) - az];
      const s = [-2 * q2 * f[0] + 2 * q1 * f[1],
                 2 * q3 * f[0] + 2 * q0 * f[1] - 4 * q1 * f[2],
                 -2 * q0 * f[0] + 2 * q3 * f[1] - 4 * q2 * f[2],
                 2 * q1 * f[0] + 2 * q2 * f[1]];
      const ns = Math.hypot(...s);
      if (ns > 0) d = d.map((x, i) => x - beta * s[i] / ns);
    }
    const r = q.map((x, i) => x + d[i] * dt), nq = Math.hypot(...r);
    return r.map((x) => x / nq);
  }

  function matrice([w, x, y, z]) {
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]];
  }

  // -> { t, Rs (matrices baguette -> monde, cap tourné pour que la pointe moyenne soit devant), u, v (degrés) }
  function calculer(d, beta = 0.05) {
    const n = d.t.length;
    let i0 = d.g.findIndex((v) => Math.hypot(...v) > SEUIL_MOUVEMENT_DPS);
    if (i0 < 0) i0 = n;
    const k0 = Math.max(1, Math.min(i0, 20)), m = [0, 0, 0];
    for (let k = 0; k < k0; k++) for (let i = 0; i < 3; i++) m[i] += d.a[k][i] / k0;
    let q = quatGravite(m);
    const Rs = [];
    for (let k = 0; k < n; k++) {
      if (k) {
        let dt = d.t[k] - d.t[k - 1];
        if (!(dt > 0 && dt < 0.1)) dt = 0.01;
        const calme = Math.abs(Math.hypot(...d.a[k]) - 1) < TOLERANCE_GRAVITE_G;
        q = madgwick(q, d.g[k].map((x) => x * D2R), d.a[k], dt, calme ? beta : 0);
      }
      Rs.push(matrice(q));
    }
    // cap : la direction moyenne de la pointe devient « devant » (+X monde)
    const pm = [0, 0, 0];
    Rs.forEach((R) => { for (let i = 0; i < 3; i++) pm[i] += R[i][0] / n; });
    const cap = Math.hypot(pm[0], pm[1]) > 0.05 ? Math.atan2(pm[1], pm[0]) : 0;
    const c = Math.cos(-cap), s = Math.sin(-cap);
    const Rz = [[c, -s, 0], [s, c, 0], [0, 0, 1]];
    const RsC = Rs.map((R) => [0, 1, 2].map((i) => [0, 1, 2].map((j) => Rz[i][0] * R[0][j] + Rz[i][1] * R[1][j] + Rz[i][2] * R[2][j])));
    const u = [], v = [];
    let prec = null, tours = 0;
    for (const R of RsC) {
      let az = Math.atan2(R[1][0], R[0][0]);
      if (prec !== null) { const saut = az - prec; if (saut > Math.PI) tours -= 2 * Math.PI; else if (saut < -Math.PI) tours += 2 * Math.PI; }
      prec = az;
      u.push(-(az + tours) / D2R);                       // +Y monde = gauche : u = -azimut
      v.push(Math.asin(Math.max(-1, Math.min(1, R[2][0]))) / D2R);
    }
    return { t: d.t, Rs: RsC, u, v };
  }

  return { lireCsv, preparer, calculer, matrice };
})();
if (typeof module !== "undefined") module.exports = Trajectoire;
