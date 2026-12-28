# CareBot V11.2 — versione integrata (25 dicembre 2026)

Base: CareBot v11.1, salvata come **stabile di riferimento** (`carebot_v11_1_STABILE.zip`, backup `BACKUP_25_DEC_2026/carebot_v11_1_STABILE`, da non modificare). Camera: `posizione_bicchiere_v3_1`, da v3 (anche questa nel backup).

## Origine dei dati: reale / stimato / simulato

| Dato | Origine | Come è scritto nei messaggi |
|---|---|---|
| Posizione X,Y del bicchiere sul tavolo | **REALE**: camera UGREEN + ArUco | `source: ugreen_spill_aruco` |
| Tipo di liquido (trasparente / scuro) | **STIMATO**: colore SPILL + LAB, non prova la bevanda | "forse acqua" |
| Livello di riempimento | **STIMATO**: SPILL, frazione dell'altezza | `level_source: stimato_spill` |
| Z del bicchiere | **NON misurata**: piano dei marker + metà dell'altezza configurata | `z_misurata: false` |
| Trasformazione tavolo → robot | **SIMULATA**: decisa da noi | `tipo: simulata` (R17: vietata con un robot fisico) |
| Distanze, velocità misurate, esecuzione | **SIMULATE**: gemello MuJoCo | `source: simulato` |
| Età dell'informazione della camera | **REALE**, misurata (`t_cattura`, `ms_elaborazione`) | `eta_dato_s` |

## Le 10 richieste

### 1. Livello SPILL → acqua simulata ✅
- `sync_scene` imposta il livello **prima** di ogni ciclo, solo in HOME e a pinza vuota (rifiuta se tiene il bicchiere). Durante la presa non si cambia niente.
- **Scoperta:** il Motion Planner usava sorsi a 25°/32° fissi. Con il **58%** misurato sul bicchiere vero, l'acqua arriva al bordo solo a **54°**, mentre il limite R12 è **40°**.
- Adesso i sorsi si calcolano **dal livello** (inclinazione necessaria + 3°, secondo sorso + 5°), **mai oltre 40°**. Se non basta, il piano viene **rifiutato prima di muovere**: "water level too low (52 mm, estimated): it reaches the lips only at 54 deg, safety max is 40 deg". Il limite R12 non è stato toccato.
- Con il modello del bicchiere simulato (raggio interno 2,76 cm, alto 9 cm) servono circa il **74%** o più. Il bicchiere vero ha un'altra forma: il numero vero va verificato.

### 2. Zona raggiungibile nella finestra UGREEN ✅
- `tools/mappa_zona.py --dinamica`: per ogni cella di 2 cm controlla:
  - IK di tutto il ciclo;
  - limiti dei giunti con margine;
  - Safety `check_plan`, con le velocità di picco;
  - collisioni con la scena;
  - **la fisica vera** di avvicinamento, discesa, presa e sollevamento, compresa la presa bloccata.
- Il risultato va in `zona_raggiungibile.json`. `posizione_bicchiere_v3_1` lo disegna: verde = raggiungibile, rosso = no; tasto **z** per mostrarlo o nasconderlo. Ogni bicchiere ha `in_zona` e la scritta `[robot OK]` / `[FUORI portata]`.
- La mappa vale per la trasformazione SIMULATA e senza gli altri bicchieri (che si controllano al momento del piano).
- Risultati (tavolo 35 × 24, scena senza mesh): solo piano **100/234** celle; con la fisica **80/234**; con il controllo della presa bloccata **53/234** (mappa finale). La posizione del ciclo reale del 25/12 (X 17,6, Y 6,0) è dentro.

### 3. Marker ArUco nel gemello MuJoCo ✅
- 4 marker con la **texture ArUco vera** (DICT_4X4_50, ID 0–3) e il bordo giallo del tavolo: corpi mocap con `contype = conaffinity = 0`, senza massa (0 contatti verificati).
- **Verifica:** OpenCV legge **tutti e 4 gli ID** dall'immagine renderizzata di MuJoCo, non specchiati, con rapporto ID0-ID1/ID0-ID2 = **1,461** (atteso 35/24 = 1,458).

### 4. Distanze dinamiche ✅
- `MuJoCoBackend.distances()` calcola gripper↔bicchiere, gripper↔bordo, bordo↔labbro, gripper↔labbro, bicchiere↔labbro e la minima robot↔ostacoli (`mj_geomDistance`: tavolo, persona, altri bicchieri). Circa 2 ms.
- Base e spalla del robot sono escluse dagli ostacoli: sono montate sul tavolo (2,4 cm anche in HOME).
- Registrate a ogni passo (`report[passo]["dist"]`); `plan_distances()` le calcola anche per il piano.

