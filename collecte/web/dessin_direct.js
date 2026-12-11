// Baguette magique : dessin en direct de la pointe (vue de face, en degrés), à partir de l'orientation
// Madgwick du temps réel (orientation.js). Même projection que trajectoire.js et modele/trajectoire.py.
// Le cap n'a pas de référence (pas de magnétomètre) : le dessin est centré sur la direction moyenne de la
// pointe sur la traînée affichée, ce qui absorbe la dérive lente du cap.
"use strict";
const DessinDirect = (() => {
  const D2R = Math.PI / 180;
  const N = 1000;                       // 10 s à 100 Hz
  const pts = [];                       // {t, p: [x,y,z] pointe dans le monde}
  let duree = 2.0, garder = false;

  function ajouter(t, R) {
    const p = [R[0][0], R[1][0], R[2][0]];
    if (pts.length && t - pts[pts.length - 1].t > 0.2) pts.push(null);   // trou dans le flux : on lève le stylo
    pts.push({ t, p });
    if (pts.length > N) pts.splice(0, pts.length - N);
  }
  function effacer() { pts.length = 0; }
  function reglages(o) { if (o.duree) duree = o.duree; if (o.garder !== undefined) garder = o.garder; }

  function dessiner(canvas, couleur = "#8b9cff") {
    const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W) return;
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) { canvas.width = W * dpr; canvas.height = H * dpr; }
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
    const dernier = [...pts].reverse().find(Boolean);
    const tFin = dernier ? dernier.t : 0;
    const vis = pts.filter((q) => q === null || garder || tFin - q.t <= duree);
    // cap de référence : direction moyenne de la pointe sur ce qui est affiché
    const m = [0, 0, 0];
    vis.forEach((q) => { if (q) for (let i = 0; i < 3; i++) m[i] += q.p[i]; });
    const cap = Math.hypot(m[0], m[1]) > 1e-6 ? Math.atan2(m[1], m[0]) : 0;
    const uv = vis.map((q) => {
      if (!q) return null;
      let az = Math.atan2(q.p[1], q.p[0]) - cap;
      az = Math.atan2(Math.sin(az), Math.cos(az));
      return { t: q.t, u: -az / D2R, v: Math.asin(Math.max(-1, Math.min(1, q.p[2]))) / D2R };
    });
    // échelle fixe (±60° autour du centre) : la taille du geste se lit directement
    const ech = Math.min(W, H) / 120, cv = 0;
    const X = (u) => W / 2 + u * ech, Y = (v) => H / 2 - (v - cv) * ech;
    c.lineWidth = 1; c.font = "10px ui-monospace, monospace"; c.textAlign = "left";
    for (let g = -60; g <= 60; g += 15) {
      c.strokeStyle = g === 0 ? "#323a4d" : "#1b1f2a";
      c.beginPath(); c.moveTo(X(g), 0); c.lineTo(X(g), H); c.stroke();
      c.beginPath(); c.moveTo(0, Y(g)); c.lineTo(W, Y(g)); c.stroke();
      if (g && Math.abs(g) < 60 && g % 30 === 0) { c.fillStyle = "#5d6578"; c.fillText(g + "°", X(g) + 3, H - 5); c.fillText(g + "°", 4, Y(g) - 3); }
    }
    c.lineCap = "round"; c.strokeStyle = couleur;
    for (let k = 1; k < uv.length; k++) {
      const a = uv[k - 1], b = uv[k];
      if (!a || !b) continue;
      const age = tFin - b.t;
      const vit = Math.hypot(b.u - a.u, b.v - a.v) / Math.max(1e-3, b.t - a.t);
      c.globalAlpha = garder ? 0.9 : Math.max(0.05, 1 - age / duree);
      c.lineWidth = Math.max(1.2, 5 - vit / 120);
      c.beginPath(); c.moveTo(X(a.u), Y(a.v)); c.lineTo(X(b.u), Y(b.v)); c.stroke();
    }
    c.globalAlpha = 1;
    const tete = [...uv].reverse().find(Boolean);
    if (tete) {
      c.fillStyle = "#fff"; c.shadowColor = couleur; c.shadowBlur = 14;
      c.beginPath(); c.arc(X(tete.u), Y(tete.v), 4.5, 0, 7); c.fill(); c.shadowBlur = 0;
    } else {
      c.fillStyle = "#5d6578"; c.font = "13px system-ui"; c.textAlign = "center";
      c.fillText("Démarre le flux et dessine avec la pointe", W / 2, H / 2);
    }
  }

  return { ajouter, effacer, reglages, dessiner };
})();
if (typeof module !== "undefined") module.exports = DessinDirect;
