// Baguette magique : page locale. Aucune dépendance externe (fonctionne hors ligne).
"use strict";
const VERSION = "2026-12-11c";   // doit valoir VERSION de interface_web.py
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const COUL = ["#ff6b9a", "#3ecf8e", "#5cb8ff"];
const NOMS_A = ["ax", "ay", "az"], NOMS_G = ["gx", "gy", "gz"], NOMS_L = ["lx", "ly", "lz"];
const PAS_A = [0.5, 1, 2, 4, 8], PAS_G = [50, 125, 250, 500, 1000], PAS_L = [0.25, 0.5, 1, 2, 4, 8];
// Translations : accélération linéaire (gravité retirée avec l'orientation), repère affiché, en g. Rangée dans
// les voies 6, 7, 8 du flux : ce réglage d'affichage les lit telles quelles.
const REG_LIN = [[0, 0, 0], [1, 1, 1], [6, 7, 8]];

let ETAT = {}, CAL = null, occupe = false;
const refus = {};         // dernière mesure refusée par étape de calibration

// ---------------------------------------------------------------- utilitaires
async function api(url, corps) {
  const r = await fetch(url, corps === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
  const j = await r.json().catch(() => ({ erreur: `réponse illisible (${r.status})` }));
  if (!r.ok || j.erreur) throw new Error(j.erreur || r.status);
  return j;
}
function toast(m, niveau = "") {
  const t = $("#toast"); t.textContent = m; t.className = niveau; t.style.display = "block";
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.style.display = "none"), 7000);
}
async function essayer(fn) { try { return await fn(); } catch (e) { toast(e.message); } }
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const f = (x, d = 3) => (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(d);
const bandeau = (niv, titre, txt = "") => `<div class="bandeau ${niv}">${titre ? `<b>${esc(titre)}</b>` : ""}${esc(txt)}</div>`;

// ---------------------------------------------------------------- repère de la baguette
// Le MPU est soudé comme il se trouve : ses axes ne sont pas forcément ceux de la baguette (+X pointe,
// +Y gauche, +Z composants). REP.matrice (mesurée dans l'onglet Calibration) est une permutation signée :
// axe d de la baguette = sgn[d] × axe src[d] du capteur. Les données restent brutes partout ; seul
// l'affichage (courbes, tuiles, vue 3D) passe dans le repère de la baguette.
let REP = null, TR = { src: [0, 1, 2, 3, 4, 5], sgn: [1, 1, 1, 1, 1, 1], actif: false }, CALR = null;
function majRepere(rep) {
  if (rep !== undefined) REP = rep;
  const actif = !!REP && $("#affRep").checked, src = [0, 1, 2, 3, 4, 5], sgn = [1, 1, 1, 1, 1, 1];
  if (actif) for (const b of [0, 3]) for (let i = 0; i < 3; i++) {
    const ligne = REP.matrice[i], k = ligne.findIndex((v) => v !== 0);
    src[b + i] = b + k; sgn[b + i] = ligne[k];
  }
  const avant = TR.src.join() + TR.sgn.join();
  TR = { src, sgn, actif };
  // calibration exprimée dans le repère affiché, pour la vue 3D
  CALR = CAL ? {
    accel_offset_g: [0, 1, 2].map((d) => CAL.accel_offset_g[src[d]] * sgn[d]),
    accel_echelle: [0, 1, 2].map((d) => CAL.accel_echelle[src[d]]),
    gyro_biais_dps: [3, 4, 5].map((d) => CAL.gyro_biais_dps[src[d] - 3] * sgn[d]),
  } : null;
  if (avant !== src.join() + sgn.join()) Orientation.zero();
  $("#affRep").disabled = !REP;
  $("#repAff").textContent = !REP ? "repère pas encore mesuré (onglet Calibration)" : actif ? REP.lisible.join(" · ") : "axes bruts du capteur";
  $("#repExplication").textContent = actif
    ? "Repère de la baguette : +X vers la pointe, +Y à gauche, +Z côté composants. Pointe vers le plafond et immobile : ax ≈ +1 g. À plat composants en haut : az ≈ +1 g."
    : "Axes bruts du capteur (le MPU n'est pas forcément monté dans le sens de la baguette). Mesure le repère dans l'onglet Calibration pour afficher les axes de la baguette.";
}
const versRepere = (p) => [p[0], p[1], ...TR.src.map((s, d) => p[2 + s] * TR.sgn[d])];
$("#affRep").checked = localStorage.getItem("affRep") !== "0";
$("#affRep").onchange = () => { localStorage.setItem("affRep", $("#affRep").checked ? "1" : "0"); majRepere(); };

// ---------------------------------------------------------------- onglets et champs partagés
$$("nav button").forEach((b) => b.addEventListener("click", () => {
  $$("nav button").forEach((x) => x.classList.toggle("actif", x === b));
  $$(".onglet").forEach((o) => o.classList.toggle("actif", o.id === "o-" + b.dataset.o));
  b.blur();  // sinon Espace (enregistrer) recliquerait l'onglet
  if (b.dataset.o === "rejeu") essayer(chargerFichiers);   // les gestes enregistrés depuis la dernière visite
  if (b.dataset.o === "revue") essayer(chargerLots);
  if (b.dataset.o === "modele") TestModele.demarrer(); else TestModele.arreter();
}));
const allerA = (o) => $(`nav button[data-o="${o}"]`).click();
$$("[data-aller]").forEach((b) => (b.onclick = () => allerA(b.dataset.aller)));
// Ids de carte et de capteur : les mêmes dans Calibration et dans les réglages de la Collecte, gardés
// dans le profil du serveur (data/brut/oscar/profil.json)
const CLE_ID = { idCarte: "id_carte", idCapteur: "id_capteur" };
for (const cls of ["idCarte", "idCapteur"]) {
  $$("." + cls).forEach((i) => {
    i.addEventListener("input", () => {
      $$("." + cls).forEach((j) => j !== i && (j.value = i.value));
      if (cls === "idCapteur") essayer(chargerCal);
    });
    i.addEventListener("change", () => changerProfil({ [CLE_ID[cls]]: i.value.trim() }));
  });
}
function synchroniserIds() {
  if (!COL.profil) return;
  for (const cls of ["idCarte", "idCapteur"]) $$("." + cls).forEach((i) => { if (document.activeElement !== i) i.value = COL.profil[CLE_ID[cls]]; });
}

// ---------------------------------------------------------------- connexion et diagnostic
let PORTS = [];
async function rafraichirPorts() {
  PORTS = await api("/api/ports");
  const tous = $("#tousPorts").checked, avant = $("#ports").value;
  const vis = PORTS.filter((p) => tous || p.usb !== false || /ttyACM|ttyUSB|usbmodem|usbserial|COM/.test(p.port));
  $("#ports").innerHTML = vis.length
    ? vis.map((p) => `<option value="${esc(p.port)}">${esc(p.port)}${p.fabricant ? " · " + esc(p.fabricant.split(" (")[0]) : p.desc ? " · " + esc(p.desc) : ""}</option>`).join("")
    : "<option value=''>aucune carte détectée</option>";
  if (vis.some((p) => p.port === avant)) $("#ports").value = avant;
  if (!ETAT.connecte) await afficherDiag();
}
async function afficherDiag() {
  const d = await api("/api/diagnostic");
  const usb = PORTS.filter((p) => p.usb !== false);
  let h = usb.length
    ? bandeau("bon", `${usb.length} port${usb.length > 1 ? "s" : ""} USB trouvé${usb.length > 1 ? "s" : ""}`,
        usb.map((p) => `${p.port}${p.fabricant ? " (" + p.fabricant + ")" : ""}`).join(", ") + ". Choisis le port en haut à droite puis Connecter.")
    : "";
  for (const c of d.constats) if (c.niveau !== "info" || !usb.length) h += bandeau(c.niveau === "alerte" ? "alerte" : "info", c.titre, c.conseil);
  if (d.usb_vus.length) h += `<div class="faible" style="margin-top:8px">Puces USB vues par le système : ${d.usb_vus.map((v) => esc(v.nom + (v.produit ? " · " + v.produit : ""))).join(", ")}</div>`;
  $("#diag").innerHTML = h;
}
async function rafraichirEtat() {
  ETAT = await api("/api/etat");
  const perime = ETAT.version !== VERSION;
  $("#perime").style.display = perime ? "block" : "none";
  $("#perime").innerHTML = perime ? "⚠ Un <b>ancien serveur</b> de la page tourne encore : certaines fonctions manquent (dont la détection de la carte). "
    + "Ferme le terminal du serveur (Ctrl+C) puis relance <code>bash lancer_interface.sh</code>, et recharge la page." : "";
  $("#puce").classList.toggle("on", ETAT.connecte);
  $("#puceTxt").textContent = ETAT.connecte ? ETAT.port : "déconnectée";
  $("#puce").title = ETAT.connecte ? Object.entries(ETAT.cfg).map(([k, v]) => `${k}=${v}`).join("  ") : "";
  $("#connecter").textContent = ETAT.connecte ? "Déconnecter" : "Connecter";
  $("#connecter").classList.toggle("p", !ETAT.connecte);
  $("#ports").style.display = $("#rafraichir").style.display = ETAT.connecte ? "none" : "";
  $("#panneauConn").style.display = ETAT.connecte ? "none" : "";
  if (ETAT.connecte) {
    $$(".plA").forEach((e) => (e.textContent = ETAT.cfg.accel_range_g));
    $$(".plG").forEach((e) => (e.textContent = ETAT.cfg.gyro_range_dps));
  }
  $("#live").textContent = ETAT.live ? "■ Arrêter le flux" : "▶ Démarrer le flux";
  majBoutons();
}
$("#rafraichir").onclick = () => essayer(rafraichirPorts);
$("#tousPorts").onchange = () => essayer(rafraichirPorts);
$("#connecter").onclick = () => essayer(async () => {
  $("#connecter").disabled = true;
  try {
    if (ETAT.connecte) await api("/api/connexion", {});
    else {
      const port = $("#portLibre").value.trim() || $("#ports").value;
      if (!port) throw new Error("Aucune carte détectée : regarde le diagnostic sous la barre du haut.");
      $("#puceTxt").textContent = "connexion…";
      await api("/api/connexion", { port });
      await api("/api/live", { on: true });
      afficherCollecte(await api("/api/collecte"));
    }
  } finally {
    $("#connecter").disabled = false; await rafraichirEtat();
    if (!ETAT.connecte) await rafraichirPorts();
  }
});
$("#zero3d").onclick = () => Orientation.zero();
$("#dessinEffacer").onclick = () => DessinDirect.effacer();
$("#dessinDuree").onchange = (e) => DessinDirect.reglages({ duree: +e.target.value });
$("#dessinGarder").onchange = (e) => { DessinDirect.reglages({ garder: e.target.checked }); if (e.target.checked) DessinDirect.effacer(); };
Orientation.installerSouris($("#c3d"));
$("#live").onclick = () => essayer(async () => { await api("/api/live", { on: !ETAT.live }); await rafraichirEtat(); });

// ---------------------------------------------------------------- flux temps réel
// Tampon circulaire (aucune allocation par image) et défilement continu : le bord droit des
// courbes avance avec l'horloge à chaque image, au lieu de sauter d'un coup quand un paquet arrive.
const FREQ = 100;
const FLUX = (() => {
  const N = 4096, t = new Float64Array(N), v = [0, 1, 2, 3, 4, 5, 6, 7, 8].map(() => new Float32Array(N));   // 6 brutes + 3 linéaires
  let n = 0, fin = 0, decal = null;
  return {
    t, v,
    get n() { return n; },
    idx: (j) => (fin - 1 - j + N) % N,          // j = 0 : l'échantillon le plus récent
    ajouter(p, lin) {
      t[fin] = p[1];
      for (let k = 0; k < 6; k++) v[k][fin] = p[2 + k];
      for (let k = 0; k < 3; k++) v[6 + k][fin] = lin[k];
      fin = (fin + 1) % N; if (n < N) n++;
    },
    // Retard entre l'horodatage d'un échantillon (horloge du serveur, donc de ce PC) et sa réception
    recu(tEch) {
      const d = Date.now() / 1000 - tEch;
      decal = decal === null || Math.abs(d - decal) > 0.25 ? d : decal + (d - decal) * 0.05;
    },
    dernier: () => (n ? t[(fin - 1 + N) % N] : null),
    maintenant: () => Date.now() / 1000 - (decal ?? 0),
  };
})();
const MARGE_S = 0.04;  // on affiche le passé de 40 ms : absorbe l'irrégularité d'arrivée des paquets USB
let tDroite = null;    // instant (horloge des échantillons) affiché au bord droit des courbes

function ouvrirFlux() {
  const es = new EventSource("/api/flux?depuis=0");
  es.onmessage = (ev) => {
    const d = JSON.parse(ev.data);
    for (const p of d.p) {
      const lin = Orientation.pousser(versRepere(p), CALR);   // 3 translations (accélération sans gravité)
      DessinDirect.ajouter(p[1], Trajectoire.matrice(Orientation._etat().q));
      FLUX.ajouter(p, lin);
    }
    if (d.p.length) FLUX.recu(d.p[d.p.length - 1][1]);
    if (d.live !== ETAT.live) essayer(rafraichirEtat);
    if (d.msg && d.msg !== ouvrirFlux.msg) { ouvrirFlux.msg = d.msg; toast(d.msg); }
    if (d.enr) ENR = { t0: d.enr.t0, t1: d.enr.t0 + d.enr.n / FREQ };
  };
}

// Affichage : axe d affiché = (brut[src[d]] - off[d]) / ech[d]. Calibration (repère du capteur) puis
// passage au repère de la baguette (permutation signée, le signe est porté par ech).
function reglageAffichage() {
  const { src, sgn } = TR, cal = CAL && $("#affCal").checked;
  const off = cal ? [...CAL.accel_offset_g, ...CAL.gyro_biais_dps] : [0, 0, 0, 0, 0, 0];
  const ech = cal ? [...CAL.accel_echelle, 1, 1, 1] : [1, 1, 1, 1, 1, 1];
  return [src.map((s) => off[s]), src.map((s, d) => ech[s] * sgn[d]), src];
}

function echelleAuto(series, pas) {
  let m = 0;
  for (const s of series) for (const v of s) m = Math.max(m, Math.abs(v));
  return pas.find((p) => p >= m * 1.1) || pas[pas.length - 1];
}
function preparer(canvas) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
  if (!W || !H) return null;
  const lw = Math.round(W * dpr), lh = Math.round(H * dpr);
  if (canvas.width !== lw || canvas.height !== lh) { canvas.width = lw; canvas.height = lh; }
  const c = canvas.getContext("2d");
  c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
  return { c, W, H };
}
// Quadrillage et graduations ; renvoie la fonction valeur -> y
function grille(c, W, H, echelle, g) {
  const y = (v) => H / 2 - (v / echelle) * (H / 2 - 10);
  c.font = "11px ui-monospace, monospace"; c.lineWidth = 1;
  for (const v of [-echelle, -echelle / 2, 0, echelle / 2, echelle]) {
    c.strokeStyle = v === 0 ? "#333a4b" : "#232836"; c.beginPath(); c.moveTo(g, y(v)); c.lineTo(W, y(v)); c.stroke();
    c.fillStyle = "#5d6578"; c.fillText(String(v), 4, y(v) + 4);
  }
  return y;
}
function legende(c, W, noms) { noms.forEach((nm, k) => { c.fillStyle = COUL[k]; c.fillText(nm, W - 30 * (3 - k) - 4, 14); }); }

