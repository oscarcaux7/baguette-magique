"""
Baguette magique : logique commune de collecte (protocole de collecte v0.1)
https://claude.ai/artifact/BwiTXCfaZKoLWJkhXsXjCm

Utilise par capture_geste.py (ligne de commande) ET par interface_web.py (page locale).
Une seule implementation de la liaison serie et des controles qualite. Deux formats de fichiers :
  * Collection : celui de la page, choisi par Oscar (un CSV par mouvement, oscar_cercle_001.csv) ;
  * Session    : le format commun de la classe (G03_P07_S1/), garde par capture_geste.py.
Le notebook et modele/pretraitement.py lisent les deux.
"""
import csv
import datetime as dt
import json
import math
import re
import statistics
import time
from pathlib import Path

import serial

PROTOCOLE_VERSION = "0.1"
# Classes decidees en classe le 2026-12-09. D'autres peuvent s'ajouter.
GESTES_DEFAUT = ["cercle", "eclair", "triangle", "huit", "expe"]
# Classes negatives recommandees mais pas encore validees par la classe
GESTES_NEGATIFS = ["repos", "autre"]
ENTETE = "t_us,ax,ay,az,gx,gy,gz"
N_ECHANTILLONS = 200
FREQ_HZ = 100
TAILLE_BLOC = 10
PAUSE_BLOC_S = 30
N_SESSIONS = 4            # 200 essais ok par classe et par personne = 4 sessions de 50
ESSAIS_PAR_SESSION = 50
TAUX_MIN_OK = 0.9         # en dessous de 90 % des essais vises, on complete avant de demonter
CONFIG_PROTOCOLE = {"accel_range_g": 8, "gyro_range_dps": 1000, "freq_hz": 100}


def code_geste_valide(x):
    return bool(x) and x.isascii() and x.replace("_", "").isalnum() and x == x.lower()


# ---------------------------------------------------------------- liaison serie

class Carte:
    """Dialogue avec le firmware commun (commandes INFO, ESSAI [n], STOP)."""

    def __init__(self, port, baud=115200):
        # DTR et RTS a 0 AVANT l'ouverture : sur l'USB natif de l'ESP32 S3 (XIAO compris), les basculer
        # peut redemarrer la carte, qui disparait alors quelques secondes du bus USB.
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, baud, 0.5
        self.ser.dtr = False
        self.ser.rts = False
        self.ser.open()
        self.vu = []  # dernieres lignes recues, pour expliquer un echec
        time.sleep(0.5)
        self.envoyer("STOP")
        time.sleep(0.2)
        self.ser.reset_input_buffer()

    def fermer(self):
        try:
            self.envoyer("STOP")
        finally:
            self.ser.close()

    def envoyer(self, commande):
        self.ser.write((commande + "\n").encode())

    def ligne(self):
        return self.ser.readline().decode("utf-8", errors="replace").strip()

    def info(self, delai=8):
        """Demande INFO, en la renvoyant chaque seconde : la carte peut etre en train de demarrer
        (setup attend 1,5 s) ou de revenir sur le bus USB."""
        self.ser.reset_input_buffer()
        fin, relance = time.time() + delai, 0
        while time.time() < fin:
            if time.time() >= relance:
                self.envoyer("INFO")
                relance = time.time() + 1
            try:
                l = self.ligne()
            except serial.SerialException:  # la carte a redemarre : on rouvre le port
                time.sleep(1)
                try:
                    self.ser.close()
                    self.ser.open()
                except serial.SerialException:
                    pass
                continue
            if not l:
                continue
            self.vu = (self.vu + [l])[-6:]
            if l.startswith("# INFO"):
                return dict(kv.split("=", 1) for kv in l[len("# INFO"):].split())
            if l.startswith("# ERREUR"):
                raise RuntimeError(l + (" | " + " | ".join(x for x in self.vu if x.startswith("# I2C")) if any(x.startswith("# I2C") for x in self.vu) else ""))
        if self.vu:
            raise RuntimeError("la carte parle mais ne repond pas a INFO (ancien firmware ? autre sketch ?). Recu : " + " | ".join(self.vu))
        raise RuntimeError("pas de reponse a INFO : rien recu de la carte")

    def essai(self, n=N_ECHANTILLONS, sur_ligne=None, arret=None, messages=print):
        """Un essai de n lignes. Renvoie (lignes brutes, erreurs_i2c).

        sur_ligne(l) est appele pour chaque ligne de donnees des qu'elle arrive (affichage
        temps reel). Si arret (threading.Event) passe a vrai, l'essai est interrompu par STOP
        et on lit jusqu'au '# FIN' pour laisser la liaison propre.
        """
        self.ser.reset_input_buffer()
        self.envoyer(f"ESSAI {n}")
        lignes, entete_vue, erreurs_i2c, stop_envoye = [], False, None, False
        fin = time.time() + n / FREQ_HZ + 3
        while time.time() < fin:
            if arret is not None and arret.is_set() and not stop_envoye:
                self.envoyer("STOP")
                stop_envoye = True
                fin = min(fin, time.time() + 1.5)
            l = self.ligne()
            if not l:
                continue
            if l.startswith("# FIN"):
                if not entete_vue:
                    continue  # FIN d'un essai precedent arrive en retard
                for kv in l.split()[2:]:
                    k, _, v = kv.partition("=")
                    if k == "erreurs_i2c":
                        erreurs_i2c = int(v)
                break
            if l.startswith("#"):
                if "ERREUR" in l and messages:
                    messages("  " + l)
                if "essai annule" in l:
                    break
                continue
            if l == ENTETE:
                entete_vue = True
                continue
            if entete_vue:
                lignes.append(l)
                if sur_ligne:
                    sur_ligne(l)
        else:
            self.envoyer("STOP")
            if not stop_envoye and messages:
                messages("  ATTENTION : la carte n'a pas signale la fin de l'essai")
        return lignes, erreurs_i2c


