/*
  Baguette magique : firmware de collecte commun
  Conforme au protocole de collecte commun v0.1
  https://claude.ai/artifact/BwiTXCfaZKoLWJkhXsXjCm

  Carte  : ESP32-S3 DevKit ou Seeed XIAO ESP32S3 (core Arduino ESP32 >= 2.x, "USB CDC On Boot" active)
  Capteur: MPU6050 / GY-521 en I2C, sans bibliotheque externe (Wire seul)
  Cablage: VCC 3V3 (jamais 5 V), GND, AD0 a GND -> 0x68, et l'un des deux brochages I2C,
           detecte au demarrage (INFO dit lequel est utilise) :
             SDA GPIO8, SCL GPIO9  (DevKit ; sur la XIAO ce sont D9 et D10)
             SDA GPIO5, SCL GPIO6  (XIAO ESP32S3 : broches D4 et D5, marquees SDA et SCL)

  Commandes serie (une par ligne, 115200 bauds) :
    INFO       -> configuration relue dans les registres du capteur
    ESSAI      -> un essai de 200 echantillons (2 s a 100 Hz), puis arret seul
    ESSAI n    -> un essai de n echantillons (ex : ESSAI 100 pour le test de repere)
    STOP       -> interrompt un essai en cours
  Toute ligne commencant par '#' est un message, jamais une donnee.

  Sortie d'un essai :
    t_us,ax,ay,az,gx,gy,gz         (en tete)
    0,0.0123,-0.0210,0.9987,...    (n lignes, t_us remis a 0 au debut de l'essai)
    # FIN n=200 erreurs_i2c=0
  ax..az en g, gx..gz en deg/s, 4 decimales. Aucun filtrage ni calibration logiciel.
*/

#include <Wire.h>

#define FIRMWARE_VERSION "v1.1.0"

// Brochages I2C essayes dans l'ordre. Les donnees ne dependent pas du brochage.
const int BROCHAGES[][2] = {{8, 9}, {5, 6}};
int pinSda = 8, pinScl = 9;
const uint8_t MPU_ADDR = 0x68;
const uint32_t BAUD = 115200;

// Protocole : 100 Hz, +-8 g, +-1000 deg/s, DLPF ~44 Hz
const uint32_t FREQ_HZ = 100;
const uint32_t PERIODE_US = 1000000UL / FREQ_HZ;
const uint16_t ECHANTILLONS_PAR_ESSAI = 200;
const uint8_t ACCEL_FS = 2;   // 0:2g 1:4g 2:8g 3:16g
const uint8_t GYRO_FS  = 2;   // 0:250 1:500 2:1000 3:2000 deg/s
const uint8_t DLPF_CFG = 3;   // ~44 Hz

const float ACCEL_LSB[] = {16384.0f, 8192.0f, 4096.0f, 2048.0f};
const float GYRO_LSB[]  = {131.0f, 65.5f, 32.8f, 16.4f};
const int DLPF_HZ[] = {260, 184, 94, 44, 21, 10, 5, 0};

bool enCours = false;
bool capteurOk = false;
uint16_t restant = 0;
uint16_t nEmis = 0;
uint16_t erreursI2c = 0;
uint32_t t0_us = 0;
uint32_t prochain_us = 0;
String cmd;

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

// Scan I2C de chaque brochage connu : affiche les adresses trouvees (# I2C sda=8 scl=9 : 0x68)
// et garde le premier brochage ou le MPU repond en 0x68.
bool chercherMPU() {
  for (auto &b : BROCHAGES) {
    Wire.end();
    Wire.begin(b[0], b[1]);
    Wire.setClock(400000);  // 14 octets lus en ~0,4 ms
    Serial.printf("# I2C sda=%d scl=%d :", b[0], b[1]);
    int n = 0;
    for (uint8_t adr = 0x08; adr < 0x78; adr++) {
      Wire.beginTransmission(adr);
      if (Wire.endTransmission() == 0) {
        Serial.printf(" 0x%02X", adr);
        n++;
      }
    }
    Serial.println(n ? "" : " rien");
    if (lireReg(0x75) >= 0) {
      pinSda = b[0];
      pinScl = b[1];
      return true;
    }
  }
  return false;
}

