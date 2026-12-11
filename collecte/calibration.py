"""
Baguette magique : calibration du MPU6050 (methode commune a la classe)
Voir docs/calibration.md pour le pourquoi et le mode operatoire.

Modele (le meme pour tout le monde, volontairement simple) :
    a_cal[i] = (a_brut[i] - accel_offset_g[i]) / accel_echelle[i]     i = x, y, z
    g_cal[i] =  g_brut[i] - gyro_biais_dps[i]
On ne corrige NI le desalignement entre axes NI la derive en temperature.

Mesures :
  * gyro : moyenne de 3 s immobile (le gyro d'un MPU6050 au repos ne vaut pas 0)
  * accel, methode "6_positions" : chaque axe vu a +1 g puis -1 g
        offset = (m_plus + m_moins) / 2      echelle = (m_plus - m_moins) / 2
  * accel, methode "a_plat" (secours) : une seule pose puce en haut
        offset = (ax, ay, az - 1)            echelle = (1, 1, 1)
    elle suppose la table horizontale et ne voit pas les erreurs d'echelle.

Les CSV de collecte restent BRUTS. La calibration est un fichier JSON a part,
copie dans chaque dossier de session : on peut toujours la refaire, la changer
ou l'ignorer sans perdre une seule donnee.
"""
import datetime as dt
import json
import math
import re
import statistics
from pathlib import Path

FORMAT = "baguette_calibration_v1"
N_GYRO = 300   # 3 s immobile
N_POSE = 200   # 2 s par position

# (code, consigne, axe attendu, signe attendu). Le code est l'axe du CAPTEUR qui pointe vers le plafond.
# Les consignes supposent le module monte comme le protocole (+X capteur vers la pointe, +Z vers le haut) ;
# sinon la page les traduit avec le repere mesure (repere.pose_pour_axe_capteur).
POSITIONS = [
    ("z+", "A plat sur la table, puce vers le HAUT", 2, +1),
    ("z-", "A plat, retournee : puce vers le BAS", 2, -1),
    ("x+", "Debout, pointe vers le PLAFOND", 0, +1),
    ("x-", "Debout, pointe vers le SOL", 0, -1),
    ("y+", "Sur la tranche, bord GAUCHE en haut (pointe devant toi, roule de 90 deg vers la droite)", 1, +1),
    ("y-", "Sur la tranche, bord DROIT en haut (roule de 90 deg vers la gauche)", 1, -1),
]
AXES = "xyz"
# Seuils d'immobilite (ecart type sur la mesure). Au dela, on refuse la mesure.
SEUIL_STD_ACCEL_G = 0.03
SEUIL_STD_GYRO_DPS = 1.5


def mesure_statique(rows):
    """rows : lignes [t, ax, ay, az, gx, gy, gz] brutes. Renvoie moyennes, ecarts types, problemes."""
    if len(rows) < 20:
        return {"n": len(rows), "problemes": ["pas assez de donnees recues"]}
    moy = [statistics.mean(r[i] for r in rows) for i in range(1, 7)]
    std = [statistics.pstdev(r[i] for r in rows) for i in range(1, 7)]
    problemes = []
    if max(std[:3]) > SEUIL_STD_ACCEL_G or max(std[3:]) > SEUIL_STD_GYRO_DPS:
        problemes.append(f"ca bouge : ecart type accel max {max(std[:3]):.3f} g (seuil {SEUIL_STD_ACCEL_G}), "
                         f"gyro max {max(std[3:]):.2f} deg/s (seuil {SEUIL_STD_GYRO_DPS}). Recommence sans toucher.")
    norme = math.sqrt(sum(m * m for m in moy[:3]))
    if not 0.85 <= norme <= 1.15:
        problemes.append(f"norme accel {norme:.2f} g, loin de 1 g : capteur ou cablage ?")
    dom = max(range(3), key=lambda i: abs(moy[i]))
    return {
        "n": len(rows),
        "accel_moy_g": [round(x, 5) for x in moy[:3]],
        "gyro_moy_dps": [round(x, 4) for x in moy[3:]],
        "accel_std_g": [round(x, 5) for x in std[:3]],
        "gyro_std_dps": [round(x, 4) for x in std[3:]],
        "norme_g": round(norme, 4),
        "axe_dominant": f"{AXES[dom]}{'+' if moy[dom] > 0 else '-'}",
        "problemes": problemes,
    }