def parser(lignes):
    """Lignes texte -> liste de 7 nombres. Une ligne illisible devient None."""
    out = []
    for l in lignes:
        p = l.split(",")
        try:
            out.append([float(x) for x in p] if len(p) == 7 else None)
        except ValueError:
            out.append(None)
    return out


def lignes_valides(lignes):
    return [r for r in parser(lignes) if r is not None and not any(math.isnan(x) for x in r)]


# ---------------------------------------------------------------- controle qualite

SEUIL_DEPART_GYRO_DPS = 15.0   # rotation moyenne toleree sur les 200 premieres ms (biais retire)
SEUIL_DEPART_STD_G = 0.05      # variation toleree de |a| (ecart type) sur les 200 premieres ms
# Mesures sur les 10 premiers cercles d'Oscar (2026-12-09) : vrais gestes 94 a 243 deg/s au pic, un essai
# vide valide par erreur a 16 deg/s ; 6 sur 10 tournaient encore a plus de 60 deg/s dans les 100 dernieres ms.
# Un geste se voit en rotation (gyro) OU en translation. Sans orientation ici (pas de numpy ni de filtre),
# la translation est approchee par l'ecart de |a| a sa valeur de repos : la gravite seule garde |a|
# constant quand la baguette tourne sans se deplacer (a 0,1 g pres en brut : 1,12 a plat, 1,02 pointe en haut
# sur le capteur d'Oscar), une translation le fait varier. Cercles d'Oscar : ecart max 0,4 a 1,0 g ; essai vide : 0,06.
SEUIL_GESTE_DPS = 50.0         # pic de |gyro| brut sous lequel il n'y a pas eu de rotation
SEUIL_GESTE_G = 0.25           # ecart max de |a| au repos sous lequel il n'y a pas eu de translation
SEUIL_FIN_DPS = 60.0           # |gyro| moyen sur les 100 dernieres ms : ca tourne encore (avertissement)
SEUIL_FIN_G = 0.25             # ecart moyen de |a| sur les 100 dernieres ms : ca accelere encore (avertissement)


