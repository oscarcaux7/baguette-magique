"""
Baguette magique : briques communes du modèle de gestes « fait maison » (réseaux écrits ici,
entraînés sur les données d'Oscar, aucun modèle pré-entraîné).

  * chargement de data/traite/data_oscar (réels + synthétiques) avec le GROUPE de chaque
    fichier : un synthétique appartient au groupe de l'essai réel dont il est la variante ;
  * découpage en plis groupés et stratifiés, test sur les essais RÉELS seulement ;
  * les candidats (MLP sur caractéristiques, CNN 1D, TCN depthwise separable, GRU) ;
  * quantification int8 (poids par canal, activations par tenseur) simulée exactement
    comme le C de firmware/baguette_cnn/cnn_int8.h.

Prétraitement identique au firmware : fenêtre de 200 points (2 s à 100 Hz) recentrée sur
l'énergie gyro (pretraitement.recentrer), puis z-score par axe avec les stats des RÉELS
(normalized/normalization.json).
"""
import csv
import json
import re
import sys
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent
sys.path.insert(0, str(ICI))
import pretraitement as pp  # noqa: E402

DONNEES = RACINE / "data" / "traite" / "data_oscar"
AXES = pp.AXES
WIN = pp.WIN


# ------------------------------------------------------------------ données

def charger(dossier=DONNEES):
    """Renvoie dict : x (N, 200, 6) en g et °/s recentré, y, classes, reel (bool), groupe, fichier."""
    dossier = Path(dossier)
    with open(dossier / "classes" / "correspondance.csv", newline="", encoding="utf-8") as fh:
        lignes = list(csv.DictReader(fh))
    classes = sorted({l["fichier"].split("/")[0] for l in lignes})
    X, y, reel, groupe, fich, sess = [], [], [], [], [], []
    for l in lignes:
        with open(dossier / "classes" / l["fichier"], newline="", encoding="utf-8") as fh:
            r = list(csv.DictReader(fh))
        x = np.array([[float(row[a]) for a in AXES] for row in r])
        if len(x) != WIN:
            raise ValueError(f"{l['fichier']} : {len(x)} lignes au lieu de {WIN}")
        X.append(pp.recentrer(x))
        y.append(classes.index(l["fichier"].split("/")[0]))
        est_reel = l["origine"] == "reel"
        reel.append(est_reel)
        src = l["source"]
        # Variante d'un essai réel : même groupe que lui. Bruit simulé : groupe à lui seul.
        groupe.append(src if src.startswith("raw/") else "sim:" + l["fichier"])
        fich.append(l["fichier"])
        sess.append(l["session_id"])
    d = dict(x=np.stack(X).astype(np.float32), y=np.array(y), classes=classes, reel=np.array(reel),
             groupe=np.array(groupe), fichier=np.array(fich), session=np.array(sess))
    # jour de collecte (AAAAMMJJ) pour les réels, "" pour les synthétiques
    jours = [re.search(r"(\d{8})T", s) for s in sess]
    d["jour"] = np.array([j.group(1) if (j and r) else "" for j, r in zip(jours, reel)])
    # contrôle : chaque synthétique de geste pointe bien vers un réel présent
    g_reels = set(d["groupe"][d["reel"]])
    orph = [g for g in set(d["groupe"][~d["reel"]]) if not g.startswith("sim:") and g not in g_reels]
    if orph:
        raise ValueError(f"synthétiques dont l'essai source manque : {orph[:3]}")
    return d


def stats_norm(dossier=DONNEES):
    j = json.loads((Path(dossier) / "normalized" / "normalization.json").read_text(encoding="utf-8"))
    mu = np.array([j["mean"][a] for a in AXES], np.float32)
    sd = np.array([j["std"][a] for a in AXES], np.float32)
    return mu, sd


def plis_groupes(d, k=5, seed=0):
    """Liste de (masque_train, masque_test). Test = essais réels d'un pli ; train = tous les
    fichiers (réels et synthétiques) dont le groupe n'est PAS dans le test."""
    r = np.random.default_rng(seed)
    pli_de = {}
    for c in range(len(d["classes"])):
        gs = sorted(set(d["groupe"][d["reel"] & (d["y"] == c)]))
        r.shuffle(gs)
        dec = r.integers(k)
        for i, g in enumerate(gs):
            pli_de[g] = (i + dec) % k
    pli = np.array([pli_de.get(g, -1) for g in d["groupe"]])   # -1 : bruit simulé, toujours en train
    out = []
    for f in range(k):
        test = (pli == f) & d["reel"]
        train = pli != f
        assert not (set(d["groupe"][test]) & set(d["groupe"][train])), "fuite de groupe"
        out.append((train, test))
    return out