### 5. Adaptive Speed Control ✅ (+ due problemi di sicurezza trovati e corretti)
- `motion/adaptive_speed.py`: può **solo rallentare**; i waypoint non cambiano. Il Safety Controller firma il piano **adattato**.
- Fattori: bicchiere (12→3 cm, fino a ×0,5), bocca (20→6 cm, fino a ×0,6), ostacoli (5→1 cm, fino a ×0,5). Bicchiere e bocca contano **solo in avvicinamento**: rallentare il sollevamento faceva scivolare il bicchiere oltre i 40 mm (trovato nei cicli).
- **Verifica della traiettoria:** stesso ciclo con velocità adattiva spenta e accesa, distanza fra le pose raggiunte **< 5 mm** in ogni passo (test).
- **Problema 1, presente dalla V6:** il Safety Controller controllava la velocità **media** del passo, ma il movimento usa un profilo smoothstep con **picco 1,5 volte la media**. Misurato: 0,60 rad/s con limite 0,52. Ora il controllo è sul **picco** (`profile_peak_factor` 1,5, più severo) e il Motion Planner calcola le durate di conseguenza.
- **Problema 2, presente dalla V7:** il **primo passo** (HOME → approach_glass) aveva una durata fissa di 3 s e **non veniva controllato** da nessuno. Misurato: 0,72 rad/s. Ora la durata dipende anche dai giunti HOME → approach, e il Safety Controller controlla anche questo passo (`from_joints`).
- **Problema 3, aperto:** in alcune posizioni le dita aperte toccano il **bordo** del bicchiere e il braccio resta indietro (0,13 rad). Al rilascio "scatta" (picco misurato 2,4 rad/s, non comandato). Ora: STOP se la presa è bloccata oltre 0,08 rad (`max_grasp_block_rad`), e la mappa esclude quelle celle. Nella scena senza mesh potrebbe essere un effetto delle dita approssimate a scatole: **da verificare con la scena vera sul PC**.

### 6. STOP vocale in tutte le fasi ✅ (simulato)
`tools/prova_stop_voce_fasi.py`: VoiceStop vero (non modificato), con microfono e Whisper finti. Il ritardo di Whisper è fissato a **1,3 s**, il valore misurato sul PC il 15 dic con la simulazione attiva (non una misura nuova).

| Fase | STOP nella stessa fase | Pinza dopo lo STOP | Inclinazione | Labbro spinto | Ritorno → HOME | Bicchiere rimesso |
|---|---|---|---|---|---|---|
| approach_glass | ✅ | 0,1 mm | 0° | 0 | ✅ | (non preso) |
| grasp_glass | ✅ | 0,0 mm | 0° | 0 | ✅ | (non preso) |
| lift_high | ✅ | 0,4 mm | 0,2° | 0 | ✅ | 3,1 mm |
| pre_mouth | ✅ | 0,4 mm | 0,2° | 0 | ✅ | 3,1 mm |
| approach_lip_3 | ✅ | 0,2 mm | 10,9° | 0 | ✅ | 2,9 mm |
| touch_lip | ✅ | 0,2 mm | 15,1° | 0 | ✅ | 2,9 mm |
| sip1_hold | ✅ | 0,2 mm | 29,2° | 0 | ✅ | 2,9 mm |
| sip2_tilt | ✅ | 0,2 mm | 17,3° | 0 | ✅ | 2,9 mm |
| detach_lip | ✅ | 0,2 mm | 15,1° | 0 | ✅ | 2,9 mm |
| leave_mouth | ✅ | 0,1 mm | 0,1° | 0 | ✅ | 2,9 mm |
| return_high | ✅ | 0,2 mm | 0,1° | 0 | ✅ | 2,9 mm |
| place_glass | ✅ | 0,4 mm | 0,2° | 0 | ✅ | 2,8 mm |

Da fare sul PC: la stessa prova con la **voce vera** (`main.py --voice`).

### 7. Latenza della camera e stabilità degli ID ✅ (strumenti) — da misurare sulla camera vera
- **ID:** un bicchiere non eredita l'ID di una traccia se il suo livello, misurato con punto liquido sicuro (punteggio ≥ 0,75), differisce di più di 25 punti dalla mediana stabile della traccia.
  - Prova: lo scambio acqua → vuoto del 25/12 con la v3 dava "#1 vuoto" (ID ereditato), con la v3.1 dà un **ID nuovo**.
  - Un salto di SPILL (punteggio 0,50) **non** crea ID nuovi.
- **Latenza:** la camera manda `t_cattura` e `ms_elaborazione`; il ricevitore misura intervallo, elaborazione, trasporto ed età all'arrivo.
- `tools/misura_latenza.py` propone le soglie e calcola la conseguenza: a quale distanza può fermare il braccio lo STOP della camera. Le soglie **non sono state alzate**: `max_eta_foto_s` resta `null` (età solo registrata) finché non viene misurata sulla camera vera.
- **Stima con la camera su CPU** (1,5 fps, 0,6 s di elaborazione, valori presi dalle prove reali): reazione dello STOP della camera circa **1,7 s**. Il braccio percorre fino a 16,5 cm a 0,10 m/s, 8,3 cm a 0,05 m/s, 5 cm a 0,03 m/s. **La camera non può essere lo STOP principale**: lo sono tastiera, voce e un arresto hardware. La GPU ridurrebbe molto il ritardo.

