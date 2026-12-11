#!/usr/bin/env python3
"""
Baguette magique : script de collecte commun (protocole de collecte v0.1)
https://claude.ai/artifact/BwiTXCfaZKoLWJkhXsXjCm

Installation : pip install -r requirements.txt
Exemple :
  python capture_geste.py --port COM5 --groupe 3 --personne 7 --session 1 --main droite \
      --id-carte ESP-03 --id-capteur MPU-03 --support regle_30cm

Ce que fait le script :
  1. lit la configuration du capteur (commande INFO du firmware)
  2. fait le test de repere (a plat : az ~ +1 g ; pointe au plafond : ax ~ +1 g)
  3. tire un ordre aleatoire des gestes, par blocs de 10 essais, 30 s de pause entre blocs
  4. pour chaque essai : affiche le geste, compte 3, 2, 1, enregistre 2 s (200 lignes),
     fait les controles qualite, puis Entree = ok, x = rate (le fichier est garde,
     l'essai est remis dans la file), q = quitter (la session peut etre reprise)
  5. ecrit G03_P07_S1/ avec G03_P07_S1_cercle_012.csv..., session.json et essais.csv,
     puis un resume de la session et le cumul sur S1 a S4
  6. copie dans la session la derniere calibration du capteur (data/calibration/),
     sans jamais modifier les CSV, qui restent bruts

Volume : 200 essais ok par geste et par personne, en 4 sessions (--session 1 a 4) de 50.
Relancer la meme commande (meme --session) reprend la session la ou elle s'est arretee.
La page locale (interface_web.py) fait la meme chose avec des graphiques.
"""
import argparse
import datetime as dt
import math
import random
import statistics
import sys
import time
from pathlib import Path

import calibration
from baguette_commun import (CONFIG_PROTOCOLE, ESSAIS_PAR_SESSION, GESTES_DEFAUT, GESTES_NEGATIFS, N_SESSIONS,
                             PAUSE_BLOC_S, TAILLE_BLOC, TAUX_MIN_OK, Carte, Session, code_geste_valide,
                             controle_qualite, lignes_valides)


# ---------------------------------------------------------------- test de repere

def moyenne_axes(carte, n=100):
    rows = lignes_valides(carte.essai(n)[0])
    if not rows:
        return None
    return [statistics.mean(r[i] for r in rows) for i in (1, 2, 3)]


def test_repere(carte):
    print("\n=== Test de repere ===")
    input("Pose la baguette A PLAT et immobile, puce vers le haut, puis Entree > ")
    m1 = moyenne_axes(carte)
    input("Tiens la baguette POINTE VERS LE PLAFOND, immobile, puis Entree > ")
    m2 = moyenne_axes(carte)
    if m1 is None or m2 is None:
        print("  Aucune donnee recue.")
        return False
    print(f"  a plat   : ax={m1[0]:+.2f} ay={m1[1]:+.2f} az={m1[2]:+.2f} (attendu 0, 0, +1)")
    print(f"  verticale: ax={m2[0]:+.2f} ay={m2[1]:+.2f} az={m2[2]:+.2f} (attendu +1, 0, 0)")
    ok = (abs(m1[2] - 1) < 0.15 and abs(m1[0]) < 0.15 and abs(m1[1]) < 0.15
          and abs(m2[0] - 1) < 0.15 and abs(m2[1]) < 0.15 and abs(m2[2]) < 0.15)
    if ok:
        print("  Repere OK.")
    else:
        print("  Repere FAUX : on corrige le MONTAGE (orientation du module), pas le code.")
    return ok


