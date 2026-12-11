#!/usr/bin/env python3
"""
Baguette magique : page locale de visualisation, calibration et collecte.

  pip install -r requirements.txt
  python interface_web.py                 puis ouvrir http://127.0.0.1:5000

Onglets :
  * Temps reel  : les 6 axes en direct (brut ou calibre, repere capteur ou baguette), vue 3D
  * Calibration : repere de la baguette (2 poses), biais gyro au repos, accel par 6 positions,
                  sauves dans data/calibration/
  * Collecte    : un onglet par classe (objectif 200), series et batchs melanges, un CSV par
                  mouvement : data/brut/oscar/cercle/oscar_cercle_001.csv
  * Test modele : le CNN int8 reconnait les gestes en direct (modele_direct.py)
  * Rejeu       : les gestes enregistres, listes par classe, rejoues en dessin (pointe vue de face) et en 3D

La page n'ecoute que sur 127.0.0.1 : rien n'est expose sur le reseau de l'ecole.
Toute la logique serie, qualite et fichiers vient de baguette_commun.py et calibration.py.
"""
import argparse
import csv
import datetime as dt
import json
import queue
import random
import re
import threading
import time
from collections import deque
from concurrent.futures import Future
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory
from serial.tools import list_ports

import calibration
import repere
from modele_direct import TesteurModele
from baguette_commun import (CONFIG_PROTOCOLE, ESSAIS_PAR_SESSION, GESTES_DEFAUT, GESTES_NEGATIFS, N_ECHANTILLONS,
                             N_SESSIONS, OBJECTIF_PAR_CLASSE, PAUSE_BLOC_S, PROTOCOLE_VERSION, TAILLE_BLOC, Carte,
                             Collection, code_geste_valide, controle_qualite, lignes_valides)

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
ID_VALIDE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
# Doit valoir la meme chose que VERSION dans web/app.js : sinon la page previent qu'un ancien serveur tourne
VERSION = "2026-12-11c"


class ErreurUtilisateur(Exception):
    pass


# ---------------------------------------------------------------- carte + flux temps reel

class Appareil:
    """Un seul fil parle a la carte. Le flux temps reel est une suite d'ESSAI 6000 (60 s) :
    le firmware commun n'a pas besoin d'etre modifie. Toute autre action (essai, mesure de
    calibration) interrompt le flux par STOP, s'execute, puis le flux reprend."""

    def __init__(self):
        self.carte, self.cfg, self.port = None, None, None
        self.q = queue.Queue()
        self.arret = threading.Event()
        self.live = False
        self.message = ""
        self.lock = threading.Lock()
        self.nouveau = threading.Condition(self.lock)  # reveille le flux de la page des qu'une ligne arrive
        self.buf = deque(maxlen=3000)
        self.seq = 0
        # Essai enregistre en cours : {"t0": horloge du 1er echantillon, "n": echantillons}. Envoye dans le
        # flux pour que la page surligne exactement la fenetre enregistree sur le graphe en direct.
        self.enregistrement = None
        threading.Thread(target=self._boucle, daemon=True).start()

    def connecter(self, port, baud):
        self.deconnecter()
        carte = Carte(port, baud)
        try:
            cfg = carte.info()
        except Exception:
            carte.ser.close()
            raise
        self.carte, self.cfg, self.port, self.message = carte, cfg, port, ""
        return cfg

    def deconnecter(self):
        if self.carte:
            self.live = False
            try:
                self.executer(lambda c: c.fermer(), timeout=5)
            except Exception:
                pass
        self.carte, self.cfg, self.port = None, None, None

    def executer(self, fn, timeout=30):
        if not self.carte:
            raise ErreurUtilisateur("carte non connectee")
        fut = Future()
        self.q.put((fn, fut))
        self.arret.set()
        return fut.result(timeout)

    def _pousseur(self):
        base = time.time()

        def pousser(l):
            p = l.split(",")
            if len(p) != 7:
                return
            try:
                v = [float(x) for x in p]
            except ValueError:
                return
            with self.lock:
                self.seq += 1
                self.buf.append([self.seq, round(base + v[0] / 1e6, 4)] + v[1:])
                self.nouveau.notify_all()
        pousser.base = base
        return pousser

    def essai(self, n):
        def faire(c):
            pousser = self._pousseur()
            self.enregistrement = {"t0": round(pousser.base, 4), "n": n}
            try:
                return c.essai(n, sur_ligne=pousser, messages=self._msg)
            finally:
                self.enregistrement = None
        return self.executer(faire, timeout=n / 100 + 10)

    def _msg(self, m):
        self.message = m.strip()

    def _boucle(self):
        while True:
            try:
                fn, fut = self.q.get(timeout=0.05)
            except queue.Empty:
                if self.live and self.carte:
                    self.arret.clear()
                    if self.q.empty():
                        try:
                            self.carte.essai(6000, sur_ligne=self._pousseur(), arret=self.arret, messages=self._msg)
                        except Exception as e:  # carte debranchee
                            self.live = False
                            self.message = f"liaison perdue : {e}"
                continue
            try:
                fut.set_result(fn(self.carte))
            except Exception as e:
                fut.set_exception(e)

    def attendre(self, seq, delai):
        """Bloque jusqu'a ce qu'un point plus recent que seq arrive, ou au plus delai secondes."""
        with self.nouveau:
            self.nouveau.wait_for(lambda: self.buf and self.buf[-1][0] > seq, timeout=delai)

    def depuis(self, seq):
        with self.lock:
            if self.buf and self.buf[0][0] > seq + 1:
                seq = self.buf[0][0] - 1
            return [x for x in self.buf if x[0] > seq][:1000]


