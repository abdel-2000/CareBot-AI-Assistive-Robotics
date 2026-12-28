#!/usr/bin/env bash
# V11.5: installa la libreria cyberwave (la STESSA versione di cwml_venv) in ~/cyberwave_libs, per carebot_venv.
# Non modifica carebot_venv né cwml_venv. Le dipendenze già presenti in carebot_venv (numpy, ...) NON vengono reinstallate.
set -e
VER=$("$HOME/cwml_venv/bin/python" -c "import importlib.metadata as m; print(m.version('cyberwave'))")
echo "cyberwave in cwml_venv: $VER  ->  installo la stessa in ~/cyberwave_libs"
"$HOME/carebot_venv/bin/pip" install --target "$HOME/cyberwave_libs" "cyberwave==$VER"
echo
echo "Controllo (gratis, nessuna simulazione):"
"$HOME/carebot_venv/bin/python" -c "
import sys, os; sys.path.append(os.path.expanduser('~/cyberwave_libs'))
import numpy, mujoco, cyberwave
print('cyberwave OK', cyberwave.__file__)
print('numpy', numpy.__version__, numpy.__file__)
print('mujoco', mujoco.__version__, mujoco.__file__)"
