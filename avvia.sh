#!/usr/bin/env bash
# V11.2.2: avvia CareBot con le librerie CUDA 12 per Whisper sulla GPU (cartella separata ~/cuda12_libs,
# carebot_venv non viene toccato). Se la cartella non c'è, Whisper usa la CPU (lo scrive all'avvio).
#   ./avvia.sh --backend mujoco --real-time --viewer --voice
cd "$(dirname "$0")"
if [ -d "$HOME/cuda12_libs/nvidia" ]; then
  LIBS=$(ls -d "$HOME"/cuda12_libs/nvidia/*/lib 2>/dev/null | tr '\n' ':')
  export LD_LIBRARY_PATH="${LIBS}${LD_LIBRARY_PATH}"
fi
# V11.5: la libreria Cyberwave sta in ~/cyberwave_libs (./installa_cyberwave.sh); main.py la aggiunge IN FONDO al
#   percorso solo con --backend cyberwave, così numpy/mujoco di carebot_venv restano quelli di sempre.
exec "$HOME/carebot_venv/bin/python" main.py "$@"