# ---------------------------------------------------------------- collecte

def alerte_bloquante(a):
    """En batch, un essai avec une alerte bloquante est marque rate tout seul (puis refait plus loin).
    Les controles du depart immobile (baguette_commun.controle_depart) sont seulement des avertissements :
    leurs seuils ne sont pas encore valides sur de vraies donnees, et un faux positif ferait refaire
    l'essai en boucle. « fin coupee » aussi : le geste est la, seulement pas fini. On peut toujours
    marquer rate a la main (X)."""
    return not a.startswith(("norme accel", "depart", "fin coupee"))


PROFIL_DEFAUT = {"personne": "oscar", "main": "droite", "id_carte": "XIAO-01", "id_capteur": "MPU-01",
                 "support": "breadboard", "classes": GESTES_DEFAUT}


class Collecte:
    """Une seule personne (Oscar), un CSV par mouvement (baguette_commun.Collection). Trois facons
    d'enregistrer : un essai, une serie d'une classe, un batch melange (manches tirees au sort).
    Plafond par session : une classe ne depasse pas 50 x k tant que la session k n'est pas finie
    partout, ce qui force a melanger les classes dans le temps (sinon le test confond jour et geste)."""

    def __init__(self, appareil, dossier_brut, dossier_calib, dossier_rejets, personne):
        self.ap, self.calib = appareil, Path(dossier_calib)
        self.col = Collection(dossier_brut, dossier_rejets, personne)
        self.profil = {**PROFIL_DEFAUT, "personne": personne}
        self.profil.update({k: v for k, v in self.col.meta.items() if k in PROFIL_DEFAUT and k != "personne"})
        self.col.maj(**self.profil, format="un CSV par mouvement : personne_classe_num.csv",
                     protocole_version=PROTOCOLE_VERSION)
        self.attente, self._lignes, self._rows = None, None, None
        self.batch, self.file = None, []
        self.dans_bloc, self.pause_fin = 0, 0.0
        self.historique = []   # (classe, fichier) valides depuis le lancement : pour annuler
        self.serie = 0         # essais ok d'affilee
        self.cal = self.rep = None
        self.lock = threading.Lock()

    @property
    def classes(self):
        return self.profil["classes"]

    def maj_profil(self, d):
        with self.lock:
            if self.attente or (self.batch and not self.batch.get("fini")):
                raise ErreurUtilisateur("termine d'abord l'essai ou le batch en cours")
            p = dict(self.profil)
            if "main" in d:
                if d["main"] not in ("droite", "gauche"):
                    raise ErreurUtilisateur("main : droite ou gauche")
                p["main"] = d["main"]
            for k in ("id_carte", "id_capteur"):
                if k in d:
                    if not ID_VALIDE.match(str(d[k])):
                        raise ErreurUtilisateur(f"{k} invalide (ex : MPU-01, lettres chiffres - et _)")
                    p[k] = d[k]
            if "support" in d:
                p["support"] = str(d["support"]).strip()[:40] or "breadboard"
            if "classes" in d:
                v = d["classes"]
                cl = [x.strip().lower() for x in (v.split(",") if isinstance(v, str) else v) if x.strip()]
                cl = list(dict.fromkeys(cl))
                if not cl:
                    raise ErreurUtilisateur("garde au moins une classe")
                for x in cl:
                    if not code_geste_valide(x):
                        raise ErreurUtilisateur(f"code de classe invalide : {x!r} (minuscules, chiffres et _ seulement, sans accent)")
                p["classes"] = cl
            self.profil = p
            self.col.maj(**p)
        return self.etat()

    # -- etat de la collection
    def _reglages(self):
        """Calibration et repere actifs du capteur, relus a chaque fois (on peut les refaire dans l'autre onglet)."""
        idc = self.profil["id_capteur"]
        self.cal = calibration.derniere(self.calib, idc) if ID_VALIDE.match(idc) else None
        self.rep = repere.derniere(self.calib, idc)

    def _restes(self):
        n = self.col.compte(self.classes)
        k = self.col.session_courante(self.classes)
        plafond = min(ESSAIS_PAR_SESSION * k, OBJECTIF_PAR_CLASSE)
        return n, k, {c: max(0, plafond - n[c]) for c in self.classes}

    def _plein(self, c, n, k):
        if n[c] >= OBJECTIF_PAR_CLASSE:
            return f"{c} : objectif de {OBJECTIF_PAR_CLASSE} atteint, bravo"
        return (f"{c} a fini sa part du niveau {k} ({n[c]}/{ESSAIS_PAR_SESSION * k}) : fais les autres classes "
                f"(onglet Melange) pour ouvrir le niveau {k + 1}")

    # -- batch : une serie d'une classe, ou des manches melangees tirees au sort
    def lancer_batch(self, d):
        with self.lock:
            if not self.ap.cfg:
                raise ErreurUtilisateur("connecte d'abord la carte")
            if self.attente:
                raise ErreurUtilisateur("decide d'abord ok ou rate pour le dernier essai")
            n, k, reste = self._restes()
            classe = d.get("classe")
            try:
                if classe:
                    if classe not in self.classes:
                        raise ErreurUtilisateur(f"classe inconnue : {classe}")
                    taille = int(d.get("n", 10))
                    if not 1 <= taille <= 50:
                        raise ErreurUtilisateur("une serie fait entre 1 et 50 essais")
                    m = min(taille, reste[classe])
                    if not m:
                        raise ErreurUtilisateur(self._plein(classe, n, k))
                    plan, tailles, par_classe = [classe] * m, [m], m
                else:
                    par_classe, manches = int(d.get("par_classe", 5)), int(d.get("manches", 4))
                    if not (1 <= par_classe <= 50 and 1 <= manches <= 20):
                        raise ErreurUtilisateur("entre 1 et 50 essais par classe et par manche, entre 1 et 20 manches")
                    tailles, plan = [], []
                    for _ in range(manches):
                        man = []
                        for g in self.classes:
                            q = min(par_classe, reste[g])
                            man += [g] * q
                            reste[g] -= q
                        random.shuffle(man)
                        if man:
                            tailles.append(len(man))
                            plan += man
                    if not plan:
                        raise ErreurUtilisateur(f"niveau {k} complet pour toutes les classes" if n and min(n.values()) < OBJECTIF_PAR_CLASSE
                                                else "objectif atteint partout")
            except ValueError:
                raise ErreurUtilisateur("des nombres, s'il te plait")
            self.file = plan
            self.dans_bloc, self.pause_fin = 0, 0.0
            self.batch = {"mode": "serie" if classe else "melange", "classe": classe, "par_classe": par_classe,
                          "manches": len(tailles), "tailles": tailles, "manche": 1, "reste_manche": tailles[0],
                          "ok": 0, "rates": 0, "total": len(plan), "debut": time.time(),
                          "lot": dt.datetime.now().strftime("%Y%m%dT%H%M%S")}
        return self.etat()

    def arreter_batch(self):
        with self.lock:
            self.batch, self.file = None, []
        return self.etat()

    # -- un essai : capture, puis ok (fichier numerote) ou rate (data/rejets)
    def enregistrer(self, geste):
        with self.lock:
            if not self.ap.cfg:
                raise ErreurUtilisateur("connecte d'abord la carte")
            if self.attente:
                raise ErreurUtilisateur("decide d'abord ok ou rate pour le dernier essai")
            if geste not in self.classes:
                raise ErreurUtilisateur(f"classe inconnue : {geste}")
            if time.time() < self.pause_fin:
                raise ErreurUtilisateur("pause entre deux blocs en cours")
            b = self.batch
            if b and not b.get("fini") and self.file and geste != self.file[0]:
                raise ErreurUtilisateur(f"batch en cours : le geste tire au sort est {self.file[0]}")
            n, k, reste = self._restes()
            if not reste[geste]:
                raise ErreurUtilisateur(self._plein(geste, n, k))
            self._reglages()
            lignes, err_i2c = self.ap.essai(N_ECHANTILLONS)
            horo = dt.datetime.now().replace(microsecond=0).isoformat()
            alertes, rows = controle_qualite(geste, lignes, int(self.ap.cfg["accel_range_g"]), int(self.ap.cfg["gyro_range_dps"]),
                                             cal=self.cal)
            if err_i2c:
                alertes.append(f"{err_i2c} erreurs I2C pendant l'essai")
            self.col.compter_frequence(rows)
            num = self.col.prochain_numero(geste)
            self._lignes, self._rows = lignes, rows
            self.attente = {"classe": geste, "geste": geste, "essai": num, "fichier": self.col.nom(geste, num),
                            "session": f"S{k}", "horodatage": horo, "alertes": alertes,
                            "bloquant": any(alerte_bloquante(a) for a in alertes),
                            "avertissements": [a for a in alertes if not alerte_bloquante(a)]}
            return {**self.attente, "lignes": rows}

    def statut(self, statut):
        with self.lock:
            a = self.attente
            if not a:
                raise ErreurUtilisateur("aucun essai en attente")
            if statut not in ("ok", "rate"):
                raise ErreurUtilisateur("statut : ok ou rate")
            g, b = a["classe"], self.batch
            if statut == "ok":
                lot = b["lot"] if b and not b.get("fini") else ""   # essai seul : regroupe par jour dans la revue
                nom, num = self.col.ecrire_ok(g, self._lignes, a["session"], a["horodatage"], self.cal, self.rep, a["alertes"], lot)
                self.historique.append((g, nom))
                self.serie += 1
                if self.serie > self.col.meta.get("record_serie", 0):
                    self.col.maj(record_serie=self.serie)
                res = {"statut": "ok", "classe": g, "fichier": nom, "num": num, "session": a["session"]}
            else:
                nom = self.col.ecrire_rejet(g, self._lignes, a["horodatage"], "rate", a["alertes"])
                self.serie = 0
                res = {"statut": "rate", "classe": g, "fichier": nom}
            if g in self.file:
                self.file.remove(g)
                if statut == "rate" and b:   # refait plus loin dans la meme manche, pas tout de suite
                    fin = b["reste_manche"] - 1
                    self.file.insert(random.randint(min(1, fin), fin), g)
            if b and not b.get("fini"):
                if statut == "ok":
                    b["ok"] += 1
                    b["reste_manche"] -= 1
                    if b["reste_manche"] <= 0 and b["manche"] < b["manches"]:
                        b["manche"] += 1
                        b["reste_manche"] = b["tailles"][b["manche"] - 1]
                else:
                    b["rates"] += 1
                if not self.file:
                    b["fini"] = time.time()
            if statut == "ok":
                self.dans_bloc += 1
                if self.dans_bloc >= TAILLE_BLOC and self.file and not (b and b.get("fini")):
                    self.pause_fin, self.dans_bloc = time.time() + PAUSE_BLOC_S, 0
            self.attente, self._lignes, self._rows = None, None, None
        return {**self.etat(), "resultat": res}

    def essai_en_attente(self):
        """L'essai qui attend ok / rate, avec ses lignes : la page le rouvre apres un rechargement,
        sinon tous ses boutons restent grises (le serveur refuse un nouvel essai tant qu'on n'a pas tranche)."""
        with self.lock:
            return {**self.attente, "lignes": self._rows} if self.attente else {"attente": None}

    def annuler(self):
        """Le dernier essai valide part dans data/rejets (geste rate mais valide trop vite)."""
        with self.lock:
            if self.attente:
                raise ErreurUtilisateur("decide d'abord ok ou rate pour l'essai en cours")
            if not self.historique:
                raise ErreurUtilisateur("rien a annuler (seulement les essais valides depuis le lancement de la page)")
            g, nom = self.historique.pop()
            try:
                self.col.annuler(g, nom)
            except ValueError as e:
                raise ErreurUtilisateur(str(e))
            self.serie = 0
            b = self.batch
            if b and not b.get("fini"):   # le batch le refera
                self.file.insert(random.randint(0, len(self.file)), g)
                b["ok"] -= 1
                b["reste_manche"] += 1
        return {**self.etat(), "annule": nom}

    def passer_pause(self):
        self.pause_fin = 0.0
        return self.etat()

    def exemple(self, classe):
        """Le dernier essai ok d'une classe (fantome sur le graphe en direct)."""
        if classe not in self.classes:
            raise ErreurUtilisateur(f"classe inconnue : {classe}")
        rows = self.col.essais(classe)
        if not rows:
            return {"classe": classe, "lignes": None}
        f = self.col.dossier(classe) / rows[-1]["fichier"]
        lignes = f.read_text(encoding="utf-8").splitlines()[1:]
        return {"classe": classe, "fichier": f.name, "lignes": lignes_valides(lignes)}

    # -- rejeu : les fichiers ranges dans data/brut/<personne>/<classe>/
    FICHIER_OK = re.compile(r"^[a-z0-9]+_[a-z0-9_]+_\d{3,}\.csv$")
    JSON_OK = re.compile(r"^[A-Za-z0-9_.-]+\.json$")

    def fichiers(self):
        """Essais ok par classe : classes du profil d'abord, puis les autres dossiers de classe trouves."""
        autres = sorted(d.name for d in self.col.racine.iterdir()
                        if d.is_dir() and d.name not in self.classes and code_geste_valide(d.name)) if self.col.racine.exists() else []
        out = {}
        for c in self.classes + autres:
            rows = {r["fichier"]: r for r in self.col.essais(c)}
            out[c] = [{"fichier": self.col.nom(c, n), "num": n,
                       "session": rows.get(self.col.nom(c, n), {}).get("session", ""),
                       "horodatage": rows.get(self.col.nom(c, n), {}).get("horodatage", "")}
                      for n in self.col.numeros(c)]
        racine = self.col.racine
        return {"classes": self.classes + autres, "fichiers": out,
                "dossier": str(racine.relative_to(RACINE)) if racine.is_relative_to(RACINE) else str(racine)}

    def fichier(self, classe, nom):
        """Un CSV, avec la calibration et le repere de son essai (sinon les copies du dossier, sinon les actifs)."""
        if not code_geste_valide(classe) or not self.FICHIER_OK.match(nom):
            raise ErreurUtilisateur("nom de fichier invalide")
        f = self.col.dossier(classe) / nom
        if not f.is_file():
            raise ErreurUtilisateur(f"{classe}/{nom} introuvable")
        row = next((r for r in self.col.essais(classe) if r["fichier"] == nom), {})
        self._reglages()

        def lire(nom_json, copie, actif):
            for c in ([self.calib / nom_json] if nom_json and self.JSON_OK.match(nom_json) else []) + [self.col.dossier(classe) / copie]:
                if c.is_file():
                    return json.loads(c.read_text(encoding="utf-8")), c.name
            return (actif, "actif") if actif else (None, None)
        cal, src_cal = lire(row.get("calibration"), "calibration.json", self.cal)
        rep, src_rep = lire(row.get("orientation"), "orientation.json", self.rep)
        return {"nom": nom, "classe": classe, "texte": f.read_text(encoding="utf-8"), "session": row.get("session", ""),
                "horodatage": row.get("horodatage", ""), "calibration": cal, "orientation": rep,
                "sources": {"calibration": src_cal, "orientation": src_rep}}

    def rejeter(self, classe, nom):
        """Depuis le rejeu : un geste enregistre qui n'aurait pas du l'etre part dans data/rejets."""
        if not code_geste_valide(classe) or not self.FICHIER_OK.match(nom):
            raise ErreurUtilisateur("nom de fichier invalide")
        with self.lock:
            if self.attente or (self.batch and not self.batch.get("fini")):
                raise ErreurUtilisateur("termine d'abord l'essai ou le batch en cours")
            try:
                dest = self.col.annuler(classe, nom, "rejete depuis le rejeu")
            except ValueError as e:
                raise ErreurUtilisateur(str(e))
            self.historique = [h for h in self.historique if h != (classe, nom)]
        return {"rejete": nom, "vers": f"data/rejets/{self.col.personne}/{classe}/{dest}", **self.fichiers()}

    def lots(self, n=12):
        l = self.col.lots(self.classes)
        return {"lots": [{**x, "essais": [{k: r.get(k, "") for k in ("classe", "fichier", "num_echantillon", "session", "horodatage", "alertes")}
                                           for r in x["essais"]]} for x in l[:n]]}

    def etat(self):
        cfg = self.ap.cfg
        n, k, reste = self._restes()
        self._reglages()
        jour = dt.date.today().isoformat()
        essais = {c: self.col.essais(c) for c in self.classes}
        derniers = sorted((r for c in self.classes for r in essais[c]), key=lambda r: r["horodatage"])[-6:][::-1]
        alertes, cal, rep = [], self.cal, self.rep
        if cal is None:
            alertes.append(f"aucune calibration pour {self.profil['id_capteur']} : onglet Calibration (les fichiers restent bruts, "
                           "mais le controle du depart immobile est moins juste)")
        else:
            if cal["date"][:10] != jour:
                alertes.append(f"calibration du {cal['date'][:10]} : le biais gyro derive d'un jour a l'autre, refais au moins l'etape gyro (3 s)")
            if cfg and (cal["accel_range_g"], cal["gyro_range_dps"]) != (int(cfg["accel_range_g"]), int(cfg["gyro_range_dps"])):
                alertes.append("la calibration a ete faite avec d'autres plages que la carte actuelle : refais la")
        if rep is None:
            alertes.append("repere de la baguette pas encore mesure (onglet Calibration, 2 poses de 2 s) : "
                           "les axes affiches sont ceux du capteur")
        if cfg and {kk: int(cfg[kk]) for kk in CONFIG_PROTOCOLE} != CONFIG_PROTOCOLE:
            alertes.append("configuration de la carte differente du protocole (8 g, 1000 deg/s, 100 Hz) : reflasher le firmware commun")
        racine = self.col.racine
        return {
            "pret": bool(cfg), "profil": self.profil,
            "dossier": str(racine.relative_to(RACINE)) if racine.is_relative_to(RACINE) else str(racine),
            "classes": self.classes, "objectif": OBJECTIF_PAR_CLASSE, "par_session": ESSAIS_PAR_SESSION,
            "n_sessions": N_SESSIONS, "session": f"S{k}", "n_session": k,
            "compte": n, "reste_session": reste,
            "jour": {c: sum(1 for r in essais[c] if r["horodatage"].startswith(jour)) for c in self.classes},
            "rates_jour": self.col.compte_rejets(self.classes, jour),
            "serie": self.serie, "record": self.col.meta.get("record_serie", 0),
            "propose": self.file[0] if self.file else None, "restants": len(self.file),
            "pause_restante": max(0, round(self.pause_fin - time.time())),
            "attente": self.attente, "batch": self.batch, "taille_bloc": TAILLE_BLOC, "pause_bloc_s": PAUSE_BLOC_S,
            "alertes": alertes,
            "calibration": cal.get("_fichier") if cal else None,
            "orientation": {"fichier": rep.get("_fichier"), "lisible": rep["lisible"]} if rep else None,
            "derniers": [{k2: r[k2] for k2 in ("fichier", "classe", "session", "horodatage")} for r in derniers],
            "peut_annuler": bool(self.historique), "freq_mesuree_hz": self.col.meta.get("freq_mesuree_hz"),
        }


