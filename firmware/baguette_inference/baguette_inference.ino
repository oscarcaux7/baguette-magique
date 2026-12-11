/*
  Baguette magique : reconnaissance de gestes embarquée (sans PC)

  Même carte, même câblage et même configuration du MPU6050 que baguette_collecte v1.1.0
  (100 Hz, +-8 g, +-1000 deg/s, DLPF 44 Hz, I2C GPIO8/9 puis GPIO5/6). Le modèle vient de
  modele/entrainer.py, qui écrit modele_baguette.h dans ce dossier.

  Fonctionnement :
    1. Au démarrage, 1 s immobile : mesure du biais gyro (sert UNIQUEMENT au déclenchement).
    2. Les 3 dernières secondes sont gardées en mémoire en continu (tampon circulaire).
    3. Quand la vitesse de rotation dépasse DEPART_DPS, on attend la fin du geste (calme
       pendant FIN_CALME échantillons ou 1,9 s au maximum), puis on prend le tampon, on
       recentre 2 s sur l'énergie gyro (comme à l'entraînement), on calcule les
       caractéristiques et on passe dans le MLP.
    4. Si la probabilité max est sous le seuil de rejet : "inconnu".

  Sortie série (115200) :
    # GESTE cercle p=0.97
    # INCONNU (meilleur : huit p=0.48)
  Commandes : INFO, SEUIL 0.8 (seuil de rejet), DEPART 80 (seuil de déclenchement en deg/s),
              VERBEUX (affiche toutes les probabilités, bascule)
  LED de la carte allumée pendant 0,5 s quand un geste est reconnu.
*/

#include <Wire.h>
#include "baguette_modele.h"

#define FIRMWARE_VERSION "inference-v0.1.0"

const int BROCHAGES[][2] = {{8, 9}, {5, 6}};
const uint8_t MPU_ADDR = 0x68;
const uint32_t PERIODE_US = 10000;       // 100 Hz, comme la collecte
const float ACCEL_LSB = 4096.0f;         // +-8 g
const float GYRO_LSB = 32.8f;            // +-1000 deg/s

const int N_TAMPON = 300;                // 3 s
float departDps = 80.0f;                 // début de geste (deg/s, biais retiré)
const float FIN_DPS = 30.0f;             // en dessous : calme
const int FIN_CALME = 40;                // 0,4 s de calme = fin du geste
const int DUREE_MIN = 50;                // un geste dure au moins 0,5 s
const int DUREE_MAX = 190;               // au plus 1,9 s, puis on classe quand même
const int REFRACTAIRE = 60;              // 0,6 s sans nouveau déclenchement après un résultat

float seuilRejet = MODELE_SEUIL_REJET;
bool verbeux = false;

static float tampon[N_TAMPON][6];
static float lin[N_TAMPON][6];
static float fen[MODELE_WIN][6];
int tete = 0, rempli = 0;
float biaisG[3] = {0, 0, 0};
uint32_t prochain_us = 0;
int etat = 0;  // 0 attente, 1 geste en cours
int auDessus = 0, duree = 0, calme = 0, refractaire = 0;
uint32_t ledJusqua = 0;
String cmd;

#ifdef LED_BUILTIN
const int LED = LED_BUILTIN;
#else
const int LED = 21;                      // XIAO ESP32S3 : LED utilisateur, active à l'état bas
#endif

void ecrireReg(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(reg);
  Wire.write(val);
  Wire.endTransmission();
}

int lireReg(uint8_t reg) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom(MPU_ADDR, (uint8_t)1) != 1) return -1;
  return Wire.read();
}

bool initMPU() {
  for (auto &b : BROCHAGES) {
    Wire.end();
    Wire.begin(b[0], b[1]);
    Wire.setClock(400000);
    if (lireReg(0x75) >= 0) {
      Serial.printf("# MPU trouvé sur sda=%d scl=%d\n", b[0], b[1]);
      ecrireReg(0x6B, 0x80); delay(100);
      ecrireReg(0x6B, 0x01); delay(10);
      ecrireReg(0x1A, 3);       // DLPF 44 Hz
      ecrireReg(0x19, 9);       // 100 Hz
      ecrireReg(0x1B, 2 << 3);  // +-1000 deg/s
      ecrireReg(0x1C, 2 << 3);  // +-8 g
      delay(50);
      return true;
    }
  }
  return false;
}

// Même conversion que le firmware de collecte (valeurs écrites dans les CSV), puis calibration
// seulement si le modèle a été entraîné sur des données calibrées, puis repère baguette si --repere.
bool lireMesure(float v[6]) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(MPU_ADDR, (uint8_t)14) != 14) return false;
  int16_t r[7];
  for (int i = 0; i < 7; i++) {
    uint8_t hi = Wire.read(), lo = Wire.read();
    r[i] = (int16_t)((hi << 8) | lo);
  }
  for (int i = 0; i < 3; i++) {
    // arrondi à 4 décimales comme dans les CSV (printf %.4f) : même entrée qu'à l'entraînement
    v[i] = roundf(r[i] / ACCEL_LSB * 10000.0f) / 10000.0f;
    v[3 + i] = roundf(r[4 + i] / GYRO_LSB * 10000.0f) / 10000.0f;
  }
#if MODELE_CALIBRE
  for (int i = 0; i < 3; i++) {
    v[i] = (v[i] - CAL_ACCEL_OFFSET_G[i]) / CAL_ACCEL_ECHELLE[i];
    v[3 + i] -= CAL_GYRO_BIAIS_DPS[i];
  }
