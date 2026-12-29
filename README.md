# SO-101 CareBot

**A multi-agent assistive robot that helps a person drink — built simulation-first, ready for the real SO-101 arm.**

The person says *"voglio bere"* / *"I want to drink"*. CareBot finds the glass, plans the motion,
asks for confirmation, brings the glass to the person's mouth, tilts it sip by sip, and puts it back.
An LLM can propose what to do, but **every motion must pass a deterministic Safety Controller**,
and the person can **stop the arm at any time** by voice (5 languages) or keyboard.

[![tests](https://github.com/abdel-2000/CareBot-AI-Assistive-Robotics/actions/workflows/tests.yml/badge.svg)](https://github.com/abdel-2000/CareBot-AI-Assistive-Robotics/actions)
![python](https://img.shields.io/badge/python-3.10%2B-blue) ![license](https://img.shields.io/badge/license-MIT-green)

> 🇮🇹 Versione italiana più sotto · Code comments are mostly in Italian; the terminal interface is English with `--lang en` (V12).

---

## 🏁 Cyberwave Builders · Cohort 3 — final version V12.2 (28 Dec 2026)

**Real camera + AI on the PC, robot in the Cyberwave Cloud.** A real UGREEN camera watches a real table with real cups
(YOLO + SPILL liquid detection + ArUco table calibration). CareBot plans locally (voice, perception, IK, Safety
Controller, local MuJoCo twin) and the **SO-101 in Cyberwave Cloud MuJoCo** executes the drinking cycle, step by step.

🎬 **Demo video (3 min 35 s):** https://www.youtube.com/watch?v=JkZhsrb0pkE

[![CareBot demo video](https://img.youtube.com/vi/JkZhsrb0pkE/hqdefault.jpg)](https://www.youtube.com/watch?v=JkZhsrb0pkE)

| What | Result in the official cloud run (28 Dec 2026, 23:57–00:01) |
|---|---|
| Voice (English) | "I want to drink some water" → plan → "Do you confirm? Say yes." → "Yes" |
| Cloud response test | 1.1 / 1.0 / 1.0 s (3 good in a row required) |
| Grasp in the cloud | glass between the fingers 3.8 mm from plan, real grasp (lifted 76.5 mm) — no weld, no teleport |
| In front of the mouth | 2.5 mm from plan; predicted contact −1.3 mm (must be ≤ +3 mm inside the lip) |
| Rim on the lower lip (cloud) | 3.6 mm (touch) · **1.6 mm** (sip 1) · **3.1 mm** (sip 2) — no penetration |
| End | "You had 2 sips. I put the glass back." — glass back, HOME, cloud simulation stopped |

How the cloud is kept honest and safe (`backends/cyberwave_backend.py`, `backends/cyberwave_link.py`):
- the cloud runs only the plan approved by the **Safety Controller** (R1–R17, token-verified); the LLM cannot bypass it;
- before moving: cloud robot at HOME, cloud glass = camera glass (≤ 20 mm), no collisions with cloud objects,
  3 good response tests; during motion: glass between the fingers before closing, real lift, no slip, mouth gate at 8 cm,
  delay/queue guard (stops if the cloud moves toward an old command);
- the **local twin mirrors the cloud**: the twin person is aligned to the real cloud lower lip (measured from the
  cloud mesh) and the twin water glass has the cloud size (r 25 mm);
- the Cyberwave scene follows the camera (cups moved only at HOME, with the cloud simulation off);
- voice / keyboard / camera **STOP** at any time → arm holds → "resume" → "go home" → "yes" (safe return).

**Real vs estimated vs simulated:** camera images and cup positions on the table are **real**; water level is
**estimated** (SPILL) and the drunk volume is **computed** (glass geometry, max 15 ml per sip, not a fluid simulation);
the table→robot transform, the robot and the person are **simulated** (Cyberwave Cloud MuJoCo).
**Not validated with a real person; the physical SO-101 has not been used yet.**

```bash
./avvia.sh --backend cyberwave --ugreen --voice --speak --lang en                  # free check (no cloud simulation)
./avvia.sh --backend cyberwave --ugreen --voice --speak --lang en --accetto-costo  # runs in Cyberwave Cloud MuJoCo (uses credits)
```
Details: [`docs/v12_english.md`](docs/v12_english.md) · [`docs/v11_11_bevuta_cloud.md`](docs/v11_11_bevuta_cloud.md) ·
[`docs/v11_5_cyberwave.md`](docs/v11_5_cyberwave.md). The Cyberwave API key is read from `~/.config/cyberwave/api_key`
and is **never** stored in this repository.

---

## Why this project

Assistive robotics must be **useful** and **provably careful**. CareBot explores how to combine
modern AI (speech, vision, LLM reasoning) with **hard safety rules that the AI cannot bypass**,
on a low-cost open-source arm ([SO-101](https://github.com/TheRobotStudio/SO-ARM100)).

## Architecture

```mermaid
flowchart LR
    V[Voice<br/>Whisper STT · Piper TTS] --> C[Conversation Agent]
    C --> O[Orchestrator Agent]
    B[LLM brain<br/>Google ADK + Ollama<br/>optional] -. proposes .-> O
    O --> P[Perception Agent<br/>glass position]
    O --> H[Human Tracking Agent<br/>mouth position]
    O --> M[Motion Agent<br/>trajectory + IK]
    M --> T[Digital Twin Agent<br/>MuJoCo collision check]
    O ==> S{{Safety Controller<br/>R1–R17}}
    S ==>|approved plan + SHA-1 token| E[Execution Agent]
    E --> BK[Backend]
    BK --> D1[dry_run]
    BK --> D2[MuJoCo sim]
    BK --> D3[fake SO-101]
    BK --> D4[LeRobot · real SO-101<br/>read-only by default]
    X[StopMonitor<br/>voice + keyboard] -. STOP .-> E
```

Agents talk through a small message bus (`protocols/`). The Execution Agent only runs a plan
whose fingerprint matches the one the Safety Controller approved — a plan changed after approval is rejected.

## Safety Controller (deterministic, `safety/safety_controller.py`)

| Rule | What it enforces |
|---|---|
| R1 | Emergency stop words, also similar spellings ("pasta" → "basta"); IT / EN / FR / AR (+ Cyrillic Whisper outputs) |
| R2–R4 | Joint limits, workspace, velocity — slower near the person |
| R5 | Watchdog / timeouts per step and per task |
| R6 | Valid, calibrated coordinates |
| R7 | Near the person every step requires valid mouth tracking |
| R8 | Collision check (MuJoCo twin); a real robot without a check is refused |
| R9 | Explicit user confirmation ("sì") before executing |
| R10 | Only the approved plan can run (SHA-1 token) |
| R11 | Every decision logged (JSONL) |
| R12–R14 | Drinking: max tilt, tilt only near the mouth, mouth must be open, contact speed limit |
| R15 | A new task starts only from HOME with an empty gripper |
| R16 | Real-robot stages: `senza_persona` → `manichino` → `persona` (only after 5 logged mannequin cycles) |
| R17 | Simulated table→robot transform allowed ONLY with simulation backends (dry_run / MuJoCo / Cyberwave Cloud MuJoCo), never with the real robot |

Plus a **safe return** after a stop ("riprendi" → "torna a casa" → "sì"): the arm straightens the
glass, moves away from the face, puts the glass back and goes home — through the same checks.

## Quick start (no robot, no GPU)

```bash
git clone https://github.com/abdel-2000/CareBot-AI-Assistive-Robotics.git
cd CareBot-AI-Assistive-Robotics
python3 -m venv .venv && .venv/bin/pip install pytest numpy
.venv/bin/python main.py --say "voglio bere"          # dry run: full agent pipeline, 28-step plan
.venv/bin/python -m pytest -q                          # tests run here; the ones that need MuJoCo / audio / Cyberwave skip
```

Optional components (`requirements.txt`):

| Feature | Needs | Flag |
|---|---|---|
| Voice in / out | faster-whisper, piper-tts | `--voice --speak` |
| LLM reasoning | Ollama + Google ADK | `--llm` |
| Physics simulation + IK | MuJoCo 3.17 + SO-101 scene (not included, see below) | `--backend mujoco` |
| Fake SO-101 (motor lag, faults) | — | `--backend fake_robot` |
| Real SO-101 | LeRobot (separate venv), calibration | `--backend lerobot` (read-only unless `--muovi-robot-vero`) |
| Live mouth tracking | [mouth-tracking](https://github.com/abdel-2000/mouth-tracking) via UDP | `--webcam` |

The MuJoCo scene (SO-101 model + table + glass + person) lives in a separate project and is
referenced from `config/carebot_v10.json`.

## Results so far (simulation)

- Full drinking cycle in MuJoCo with IK and water-level visualisation; on the fake SO-101 the
  28-step cycle completes with motor lag below 0.15 rad.
- Stop tested during sip, near the lips, while lifting and approaching: the arm always returned
  home, the glass was put back within 0.1 mm, the face was not touched.
- 183 tests pass (91 skip without optional dependencies such as MuJoCo / Cyberwave / audio).
- Cyberwave Cloud: full drinking cycle in the cloud (see the Cohort 3 section above).

## Honest status

| | |
|---|---|
| ✅ | Multi-agent pipeline, Safety Controller, stop + safe return, IK, MuJoCo twin, fake robot |
| ✅ | LeRobot backend (read-only by default, staged real-robot tests) |
| ⏳ | Tests on the physical SO-101 (arm not yet delivered) |
| ✅ | Glass position and level from a real UGREEN camera (YOLO + SPILL + ArUco); table→robot transform still simulated |
| ✅ | Cyberwave Cloud MuJoCo execution with live twin, scene sync and safety gates (V11.5–V12.2) |
| ✅ | English interface (`--lang en`), Italian kept |

**This system is not validated for use with a real person.** Physical tests must follow the
stages: no person → mannequin → person.

## Related work

- [ros2-security-monitor](https://github.com/abdel-2000/ros2-security-monitor) — multi-agent IDS + IPS for ROS 2
- [mouth-tracking](https://github.com/abdel-2000/mouth-tracking) — real-time mouth tracking for the drinking target

Version-by-version history (Italian): [`docs/version_history_it.md`](docs/version_history_it.md).

---

## 🇮🇹 In breve

**SO-101 CareBot** è un robot assistivo multi-agente che aiuta una persona a bere.
La persona dice "voglio bere": il robot trova il bicchiere, pianifica il movimento, chiede conferma,
porta il bicchiere alla bocca, lo inclina a piccoli sorsi e lo rimette a posto.

- Un LLM locale (Ollama) può **proporre** cosa fare, ma ogni movimento passa da un **Safety Controller
  deterministico** (regole R1–R17) che l'LLM non può aggirare.
- La persona può **fermare il braccio in ogni momento**, a voce (italiano, inglese, francese, arabo) o da tastiera,
  e poi farlo **tornare a casa in sicurezza**.
- Sviluppato **prima in simulazione** (MuJoCo, robot finto), con un backend LeRobot già pronto per il SO-101 vero
  (in sola lettura finché non lo si abilita esplicitamente).

Prova veloce: `python main.py --say "voglio bere"`. Il sistema **non** è validato per l'uso con persone reali.

## Author

**Abdellatif** — Robotics & AI · Rome, Italy · [github.com/abdel-2000](https://github.com/abdel-2000)

License: MIT
