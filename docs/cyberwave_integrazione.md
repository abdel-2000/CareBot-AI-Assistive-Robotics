# CareBot V11.2 → Cyberwave: piano di integrazione (preparazione, nessun costo)

Scadenza demo: 31 dicembre 2026. Niente simulazioni cloud a pagamento senza l'autorizzazione di Abdellatif.

## Cosa c'è già (da riusare, non da rifare)

| Pezzo | Dove | Stato |
|---|---|---|
| Ciclo cloud SO-101 stabile | `~/ciclo_ricarica_cloud_v18/ciclo_ricarica_cloud.py --accetto-costo` | funzionante (18 dic) |
| Protezioni del cloud | v18: `prova_risposta` (3 risposte buone di fila), `controlla_coda` (STOP se il cloud è in coda >4 s), `sim.stop()` nel `finally` | provate |
| Percezione reale | `posizione_bicchiere_v3_1` (UGREEN + SPILL + ArUco) | provata con la camera vera |
| Decisione + sicurezza | CareBot v11.2: selezione, IK, Safety Controller (R1–R17), VisionWatch, velocità adattiva | provata in MuJoCo |
| Traiettoria per il cloud | `main.py ... --salva-traiettoria logs/traiettoria.json` (`tools/esporta_traiettoria.py`) | pronta |

## Ruolo di Cyberwave nella demo (proposto)

1. **Esecuzione nel twin cloud (ruolo effettivo):** CareBot decide e approva il piano. Il twin SO-101 di Cyberwave lo **esegue**, usando la macchina della v18 (risposta, coda, stop). CareBot resta il cervello e Cyberwave il corpo simulato nel cloud.
2. **Monitoraggio:** gli stati dei giunti tornano a CareBot. Se il twin non segue (scarto > 0,05 rad, coda), arriva lo STOP; è la stessa logica di `controlla_coda`.
3. **Visualizzazione:** video affiancato camera vera / gemello MuJoCo / twin Cyberwave.

## Formato della traiettoria (`carebot_traiettoria_v1`)

- `piano`: waypoint approvati, con giunti, durate e fattore di velocità adattiva.
- `esecuzione.giunti`: righe `[t_s, fase, shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, gripper]` dal gemello MuJoCo, circa ogni 40 ms di tempo simulato.
- `origine_dati`: indica che cosa è **reale** (posizione del bicchiere, camera + ArUco), **simulato** (trasformazione tavolo→robot, esecuzione) e **stimato** (livello SPILL).

## Prossimo passo (serve il file vero della v18)

Per scrivere il ponte senza inventare l'API mi serve `~/ciclo_ricarica_cloud_v18/ciclo_ricarica_cloud.py`. Con quel file:

1. `backends/cyberwave_backend.py` (nuovo), che riusa le funzioni v18 `manda` / `aspetta_arrivo` / `controlla_coda` / `prova_risposta`;
2. si attiva solo con `--backend cyberwave --accetto-costo`;
3. R17 resta attiva: va bene la trasformazione simulata, perché anche il twin è simulato;
4. prima prova **gratis**, con il cloud finto (`prova_coda_v18.py`). Poi una sola prova a pagamento, **solo con l'autorizzazione** di Abdellatif.

## Mapping dei giunti da verificare

I nomi dei giunti del twin Cyberwave e i segni e gli offset rispetto al modello MuJoCo di CareBot vanno controllati sul file v18 prima di qualsiasi invio.