#endif
#if MODELE_REPERE
  // axes de la baguette (orientation.json mesurée par la page) : v_baguette = R . v_capteur
  float c[6];
  for (int j = 0; j < 6; j++) c[j] = v[j];
  for (int i = 0; i < 3; i++) {
    v[i] = REP_R[3 * i] * c[0] + REP_R[3 * i + 1] * c[1] + REP_R[3 * i + 2] * c[2];
    v[3 + i] = REP_R[3 * i] * c[3] + REP_R[3 * i + 1] * c[4] + REP_R[3 * i + 2] * c[5];
  }
#endif
  return true;
}

void mesurerBiais() {
  Serial.println("# Ne bouge pas la baguette : mesure du biais gyro (1 s)");
  double s[3] = {0, 0, 0};
  int n = 0;
  float v[6];
  for (int k = 0; k < 100; k++) {
    if (lireMesure(v)) { for (int i = 0; i < 3; i++) s[i] += v[3 + i]; n++; }
    delay(10);
  }
  for (int i = 0; i < 3; i++) biaisG[i] = n ? s[i] / n : 0;
  Serial.printf("# biais gyro %.2f %.2f %.2f deg/s\n", biaisG[0], biaisG[1], biaisG[2]);
}

void info() {
  Serial.printf("# INFO firmware=%s classes=%d seuil_rejet=%.2f depart_dps=%.0f calibre=%d :",
                FIRMWARE_VERSION, MODELE_N_CLASSES, seuilRejet, departDps, MODELE_CALIBRE);
  for (int k = 0; k < MODELE_N_CLASSES; k++) Serial.printf(" %s", MODELE_CLASSES[k]);
  Serial.println();
}

void classer() {
  // Tampon circulaire -> tableau dans l'ordre chronologique
  int n = rempli;
  int debut = (tete - n + N_TAMPON) % N_TAMPON;
  for (int i = 0; i < n; i++)
    for (int j = 0; j < 6; j++) lin[i][j] = tampon[(debut + i) % N_TAMPON][j];
  uint32_t t0 = micros();
  modele_recentrer((const float (*)[6])lin, n, fen);
  float f[MODELE_N_FEATURES], p[MODELE_N_CLASSES];
  modele_features((const float (*)[6])fen, f);
  int k = modele_predire(f, p);
  uint32_t dt = micros() - t0;
  if (p[k] >= seuilRejet) {
    Serial.printf("# GESTE %s p=%.2f\n", MODELE_CLASSES[k], p[k]);
    digitalWrite(LED, LOW);   // XIAO : LED active à l'état bas
    ledJusqua = millis() + 500;
  } else {
    Serial.printf("# INCONNU (meilleur : %s p=%.2f)\n", MODELE_CLASSES[k], p[k]);
  }
  if (verbeux) {
    Serial.printf("#   %lu us, duree %d ech :", (unsigned long)dt, duree);
    for (int c = 0; c < MODELE_N_CLASSES; c++) Serial.printf(" %s=%.2f", MODELE_CLASSES[c], p[c]);
    Serial.println();
  }
}

void traiterCommande(String c) {
  c.trim();
  String u = c;
  u.toUpperCase();
  if (u == "INFO") info();
  else if (u.startsWith("SEUIL")) { seuilRejet = c.substring(5).toFloat(); info(); }
  else if (u.startsWith("DEPART")) { departDps = c.substring(6).toFloat(); info(); }
  else if (u == "VERBEUX") { verbeux = !verbeux; Serial.printf("# verbeux=%d\n", verbeux); }
}

void setup() {
  Serial.begin(115200);
  delay(1500);
  pinMode(LED, OUTPUT);
  digitalWrite(LED, HIGH);
  if (!initMPU()) {
    Serial.println("# ERREUR: MPU introuvable (GPIO8/9 et GPIO5/6), vérifier câblage et 3V3");
    while (true) delay(1000);
  }
  mesurerBiais();
#if MODELE_SYNTHETIQUE
  Serial.println("# ATTENTION : modele_baguette.h vient de DONNEES SYNTHETIQUES, relance modele/entrainer.py sur tes captures");
#endif
  info();
  Serial.println("# PRET : fais un geste");
  prochain_us = micros();
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { if (cmd.length()) traiterCommande(cmd); cmd = ""; }
    else if (cmd.length() < 32) cmd += ch;
  }
  if (ledJusqua && millis() > ledJusqua) { digitalWrite(LED, HIGH); ledJusqua = 0; }

  uint32_t maintenant = micros();
  if ((int32_t)(maintenant - prochain_us) < 0) return;
  prochain_us += PERIODE_US;
  if ((int32_t)(maintenant - prochain_us) > 100000) prochain_us = maintenant;  // retard rattrapé

  float v[6];
  if (!lireMesure(v)) return;   // trou : l'échantillon manque, comme dans les CSV
  for (int j = 0; j < 6; j++) tampon[tete][j] = v[j];
  tete = (tete + 1) % N_TAMPON;
  if (rempli < N_TAMPON) rempli++;

  float gx = v[3] - biaisG[0], gy = v[4] - biaisG[1], gz = v[5] - biaisG[2];
  float g = sqrtf(gx * gx + gy * gy + gz * gz);

  if (refractaire > 0) { refractaire--; return; }
  if (etat == 0) {
    auDessus = g > departDps ? auDessus + 1 : 0;
    if (auDessus >= 3) { etat = 1; duree = 3; calme = 0; }
  } else {
    duree++;
    calme = g < FIN_DPS ? calme + 1 : 0;
    if ((calme >= FIN_CALME && duree >= DUREE_MIN) || duree >= DUREE_MAX) {
      classer();
      etat = 0; auDessus = 0;
      refractaire = REFRACTAIRE;
    }
  }
}
