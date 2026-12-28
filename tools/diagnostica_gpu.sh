#!/usr/bin/env bash
# DIAGNOSTICA GPU (V11.2) — SOLO LETTURA: non installa, non rimuove, non cambia niente.
# Uso:  bash tools/diagnostica_gpu.sh  2>&1 | tee logs/diagnostica_gpu.txt
# Problema da capire: nvidia-smi funziona, ma PyTorch dice "CUDA unknown error" e usa la CPU.

PY="${1:-$HOME/cwml_venv/bin/python}"
echo "=== 1. sistema ==="
uname -r
uptime
echo
echo "=== 2. driver NVIDIA ==="
nvidia-smi --query-gpu=name,driver_version,memory.used,memory.total,pstate --format=csv 2>&1
nvidia-smi 2>&1 | head -4 | tail -1
cat /proc/driver/nvidia/version 2>&1 | head -2
echo
echo "=== 3. moduli del kernel (nvidia_uvm serve a CUDA, non a nvidia-smi) ==="
lsmod | grep -E '^nvidia' || echo "NESSUN modulo nvidia caricato"
echo
echo "=== 4. file di dispositivo (/dev/nvidia-uvm deve esserci) ==="
ls -l /dev/nvidia* 2>&1
echo
echo "=== 5. versioni installate (driver del pacchetto vs driver caricato) ==="
dpkg -l 2>/dev/null | grep -E 'nvidia-driver-|libnvidia-compute-' | awk '{print $2, $3}'
command -v dkms >/dev/null && dkms status 2>&1 | grep -i nvidia
command -v mokutil >/dev/null && mokutil --sb-state 2>&1
echo
echo "=== 6. sospensione dal boot (dopo una sospensione nvidia_uvm a volte si rompe) ==="
journalctl -b --no-pager 2>/dev/null | grep -cE 'PM: suspend entry|Suspending system' | sed 's/^/sospensioni dal boot: /'
journalctl -k -b --no-pager 2>/dev/null | grep -iE 'NVRM|nvidia-uvm|Xid' | tail -8
echo
echo "=== 7. PyTorch ($PY) ==="
CUDA_LAUNCH_BLOCKING=1 "$PY" - <<'EOF' 2>&1 | grep -v Warning
import os, torch
print("torch", torch.__version__, "| compilato per CUDA", torch.version.cuda)
print("architetture nel pacchetto:", torch.cuda.get_arch_list() if hasattr(torch.cuda, "get_arch_list") else "?")
print("CUDA_VISIBLE_DEVICES =", os.environ.get("CUDA_VISIBLE_DEVICES"))
try:
    ok = torch.cuda.is_available()
    print("cuda disponibile:", ok)
    if ok:
        print("GPU:", torch.cuda.get_device_name(0), "capacità", torch.cuda.get_device_capability(0))
        x = torch.ones(1000, device="cuda"); print("prova di calcolo:", float((x * 2).sum()))
except Exception as e:
    print("ERRORE:", type(e).__name__, e)
EOF
echo
echo "=== COME LEGGERE ==="
cat <<'TXT'
- nvidia-smi OK + "CUDA unknown error" + nvidia_uvm MANCANTE o sospensioni > 0  -> quasi sempre nvidia_uvm
  rotto dopo la sospensione. Rimedio (lo decidi tu, NON lo fa lo script):
     riavviare il PC   oppure   sudo rmmod nvidia_uvm && sudo modprobe nvidia_uvm
- RTX 5050 = architettura Blackwell (sm_120): serve PyTorch compilato per CUDA 12.8 o più (cu128).
  Se nella lista "architetture" manca sm_120, PyTorch non può usare la GPU anche con il driver giusto
  (di solito l'errore è "no kernel image", non "unknown error").
- Versione del driver nel pacchetto diversa da quella caricata (punto 2 vs 5) -> serve un riavvio.
- NON reinstallare i driver senza aver letto questo risultato.
TXT
