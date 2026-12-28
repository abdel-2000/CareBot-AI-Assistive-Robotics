# CareBot V11.0 — Camera UGREEN collegata (fase 1: solo SELEZIONE, nessun movimento)

Data: 24 dicembre 2026. Base: CareBot v10.0.1 (non modificata) + posizione_bicchiere_v3.

## Cosa c'è di nuovo

| File | Cosa fa |
|---|---|
| `vision/cups_udp.py` | riceve via UDP (127.0.0.1:5006) i bicchieri da posizione_bicchiere_v3; ricorda ogni ID per 3 s |
| `vision/cup_selector.py` | sceglie il bicchiere (logica pura, testata) |
| `vision/finto_ugreen.py` | camera FINTA per provare senza camera (scene: normale, due_acque, togli, marker, sposta) |
| `agents/perception_agent.py` | nuovo intent `select_cup` (il vecchio `find_object` è identico) |
| `carebot.py` | `build(..., cups_listener=...)` |
| `config/carebot_v10.json` | nuova sezione `ugreen` |
| `prova_selezione.py` | prova a testo / voce: frase → scelta → conferma. **Nessun movimento** |
| `tests/test_v11_selezione.py` | 29 test |

## Messaggio della camera (posizione_bicchiere_v3, versione 3)

```json
{"tipo_messaggio": "carebot_bicchieri", "versione": 3, "t": 1798142400.123, "fotogramma": 512,
 "calibrazione": {"stato": "ok|vecchia|assente", "marker_visti": [0,1,2,3], "eta_s": 0.0,
                  "spostamento_marker_px": 0.4, "camera_spostata": false, "valida_per_movimento": true,
                  "misure_cm": [38.0, 25.0], "riferimento": "tavolo: origine = centro marker ID0"},
 "bicchieri": [{"id": 3, "X_cm": 25.5, "Y_cm": 7.5, "Z_cm": null, "z_valida": false,
                "stato": "pieno", "tipo": "acqua (trasparente)", "contenuto": "liquido_trasparente",
                "livello": 58, "livello_ora": 57, "punteggio_liquido": 0.87, "confidenza": 0.87, "visto_da_s": 12.4}]}
```

- `contenuto`: `liquido_trasparente`, `liquido_scuro`, `altro_liquido`, `vuoto`, `incerto`.
- **ID persistente:** resta uguale se il bicchiere si sposta piano (meno di 4 cm per fotogramma).
  Un bicchiere tolto per più di circa 8 fotogrammi, e poi rimesso, riceve un ID nuovo.
- **Z:** sempre `null` / `z_valida: false`, perché con una sola camera non è misurata.
- `valida_per_movimento` è vera solo se in QUEL fotogramma si vedono tutti e 4 i marker e la camera non si è appena spostata (più di 15 px).

## Regole di selezione

1. Nessun dato, o dati più vecchi di 1 s → **rifiuto** (`nessun_dato` / `dati_obsoleti`).
2. Calibrazione non `ok`, oppure camera spostata → **rifiuto** (`calibrazione_non_valida`). Una vecchia calibrazione non viene mai usata per autorizzare.
3. Un bicchiere viene escluso se:
   - non è visto da più di 1,5 s (`bicchiere_perso`);
   - non ha X/Y;
   - è fuori dal tavolo, cioè oltre il rettangolo dei marker più 5 cm (`fuori_workspace`);
   - ha confidenza sotto 0,4;
   - è comparso da meno di 1 s.
4. **Vuoto: mai scelto.**
5. "acqua" → `liquido_trasparente`; "caffè/tè/cola" → `liquido_scuro`; nessuna bevanda detta → chiede quale.
6. Più candidati, oppure contenuto incerto → **chiede** il numero del bicchiere.
7. Un solo candidato → **selezionato**, ma serve sempre il "sì" (R9). Al "sì" la selezione viene ricontrollata **subito**: se il bicchiere è stato tolto → rifiuto.
8. Liquido scuro: si può selezionare, ma `movimento_permesso: false`, perché potrebbe essere caldo. Il robot per ora porta alla bocca solo il trasparente.
9. Il colore **non** prova che bevanda è: CareBot dice "liquido trasparente (forse acqua)" e chiede conferma.
10. STOP passa dall'Orchestrator e dal Safety Controller (invariati). Finché lo STOP è attivo, anche la selezione è rifiutata.

## Risultati dei test (sandbox, 24/12/2026)

- `pytest tests`: **146 passed, 85 skipped** (v10.0.1: 117 passed, 85 skipped → +29 nuovi, nessuno rotto).
- Prova completa via UDP con la camera finta (valori della prova reale: #1 scuro 20%, #2 vuoto 8%, #3 acqua 58%):

| Scena | Frasi | Risultato |
|---|---|---|
| normale | "voglio bere acqua" → "sì" | #3 selezionato → confermato, nessun movimento |
| normale | "voglio bere caffè" | #1 selezionato, *non portato alla bocca* |
| normale | "voglio bere" → "3" → "no" | chiede quale (#1, #3) → #3 → annullato |
| due_acque | "vorrei un po' d'acqua" → "il numero 4" → "sì" | chiede (#3, #4) → #4 → confermato |
| togli | "voglio bere acqua", poi tolgo il #3, "sì" | rifiuto: `bicchiere_perso` |
| marker | marker coperti, "voglio bere acqua" | rifiuto: non uso la vecchia calibrazione |
| sposta | #3 si sposta da X 25,5 a 21,0 cm | stesso ID #3, posizione aggiornata, confermato |
| STOP | "basta" → "sì" → "voglio bere acqua" → "riprendi" | bloccato, tutto rifiutato fino a "riprendi" |

- **Non ancora provato:** posizione_bicchiere_v3 con la camera VERA verso CareBot (serve il PC con torch).

## Limitazioni (oneste)

- Coordinate nel sistema del **TAVOLO**, non del robot: la trasformazione tavolo → base del robot è la fase successiva (prima simulata, poi calibrata sul SO-101 vero).
- Z non misurata; l'altezza del bicchiere e il punto di presa non sono ancora disponibili.
- Il tracking è per vicinanza (4 cm): se sposti un bicchiere velocemente, può ricevere un ID nuovo.
- Il tipo di liquido viene dal colore (SPILL + confronto LAB): è un indizio, non una prova.
- I controlli sono software: non sostituiscono validazione fisica e arresto d'emergenza hardware.

## Attribuzioni

- SPILL (Louis Adriaens), licenza MIT: modello dei punti del bicchiere e del livello (github.com/Louadria/SPILL).
- YOLOv8m (Ultralytics, AGPL-3.0): rilevamento dei bicchieri in posizione_bicchiere. Attenzione alla licenza AGPL se il codice viene distribuito.
- timm (Apache-2.0), OpenCV ArUco (Apache-2.0).