# ---------------------------------------------------------------- calibration et repere (brouillons en memoire)

class AtelierCalibration:
    def __init__(self, appareil, dossier_calib):
        self.ap, self.dossier = appareil, Path(dossier_calib)
        self.mesures = {}        # calibration : gyro + poses rangees sous l'axe du capteur qui voit la gravite
        self.poses_repere = {}   # repere : pointe_haut, a_plat

    def mesurer(self, etape):
        codes = ["gyro"] + [c for c, *_ in calibration.POSITIONS]
        if etape not in codes:
            raise ErreurUtilisateur(f"etape inconnue : {etape}")
        n = calibration.N_GYRO if etape == "gyro" else calibration.N_POSE
        lignes, _ = self.ap.essai(n)
        m = calibration.mesure_statique(lignes_valides(lignes))
        if etape == "gyro":
            m["acceptee"] = not m["problemes"]
            if m["acceptee"]:
                self.mesures["gyro"] = {k: v for k, v in m.items() if k != "acceptee"}
            return m
        # La pose est reconnue a l'axe du capteur qui voit la gravite : marche quel que soit le montage
        code = m.get("axe_dominant")
        m.update(demande=etape, code=code, acceptee=bool(code) and not m["problemes"])
        if m["acceptee"]:
            self.mesures[code] = {k: v for k, v in m.items() if k not in ("acceptee", "demande", "code")}
        return m

    def mesurer_repere(self, pose):
        if pose not in [c for c, *_ in repere.POSES]:
            raise ErreurUtilisateur(f"pose inconnue : {pose}")
        rows = lignes_valides(self.ap.essai(repere.N_POSE)[0])
        mp = repere.mesurer_pose(rows)
        mp["acceptee"] = not mp["problemes"]
        if mp["acceptee"]:
            self.poses_repere[pose] = {k: v for k, v in mp.items() if k not in ("acceptee", "problemes")}
            m = calibration.mesure_statique(rows)   # la meme pose sert aussi a la calibration accel
            if not m["problemes"]:
                self.mesures[m["axe_dominant"]] = m
        else:
            self.poses_repere.pop(pose, None)
        return mp

    def calculer_repere(self, d):
        for k in ("id_capteur", "id_carte"):
            if not ID_VALIDE.match(d.get(k, "")):
                raise ErreurUtilisateur(f"{k} invalide (ex : MPU-01)")
        try:
            rep = repere.calculer(dict(self.poses_repere), d["id_capteur"], d["id_carte"])
        except ValueError as e:
            raise ErreurUtilisateur(str(e))
        rep["_fichier"] = repere.sauver(rep, self.dossier).name
        return rep

    def calculer(self, d):
        if not self.ap.cfg:
            raise ErreurUtilisateur("carte non connectee")
        for k in ("id_capteur", "id_carte"):
            if not ID_VALIDE.match(d.get(k, "")):
                raise ErreurUtilisateur(f"{k} invalide (ex : MPU-01)")
        methode = d.get("methode")
        base = calibration.derniere(self.dossier, d["id_capteur"]) if methode == "gyro_seul" else None
        try:
            cal = calibration.calculer(dict(self.mesures), methode, d["id_capteur"], d["id_carte"], self.ap.cfg, base)
        except ValueError as e:
            raise ErreurUtilisateur(str(e))
        f = calibration.sauver(cal, self.dossier)
        cal["_fichier"] = f.name
        return cal

    def etat(self, rep=None):
        return {"mesures": self.mesures, "poses_repere": self.poses_repere,
                "repere_poses": [{"code": c, "consigne": t} for c, t, _ in repere.POSES],
                "positions": [{"code": c, "consigne": repere.pose_pour_axe_capteur(rep, c) or t, "traduite": bool(rep)}
                              for c, t, *_ in calibration.POSITIONS]}


