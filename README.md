# Magic wand (Baguette magique)

**Recognizing hand gestures with a small microcontroller, a motion sensor and a 9 KB neural network.**

A breadboard held like a wand: a Seeed XIAO ESP32S3 at the handle, an MPU6050 at the tip. Draw a circle, a lightning bolt, a triangle or a figure eight in the air, and the board tells you which one, on its own, with no PC and no cloud. Everything is built from scratch: the data collection firmware, a web interface for collecting and analysing data, data augmentation, and a 1D CNN quantized to int8 with its own hand written C inference engine.

Embedded AI project built in class (A5 CREATECH), following a data collection protocol shared by the whole class.

![The model recognizes gestures replayed live](docs/images/test_modele.gif)

*The Test modèle tab: the int8 CNN classifies real gestures replayed by the board simulator. It runs the exact same computation as the ESP32, checked bit for bit.*

> The code, the interface and the file names are in French. Class names: `cercle` = circle, `eclair` = lightning bolt, `triangle`, `huit` = figure eight, `expe` = a custom move, `bruit` = noise (no gesture).

## At a glance

| | |
|---|---|
| Classes | `cercle`, `eclair`, `triangle`, `huit`, `expe` (twist near the body, then throw the arm forward), `bruit` (no gesture) |
| Real data | 185 recordings of 2 s at 100 Hz (154 gestures, 31 noise), one person, two days |
| Training data | 1,200 windows (the real ones + 1,015 synthetic variants) |
| Model | 1D CNN, 3 convolutions, 8,710 parameters |
| On device | **9.2 KB** of int8 weights, 3.2 KB of activation RAM, 0.32 M multiply accumulates per gesture |
| Accuracy | **99.5%** on real recordings (grouped cross validation, int8), 96% from one day to another |

## The interface

A local web page (Flask + plain JavaScript) drives the board over USB serial. Every screenshot below is a real capture of that page, connected to the board simulator included in this repository, with the real recorded data.

| | |
|---|---|
| **Temps réel (live)**: the 6 axes scroll by, with gravity free acceleration (Madgwick filter) and a 3D wand. ![Live view](docs/images/temps_reel.png) | **Calibration**: the wand frame is measured from 2 poses, then gyro bias and 6 accelerometer positions. ![Calibration](docs/images/calibration.png) |
| **Collecte (collection)**: one tab per class, a shuffled mode that randomizes the order, levels S1 to S4, countdown, automatic quality checks. ![Collection](docs/images/collecte.png) | **Revue (review)**: one card per recording with its rotation and translation drawings, to keep or reject. ![Review](docs/images/revue.png) |
| **Rejeu (replay)**: every recorded gesture redrawn, here the last 10 circles overlaid to check they start at the same point and turn the same way. ![Replay](docs/images/rejeu.png) | **Test modèle (model test)**: the int8 CNN runs on the live stream, showing the probabilities and the 2 s window actually classified. ![Model test](docs/images/test_modele.png) |

## Hardware and wiring

* Seeed Studio XIAO ESP32S3 (Plus), native USB
* GY-521 (MPU6050, 3 axis accelerometer and gyroscope)
* A breadboard acting as the wand: board and cable at the handle, sensor at the tip

| MPU6050 (GY-521) | XIAO ESP32S3 | ESP32 S3 DevKit |
|---|---|---|
| VCC | 3V3 | 3V3 |
| GND | GND | GND |
| SDA | GPIO8 (pad D9) | GPIO8 |
| SCL | GPIO9 (pad D10) | GPIO9 |
| AD0 | GND (address 0x68) | GND |

Sensor settings: 100 Hz, ±8 g, ±1000 °/s, 44 Hz low pass filter. The firmware tries GPIO8/9 then GPIO5/6 and prints an I2C scan at boot.

## Pipeline

```
 wand ──USB serial──▶ web interface ──▶ data/brut/oscar/<class>/oscar_<class>_001.csv
 (collection firmware)  (quality checks,    one raw CSV per gesture, essais.csv log,
                         review, rejects)     calibration and wand frame alongside
                                │
                                ▼
          modele/augmenter_dataset.py   grip rotation, speed, shift, noise
                                │       (200 windows per class, fixed seed)
                                ▼
          modele/entrainer_cnn.py       PyTorch 1D CNN, grouped cross validation,
                                │       int8 quantization, C export
                                ▼
          firmware/baguette_cnn/        hand written int8 engine (cnn_int8.h)
                                        + generated modele_cnn.h ──▶ ESP32S3
```

1. **Collection.** The firmware sends 200 rows of `t_us,ax,ay,az,gx,gy,gz` per recording. CSV files stay raw, in sensor axes; calibration and wand frame are separate JSON files, so the original is never lost.
2. **Quality checks.** Still start, "no gesture", "cut off end", all zero rows (loose wire). A failed recording goes to `data/rejets/`; nothing is ever deleted.
3. **EDA, cleaning, normalization.** `notebooks/baguette_eda_nettoyage_normalisation.ipynb`.
4. **Augmentation.** Each real recording yields 4 to 7 variants (rotated grip, slower or faster gesture, shifted, noisier). The link to the source recording is kept so evaluation can never leak.
5. **Model.** Conv1d 6→16 (k7, stride 2), 16→32 (k5, stride 2), 32→32 (k5, stride 2), fused BatchNorm, ReLU, global average pooling, dense 32→6. Input: 2 s centred on gyro energy, per axis z-score.
6. **On device.** Per channel int8 weights, per tensor int8 activations. `modele/verifier_cnn_c.py` compiles the C code with gcc and compares it to Python on 370 windows: 0 disagreements. The sketch builds for the XIAO (318 KB of flash, 15%).

