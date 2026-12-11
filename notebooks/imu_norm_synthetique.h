// Généré par le notebook EDA baguette magique. Ne pas éditer à la main.
// Entrée attendue : valeurs brutes int16 du MPU, ordre ax ay az gx gy gz.
#pragma once
#define IMU_FS_HZ 100
#define IMU_WIN 200
static const float IMU_LSB[6]       = {4096.000000f, 4096.000000f, 4096.000000f, 32.800000f, 32.800000f, 32.800000f};
static const float IMU_MU[6]        = {-0.045812f, 0.000382f, 0.999966f, -2.181470f, 1.962367f, 7.158784f};
static const float IMU_INV_SIGMA[6] = {4.593641f, 3.163909f, 61.743078f, 0.028963f, 0.072037f, 0.018049f};
static inline float imu_norm(int16_t raw, int ch) {
    return ((float)raw / IMU_LSB[ch] - IMU_MU[ch]) * IMU_INV_SIGMA[ch];
}