# ---------------------------------------------------------------- diagnostic du port serie

PUCES_USB = {0x303A: "Espressif (USB natif de l'ESP32 S3)", 0x1A86: "WCH CH340/CH343 (prise UART)",
             0x10C4: "Silicon Labs CP210x (prise UART)", 0x0403: "FTDI (adaptateur UART)"}


def puce_usb(vid):
    return PUCES_USB.get(vid, "") if vid is not None else ""


def diagnostic():
    """Pourquoi la carte n'apparait pas ? Renvoie une liste de constats {niveau, titre, conseil}."""
    import os
    import platform
    import shutil
    sysname = platform.system()
    constats, vus = [], []
    ports = [p for p in list_ports.comports() if p.vid is not None]
    if sysname == "Linux":
        # Peripheriques USB vus par le noyau, sans dependre de lsusb
        for d in Path("/sys/bus/usb/devices").glob("*"):
            try:
                vid = int((d / "idVendor").read_text().strip(), 16)
            except (OSError, ValueError):
                continue
            if vid in PUCES_USB:
                prod = (d / "product").read_text().strip() if (d / "product").exists() else ""
                vus.append({"vid": vid, "nom": PUCES_USB[vid], "produit": prod})
        try:
            import grp
            groupes = {grp.getgrgid(g).gr_name for g in os.getgroups()}
        except Exception:
            groupes = set()
        if os.geteuid() != 0 and "dialout" not in groupes and "uucp" not in groupes:
            constats.append({"niveau": "alerte", "titre": "Ton utilisateur n'est pas dans le groupe dialout",
                             "conseil": "Le port sera refuse a l'ouverture. Lance  sudo usermod -aG dialout $USER  puis ferme et rouvre ta session (ou redemarre)."})
        for p in ports:
            if not os.access(p.device, os.R_OK | os.W_OK):
                constats.append({"niveau": "alerte", "titre": f"Pas le droit d'ouvrir {p.device}",
                                 "conseil": "Meme cause que dialout : ajoute toi au groupe puis reconnecte ta session."})
        if any(v["vid"] == 0x1A86 for v in vus) and not any(p.vid == 0x1A86 for p in ports) and shutil.which("brltty"):
            constats.append({"niveau": "alerte", "titre": "brltty capture la puce CH340/CH343",
                             "conseil": "Bug connu d'Ubuntu : le service pour plages braille vole le port. Lance  sudo apt remove brltty  puis rebranche la carte."})
        if any(v["vid"] == 0x303A for v in vus) and not any(p.vid == 0x303A for p in ports):
            constats.append({"niveau": "alerte", "titre": "La puce Espressif est vue en USB mais sans port serie",
                             "conseil": "Debranche et rebranche. Si la carte est bloquee en mode telechargement, appuie sur RESET."})
    if not ports and not vus:
        constats.append({"niveau": "alerte", "titre": "Aucune carte USB detectee",
                         "conseil": "Cause n.1 : un cable qui ne fait que charger (sans fils de donnees). Essaie un autre cable, celui qui marche avec l'IDE Arduino. "
                                    "Verifie aussi que la carte s'allume et essaie un autre port USB du PC."})
    constats.append({"niveau": "info", "titre": "Quelle prise de l'ESP32 S3 ?",
                     "conseil": "La DevKit a deux prises. USB (natif) : /dev/ttyACM0, il faut USB CDC On Boot = Enabled dans l'IDE Arduino au moment du flash. "
                                "UART ou COM : /dev/ttyUSB0, marche toujours. Si le port apparait mais que la connexion dit pas de reponse a INFO, "
                                "c'est souvent CDC On Boot desactive, le firmware pas flashe, ou le moniteur serie de l'IDE Arduino encore ouvert."})
    return {"systeme": sysname, "ports_usb": [p.device for p in ports], "usb_vus": vus, "constats": constats}