// Courbes figées (résultat d'un essai) : séries de valeurs régulièrement espacées
function tracer(canvas, series, echelle, noms, nVisible) {
  const d = preparer(canvas); if (!d) return;
  const { c, W, H } = d, g = 40, w = W - g - 8, y = grille(c, W, H, echelle, g);
  const n = nVisible || series[0].length;
  c.lineWidth = 1.6; c.lineJoin = "round";
  for (let k = 0; k < series.length; k++) {
    const s = series[k]; if (!s.length) continue;
    c.strokeStyle = COUL[k]; c.beginPath();
    s.forEach((v, i) => { const xx = g + (w * (i + n - s.length)) / (n - 1 || 1), yy = Math.max(2, Math.min(H - 2, y(v)));
      i ? c.lineTo(xx, yy) : c.moveTo(xx, yy); });
    c.stroke();
  }
  legende(c, W, noms);
}

// Courbes du flux : axes base..base+2 du tampon, sur [tR - duree, tR], lues directement dans le tampon.
// echelle : nombre, ou "auto" (choisie parmi pas). Les points plus récents que tR sont masqués par la découpe.
// opt.avant(c, g, w, H, t0, duree, y) dessine sous les courbes (fenêtre enregistrée, essai fantôme).
function tracerFlux(canvas, base, noms, echelle, pas, duree, tR, reg, opt = {}) {
  const d = preparer(canvas); if (!d) return;
  const { c, W, H } = d, g = 40, w = W - g - 8, t0 = tR - duree, [off, ech, src] = reg;
  let jFin = -1, m = 0;
  for (let j = 0; j < FLUX.n; j++) {
    const i = FLUX.idx(j), t = FLUX.t[i];
    jFin = j;
    if (t < t0) break;
    if (t <= tR) for (let k = base; k < base + 3; k++) m = Math.max(m, Math.abs((FLUX.v[src[k]][i] - off[k]) / ech[k]));
  }
  if (echelle === "auto") echelle = pas.find((p) => p >= m * 1.1) || pas[pas.length - 1];
  const y = grille(c, W, H, +echelle, g);
  c.save(); c.beginPath(); c.rect(g, 0, w, H); c.clip();
  if (opt.avant) opt.avant(c, g, w, H, t0, duree, y);
  c.lineWidth = 1.6; c.lineJoin = "round";
  for (let k = 0; k < 3; k++) {
    const a = FLUX.v[src[base + k]], o = off[base + k], e = ech[base + k];
    c.strokeStyle = COUL[k]; c.beginPath();
    let tPrec = Infinity;
    for (let j = 0; j <= jFin; j++) {
      const i = FLUX.idx(j), t = FLUX.t[i], xx = g + (w * (t - t0)) / duree, yy = Math.max(2, Math.min(H - 2, y((a[i] - o) / e)));
      if (tPrec - t > 0.1) c.moveTo(xx, yy); else c.lineTo(xx, yy);   // trou de plus de 100 ms : on ne relie pas
      tPrec = t;
    }
    c.stroke();
  }
  c.restore();
  legende(c, W, noms);
}

// Bord droit des courbes pour cette image : suit l'horloge, jamais au delà du dernier échantillon reçu,
// jamais en arrière (sauf saut de plus d'une seconde)
function majTDroite() {
  const der = FLUX.dernier();
  if (der === null) return null;
  const tR = Math.min(FLUX.maintenant() - MARGE_S, der);
  tDroite = tDroite !== null && tR < tDroite && tDroite - tR < 1 ? tDroite : tR;
  return tDroite;
}

// Tuiles « en direct », angles et fréquence : 10 fois par seconde suffit pour lire des chiffres
let TUILES = null, ANGLES = null;
function majTuiles(reg) {
  if (!TUILES) {
    const t = (nom, coul) => `<div class="tuile"><span>${coul ? `<i style="background:${coul}"></i>` : ""}${nom}</span><strong>·</strong></div>`;
    $("#tuiles").innerHTML = NOMS_A.map((nm, i) => t(nm + " · g", COUL[i])).join("")
      + NOMS_G.map((nm, i) => t(nm + " · °/s", COUL[i])).join("")
      + NOMS_L.map((nm, i) => t(nm + " · g", COUL[i])).join("") + t("|a| · g") + t("|lin| · g") + t("rotation · °/s");
    TUILES = $$("#tuiles strong");
    $("#angles").innerHTML = "<span>roulis <b></b></span><span>tangage <b></b></span><span>cap <b></b></span>";
    ANGLES = $$("#angles b");
  }
  const an = Orientation.angles();
  ANGLES[0].textContent = `${an.roulis.toFixed(0)}°`; ANGLES[1].textContent = `${(-an.tangage).toFixed(0)}°`; ANGLES[2].textContent = `${an.lacet.toFixed(0)}°`;
  const k = Math.min(20, FLUX.n);
  if (k) {
    const [off, ech, src] = reg, m = [0, 0, 0, 0, 0, 0];
    for (let j = 0; j < k; j++) { const i = FLUX.idx(j); for (let a = 0; a < 6; a++) m[a] += (FLUX.v[src[a]][i] - off[a]) / ech[a] / k; }
    for (let a = 0; a < 6; a++) TUILES[a].textContent = f(m[a], a < 3 ? 3 : 1);
    const l = [0, 0, 0];
    for (let j = 0; j < k; j++) { const i = FLUX.idx(j); for (let a = 0; a < 3; a++) l[a] += FLUX.v[6 + a][i] / k; }
    for (let a = 0; a < 3; a++) TUILES[6 + a].textContent = f(l[a], 3);
    TUILES[9].textContent = Math.hypot(m[0], m[1], m[2]).toFixed(3);
    TUILES[10].textContent = Math.hypot(l[0], l[1], l[2]).toFixed(3);
    TUILES[11].textContent = Math.hypot(m[3], m[4], m[5]).toFixed(1);
  }
  if (FLUX.n > 50 && ETAT.live) {
    const hz = 50 / (FLUX.t[FLUX.idx(0)] - FLUX.t[FLUX.idx(50)]);
    $("#freq").textContent = isFinite(hz) ? `${hz.toFixed(1)} Hz` : "";
  } else $("#freq").textContent = ETAT.connecte ? "flux arrêté" : "carte déconnectée";
}

let sigTemps = "", prochainesTuiles = 0;
function dessinerTempsReel(tR) {
  const reg = reglageAffichage(), n = +$("#fenetre").value, cA = $("#cA"), cG = $("#cG"), cL = $("#cL");
  // Rien n'a bougé (flux arrêté, mêmes réglages) : on ne redessine pas les courbes
  const sig = `${tR}|${n}|${$("#echA").value}|${$("#echG").value}|${$("#echL").value}|${reg[0]}|${reg[1]}|${reg[2]}|${cA.clientWidth}x${cA.clientHeight}|${cG.clientWidth}x${cG.clientHeight}|${cL.clientWidth}`;
  if (tR !== null && sig !== sigTemps) {
    sigTemps = sig;
    tracerFlux(cA, 0, NOMS_A, $("#echA").value, PAS_A, n / FREQ, tR, reg);
    tracerFlux(cL, 0, NOMS_L, $("#echL").value, PAS_L, n / FREQ, tR, REG_LIN);
    tracerFlux(cG, 3, NOMS_G, $("#echG").value, PAS_G, n / FREQ, tR, reg);
  }
  Orientation.dessiner($("#c3d"), COUL);
  DessinDirect.dessiner($("#cDessin"));
  const maint = performance.now();
  if (maint >= prochainesTuiles) { prochainesTuiles = maint + 100; majTuiles(reg); }
}

