// Baguette magique : rejeu d'un geste enregistré, avec ses 6 degrés de liberté.
//   vue2d : rotations, direction de la pointe vue de face (degrés) ;
//   vueT  : translations, déplacement estimé vu de face (cm, indicatif) ;
//   vue3d : la baguette qui tourne ET se déplace ;
//   vue6  : les 6 courbes, 3 rotations (°/s) et 3 translations (accélération sans gravité, g), curseur de lecture.
// Utilisé par rejeu.html (page seule) et par l'onglet Rejeu de la page principale (index.html) ; un canvas absent
// est simplement ignoré. Tout est dans une fabrique : aucune variable globale autre que RejeuVue.
// Calcul : trajectoire.js (orientation, même calcul que modele/trajectoire.py) et mouvement.js (translations).
"use strict";
// surActif(trace) : appelé quand le geste affiché change (trace.f = le fichier donné à poser, avec sa meta).
function RejeuVue({ prefixe = "", actif: estActif = () => true, raccourcis = true, surActif = () => {} } = {}) {
  const $ = (id) => document.getElementById(prefixe + id);
  const lier = (id, ev, fn) => { const el = $(id); if (el) el[ev] = fn; };
  const COUL = ["#8b9cff", "#3ecf8e", "#f5b14c", "#ff6b9a", "#5cb8ff", "#c38bff", "#ff9f6b", "#6be0d0"];
  const AXES = ["#ff6b9a", "#3ecf8e", "#5cb8ff"];   // x y z, comme la page principale
  let fichiers = [];        // [{nom, texte, cal?, rep?}] : cal et rep propres au fichier (venus du serveur) ou communs
  let cal = null, rep = null;
  let traces = [];          // résultats Trajectoire.calculer
  let actif = 0, tCour = Infinity, lecture = false, dernier = null;
  let vueAz = -0.55, vueEl = 0.3;   // caméra derrière l'utilisateur, légèrement à droite
  let sale = true;                  // on ne redessine que si quelque chose a changé (ou pendant la lecture)
  const choisir = (i) => { actif = i; sale = true; recalculerListe(); surActif(traces[actif] || null); };

  // ------------------------------------------------------------------ fichiers
  async function charger(liste) {
    for (const f of liste) {
      const texte = await f.text();
      if (f.name.endsWith(".csv")) {
        if (!fichiers.some((x) => x.nom === f.name)) fichiers.push({ nom: f.name, texte });
      } else if (f.name.endsWith(".json")) {
        const j = JSON.parse(texte);
        if (j.matrice) { rep = j; marquer("lblRep", "orientation : " + f.name + " "); }
        else if (j.gyro_biais_dps) { cal = j; marquer("lblCal", "calibration : " + f.name + " "); }
      }
    }
    recalculer();
  }
  function marquer(id, txt) { const el = $(id); if (el) { el.classList.add("charge"); el.firstChild.textContent = txt; } }
  // Fichiers déjà lus (onglet Rejeu : CSV de data/brut avec la calibration et le repère de leur essai)
  function poser(liste, { ajouter = false, jouer = true, superposer } = {}) {
    if (!ajouter) fichiers = [];
    for (const f of liste) {
      const i = fichiers.findIndex((x) => x.nom === f.nom);
      if (i >= 0) fichiers.splice(i, 1);
      fichiers.push(f);
    }
    if (superposer !== undefined && $("superposer")) $("superposer").checked = superposer;
    recalculer();
    choisir(Math.max(0, traces.length - 1));
    if (jouer && traces.length) { tCour = 0; lecture = true; majJouer(); }
  }
  function vider() { fichiers = []; recalculer(); }
  function recalculer() {
    const err = $("erreur");
    if (err) err.textContent = "";
    traces = [];
    for (const f of fichiers) {
      try {
        const d = Trajectoire.preparer(Trajectoire.lireCsv(f.texte), f.cal ?? cal, f.rep ?? rep), tr = Trajectoire.calculer(d);
        traces.push({ nom: f.nom, f, d, ...tr, m: Mouvement.analyser(d, tr), avecCal: !!(f.cal ?? cal) });
      }
      catch (e) { if (err) err.textContent = f.nom + " : " + e.message; }
    }
    if (traces.length && $("lblCsv")) $("lblCsv").classList.add("charge");
    actif = Math.max(0, Math.min(actif, traces.length - 1));
    const l = $("liste");
    l.innerHTML = "";
    traces.forEach((tr, i) => {
      const b = document.createElement("button");
      b.className = "b"; b.textContent = tr.nom.replace(/\.csv$/, ""); b.style.color = COUL[i % COUL.length];
      if (i === actif) b.classList.add("actif");
      b.onclick = () => { choisir(i); tCour = 0; lecture = true; majJouer(); };
      l.appendChild(b);
    });
    tCour = Infinity; sale = true;
    surActif(traces[actif] || null);
  }
  function recalculerListe() { [...$("liste").children].forEach((b, i) => b.classList.toggle("actif", i === actif)); }
  const majJouer = () => { $("jouer").textContent = lecture ? "⏸ Pause" : "▶ Jouer"; };
  lier("csv", "onchange", (e) => charger(e.target.files));
  lier("cal", "onchange", (e) => charger(e.target.files));
  lier("rep", "onchange", (e) => charger(e.target.files));
  const glisser = $("glisser");
  addEventListener("dragover", (e) => { if (!estActif()) return; e.preventDefault(); if (glisser) glisser.style.display = "flex"; });
  addEventListener("dragleave", (e) => { if (glisser && !e.relatedTarget) glisser.style.display = "none"; });
  addEventListener("drop", (e) => { if (!estActif()) return; e.preventDefault(); if (glisser) glisser.style.display = "none"; charger(e.dataTransfer.files); });

  // ------------------------------------------------------------------ lecture
  function basculer() {
    const tr = traces[actif]; if (!tr) return;
    if (!lecture && tCour >= tr.t[tr.t.length - 1]) tCour = 0;
    lecture = !lecture; majJouer();
  }
  lier("jouer", "onclick", basculer);
  lier("curseur", "oninput", (e) => {
    const tr = traces[actif]; if (!tr) return;
    lecture = false; majJouer();
    tCour = e.target.value / 1000 * tr.t[tr.t.length - 1]; sale = true;
  });
  lier("superposer", "onchange", () => { sale = true; });
  if (raccourcis) addEventListener("keydown", (e) => {
    if (!estActif() || ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(e.target.tagName)) return;
    if (e.code === "Space") { e.preventDefault(); basculer(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {   // geste suivant / précédent
      if (!traces.length) return;
      e.preventDefault();
      choisir((actif + (e.key === "ArrowDown" ? 1 : -1) + traces.length) % traces.length);
      tCour = 0; lecture = true; majJouer();
    }
  });

  function indice(tr, t) { let k = 0; while (k < tr.t.length - 1 && tr.t[k + 1] <= t) k++; return k; }

  // ------------------------------------------------------------------ dessin 2D
  function preparerCanvas(cv) {
    const dpr = devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
    const c = cv.getContext("2d"); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
    return [c, W, H];
  }

  // Vue de face : rotations (direction de la pointe, degrés) ou translations (déplacement estimé, cm)
  const PLANS = {
    rot: { u: (tr) => tr.u, v: (tr) => tr.v, unite: "°", pas: 10, min: 20, vide: "Choisis un ou plusieurs gestes (oscar_cercle_001…)" },
    trans: { u: (tr) => tr.m.droite, v: (tr) => tr.m.haut, unite: " cm", pas: 5, min: 10, vide: "" },
  };
  function dessinerPlan(cv, P) {
    if (!cv) return;
    const [c, W, H] = preparerCanvas(cv);
    const sup = $("superposer");
    const visibles = sup && sup.checked ? traces.map((tr, i) => [tr, i]) : traces[actif] ? [[traces[actif], actif]] : [];
    if (!visibles.length) { c.fillStyle = "#5d6578"; c.font = "14px system-ui"; c.textAlign = "center"; c.fillText(P.vide, W / 2, H / 2); return; }
    // échelle commune, carré, avec marge
    let umin = Infinity, umax = -Infinity, vmin = Infinity, vmax = -Infinity;
    for (const [tr] of visibles) { P.u(tr).forEach((x) => { umin = Math.min(umin, x); umax = Math.max(umax, x); }); P.v(tr).forEach((y) => { vmin = Math.min(vmin, y); vmax = Math.max(vmax, y); }); }
    const portee = Math.max(umax - umin, vmax - vmin, P.min) * 1.15, ech = Math.min(W, H) / portee;
    const pas = P.pas * Math.max(1, Math.ceil(portee / (P.pas * 12)));
    const cu = (umin + umax) / 2, cvv = (vmin + vmax) / 2;
    const X = (u) => W / 2 + (u - cu) * ech, Y = (v) => H / 2 - (v - cvv) * ech;
    c.lineWidth = 1; c.font = "11px ui-monospace, monospace"; c.fillStyle = "#5d6578";
    for (let g = Math.ceil((cu - portee) / pas) * pas; g <= cu + portee; g += pas) {
      c.strokeStyle = g === 0 ? "#323a4d" : "#1b1f2a";
      c.beginPath(); c.moveTo(X(g), 0); c.lineTo(X(g), H); c.stroke();
      c.beginPath(); c.moveTo(0, Y(g)); c.lineTo(W, Y(g)); c.stroke();
      if (g % (2 * pas) === 0) { c.textAlign = "left"; c.fillText(g + P.unite, X(g) + 3, H - 6); c.fillText(g + P.unite, 6, Y(g) - 3); }
    }
    for (const [tr, i] of visibles) {
      const enCours = i === actif, U = P.u(tr), V = P.v(tr);
      const kmax = enCours ? indice(tr, tCour) : tr.t.length - 1;
      const coul = COUL[i % COUL.length];
      // encre : épaisseur selon la vitesse (trait fin quand ça va vite, comme un pinceau)
      const vref = Math.max(1e-6, portee) * 1.5;
      for (let k = 1; k <= kmax; k++) {
        const vit = Math.hypot(U[k] - U[k - 1], V[k] - V[k - 1]) / Math.max(1e-3, tr.t[k] - tr.t[k - 1]);
        c.strokeStyle = coul; c.globalAlpha = enCours ? 0.95 : 0.45;
        c.lineWidth = Math.max(1.2, 5 - 3.8 * vit / vref); c.lineCap = "round";
        c.beginPath(); c.moveTo(X(U[k - 1]), Y(V[k - 1])); c.lineTo(X(U[k]), Y(V[k])); c.stroke();
      }
      c.globalAlpha = 1;
      c.fillStyle = "#3ecf8e"; c.beginPath(); c.arc(X(U[0]), Y(V[0]), 5, 0, 7); c.fill();
      if (kmax === tr.t.length - 1) { c.fillStyle = "#ff6b6b"; c.fillRect(X(U[kmax]) - 4, Y(V[kmax]) - 4, 8, 8); }
      if (enCours && kmax < tr.t.length - 1) {   // tête lumineuse
        c.fillStyle = "#fff"; c.shadowColor = coul; c.shadowBlur = 16;
        c.beginPath(); c.arc(X(U[kmax]), Y(V[kmax]), 5, 0, 7); c.fill(); c.shadowBlur = 0;
      }
    }
    if (P === PLANS.trans && traces[actif]) {   // avertissements propres à la translation
      const m = traces[actif].m, notes = [];
      if (m.vide) notes.push("aucun mouvement");
      else {
        if (!m.termine) notes.push("geste pas fini à 2 s : fin forcée à l'arrêt");
        if (!traces[actif].avecCal) notes.push("sans calibration : gravité mal retirée");
      }
      c.font = "12px system-ui"; c.textAlign = "right"; c.fillStyle = "#f5b14c";
      notes.forEach((n, k) => c.fillText(n, W - 10, 18 + 16 * k));
    }
  }
  function dessiner2d() { dessinerPlan($("vue2d"), PLANS.rot); dessinerPlan($("vueT"), PLANS.trans); }

  // ------------------------------------------------------------------ les 6 axes
  function dessiner6() {
    const cv = $("vue6"); if (!cv) return;
    const [c, W, H] = preparerCanvas(cv);
    const tr = traces[actif];
    if (!tr) return;
    const g0 = 44, w = W - g0 - 10, h = (H - 30) / 2, T = tr.t[tr.t.length - 1] || 2;
    const X = (t) => g0 + (w * t) / T;
    const bandes = [
      { y0: 6, series: [0, 1, 2].map((k) => tr.d.g.map((v) => v[k])), pas: [50, 125, 250, 500, 1000], unite: "°/s", noms: ["gx", "gy", "gz"], titre: "3 rotations" },
      { y0: 18 + h, series: [0, 1, 2].map((k) => tr.m.linB.map((v) => v[k])), pas: [0.25, 0.5, 1, 2, 4, 8], unite: "g", noms: ["lx", "ly", "lz"], titre: "3 translations (sans gravité)" },
    ];
    c.font = "11px ui-monospace, monospace";
    // zone du mouvement
    if (!tr.m.vide) { c.fillStyle = "rgba(139,156,255,.07)"; c.fillRect(X(tr.m.debut), 0, X(tr.m.fin) - X(tr.m.debut), H - 18); }
    for (const b of bandes) {
      let mx = 0; b.series.forEach((s) => s.forEach((v) => { mx = Math.max(mx, Math.abs(v)); }));
      const e = b.pas.find((p) => p >= mx * 1.1) || b.pas[b.pas.length - 1];
      const Y = (v) => b.y0 + h / 2 - (v / e) * (h / 2 - 4);
      c.lineWidth = 1;
      for (const v of [-e, 0, e]) {
        c.strokeStyle = v === 0 ? "#333a4b" : "#232836"; c.beginPath(); c.moveTo(g0, Y(v)); c.lineTo(W - 10, Y(v)); c.stroke();
        c.fillStyle = "#5d6578"; c.textAlign = "right"; c.fillText(String(v), g0 - 4, Y(v) + 4);
      }
      c.textAlign = "left"; c.fillStyle = "#8a92a6"; c.fillText(`${b.titre} · ${b.unite}`, g0 + 4, b.y0 + 10);
      b.noms.forEach((nm, k) => { c.fillStyle = AXES[k]; c.fillText(nm, W - 10 - 26 * (3 - k), b.y0 + 10); });
      c.lineWidth = 1.5; c.lineJoin = "round";
      b.series.forEach((s, k) => {
        c.strokeStyle = AXES[k]; c.beginPath();
        s.forEach((v, i) => { const xx = X(tr.t[i]), yy = Math.max(b.y0, Math.min(b.y0 + h, Y(v))); i ? c.lineTo(xx, yy) : c.moveTo(xx, yy); });
        c.stroke();
      });
    }
    // temps et curseur de lecture
    c.fillStyle = "#5d6578"; c.textAlign = "center";
    for (let t = 0; t <= T + 1e-9; t += 0.5) c.fillText(t.toFixed(1).replace(".", ",") + " s", X(t), H - 4);
    const tc = Math.min(tCour, T);
    c.strokeStyle = "rgba(255,255,255,.7)"; c.lineWidth = 1.2; c.beginPath(); c.moveTo(X(tc), 0); c.lineTo(X(tc), H - 18); c.stroke();
  }

  // ------------------------------------------------------------------ vue 3D
  function dessiner3d() {
    const [c, W, H] = preparerCanvas($("vue3d"));
    const tr = traces[actif];
    // translation : 10 unités par mètre (la boîte de 1,65 unité ≈ la breadboard de 16,5 cm), la vue recule pour tout montrer
    const UNITE = 10, pos = tr ? tr.m.p.map((x) => x.map((y) => y * UNITE)) : [[0, 0, 0]];
    let ext = 0; pos.forEach((x) => { ext = Math.max(ext, Math.abs(x[0]), Math.abs(x[1]), Math.abs(x[2])); });
    const ca = Math.cos(vueAz), sa = Math.sin(vueAz), ce = Math.cos(vueEl), se = Math.sin(vueEl), ech = Math.min(W, H) / Math.max(3.4, 2 * ext + 2.6);
    const P = ([x, y, z]) => {
      const x1 = ca * x + sa * y, y1 = -sa * x + ca * y;
      const prof = x1 * ce - z * se, haut = x1 * se + z * ce, k = 6 / (6 + prof);
      return [W / 2 - y1 * k * ech, H * 0.55 - haut * k * ech, prof];
    };
    const trait = (a, b, coul, ep = 1) => { const A = P(a), B = P(b); c.strokeStyle = coul; c.lineWidth = ep; c.beginPath(); c.moveTo(A[0], A[1]); c.lineTo(B[0], B[1]); c.stroke(); };
    // sol (sous le point le plus bas du déplacement) et « mur » devant (le plan du dessin des rotations)
    const zs = Math.min(-1, ...pos.map((x) => x[2] - 0.4)), gs = Math.ceil(Math.max(1.5, ext + 0.6) * 2) / 2;
    for (let i = -gs; i <= gs + 0.01; i += 0.5) { trait([i, -gs, zs], [i, gs, zs], "#1b1f2a"); trait([-gs, i, zs], [gs, i, zs], "#1b1f2a"); }
    c.fillStyle = "rgba(139,156,255,.05)"; c.beginPath();
    [[1.6, -1.2, -1], [1.6, 1.2, -1], [1.6, 1.2, 1.3], [1.6, -1.2, 1.3]].forEach((p, k) => { const q = P(p); k ? c.lineTo(q[0], q[1]) : c.moveTo(q[0], q[1]); });
    c.closePath(); c.fill();
    trait([0, 0, zs], [1.5, 0, zs], "rgba(139,156,255,.4)", 1.5);
    c.fillStyle = "#5d6578"; c.font = "11px system-ui"; const pd = P([1.55, 0, zs]); c.fillText("devant", pd[0] + 4, pd[1]);
    if (!tr) return;
    const k = indice(tr, tCour), L = 1.3;
    // traînées : la pointe (rotation + translation), le manche (translation seule) et le reflet de la direction sur le mur
    for (let j = 1; j <= k; j++) {
      const a = tr.Rs[j - 1], b = tr.Rs[j], oa = pos[j - 1], ob = pos[j];
      const pa = [a[0][0] * L + oa[0], a[1][0] * L + oa[1], a[2][0] * L + oa[2]], pb = [b[0][0] * L + ob[0], b[1][0] * L + ob[1], b[2][0] * L + ob[2]];
      c.globalAlpha = 0.25 + 0.75 * j / Math.max(1, k);
      trait(pa, pb, COUL[actif % COUL.length], 2.2);
      trait(oa, ob, "rgba(245,177,76,.8)", 1.4);
      if (a[0][0] > 0.2 && b[0][0] > 0.2) {      // direction de la pointe projetée sur le mur x = 1.6
        const da = [a[0][0], a[1][0], a[2][0]].map((x) => x * 1.6 / a[0][0]), db = [b[0][0], b[1][0], b[2][0]].map((x) => x * 1.6 / b[0][0]);
        trait(da, db, "rgba(139,156,255,.45)", 1.2);
      }
    }
    c.globalAlpha = 1;
    // baguette : boîte le long de X baguette, tournée puis déplacée, faces triées par profondeur
    const R = tr.Rs[k], o = pos[k], rot = (v) => [0, 1, 2].map((i) => R[i][0] * v[0] + R[i][1] * v[1] + R[i][2] * v[2] + o[i]);
    const X0 = -0.35, X1 = L, Yb = 0.06, Zb = 0.03;
    const v = [[X0, -Yb, -Zb], [X1, -Yb, -Zb], [X1, Yb, -Zb], [X0, Yb, -Zb], [X0, -Yb, Zb], [X1, -Yb, Zb], [X1, Yb, Zb], [X0, Yb, Zb]].map(rot);
    const faces = [{ i: [4, 5, 6, 7], coul: "#7b8cf5" }, { i: [0, 3, 2, 1], coul: "#2b3142" }, { i: [1, 2, 6, 5], coul: "#ff6b9a" },
                   { i: [0, 4, 7, 3], coul: "#353c50" }, { i: [3, 7, 6, 2], coul: "#3f475d" }, { i: [0, 1, 5, 4], coul: "#3a4155" }]
      .map((f) => ({ ...f, pts: f.i.map((j) => P(v[j])) })).map((f) => ({ ...f, prof: f.pts.reduce((s, p) => s + p[2], 0) / 4 }))
      .sort((a, b) => b.prof - a.prof);
    for (const f of faces) {
      c.fillStyle = f.coul; c.strokeStyle = "rgba(255,255,255,.08)"; c.beginPath();
      f.pts.forEach((p, j) => (j ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]))); c.closePath(); c.fill(); c.stroke();
    }
    const pt = P(rot([X1, 0, 0])); c.fillStyle = "#fff"; c.shadowColor = "#ff6b9a"; c.shadowBlur = 14;
    c.beginPath(); c.arc(pt[0], pt[1], 4, 0, 7); c.fill(); c.shadowBlur = 0;
  }

  (() => {
    const cv = $("vue3d"); let g = null;
    cv.addEventListener("pointerdown", (e) => { g = [e.clientX, e.clientY, vueAz, vueEl]; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointermove", (e) => { if (!g) return; vueAz = g[2] - (e.clientX - g[0]) * 0.01; vueEl = Math.max(-0.3, Math.min(1.4, g[3] + (e.clientY - g[1]) * 0.01)); sale = true; });
    cv.addEventListener("pointerup", () => { g = null; });
  })();

  // ------------------------------------------------------------------ boucle (rien n'est dessiné quand l'onglet est caché)
  function boucle(ts) {
    requestAnimationFrame(boucle);
    if (!estActif()) { dernier = null; sale = true; return; }
    const tr = traces[actif];
    if (tr) {
      const fin = tr.t[tr.t.length - 1];
      if (lecture && dernier !== null) {
        tCour = Math.min(fin, tCour + (ts - dernier) / 1000 * Number($("vitesse").value));
        if (tCour >= fin) { lecture = false; sale = true; $("jouer").textContent = "▶ Rejouer"; }
      }
      const tc = Math.min(tCour, fin);
      $("curseur").value = Math.round(tc / fin * 1000);
      $("temps").textContent = tc.toFixed(2).replace(".", ",") + " s";
    }
    dernier = ts;
    const dpr = devicePixelRatio || 1;
    const taille = ["vue2d", "vue3d", "vueT", "vue6"].map($).some((cv) => cv && (cv.width !== Math.round(cv.clientWidth * dpr) || cv.height !== Math.round(cv.clientHeight * dpr)));
    if (lecture || sale || taille) { dessiner2d(); dessiner3d(); dessiner6(); sale = false; }
  }
  requestAnimationFrame(boucle);

  return { charger, poser, vider, noms: () => fichiers.map((f) => f.nom), fichiers: () => [...fichiers], actif: () => traces[actif] || null };
}