# ---------------------------------------------------------------- application web

def creer_app(dossier_brut, dossier_calib, dossier_rejets, personne="oscar"):
    app = Flask(__name__, static_folder=None)
    ap = Appareil()
    col = Collecte(ap, dossier_brut, dossier_calib, dossier_rejets, personne)
    atel = AtelierCalibration(ap, dossier_calib)
    testeur = TesteurModele(ap)
    app.config.update(APPAREIL=ap, COLLECTE=col, ATELIER=atel, TESTEUR=testeur)

    @app.errorhandler(ErreurUtilisateur)
    def _err(e):
        return jsonify(erreur=str(e)), 400

    @app.errorhandler(Exception)
    def _err2(e):
        if hasattr(e, "code") and hasattr(e, "get_response"):
            return e
        return jsonify(erreur=f"{type(e).__name__} : {e}"), 500

    @app.get("/")
    def index():
        return send_from_directory(ICI / "web", "index.html")

    @app.get("/web/<path:f>")
    def statique(f):
        return send_from_directory(ICI / "web", f)

    @app.get("/api/etat")
    def etat():
        return jsonify(version=VERSION, connecte=bool(ap.carte), port=ap.port, cfg=ap.cfg, live=ap.live, message=ap.message,
                       gestes_defaut=GESTES_DEFAUT, gestes_negatifs=GESTES_NEGATIFS,
                       objectif=OBJECTIF_PAR_CLASSE, n_sessions=N_SESSIONS, taille_bloc=TAILLE_BLOC,
                       dossier_brut=str(dossier_brut), dossier_calib=str(dossier_calib))

    @app.get("/api/ports")
    def ports():
        out = []
        for p in list_ports.comports():
            usb = p.vid is not None or re.search(r"ttyACM|ttyUSB|usbmodem|usbserial|pts/", p.device) is not None
            out.append({"port": p.device, "desc": p.description if p.description != "n/a" else "",
                        "usb": usb, "fabricant": puce_usb(p.vid)})
        out.sort(key=lambda x: (not x["usb"], x["port"]))
        return jsonify(out)

    @app.get("/api/diagnostic")
    def diag():
        return jsonify(diagnostic())

    @app.post("/api/connexion")
    def connexion():
        d = request.get_json(force=True)
        if d.get("port"):
            try:
                cfg = ap.connecter(d["port"], int(d.get("baud") or 115200))
            except Exception as e:
                m = str(e)
                if "Permission denied" in m or "Errno 13" in m:
                    m += " : ajoute toi au groupe dialout (voir le diagnostic)"
                elif "rien recu" in m:
                    m += (". La carte n'envoie rien : soit le firmware baguette_collecte n'est pas flashe, soit USB CDC On Boot "
                          "etait sur Disabled au flash (menu Outils de l'IDE Arduino). Test rapide : moniteur serie de l'IDE a 115200, "
                          "tape INFO puis Entree ; s'il repond, ferme le moniteur et reessaie ici.")
                elif "busy" in m.lower() or "Errno 16" in m:
                    m += " : le port est deja ouvert ailleurs (moniteur serie Arduino ?)"
                raise ErreurUtilisateur(f"connexion impossible : {m}")
            return jsonify(cfg=cfg)
        ap.deconnecter()
        return jsonify(cfg=None)

    @app.post("/api/live")
    def live():
        if not ap.carte:
            raise ErreurUtilisateur("carte non connectee")
        ap.live = bool(request.get_json(force=True).get("on"))
        if not ap.live:
            ap.arret.set()
        return jsonify(live=ap.live)

    @app.get("/api/flux")
    def flux():
        seq = int(request.args.get("depuis", 0))

        def gen():
            # Envoi des que les lignes arrivent (et non plus par paquets toutes les 50 ms) : la page
            # recoit ~100 messages/s de 1 ou 2 points, au lieu de 20/s de 5 points qui faisaient sauter les courbes.
            # Sans donnees, un message toutes les 0,25 s garde l'etat (live, msg) a jour.
            nonlocal seq
            while True:
                ap.attendre(seq, 0.25)
                time.sleep(0.004)  # regroupe les lignes arrivees dans le meme paquet USB
                pts = ap.depuis(seq)
                if pts:
                    seq = pts[-1][0]
                yield f"data: {json.dumps({'p': pts, 'live': ap.live, 'msg': ap.message, 'enr': ap.enregistrement})}\n\n"
        return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})

    # -- calibration
    @app.get("/api/calib")
    def calib_etat():
        idc = request.args.get("id_capteur", "")
        ok = ID_VALIDE.match(idc)
        cal = calibration.derniere(dossier_calib, idc) if ok else None
        rp = repere.derniere(dossier_calib, idc) if ok else None
        return jsonify(atelier=atel.etat(rp), active=cal, repere=rp)

    @app.post("/api/repere/mesure")
    def repere_mesure():
        return jsonify(atel.mesurer_repere(request.get_json(force=True).get("pose")))

    @app.post("/api/repere/calculer")
    def repere_calculer():
        return jsonify(atel.calculer_repere(request.get_json(force=True)))

    @app.post("/api/repere/effacer")
    def repere_effacer():
        atel.poses_repere.clear()
        return jsonify(ok=True)

    @app.post("/api/calib/mesure")
    def calib_mesure():
        return jsonify(atel.mesurer(request.get_json(force=True).get("etape")))

    @app.post("/api/calib/effacer")
    def calib_effacer():
        atel.mesures.clear()
        return jsonify(atel.etat())

    @app.post("/api/calib/calculer")
    def calib_calculer():
        return jsonify(atel.calculer(request.get_json(force=True)))

    # -- collecte
    @app.get("/api/collecte")
    def collecte_etat():
        return jsonify(col.etat())

    @app.post("/api/collecte/profil")
    def collecte_profil():
        return jsonify(col.maj_profil(request.get_json(force=True)))

    @app.get("/api/exemple")
    def exemple():
        return jsonify(col.exemple(request.args.get("classe", "")))

    @app.post("/api/annuler")
    def annuler():
        return jsonify(col.annuler())

    @app.get("/api/fichiers")
    def fichiers():
        return jsonify(col.fichiers())

    @app.get("/api/lots")
    def lots():
        return jsonify(col.lots())

    @app.post("/api/rejeter")
    def rejeter():
        d = request.get_json(force=True)
        return jsonify(col.rejeter(d.get("classe", ""), d.get("fichier", "")))

    @app.get("/api/fichier")
    def fichier():
        return jsonify(col.fichier(request.args.get("classe", ""), request.args.get("nom", "")))

    @app.get("/api/attente")
    def attente():
        return jsonify(col.essai_en_attente())

    @app.post("/api/essai")
    def essai():
        return jsonify(col.enregistrer(request.get_json(force=True).get("geste", "")))

    @app.post("/api/statut")
    def statut():
        return jsonify(col.statut(request.get_json(force=True).get("statut")))

    @app.post("/api/batch")
    def batch_lancer():
        return jsonify(col.lancer_batch(request.get_json(force=True)))

    @app.post("/api/batch/arreter")
    def batch_arreter():
        return jsonify(col.arreter_batch())

    @app.post("/api/pause/passer")
    def pause_passer():
        return jsonify(col.passer_pause())

    # -- test du modele en direct
    @app.get("/api/modele")
    def modele_etat():
        testeur.activer()
        return jsonify(testeur.etat_page(int(request.args.get("depuis", 0))))

    @app.post("/api/modele/reglages")
    def modele_reglages():
        d = request.get_json(force=True)
        testeur.regler(d.get("seuil"), d.get("depart"))
        return jsonify(testeur.etat_page(10 ** 9))

    return app


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sortie", default=str(RACINE / "data" / "brut"), help="dossier des essais ok (defaut data/brut)")
    p.add_argument("--rejets", default=str(RACINE / "data" / "rejets"), help="essais rates ou annules (hors de data/brut)")
    p.add_argument("--calibrations", default=str(RACINE / "data" / "calibration"), help="calibrations et reperes")
    p.add_argument("--personne", default="oscar", help="code de la personne qui enregistre (dans les noms de fichiers)")
    p.add_argument("--port-web", type=int, default=5000)
    a = p.parse_args()
    app = creer_app(Path(a.sortie), Path(a.calibrations), Path(a.rejets), a.personne)
    import socket
    with socket.socket() as so:
        if so.connect_ex(("127.0.0.1", a.port_web)) == 0:
            print(f"ERREUR : un serveur tourne deja sur le port {a.port_web} (sans doute une ANCIENNE version de cette page).")
            print("  Ferme son terminal, ou lance :  pkill -f interface_web.py   puis relance.")
            raise SystemExit(1)
    print(f"Page locale : http://127.0.0.1:{a.port_web}   (version {VERSION}, Ctrl+C pour arreter)")
    app.run(host="127.0.0.1", port=a.port_web, threaded=True, debug=False)


if __name__ == "__main__":
    main()