bool initMPU() {
  int who = lireReg(0x75);  // WHO_AM_I
  if (who < 0) return false;
  Serial.printf("# WHO_AM_I=0x%02X\n", who);
  if (who != 0x68) {
    Serial.println("# ATTENTION: puce differente du MPU6050 d'origine (clone ?), registres supposes compatibles");
  }
  ecrireReg(0x6B, 0x80);  // reset
  delay(100);
  ecrireReg(0x6B, 0x01);  // reveil, horloge PLL gyro X
  delay(10);
  ecrireReg(0x1A, DLPF_CFG);       // CONFIG
  ecrireReg(0x19, 9);              // SMPLRT_DIV : 1 kHz / 10 = 100 Hz interne
  ecrireReg(0x1B, GYRO_FS << 3);   // GYRO_CONFIG
  ecrireReg(0x1C, ACCEL_FS << 3);  // ACCEL_CONFIG
  delay(50);
  return true;
}

bool lireMesure(int16_t v[7]) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B);  // ACCEL_XOUT_H .. GYRO_ZOUT_L
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(MPU_ADDR, (uint8_t)14) != 14) return false;
  for (int i = 0; i < 7; i++) {
    uint8_t hi = Wire.read();
    uint8_t lo = Wire.read();
    v[i] = (int16_t)((hi << 8) | lo);
  }
  return true;  // v[3] = temperature, ignoree
}

// Configuration relue sur le capteur (et non les constantes), pour session.json
void info() {
  int a = lireReg(0x1C), g = lireReg(0x1B), c = lireReg(0x1A);
  if (a < 0 || g < 0 || c < 0) {
    Serial.println("# ERREUR: MPU introuvable, verifier cablage, SDA/SCL et adresse");
    return;
  }
  int accel_g = 2 << ((a >> 3) & 3);
  int gyro_dps = 250 << ((g >> 3) & 3);
  int dlpf = DLPF_HZ[c & 7];
  Serial.printf("# INFO firmware=%s freq_hz=%lu n_essai=%u accel_range_g=%d gyro_range_dps=%d dlpf_hz=%d sda=%d scl=%d\n",
                FIRMWARE_VERSION, (unsigned long)FREQ_HZ, ECHANTILLONS_PAR_ESSAI,
                accel_g, gyro_dps, dlpf, pinSda, pinScl);
}

void finEssai() {
  enCours = false;
  Serial.printf("# FIN n=%u erreurs_i2c=%u\n", nEmis, erreursI2c);
}

void traiterCommande(String c) {
  c.toUpperCase();
  if (c.startsWith("ESSAI")) {
    if (!capteurOk) capteurOk = chercherMPU() && initMPU();
    if (!capteurOk) {
      Serial.println("# ERREUR: MPU introuvable, essai annule");
      return;
    }
    long n = c.length() > 5 ? c.substring(5).toInt() : ECHANTILLONS_PAR_ESSAI;
    if (n <= 0 || n > 6000) n = ECHANTILLONS_PAR_ESSAI;
    restant = (uint16_t)n;
    nEmis = 0;
    erreursI2c = 0;
    Serial.println("t_us,ax,ay,az,gx,gy,gz");
    t0_us = micros();
    prochain_us = t0_us;
    enCours = true;
  } else if (c == "STOP") {
    if (enCours) finEssai();
  } else if (c == "INFO") {
    info();
  }
}

void setup() {
  Serial.begin(BAUD);
  delay(1500);  // laisse le temps a l'USB CDC de l'ESP32-S3 de monter
  capteurOk = chercherMPU() && initMPU();
  if (!capteurOk) Serial.println("# ERREUR: MPU introuvable sur GPIO8/9 ni GPIO5/6 (D4/D5 XIAO) : verifier cablage, 3V3 et AD0");
  info();
  Serial.println("# PRET");
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      cmd.trim();
      if (cmd.length()) traiterCommande(cmd);
      cmd = "";
    } else if (cmd.length() < 32) {
      cmd += ch;
    }
  }

  if (!enCours) return;

  uint32_t maintenant = micros();
  if ((int32_t)(maintenant - prochain_us) < 0) return;
  // Cadencement absolu sur micros() : aucune derive cumulee, contrairement a delay(10)
  prochain_us += PERIODE_US;

  int16_t v[7];
  if (lireMesure(v)) {
    const float aL = ACCEL_LSB[ACCEL_FS], gL = GYRO_LSB[GYRO_FS];
    Serial.printf("%lu,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f\n",
                  (unsigned long)(maintenant - t0_us),
                  v[0] / aL, v[1] / aL, v[2] / aL,
                  v[4] / gL, v[5] / gL, v[6] / gL);
    nEmis++;
  } else {
    // Pas de ligne inventee : le trou se verra dans t_us et dans le compte de lignes
    erreursI2c++;
  }
  if (--restant == 0) finEssai();
}