function boucleDessin() {
  requestAnimationFrame(boucleDessin);
  const tR = majTDroite();
  if ($("#o-temps").classList.contains("actif")) dessinerTempsReel(tR);
  else if ($("#o-collecte").classList.contains("actif") && typeof dessinerCollecte === "function") dessinerCollecte(tR);
}

// ---------------------------------------------------------------- calibration
const ETAPES = [{ code: "gyro", consigne: "Posée à plat, immobile, 3 s (biais gyro)" }];
const idCal = () => ({ id_carte: $("#cIdCarte").value.trim(), id_capteur: $("#cIdCapteur").value.trim() });

function afficherCal(cal) {
  CAL = cal; majRepere();
  $("#calAff").textContent = cal ? cal._fichier : "pas de calibration pour ce capteur";
  if (!cal) { $("#cRes").innerHTML = `<span class="doux">Aucune calibration enregistrée pour ce capteur.</span>`; return; }
  const aujourdhui = new Date().toISOString().slice(0, 10);
  $("#cRes").innerHTML = `
    <div class="ligne"><code>${esc(cal._fichier)}</code><span class="etiq acc">${esc(cal.methode_accel)}</span>
      <span class="etiq">axes du capteur</span></div>
    ${cal.date.slice(0, 10) !== aujourdhui ? bandeau("avert", "", "Pas faite aujourd'hui : refais au moins l'étape gyro.") : ""}
    <table style="margin-top:10px"><thead><tr><th></th><th>x</th><th>y</th><th>z</th></tr></thead><tbody>
      <tr><td class="doux">offset accel · g</td>${cal.accel_offset_g.map((v) => `<td>${f(v, 4)}</td>`).join("")}</tr>
      <tr><td class="doux">échelle accel</td>${cal.accel_echelle.map((v) => `<td>${v.toFixed(4)}</td>`).join("")}</tr>
      <tr><td class="doux">biais gyro · °/s</td>${cal.gyro_biais_dps.map((v) => `<td>${f(v, 3)}</td>`).join("")}</tr></tbody></table>
    <div class="faible" style="margin-top:10px">Norme corrigée par pose (doit valoir 1,000) :
      ${Object.entries(cal.norme_corrigee_g || {}).map(([k, v]) => `<code>${esc(k)} ${v.toFixed(3)}</code>`).join(" ")}</div>
    ${(cal.alertes || []).map((a) => bandeau("avert", "", a)).join("")}
    <div class="faible" style="margin-top:10px"><code>${esc(cal.formule)}</code></div>`;
}
async function chargerCal() {
  const r = await api("/api/calib?id_capteur=" + encodeURIComponent(idCal().id_capteur));
  afficherCal(r.active); majRepere(r.repere); afficherRepere(r.repere, r.atelier); afficherEtapes(r.atelier);
}
// Repère de la baguette : 2 poses, l'axe du capteur qui voit la gravité est reconnu
const refusRep = {};
function afficherRepere(rep, at) {
  $("#rActif").innerHTML = rep ? `<code>${esc(rep._fichier)}</code>` : "pas encore mesuré";
  $("#rPoses tbody").innerHTML = at.repere_poses.map((p) => {
    const m = at.poses_repere[p.code];
    const res = m ? `<span class="bon">✓</span> <span class="faible">gravité sur l'axe ${esc(m.axe)} du capteur (${Math.round(100 * m.confiance)} %)</span>`
      : refusRep[p.code] ? refusRep[p.code].map((x) => `<div class="alerte" style="font-size:12px">✗ ${esc(x)}</div>`).join("") : "";
    return `<tr><td class="pose" style="font:600 13px ui-monospace,monospace;color:var(--acc)">${p.code === "pointe_haut" ? "+X" : "+Z"}</td><td>${esc(p.consigne)}<div>${res}</div></td>
      <td style="text-align:right"><button class="b" data-pose="${esc(p.code)}">${m ? "Refaire" : "Mesurer"}</button></td></tr>`;
  }).join("");
  $$("#rPoses button").forEach((b) => (b.onclick = () => mesurerRepere(b.dataset.pose, b)));
  $("#rRes").innerHTML = rep ? bandeau("bon", "Repère actif", `${rep.lisible.join(" · ")} (poses inclinées de ${rep.inclinaison_deg.pointe_haut}° et ${rep.inclinaison_deg.a_plat}°). `
      + "Les courbes, les tuiles et la vue 3D sont maintenant dans les axes de la baguette.") : "";
  majBoutons();
}
async function mesurerRepere(pose, bouton) {
  if (occupe) return;
  occupe = true; majBoutons(); bouton.textContent = "Mesure…";
  try {
    const m = await api("/api/repere/mesure", { pose });
    if (m.acceptee) delete refusRep[pose]; else refusRep[pose] = m.problemes;
    const r = await api("/api/calib?id_capteur=" + encodeURIComponent(idCal().id_capteur));
    afficherRepere(r.repere, r.atelier); afficherEtapes(r.atelier);
    if (m.acceptee && Object.keys(r.atelier.poses_repere).length === 2) toast("Les deux poses sont bonnes : clique « Calculer et sauver le repère ».", "info");
  } catch (e) { toast(e.message); bouton.textContent = "Mesurer"; }
  finally { occupe = false; majBoutons(); }
}
$("#rCalculer").onclick = () => essayer(async () => {
  const rep = await api("/api/repere/calculer", idCal());
  await chargerCal();
  afficherCollecte(await api("/api/collecte"));
  toast(`Repère sauvé : ${rep.lisible.join(" · ")}`, "info");
});
$("#rEffacer").onclick = () => essayer(async () => { Object.keys(refusRep).forEach((k) => delete refusRep[k]); await api("/api/repere/effacer", {}); await chargerCal(); });

function afficherEtapes(at) {
  $("#cEtapes tbody").innerHTML = ETAPES.concat(at.positions).map((e) => {
    const m = at.mesures[e.code];
    const res = m
      ? `<span class="bon">✓</span> <span class="faible">${e.code === "gyro" ? `biais ${m.gyro_moy_dps.map((v) => f(v, 2)).join(" ")} °/s` : `${m.accel_moy_g.map((v) => f(v, 2)).join(" ")} g`}</span>`
      : refus[e.code] ? refus[e.code].map((p) => `<div class="alerte" style="font-size:12px">✗ ${esc(p)}</div>`).join("") : "";
    return `<tr><td class="pose">${esc(e.code)}</td><td>${esc(e.consigne)}${e.code !== "gyro" ? `<div class="faible">axe ${esc(e.code)} du capteur vers le haut${e.traduite ? "" : " (consigne valable si le MPU est monté comme le protocole ; mesure d'abord le repère)"}</div>` : ""}<div>${res}</div></td>
      <td style="text-align:right"><button class="b" data-etape="${esc(e.code)}">${m ? "Refaire" : "Mesurer"}</button></td></tr>`;
  }).join("");
  $$("#cEtapes button").forEach((b) => (b.onclick = () => mesurer(b.dataset.etape, b)));
  majBoutons();
}
async function mesurer(etape, bouton) {
  if (occupe) return;
  occupe = true; majBoutons(); bouton.textContent = "Mesure…";
  try {
    const m = await api("/api/calib/mesure", { etape });
    if (m.acceptee) { delete refus[etape]; if (m.code && m.code !== etape) toast(`Pose reconnue : ${m.code} (et non ${etape}). Rangée à sa place.`, "info"); }
    else refus[etape] = m.problemes;
    afficherEtapes((await api("/api/calib?id_capteur=" + encodeURIComponent(idCal().id_capteur))).atelier);
  } catch (e) { toast(e.message); bouton.textContent = "Mesurer"; }
  finally { occupe = false; majBoutons(); }
}
$("#cEffacer").onclick = () => essayer(async () => { Object.keys(refus).forEach((k) => delete refus[k]); afficherEtapes(await api("/api/calib/effacer", {})); });
$("#cCalculer").onclick = () => essayer(async () => {
  const methode = $$("input[name=meth]").find((r) => r.checked).value;
  afficherCal(await api("/api/calib/calculer", { ...idCal(), methode }));
  toast("Calibration sauvée : la collecte l'utilise dès le prochain essai.", "info");
});

// ---------------------------------------------------------------- collecte
// Un onglet par classe (objectif 200 fichiers) et un onglet Mélange. Scène : graphe en direct en fond
// (fenêtre enregistrée surlignée, dernier essai ok de la même classe en fantôme), geste et chrono par dessus.
// Un essai = préparation, 3 2 1, GO (2 s), revue. Série : N essais d'une classe. Batch mélangé : manches
// tirées au sort par le serveur. Niveaux = sessions S1 à S4 de 50 essais par classe (découpage train/test).
let ENR = null;              // fenêtre du dernier essai enregistré {t0, t1}, horloge des échantillons
const FANTOMES = {};         // dernier essai ok par classe : lignes [t_us, ax, ay, az, gx, gy, gz] (capteur)
const FANT_LIN = new WeakMap(); // lignes -> accélération sans gravité de cet essai (calculée une fois)
// 6 degrés de liberté d'un essai (lignes brutes) dans le repère affiché, avec la calibration et le repère actifs
function sixAxes(lignes) {
  return Mouvement.depuisLignes(lignes, CAL || null, TR.actif ? REP : null);   // calibrée si possible : moins de gravité résiduelle
}
function linFantome(lignes) {
  if (!FANT_LIN.has(lignes)) { try { FANT_LIN.set(lignes, sixAxes(lignes).m.linB); } catch { FANT_LIN.set(lignes, null); } }
  return FANT_LIN.get(lignes);
}
let gesteEnCours = null;     // classe de l'essai en cours (pour son fantôme)
let BATCH = null;            // {pause, stop, debut, durees} pendant un batch ou une série
let DECISION = null;         // ok / rate demandé au clavier ou au bouton pendant la revue
const SCENE = { phase: "", debut: 0, fin: 0, go: 0 };
const N_ESSAI = 200;         // échantillons par essai (2 s à 100 Hz, protocole)
let BILAN = null;            // état du dernier batch vu par le serveur (pour le message de fin)
let DERNIER = null;          // réponse du dernier essai (pour son fantôme une fois validé)
let COL = {};                // état de la collecte renvoyé par le serveur
let ONGLET = localStorage.getItem("ongletCollecte") || "melange";
let RECORD_AVANT = null;     // record au début de la série d'affilée en cours (pour l'annoncer une fois battu)
const PALIERS = [10, 25, 50, 75, 100, 125, 150, 175, 200];
const TEINTES = ["#8b9cff", "#3ecf8e", "#f5b14c", "#ff6b9a", "#5cb8ff", "#c084fc", "#2dd4bf", "#fb923c"];
const teinte = (c) => TEINTES[Math.max(0, (COL.classes || []).indexOf(c)) % TEINTES.length];
const dormir = (ms) => new Promise((r) => setTimeout(r, ms));
const reglage = (id, defaut) => { const el = $("#" + id), v = parseFloat(el.value), min = parseFloat(el.min) || 0;
  return isFinite(v) && v > 0 ? Math.max(v, min) : defaut; };   // jamais sous le min du champ : le temps de revenir immobile
