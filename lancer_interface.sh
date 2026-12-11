#!/usr/bin/env bash
# Lance la page locale de la baguette (Linux / macOS) : bash lancer_interface.sh
# Cree au premier lancement un environnement Python isole (.venv) avec pyserial et flask,
# car pip refuse souvent d'installer dans le Python du systeme (externally-managed-environment).
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Premier lancement : creation de .venv et installation de pyserial et flask..."
  python3 -m venv .venv || { echo "ECHEC : installe d'abord le paquet python3-venv (sudo apt install python3-venv)"; exit 1; }
fi
.venv/bin/pip install -q -r collecte/requirements.txt
# Une ancienne version de la page encore ouverte garde le port 5000 : on l'arrete
if pgrep -f "collecte/interface_web.py" >/dev/null; then
  echo "Arret de l'ancien serveur de la page..."
  pkill -f "collecte/interface_web.py" || true
  sleep 1
fi
if [ "$(uname)" = "Linux" ] && [ "$(id -u)" != 0 ] && ! id -nG | grep -qwE "dialout|uucp"; then
  echo "ATTENTION : ton utilisateur n'est pas dans le groupe dialout, le port serie risque d'etre refuse."
  echo "  sudo usermod -aG dialout \$USER   puis deconnexion/reconnexion de la session"
fi
echo "Ferme le moniteur serie de l'IDE Arduino : il bloque le port."
exec .venv/bin/python collecte/interface_web.py "$@"
