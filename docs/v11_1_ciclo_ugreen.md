# CareBot V11.1 — dalla camera UGREEN al ciclo di bevuta in MuJoCo (fase 2)

Data: 24 dicembre 2026. Base: CareBot v11.0 (fase 1, provata con la camera vera). v11.0 e v10.0.1 non sono state modificate.

## Flusso

1. "voglio bere acqua" → Orchestrator → Perception (`find_object`, camera UGREEN):
   - scelta del bicchiere (regole di v11.0);
   - posizione **tavolo → base del robot** (`vision/table_to_base.py`).
2. **R17** (Safety Controller): la trasformazione è "simulata", quindi è accettata **solo** con dry_run o mujoco.
3. **Gemello digitale:** `sync_scene` mette i bicchieri della scena MuJoCo **dove li vede la camera**, con il braccio in HOME e a mani vuote, poi la fisica si assesta. I bicchieri in più della scena, che la camera non vede, vanno sul pavimento lontano.
4. Bocca (Human Tracking) → Motion Planner (IK) → Safety Controller (piano + collisioni, **con i bicchieri veri vicini**) → domanda di conferma.
5. "sì" → si ricontrolla **subito** il bicchiere (`verify_cup`): c'è ancora, la calibrazione è valida, si è spostato al massimo di 2 cm.
6. Esecuzione. Durante il movimento resta attivo **VisionWatch** (nuova fonte di STOP), oltre a tastiera e voce.
7. Presa → bocca (sorsi) → rimesso giù → HOME.

## Trasformazione tavolo → robot: **SIMULATA**

`config/carebot_v10.json`, sezione `ugreen.tavolo_to_base`:
```json
{"tipo": "simulata", "base_in_tavolo_cm": [8.0, 40.0], "rotazione_z_deg": 0.0,
 "z_tavolo_m": 0.0, "altezza_bicchiere_m": 0.09}
```
- La base del robot è **decisa da noi**: 8 cm a destra e 40 cm dietro il centro del marker ID0, con gli assi paralleli. Non è misurata.
- Scala 1:1: i cm del tavolo restano cm veri.
- Scelta così perché la zona raggiungibile dall'intero ciclo di bevuta (IK fino alla bocca) copre i bicchieri della prova reale. Mappa della zona raggiungibile (passo 2 cm, `#` = ciclo pianificabile):
```
Y=25 .................###
Y=21 ................####
Y=17 .............#######
Y=13 .###################
Y= 9 ###################.
Y= 5 ################....
Y= 1 .###########........
      X = 0 ............ 38 cm
```
- **Z:** non misurata. Il fondo del bicchiere sta sul piano dei marker; il centro è a metà dell'altezza configurata (9 cm, il bicchiere della simulazione). Il messaggio lo dice (`z_misurata: false`).
- Per il SO-101 fisico serve `tipo: "fisica_calibrata"`, ottenuta con una procedura di calibrazione vera. Finché manca, R17 blocca.

## VisionWatch (STOP durante il movimento)

Durante un ciclo di bevuta ferma il braccio (blocco fino a "riprendi") se:
- la camera non manda dati da più di 1,5 s;
- la calibrazione ArUco non è valida (marker coperti, camera spostata);
- **prima della prima presa**, il bicchiere scelto sparisce o si sposta di più di 3 cm.

Dopo la prima presa il bicchiere vero non conta più (in simulazione la pinza tiene quello virtuale). VisionWatch non interviene nel ritorno sicuro.

## Altre aggiunte

- Più candidati: il robot dice "Vedo più bicchieri possibili: #3, #4. Dimmi il numero." e il numero ("il numero 4") avvia il ciclo per quel bicchiere.
- Liquido scuro: rifiutato per la bocca ("dark liquid (maybe hot)").
- `main.py --ugreen` (con `--backend mujoco` oppure dry_run).
- `vision/finto_ugreen.py`: con `kill -USR1 <pid>` l'evento (togli / marker / sposta) parte subito, per i test durante il movimento.

## Risultati dei test (sandbox, scena MuJoCo senza mesh, 24/12/2026)

- `pytest tests`: **173 passed, 70 skipped** con MuJoCo, oppure **156 passed, 87 skipped** senza. Nuovi: `test_v11_1_ciclo_ugreen.py` (12). Nessun test vecchio rotto.
- Prove complete con la camera finta → `main.py --backend mujoco --ugreen --real-time`:

| Prova | Risultato |
|---|---|
| "voglio bere acqua" → "sì" | #3 (tavolo 25,5 / 7,5 cm → robot 0,175 / −0,325 m); gemello: 3 bicchieri messi, 2 tolti; 28 passi; **2 sorsi, 17,4 ml**; bicchiere rimesso a **2,6 mm** dal punto di partenza; HOME |
| bicchiere tolto durante l'avvicinamento | **STOP (vision: selected cup #3 lost)** a `descend_glass` → "riprendi" → "torna a casa" → "sì" → HOME |
| marker coperti durante il movimento | **STOP (vision: ArUco calibration not valid)** a `approach_glass` → ritorno sicuro → HOME |
| bicchiere spostato di 3,1 cm durante l'avvicinamento | **STOP (vision: moved 3.1 cm)** a `descend_glass` → ritorno sicuro → HOME |
| bicchiere spostato DOPO la presa | nessuno STOP, ciclo completo (2 sorsi), HOME |
| acqua a 0,5 cm dal bicchiere vuoto | piano **rifiutato** dal controllo collisioni: "gripper <-> bicchiere_vuoto (-2.4 mm)" |
| camera ferma (dati vecchi) durante la bevuta | **STOP (vision: camera data stale)** a `detach_lip` (successo per caso in una prova lunga: la camera finta si era spenta) |

**Bug trovato e corretto:** nel test "spostato", dopo il rilascio del bicchiere VisionWatch ricontrollava il bicchiere vero e fermava il braccio alla fine (`clear_glass`). Adesso il controllo del bicchiere vale solo fino alla prima presa.

STOP a voce o da tastiera durante il movimento: non è cambiato (V9) e i suoi test passano. Da riprovare sul PC con `--voice`.

## Limitazioni

- La trasformazione è **simulata**: le posizioni nel robot sono giuste solo nel mondo MuJoCo.
- Scena di prova nella sandbox: quella **senza mesh** (scatole). Sul PC c'è la scena vera (`~/so101_bere_v7`), da riprovare lì.
- Il livello dell'acqua nella simulazione è quello del config, non il 58% misurato dalla camera.
- Z, altezza del bicchiere e punto di presa: non misurati (bicchiere della simulazione, 9 cm).
- La camera su CPU va a circa 1,5 fotogrammi/s. VisionWatch reagisce in circa 1,5 s ai dati vecchi e al bicchiere tolto. Con la GPU sarebbe più rapido.
- Fasi successive: distanze e velocità adattiva; GPU; ruolo di Cyberwave.
