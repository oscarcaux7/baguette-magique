"""
Baguette magique : repere de la baguette.

Le MPU est monte comme on peut sur la breadboard (chez Oscar : broches a gauche, pointe de la
baguette = haut de la breadboard), donc ses axes ne sont pas forcement ceux de la baguette.
On passe du repere du capteur au repere de la baguette, celui du protocole :
    +X vers la pointe, +Y a gauche (pointe devant soi, composants en haut), +Z cote composants.

    v_baguette = R . v_capteur      (accel et gyro, apres la calibration qui est dans le repere capteur)

Le module est soude a 90 degres pres : chaque ligne de R est un axe du capteur, avec un signe.
On le mesure, on ne le devine pas d'apres une photo : deux poses immobiles de 2 s,
  * pointe vers le plafond : l'axe du capteur qui lit +1 g est +X baguette ;
  * a plat, composants vers le plafond : l'axe qui lit +1 g est +Z baguette ;
  * +Y = Z x X (repere direct).
Les CSV de data/brut restent dans le repere du capteur. orientation.json est copie dans chaque
session, comme calibration.json : on peut refaire la mesure ou l'ignorer sans perdre de donnees.
"""
import datetime as dt
import json
import math
import re
from pathlib import Path

FORMAT = "baguette_repere_v1"
POSES = [
    ("pointe_haut", "Pointe de la baguette vers le plafond (XIAO et câble en bas), immobile 2 s", 0),
    ("a_plat", "À plat sur la table, composants vers le plafond, immobile 2 s", 2),
]
N_POSE = 200
CONFIANCE_MIN = 0.85   # part de la gravite sur l'axe retenu (0,85 : baguette inclinee de moins de ~30 deg)
NOMS = "xyz"


def axe_dominant(a):
    """(indice, signe, part de |a| sur cet axe) pour un vecteur accel moyen."""
    n = math.sqrt(sum(x * x for x in a)) or 1.0
    i = max(range(3), key=lambda k: abs(a[k]))
    return i, (1 if a[i] > 0 else -1), abs(a[i]) / n


def mesurer_pose(rows):
    """rows : lignes [t_us, ax..gz] d'une pose immobile. Renvoie la mesure et ses problemes."""
    if len(rows) < 50:
        return {"problemes": [f"seulement {len(rows)} lignes"]}
    acc = [sum(r[1 + k] for r in rows) / len(rows) for k in range(3)]
    std = [math.sqrt(sum((r[1 + k] - acc[k]) ** 2 for r in rows) / len(rows)) for k in range(3)]
    i, s, conf = axe_dominant(acc)
    problemes = []
    if max(std) > 0.05:
        problemes.append(f"la baguette a bouge (ecart type accel {max(std):.3f} g) : reste immobile")
    if conf < CONFIANCE_MIN:
        problemes.append(f"pose trop penchee : {conf:.0%} de la gravite sur l'axe {('+' if s > 0 else '-')}{NOMS[i]} du capteur")
    return {"accel_moy_g": [round(x, 4) for x in acc], "axe": ("+" if s > 0 else "-") + NOMS[i],
            "confiance": round(conf, 3), "problemes": problemes}


def calculer(mesures, id_capteur, id_carte):
    """mesures : {"pointe_haut": mesure, "a_plat": mesure}. Renvoie le dict orientation."""
    for code, _, _ in POSES:
        if code not in mesures:
            raise ValueError(f"pose manquante : {code}")
    ix, sx, _ = axe_dominant(mesures["pointe_haut"]["accel_moy_g"])
    iz, sz, _ = axe_dominant(mesures["a_plat"]["accel_moy_g"])
    if ix == iz:
        raise ValueError(f"les deux poses donnent le meme axe du capteur ({NOMS[ix]}) : refais-les, pointe bien vers le plafond")
    X = [0, 0, 0]; X[ix] = sx
    Z = [0, 0, 0]; Z[iz] = sz
    Y = [Z[1] * X[2] - Z[2] * X[1], Z[2] * X[0] - Z[0] * X[2], Z[0] * X[1] - Z[1] * X[0]]
    R = [X, Y, Z]
    # inclinaison reelle de chaque pose par rapport a l'axe retenu (montage pas tout a fait droit, main qui penche)
    def angle(a, axe):
        n = math.sqrt(sum(x * x for x in a)) or 1.0
        return math.degrees(math.acos(max(-1.0, min(1.0, sum(a[k] * axe[k] for k in range(3)) / n))))
    return {
        "format": FORMAT,
        "date": dt.datetime.now().replace(microsecond=0).isoformat(),
        "id_capteur": id_capteur,
        "id_carte": id_carte,
        "repere": "baguette : +X pointe, +Y gauche, +Z composants",
        "matrice": R,
        "lisible": [f"{'xyz'[k]}_baguette = {lire(R[k])}" for k in range(3)],
        "inclinaison_deg": {"pointe_haut": round(angle(mesures["pointe_haut"]["accel_moy_g"], X), 1),
                            "a_plat": round(angle(mesures["a_plat"]["accel_moy_g"], Z), 1)},
        "mesures": mesures,
        "formule": "v_baguette = matrice . v_capteur (accel en g, gyro en deg/s, apres calibration)",
    }