def controle_depart(debut, cal=None):
    """Depart immobile ? Sur les lignes des 200 premieres ms : la baguette ne tourne pas (gyro moyen
    faible, biais de calibration retire) et l'accelero ne bouge pas (|a| stable).
    |a| n'est compare a 1 g que si la session a une calibration : en brut, l'offset du capteur suffit
    a fausser ce test (GY-521 a 1,12 g au repos le 2026-12-09, signale a chaque essai).
    Toutes ces alertes commencent par "depart" ou "norme accel" : ce sont des avertissements."""
    if cal:
        off, ech, gb = cal["accel_offset_g"], cal["accel_echelle"], cal["gyro_biais_dps"]
    else:
        off, ech, gb = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)
    normes = [math.sqrt(sum(((r[1 + i] - off[i]) / ech[i]) ** 2 for i in range(3))) for r in debut]
    gyro = statistics.mean(math.sqrt(sum((r[4 + i] - gb[i]) ** 2 for i in range(3))) for r in debut)
    alertes = []
    if gyro > SEUIL_DEPART_GYRO_DPS:
        alertes.append(f"depart pas immobile : rotation moyenne {gyro:.0f} deg/s sur les 200 premieres ms "
                       f"(attendu < {SEUIL_DEPART_GYRO_DPS:.0f}{'' if cal else ', biais gyro non retire faute de calibration'})")
    if len(normes) > 1 and statistics.pstdev(normes) > SEUIL_DEPART_STD_G:
        alertes.append(f"depart pas immobile : |a| varie de {statistics.pstdev(normes):.2f} g (ecart type) "
                       f"sur les 200 premieres ms (attendu < {SEUIL_DEPART_STD_G})")
    if cal:
        n = statistics.mean(normes)
        if not 0.9 <= n <= 1.1:
            alertes.append(f"norme accel calibree sur les 200 premieres ms = {n:.2f} g (attendu 0,9..1,1) : "
                           "depart pas immobile, ou calibration a refaire ?")
    return alertes


def mouvement_brut(rows):
    """Par ligne : rotation |g| (deg/s, brut) et translation approchee ||a| - |a| au repos| (g).
    |a| au repos : mediane des 200 premieres ms si la baguette y est calme, sinon mediane de la capture."""
    rot = [math.sqrt(r[4] ** 2 + r[5] ** 2 + r[6] ** 2) for r in rows]
    na = [math.sqrt(r[1] ** 2 + r[2] ** 2 + r[3] ** 2) for r in rows]
    debut = [n for r, n, g in zip(rows, na, rot) if r[0] < 200_000 and g < 30]
    repos = statistics.median(debut) if len(debut) >= 5 else statistics.median(na)
    return rot, [abs(n - repos) for n in na]


