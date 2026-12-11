"""
Onglet « Test modèle » : le CNN int8 tourne sur le PC, en temps réel, sur le flux du
firmware de collecte (rien à reflasher).

Même chemin que firmware/baguette_cnn/baguette_cnn.ino, pour que ce qu'on voit ici soit ce
que ferait la carte :
  * tampon des 3 dernières secondes (300 points à 100 Hz) ;
  * déclenchement quand la rotation (biais retiré) dépasse DEPART °/s pendant 3 points,
    fin après 0,4 s de calme sous 30 °/s (geste de 0,5 s minimum, 1,9 s maximum) ;
  * recentrage 2 s sur l'énergie gyro, z-score, CNN int8 (modele/cnn_geste.inferer_int8,
    vérifié identique au C par modele/verifier_cnn_c.py) ;
  * sous le seuil de rejet : « inconnu ».
Le biais gyro (servant SEULEMENT au déclenchement, comme sur la carte) est suivi en continu
pendant les moments immobiles, au lieu d'être mesuré une fois au démarrage.

Le modèle est relu dans modele/sortie_cnn/modele_cnn.npz à chaque activation de l'onglet :
relancer modele/entrainer_cnn.py suffit, pas besoin de redémarrer la page.
"""
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "modele"))
import cnn_geste as cg  # noqa: E402

FICHIER_MODELE = RACINE / "modele" / "sortie_cnn" / "modele_cnn.npz"
N_TAMPON = 300
FIN_DPS, FIN_CALME, DUREE_MIN, DUREE_MAX, REFRACTAIRE = 30.0, 40, 50, 190, 60


class TesteurModele:
    def __init__(self, appareil):
        self.ap = appareil
        self.lock = threading.Lock()
        self.depart = 50.0
        self.seuil = None
        self.modele = None
        self.erreur = ""
        self.actif_jusqua = 0.0
        self.resultats = []        # les 50 derniers
        self.n = 0
        self._reinit()
        threading.Thread(target=self._boucle, daemon=True).start()

    def _reinit(self):
        self.tampon = deque(maxlen=N_TAMPON)
        self.seq = None
        self.etat, self.au_dessus, self.duree, self.calme, self.refr = 0, 0, 0, 0, 0
        self.biais = None
        self.g_actuel = 0.0

    def charger(self):
        try:
            q, mu, sd, classes, seuil = cg.charger_modele_int8(FICHIER_MODELE)
        except FileNotFoundError:
            self.modele, self.erreur = None, f"pas de modèle : lance d'abord  python modele/entrainer_cnn.py  ({FICHIER_MODELE.name} manquant)"
            return
        nouveau = self.modele is None or self.modele["date"] != FICHIER_MODELE.stat().st_mtime
        self.modele = dict(q=q, mu=mu, sd=sd, classes=classes, date=FICHIER_MODELE.stat().st_mtime)
        if self.seuil is None or nouveau:   # modèle réentraîné ou seuil changé : on reprend son seuil
            self.seuil = seuil
        self.erreur = ""

    def activer(self):
        """Appelé par la page à chaque rafraîchissement : le détecteur ne tourne que si l'onglet est ouvert."""
        with self.lock:
            if time.time() > self.actif_jusqua:
                self._reinit()
                self.charger()
            elif self.modele and FICHIER_MODELE.stat().st_mtime != self.modele["date"]:
                self.charger()          # modele_cnn.npz modifié pendant que l'onglet est ouvert
            self.actif_jusqua = time.time() + 3

    def regler(self, seuil=None, depart=None):
        with self.lock:
            if seuil is not None:
                self.seuil = float(min(max(seuil, 0.0), 1.0))
            if depart is not None:
                self.depart = float(min(max(depart, 10.0), 500.0))

    def etat_page(self, depuis=0):
        with self.lock:
            m = self.modele
            return dict(actif=time.time() < self.actif_jusqua, erreur=self.erreur, seuil=self.seuil, depart=self.depart,
                        classes=m["classes"] if m else [], geste_en_cours=self.etat == 1,
                        rotation=round(self.g_actuel, 1), biais=None if self.biais is None else [round(b, 2) for b in self.biais],
                        flux=bool(self.ap.live), n=self.n,
                        resultats=[r for r in self.resultats if r["n"] > depuis])

    # ------------------------------------------------------------ boucle

    def _boucle(self):
        while True:
            time.sleep(0.02)
            if time.time() > self.actif_jusqua or self.modele is None:
                continue
            if self.seq is None:                 # on part du présent, pas de l'historique du graphe
                with self.ap.lock:
                    self.seq = self.ap.buf[-1][0] if self.ap.buf else 0
                continue
            pts = self.ap.depuis(self.seq)
            if not pts:
                continue
            if pts[0][0] > self.seq + 1:         # trou (flux relancé) : on repart proprement
                self.tampon.clear()
                self.etat, self.au_dessus = 0, 0
            for p in pts:
                self.seq = p[0]
                self._echantillon(np.array(p[2:8], float))

    def _echantillon(self, v):
        self.tampon.append(v)
        g3 = v[3:]
        if self.biais is None:
            self.biais = g3.copy()
        gb = g3 - self.biais
        g = float(np.sqrt((gb ** 2).sum()))
        self.g_actuel = g
        if self.etat == 0 and g < 15:            # immobile : le biais suit lentement (constante ~2 s)
            self.biais += (g3 - self.biais) * 0.005
        if self.refr > 0:
            self.refr -= 1
            return
        if self.etat == 0:
            self.au_dessus = self.au_dessus + 1 if g > self.depart else 0
            if self.au_dessus >= 3:
                self.etat, self.duree, self.calme = 1, 3, 0
        else:
            self.duree += 1
            self.calme = self.calme + 1 if g < FIN_DPS else 0
            if (self.calme >= FIN_CALME and self.duree >= DUREE_MIN) or self.duree >= DUREE_MAX:
                self._classer()
                self.etat, self.au_dessus, self.refr = 0, 0, REFRACTAIRE

    def _classer(self):
        m = self.modele
        x = np.array(self.tampon)
        t0 = time.perf_counter()
        p, w = cg.predire_brut(m["q"], m["mu"], m["sd"], x)
        ms = (time.perf_counter() - t0) * 1000
        k = int(p.argmax())
        with self.lock:
            self.n += 1
            self.resultats.append(dict(
                n=self.n, heure=time.strftime("%H:%M:%S"), classe=m["classes"][k], p=round(float(p[k]), 3),
                accepte=bool(p[k] >= self.seuil), probas={c: round(float(v), 3) for c, v in zip(m["classes"], p)},
                duree_s=round(self.duree / 100, 2), ms_pc=round(ms, 1),
                # fenêtre réellement classée, sous-échantillonnée à 50 Hz pour le dessin
                fenetre=np.round(w[::2], 3).tolist()))
            self.resultats = self.resultats[-50:]
