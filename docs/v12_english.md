# CareBot V12 — English interface for the Cyberwave Builders video (28 Dec 2026)

V12 = V11.11.1 (final stable version) + an **English interface**. Italian is kept, unchanged.

**Only presentation changes.** Algorithms, kinematics, Motion Planner, physics, Safety Controller rules, thresholds
and Cyberwave Cloud integration are the SAME code as V11.11.1. The new `i18n.py` translates the text that CareBot
prints in the terminal and the reasons it speaks; nothing else.

## Start (English)
```bash
cd ~/carebot_v12_en
./avvia.sh --backend cyberwave --ugreen --voice --speak --lang en                  # free check
./avvia.sh --backend cyberwave --ugreen --voice --speak --lang en --accetto-costo  # PAID cloud run
```
`--lang en` = microphone in English + English replies + English terminal. `--ui it|en` sets only the terminal.
Without `--lang en` everything is in Italian as in V11.11.1.

## Voice commands (already bilingual in the Safety Controller, not changed)
| Action | English | Italiano |
|---|---|---|
| ask for water | "I would like some water", "I'm thirsty" | "voglio bere acqua" |
| confirm | "yes" | "sì" |
| STOP (also while moving) | "stop", "halt" | "basta", "stop", "fermo" |
| unlock after STOP | "resume", "continue" (or `r` + ENTER) | "riprendi" |
| safe return to HOME | "go home" | "torna a casa" |

## Vision interface
The UGREEN camera window (posizione_bicchiere_v3_4) was already in English: "ArUco table: OK", "Clear liquid (water?)",
"Dark liquid (coffee/cola/tea?)", "Empty", "Robot: Reachable / Out of reach", "Robot base: SIMULATED".

## Tests (sandbox, fake cloud)
- 183 tests passed (4 new: Italian unchanged, English lines without Italian words and with the same numbers, English
  voice words, complete English replies).
- Full cycle in English: "I would like some water" -> "I found the glass and prepared a safe movement. Do you confirm?
  Say yes." -> "yes" -> 2 sips -> "You had 2 sips. I put the glass back." -> HOME, cloud stopped.
- Voice STOP in English during sip 1: VoiceStop hears "Stop!" -> "🛑 STOP (voice: Stop!) — arm holding still. To
  unlock: 'resume'." -> "resume" -> "go home" -> "yes" -> "Done: I am back in the start position."
- Italian mode: same full cycle as V11.11.1.

## V12.2 (28 Dec, authorised by Abdellatif) — twin water glass = cloud water glass
Runs at 22:24 and 22:33: the cloud glass was between the fingers (9.6 mm), but in the LOCAL twin the open fingers
landed on the rim of its wider glass (r 30 mm vs 25 mm in the cloud): local arm blocked 0.13 / 0.27 rad, stop
(correct). V12.2 sets the twin water glass collision radius to the cloud one (25 mm) in cloud mode only
(`cyberwave.gemello_bicchiere_come_cloud`, default true). Robot, plan, Safety Controller, thresholds and cloud: unchanged.
Fake cloud: old twin at X 18.5 / Y 11.5 -> "descend_glass: joints not reached (0.28 rad)" (as on the PC);
V12.2 at X 18.5 / Y 11.5 and X 19.5 / Y 10.5 -> full cycle, 2 sips, glass back 6 mm, HOME. 183 tests passed.

## ★ Official video run — 28 Dec 2026, 23:16–23:20 (Italy), V12.2, English, PAID cloud run
Recording `2026-12-28_23-16-22.mkv` (3 min 56 s, 1920×1080): UGREEN camera on the left, Cyberwave "SO-101 Bere (Copy)"
on the right, terminal below. FULL CYCLE in the cloud:
- response tests 1.0 / 1.2 / 1.2 s OK; glass between the fingers 4.0 mm; real grasp (lifted 76.3 mm); in front of the mouth 3.1 mm;
- predicted contact −1.8 mm forward; cloud rim–lip: touch_lip 3.9 mm, sip1_hold **1.7 mm**, sip2_hold **2.8 mm** (no penetration);
- "You had 2 sips. I put the glass back." — status done, 2 sips, 13.2 ml (ESTIMATED), HOME, cloud stopped.