// Rythme entre deux prises : préparation (retour à la pose neutre, immobile), durée de chaque chiffre du 3 2 1, revue.
// Le contrôle « départ pas immobile » regarde les 200 ms après GO : en dessous d'environ 1,5 s de préparation
// plus décompte, le bras n'a plus le temps de s'arrêter.
const RYTHMES = { eclair: [0.5, 0.3, 0.5], rapide: [0.8, 0.35, 0.8], normal: [1, 0.5, 1.2], calme: [1.5, 0.6, 1.5] };
function appliquerRythme() {
  const r = RYTHMES[$("#bRythme").value];
  if (!r) return;
  ["bPrepa", "bDecompte", "bRevue"].forEach((id, k) => { $("#" + id).value = r[k]; localStorage.setItem(id, r[k]); });
}
const mmss = (s) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const somme = (o) => Object.values(o || {}).reduce((a, b) => a + b, 0);

for (const id of ["bParClasse", "bManches", "bPrepa", "bDecompte", "bRevue", "sFondMode", "bSerieN", "bRythme"]) {
  const el = $("#" + id), v = localStorage.getItem(id);
  if (v !== null) el.value = v;
  el.addEventListener("change", () => {
    localStorage.setItem(id, el.value);
    if (id === "bRythme") appliquerRythme();
    else if (["bPrepa", "bDecompte", "bRevue"].includes(id)) { $("#bRythme").value = "perso"; localStorage.setItem("bRythme", "perso"); }
    majPlan(); majBoutons();
  });
}
if (localStorage.getItem("bRythme") === null) appliquerRythme();   // première visite de cette version : rapide
$("#bSons").checked = localStorage.getItem("bSons") !== "0";
$("#bSons").onchange = () => localStorage.setItem("bSons", $("#bSons").checked ? "1" : "0");
$("#kRegl").onclick = () => { $("#kReglages").hidden = !$("#kReglages").hidden; };

function phase(nom, ms = 0, chrono = "", consigne) {
  Object.assign(SCENE, { phase: nom, debut: performance.now(), fin: performance.now() + ms });
  $("#sScene").dataset.phase = nom;
  $("#sChrono").textContent = chrono;
  if (consigne !== undefined) $("#sConsigne").textContent = consigne;
}
// Attend ms ; rend false tout de suite si le batch est mis en pause ou arrêté
async function attendre(ms) {
  const fin = performance.now() + ms;
  while (performance.now() < fin) {
    if (BATCH && (BATCH.pause || BATCH.stop)) return false;
    await dormir(Math.min(40, fin - performance.now()));
  }
  return true;
}

// ---- sons (Web Audio, rien à télécharger) : on peut faire le geste sans regarder l'écran
let AUDIO = null;
function bip(freq, ms = 90, vol = 0.15, retard = 0) {
  if (!$("#bSons").checked) return;
  try {
    AUDIO = AUDIO || new AudioContext();
    if (AUDIO.state === "suspended") AUDIO.resume();
    const o = AUDIO.createOscillator(), g = AUDIO.createGain(), t = AUDIO.currentTime + retard;
    o.type = "triangle"; o.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, AUDIO.currentTime); g.gain.setValueAtTime(vol, t); g.gain.exponentialRampToValueAtTime(0.0001, t + ms / 1000);
    o.connect(g).connect(AUDIO.destination); o.start(t); o.stop(t + ms / 1000 + 0.02);
  } catch { /* pas de son : tant pis */ }
}
const JINGLES = [[], [784, 988, 1175], [659, 784, 988, 1319], [523, 659, 784, 1047, 1319, 1568]];
function jingle(force) { JINGLES[force].forEach((f, i) => bip(f, i === JINGLES[force].length - 1 ? 320 : 120, 0.14, i * 0.11)); }

// ---- confettis (canvas plein écran, seulement pendant l'animation)
const Confettis = (() => {
  let parts = [], actif = false;
  const cv = $("#confettis"), COULS = ["#8b9cff", "#3ecf8e", "#f5b14c", "#ff6b9a", "#5cb8ff", "#c084fc", "#ffffff"];
  function lancer(force) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const r = $("#sScene").getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height * 0.45;
    for (let i = 0; i < [0, 70, 150, 280][force]; i++) {
      parts.push({ x, y, vx: (Math.random() - 0.5) * (8 + 6 * force), vy: -4 - Math.random() * (8 + 3 * force), a: Math.random() * 6,
                   va: (Math.random() - 0.5) * 0.4, w: 5 + Math.random() * 6, h: 8 + Math.random() * 8,
                   c: COULS[i % COULS.length], vie: 1 });
    }
    if (!actif) { actif = true; requestAnimationFrame(pas); }
  }
  function pas() {
    const dpr = window.devicePixelRatio || 1, W = innerWidth, H = innerHeight;
    if (cv.width !== W * dpr || cv.height !== H * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
    const c = cv.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, W, H);
    parts = parts.filter((p) => p.vie > 0 && p.y < H + 30);
    for (const p of parts) {
      p.vy += 0.32; p.vx *= 0.99; p.x += p.vx; p.y += p.vy; p.a += p.va; p.vie -= 0.007;
      c.save(); c.globalAlpha = Math.min(1, p.vie * 2); c.translate(p.x, p.y); c.rotate(p.a);
      c.fillStyle = p.c; c.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.a * 2))); c.restore();
    }
    if (parts.length) requestAnimationFrame(pas); else { actif = false; c.clearRect(0, 0, W, H); }
  }
  return { lancer };
})();
function annonce(txt, ms = 1900) {
  const el = $("#sPalier");
  el.textContent = txt; el.classList.add("vu");
  clearTimeout(annonce.h); annonce.h = setTimeout(() => el.classList.remove("vu"), ms);
}
function pop(id) { const el = $(id); el.classList.remove("pop"); void el.offsetWidth; el.classList.add("pop"); }

// Après un ok : paliers (10, 25, 50... par classe), niveau débloqué, séries d'affilée, record battu
function celebrer(avant, e) {
  const r = e.resultat;
  if (!r) return;
  if (r.statut !== "ok") { bip(220, 180, 0.1); return; }
  if (e.serie === 1) RECORD_AVANT = avant.record || 0;
  const c = r.classe, n0 = (avant.compte || {})[c] ?? 0, n1 = e.compte[c], msgs = [];
  let force = 0;
  if (e.n_session > (avant.n_session || e.n_session)) { msgs.push(`🏆 Niveau ${e.n_session} débloqué !`); force = 3; }
  const p = PALIERS.find((x) => n0 < x && n1 >= x);
  if (p) { msgs.push(p >= e.objectif ? `🏆 ${p} ${c} : objectif atteint !` : `🎉 ${p} ${c} !`); force = Math.max(force, p >= e.objectif ? 3 : p >= 100 ? 2 : 1); }
  if ([10, 25, 50, 100, 150, 200].includes(e.serie)) { msgs.push(`🔥 ${e.serie} d'affilée !`); force = Math.max(force, e.serie >= 50 ? 2 : 1); }
  else if (RECORD_AVANT >= 5 && e.serie === RECORD_AVANT + 1) { msgs.push("🏅 nouveau record d'affilée !"); force = Math.max(force, 1); }
  if (avant.serie !== e.serie) pop("#kSerie");
  if (msgs.length) { annonce(msgs.join("   ")); Confettis.lancer(force); jingle(force); }
  else bip(1175, 60, 0.07);
}

// ---- affichage
function anneau(p, taille, coul, ep, ticks = false) {
  const r = (taille - ep) / 2, C = 2 * Math.PI * r, m = taille / 2;
  const t = ticks ? [0, 1, 2, 3].map((i) => {
    const a = (i * Math.PI) / 2 - Math.PI / 2, x1 = m + Math.cos(a) * (r - ep / 2 - 1), y1 = m + Math.sin(a) * (r - ep / 2 - 1),
      x2 = m + Math.cos(a) * (r + ep / 2 + 1), y2 = m + Math.sin(a) * (r + ep / 2 + 1);
    return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--fond)" stroke-width="2"/>`;
  }).join("") : "";
  return `<svg class="anneau" width="${taille}" height="${taille}" viewBox="0 0 ${taille} ${taille}">
    <circle cx="${m}" cy="${m}" r="${r}" fill="none" stroke="#262b38" stroke-width="${ep}"/>
    ${p > 0 ? `<circle cx="${m}" cy="${m}" r="${r}" fill="none" stroke="${coul}" stroke-width="${ep}" stroke-linecap="round"
      stroke-dasharray="${C * Math.min(1, p)} ${C}" transform="rotate(-90 ${m} ${m})"/>` : ""}${t}</svg>`;
}
const ongletsListe = () => ["melange", ...(COL.classes || [])];
function choisirOnglet(o) {
  if (BATCH || occupe || COL.attente || !ongletsListe().includes(o)) return;
  ONGLET = o; localStorage.setItem("ongletCollecte", o);
  afficherCollecte(COL);
  if (o !== "melange" && !FANTOMES[o]) essayer(async () => { const x = await api("/api/exemple?classe=" + encodeURIComponent(o)); if (x.lignes) FANTOMES[o] = x.lignes; });
}

function majBoutons() {
  const e = COL, libre = ETAT.connecte && e.pret && !e.attente && !occupe && !BATCH;
  const cl = ONGLET !== "melange" ? ONGLET : null;
  const reste = cl ? (e.reste_session || {})[cl] : somme(e.reste_session);
  $("#sEnr").disabled = !libre || e.pause_restante > 0 || !reste;
  $("#bLancer").disabled = !libre || !reste;
  $("#bLancer").textContent = cl ? `▶ Série de ${Math.min(+$("#bSerieN").value || 10, reste || 0) || $("#bSerieN").value} ${cl}` : "▶ Lancer un batch mélangé";
  $("#bPause").style.display = $("#bStop").style.display = BATCH ? "" : "none";
  $("#bPause").textContent = BATCH && BATCH.pause ? "▶ Reprendre" : "⏸ Pause";
  $("#bLancer").style.display = BATCH ? "none" : "";
  $("#bOptSerie").style.display = cl && !BATCH ? "" : "none";
  $("#bOptMelange").style.display = !cl && !BATCH ? "" : "none";
  $("#sAnnuler").disabled = !e.peut_annuler || !!e.attente || occupe || (!!BATCH && !BATCH.pause);
  $$(".ong-c").forEach((b) => (b.disabled = !!BATCH || occupe || !!e.attente));
  $$("#cEtapes button, #rPoses button").forEach((b) => (b.disabled = !ETAT.connecte || occupe || !!BATCH));
}

