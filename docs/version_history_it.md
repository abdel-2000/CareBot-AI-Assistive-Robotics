# V10.0.1 — il robot FINTO non chiede la calibrazione

Prova sul PC: `main.py --backend fake_robot` → "joint map not calibrated", il robot finto non si muoveva.
La calibrazione serve solo al robot VERO: il finto legge e scrive con la stessa mappa. Il robot vero resta bloccato finché `lerobot.calibrated` è false (c'è un test).

# V10 — backend LeRobot (SO-101 vero) + SO-101 finto

**Nuovi file:**

- `backends/so101_driver.py`:
  - `SO101Driver` → LeRobot. Funziona con `SO101Follower` (versioni vecchie) e `SOFollower` (nuove); `use_degrees=True`, `max_relative_target` 5°, la coppia NON viene tolta alla disconnessione, nessuna calibrazione automatica.
  - `FakeSO101` → robot finto con motori a velocità limitata; si possono simulare guasti (motore bloccato, lettura fallita).
- `backends/joint_map.py`: radianti del modello ↔ gradi LeRobot (segno + offset per giunto, pinza in %). **Da calibrare** quando arriva il robot.
- `backends/lerobot_backend.py`:
  - **SOLA LETTURA per default.** Per muovere serve `--muovi-robot-vero`, scrivere "MUOVI" e `lerobot.calibrated = true`.
  - Comandi a 30 Hz con partenza e arrivo dolci. Se un motore resta indietro di più di 8,6° per più di 0,3 s → STOP ("bloccato o urto?").
  - Lettura o scrittura fallita → STOP. Lo STOP tiene la posizione con la coppia attiva.
  - **Gemello MuJoCo**: prevede gli urti (R8) con i giunti MISURATI, bicchiere in mano compreso.
  - Alla fine, se il braccio non è a casa, la coppia resta attiva e compare un avviso.
- `backends/leggi_so101.py`: il primo giorno legge i giunti senza muovere niente e propone gli offset della mappa.

**Sicurezza nuova:**

- **R16 a stadi** (`--stadio`):
  - `senza_persona` → solo bocca simulata (`--sim`);
  - `manichino`;
  - `persona` → solo dopo 5 cicli riusciti sul manichino, registrati in `logs/cicli_robot_vero.jsonl`. I cicli del robot finto non contano.
- Robot vero non leggibile prima di partire → rifiutato senza muovere.
- Robot vero a metà velocità (`lerobot.time_scale` = 2); watchdog del compito portato a 360 s (in sola simulazione la bevuta dura circa 83 s, sul robot vero circa 170 s).

## Provalo adesso, senza robot

```bash
~/carebot_venv/bin/python main.py --backend fake_robot
~/carebot_venv/bin/python -m backends.leggi_so101 --fake
```

## Quando arriva il robot

1. Installa LeRobot in `~/lerobot_venv` (separato), poi `lerobot-find-port` e `lerobot-calibrate`.
2. `python -m backends.leggi_so101 --port /dev/ttyACM0`: sola lettura; metti il braccio a mano in HOME, copia gli offset nel config, controlla i segni.
3. `main.py --backend lerobot --port ...`: sola lettura.
4. `main.py --backend lerobot --muovi-robot-vero --stadio senza_persona --sim`, poi manichino, poi persona.

# V9.1 — RITORNO SICURO dopo lo stop

**Prima:** dopo uno stop a metà il braccio restava fermo, magari vicino al viso con il bicchiere inclinato, e R15 bloccava ogni compito. L'unica soluzione era riavviare.

**Adesso:** di' (o scrivi) **"riprendi"**, poi **"torna a casa"** (anche "go home", "rentre à la maison", "ارجع"), poi **"sì"**.

Il piano parte da dove il braccio è DAVVERO (`backend.state()`).

**Con il bicchiere in mano:**

1. `recover_upright`: raddrizza il bicchiere piano (8 °/s), 1 cm più lontano dal viso;
2. `recover_back`: arretra verso la base del robot (fino a 9 cm, lento), solo se è vicino alla persona;
3. `recover_up`: sale all'altezza di trasporto (0,23 m);
4. rimette il bicchiere dove l'aveva preso e torna a casa.

**Senza bicchiere:** apre la pinza, sale di 5 cm, torna a casa.

**Sicurezza:**

- Il ritorno passa dagli stessi controlli di un compito normale: piano (R2–R6, R12), urti previsti anche con il bicchiere in mano dal primo passo, conferma "sì" (R9), token (R10), stop durante il movimento.
- Prima serve "riprendi": con il blocco attivo il ritorno viene rifiutato.
- R7: nei passi che si ALLONTANANO dalla persona il tracking perso non blocca il braccio, perché restare fermi vicino al viso è peggio. Avvicinarsi senza tracking resta vietato.
- Dopo il ritorno R15 è soddisfatta e "voglio bere" funziona di nuovo.

**Correzione:** i sorsi si contano per ogni bevuta. Alla seconda bevuta, con il livello già a 72,8 mm, il robot dice onestamente che l'acqua non arriva più.

**Provato (MuJoCo):** stop durante il sorso a 32°, vicino al labbro (approach_lip_3), in trasporto (lift_high), prima della presa. In tutti i casi: a casa, bicchiere rimesso a 0,1 mm, nessun oggetto spostato, viso non toccato.

# V9.0.5 — "basta" scritto con un altro alfabeto

Prova sul PC (V9.0.4, soglie −1,0 / 0,45): 4 stop sentiti, nessun falso stop mentre si parla normalmente, 0,74 s per ascolto. Ma diversi "basta" persi perché Whisper li ha scritti `Баста!` [ru] e `バスター` [ja].

**Cosa cambia:**

- Se Whisper sceglie una lingua che non è tra it, en, fr, ar → lo stesso audio viene **riascoltato in italiano**.
- Parole di stop aggiunte: "баста", "стоп", "バスタ", "ストップ".
- `stop_stt_model` = `models/whisper-base`, la cartella scaricata a mano dentro il progetto.
- Soglie: `stop_sure_logprob` −1,0 e `stop_sure_noise` 0,45, misurate sulla voce di Abdellatif.

# V9.0.4 — stop a voce: microfono misurato, modello più veloce

Misure sul PC (prova_stop_voce):

- Microfono basso: silenzio 40–70, voce 100–300. La soglia di 400 era troppo alta, quindi Whisper non veniva mai chiamato.
- Dopo aver alzato il volume d'ingresso: voce 6.000–18.000, quasi saturata. Il testo usciva distorto (russo, ebraico…).
- Whisper "small": circa 3 s per ascolto. Troppo lento per uno stop.
- Nessun falso stop: l'arabo viene scritto in arabo.

**Cosa cambia:**

- `stop_min_rms` = 150.
- `stop_stt_model` = "base": un modello più veloce solo per lo stop. I comandi restano su "small".
- Stampa il tempo di ogni ascolto e avvisa se il microfono è SATURATO.

# V9.0.3 — niente falsi stop a voce

Prova sul PC con V9.0.2: Abdellatif ha parlato in ARABO di un'altra cosa, Whisper ha scritto "Basta." e il braccio si è fermato. Era un falso stop, causato da due scelte sbagliate di V9.0.2:

- italiano forzato;
- le parole "Basta. Stop. Fermo." suggerite a Whisper.

**Cosa cambia:**

- Nessun suggerimento di parole e lingua scelta da Whisper. L'arabo viene scritto in arabo.
- Parola di stop **sicura** (qualità ≥ −0,6 e rumore ≤ 0,4) → STOP subito.
- Parola di stop **incerta** → STOP solo se si sente **di nuovo** entro 2,5 s.
- In stampa: testo, lingua, qualità, rumore. Servono a regolare le soglie (`voice.stop_*` nel config).

# V9.0.2 — stop a voce più robusto + programma di prova

Prova sul PC: "basta" detto più volte, ma il braccio non si è fermato. Possibili cause (V9.0.1):

1. il filtro VAD di Whisper butta via le parole corte in pezzi da 1,5 s;
2. i pezzi registrati sono separati: "basta" può essere tagliato a metà;
3. gli errori del microfono non venivano stampati.

**Cosa cambia:**

- **Microfono sempre acceso:** un solo `arecord` continuo, nessun buco.
- **Finestra che scorre:** ogni 0,3 s Whisper guarda gli ultimi 1,5 s.
- **Whisper veloce:** niente VAD, beam 1, italiano fisso, e le parole "Basta. Stop. Fermo." suggerite a Whisper.
- **Controllo del volume** (`voice.stop_min_rms`, default 400): sul silenzio Whisper non viene chiamato.
- **Stampe durante il movimento:** `[stop-voce] volume ... -> 'testo'`. Se il microfono non funziona: `MICROFONO NON FUNZIONA`.

## Prima prova: senza robot

```bash
~/carebot_venv/bin/python -m safety.prova_stop_voce --secondi 20
```

Di' "basta" 3–4 volte, poi stai zitto. Alla fine il programma stampa il volume minimo, medio e massimo e i testi capiti.

# V9.0.1 — correzione della tastiera dopo lo stop

Prova sul PC: è stato scritto "basta" sulla tastiera. La "b" ha fermato il braccio, ma "asta" è comparso nel prompt dopo e poteva diventare un comando non voluto.

- Mentre il braccio si muove, i tasti **non vengono stampati** (niente eco).
- Dopo lo stop, i tasti del **secondo successivo** vengono ignorati (`grace_s`).
- Le lettere rimaste nel terminale vengono **cancellate** prima del prompt.

# V9 — STOP DURANTE IL MOVIMENTO

**Il problema di V8:** "basta" e il tasto 's' funzionavano solo TRA un comando e l'altro. Mentre il braccio si muoveva, il programma era occupato e non ascoltava.

**Cosa cambia:** `safety/stop_monitor.py` lavora in parallelo, solo mentre il braccio si muove.

- **Tastiera:** QUALSIASI tasto = STOP subito, senza INVIO (serve un terminale vero).
- **Voce** (`--voice` o `--stop-voice`): il microfono registra pezzi da 1,5 s senza buchi, Whisper li ascolta, e "basta" / "stop" / "fermo" / "arrête" / "توقف"… = STOP. Valgono le stesse parole di R1, anche "Pasta".
- **Lo stop:**
  - ferma il braccio dov'è: tiene la posizione, non torna indietro da solo;
  - blocca il Safety Controller fino a "riprendi";
  - risponde: "Mi sono fermato subito: il braccio è fermo dov'è. Allontanati con calma."
- **Nuova regola R15:** un nuovo compito parte solo se il braccio è a casa e a mani vuote. Dopo uno stop a metà il braccio può essere vicino al viso con il bicchiere in mano.

## Misure (MuJoCo, sandbox)

| Prova | Risultato |
|---|---|
| Stop mentre va verso il labbro (test) | la pinza si sposta ancora di 0,2 mm, bicchiere tenuto (0,1 mm), viso non toccato |
| Tasto "x" nel terminale, `--real-time` | stop al passo pre_mouth, spostamento 0,3 mm; poi "voglio bere" rifiutato da R15 |

## Come provarlo

```bash
~/carebot_venv/bin/python main.py --ik --backend mujoco --real-time --viewer
# "voglio bere" -> "sì" -> mentre si muove premi un tasto qualsiasi
~/carebot_venv/bin/python main.py --ik --backend mujoco --real-time --viewer --stop-voice
# come sopra, ma di' "basta"
```

## Problemi ancora aperti

- **Ritorno sicuro dopo lo stop:** non c'è ancora. Dopo uno stop a metà serve riavviare il programma (in simulazione). Sul robot vero bisogna riportarlo a mano a casa. Prossimo passo: V9.1.
- **La voce è più lenta della tastiera:** fino a circa 3 s (1,5 s di registrazione + Whisper). Vicino alla persona (0,05 m/s) il braccio può fare ancora circa 15 cm. La voce è un aiuto: lo stop principale deve essere il tasto, e sul robot vero un pulsante fisico o l'interruttore dell'alimentazione.
- Il sistema NON è validato per l'uso vicino a una persona.

# V8.2 — acqua piena fino al fondo

Correzione grafica di V8.1, la fisica dei sorsi è identica. Nel video laterale di V8.1, con il bicchiere inclinato, in basso si vedeva una fascia di vetro vuota: i dischi d'acqua erano tutti centrati sull'asse.

Ora ogni disco sta nel mezzo della zona d'acqua alla sua altezza, fra il fondo inclinato e la parete. Poi viene ristretto finché tutto il suo bordo sta dentro il vetro. Un test lo controlla con 36 punti per disco.

# V8.1 — acqua onesta

**Cosa cambia rispetto a V8:**

- L'acqua rigida del bicchiere viene **nascosta**. Al suo posto ci sono 40 dischi orizzontali, solo grafica, aggiunti in memoria: `~/so101_bere_v7/scena` NON viene modificata.
- La superficie dell'acqua resta **orizzontale** quando il bicchiere si inclina.
- L'acqua **scende durante il sorso** solo se arriva davvero al bordo dal lato del labbro (`motion/water.py`):
  - altezza dal lato del labbro = livello + raggio × tan(inclinazione);
  - se supera il bordo, si beve quello che sta sopra il bordo, al massimo 15 ml per sorso;
  - altrimenti 0 ml.
- MuJoCo usa l'inclinazione **misurata** del bicchiere; il dry-run usa quella del piano.
- **Frase onesta:** "Hai bevuto N sorsi" solo per i sorsi in cui l'acqua è arrivata. Se non arriva mai: "L'acqua non è arrivata alla bocca: nel bicchiere ce n'è troppo poca."

## Livello dell'acqua (`config/carebot_v8_1.json` → `robot.drink.water.fill_level_m`)

| Livello | Risultato con sorsi a 25° e 32° |
|---|---|
| 59 mm (quello della scena) | 0 ml: servirebbero 48°, oltre il limite R12 (40°) e il polso (~37°) |
| 80 mm (default V8.1) | 2 sorsi, circa 17 ml (6,8 + 10,4) |

Se togli `fill_level_m` dal config, si usa il livello della scena e il robot dice onestamente che l'acqua non è arrivata.

## Aperti

- Sul robot vero il livello non è noto: andrà misurato dalla camera (YOLOE / segmentazione).
- Il modello vale finché la superficie non scopre il fondo: è sempre vero con questi livelli e angoli (c'è un test).
- I dischi sono centrati sull'asse: dal lato lungo dell'ellisse resta un piccolo spazio vuoto (fino al 18% del raggio a 32°). È solo grafica.

# V8 — la persona BEVE

**Cosa cambia rispetto a V7.2:** prima il robot portava il bicchiere davanti alla bocca e lo riportava indietro.
Adesso fa la bevuta, con la stessa logica di `~/so101_bere_v7/src/ciclo_bere.py`:

1. A 8 cm dalla bocca, bicchiere dritto. La faccia simulata apre la bocca.
2. Si avvicina fino a 3 cm e intanto si inclina da 0 a 15 gradi.
3. Il bordo arriva sul labbro inferiore (GAP 6 mm, come in `ciclo_bere.py`). Faccia "mezza".
4. Sorsi a 25 e 32 gradi (in `config/carebot_v8.json` → `robot.drink.sips_deg`). Il bicchiere ruota attorno al bordo, quindi il bordo resta sul labbro. Attesa di 1,6 s per sorso.
5. Torna a 15 gradi, si stacca di 3 cm e si raddrizza. La faccia chiude la bocca.
6. Riporta il bicchiere sul tavolo e torna a home. Risposta: "Hai bevuto 2 sorsi."

In tutto sono 28 passi. Ogni passo passa sempre dal Safety Controller.

## Regole di sicurezza nuove

| Regola | Cosa fa |
|---|---|
| R12 Inclinazione | mai oltre 40 gradi; inclinato (> 5 gradi) solo vicino alla persona |
| R13 Bocca aperta | i passi verso il labbro partono solo se la bocca risulta aperta (`bocca_aperta` da mouth_tracking_v1); se si chiude → STOP |
| R14 Contatto | sul labbro al massimo 0,015 m/s (piano: 0,01); in MuJoCo il labbro non deve essere spinto oltre 8 mm e nessun'altra parte del viso deve essere toccata → altrimenti STOP |

## Altre modifiche

- IK con asse inclinato: `kinematics.solve_axis()`.
- Dopo la presa si usa il centro del bicchiere misurato nella pinza: `motion.grasp_center_in_gripper_m` = (20,1; 0,1; −83,6) mm. G_LOC era (27; 0; −78) mm.

## Prova

```bash
cd ~/SO101_CareBot
~/carebot_venv/bin/python -m unittest discover -s tests -v
~/carebot_venv/bin/python main.py --ik --backend mujoco --video     # video in logs/
```

## Problemi ancora aperti (onesti)

- Nella scena locale non c'è l'acqua che scende: si vede la posa della bevuta, non il liquido.
- Le collisioni con il viso le ho provate qui solo con box al posto delle mesh della testa. Vanno ricontrollate sul tuo PC con la scena vera.
- La fisica è testata solo con MuJoCo 3.17.0. Con la 4.x la presa scivola (anche in V7.2).
- La sicurezza NON è validata per l'uso vicino a una persona reale. Primi test fisici solo con manichino o contenitore.

# SO-101 CareBot — Multi-Agent Physical AI

L'intelligenza del robot viene sviluppata prima che arrivi il robot fisico.
Gli agenti non sanno quale robot stanno comandando: il controllo fisico passa
da un **backend** che si può cambiare (dry-run → MuJoCo → Cyberwave → LeRobot).

## V7.2 — niente più urti nascosti

- **Il video V7 mostrava la bottiglia caduta**: il bicchiere TRASPORTATO l'aveva urtata girando verso la
  persona, e né il controllo collisioni né il resoconto se ne erano accorti (riprodotto: bottiglia
  spostata di 38 mm e inclinata di 90°, ma lo stato era "done").
- Correzioni:
  1. lo **sweep** prevede anche il bicchiere tenuto dalla pinza (solo nella copia di previsione);
  2. il **percorso** sale a 23 cm (`transport_height_m`) prima di girare verso la persona e prima di
     tornare (passi `lift_high` e `return_high`: in tutto 16 passi);
  3. un **monitor della scena** durante la fisica: se un altro oggetto (bottiglia, bicchieri) si sposta
     più di 1 cm → stop immediato con il nome dell'oggetto.
- La frase finale dice quello che è successo davvero ("ti ho portato il bicchiere e l'ho rimesso al suo
  posto"). La bevuta vera arriverà nella V8.

## V7 — IK del SO-101 + backend MuJoCo LOCALE

- **IK dell'utente** (`motion/so101_ik.py`, copia invariata di `so101_bere_v7/src/so101_ik.py`) tramite
  `motion/kinematics.py`:
  - punti dal sistema della base al mondo della scena;
  - IK limitata ai limiti del Safety Controller;
  - **bicchiere dritto** dalla presa al rilascio.
- **Piano di 14 passi**: sopra il bicchiere → discesa → presa → sollevamento → pre-bocca (12 cm) →
  vicino alla bocca (8 cm) → servire (5 cm, 3 cm sotto le labbra) → ritorno → appoggio → rilascio → HOME.
  Ogni passo ha i giunti, la durata e l'errore della IK.
- **Backend MuJoCo** (`--backend mujoco`): fisica vera con gli attuatori del modello. **Niente weld, niente
  teletrasporto**: il bicchiere si muove solo se la pinza lo tiene. Controlla la presa dopo ogni passo.
- **Safety con MuJoCo**:
  - collisioni del braccio con la scena prima di muovere (R8);
  - velocità REALE della pinza lungo il percorso (R4);
  - limiti dei giunti (R2): la vecchia HOME (gomito 1.55) era fuori dal margine → HOME di CareBot con gomito 1.50.
- **MuJoCo fissato a 3.17.0**: con la 4.1 la presa scivola (fisica dei contatti diversa).

```bash
printf "voglio bere\nsì\nexit\n" | ~/carebot_venv/bin/python main.py --backend mujoco --verbose --video logs/carebot_v7.mp4
~/carebot_venv/bin/python main.py --backend mujoco --viewer --real-time        # finestra 3D, scrivi tu
~/carebot_venv/bin/python main.py --llm --sim --voice --speak --lang it --backend mujoco --viewer --real-time
```

## V6.1 — Safety Controller completo (`safety/safety_controller.py`)

Il Safety Controller non è un agente e non è uno strumento dell'LLM: l'LLM non lo può chiamare, spegnere,
sbloccare, né può confermare o eseguire un movimento. **Tutti i comandi di movimento passano da qui**
prima di raggiungere il backend: l'Orchestrator chiede l'approvazione del piano, e l'Execution Agent
ricontrolla PRIMA DI OGNI PASSO.

| # | Regola | Comportamento | Test |
|---|---|---|---|
| R1 | Emergency stop | parole di stop in 4 lingue, anche simili ("pasta" → "basta"), tasto `s`; blocca il robot fino a "riprendi" (`r`) | `R1EmergencyStop`, `TestLatch` |
| R2 | Limiti dei giunti | limiti veri del SO-101 meno 0.05 rad (quando il piano ha i giunti) | `R2JointLimits` |
| R3 | Spazio di lavoro | ≤ 0.45 m dalla base, z tra 0 e 0.45 m | `R3Workspace` |
| R4 | Velocità | ≤ 0.15 m/s, ≤ 0.05 m/s vicino alla persona; giunti ≤ 30°/s, ≤ 8°/s vicino alla persona; ogni passo deve avere una durata | `R4Velocity` |
| R5 | Watchdog e timeout | ogni passo ≤ 2×durata + 2 s; tutto il compito ≤ 120 s; altrimenti stop e blocco | `R5WatchdogTimeout` |
| R6 | Coordinate e calibrazione | 3 numeri finiti; bocca non calibrata → solo dry-run | `R6Coordinates` |
| R7 | Perdita del tracking | vicino alla persona ogni passo richiede la misura della bocca fresca e valida; altrimenti stop e blocco | `R7TrackingLoss` |
| R8 | Collisioni | controllate dal backend se le supporta; un robot vero senza controllo viene rifiutato; il dry-run viene accettato solo perché non muove niente | `R8Collisions` |
| R9 | Conferma dell'utente | il piano approvato parte solo dopo un "sì" entro 20 s; "no" annulla; lo stop cancella il piano | `R9Confirmation`, `test_v61_brain_confirm` |
| R10 | Comandi non autorizzati | l'Execution Agent esegue solo messaggi dell'Orchestrator con un piano approvato e identico (SHA-1); l'LLM non ha strumenti per eseguire, confermare o sbloccare | `R10Unauthorized` |
| R11 | Logging | ogni decisione in `logs/safety_*.jsonl` | `R11Logging` |

Dopo un compito finito c'è anche un cooldown di 30 s: un secondo compito parte solo con una richiesta esplicita.

⚠️ **Questi sono controlli SOFTWARE**, verificati con test automatici e con il backend dry-run.
**Non rendono il sistema sicuro vicino a una persona.** Prima di qualunque uso reale servono:
- un arresto d'emergenza **hardware**;
- limiti di coppia e corrente nei servo;
- la calibrazione ArUco;
- prove su un **manichino**.

## V5 — Cervello LLM: Google ADK + Ollama (`--llm`)

- Un **agente ADK** (`brain/llm_brain.py`) con un modello **locale** (Ollama, `qwen3:4b`) capisce
  il linguaggio libero ("ho la bocca secca", "hai trovato il bicchiere?") e sceglie lo strumento.
- Strumenti: `start_drinking_task`, `stop_robot`, `look_at_table`, `check_person`, `get_robot_state`.
  Ognuno manda un messaggio sul bus agli agenti di prima.
- **Sicurezza**: l'LLM non muove mai il robot da solo. `start_drinking_task` passa dall'Orchestrator con
  tutte le regole (acqua trovata, bocca stabile, distanza, calibrazione). Il prompt vieta di inventare risultati.
- Se Ollama non risponde → CareBot usa le regole fisse (V1–V4).
- Test con un LLM finto (nessuna rete) e verifica di LiteLLM con un finto server Ollama.

```bash
ollama pull qwen3:4b
~/carebot_venv/bin/pip install -r requirements.txt
~/carebot_venv/bin/python main.py --llm --say "ho la bocca secca"
~/carebot_venv/bin/python main.py --llm --sim --say "hai trovato il bicchiere?"
~/carebot_venv/bin/python main.py --llm --sim --webcam --voice
```

## V4 — Human Tracking con la webcam (`--webcam`)

- La bocca è **la tua**: `mouth_tracking_v1` (MediaPipe, nel suo `~/mouth_venv`) la misura con la webcam
  del MSI e la manda via **UDP**. CareBot la riceve con `vision/mouth_udp.py`, **senza modificare** mouth_tracking_v1.
- Regole di sicurezza, tutte obbligatorie (`config/carebot_v4.json` → `human_tracking`):
  - misura arrivata da meno di 1 s;
  - almeno 15 misure **VALIDE** di fila (~0.5 s);
  - affidabilità ≥ 0.70.
  Se non sono soddisfatte entro 5 s, il compito si ferma.
- **Calibrazione**:
  - senza ArUco la posizione nel sistema della base è **PROVVISORIA** (webcam immaginata 20 cm dietro la base
    e 25 cm sopra) → `calibrated=False`;
  - l'Orchestrator **non permette mai** a una posizione non calibrata di muovere un robot vero (solo dry-run);
  - con la calibrazione ArUco di mouth_tracking_v1 (tasto **A**) arriva `bocca_robot_m` → `calibrated=True`.

```bash
# terminale 1: il tracker della bocca
~/mouth_venv/bin/python ~/mouth_tracking_v1/mouth_tracking.py --udp 127.0.0.1:5005
# terminale 2: CareBot
~/carebot_venv/bin/python main.py --webcam --say "voglio bere"
~/carebot_venv/bin/python main.py --sim --webcam --voice      # bicchiere YOLOE + la tua bocca + voce
```

## V3 — Perception con YOLOE nella scena MuJoCo (`--sim`)

- Il Perception Agent chiede una foto RGB-D alla camera del tavolo (`cam_tavolo`) della scena
  di `~/so101_bere_v4` e usa **YOLOE** ("cup") + colore + profondità per trovare i bicchieri.
- Riusa `so101_bere_v4/src/visione.py` **senza modificarlo**.
- Il lavoro pesante (MuJoCo, YOLOE, PyTorch) gira in un **processo separato** con il Python che già
  funziona (`~/cwml_venv`, solo in lettura): `vision/perception_worker.py`. Nessun pacchetto nuovo
  in `carebot_venv`. Nella V5 il worker diventerà un server MCP.
- Le posizioni sono nel sistema della **base del robot**. Il worker confronta anche con la posizione vera
  della scena e riporta l'**errore in mm**.
- Sicurezza: viene scelto **solo un bicchiere con acqua** (mai vino, succo o vuoto) con confidenza ≥ 0.25.
- La bocca viene dal punto `labbro` della scena (valore vero della simulazione). Nella V4 arriverà da MediaPipe.
- Una sola foto per compito: Perception e Human Tracking usano la stessa.

```bash
~/carebot_venv/bin/python main.py --sim --no-yolo --say "voglio bere"   # controllo dei calcoli (senza YOLOE)
~/carebot_venv/bin/python main.py --sim --say "voglio bere"             # YOLOE vero
~/carebot_venv/bin/python main.py --sim --voice                         # voce + YOLOE
```

La foto con i riquadri di YOLOE viene salvata in `logs/perception_last.png`.

## V2 — Voce (Whisper + Piper), 4 lingue

- **Whisper** (faster-whisper, modello `small`, CPU int8): voce → testo + lingua.
- **Piper**: risposta a voce nella lingua dell'utente (en, it, fr, ar).
- Il Conversation Agent capisce inglese, italiano, francese e arabo (anche `atshan`).
- "ma" NON è una parola chiave: in italiano vuol dire "però".
- Microfono con `arecord`, altoparlante con `aplay` (ALSA, già in Ubuntu).
- Modelli e voci NON vanno su git (`models/`, cache di Hugging Face).

### Installazione V2 (solo in ~/carebot_venv)

```bash
cd ~/SO101_CareBot
~/carebot_venv/bin/pip install -r requirements.txt
mkdir -p models/piper
for v in en_US-lessac-medium it_IT-paola-medium fr_FR-siwis-medium ar_JO-kareem-medium; do
  ~/carebot_venv/bin/python -m piper_tts.download_voices "$v" --download-dir models/piper
done
```

### Comandi V2

```bash
~/carebot_venv/bin/python main.py --say "Vorrei un po' d'acqua" --speak   # testo -> voce
~/carebot_venv/bin/python main.py --voice                                # microfono
~/carebot_venv/bin/python main.py --wav logs/last_input.wav --speak      # rianalizza l'ultima registrazione
```

## V1 — Orchestrator (regole fisse, backend dry-run)

- 7 agenti: Orchestrator, Conversation, Perception, Human Tracking, Motion,
  Robot Execution, Digital Twin.
- I messaggi passano da un bus locale (`protocols/bus.py`), che nella V6 verrà
  sostituito da A2A.
- Le posizioni di bicchiere e bocca sono **simulate** (`config/carebot_v7.json`).
- Nessun simulatore, nessun Cloud, nessun robot fisico.
- V1 usa solo la libreria standard; la V2 aggiunge faster-whisper e piper-tts.

### Sicurezza

L'Orchestrator si ferma e informa l'utente se:

- il bicchiere non viene trovato;
- la misura della bocca non è affidabile (< 0.6);
- un punto è fuori dalla portata del braccio;
- l'esecuzione fallisce. In questo caso manda anche un comando di stop al backend.

Una richiesta non capita non muove mai il robot.

## Comandi

```bash
cd ~/SO101_CareBot
~/carebot_venv/bin/python main.py --say "I would like some water."
~/carebot_venv/bin/python main.py --say "Vorrei un po' d'acqua" --verbose
~/carebot_venv/bin/python main.py                      # interattivo
~/carebot_venv/bin/python -m unittest discover -s tests -v
```

I log JSONL di tutti i messaggi vengono salvati in `logs/`.

## Roadmap

| Versione | Cosa sostituisce |
|---|---|
| V2 | Conversation: Whisper (voce in ingresso) e Piper (voce in uscita) |
| V3 | Perception: posizione simulata → YOLOE |
| V4 | Human Tracking: posizione simulata → mouth_tracking_v1 (MediaPipe) |
| V5 | Cervello LLM (Google ADK + Ollama) |
| V6 / V6.1 | Safety Controller indipendente (R1–R11) |
| V7 | IK del SO-101 + backend MuJoCo locale |
| V8–V9 | Strumenti MCP e comunicazione A2A |
| V10 | Backend LeRobot (robot vero, spento di default) |
| V11 | Backend Cyberwave (solo con autorizzazione per i crediti) |
| V12 | Dashboard A2UI, memoria, Diagnostic Agent |