def lire(ligne):
    """[0, -1, 0] -> '-y_capteur'"""
    return " + ".join(f"{'-' if v < 0 else ''}{NOMS[k]}_capteur" for k, v in enumerate(ligne) if v)


def appliquer(rows, rep):
    """Lignes [t, ax..gz] du capteur -> repere baguette. Ne modifie pas rows."""
    R = rep["matrice"]
    out = []
    for r in rows:
        a, g = r[1:4], r[4:7]
        out.append([r[0]] + [sum(R[i][k] * a[k] for k in range(3)) for i in range(3)]
                   + [sum(R[i][k] * g[k] for k in range(3)) for i in range(3)])
    return out


# ---------------------------------------------------------------- fichiers

def sauver(rep, dossier):
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    f = dossier / f"orientation_{rep['id_capteur']}_{rep['date'].replace(':', '').replace('-', '')}.json"
    f.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return f


def derniere(dossier, id_capteur):
    dossier = Path(dossier)
    if not dossier.exists() or not re.match(r"^[A-Za-z0-9_-]{1,32}$", id_capteur or ""):
        return None
    fichiers = sorted(dossier.glob(f"orientation_{id_capteur}_*.json"))
    if not fichiers:
        return None
    rep = json.loads(fichiers[-1].read_text(encoding="utf-8"))
    rep["_fichier"] = fichiers[-1].name
    return rep


def associer_a_session(session, rep):
    """Copie orientation.json dans le dossier de session et la reference dans session.json."""
    if rep is None:
        session.maj(orientation=None)
        return
    propre = {k: v for k, v in rep.items() if not k.startswith("_")}
    (session.dossier / "orientation.json").write_text(json.dumps(propre, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    session.maj(orientation={"fichier": "orientation.json", "origine": rep.get("_fichier"), "date": rep["date"],
                             "lisible": rep["lisible"], "appliquee_aux_csv": False})


# ---------------------------------------------------------------- consignes de calibration

# Pose de la baguette quand l'axe (indice, signe) de la BAGUETTE pointe vers le plafond
POSES_BAGUETTE = {
    (0, 1): "Debout, pointe vers le PLAFOND (câble en bas)",
    (0, -1): "Debout, pointe vers le SOL (câble en haut)",
    (2, 1): "À plat, composants vers le HAUT",
    (2, -1): "À plat, retournée : composants vers le BAS",
    (1, 1): "Sur la tranche, bord GAUCHE en haut (pointe devant toi, composants vers la droite)",
    (1, -1): "Sur la tranche, bord DROIT en haut (pointe devant toi, composants vers la gauche)",
}


def pose_pour_axe_capteur(rep, code):
    """code 'x+' = axe x du CAPTEUR vers le plafond. Renvoie la pose de la baguette qui le donne, ou None.
    v_baguette = R . v_capteur : l'axe k du capteur est porte par la ligne j ou R[j][k] != 0."""
    if not rep:
        return None
    k, s = NOMS.index(code[0]), (1 if code[1] == "+" else -1)
    R = rep["matrice"]
    j = next(i for i in range(3) if R[i][k])
    return POSES_BAGUETTE[(j, s * R[j][k])]