### 8. Diagnostica GPU ✅ (script) — da eseguire sul PC
`bash tools/diagnostica_gpu.sh`, **solo lettura**. Controlla:
- driver caricato vs pacchetto;
- modulo `nvidia_uvm` e `/dev/nvidia-uvm`;
- sospensioni dal boot;
- versione di PyTorch, architetture (la RTX 5050 Blackwell ha bisogno di sm_120 / cu128) e una prova di calcolo.

Nessuna reinstallazione: dice cosa fare, decide Abdellatif.

### 9. Regressione e cicli multipli
- Test: vedi i numeri finali in fondo.
- Cicli: `tools/cicli_multipli.py`, con posizioni prese dalle celle **interne** della mappa; i risultati sono in fondo.

### 10. Cyberwave
Vedi `docs/cyberwave_integrazione.md`. La traiettoria approvata ed eseguita si esporta con `--salva-traiettoria`. Il ponte verso la v18 cloud si scrive sul file vero della v18. Nessun credito consumato.

## Risultati finali (sandbox, scena MuJoCo senza mesh, 25/12/2026)

**Test:** **183 passed, 70 skipped** con MuJoCo; **164 passed, 89 skipped** senza. Nessun test vecchio rotto. Due test della v11.1 sono stati adattati perché il loro bicchiere al 58% adesso viene **giustamente** rifiutato; il rifiuto ha il suo test.

**Cicli completi** (`tools/cicli_multipli.py`, celle interne della mappa finale, livello 85%, velocità adattiva attiva):

| Bicchiere (tavolo, cm) | Esito | Sorsi / ml | Rimesso | v max lontano / vicino persona | Picchi oltre i limiti | Presa bloccata | Durata del piano |
|---|---|---|---|---|---|---|---|
| (2, 4) | ✅ | 2 / 12,3 | 3,1 mm | 0,114 / 0,017 m/s | nessuno | 0,001 rad | 124 → 141 s |
| (4, 4) | ✅ | 2 / 12,3 | 3,0 mm | 0,113 / 0,017 | nessuno | 0,001 | 124 → 141 s |
| (6, 6) | ✅ | 2 / 12,3 | 3,0 mm | 0,107 / 0,017 | nessuno | 0,001 | 123 → 140 s |
| (12, 4) | ✅ | 2 / 12,3 | 3,1 mm | 0,111 / 0,017 | nessuno | 0,001 | 122 → 139 s |
| (20, 6) | ✅ | 2 / 12,3 | 3,1 mm | 0,108 / 0,017 | nessuno | 0,001 | 120 → 137 s |
| (32, 12) | ✅ | 2 / 12,3 | 3,1 mm | 0,108 / 0,017 | nessuno | 0,001 | 117 → 133 s |
| fuori zona (30, 20) | rifiutato ✅ | — | — | — | — | — | wrist_flex al limite |
| livello 58% (reale) | rifiutato ✅ | — | — | — | — | — | servono 54° > 40° |

Limiti del Safety Controller: 0,15 m/s lontano e 0,05 m/s vicino alla persona; giunti 0,52 e 0,14 rad/s, sul **picco**.

**Storia della notte (onesta):**
1. Prima serie di cicli: 1/6. Bicchieri messi da me sulla traiettoria, bicchiere fuori dal tavolo simulato, 2 errori veri.
2. Seconda serie: 4/6, poi 5/6. Trovati e corretti: rallentamento in allontanamento, picco del profilo, primo passo non controllato, presa bloccata.
3. Serie finale: **6/6**.

**Prezzo:** il ciclo dura circa 140 s invece di circa 90, perché anche il picco rispetta i limiti.

**Esportazione per Cyberwave:** ciclo completo da `main.py --backend mujoco --ugreen --salva-traiettoria` → 28 waypoint, 6.842 campioni di giunti, con l'origine dei dati.

## Da fare sul PC (servono Abdellatif, la camera o il PC)
1. `bash tools/diagnostica_gpu.sh`: solo lettura; poi decidere se riavviare.
2. `posizione_bicchiere_v3_1` + `tools/misura_latenza.py --secondi 60`, per decidere `max_eta_foto_s` dalle misure.
3. `tools/mappa_zona.py --larghezza 35 --profondita 24 --dinamica` con la **scena vera** (mesh): la mappa della sandbox è calcolata con la scena a scatole.
4. `tools/cicli_multipli.py` con la scena vera: la presa bloccata si vede anche lì?
5. STOP con la **voce vera** durante l'avvicinamento alla bocca, il sorso e il ritorno (`main.py --backend mujoco --ugreen --voice --real-time --viewer`).
6. Le misure **vere** dei marker (35 × 24 vanno verificate).
7. Mandare `~/ciclo_ricarica_cloud_v18/ciclo_ricarica_cloud.py` per il ponte Cyberwave.

**Il sistema NON è validato per l'uso vicino a una persona.** Tutto è provato in simulazione; i controlli sono software.
