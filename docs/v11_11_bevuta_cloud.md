
## Run del 28 dic ~19:00 — CICLO COMPLETO NEL CLOUD
Prove di risposta 1,0 / 1,0 / 1,1 s. Bicchiere fra le dita 3,2 mm, salito circa 76 mm, davanti alla bocca 6,9 mm. 2 sorsi, 12 ml, bicchiere rimesso, HOME, MuJoCo cloud fermato. Camera durante il movimento: max 0,7 s.
Mancavano nel cloud bocca e acqua: la V11.5 non comandava la persona e impostava l'acqua solo all'avvio.

## V11.10 (28 dic) — bocca e acqua nel cloud
Come la v18: azione `pose` sui twin + specchio MQTT (`mqtt.update_joints_state`), perché l'editor disegna i twin non-robot solo via MQTT. Facce `testa_<faccia>_x` (0 = visibile, −0,02 = nascosta). Dischi `acqua_k` con la formula `livelli_b` della v18. Con il cloud finto i comandi arrivano nell'ordine giusto. Timeout di avvio 300 s.

## V11.11 (28 dic) — realismo della bevuta nel cloud
Safety Controller, limiti dei giunti, token del piano e soglie: NON modificati.

**Verifica geometrica (dati esistenti).** CareBot mirava al punto `labbro` del gemello locale: (0,4950, 0,0000, 1,0046). La punta del labbro inferiore del cloud usata dalla v18, misurata nel cloud a dicembre, è (0,4966, 0,0, 1,018): 1,6 mm più avanti e **13,4 mm più in alto**. In più il bicchiere d'acqua del cloud ha 15 dischi, quindi è quello da 50 mm della v18 (r 25 mm), mentre il piano usava r 30 mm. Gemello locale con il piano V11.10: bordo 9 mm prima del labbro, labbro mai toccato.

**Correzioni**
- La persona del gemello viene spostata sul labbro del cloud (+1,6 / 0 / +13,4 mm) e il piano mira lì, anche nel controllo gratis.
- Raggio del bicchiere del cloud nel piano. Distanza dalla punta del labbro 2 mm, come la v18 (prima 6 mm). Sono obiettivi del piano, non regole.
- A ogni passo vicino alla bocca: bordo del bicchiere DEL CLOUD (posa MQTT) rispetto al labbro del cloud (avanti / su / lato), confrontato con il gemello.
- A 8 cm dalla bocca: contatto previsto = bordo voluto + errore del cloud misurato lì. Se il bordo entrerebbe nel labbro più di 3 mm (limite della v18), il robot NON si avvicina (controllo in più, non una soglia allentata).
- Bocca: facce del piano mandate all'INIZIO del passo (`near_mouth` = aperta, mentre il bicchiere arriva; `touch_lip` = mezza, labbra sul bordo; `leave_lip` = chiusa; HOME = sorriso).
- Acqua: durante l'attesa del sorso scende piano fino al livello calcolato dal gemello (STIMATO). Allo STOP resta dov'è.
- Flusso bordo → bocca: SOLO GRAFICO, non è una simulazione dei fluidi. Twin facoltativo `flusso_bocca` (URDF da `tools/flusso_bocca_cyberwave.py crea`: velo 14×18×1,5 mm inclinato di 20°, giunto `flusso_bocca_x` 0 / −0,03, senza collisioni). Si accende nell'attesa del sorso e si spegne quando il bicchiere si raddrizza, a `detach_lip` / `leave_lip`, allo STOP e alla fine. Senza il twin il ciclo va lo stesso.
- `tools/verifica_labbro_cloud.py` (gratis, sola lettura): pose e schemi della persona, del bicchiere e dei flussi; pezzi del viso; punta del labbro dallo schema; metodi SDK per gli asset. Se la punta dello schema è entro 15 mm dalla v18, scrive `~/BACKUP_CYBERWAVE/labbro_cloud.json`.

**Cloud finto (r 30 mm)**: contatto previsto −5,0 mm (avanti), poi misurato −5,0 / −4,7 / −4,5 mm (touch_lip, sip1, sip2). Il bordo resta 4,5–5 mm prima della punta, nessuna compenetrazione. I 3 mm in più rispetto ai 2 voluti sono il bicchiere che nella pinza sta un po' indietro.
