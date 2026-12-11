// Onglet « Test modèle » : interroge /api/modele toutes les 150 ms tant que l'onglet est ouvert.
// Le serveur ne fait tourner le détecteur que pendant ces interrogations (modele_direct.py).
"use strict";
const TestModele = (() => {
  let dernier = 0, timer = null, regle = false, enCours = false;
  const q = (s) => document.querySelector(s);
  const COUL6 = ["#ff6b9a", "#3ecf8e", "#5cb8ff", "#ff6b9a", "#3ecf8e", "#5cb8ff"];

  function barres(probas, gagnant) {
    q("#tm-barres").innerHTML = Object.entries(probas).map(([c, p]) =>
      `<div class="tm-barre"><span>${c}</span><div class="tm-fond"><div class="tm-plein${c === gagnant ? " gagne" : ""}" style="width:${(p * 100).toFixed(0)}%"></div></div><b>${p.toFixed(2)}</b></div>`).join("");
  }

  function signal(f) {
    const cv = q("#tm-signal"), r = devicePixelRatio || 1;
    const W = cv.clientWidth, H = cv.clientHeight;
    cv.width = W * r; cv.height = H * r;
    const g = cv.getContext("2d");
    g.scale(r, r);
    g.clearRect(0, 0, W, H);
    const h = H / 2 - 6;
    for (const [bloc, j0] of [[0, 0], [1, 3]]) {
      const y0 = bloc * (H / 2) + 3;
      let m = 1e-6;
      for (const p of f) for (let j = j0; j < j0 + 3; j++) m = Math.max(m, Math.abs(p[j] - (bloc ? 0 : f[0][j])));
      g.strokeStyle = "#262b38"; g.beginPath(); g.moveTo(0, y0 + h / 2); g.lineTo(W, y0 + h / 2); g.stroke();
      g.fillStyle = "#8a92a6"; g.font = "11px system-ui";
      g.fillText(bloc ? `gyro ±${m.toFixed(0)} °/s` : `accéléro ±${m.toFixed(2)} g (écart au début)`, 4, y0 + 11);
      for (let j = j0; j < j0 + 3; j++) {
        g.strokeStyle = COUL6[j]; g.lineWidth = 1.5; g.beginPath();
        f.forEach((p, i) => {
          const v = p[j] - (bloc ? 0 : f[0][j]);
          const x = (i / (f.length - 1)) * W, y = y0 + h / 2 - (v / m) * (h / 2);
          i ? g.lineTo(x, y) : g.moveTo(x, y);
        });
        g.stroke();
      }
    }
  }

  function afficher(e) {
    q("#tm-info").textContent = e.erreur ? "" : `${e.classes.length} classes · ${e.flux ? "flux actif" : "flux arrêté"}`;
    if (e.seuil !== null && document.activeElement !== q("#tm-seuil") && +q("#tm-seuil").value !== e.seuil) regle = false;
    if (!regle && e.seuil !== null) { q("#tm-seuil").value = e.seuil.toFixed(2); q("#tm-depart").value = e.depart; regle = true; }
    q("#tm-dep-aff").textContent = e.depart;
    q("#tm-rot").textContent = e.rotation.toFixed(0);
    q("#tm-jauge").style.width = Math.min(100, (e.rotation / (2 * e.depart)) * 100) + "%";
    q("#tm-etat").innerHTML = e.erreur ? `<span style="color:var(--ko)">${e.erreur}</span>`
      : !ETAT.connecte ? "Connecte la carte (firmware de collecte) en haut à droite."
      : !e.flux ? "Le flux est arrêté : il redémarre tout seul…"
      : e.geste_en_cours ? "<b style='color:var(--acc)'>● geste en cours…</b> immobilise la baguette pour terminer"
      : "En attente d'un geste";
    if (ETAT.connecte && !e.flux && !enCours) { enCours = true; essayer(async () => { await api("/api/live", { on: true }); await rafraichirEtat(); }).finally(() => (enCours = false)); }
    for (const r of e.resultats) {
      dernier = Math.max(dernier, r.n);
      q("#tm-res").textContent = r.accepte ? r.classe : "inconnu";
      q("#tm-res").className = "tm-res " + (r.accepte ? "ok" : "non");
      q("#tm-sous").textContent = `${r.accepte ? "" : "meilleur : " + r.classe + " · "}p = ${r.p.toFixed(2)} · geste de ${r.duree_s.toFixed(2)} s · ${r.ms_pc} ms sur le PC`;
      barres(r.probas, r.classe);
      signal(r.fenetre);
      q("#tm-hist").insertAdjacentHTML("afterbegin",
        `<div>${r.heure} <b style="color:var(--${r.accepte ? "ok" : "att"})">${r.accepte ? r.classe : "inconnu (" + r.classe + ")"}</b> p=${r.p.toFixed(2)}</div>`);
    }
  }

  async function tic() {
    try { afficher(await api("/api/modele?depuis=" + dernier)); } catch (e) { q("#tm-etat").textContent = e.message; }
  }

  const regler = (d) => essayer(async () => afficher(await api("/api/modele/reglages", d)));
  q("#tm-seuil").onchange = (e) => regler({ seuil: +e.target.value });
  q("#tm-depart").onchange = (e) => regler({ depart: +e.target.value });
  q("#tm-effacer").onclick = () => { q("#tm-hist").innerHTML = ""; };

  return {
    demarrer() { if (!timer) { tic(); timer = setInterval(tic, 150); } },
    arreter() { clearInterval(timer); timer = null; },
  };
})();