## Results, and their limits

Evaluation only tests **real** recordings, with a split **grouped by source recording**: when a recording is in the test set, all its synthetic variants are removed from training.

| candidate | size | real, grouped | day to day | robustness (rotated grip, speed, noise) |
|---|---|---|---|---|
| features + MLP | 1,894 params | 98.9% | 95.0% | 97.5% |
| **int8 1D CNN (chosen)** | **9,240 bytes** | **99.2%** | **96.0%** | **99.1%** |
| depthwise TCN | 6,470 params | 99.2% | 96.0% | 99.1% |
| GRU 32 | 4,038 params | 99.2% | 89.1% | 92.5% |
| CNN without synthetic data | 8,710 params | 98.9% | 96.0% | 96.1% |

The final model reaches 99.5% (1 error out of 185) in 5 fold cross validation, and that error is a recording with no actual gesture. Full report (French): [`modele/sortie_cnn/RAPPORT_MODELE.md`](modele/sortie_cnn/RAPPORT_MODELE.md).

What to keep in mind before getting excited:

* **One person only.** These numbers measure recognition of *my* gestures. Generalization to someone else is not tested yet; the honest test is "leave one person out" on the class dataset.
* **The dataset is too easy to separate architectures.** All candidates land between 99 and 99.5%; the CNN was chosen for its robustness and lossless int8 quantization.
* **The noise class is thin.** All 31 real noise recordings are "wand lying on the table". Random waving has not been collected.
* **Synthetic data buys robustness, not score.** Without it, the CNN drops to 85% when the grip is rotated by 25°.
* **Latency on the board is not measured yet** (estimated at a few milliseconds; the firmware's `VERBEUX` command prints it).

## Running it

### Without a board (simulator)

```bash
bash lancer_interface.sh                    # creates .venv, installs flask, pyserial, numpy
python3 collecte/simulateur_carte.py        # in another terminal: prints a /dev/pts/N port
```

Open http://127.0.0.1:5000, expand "Options avancées", type the `/dev/pts/N` port, then click Connecter. In the simulator terminal, `REJEU cercle` replays a real recording (generate the augmented dataset first, see below). Linux and macOS only.

### With the board

1. Flash `firmware/baguette_collecte/` (Arduino IDE: board `XIAO_ESP32S3`, USB CDC On Boot = Enabled), or from the command line:
   ```bash
   arduino-cli compile --upload -p /dev/ttyACM0 --fqbn "esp32:esp32:XIAO_ESP32S3_Plus:USBMode=hwcdc,CDCOnBoot=default" firmware/baguette_collecte
   ```
   Watch out: on XIAO boards `CDCOnBoot=default` means Enabled; on the DevKit it is the opposite.
2. `bash lancer_interface.sh`, pick `/dev/ttyACM0`, measure the wand frame, calibrate, collect.

### Retrain and deploy

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python modele/augmenter_dataset.py --seed 20261211   # rebuilds data/traite/data_oscar
.venv/bin/python modele/entrainer_cnn.py                       # report + firmware/baguette_cnn/modele_cnn.h
.venv/bin/python modele/verifier_cnn_c.py                      # C output matches Python (needs gcc)
arduino-cli compile --upload -p /dev/ttyACM0 --fqbn "esp32:esp32:XIAO_ESP32S3_Plus:USBMode=hwcdc,CDCOnBoot=default" firmware/baguette_cnn
```

The board then prints `# GESTE cercle p=0.97` or `# INCONNU (...)` on the serial port and lights its LED. Commands: `INFO`, `SEUIL 0.65` (reject threshold, default 0.65), `DEPART 50` (trigger in °/s), `VERBEUX` (verbose).

## Repository layout

| Folder | Contents |
|---|---|
| `firmware/baguette_collecte/` | Collection: 100 Hz stream, `INFO`, `ESSAI`, `STOP` commands |
| `firmware/baguette_cnn/` | On device recognition with the int8 CNN (`cnn_int8.h` engine, generated `modele_cnn.h`) |
| `firmware/baguette_inference/` | First version (MLP on 52 features), kept for comparison |
| `collecte/` | Web interface (`interface_web.py`, `web/`), command line collection, calibration, wand frame, board simulator |
| `modele/` | Augmentation, model comparison, CNN training, C verification |
| `notebooks/` | EDA, cleaning and normalization |
| `data/brut/oscar/` | My successful recordings, one raw CSV per gesture, with `essais.csv` |
| `data/rejets/oscar/` | Failed or cancelled recordings (never read by training) |
| `data/calibration/` | Measured wand frames |
| `docs/` | [Detailed guide](docs/GUIDE.md) and [calibration method](docs/calibration.md) (French), screenshots |

Not in the repository: the augmented dataset (`data/traite/data_oscar/`, 50 MB, rebuilt identically by the command above) and the unified class dataset (`data/classe/`), which contains other students' data.

## License

Code under the [MIT](LICENSE) license. The data in `data/` is my own and may be reused with credit to this project.
