// Baguette magique : prétraitement + MLP, en C pur (ESP32 et PC).
// Traduction ligne à ligne de modele/pretraitement.py (recentrer, features) et du MLP
// de modele/entrainer.py. `python modele/verifier_c.py` compile ce fichier sur le PC et
// vérifie qu'il donne les mêmes probabilités que Python. Toute modification d'un côté
// doit être faite de l'autre.
#pragma once
#include <math.h>
#include "modele_baguette.h"

// x : n échantillons (n >= 1) déjà réguliers à 100 Hz, ordre ax ay az gx gy gz (g, °/s).
// w : fenêtre de MODELE_WIN points centrée sur le barycentre de l'énergie gyro.
static void modele_recentrer(const float (*x)[6], int n, float (*w)[6]) {
  double s = 0, sp = 0;
  for (int i = 0; i < n; i++) {
    double e = sqrt((double)x[i][3] * x[i][3] + (double)x[i][4] * x[i][4] + (double)x[i][5] * x[i][5])
               - MODELE_SEUIL_ENERGIE_DPS;
    if (e > 0) { s += e; sp += e * i; }
  }
  int c = s > 0 ? (int)floor(sp / s + 0.5) : n / 2;
  int debut = c - MODELE_WIN / 2;
  for (int k = 0; k < MODELE_WIN; k++) {
    int i = debut + k;
    if (i < 0) i = 0;
    if (i > n - 1) i = n - 1;
    for (int j = 0; j < 6; j++) w[k][j] = x[i][j];
  }
}

static void modele_features(const float (*w)[6], float *f) {
  const int seg = MODELE_WIN / MODELE_N_SEG;
  int p = 0;
  for (int j = 0; j < 6; j++) {
    double m = 0, mn = w[0][j], mx = w[0][j];
    for (int k = 0; k < MODELE_WIN; k++) {
      m += w[k][j];
      if (w[k][j] < mn) mn = w[k][j];
      if (w[k][j] > mx) mx = w[k][j];
    }
    m /= MODELE_WIN;
    double v = 0;
    for (int k = 0; k < MODELE_WIN; k++) v += (w[k][j] - m) * (w[k][j] - m);
    f[p++] = (float)m;
    f[p++] = (float)sqrt(v / MODELE_WIN);
    f[p++] = (float)mn;
    f[p++] = (float)mx;
    for (int q = 0; q < MODELE_N_SEG; q++) {
      double sq = 0;
      for (int k = q * seg; k < (q + 1) * seg; k++) sq += w[k][j];
      f[p++] = (float)(sq / seg);
    }
  }
  double gm = 0, gmax = 0, am = 0, amax = 0, av = 0;
  static float an[MODELE_WIN];
  for (int k = 0; k < MODELE_WIN; k++) {
    double g = sqrt((double)w[k][3] * w[k][3] + (double)w[k][4] * w[k][4] + (double)w[k][5] * w[k][5]);
    double a = sqrt((double)w[k][0] * w[k][0] + (double)w[k][1] * w[k][1] + (double)w[k][2] * w[k][2]);
    gm += g; if (g > gmax) gmax = g;
    am += a; if (a > amax) amax = a;
    an[k] = (float)a;
  }
  gm /= MODELE_WIN; am /= MODELE_WIN;
  for (int k = 0; k < MODELE_WIN; k++) av += (an[k] - am) * (an[k] - am);
  f[p++] = (float)gm;
  f[p++] = (float)gmax;
  f[p++] = (float)sqrt(av / MODELE_WIN);
  f[p++] = (float)amax;
}

// Renvoie l'indice de la classe la plus probable ; proba reçoit les MODELE_N_CLASSES probabilités.
static int modele_predire(const float *f, float *proba) {
  float z0[MODELE_N_FEATURES], h[MODELE_N_CACHE];
  for (int i = 0; i < MODELE_N_FEATURES; i++) z0[i] = (f[i] - FEAT_MU[i]) * FEAT_INV_SIGMA[i];
  for (int j = 0; j < MODELE_N_CACHE; j++) {
    float s = B1[j];
    for (int i = 0; i < MODELE_N_FEATURES; i++) s += z0[i] * W1[i * MODELE_N_CACHE + j];
    h[j] = s > 0 ? s : 0;
  }
  float zmax = -1e30f;
  for (int k = 0; k < MODELE_N_CLASSES; k++) {
    float s = B2[k];
    for (int j = 0; j < MODELE_N_CACHE; j++) s += h[j] * W2[j * MODELE_N_CLASSES + k];
    proba[k] = s;
    if (s > zmax) zmax = s;
  }
  float tot = 0;
  int best = 0;
  for (int k = 0; k < MODELE_N_CLASSES; k++) {
    proba[k] = expf(proba[k] - zmax);
    tot += proba[k];
  }
  for (int k = 0; k < MODELE_N_CLASSES; k++) {
    proba[k] /= tot;
    if (proba[k] > proba[best]) best = k;
  }
  return best;
}