def controle_qualite(geste, lignes, accel_g, gyro_dps, n_attendu=N_ECHANTILLONS, cal=None):
    """Renvoie (alertes, lignes valides). Toujours sur les valeurs BRUTES, sauf le controle du depart
    qui applique la calibration de la session (cal, contenu de calibration.json) si on la donne."""
    alertes = []
    rows = parser(lignes)
    if abs(len(rows) - n_attendu) > 2:
        alertes.append(f"{len(rows)} lignes au lieu de {n_attendu}")
    mauvaises = sum(1 for r in rows if r is None or any(math.isnan(x) for x in r))
    if mauvaises:
        alertes.append(f"{mauvaises} lignes coupees ou NaN")
    rows = [r for r in rows if r is not None and not any(math.isnan(x) for x in r)]
    if not rows:
        return ["aucune donnee exploitable"], rows
    if sum(1 for r in rows if all(x == 0 for x in r[1:])) > 0:
        alertes.append("lignes a 0 partout (cablage I2C, alimentation)")
    ecarts = [b[0] - a[0] for a, b in zip(rows, rows[1:])]
    hors = [e for e in ecarts if not 9000 <= e <= 11000]
    if hors:
        alertes.append(f"{len(hors)} ecarts t_us hors 9000..11000 us (min {min(ecarts):.0f}, max {max(ecarts):.0f})")
    sat_a = sum(1 for r in rows for x in r[1:4] if abs(x) >= accel_g * 0.999)
    sat_g = sum(1 for r in rows for x in r[4:7] if abs(x) >= gyro_dps * 0.999)
    if sat_a or sat_g:
        alertes.append(f"saturation : {sat_a} valeurs accel a +-{accel_g} g, {sat_g} valeurs gyro a +-{gyro_dps} deg/s")
    if geste != "repos" and len(rows) > 1 and statistics.pstdev(r[4] for r in rows) < 0.5:
        alertes.append("signal plat (ecart type gx < 0,5 deg/s) : capteur decroche ?")
    if geste != "repos" and len(rows) > 10:
        rot, trans = mouvement_brut(rows)
        if max(rot) < SEUIL_GESTE_DPS and max(trans) < SEUIL_GESTE_G:
            alertes.append(f"pas de geste : rotation max {max(rot):.0f} deg/s et translation max {max(trans):.2f} g "
                           f"(attendu > {SEUIL_GESTE_DPS:.0f} deg/s ou > {SEUIL_GESTE_G} g) ; parti trop tot ou trop tard ?")
        else:
            fin = [i for i, r in enumerate(rows) if r[0] >= rows[-1][0] - 100_000]
            fin_rot = statistics.mean(rot[i] for i in fin)
            fin_trans = statistics.mean(trans[i] for i in fin)
            if fin_rot > SEUIL_FIN_DPS or fin_trans > SEUIL_FIN_G:
                alertes.append(f"fin coupee : dans les 100 dernieres ms la baguette tourne encore a {fin_rot:.0f} deg/s "
                               f"et accelere encore de {fin_trans:.2f} g (geste commence trop tard apres GO, ou trop lent)")
    debut = [r for r in rows if r[0] < 200_000]
    if debut:
        alertes += controle_depart(debut, cal)
    return alertes, rows


# ---------------------------------------------------------------- session