def plis_jour(d):
    """Test inter-jours : pour les classes collectées deux jours différents, on teste sur
    les réels d'un jour en entraînant sans eux (ni leurs variantes). 2 plis (09 -> 11, 11 -> 09)."""
    jours = sorted(set(d["jour"][d["reel"]]) - {""})
    multi = [c for c in range(len(d["classes"]))
             if len(set(d["jour"][d["reel"] & (d["y"] == c)])) > 1]
    out = []
    for j in jours:
        test = d["reel"] & (d["jour"] == j) & np.isin(d["y"], multi)
        g_test = set(d["groupe"][test])
        train = ~np.isin(d["groupe"], list(g_test))
        out.append((train, test, j))
    return out, [d["classes"][c] for c in multi]


def perturber(x, rng, decal=0, rot_deg=0.0, vitesse=1.0, bruit=0.0):
    """Perturbe un essai brut (200, 6) puis recentre : simule une prise différente du jour J."""
    x = x.copy()
    if vitesse != 1.0:
        t = np.arange(len(x))
        tt = np.clip((t - len(x) / 2) * vitesse + len(x) / 2, 0, len(x) - 1)
        x = np.column_stack([np.interp(tt, t, x[:, j]) for j in range(6)])
        x[:, 3:] *= vitesse
    if rot_deg:
        ax = rng.normal(size=3)
        ax /= np.linalg.norm(ax)
        th = np.radians(rot_deg)
        Kx = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
        R = np.eye(3) + np.sin(th) * Kx + (1 - np.cos(th)) * Kx @ Kx
        x[:, :3] = x[:, :3] @ R.T
        x[:, 3:] = x[:, 3:] @ R.T
    if decal:
        idx = np.clip(np.arange(len(x)) - decal, 0, len(x) - 1)
        x = x[idx]
    if bruit:
        x = x + rng.normal(size=x.shape) * np.array([0.01] * 3 + [1.0] * 3) * bruit
    return pp.recentrer(x)


# ------------------------------------------------------------------ candidats (PyTorch)