def verifier_pose(code, mesure):
    """La pose mesuree est-elle celle demandee ? C'est aussi le test de repere."""
    if mesure.get("axe_dominant") != code:
        consigne = dict((c, t) for c, t, _, _ in POSITIONS)[code]
        return [f"pose {code} attendue ({consigne}) mais l'axe dominant mesure est {mesure.get('axe_dominant')} : "
                "mauvaise pose, ou module monte dans un autre sens que le protocole (corriger le MONTAGE)"]
    return []


def calculer(mesures, methode, id_capteur, id_carte, cfg, base=None):
    """mesures : {"gyro": mesure_statique, "z+": ..., ...}. methode : 6_positions, a_plat ou gyro_seul.
    base : calibration precedente du meme capteur (obligatoire pour gyro_seul, on garde son accel)."""
    if "gyro" not in mesures:
        raise ValueError("il manque la mesure gyro immobile")
    alertes = []
    gyro = mesures["gyro"]["gyro_moy_dps"]
    if methode == "6_positions":
        manquantes = [c for c, *_ in POSITIONS if c not in mesures]
        if manquantes:
            raise ValueError(f"positions manquantes : {', '.join(manquantes)}")
        off, ech = [], []
        for i, ax in enumerate(AXES):
            mp, mm = mesures[ax + "+"]["accel_moy_g"][i], mesures[ax + "-"]["accel_moy_g"][i]
            off.append((mp + mm) / 2)
            ech.append((mp - mm) / 2)
        for i, ax in enumerate(AXES):
            if not 0.9 <= ech[i] <= 1.1:
                alertes.append(f"echelle {ax} = {ech[i]:.3f}, hors 0,9..1,1 : une pose etait mal tenue ?")
            if abs(off[i]) > 0.2:
                alertes.append(f"offset {ax} = {off[i]:+.3f} g, tres grand pour un MPU6050")
        source_accel = "mesure"
    elif methode == "a_plat":
        # Une seule pose immobile, quel que soit l'axe du capteur qui voit la gravite (module monte
        # dans n'importe quel sens) : celle a plat si on l'a, sinon la premiere mesuree.
        poses = [k for k in mesures if k != "gyro"]
        if not poses:
            raise ValueError("il manque une pose immobile (a plat, composants en haut)")
        k = "z+" if "z+" in mesures else poses[0]
        i, s = AXES.index(k[0]), (1.0 if k[1] == "+" else -1.0)
        off, ech = list(mesures[k]["accel_moy_g"]), [1.0, 1.0, 1.0]
        off[i] -= s
        source_accel = "mesure"
        alertes.append(f"methode une pose ({k} du capteur) : echelles non mesurees (=1), pose supposee bien droite")
    elif methode == "gyro_seul":
        if not base:
            raise ValueError("gyro_seul demande une calibration precedente du meme capteur")
        off, ech = base["accel_offset_g"], base["accel_echelle"]
        source_accel = base.get("_fichier", "calibration precedente")
        methode_accel = base.get("methode_accel")
    else:
        raise ValueError(f"methode inconnue : {methode}")

    cal = {
        "format": FORMAT,
        "id_capteur": id_capteur,
        "id_carte": id_carte,
        "date": dt.datetime.now().replace(microsecond=0).isoformat(),
        "firmware_version": cfg.get("firmware"),
        "accel_range_g": int(cfg["accel_range_g"]),
        "gyro_range_dps": int(cfg["gyro_range_dps"]),
        "dlpf_hz": int(cfg["dlpf_hz"]),
        "methode_accel": methode_accel if methode == "gyro_seul" else methode,
        "source_accel": source_accel,
        "formule": "a_cal = (a_brut - accel_offset_g) / accel_echelle ; g_cal = g_brut - gyro_biais_dps",
        "gyro_biais_dps": [round(x, 4) for x in gyro],
        "accel_offset_g": [round(x, 5) for x in off],
        "accel_echelle": [round(x, 5) for x in ech],
        "mesures": mesures,
        "alertes": alertes,
    }
    # Les poses sont rangees sous l'axe du CAPTEUR qui voyait la gravite (reconnu a la mesure) : la
    # calibration est dans le repere du capteur, quel que soit le montage. Le passage au repere de la
    # baguette est mesure a part (repere.py, orientation_*.json), plus de test de repere ici.
    cal["repere"] = "repere du capteur ; voir orientation_<id_capteur>_*.json pour la baguette"
    # Controle : norme apres correction sur chaque pose mesuree (doit valoir ~1,000 g)
    cal["norme_corrigee_g"] = {
        k: round(math.sqrt(sum(((v["accel_moy_g"][i] - off[i]) / ech[i]) ** 2 for i in range(3))), 4)
        for k, v in mesures.items() if "accel_moy_g" in v
    }
    return cal