function afficherCollecte(e) {
  COL = e;
  if (e.batch) BILAN = e.batch;
  if (!e.classes) { majBoutons(); return; }
  if (ONGLET !== "melange" && !e.classes.includes(ONGLET)) ONGLET = "melange";
  const k = e.n_session, total = somme(e.compte), cl = ONGLET !== "melange" ? ONGLET : null;
  // en-tête
  $("#kNiv").textContent = k;
  $("#kNivTitre").textContent = `Niveau ${k} sur ${e.n_sessions} · session ${e.session}`;
  const manque = somme(e.reste_session);
  $("#kNivTxt").textContent = total >= e.objectif * e.classes.length ? "Tout est enregistré. Bravo !"
    : k < e.n_sessions ? `encore ${manque} essais (${e.par_session} par classe) pour débloquer le niveau ${k + 1}`
    : `dernier niveau : ${manque} essais pour finir les ${e.objectif} par classe`;
  $("#kSerie").textContent = e.serie; $("#kRecord").textContent = e.record;
  $("#kJour").textContent = somme(e.jour); $("#kTotal").textContent = total;
  // onglets
  const ong = (o, nom, n, obj, coul, fini, cle) => `<button class="ong-c ${o === ONGLET ? "actif" : ""} ${fini ? "fini" : ""}" data-o="${esc(o)}" style="--c:${coul}">
      ${anneau(n / obj, 34, coul, 5)}<span><span class="nom">${nom}<span class="cle">${cle}</span></span><span class="cpt">${fini ? "✓ " : ""}${n}/${obj}</span></span></button>`;
  $("#kOnglets").innerHTML = ong("melange", "🎲 Mélange", total, e.objectif * e.classes.length, "#c084fc", false, 0)
    + e.classes.map((c, i) => ong(c, esc(c), e.compte[c], e.objectif, teinte(c), !e.reste_session[c], i + 1 <= 9 ? i + 1 : "")).join("");
  $$(".ong-c").forEach((b) => (b.onclick = () => { choisirOnglet(b.dataset.o); b.blur(); }));
  // alertes : calibration, repère
  const rep = e.orientation;
  $("#sAlertes").innerHTML = (rep ? bandeau("bon", "", `Repère de la baguette : ${rep.lisible.join(" · ")}. Les CSV restent bruts (axes du capteur), le repère est copié à côté.`) : "")
    + e.alertes.map((a) => bandeau("avert", "", a)).join("");
  // carte de progression
  if (cl) {
    const n = e.compte[cl], prochain = PALIERS.find((x) => x > n);
    $("#kFocusTitre").innerHTML = `<span style="color:${teinte(cl)}">${esc(cl)}</span>`;
    $("#kFocus").innerHTML = `<div class="focus">${anneau(n / e.objectif, 150, teinte(cl), 13, true)}<div class="focus-centre"><b>${n}</b><span>sur ${e.objectif} fichiers</span></div></div>`
      + niveaux(n, e) + `<div class="doux" style="text-align:center">${prochain ? `Prochain palier : <b>${prochain}</b> (encore ${prochain - n})` : "🏆 Objectif atteint"}</div>`
      + `<div class="faible" style="text-align:center;margin-top:4px">aujourd'hui ${e.jour[cl]} ok · ${e.rates_jour[cl]} ratés · ${e.reste_session[cl] ? `${e.reste_session[cl]} à faire au niveau ${k}` : `niveau ${k} fini pour ${esc(cl)}`}</div>`;
  } else {
    const obj = e.objectif * e.classes.length;
    $("#kFocusTitre").textContent = "Toutes les classes";
    $("#kFocus").innerHTML = `<div class="focus">${anneau(total / obj, 150, "#c084fc", 13, true)}<div class="focus-centre"><b>${total}</b><span>sur ${obj}</span></div></div>`
      + `<div class="liste-cl">${e.classes.map((c) => `<span style="color:${teinte(c)};font-weight:600">${esc(c)}</span>
          <div class="barre"><i style="width:${(100 * e.compte[c]) / e.objectif}%;background:${teinte(c)}"></i></div>
          <span class="faible">${e.compte[c]}${e.reste_session[c] ? "" : " ✓"}</span>`).join("")}</div>
        <p class="faible" style="margin:12px 0 0">Le mélange tire l'ordre au sort : c'est le mode à privilégier, pour que chaque niveau (session) contienne toutes les classes enregistrées dans les mêmes conditions.</p>`;
  }
  // scène au repos
  const b = BATCH && e.batch;
  if (b) $("#sPropInfo").innerHTML = b.mode === "serie" ? `série : ${Math.min(b.ok + 1, b.total)} sur ${b.total}` : `batch : ${Math.min(b.ok + 1, b.total)} sur ${b.total} · geste tiré au sort`;
  if (!["prepa", "decompte", "capture", "revue", "pause"].includes(SCENE.phase)) {
    const g = BATCH ? e.propose : cl;
    $("#sGeste").textContent = g ? g.toUpperCase() : "🎲 MÉLANGE";
    $("#sGeste").style.color = g ? teinte(g) : "";
    if (!b) $("#sPropInfo").innerHTML = !e.pret ? "connecte la carte pour commencer"
      : cl ? (e.reste_session[cl] ? `niveau ${k} : ${Math.min(e.par_session, e.compte[cl] - e.par_session * (k - 1))}/${e.par_session} · Espace pour la série`
                                   : `<span class="bon">✓ niveau ${k} fini pour ${esc(cl)}</span> · passe au Mélange pour le reste`)
      : "ordre tiré au sort · Espace pour lancer le batch";
  }
  const p = $("#sPause");
  if (e.pause_restante > 0 && !BATCH) {
    p.style.display = "block";
    p.innerHTML = `Pause du protocole entre blocs de ${e.taille_bloc} : <b style="display:inline">${e.pause_restante} s</b>, secoue le bras. <button class="b fant" id="passer">passer</button>`;
    $("#passer").onclick = () => essayer(async () => afficherCollecte(await api("/api/pause/passer", {})));
  } else p.style.display = "none";
  $("#sDerniers").innerHTML = e.derniers.length ? "Derniers fichiers (clic : voir le dessin) : " + e.derniers.slice(0, 3)
    .map((r) => `<button class="lien-rejeu" data-c="${esc(r.classe)}" data-f="${esc(r.fichier)}" title="rejouer en dessin"><code>${esc(r.fichier)}</code></button>`).join(" ") : "";
  $$("#sDerniers .lien-rejeu").forEach((b) => (b.onclick = () => essayer(() => voirEnRejeu(b.dataset.c, [b.dataset.f]))));
  // réglages
  $("#pPersonne").value = e.profil.personne;
  for (const [id, k2] of [["pMain", "main"], ["pSupport", "support"], ["pIdCarte", "id_carte"], ["pIdCapteur", "id_capteur"]])
    if (document.activeElement !== $("#" + id)) $("#" + id).value = e.profil[k2];
  $("#pDossier").innerHTML = `Fichiers : <code>${esc(e.dossier)}/&lt;classe&gt;/${esc(e.profil.personne)}_&lt;classe&gt;_001.csv</code>, un par mouvement réussi. Les ratés vont dans <code>data/rejets</code>.`;
  afficherClasses();
  majBoutons(); majPlan();
  rouvrirAttente();
}
// Un essai attend ok / raté côté serveur mais la page ne l'affiche pas (page rechargée, batch arrêté
// pendant la revue...) : sans ça, tous les boutons restent grisés et plus rien ne s'enregistre.
let rouvertureEnCours = false;
async function rouvrirAttente() {
  const a = COL.attente;
  if (!a || BATCH || occupe || rouvertureEnCours) return;
  if (DERNIER && DERNIER.fichier === a.fichier && DERNIER.horodatage === a.horodatage
      && $("#sRes").style.display === "block") return;
  rouvertureEnCours = true;
  try {
    const r = await api("/api/attente");
    if (!r.fichier || !COL.attente || COL.attente.horodatage !== r.horodatage) return;
    DERNIER = r; afficherResultat(r);
    phase("revue", 0, "?", "Essai en attente : Entrée = ok · X = raté");
  } catch (e) { toast(e.message); }
  finally { rouvertureEnCours = false; }
}
// 4 niveaux de 50 : barres S1 à S4 pour une classe
function niveaux(n, e) {
  return `<div class="niveaux">${Array.from({ length: e.n_sessions }, (_, i) => {
    const v = Math.max(0, Math.min(e.par_session, n - e.par_session * i)), cour = i + 1 === e.n_session;
    return `<div class="niv ${cour ? "courant" : ""} ${i + 1 > e.n_session ? "ferme" : ""}"><div class="barre"><i style="width:${(100 * v) / e.par_session}%"></i></div>${i + 1 > e.n_session ? "🔒 " : ""}S${i + 1} ${v}/${e.par_session}</div>`;
  }).join("")}</div>`;
}

// Classes : étiquettes, ajout et retrait (dans les réglages)
function nettoyerCode(t) {
  return t.trim().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9_]/g, "_");
}
function afficherClasses() {
  const cl = COL.classes || [];
  const sig = cl.join(",");
  if (afficherClasses.sig === sig) return;
  afficherClasses.sig = sig;
  $("#chips").innerHTML = cl.map((c) => `<span class="chip" style="border-color:${teinte(c)}55">${esc(c)}<button title="retirer (les fichiers restent sur le disque)" data-c="${esc(c)}">×</button></span>`).join("")
    + `<input id="nouvelleClasse" placeholder="+ ajouter une classe">`;
  $$("#chips button").forEach((b) => (b.onclick = () => changerProfil({ classes: cl.filter((c) => c !== b.dataset.c) })));
  $("#nouvelleClasse").onkeydown = (ev) => {
    if (ev.key !== "Enter") return;
    const c = nettoyerCode(ev.target.value);
    if (c && !cl.includes(c)) changerProfil({ classes: [...cl, c] });
  };
}
function changerProfil(d) {
  if (BATCH) return toast("Arrête d'abord le batch.");
  essayer(async () => { afficherCollecte(await api("/api/collecte/profil", d)); if ("id_capteur" in d) await chargerCal(); });
}
$("#pMain").onchange = () => changerProfil({ main: $("#pMain").value });
$("#pSupport").onchange = () => changerProfil({ support: $("#pSupport").value });

// Durée d'un essai (s) selon le rythme choisi, et texte du plan sous le bouton
const dureeEssai = () => reglage("bPrepa", 0.8) + 3 * reglage("bDecompte", 0.35) + N_ESSAI / FREQ + reglage("bRevue", 0.8) + 0.4;
function majPlan() {
  const e = COL;
  if (!e.classes) return;
  let tot;
  if (ONGLET === "melange") {
    const par = reglage("bParClasse", 5), m = reglage("bManches", 4);
    tot = e.classes.reduce((a, c) => a + Math.min(par * m, e.reste_session[c]), 0);
  } else tot = Math.min(+$("#bSerieN").value || 10, e.reste_session[ONGLET] || 0);
  const pauses = Math.max(0, Math.ceil(tot / (e.taille_bloc || 10)) - 1) * (e.pause_bloc_s || 30);
  $("#bPlan").textContent = tot ? `${tot} essais ok, environ ${Math.max(1, Math.round((tot * dureeEssai() + pauses) / 60))} min pauses comprises`
    : ONGLET === "melange" ? "niveau complet" : "rien à faire pour cette classe à ce niveau";
}