# ---------------------------------------------------------------- session

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", required=True)
    p.add_argument("--groupe", type=int, required=True, help="numero de groupe (attribue par le prof)")
    p.add_argument("--personne", type=int, required=True, help="numero de personne (attribue par le prof)")
    p.add_argument("--main", choices=["droite", "gauche"], required=True)
    p.add_argument("--id-carte", required=True, help="ex : ESP-03")
    p.add_argument("--id-capteur", required=True, help="ex : MPU-03")
    p.add_argument("--support", default="regle_30cm")
    p.add_argument("--session", type=int, required=True, choices=range(1, N_SESSIONS + 1), help="numero de session, 1 a 4")
    p.add_argument("--essais", type=int, default=ESSAIS_PAR_SESSION, help="essais ok vises par geste dans cette session")
    p.add_argument("--gestes", default=",".join(GESTES_DEFAUT), help="codes des gestes separes par des virgules")
    p.add_argument("--avec-negatifs", action="store_true", help="ajoute repos et autre (pas encore valides par la classe)")
    p.add_argument("--remarques", default="")
    p.add_argument("--sortie", default=".", help="dossier ou creer le dossier de session (ex : data/brut)")
    p.add_argument("--calibrations", default=None,
                   help="dossier des calibrations (defaut : <sortie>/../calibration)")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--sans-test-repere", action="store_true", help="seulement si le test est deja fait aujourd'hui")
    a = p.parse_args()
    GESTES = [x.strip().lower() for x in a.gestes.split(",") if x.strip()]
    if a.avec_negatifs:
        GESTES += [x for x in GESTES_NEGATIFS if x not in GESTES]
    for x in GESTES:
        if not code_geste_valide(x):
            p.error(f"code geste invalide : {x!r} (minuscules, chiffres et _ seulement, sans accent)")

    session = Session(a.sortie, a.groupe, a.personne, a.session)
    carte = Carte(a.port, a.baud)
    cfg = carte.info()
    print("Carte :", " ".join(f"{k}={v}" for k, v in cfg.items()))
    accel_g, gyro_dps = int(cfg["accel_range_g"]), int(cfg["gyro_range_dps"])
    if {k: int(cfg[k]) for k in CONFIG_PROTOCOLE} != CONFIG_PROTOCOLE:
        print("ATTENTION : configuration differente du protocole (8 g, 1000 deg/s, 100 Hz). Reflasher le firmware commun.")

    deja = session.essais()
    if deja:
        print(f"Reprise de la session : {len(deja)} essais deja enregistres.")

    if a.sans_test_repere and "test_repere_ok" in session.meta:
        repere = session.meta["test_repere_ok"]
    else:
        repere = test_repere(carte)
        if not repere and input("Continuer quand meme ? (o/N) > ").strip().lower() != "o":
            return 1

    session.remplir_meta(cfg, a.main, a.id_carte, a.id_capteur, a.support, a.remarques, repere, GESTES)
    session.maj(outil_collecte="capture_geste.py", essais_vises_par_geste=a.essais)

    dossier_calib = Path(a.calibrations) if a.calibrations else Path(a.sortie).resolve().parent / "calibration"
    cal = calibration.derniere(dossier_calib, a.id_capteur)
    calibration.associer_a_session(session, cal)
    if cal:
        print(f"Calibration associee : {cal['_fichier']} ({cal['methode_accel']}, {cal['date']}). Les CSV restent bruts.")
    else:
        print(f"ATTENTION : aucune calibration pour {a.id_capteur} dans {dossier_calib}. "
              "Fais-la avec la page locale (onglet Calibration) avant de collecter.")

    ok_par_geste, _ = session.compte(GESTES)
    file_attente = [x for x in GESTES for _ in range(max(0, a.essais - ok_par_geste[x]))]
    random.shuffle(file_attente)
    dans_bloc = 0

    print(f"\n{len(file_attente)} essais a faire. Pose neutre : coude a 90 deg, baguette horizontale devant toi, puce vers le haut.")
    while file_attente:
        if dans_bloc == TAILLE_BLOC:
            print(f"\nPause de {PAUSE_BLOC_S} s, secoue le bras.")
            time.sleep(PAUSE_BLOC_S)
            dans_bloc = 0
        geste = file_attente.pop(0)
        reste = len(file_attente) + 1
        rep = input(f"\n[{reste} restants] Geste : >>> {geste.upper()} <<<   Entree pour lancer, q pour quitter > ").strip().lower()
        if rep == "q":
            file_attente.insert(0, geste)
            break
        for i in (3, 2, 1):
            print(f"  {i}...", flush=True)
            time.sleep(0.7)
        print("  GO !", flush=True)
        lignes, err_i2c = carte.essai()
        horo = dt.datetime.now().replace(microsecond=0).isoformat()

        alertes, rows = controle_qualite(geste, lignes, accel_g, gyro_dps, cal=cal)
        if err_i2c:
            alertes.append(f"{err_i2c} erreurs I2C pendant l'essai")
        session.compter_frequence(rows)
        nom, num = session.ecrire_essai(geste, lignes)

        for al in alertes:
            print("  ALERTE : " + al)
        choix = input(f"  Essai ok ? Entree = ok, x = rate{' (rate conseille)' if alertes else ''} > ").strip().lower()
        statut = "rate" if choix == "x" else "ok"
        session.marquer(nom, geste, num, statut, horo)
        if statut == "ok":
            ok_par_geste[geste] += 1
            dans_bloc += 1
        else:
            # On ne supprime jamais : le fichier reste, marque rate, et le geste est refait plus tard
            file_attente.insert(random.randint(0, len(file_attente)), geste)
            print("  -> marque rate, ce geste reviendra plus tard")

    carte.fermer()
    ok_par_geste, rate_par_geste = session.compte(GESTES)
    print(f"\n=== Resume {session.dossier.name} ===")
    for x in GESTES:
        marque = "" if ok_par_geste[x] >= math.ceil(TAUX_MIN_OK * a.essais) else "   <- A COMPLETER avant de demonter"
        print(f"  {x:<11} {ok_par_geste[x]:>3} ok / {a.essais}{marque}")
    print(f"  rates : {sum(rate_par_geste.values())}")
    print(f"  frequence mesuree : {session.meta.get('freq_mesuree_hz')} Hz")

    # Cumul sur toutes les sessions de cette personne (objectif 200 par geste)
    cumul, _ = session.compte_personne(GESTES)
    objectif = N_SESSIONS * a.essais
    print(f"\n=== Cumul {session.g}_{session.p}, toutes sessions (objectif {objectif} par geste) ===")
    for x in GESTES:
        print(f"  {x:<11} {cumul[x]:>4} / {objectif}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
