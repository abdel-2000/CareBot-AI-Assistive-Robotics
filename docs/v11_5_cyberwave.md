# CareBot V11.5 — il braccio del MuJoCo CLOUD di Cyberwave esegue il piano di CareBot

CareBot resta il cervello: voce, camera UGREEN, scelta del bicchiere, sorsi adattivi, IK e Safety Controller (NON modificato).
Il piano approvato va passo per passo:
1. al gemello MuJoCo locale (lo stesso mondo "SO-101 Bere": base a (0.244, -0.092, 0.72), ruotata di -60 gradi);
2. al SO-101 del cloud Cyberwave, con le protezioni della v18 stabile.

## Installazione (una volta)
```bash
cd ~/carebot_v11_5 && ./installa_cyberwave.sh
```
Installa la libreria `cyberwave` (la stessa versione di cwml_venv) in `~/cyberwave_libs`. Né carebot_venv né cwml_venv vengono modificati.

## Uso
- **Controllo GRATIS** (nessuna simulazione):
  `./avvia.sh --backend cyberwave --ugreen --viewer --voice --speak`
  All'avvio stampa dove mettere il bicchiere d'acqua VERO: X 7,8 cm, Y 9,9 cm (±2 cm). Lì c'è il bicchiere del cloud.
- **A PAGAMENTO** (solo con l'autorizzazione di Abdellatif):
  `./avvia.sh --backend cyberwave --ugreen --viewer --voice --speak --accetto-costo`
  Dopo il "sì" parte il MuJoCo del cloud (1–2 minuti di avvio). Si ferma da solo in HOME, o al primo problema.

## Controlli prima di muovere il cloud
Se uno fallisce: niente movimento e MuJoCo del cloud fermato.
- SO-101 del cloud in HOME (altrimenti `~/home_so101_v1/home_so101.py --esegui`).
- Bicchiere del cloud entro 20 mm da quello del piano, cioè da quello visto dalla camera.
- Succo, vino e bottiglia del cloud copiati nel gemello locale, poi controllo degli urti del piano con quegli oggetti.
- Acqua del cloud impostata al livello stimato dalla camera.
- Prova di risposta v18: 3 risposte buone di fila.

## Controlli durante il movimento (STOP)
- Limiti dei giunti del cloud: una posa fuori limite non viene mandata.
- Guardiano della coda v18: se il cloud è in coda, MuJoCo del cloud fermato SUBITO.
- Prima di chiudere la pinza: bicchiere fra le dita come nel gemello (entro 8 mm).
- Dopo il sollevamento: il bicchiere del cloud è salito.
- Con il bicchiere in mano: non scivolato (entro 30 mm rispetto al gemello).
- Davanti alla bocca, a 8 cm: bicchiere del cloud entro 12 mm dal previsto, altrimenti NON si avvicina.
- STOP da voce, tastiera o camera: il cloud tiene la posizione. "torna a casa" usa la stessa simulazione.

## Prove GRATIS (sandbox, cloud finto: `tools/prova_cloud_finto.py`)
| Caso | Risultato |
|---|---|
| veloce (0,2 s) | ciclo completo: 2 sorsi, bicchiere rimesso a 3,1 mm, cloud fermato in HOME |
| bicchiere del cloud spostato di 35 mm | rifiuto prima di muovere, cloud fermato |
| cloud in coda 30 s | prova di risposta non superata: stop prima di toccare il bicchiere |

Dati: il bicchiere e la bocca del cloud sono SIMULATI. Posizione e livello dalla camera sono REALE e STIMATO. La trasformazione tavolo→robot è SIMULATA.

## Limiti noti
- Nel cloud la bocca può essere spostata di circa 1–2 cm rispetto al PC: la v18 misurava `labbro_cloud_mm` = (−12,4, −9,8, +4,2) mm. Il controllo "davanti alla bocca" ferma il braccio se la differenza supera 12 mm. Una correzione automatica (come in v18) è il passo successivo.
- I contatti nel cloud, cioè dita, bicchiere e labbra, non sono gli stessi del gemello locale. Per questo ci sono i controlli sopra.

## V11.7 — la scena Cyberwave segue la camera (27 dic 2026)
- Analisi gratis sul PC: SDK 0.7.3; giunti `_1`…`_6` = limiti del Safety Controller; bicchieri e bottiglia del cloud = scena locale (0 mm); twin del robot 4,2 cm diverso dal corpo base locale (origine dell'asset, da verificare in cloud con la presa); `cw.controllers` assente; workflow solo `list/get/trigger/is_running`, con `on_manual_trigger` / `on_workflow_cancel` nel client.
- `cw.twins.update(uuid, position_x=…)` FUNZIONA (provato e rimesso, 27 dic).
- Gemello in diretta → `sync_cloud_scene()`: acqua → bicchiere_acqua (+ flusso_acqua), scuro → bicchiere_succo, vuoto → bicchiere_vino. Solo in HOME, pinza vuota, calibrazione valida, dati recenti, simulazione cloud SPENTA; rifiuto se due oggetti < 7 cm. Bicchiere non visto → posto iniziale.
- Ripristino: `tools/ripristina_scena_cyberwave.py [--applica]` dal primo backup in ~/BACKUP_CYBERWAVE.