// ---- un essai
function afficherResultat(r) {
  $("#sRes").style.display = "block"; $("#sResVide").style.display = "none";
  $("#sResInfo").innerHTML = `<span style="color:${teinte(r.classe)}">${esc(r.classe)}</span> · ${esc(r.session)}`;
  const [off, ech, src] = reglageAffichage();
  const sg = [3, 4, 5].map((d) => r.lignes.map((l) => (l[1 + src[d]] - off[d]) / ech[d]));
  tracer($("#cEssai"), sg, echelleAuto(sg, PAS_G), NOMS_G, N_ESSAI);
  try {
    const { m } = sixAxes(r.lignes), sl = [0, 1, 2].map((k) => m.linB.map((v) => v[k]));
    tracer($("#cEssaiL"), sl, echelleAuto(sl, PAS_L), NOMS_L, N_ESSAI);
    const v = (x) => String(x).replace(".", ",");
    $("#sMesures").innerHTML = m.vide ? `<span style="color:var(--ko)">Aucun mouvement : ni rotation ni translation.</span>`
      : `rotation max <b>${v(m.rotMax.toFixed(0))} °/s</b> · translation max <b>${v(m.linMax.toFixed(2))} g</b> · mouvement de ${v(m.debut.toFixed(2))} à ${v(m.fin.toFixed(2))} s`
        + `${m.termine ? "" : ` <span style="color:var(--att)">(pas fini à 2 s)</span>`} · déplacement estimé ~${m.depMax.toFixed(0)} cm <span class="faible">(indicatif)</span>`;
  } catch (e) { $("#sMesures").textContent = ""; }
  const avert = r.avertissements || [], bloq = r.alertes.filter((a) => !avert.includes(a));   // tri fait par le serveur
  $("#sResTxt").innerHTML = `<div class="ligne" style="justify-content:center"><span class="faible">si ok →</span><code>${esc(r.fichier)}</code>`
    + (r.alertes.length ? "" : `<span class="bon">contrôles ok</span>`) + "</div>"
    + bloq.map((a) => bandeau("alerte", "", a + " (raté conseillé)")).join("")
    + avert.map((a) => bandeau("avert", "", a)).join("");
}
// Préparation, 3 2 1, GO puis 2 s enregistrées. Rend la réponse du serveur, ou null si le batch
// a été mis en pause ou arrêté avant le GO (rien n'est enregistré dans ce cas).
async function unEssai(geste) {
  gesteEnCours = geste;
  $("#sGeste").textContent = geste.toUpperCase(); $("#sGeste").style.color = teinte(geste);
  const prepa = reglage("bPrepa", 0.8) * 1000, dec = reglage("bDecompte", 0.35) * 1000;
  phase("prepa", prepa, "", "Pose neutre : coude à 90°, baguette horizontale devant toi, composants en haut, immobile");
  if (!(await attendre(prepa))) return null;
  for (const n of [3, 2, 1]) {
    phase("decompte", dec, String(n)); bip(523, 70, 0.12);
    if (!(await attendre(dec))) return null;
  }
  phase("capture", N_ESSAI * 10, "GO", "Fais le geste"); SCENE.go = Date.now() / 1000; bip(1046, 160, 0.2);
  try {
    return await api("/api/essai", { geste });
  } finally {
    bip(784, 60, 0.12); bip(784, 60, 0.12, 0.11);
  }
}
async function decider(statut) {
  if (!COL.attente) return;
  await essayer(async () => {
    const a = COL.attente, avant = COL;
    const e = await api("/api/statut", { statut });
    if (statut === "ok" && a && DERNIER && DERNIER.fichier === a.fichier) FANTOMES[a.classe] = DERNIER.lignes;
    afficherCollecte(e);
    celebrer(avant, e);
    if (!BATCH) { phase(""); afficherCollecte(COL); }
  });
}
async function essaiManuel() {
  if ($("#sEnr").disabled) return;
  let g = ONGLET;
  if (g === "melange") {
    const dispo = COL.classes.filter((c) => COL.reste_session[c] > 0);
    g = dispo[Math.floor(Math.random() * dispo.length)];
  }
  AUDIO = AUDIO || ($("#bSons").checked ? new AudioContext() : null);
  occupe = true; majBoutons();
  try {
    if (!ETAT.live) { await api("/api/live", { on: true }); await rafraichirEtat(); }
    const r = await unEssai(g);
    DERNIER = r; afficherResultat(r);
    afficherCollecte(await api("/api/collecte"));
    phase("revue", 0, "?", "Entrée = ok · X = raté");
  } catch (e) { phase(""); toast(e.message); }
  finally { occupe = false; majBoutons(); }
}
$("#sAnnuler").onclick = () => essayer(async () => {
  const e = await api("/api/annuler", {});
  afficherCollecte(e);
  bip(330, 140, 0.1);
  annonce(`↶ ${e.annule} annulé`, 1500);
  toast(`${e.annule} est parti dans data/rejets ; son numéro sera repris par le prochain essai ok.`, "info");
});

// ---- batch et série
// Revue après un essai : sans alerte bloquante il est validé seul, sinon marqué raté seul (il sera
// refait plus loin dans la manche). Entrée / X tranchent tout de suite ; en pause, on attend la décision.
async function revue(r) {
  const defaut = r.bloquant ? "rate" : "ok", ms = reglage("bRevue", 0.8) * 1000;
  DECISION = null;
  phase("revue", ms, defaut === "ok" ? "✓" : "✗",
    defaut === "ok" ? "validé tout seul · X si le geste était raté" : "raté tout seul (alerte qualité) · Entrée pour le garder quand même");
  const fin = performance.now() + ms;
  while (performance.now() < fin || (BATCH.pause && !BATCH.stop)) {
    if (DECISION) return DECISION;
    if (BATCH.stop) return null;
    await dormir(40);
  }
  return DECISION || defaut;
}
async function pauseProtocole() {
  const fin = Date.now() + COL.pause_restante * 1000;
  bip(392, 250, 0.15);
  phase("pause", COL.pause_restante * 1000, "", `Pause du protocole : secoue le bras, détends la main. Prochain geste : ${(COL.propose || "").toUpperCase()}`);
  while (!BATCH.stop && COL.pause_restante > 0) {
    const reste = (fin - Date.now()) / 1000;
    $("#sChrono").textContent = `${Math.max(0, Math.ceil(reste))} s`;
    if (reste <= 0) afficherCollecte(await api("/api/collecte"));
    await dormir(200);
  }
}
async function lancerBatch() {
  if (BATCH || $("#bLancer").disabled) return;
  AUDIO = AUDIO || ($("#bSons").checked ? new AudioContext() : null);   // le clic autorise le son
  if (!ETAT.live) { await api("/api/live", { on: true }); await rafraichirEtat(); }   // le graphe de fond a besoin du flux
  const corps = ONGLET === "melange" ? { par_classe: reglage("bParClasse", 5), manches: reglage("bManches", 4) }
    : { classe: ONGLET, n: +$("#bSerieN").value || 10 };
  afficherCollecte(await api("/api/batch", corps));
  BATCH = { pause: false, stop: false, debut: Date.now(), durees: [] };
  BILAN = COL.batch;
  $("#bProgres").style.display = "block";
  majBoutons();
  try {
    while (!BATCH.stop) {
      const s = COL;
      if (!s.batch || s.batch.fini || !s.propose) break;
      if (s.pause_restante > 0) { await pauseProtocole(); continue; }
      if (BATCH.pause) {
        phase("attente", 0, "⏸", "En pause · Espace pour reprendre");
        while (BATCH.pause && !BATCH.stop) await dormir(100);
        continue;
      }
      const t = performance.now();
      const r = await unEssai(s.propose);
      if (!r) continue;   // pause pendant le décompte : on refait l'annonce à la reprise
      DERNIER = r; afficherResultat(r);
      afficherCollecte(await api("/api/collecte"));
      const statut = await revue(r);
      if (statut === null) break;   // arrêté pendant la revue : la décision se prend à la main
      await decider(statut);
      // Raté tout seul 3 fois de suite (baguette posée, capteur décroché) : on met en pause au lieu de
      // tourner en boucle, car chaque raté est remis plus loin dans la file.
      BATCH.ratesAuto = statut === "rate" && r.bloquant && DECISION !== "rate" ? (BATCH.ratesAuto || 0) + 1 : 0;
      if (BATCH.ratesAuto >= 3) {
        BATCH.pause = true; BATCH.ratesAuto = 0; majBoutons();
        toast("3 essais ratés tout seuls d'affilée (aucun mouvement vu) : batch en pause. Vérifie la baguette et les fils, puis Espace pour reprendre.");
      }
      BATCH.durees.push((performance.now() - t) / 1000);
    }
  } catch (e) { toast(e.message); }
  const b = BILAN, fini = !!(b && b.fini);
  majCompteurs();   // compteurs à leur valeur finale
  BATCH = null;
  if (!fini) await essayer(async () => afficherCollecte(await api("/api/batch/arreter", {})));
  else afficherCollecte(await api("/api/collecte"));
  if (fini) { jingle(1); Confettis.lancer(1); toast("Fini ! Les dessins de ce batch sont dans l'onglet Revue : garde ou rejette chaque essai.", "info"); }
  const quoi = b && b.mode === "serie" ? `Série terminée : ${b.ok} ${b.classe}` : `Batch terminé : ${b ? b.ok : 0} essais ok`;
  phase(fini ? "fin" : "", 0, fini ? "✓" : "", fini ? `${quoi}, ${b.rates} ratés refaits, en ${mmss(b.fini - b.debut)}` : "Arrêté");
  if (COL.attente) phase("revue", 0, "?", "Entrée = ok · X = raté pour le dernier essai");
  afficherCollecte(COL);
}
function basculerPause() { if (BATCH) { BATCH.pause = !BATCH.pause; majBoutons(); } }
function arreterBatch() { if (BATCH) { BATCH.stop = true; BATCH.pause = false; majBoutons(); } }

// Compteurs et minuteur du batch (10 fois par seconde)
function majCompteurs() {
  const b = BILAN;
  if (!b || !BATCH) return;
  const taille = b.tailles[b.manche - 1], dansManche = Math.min(taille, taille - b.reste_manche + 1);
  const ecoule = (Date.now() - BATCH.debut) / 1000, reste = b.total - b.ok;
  const parEssai = BATCH.durees.length ? BATCH.durees.reduce((x, y) => x + y, 0) / BATCH.durees.length : dureeEssai();
  const pauses = Math.max(0, Math.ceil(reste / (COL.taille_bloc || 10)) - 1) * (COL.pause_bloc_s || 30) + (COL.pause_restante || 0);
  const c = (t, v) => `<span class="doux">${t} <b>${v}</b></span>`;
  $("#bCompteurs").innerHTML = (b.mode === "serie" ? c("série", b.classe) : c("manche", `${b.manche}/${b.manches}`) + c("essai", `${dansManche}/${taille}`))
    + c("ok", `${b.ok}/${b.total}`) + c("ratés", b.rates) + c("⏱ écoulé", mmss(ecoule)) + c("reste environ", mmss(reste * parEssai + pauses));
  $("#bBarre").style.width = `${(100 * b.ok) / b.total}%`;
}