# ---------------------------------------------------------------- fichiers

def sauver(cal, dossier_calib):
    """Ecrit data/calibration/MPU-03_20261209T131500.json. On ne reecrit jamais un ancien fichier."""
    d = Path(dossier_calib)
    d.mkdir(parents=True, exist_ok=True)
    base = f"{cal['id_capteur']}_{cal['date'].replace('-', '').replace(':', '')}"
    nom, k = f"{base}.json", 2
    while (d / nom).exists():
        nom, k = f"{base}_{k}.json", k + 1
    (d / nom).write_text(json.dumps(cal, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return d / nom


def charger(chemin):
    cal = json.loads(Path(chemin).read_text(encoding="utf-8"))
    if cal.get("format") != FORMAT:
        raise ValueError(f"{chemin} n'est pas une calibration {FORMAT}")
    cal["_fichier"] = Path(chemin).name
    return cal


def derniere(dossier_calib, id_capteur):
    """La calibration la plus recente de ce capteur, ou None."""
    d = Path(dossier_calib)
    if not d.exists():
        return None
    motif = re.compile(rf"^{re.escape(id_capteur)}_(\d{{8}}T\d{{6}})(?:_(\d+))?\.json$")
    trouves = []
    for f in d.glob("*.json"):
        m = motif.match(f.name)
        if m:
            trouves.append(((m.group(1), int(m.group(2) or 1)), f))
    fichiers = [f for _, f in sorted(trouves)]
    return charger(fichiers[-1]) if fichiers else None


def associer_a_session(session, cal):
    """Copie la calibration dans le dossier de session et la reference dans session.json."""
    if cal is None:
        session.maj(calibration=None)
        return
    propre = {k: v for k, v in cal.items() if not k.startswith("_")}
    (session.dossier / "calibration.json").write_text(json.dumps(propre, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    session.maj(calibration={
        "fichier": "calibration.json",
        "origine": cal.get("_fichier"),
        "date": cal["date"],
        "methode_accel": cal["methode_accel"],
        "appliquee_aux_csv": False,
    })


# ---------------------------------------------------------------- application

def appliquer(x, cal):
    """Applique la calibration. x : liste de lignes [t, ax..gz] OU tableau numpy (n, 7).
    Ne modifie pas x. A utiliser dans le notebook, jamais sur les fichiers de data/brut."""
    off, ech, gb = cal["accel_offset_g"], cal["accel_echelle"], cal["gyro_biais_dps"]
    if hasattr(x, "shape"):
        import numpy as np
        y = np.array(x, dtype=float, copy=True)
        y[:, 1:4] = (y[:, 1:4] - np.asarray(off)) / np.asarray(ech)
        y[:, 4:7] = y[:, 4:7] - np.asarray(gb)
        return y
    return [[r[0]] + [(r[1 + i] - off[i]) / ech[i] for i in range(3)] + [r[4 + i] - gb[i] for i in range(3)] for r in x]


def appliquer_session(dossier_session, x):
    """Raccourci pour le notebook : applique la calibration.json d'un dossier de session.
    Renvoie (x calibre, True) ou (x inchange, False) si la session n'a pas de calibration."""
    f = Path(dossier_session) / "calibration.json"
    if not f.exists():
        return x, False
    return appliquer(x, charger(f)), True
