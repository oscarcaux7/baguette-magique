#!/usr/bin/env python3
"""
Simulateur du firmware commun, pour tester la page locale et capture_geste.py sans carte.
Linux et macOS seulement (pseudo terminal). Il affiche un chemin de port, par ex. /dev/pts/5 :
  python simulateur_carte.py
  python interface_web.py          puis choisir /dev/pts/5 dans la page

Le capteur simule a des defauts connus (offsets, echelles, biais gyro), pour verifier que
la calibration les retrouve. Commandes en plus de INFO / ESSAI [n] / STOP, propres au simulateur :
  POSE z+ | z- | x+ | x- | y+ | y-   orientation immobile simulee
  POSE geste                          mouvement de baguette (pendant les essais de 200)
  REJEU cercle                        rejoue un vrai essai d'Oscar de cette classe (data/traite/data_oscar,
                                      reels seulement), puis revient a la pose : pour tester l'onglet Test modele
Les poses sont celles de la BAGUETTE. Avec --montage tourne, le MPU est soude tourne de 90 deg
(x_baguette = -y_capteur, y_baguette = x_capteur), pour tester la mesure du repere.
"""
import argparse
import math
import os
import pty
import random
import select
import time
import sys
import tty
import csv
from pathlib import Path

DATA_OSCAR = Path(__file__).resolve().parent.parent / "data" / "traite" / "data_oscar" / "classes"


def essai_reel(classe):
    """Lignes (ax..gz) d'un essai REEL tire au hasard dans la classe, ou None."""
    try:
        with open(DATA_OSCAR / "correspondance.csv", newline="", encoding="utf-8") as fh:
            f = [l["fichier"] for l in csv.DictReader(fh) if l["origine"] == "reel" and l["fichier"].startswith(classe + "/")]
        nom = random.choice(f)
        with open(DATA_OSCAR / nom, newline="", encoding="utf-8") as fh:
            return nom, [[float(r[a]) for a in ("ax", "ay", "az", "gx", "gy", "gz")] for r in csv.DictReader(fh)]
    except (OSError, IndexError, KeyError):
        return None, None

DEFAUTS = {
    "accel_offset_g": [0.035, -0.021, 0.048],
    "accel_echelle": [1.018, 0.985, 1.007],
    "gyro_biais_dps": [1.6, -0.9, 0.55],
}
MONTAGES = {"protocole": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "tourne": [[0, -1, 0], [1, 0, 0], [0, 0, 1]]}
MONTAGE = MONTAGES["protocole"]   # v_baguette = MONTAGE . v_capteur
GRAVITE = {"z+": (0, 0, 1), "z-": (0, 0, -1), "x+": (1, 0, 0), "x-": (-1, 0, 0), "y+": (0, 1, 0), "y-": (0, -1, 0)}


def mesure(pose, t):
    if pose == "geste":
        w = 2 * math.pi * 1.2
        a = [0.6 * math.sin(w * t), 0.4 * math.cos(w * t), 1 + 0.5 * math.sin(2 * w * t)]
        g = [250 * math.sin(w * t), 180 * math.cos(w * t), 90 * math.sin(0.5 * w * t)]
    else:
        a, g = list(GRAVITE[pose]), [0.0, 0.0, 0.0]
    # repere baguette -> repere capteur : v_capteur = MONTAGE^T . v_baguette
    a = [sum(MONTAGE[i][k] * a[i] for i in range(3)) for k in range(3)]
    g = [sum(MONTAGE[i][k] * g[i] for i in range(3)) for k in range(3)]
    a = [a[i] * DEFAUTS["accel_echelle"][i] + DEFAUTS["accel_offset_g"][i] + random.gauss(0, 0.004) for i in range(3)]
    g = [g[i] + DEFAUTS["gyro_biais_dps"][i] + random.gauss(0, 0.08) for i in range(3)]
    a = [max(-8, min(8, x)) for x in a]
    g = [max(-1000, min(1000, x)) for x in g]
    return a + g


def main():
    global MONTAGE
    ap = argparse.ArgumentParser()
    ap.add_argument("--montage", choices=MONTAGES, default="protocole")
    MONTAGE = MONTAGES[ap.parse_args().montage]
    maitre, esclave = pty.openpty()
    tty.setraw(esclave)
    print(f"Port simule : {os.ttyname(esclave)}   (Ctrl+C pour arreter)", flush=True)
    print("Tape ici  REJEU cercle  (ou eclair, triangle, huit, expe, bruit) pour rejouer un vrai essai.", flush=True)
    ecrire = lambda s: os.write(maitre, (s + "\n").encode())
    pose, restant, n_emis, t0, prochain, cmd = "z+", 0, 0, 0.0, 0.0, b""
    rejeu = []
    while True:
        attente = max(0.0, prochain - time.monotonic()) if restant else 0.2
        sources = [maitre] + ([sys.stdin] if sys.stdin and not sys.stdin.closed else [])
        r, _, _ = select.select(sources, [], [], attente)
        if sys.stdin in r:   # commandes tapees dans le terminal du simulateur (ex. REJEU cercle)
            l = sys.stdin.readline()
            if not l:
                sys.stdin.close()
            cmd += l.encode()
        if maitre in r:
            cmd += os.read(maitre, 256)
        if b"\n" in cmd:
            while b"\n" in cmd:
                ligne, cmd = cmd.split(b"\n", 1)
                c = ligne.decode(errors="replace").strip().upper()
                if c.startswith("ESSAI"):
                    try:
                        n = int(c[5:] or 200)
                    except ValueError:
                        n = 200
                    restant, n_emis = (n if 0 < n <= 6000 else 200), 0
                    ecrire("t_us,ax,ay,az,gx,gy,gz")
                    t0 = prochain = time.monotonic()
                elif c == "STOP":
                    if restant:
                        restant = 0
                        ecrire(f"# FIN n={n_emis} erreurs_i2c=0")
                elif c == "INFO":
                    ecrire("# INFO firmware=v1.0.0-sim freq_hz=100 n_essai=200 accel_range_g=8 "
                           "gyro_range_dps=1000 dlpf_hz=44 sda=8 scl=9")
                elif c.startswith("REJEU "):
                    nom, lignes = essai_reel(c[6:].strip().lower())
                    if lignes:
                        rejeu = list(lignes)
                        ecrire(f"# SIM rejeu {nom}")
                    else:
                        ecrire("# SIM rejeu : classe inconnue ou donnees absentes")
                elif c.startswith("POSE "):
                    p = c[5:].strip().lower()
                    if p in GRAVITE or p == "geste":
                        pose = p
                        ecrire(f"# SIM pose={pose}")
        if restant and time.monotonic() >= prochain:
            t = prochain - t0
            v = rejeu.pop(0) if rejeu else mesure(pose, t)
            ecrire(f"{int(t * 1e6)}," + ",".join(f"{x:.4f}" for x in v))
            n_emis += 1
            prochain += 0.01
            restant -= 1
            if restant == 0:
                ecrire(f"# FIN n={n_emis} erreurs_i2c=0")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