class Session:
    """Un dossier G03_P07_S1/ : G03_P07_S1_cercle_012.csv..., session.json, essais.csv.
    Dossier par session numerotee (et non par date) : une session commencee un jour
    peut etre reprise un autre jour.

    Les CSV sont TOUJOURS les valeurs brutes du firmware. La calibration active au debut
    de la session est copiee a cote (calibration.json) et referencee dans session.json.
    """

    def __init__(self, sortie, groupe, personne, numero_session):
        if not 1 <= int(numero_session) <= N_SESSIONS:
            raise ValueError(f"numero de session entre 1 et {N_SESSIONS}")
        self.g, self.p, self.s = f"G{int(groupe):02d}", f"P{int(personne):02d}", f"S{int(numero_session)}"
        self.prefixe = f"{self.g}_{self.p}_{self.s}"
        self.dossier = Path(sortie) / self.prefixe
        self.dossier.mkdir(parents=True, exist_ok=True)
        self.f_session = self.dossier / "session.json"
        self.f_essais = self.dossier / "essais.csv"
        self.meta = json.loads(self.f_session.read_text(encoding="utf-8")) if self.f_session.exists() else {}
        self._t_total, self._n_total = 0.0, 0

    # -- meta
    def sauver(self):
        self.f_session.write_text(json.dumps(self.meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def maj(self, **kw):
        self.meta.update(kw)
        self.sauver()

    def remplir_meta(self, cfg, main, id_carte, id_capteur, support, remarques, test_repere_ok, gestes):
        self.meta.update({
            "protocole_version": PROTOCOLE_VERSION,
            "firmware_version": cfg.get("firmware"),
            "groupe": self.g,
            "personne": self.p,
            "session": self.s,
            "date": self.meta.get("date", dt.date.today().isoformat()),
            "main": main,
            "id_carte": id_carte,
            "id_capteur": id_capteur,
            "support": support,
            "test_repere_ok": test_repere_ok,
            "freq_mesuree_hz": self.meta.get("freq_mesuree_hz"),
            "accel_range_g": int(cfg["accel_range_g"]),
            "gyro_range_dps": int(cfg["gyro_range_dps"]),
            "dlpf_hz": int(cfg["dlpf_hz"]),
            "remarques": remarques or self.meta.get("remarques", ""),
            "gestes": gestes,
        })
        self.sauver()

    # -- essais
    def essais(self):
        if not self.f_essais.exists():
            return []
        with self.f_essais.open(encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def compte(self, gestes):
        ok = {x: 0 for x in gestes}
        rate = {x: 0 for x in gestes}
        for r in self.essais():
            d = ok if r["statut"] == "ok" else rate
            if r["geste"] in d:
                d[r["geste"]] += 1
        return ok, rate

    def compte_personne(self, gestes):
        """Essais ok / rates de cette personne sur toutes ses sessions S1 a S4
        (objectif 200 par classe et par personne)."""
        ok = {x: 0 for x in gestes}
        rate = {x: 0 for x in gestes}
        for f in sorted(self.dossier.parent.glob(f"{self.g}_{self.p}_S*/essais.csv")):
            with f.open(encoding="utf-8") as fe:
                for r in csv.DictReader(fe):
                    d = ok if r["statut"] == "ok" else rate
                    if r["geste"] in d:
                        d[r["geste"]] += 1
        return ok, rate

    def prochain_numero(self):
        """Numero d'essai global a la session. Tient compte des CSV deja ecrits mais pas
        encore marques (coupure avant le choix ok/rate) pour ne jamais en ecraser un."""
        nums = [int(r["essai"]) for r in self.essais()]
        motif = re.compile(rf"^{self.prefixe}_.+_(\d{{3,}})\.csv$")
        for f in self.dossier.glob("*.csv"):
            m = motif.match(f.name)
            if m:
                nums.append(int(m.group(1)))
        return max(nums, default=0) + 1

    def ecrire_essai(self, geste, lignes):
        num = self.prochain_numero()
        nom = f"{self.prefixe}_{geste}_{num:03d}.csv"
        (self.dossier / nom).write_text(ENTETE + "\n" + "\n".join(lignes) + "\n", encoding="utf-8")
        return nom, num

    def marquer(self, nom, geste, num, statut, horodatage):
        nouveau = not self.f_essais.exists()
        with self.f_essais.open("a", newline="", encoding="utf-8") as fe:
            w = csv.writer(fe)
            if nouveau:
                w.writerow(["fichier", "geste", "essai", "statut", "horodatage"])
            w.writerow([nom, geste, num, statut, horodatage])

    def compter_frequence(self, rows):
        if len(rows) > 1:
            self._t_total += (rows[-1][0] - rows[0][0]) / 1e6
            self._n_total += len(rows) - 1
            self.maj(freq_mesuree_hz=round(self._n_total / self._t_total, 1))


# ---------------------------------------------------------------- collection par personne et par classe

OBJECTIF_PAR_CLASSE = N_SESSIONS * ESSAIS_PAR_SESSION   # 200
COLONNES_ESSAIS = ["fichier", "classe", "num_echantillon", "session", "statut", "horodatage",
                   "calibration", "orientation", "alertes", "lot"]


def code_personne_valide(x):
    """Sans _ : le nom de fichier personne_classe_num doit se relire sans ambiguite."""
    return bool(x) and x.isascii() and x.isalnum() and x == x.lower()


class Collection:
    """Format choisi par Oscar le 2026-12-09 : un CSV par mouvement, nomme personne_classe_num.csv,
    200 par classe.

        data/brut/oscar/profil.json                 profil, carte, capteur, support, record
        data/brut/oscar/cercle/oscar_cercle_001.csv ... oscar_cercle_200.csv   valeurs BRUTES du firmware
        data/brut/oscar/cercle/essais.csv           une ligne par fichier : session (S1..S4), horodatage,
                                                    calibration et orientation actives a l'enregistrement
        data/brut/oscar/cercle/calibration.json     copie de la derniere calibration utilisee pour la classe
        data/brut/oscar/cercle/orientation.json     copie du dernier repere capteur -> baguette
        data/rejets/oscar/cercle/...                essais rates ou annules, hors de data/brut (jamais lus
                                                    par l'entrainement), avec rejets.csv

    Seuls les essais ok portent un numero : 001 a 200 sans trou (un numero libere par une annulation
    est repris). La session sert au decoupage train/test : S1 a S4, 50 essais par classe chacune,
    une session ne s'ouvre que quand toutes les classes ont fini la precedente.
    """

    def __init__(self, brut, rejets, personne):
        if not code_personne_valide(personne):
            raise ValueError(f"personne invalide : {personne!r} (minuscules et chiffres, sans _ ni accent)")
        self.personne = personne
        self.racine = Path(brut) / personne
        self.rejets = Path(rejets) / personne
        self.racine.mkdir(parents=True, exist_ok=True)
        self.f_profil = self.racine / "profil.json"
        self.meta = json.loads(self.f_profil.read_text(encoding="utf-8")) if self.f_profil.exists() else {}
        self._t_total, self._n_total = 0.0, 0

    # -- profil
    def maj(self, **kw):
        self.meta.update(kw)
        self.f_profil.write_text(json.dumps(self.meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def compter_frequence(self, rows):
        if len(rows) > 1:
            self._t_total += (rows[-1][0] - rows[0][0]) / 1e6
            self._n_total += len(rows) - 1
            self.maj(freq_mesuree_hz=round(self._n_total / self._t_total, 1))

    # -- lecture
    def dossier(self, classe):
        return self.racine / classe

    def nom(self, classe, num):
        return f"{self.personne}_{classe}_{num:03d}.csv"

    def numeros(self, classe):
        motif = re.compile(rf"^{re.escape(self.personne)}_{re.escape(classe)}_(\d{{3,}})\.csv$")
        d = self.dossier(classe)
        return sorted(int(m.group(1)) for f in d.glob("*.csv") if (m := motif.match(f.name))) if d.exists() else []

    def compte(self, classes):
        return {c: len(self.numeros(c)) for c in classes}

    def lots(self, classes):
        """Essais ok regroupes par lot (serie ou batch), du plus recent au plus ancien."""
        out = {}
        for c in classes:
            for r in self.essais(c):
                lot = r.get("lot") or f"seuls_{r['horodatage'][:10].replace('-', '')}"
                out.setdefault(lot, []).append({**r, "classe": c})
        res = []
        for lot, rows in out.items():
            rows.sort(key=lambda r: r["horodatage"])
            par = {}
            for r in rows:
                par[r["classe"]] = par.get(r["classe"], 0) + 1
            res.append({"lot": lot, "debut": rows[0]["horodatage"], "fin": rows[-1]["horodatage"], "n": len(rows),
                        "par_classe": par, "essais": rows})
        return sorted(res, key=lambda x: x["debut"], reverse=True)   # le dernier batch lance en premier

    def essais(self, classe):
        """Lignes de essais.csv dont le fichier existe encore."""
        f = self.dossier(classe) / "essais.csv"
        if not f.exists():
            return []
        with f.open(encoding="utf-8") as fe:
            rows = list(csv.DictReader(fe))
        return [r for r in rows if (self.dossier(classe) / r["fichier"]).exists()]

    def session_courante(self, classes):
        """S1 tant qu'une classe n'a pas 50 essais, puis S2... (plafonne a S4)."""
        n = self.compte(classes)
        k = 1 + min((n[c] // ESSAIS_PAR_SESSION for c in classes), default=0)
        return min(k, N_SESSIONS)

    def prochain_numero(self, classe):
        pris = set(self.numeros(classe))
        return next(k for k in range(1, len(pris) + 2) if k not in pris)

    # -- ecriture
    @staticmethod
    def _ecrire(chemin, lignes):
        tmp = chemin.with_name(chemin.name + ".part")
        tmp.write_text(ENTETE + "\n" + "\n".join(lignes) + "\n", encoding="utf-8")
        tmp.replace(chemin)   # atomique : jamais de CSV a moitie ecrit

    def _copier(self, classe, nom, contenu):
        if contenu is None:
            return
        f = self.dossier(classe) / nom
        txt = json.dumps({k: v for k, v in contenu.items() if not k.startswith("_")}, indent=2, ensure_ascii=False) + "\n"
        if not f.exists() or f.read_text(encoding="utf-8") != txt:
            f.write_text(txt, encoding="utf-8")

    def ecrire_ok(self, classe, lignes, session, horodatage, cal=None, rep=None, alertes=(), lot=""):
        """lot : la serie ou le batch de l'essai (date de lancement), pour la revue en cartes."""
        d = self.dossier(classe)
        d.mkdir(parents=True, exist_ok=True)
        num = self.prochain_numero(classe)
        nom = self.nom(classe, num)
        self._ecrire(d / nom, lignes)
        self._copier(classe, "calibration.json", cal)
        self._copier(classe, "orientation.json", rep)
        f = d / "essais.csv"
        nouveau = not f.exists()
        if not nouveau:   # essais.csv d'une version precedente (sans la colonne lot) : on le reecrit avec les colonnes actuelles
            with f.open(encoding="utf-8") as fe:
                lu = csv.DictReader(fe)
                rows, entete = list(lu), lu.fieldnames
            if entete != COLONNES_ESSAIS:
                tmp = f.with_name("essais.csv.part")
                with tmp.open("w", newline="", encoding="utf-8") as fe:
                    w = csv.DictWriter(fe, fieldnames=COLONNES_ESSAIS, extrasaction="ignore")
                    w.writeheader()
                    w.writerows(rows)
                tmp.replace(f)
        with f.open("a", newline="", encoding="utf-8") as fe:
            w = csv.writer(fe)
            if nouveau:
                w.writerow(COLONNES_ESSAIS)
            w.writerow([nom, classe, num, session, "ok", horodatage, (cal or {}).get("_fichier", ""),
                        (rep or {}).get("_fichier", ""), " | ".join(alertes), lot])
        return nom, num

    def ecrire_rejet(self, classe, lignes, horodatage, raison, alertes=()):
        d = self.rejets / classe
        d.mkdir(parents=True, exist_ok=True)
        base = f"{self.personne}_{classe}_rejet_{horodatage.replace('-', '').replace(':', '')}"
        nom, k = f"{base}.csv", 2
        while (d / nom).exists():
            nom, k = f"{base}_{k}.csv", k + 1
        self._ecrire(d / nom, lignes)
        self._journal_rejet(classe, nom, horodatage, raison, alertes)
        return nom

    def _journal_rejet(self, classe, nom, horodatage, raison, alertes=()):
        f = self.rejets / "rejets.csv"
        nouveau = not f.exists()
        with f.open("a", newline="", encoding="utf-8") as fe:
            w = csv.writer(fe)
            if nouveau:
                w.writerow(["fichier", "classe", "horodatage", "raison", "alertes"])
            w.writerow([f"{classe}/{nom}", classe, horodatage, raison, " | ".join(alertes)])

    def annuler(self, classe, nom, raison="annule apres validation"):
        """Un essai valide par erreur part dans data/rejets ; son numero sera repris par le prochain ok."""
        src = self.dossier(classe) / nom
        if not src.exists():
            raise ValueError(f"{nom} n'existe plus")
        d = self.rejets / classe
        d.mkdir(parents=True, exist_ok=True)
        horo = dt.datetime.now().replace(microsecond=0).isoformat()
        dest = d / f"{src.stem}_annule_{horo.replace('-', '').replace(':', '')}.csv"
        src.replace(dest)
        f = self.dossier(classe) / "essais.csv"
        if f.exists():
            with f.open(encoding="utf-8") as fe:
                rows = list(csv.DictReader(fe))
            tmp = f.with_name("essais.csv.part")
            with tmp.open("w", newline="", encoding="utf-8") as fe:
                w = csv.DictWriter(fe, fieldnames=COLONNES_ESSAIS, extrasaction="ignore")
                w.writeheader()
                w.writerows(r for r in rows if r["fichier"] != nom)
            tmp.replace(f)
        self._journal_rejet(classe, dest.name, horo, raison)
        return dest.name

    def compte_rejets(self, classes, jour=None):
        f = self.rejets / "rejets.csv"
        n = {c: 0 for c in classes}
        if f.exists():
            with f.open(encoding="utf-8") as fe:
                for r in csv.DictReader(fe):
                    if r["classe"] in n and (jour is None or r["horodatage"].startswith(jour)):
                        n[r["classe"]] += 1
        return n