// ---- dessin de la scène
let prochainCompteur = 0;
// Fond de la scène : rotations en haut et translations en bas (ou une seule des deux, ou l'accéléro brut).
// Échelles fixes, pas de zoom qui saute : pleine échelle du capteur pour le gyro et l'accéléro brut, ±2 g pour les translations.
function dessinerCollecte(tR) {
  const mode = $("#sFondMode").value, reg = reglageAffichage();
  $("#sScene").classList.toggle("bandes2", mode === "deux");
  const bandes = { deux: ["rot", "lin"], rot: ["rot"], lin: ["lin"], brut: ["brut"] }[mode] || ["rot", "lin"];
  const NOM_BANDE = { rot: "3 rotations · °/s", lin: "3 translations · g sans gravité", brut: "accéléromètre brut · g" };
  $("#sBande1").textContent = NOM_BANDE[bandes[0]]; $("#sBande2").textContent = bandes[1] ? NOM_BANDE[bandes[1]] : "";
  if (tR !== null) bandes.forEach((b, i) => dessinerBande($(i ? "#cFond2" : "#cFond"), b, reg, tR));
  avancerScene(tR);
}
function dessinerBande(canvas, b, reg, tR) {
  const base = b === "rot" ? 3 : 0, r = b === "lin" ? REG_LIN : reg;
  const echelle = b === "rot" ? +(ETAT.cfg?.gyro_range_dps || 1000) : b === "lin" ? 2 : +(ETAT.cfg?.accel_range_g || 8);
  tracerFlux(canvas, base, b === "rot" ? NOMS_G : b === "lin" ? NOMS_L : NOMS_A, echelle, null, 4, tR, r, { avant: (c, g, w, H, t0, duree, y) => {
    const X = (t) => g + (w * (t - t0)) / duree;
    if (ENR && ENR.t1 > t0) {   // fenêtre enregistrée
      const enCours = SCENE.phase === "capture";
      c.fillStyle = enCours ? "rgba(62,207,142,.13)" : "rgba(139,156,255,.08)";
      c.fillRect(X(ENR.t0), 0, X(ENR.t1) - X(ENR.t0), H);
      c.strokeStyle = enCours ? "rgba(62,207,142,.6)" : "rgba(139,156,255,.35)"; c.lineWidth = 1;
      for (const t of [ENR.t0, ENR.t1]) { c.beginPath(); c.moveTo(X(t), 0); c.lineTo(X(t), H); c.stroke(); }
    }
    // fantôme : dernier essai ok de la même classe, calé sur la fenêtre en cours
    const fant = gesteEnCours && FANTOMES[gesteEnCours];
    if (fant && ENR && ["capture", "revue"].includes(SCENE.phase) && ENR.t0 >= SCENE.go - 1) {
      const [off, ech, src] = reg, lin = b === "lin" ? linFantome(fant) : null;
      if (b === "lin" && !lin) return;
      c.save(); c.globalAlpha = 0.28; c.lineWidth = 4; c.lineJoin = "round";
      for (let k = 0; k < 3; k++) {
        const d = base + k;
        c.strokeStyle = COUL[k]; c.beginPath();
        fant.forEach((l, i) => { const xx = X(ENR.t0 + (l[0] - fant[0][0]) / 1e6), yy = y(lin ? lin[i][k] : (l[1 + src[d]] - off[d]) / ech[d]);
          i ? c.lineTo(xx, yy) : c.moveTo(xx, yy); });
        c.stroke();
      }
      c.restore();
    }
  } });
}
function avancerScene(tR) {
  // barre d'avancement de la phase ; pendant la capture, calée sur les échantillons réellement reçus
  let p = SCENE.fin > SCENE.debut ? (performance.now() - SCENE.debut) / (SCENE.fin - SCENE.debut) : 0;
  if (SCENE.phase === "capture") p = ENR && tR !== null && ENR.t0 >= SCENE.go - 1 ? (tR - ENR.t0) / (ENR.t1 - ENR.t0) : 0;
  $("#sAvance").style.width = `${100 * Math.max(0, Math.min(1, p))}%`;
  const maint = performance.now();
  if (maint >= prochainCompteur) { prochainCompteur = maint + 100; majCompteurs(); }
}

$("#sEnr").onclick = essaiManuel;
$("#bLancer").onclick = () => essayer(lancerBatch);
$("#bPause").onclick = basculerPause;
$("#bStop").onclick = arreterBatch;
$("#sOk").onclick = () => (BATCH ? (DECISION = "ok") : decider("ok"));
$("#sRate").onclick = () => (BATCH ? (DECISION = "rate") : decider("rate"));
document.addEventListener("keydown", (e) => {
  if (!$("#o-collecte").classList.contains("actif") || ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
  const l = ongletsListe();
  if (e.code === "Space") { e.preventDefault(); if (BATCH) basculerPause(); else essayer(lancerBatch); }
  else if (e.key === "Escape") arreterBatch();
  else if (e.key === "Enter") { e.preventDefault(); if (BATCH) DECISION = "ok"; else decider("ok"); }
  else if (e.key.toLowerCase() === "x") { if (BATCH) DECISION = "rate"; else decider("rate"); }
  else if (e.key.toLowerCase() === "e" && !BATCH) essaiManuel();
  else if (/^[0-9]$/.test(e.key) && l[+e.key]) choisirOnglet(l[+e.key]);
  else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    const i = l.indexOf(ONGLET), d = e.key === "ArrowRight" ? 1 : -1;
    choisirOnglet(l[(i + d + l.length) % l.length]);
  }
});

// ---------------------------------------------------------------- rejeu des gestes enregistrés
// Les CSV de data/brut/<personne>/<classe>/ listés par classe ; chaque geste est rejoué avec la calibration et le
// repère notés dans essais.csv (sinon les copies du dossier de classe, sinon les actifs). Calcul : trajectoire.js.
const RJ = { classes: [], fichiers: {}, classe: localStorage.getItem("rjClasse"), cache: new Map() };
const VUE_RJ = RejeuVue({ prefixe: "rj-", actif: () => $("#o-rejeu").classList.contains("actif"), surActif: infoRejeu });