def construire(nom, n_classes):
    import torch.nn as nn

    class CNN1D(nn.Module):
        """3 convolutions à pas 2, pooling moyen global, une couche dense. Tout est quantifiable."""
        def __init__(self, c=(16, 32, 32), k=(7, 5, 5)):
            super().__init__()
            couches, cin = [], 6
            for co, kk in zip(c, k):
                couches += [nn.Conv1d(cin, co, kk, stride=2, padding=kk // 2, bias=False),
                            nn.BatchNorm1d(co), nn.ReLU()]
                cin = co
            self.corps = nn.Sequential(*couches)
            self.drop = nn.Dropout(0.2)
            self.fc = nn.Linear(cin, n_classes)

        def forward(self, x):            # x : (B, 6, 200)
            return self.fc(self.drop(self.corps(x).mean(2)))

    class DSTCN(nn.Module):
        """Entrée conv pas 2, puis blocs résiduels depthwise dilatés (1, 2, 4, 8) + pointwise."""
        def __init__(self, c=32, k=5, dil=(1, 2, 4, 8)):
            super().__init__()
            self.entree = nn.Sequential(nn.Conv1d(6, c, 5, stride=2, padding=2, bias=False),
                                        nn.BatchNorm1d(c), nn.ReLU())
            self.blocs = nn.ModuleList()
            for dl in dil:
                self.blocs.append(nn.Sequential(
                    nn.Conv1d(c, c, k, padding=dl * (k // 2), dilation=dl, groups=c, bias=False),
                    nn.BatchNorm1d(c), nn.ReLU(),
                    nn.Conv1d(c, c, 1, bias=False), nn.BatchNorm1d(c)))
            self.act = nn.ReLU()
            self.drop = nn.Dropout(0.2)
            self.fc = nn.Linear(c, n_classes)

        def forward(self, x):
            h = self.entree(x)
            for b in self.blocs:
                h = self.act(h + b(h))
            return self.fc(self.drop(h.mean(2)))

    class GRUnet(nn.Module):
        """GRU 32 sur la fenêtre sous-échantillonnée à 50 Hz (100 pas)."""
        def __init__(self, h=32):
            super().__init__()
            import torch.nn as nn2
            self.gru = nn2.GRU(6, h, batch_first=True)
            self.fc = nn2.Linear(h, n_classes)

        def forward(self, x):
            s, _ = self.gru(x[:, :, ::2].transpose(1, 2))
            return self.fc(s[:, -1])

    return {"cnn1d": CNN1D, "dstcn": DSTCN, "gru": GRUnet}[nom]()


def n_params(m):
    return sum(p.numel() for p in m.parameters())


def entrainer_torch(nom, Xz, y, n_classes, epoques=60, seed=0, lr=3e-3, poids=None):
    """Xz : (N, 6, 200) déjà normalisé. Hyperparamètres fixés d'avance (pas réglés sur le test)."""
    import torch
    import torch.nn.functional as F
    torch.manual_seed(seed)
    r = np.random.default_rng(seed)
    m = construire(nom, n_classes)
    opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=1e-3)
    n = len(Xz)
    pas_ep = int(np.ceil(n / 32))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=epoques * pas_ep)
    Xt = torch.from_numpy(Xz)
    yt = torch.from_numpy(y).long()
    w = None if poids is None else torch.tensor(poids, dtype=torch.float32)
    for ep in range(epoques):
        m.train()
        perm = r.permutation(n)
        for i in range(pas_ep):
            b = perm[i * 32:(i + 1) * 32]
            xb = Xt[b]
            # petit bruit d'entrée (en z-score) : régularise sans changer la classe
            xb = xb + 0.03 * torch.randn_like(xb)
            loss = F.cross_entropy(m(xb), yt[b], weight=w, label_smoothing=0.05)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
    m.eval()
    return m


def predire_torch(m, Xz):
    import torch
    with torch.no_grad():
        return torch.softmax(m(torch.from_numpy(Xz)), 1).numpy()


# ------------------------------------------------------------------ int8 (CNN1D seulement)
#
# Convention (identique au C) :
#   activation réelle a ≈ s_a * q_a, q_a int8 symétrique (zéro = 0), s_a fixé par calibration ;
#   poids w[co] ≈ s_w[co] * q_w[co], int8 symétrique par canal de sortie ;
#   acc int32 = sum q_w * q_a + bias_q (bias_q = round(b / (s_a_in * s_w[co])) en int32) ;
#   sortie q = clamp(round(acc * M[co]), 0 ou -127, 127) avec M[co] = s_a_in * s_w[co] / s_a_out (float32).
# Les BatchNorm sont fusionnées dans les convolutions avant quantification.

def fusionner_cnn(m):
    """Renvoie la liste des couches (W (co, ci, k), b (co), pas, pad) fusionnées + fc (W, b)."""
    convs = []
    mods = list(m.corps)
    for i in range(0, len(mods), 3):
        conv, bn = mods[i], mods[i + 1]
        W = conv.weight.detach().numpy().astype(np.float64)
        g = (bn.weight / (bn.running_var + bn.eps).sqrt()).detach().numpy()
        b = (bn.bias - bn.running_mean * bn.weight / (bn.running_var + bn.eps).sqrt()).detach().numpy()
        convs.append(dict(W=W * g[:, None, None], b=b.astype(np.float64), pas=conv.stride[0],
                          pad=conv.padding[0]))
    fc = dict(W=m.fc.weight.detach().numpy().astype(np.float64), b=m.fc.bias.detach().numpy().astype(np.float64))
    return convs, fc


def conv1d_np(x, W, b, pas, pad):
    """x (ci, T) -> (co, T') ; même géométrie que torch."""
    ci, T = x.shape
    co, _, k = W.shape
    xp = np.pad(x, ((0, 0), (pad, pad)))
    To = (T + 2 * pad - k) // pas + 1
    idx = np.arange(To)[:, None] * pas + np.arange(k)[None]
    patches = xp[:, idx]                       # (ci, To, k)
    return np.einsum("oik,itk->ot", W, patches) + b[:, None]


def flottant_fusionne(convs, fc, xz):
    """Inférence float du réseau fusionné, renvoie logits et activations par couche."""
    acts = [xz]
    h = xz
    for c in convs:
        h = np.maximum(conv1d_np(h, c["W"], c["b"], c["pas"], c["pad"]), 0)
        acts.append(h)
    g = h.mean(1)
    acts.append(g)
    return fc["W"] @ g + fc["b"], acts


def quantifier(convs, fc, X_calib, pct=99.99):
    """X_calib : (N, 6, 200) normalisé. Renvoie le modèle int8 (dict de tableaux numpy)."""
    toutes = [flottant_fusionne(convs, fc, x)[1] for x in X_calib]
    n_act = len(toutes[0])
    s_act = []
    for j in range(n_act):
        v = np.concatenate([np.abs(a[j]).ravel() for a in toutes])
        s_act.append(max(np.percentile(v, pct), 1e-6) / 127.0)
    q = dict(s_in=np.float32(s_act[0]), couches=[])
    for i, c in enumerate(convs):
        s_w = np.maximum(np.abs(c["W"]).reshape(len(c["W"]), -1).max(1), 1e-12) / 127.0
        qW = np.clip(np.rint(c["W"] / s_w[:, None, None]), -127, 127).astype(np.int8)
        qb = np.rint(c["b"] / (s_act[i] * s_w)).astype(np.int32)
        M = (s_act[i] * s_w / s_act[i + 1]).astype(np.float32)
        q["couches"].append(dict(W=qW, b=qb, M=M, pas=c["pas"], pad=c["pad"]))
    # pooling moyen : somme int32 puis multiplication par M_gap (fusionné avec l'échelle du fc)
    s_g = s_act[-1]                            # échelle de la moyenne globale
    s_w = np.maximum(np.abs(fc["W"]).max(1), 1e-12) / 127.0
    q["fc_W"] = np.clip(np.rint(fc["W"] / s_w[:, None]), -127, 127).astype(np.int8)
    q["fc_b"] = np.rint(fc["b"] / (s_g * s_w)).astype(np.int32)
    q["fc_M"] = (s_g * s_w).astype(np.float32)         # logit float = acc * fc_M
    T = X_calib.shape[2]
    for c in convs:
        T = (T + 2 * c["pad"] - c["W"].shape[2]) // c["pas"] + 1
    q["T_fin"] = T
    q["gap_M"] = np.float32(s_act[-2] / (s_g * T))      # q_gap = round(somme * gap_M)
    return q


def _rq(acc, M, lo):
    """Requantification identique au C : lrintf(float32(acc) * M), arrondi pair, puis clamp."""
    v = np.rint(acc.astype(np.float32) * M.astype(np.float32))
    return np.clip(v, lo, 127).astype(np.int32)


def inferer_int8(q, xz):
    """xz (6, 200) float normalisé -> logits float32 (comme le C)."""
    a = np.clip(np.rint(np.float32(xz) / q["s_in"]), -127, 127).astype(np.int32)
    for c in q["couches"]:
        W = c["W"].astype(np.int32)
        k = W.shape[2]
        ap = np.pad(a, ((0, 0), (c["pad"], c["pad"])))
        To = (a.shape[1] + 2 * c["pad"] - k) // c["pas"] + 1
        idx = np.arange(To)[:, None] * c["pas"] + np.arange(k)[None]
        acc = np.einsum("oik,itk->ot", W, ap[:, idx]) + c["b"][:, None]
        a = _rq(acc, c["M"][:, None], 0)
    g = _rq(a.sum(1), np.array(q["gap_M"]), -127)
    acc = q["fc_W"].astype(np.int32) @ g + q["fc_b"]
    return (acc.astype(np.float32) * q["fc_M"]).astype(np.float32)


def taille_int8(q):
    """Octets de flash pour les poids et paramètres du modèle int8."""
    n = 4
    for c in q["couches"]:
        n += c["W"].size + 4 * c["b"].size + 4 * c["M"].size
    n += q["fc_W"].size + 4 * q["fc_b"].size + 4 * q["fc_M"].size + 4
    return n


def max_act(q, T=WIN):
    """Plus grande activation int8 (octets) : taille d'un tampon ping-pong."""
    m = 6 * T
    for c in q["couches"]:
        T = (T + 2 * c["pad"] - c["W"].shape[2]) // c["pas"] + 1
        m = max(m, c["W"].shape[0] * T)
    return m


def ram_int8(q, T=WIN):
    """RAM des deux tampons d'activations int8 (ping-pong) en octets."""
    return 2 * max_act(q, T)


def macs(q, T=WIN):
    n = 0
    for c in q["couches"]:
        T = (T + 2 * c["pad"] - c["W"].shape[2]) // c["pas"] + 1
        n += c["W"].size * T
    return n + q["fc_W"].size


def charger_modele_int8(f):
    """Relit modele_cnn.npz (écrit par entrainer_cnn.py) : (q, mu, sd, classes, seuil)."""
    m = np.load(f)
    n = len([k for k in m.files if k.startswith("W")])
    q = dict(s_in=np.float32(m["s_in"]), gap_M=np.float32(m["gap_M"]), fc_W=m["fc_W"], fc_b=m["fc_b"],
             fc_M=m["fc_M"], couches=[])
    for i in range(n):
        pas, pad = m[f"geo{i}"]
        q["couches"].append(dict(W=m[f"W{i}"], b=m[f"b{i}"], M=m[f"M{i}"], pas=int(pas), pad=int(pad)))
    return q, m["mu"], m["sd"], [str(c) for c in m["classes"]], float(m["seuil"])


def predire_brut(q, mu, sd, x):
    """x : (n, 6) en g et °/s, n quelconque (tampon). Même chemin que le firmware :
    recentrage sur 200 points, z-score float32, CNN int8. Renvoie (probas, fenêtre recentrée)."""
    w = pp.recentrer(np.asarray(x, np.float64)).astype(np.float32)
    z = ((w - mu) / sd).T.astype(np.float32)
    return softmax(inferer_int8(q, z)), w


def softmax(z):
    z = z - z.max(-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(-1, keepdims=True)
