// Baguette magique : CNN 1D int8 écrit à la main, en C pur (ESP32S3 et PC).
// Traduction ligne à ligne de modele/cnn_geste.py (recentrer, normaliser, inferer_int8).
// `python modele/verifier_cnn_c.py` compile ce fichier sur le PC et vérifie qu'il donne
// exactement les mêmes logits que la simulation Python. Toute modification d'un côté
// doit être faite de l'autre.
//
// Convention int8 : activation a = s * q, q dans [-127, 127], zéro en 0.
//   acc (int32) = somme q_poids * q_entrée + biais_q
//   q_sortie = clamp(lrintf((float)acc * M[canal]), 0, 127)   (ReLU incluse)
// Pas de TFLite, pas d'allocation dynamique : deux tampons statiques en ping-pong.
#pragma once
#include <math.h>
#include <stdint.h>
#include "modele_cnn.h"

// x : n échantillons (n >= 1) à 100 Hz, ordre ax ay az gx gy gz (g, °/s), valeurs brutes.
// w : fenêtre de CNN_WIN points centrée sur le barycentre de l'énergie gyro (comme
// pretraitement.recentrer, bords complétés en répétant la première ou la dernière valeur).
static void cnn_recentrer(const float (*x)[6], int n, float (*w)[6]) {
  double s = 0, sp = 0;
  for (int i = 0; i < n; i++) {
    double e = sqrt((double)x[i][3] * x[i][3] + (double)x[i][4] * x[i][4] + (double)x[i][5] * x[i][5])
               - CNN_SEUIL_ENERGIE_DPS;
    if (e > 0) { s += e; sp += e * i; }
  }
  int c = s > 0 ? (int)floor(sp / s + 0.5) : n / 2;
  int debut = c - CNN_WIN / 2;
  for (int k = 0; k < CNN_WIN; k++) {
    int i = debut + k;
    if (i < 0) i = 0;
    if (i > n - 1) i = n - 1;
    for (int j = 0; j < 6; j++) w[k][j] = x[i][j];
  }
}

static inline int32_t cnn_sat(int32_t v, int32_t lo) { return v < lo ? lo : (v > 127 ? 127 : v); }

// Une convolution 1D int8 + ReLU. in : [ci][T], out : [co][To] (ligne = canal).
static void cnn_conv(const int8_t *in, int ci, int T, int8_t *out, int co, int k, int pas, int pad,
                     const int8_t *W, const int32_t *b, const float *M) {
  int To = (T + 2 * pad - k) / pas + 1;
  for (int o = 0; o < co; o++) {
    const int8_t *Wo = W + o * ci * k;
    for (int t = 0; t < To; t++) {
      int32_t acc = b[o];
      int t0 = t * pas - pad;
      for (int i = 0; i < ci; i++) {
        const int8_t *xi = in + i * T;
        const int8_t *wi = Wo + i * k;
        for (int j = 0; j < k; j++) {
          int tt = t0 + j;
          if (tt >= 0 && tt < T) acc += (int32_t)wi[j] * xi[tt];
        }
      }
      out[o * To + t] = (int8_t)cnn_sat((int32_t)lrintf((float)acc * M[o]), 0);
    }
  }
}

static int8_t cnn_tamponA[CNN_TAMPON], cnn_tamponB[CNN_TAMPON];

// w : fenêtre recentrée (CNN_WIN, 6) en g et °/s. logits : CNN_N_CLASSES. Renvoie argmax.
static inline int cnn_logits(const float (*w)[6], float *logits) {
  int8_t *a = cnn_tamponA, *b = cnn_tamponB;
  // normalisation z-score (stats des réels) puis quantification de l'entrée, rangée [canal][t]
  for (int t = 0; t < CNN_WIN; t++)
    for (int j = 0; j < 6; j++) {
      float z = (w[t][j] - CNN_MU[j]) / CNN_SD[j];
      a[j * CNN_WIN + t] = (int8_t)cnn_sat((int32_t)lrintf(z / CNN_S_IN), -127);
    }
  int ci = 6, T = CNN_WIN;
  for (int l = 0; l < CNN_N_COUCHES; l++) {
    const cnn_couche_t *c = &CNN_COUCHES[l];
    cnn_conv(a, ci, T, b, c->co, c->k, c->pas, c->pad, c->W, c->b, c->M);
    T = (T + 2 * c->pad - c->k) / c->pas + 1;
    ci = c->co;
    int8_t *tmp = a; a = b; b = tmp;
  }
  // pooling moyen global, puis couche dense
  int8_t g[CNN_N_CANAUX_FIN];
  for (int i = 0; i < ci; i++) {
    int32_t s = 0;
    for (int t = 0; t < T; t++) s += a[i * T + t];
    g[i] = (int8_t)cnn_sat((int32_t)lrintf((float)s * CNN_GAP_M), -127);
  }
  int best = 0;
  for (int k = 0; k < CNN_N_CLASSES; k++) {
    int32_t acc = CNN_FC_B[k];
    for (int i = 0; i < ci; i++) acc += (int32_t)CNN_FC_W[k * ci + i] * g[i];
    logits[k] = (float)acc * CNN_FC_M[k];
    if (logits[k] > logits[best]) best = k;
  }
  return best;
}

static inline int cnn_predire(const float (*w)[6], float *p) {
  float z[CNN_N_CLASSES];
  int best = cnn_logits(w, z);
  float s = 0;
  for (int k = 0; k < CNN_N_CLASSES; k++) { p[k] = expf(z[k] - z[best]); s += p[k]; }
  for (int k = 0; k < CNN_N_CLASSES; k++) p[k] /= s;
  return best;
}