async function chargerFichiers() {
  const r = await api("/api/fichiers");
  RJ.classes = r.classes; RJ.fichiers = r.fichiers;
  $("#rjDossier").innerHTML = `Rangés dans <code>${esc(r.dossier)}/&lt;classe&gt;/</code>, un CSV par geste réussi (les ratés sont dans <code>data/rejets</code>).`;
  if (!RJ.classes.includes(RJ.classe)) RJ.classe = RJ.classes.find((c) => RJ.fichiers[c].length) || RJ.classes[0];
  afficherRejeu();
}
function afficherRejeu() {
  $("#rjClasses").innerHTML = RJ.classes.map((c) => `<button class="rj-c${c === RJ.classe ? " actif" : ""}${RJ.fichiers[c].length ? "" : " vide"}"
    data-c="${esc(c)}" style="--c:${teinte(c)}"><b>${esc(c)}</b><span>${RJ.fichiers[c].length} / ${COL.objectif || 200}</span></button>`).join("");
  $$("#rjClasses .rj-c").forEach((b) => (b.onclick = () => { RJ.classe = b.dataset.c; localStorage.setItem("rjClasse", RJ.classe); afficherRejeu(); }));
  const l = RJ.fichiers[RJ.classe] || [], vus = new Set(VUE_RJ.noms());
  $("#rjNums").innerHTML = l.length
    ? l.map((f) => `<button class="${vus.has(f.fichier) ? "vu" : ""}" data-f="${esc(f.fichier)}" title="${esc(f.fichier)} · ${esc(f.session)} · ${esc(f.horodatage.replace("T", " "))}">${String(f.num).padStart(3, "0")}</button>`).join("")
    : `<span class="faible" style="grid-column:1/-1">Aucun ${esc(RJ.classe || "geste")} enregistré pour l'instant : onglet Collecte.</span>`;
  $$("#rjNums button").forEach((b) => (b.onclick = (e) => essayer(() => ouvrirRejeu(RJ.classe, [b.dataset.f], { ajouter: e.shiftKey, superposer: e.shiftKey || undefined }))));
  $("#rjDerniers").disabled = $("#rjTous").disabled = !l.length;
}
async function lireGeste(classe, f) {
  const cle = `${classe}/${f.fichier}@${f.horodatage}`;   // un numéro peut être repris après « annuler »
  if (!RJ.cache.has(cle)) RJ.cache.set(cle, await api(`/api/fichier?classe=${encodeURIComponent(classe)}&nom=${encodeURIComponent(f.fichier)}`));
  const d = RJ.cache.get(cle);
  return { nom: d.nom, texte: d.texte, cal: d.calibration, rep: d.orientation, meta: d };
}
async function ouvrirRejeu(classe, noms, opt = {}) {
  const l = RJ.fichiers[classe] || [];
  const choisis = noms.map((n) => l.find((f) => f.fichier === n)).filter(Boolean);
  if (!choisis.length) throw new Error("fichier introuvable : relis la liste (↻)");
  VUE_RJ.poser(await Promise.all(choisis.map((f) => lireGeste(classe, f))), opt);
  afficherRejeu();
}
const parDate = (l) => [...l].sort((a, b) => a.horodatage.localeCompare(b.horodatage));
$("#rjDerniers").onclick = () => essayer(() => ouvrirRejeu(RJ.classe, parDate(RJ.fichiers[RJ.classe]).slice(-10).map((f) => f.fichier), { superposer: true }));
$("#rjTous").onclick = () => essayer(() => ouvrirRejeu(RJ.classe, parDate(RJ.fichiers[RJ.classe]).map((f) => f.fichier), { superposer: true }));
$("#rjRafraichir").onclick = () => essayer(chargerFichiers);
async function voirEnRejeu(classe, noms) {
  allerA("rejeu");
  await chargerFichiers();
  RJ.classe = classe; localStorage.setItem("rjClasse", classe);
  await ouvrirRejeu(classe, noms, { superposer: false });
}
function infoRejeu(tr) {
  if (!tr) { $("#rjInfo").textContent = "Aucun geste affiché."; return; }
  const m = tr.f.meta, duree = tr.t[tr.t.length - 1].toFixed(2).replace(".", ",");
  if (!m) { $("#rjInfo").innerHTML = `<div><code>${esc(tr.nom)}</code></div><div>fichier de l'ordinateur · ${tr.t.length} points sur ${duree} s</div>`; return; }
  const src = (x, rien) => (!x ? `<span style="color:var(--att)">${rien}</span>` : x === "actif" ? "l'actuelle (pas notée pour cet essai)" : `<code>${esc(x)}</code>`);
  $("#rjInfo").innerHTML = `<div><code>${esc(m.nom)}</code></div>
    <div>classe <b>${esc(m.classe)}</b> · session <b>${esc(m.session || "?")}</b> · ${esc((m.horodatage || "").replace("T", " "))}</div>
    <div>${tr.t.length} points sur ${duree} s</div>
    <div>calibration : ${src(m.sources.calibration, "aucune, le biais du gyro n'est pas retiré (le dessin dérive un peu)")}</div>
    <div>repère : ${src(m.sources.orientation, "aucun, l'axe X du capteur est pris pour la pointe")}</div>
    ${Math.max(...tr.u) - Math.min(...tr.u) < 8 && Math.max(...tr.v) - Math.min(...tr.v) < 8
      ? `<div style="color:var(--att);margin-top:6px">La pointe n'a presque pas bougé : pas de geste dans la fenêtre de 2 s ?</div>` : ""}
    <div style="margin-top:10px"><button class="b ko" id="rjRejeter" title="déplace ce fichier dans data/rejets (rien n'est effacé) ; son numéro sera repris par le prochain essai ok">↶ Envoyer aux rejets</button></div>`;
  $("#rjRejeter").onclick = () => essayer(async () => {
    if (!confirm(`Envoyer ${m.nom} dans data/rejets ?\nLe fichier est déplacé, pas effacé. Son numéro sera repris par le prochain ${m.classe} ok.`)) return;
    const r = await api("/api/rejeter", { classe: m.classe, fichier: m.nom });
    toast(`${r.rejete} déplacé dans ${r.vers}`, "info");
    RJ.classes = r.classes; RJ.fichiers = r.fichiers;
    VUE_RJ.poser(VUE_RJ.fichiers().filter((f) => f.nom !== m.nom), { jouer: false });
    afficherRejeu();
    essayer(async () => afficherCollecte(await api("/api/collecte")));
  });
}

// ---------------------------------------------------------------- revue d'un batch en cartes
// Les essais ok d'un batch (colonne lot de essais.csv), une carte chacun : rotations et translations dessinées,
// mesures, alertes du contrôle qualité. Rejeter = déplacer dans data/rejets, jamais effacer.
const RV = { lots: [], lot: null, rejet: new Set(), traces: new Map() };
const cleRv = (e) => `${e.classe}/${e.fichier}`;
const nomLot = (l) => {
  const d = l.lot.startsWith("seuls_") ? "essais seuls du " + l.lot.slice(12, 14) + "/" + l.lot.slice(10, 12)
    : `batch du ${l.debut.slice(8, 10)}/${l.debut.slice(5, 7)} à ${l.debut.slice(11, 16)}`;
  return `${d} · ${l.n} essai${l.n > 1 ? "s" : ""} · ${Object.entries(l.par_classe).map(([c, n]) => `${n} ${c}`).join(", ")}`;
};
async function chargerLots() {
  const r = await api("/api/lots");
  RV.lots = r.lots;
  if (!RV.lots.some((l) => l.lot === RV.lot)) RV.lot = RV.lots[0]?.lot ?? null;
  $("#rvLot").innerHTML = RV.lots.length ? RV.lots.map((l) => `<option value="${esc(l.lot)}"${l.lot === RV.lot ? " selected" : ""}>${esc(nomLot(l))}</option>`).join("")
    : `<option>aucun essai enregistré</option>`;
  RV.rejet.clear();
  await afficherLot();
}
$("#rvLot").onchange = () => essayer(async () => { RV.lot = $("#rvLot").value; RV.rejet.clear(); await afficherLot(); });
$("#rvRafraichir").onclick = () => essayer(chargerLots);
$("#rvAlertes").onchange = () => essayer(afficherLot);
$("#rvToutGarder").onclick = () => { RV.rejet.clear(); majCartes(); };

// alertes d'un essai : celles du contrôle à l'enregistrement, plus « pas de geste » vu sur les 6 axes
// (la fin coupée reste celle du serveur, plus stricte que « pas fini à 2 s » qui s'affiche dans les mesures)
function alertesRv(e, tr) {
  const l = (e.alertes || "").split(" | ").filter(Boolean).map((a) => ({
    txt: a.startsWith("pas de geste") ? "pas de geste" : a.startsWith("fin coupee") ? "fin coupée" : a.startsWith("depart") ? "départ pas immobile"
      : a.startsWith("norme accel") ? "norme accel" : a.slice(0, 40),
    niv: a.startsWith("pas de geste") || !/^(fin coupee|depart|norme accel)/.test(a) ? "ko" : "att", long: a }));
  if (tr && tr.m.vide && !l.some((x) => x.txt === "pas de geste")) l.push({ txt: "pas de geste", niv: "ko", long: "ni rotation ni translation" });
  return [...new Map(l.map((x) => [x.txt, x])).values()];
}
function miniPlan(cv, U, V, coul, unite, pasMin) {
  const d = preparer(cv); if (!d) return;
  const { c, W, H } = d;
  let umin = Math.min(...U), umax = Math.max(...U), vmin = Math.min(...V), vmax = Math.max(...V);
  const portee = Math.max(umax - umin, vmax - vmin, pasMin) * 1.2, ech = Math.min(W, H) / portee;
  const X = (u) => W / 2 + (u - (umin + umax) / 2) * ech, Y = (v) => H / 2 - (v - (vmin + vmax) / 2) * ech;
  c.strokeStyle = "#1d2230"; c.lineWidth = 1;
  c.beginPath(); c.moveTo(X(0), 0); c.lineTo(X(0), H); c.moveTo(0, Y(0)); c.lineTo(W, Y(0)); c.stroke();
  c.strokeStyle = coul; c.lineWidth = 1.8; c.lineJoin = "round"; c.beginPath();
  U.forEach((u, i) => (i ? c.lineTo(X(u), Y(V[i])) : c.moveTo(X(u), Y(V[i])))); c.stroke();
  c.fillStyle = "#3ecf8e"; c.beginPath(); c.arc(X(U[0]), Y(V[0]), 3.5, 0, 7); c.fill();
  c.fillStyle = "#ff6b6b"; c.fillRect(X(U.at(-1)) - 3, Y(V.at(-1)) - 3, 6, 6);
  c.fillStyle = "#5d6578"; c.font = "10px ui-monospace, monospace"; c.fillText(`${Math.round(Math.max(umax - umin, vmax - vmin))}${unite}`, 4, H - 5);
}
async function afficherLot() {
  const lot = RV.lots.find((l) => l.lot === RV.lot);
  const zone = $("#rvCartes");
  if (!lot) { zone.innerHTML = `<p class="doux">Aucun essai enregistré pour l'instant : lance une série ou un batch dans l'onglet Collecte.</p>`; majCartes(); return; }
  zone.innerHTML = lot.essais.map((e) => `<div class="rv-carte" data-k="${esc(cleRv(e))}">
      <div class="rv-tete"><i style="background:${teinte(e.classe)}"></i><b>${esc(e.classe)}</b><code>${esc(String(e.num_echantillon).padStart(3, "0"))}</code>
        <span class="faible">${esc(e.session)} · ${esc(e.horodatage.slice(11))}</span></div>
      <div class="rv-dessins" title="ouvrir dans le Rejeu"><div><span>3 rotations (°)</span><canvas class="rv-rot"></canvas></div><div><span>3 translations (cm)</span><canvas class="rv-tr"></canvas></div></div>
      <div class="rv-mes">…</div>
      <div class="rv-badges"></div>
      <div class="rv-actions"><button class="b rv-garder">✓ Garder</button><button class="b rv-rejeter">✗ Rejeter</button></div>
    </div>`).join("");
  for (const carte of zone.children) {
    const k = carte.dataset.k, [c, f] = k.split("/");
    carte.querySelector(".rv-garder").onclick = () => { RV.rejet.delete(k); majCartes(); };
    carte.querySelector(".rv-rejeter").onclick = () => { RV.rejet.add(k); majCartes(); };
    carte.querySelector(".rv-dessins").onclick = () => essayer(() => voirEnRejeu(c, [f]));
  }
  majCartes();
  // dessins : 6 à la fois, au fil de l'eau
  const file = [...lot.essais];
  await Promise.all([0, 1, 2, 3, 4, 5].map(async () => {
    for (let e = file.shift(); e; e = file.shift()) await dessinerCarte(lot, e).catch(() => {});
  }));
  majCartes();
}
async function dessinerCarte(lot, e) {
  const k = cleRv(e), carte = $(`#rvCartes .rv-carte[data-k="${CSS.escape(k)}"]`);
  if (!carte || RV.lot !== lot.lot) return;
  let tr = RV.traces.get(k + "@" + e.horodatage);
  if (!tr) {
    const g = await lireGeste(e.classe, { fichier: e.fichier, horodatage: e.horodatage });
    const d = Trajectoire.preparer(Trajectoire.lireCsv(g.texte), g.cal, g.rep), t = Trajectoire.calculer(d);
    tr = { ...t, m: Mouvement.analyser(d, t) };
    RV.traces.set(k + "@" + e.horodatage, tr);
  }
  const coul = teinte(e.classe);
  miniPlan(carte.querySelector(".rv-rot"), tr.u, tr.v, coul, "°", 20);
  miniPlan(carte.querySelector(".rv-tr"), tr.m.droite, tr.m.haut, coul, " cm", 10);
  const v = (x, n) => x.toFixed(n).replace(".", ",");
  carte.querySelector(".rv-mes").textContent = tr.m.vide ? "aucun mouvement"
    : `rot ${v(tr.m.rotMax, 0)} °/s · trans ${v(tr.m.linMax, 2)} g · ${v(tr.m.debut, 2)} → ${v(tr.m.fin, 2)} s`;
  const al = alertesRv(e, tr);
  carte.querySelector(".rv-badges").innerHTML = al.map((a) => `<span class="${a.niv}" title="${esc(a.long)}">${esc(a.txt)}</span>`).join("");
  carte.dataset.alerte = al.length ? "1" : "";
  if (al.some((a) => a.niv === "ko") && !RV.vu?.has(k)) RV.rejet.add(k);   // alerte bloquante : proposé au rejet
  (RV.vu ??= new Set()).add(k);
  majCartes();
}
function majCartes() {
  const seul = $("#rvAlertes").checked;
  let nr = 0;
  for (const carte of $("#rvCartes").children) {
    if (!carte.dataset.k) continue;
    const r = RV.rejet.has(carte.dataset.k);
    carte.classList.toggle("rejet", r); nr += r;
    carte.style.display = seul && !carte.dataset.alerte && !r ? "none" : "";
  }
  const lot = RV.lots.find((l) => l.lot === RV.lot);
  $("#rvResume").textContent = lot ? `${lot.n - nr} gardés, ${nr} à rejeter` : "";
  $("#rvAppliquer").disabled = !nr;
  $("#rvAppliquer").textContent = nr ? `Rejeter la sélection (${nr})` : "Rejeter la sélection";
}
$("#rvAppliquer").onclick = () => essayer(async () => {
  const l = [...RV.rejet];
  if (!l.length || !confirm(`Déplacer ${l.length} essai${l.length > 1 ? "s" : ""} dans data/rejets ?\nRien n'est effacé ; les numéros libérés seront repris par les prochains essais ok.`)) return;
  let ok = 0;
  try { for (const k of l) { const [c, f] = k.split("/"); await api("/api/rejeter", { classe: c, fichier: f }); ok++; } }
  finally {
    toast(`${ok} essai${ok > 1 ? "s" : ""} déplacé${ok > 1 ? "s" : ""} dans data/rejets`, "info");
    await chargerLots();
    essayer(async () => afficherCollecte(await api("/api/collecte")));
  }
});

// ---------------------------------------------------------------- démarrage
(async () => {
  await essayer(rafraichirEtat);
  await essayer(rafraichirPorts);
  await essayer(async () => afficherCollecte(await api("/api/collecte")));
  synchroniserIds();
  await essayer(chargerCal);
  ouvrirFlux();
  requestAnimationFrame(boucleDessin);
  if (ONGLET !== "melange") choisirOnglet(ONGLET);
  // Branchement à chaud : on surveille les ports tant que la carte n'est pas connectée
  setInterval(() => { if (!ETAT.connecte) essayer(rafraichirPorts); }, 2500);
  setInterval(() => !BATCH && COL.pause_restante > 0 && essayer(async () => afficherCollecte(await api("/api/collecte"))), 1000);
})();
