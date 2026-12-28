"""V12 — interface language (English for the Cyberwave Builders video, Italian kept).

ONLY PRESENTATION: this module translates the text that CareBot PRINTS in the terminal and the reasons it SPEAKS.
It does not change any algorithm, threshold, safety rule, plan or Cyberwave command: the program computes exactly
the same things; with the English interface the same messages are shown in English.

    set_lang("en")  -> terminal + spoken reasons in English (print is wrapped)
    set_lang("it")  -> nothing changes (original Italian messages)

Accepted voice words are unchanged and already bilingual (Safety Controller): stop / basta, resume / riprendi,
go home / torna a casa, yes / sì.
"""
from __future__ import annotations

import builtins
import re

LANG = "it"
_print = builtins.print

# (Italian regex, English) — applied in order; longer / more specific phrases first.
_PAIRS = [
    # ---- voice / keyboard ----
    (r"🎙️  Sto ascoltando\.\.\.", "🎙️  Listening..."),
    (r"Premi INVIO e parla per (\d+) secondi\. 's'\+INVIO = STOP, 'r'\+INVIO = riprendi, 'exit' = esci\.",
     r"Press ENTER and speak for \1 seconds. 's'+ENTER = STOP, 'r'+ENTER = resume, 'exit' = quit."),
    (r"ATTENZIONE: mentre il braccio si muove QUALSIASI tasto \(anche INVIO\) = STOP\. "
     r"Aspetta la fine del movimento prima di premere INVIO\.",
     "WARNING: while the arm is moving ANY key (even ENTER) = STOP. Wait for the end of the motion before pressing ENTER."),
    (r"\[INVIO = registra\]", "[ENTER = record]"),
    (r"CareBot V([\d.]+) — scrivi una richiesta, 'exit' per uscire\.", r"CareBot V\1 — type a request, 'exit' to quit."),
    (r"\[whisper\] lingua=", "[whisper] language="),
    (r", rifatta\)", ", re-run)"),
    (r"qualità", "quality"), (r"rumore", "noise"),
    (r"\[whisper\] non ho sentito niente\.", "[whisper] I did not hear anything."),
    (r"\[whisper\] audio poco chiaro \('(.*)'\): ripeti, per favore\.", r"[whisper] unclear audio ('\1'): please repeat."),
    (r"\[voce\] voci Piper mancanti per:", "[voice] missing Piper voices for:"),
    (r"\[voce\] carico Whisper", "[voice] loading Whisper"),
    (r"\[voce\] Whisper su", "[voice] Whisper on"),
    (r"\[voce\] pronto in", "[voice] ready in"),
    (r"\[stop\] carico Whisper '(.*)' per lo stop a voce", r"[stop] loading Whisper '\1' for the voice stop"),
    (r"\[stop\] Whisper dello STOP su", "[stop] STOP Whisper on"),
    (r"\[stop\] microfono non disponibile \(manca arecord\): stop a voce DISATTIVATO",
     "[stop] microphone not available (arecord missing): voice stop DISABLED"),
    (r"\[stop\] mentre il braccio si muove: ", "[stop] while the arm is moving: "),
    (r"QUALSIASI TASTO = STOP", "ANY KEY = STOP"), (r"tastiera NON attiva", "keyboard NOT active"),
    (r"voce: 'basta' / 'stop' = STOP", "voice: 'stop' / 'basta' = STOP"),
    (r"camera: STOP se dati vecchi, marker persi, bicchiere tolto/spostato",
     "camera: STOP if data is old, markers are lost, the glass is removed/moved"),
    (r"\. Poi 'riprendi' per sbloccare\.", ". Then 'resume' to unlock."),
    (r"\[stop\] fermato a t=(\S+) s: la pinza si è spostata ancora di (\S+) mm,",
     r"[stop] stopped at t=\1 s: the gripper still moved \2 mm,"),
    (r"🛑 STOP \((.*)\) — braccio fermo\. Per sbloccare: 'riprendi'\.",
     r"🛑 STOP (\1) — arm holding still. To unlock: 'resume'."),
    (r"\[stop-voce\] volume", "[voice-stop] volume"),
    (r"\[stop-voce\] parola di stop incerta: la aspetto una seconda volta",
     "[voice-stop] uncertain stop word: waiting for it a second time"),
    (r"\[stop-voce\] ATTENZIONE: microfono SATURATO", "[voice-stop] WARNING: microphone SATURATED"),
    (r"campioni al massimo", "samples at maximum"),
    (r"\[stop-voce\] errore Whisper:", "[voice-stop] Whisper error:"),
    (r"\[stop-voce\] MICROFONO NON FUNZIONA:", "[voice-stop] MICROPHONE NOT WORKING:"),
    (r"usa la tastiera!", "use the keyboard!"),
    (r"\[stop-voce\]", "[voice-stop]"),
    # ---- camera / twin ----
    (r"\[camera durante il movimento\] (\d+) controlli in (\S+) s \| età FOTO: media",
     r"[camera during motion] \1 checks in \2 s | PHOTO age: mean"),
    (r"\(limite (\S+) s\) \| arrivo messaggi: max", r"(limit \1 s) | message arrival: max"),
    (r"\| foto oltre 0,5 s:", "| photos over 0.5 s:"),
    (r"\[gemello\] aggiornato dalla camera:", "[twin] updated from the camera:"),
    (r"\[gemello\] in diretta: MuJoCo segue i bicchieri della camera mentre aspetto un comando",
     "[twin] live: MuJoCo follows the camera's glasses while I wait for a command"),
    (r"\[gemello\] zona:", "[twin] zone:"), (r"celle verdi", "green cells"),
    (r"\[gemello\] errore", "[twin] error"), (r"\[gemello\]", "[twin]"),
    (r"liquido_trasparente", "clear_liquid"), (r"liquido_scuro", "dark_liquid"), (r"\bvuoto\b", "empty"),
    (r"scena Cyberwave aggiornata:", "Cyberwave scene updated:"),
    (r"scena Cyberwave NON aggiornata", "Cyberwave scene NOT updated"),
    (r"scena NON aggiornata: (\S+) e (\S+) sarebbero a (\S+) cm", r"scene NOT updated: \1 and \2 would be \3 cm apart"),
    (r"\[camera\]", "[camera]"), (r"\[posto iniziale\]", "[start place]"),
    (r"\[ugreen\] bicchiere #", "[ugreen] glass #"), (r" tavolo X=", " table X="),
    (r"\(trasformazione SIMULATA, Z non misurata\)", "(SIMULATED transform, Z not measured)"),
    (r"\[ugreen\] in ascolto su", "[ugreen] listening on"),
    (r"\[ugreen\] trasformazione tavolo->robot:", "[ugreen] table->robot transform:"),
    (r"SIMULATA\b", "SIMULATED"),
    (r"\[velocità adattiva\] (\d+) passi rallentati, durata", r"[adaptive speed] \1 steps slowed down, duration"),
    (r"\(ostacoli: simulate \(gemello MuJoCo\)\)", "(obstacles: simulated (MuJoCo twin))"), (r"\(ostacoli:", "(obstacles:"),
    (r"Scrivi MUOVI per continuare:", "Type MUOVI to continue:"),
    (r"\(glass\)", "(glass)"), (r"\(mouth\)", "(mouth)"),
    (r"\[acqua\] livello", "[water] level"), (r"bevuti", "drunk"),
    (r"\[acqua\] sorso", "[water] sip"), (r"inclinato", "tilted"), (r"gradi", "degrees"),
    (r"\[mujoco\] bicchiere rimesso sul tavolo a (\S+) mm dal punto di partenza",
     r"[mujoco] glass put back on the table \1 mm from its start point"),
    (r"bordo-labbro", "rim-lip"), (r"labbro spinto", "lip pushed"),
    (r"Log salvato in:", "Log saved in:"),
    # ---- Cyberwave ----
    (r"\[cyberwave\] backend:", "[cyberwave] backend:"),
    (r"MuJoCo CLOUD Cyberwave \+ gemello locale \(simulazione, nessun robot\)",
     "Cyberwave CLOUD MuJoCo + local twin (simulation, no robot)"),
    (r"\[cyberwave\] NON collegato: CareBot funziona solo con il gemello locale\.",
     "[cyberwave] NOT connected: CareBot works with the local twin only."),
    (r"\[cyberwave\] NON collegato:", "[cyberwave] NOT connected:"),
    (r"\[cyberwave\] ambiente OK, giunti del SO-101 nel cloud", "[cyberwave] environment OK, SO-101 joints in the cloud"),
    (r"\[cyberwave\] SO-101 nel twin: in HOME", "[cyberwave] SO-101 twin: at HOME"),
    (r"\[cyberwave\] SO-101 nel twin: NON in HOME \(scarto (\S+) gradi\)", r"[cyberwave] SO-101 twin: NOT at HOME (off by \1 degrees)"),
    (r"\[cyberwave\] scena: i bicchieri del cloud SEGUONO la camera \(solo con il robot in HOME, pinza vuota, "
     r"calibrazione valida, dati recenti e simulazione cloud spenta\)\. Backup: (\S+), ripristino: (\S+)",
     r"[cyberwave] scene: the cloud glasses FOLLOW the camera (only with the robot at HOME, empty gripper, valid "
     r"calibration, fresh data and cloud simulation off). Backup: \1, restore: \2"),
    (r"A PAGAMENTO: dopo il tuo 'sì' parte il MuJoCo del cloud \(~1-2 min di avvio\)\.",
     "PAID: after your 'yes' the cloud MuJoCo starts (~1-2 min start-up)."),
    (r"SOLO CONTROLLO \(gratis\): nessuna simulazione cloud\. Per eseguire: aggiungi --accetto-costo",
     "CHECK ONLY (free): no cloud simulation. To execute: add --accetto-costo"),
    (r"SOLO CONTROLLO \(gratis\): per eseguire nel cloud Cyberwave \(A PAGAMENTO\) riavvia CareBot con --accetto-costo",
     "CHECK ONLY (free): to execute in the Cyberwave cloud (PAID) restart CareBot with --accetto-costo"),
    (r"\[cyberwave\] traiettoria salvata:", "[cyberwave] trajectory saved:"),
    (r"\[cloud\] labbro inferiore del cloud \((.*)\): persona del gemello spostata di (.*) mm \(x, y, z\); il piano mira lì",
     r"[cloud] cloud lower lip (\1): twin person moved by \2 mm (x, y, z); the plan aims there"),
    (r"bordo alto del labbro inferiore \(profilo mesh del cloud, 28 dic\)", "top edge of the lower lip (cloud mesh profile, 28 Dec)"),
    (r"v18 \(misurato nel cloud a dicembre\)", "v18 (measured in the cloud in December)"),
    (r"\[cloud\] bordo sul labbro del cloud: bicchiere r (\S+) mm, (\S+) mm prima della punta del labbro \(come la v18\)",
     r"[cloud] rim on the cloud lip: glass r \1 mm, \2 mm before the lip tip (as in v18)"),
    (r"\[cloud\] controllo (.*?): OK ", r"[cloud] check \1: OK "), (r"\[cloud\] controllo (.*?): NON OK ", r"[cloud] check \1: NOT OK "),
    (r"SO-101 del cloud in HOME", "cloud SO-101 at HOME"),
    (r"bicchiere del cloud = bicchiere del piano", "cloud glass = plan glass"),
    (r"piano senza urti con gli oggetti del cloud", "plan without collisions with the cloud objects"),
    (r"bicchiere fra le dita prima di chiudere \(come nel gemello\)", "glass between the fingers before closing (as in the twin)"),
    (r"presa vera nel cloud \(bicchiere sollevato\)", "real grasp in the cloud (glass lifted)"),
    (r"bicchiere davanti alla bocca come previsto", "glass in front of the mouth as planned"),
    (r"bordo del cloud sul labbro senza entrare \(previsto al contatto\)", "cloud rim on the lip without entering (predicted at contact)"),
    (r"'scarto_gradi'", "'error_deg'"), (r"'distanza_mm'", "'distance_mm'"), (r"'piano'", "'plan'"), (r"'urti'", "'collisions'"),
    (r"'diverso_dal_previsto_mm'", "'off_from_plan_mm'"), (r"'salito_mm'", "'lifted_mm'"), (r"'previsto'", "'predicted'"),
    (r"'bordo_labbro_mm'", "'rim_lip_mm'"), (r"'avanti_mm'", "'forward_mm'"), (r"'su_mm'", "'up_mm'"), (r"'lato_mm'", "'side_mm'"),
    (r"'errore_cloud_mm'", "'cloud_error_mm'"),
    (r"\[cloud\] bicchiere d'acqua del gemello come quello del cloud: raggio (.*?) -> (\S+) mm",
     r"[cloud] twin water glass like the cloud one: radius \1 -> \2 mm"),
    (r"collisioni mesh NON cambiate", "mesh collisions NOT changed"), (r"ATTENZIONE:", "WARNING:"),
    (r"\[cloud\] avvio MuJoCo nel cloud \(max (\S+) s\) \.\.\.", r"[cloud] starting MuJoCo in the cloud (max \1 s) ..."),
    (r"\[cloud\] MuJoCo ATTIVO", "[cloud] MuJoCo ACTIVE"),
    (r"\[cloud\] MuJoCo cloud FERMATO", "[cloud] cloud MuJoCo STOPPED"), (r"MuJoCo cloud FERMATO", "cloud MuJoCo STOPPED"),
    (r"\(SUBITO: niente comandi in più nella coda\)", "(IMMEDIATELY: no more commands in the queue)"),
    (r"\[cloud\] simulazione VECCHIA ancora accesa: la fermo \.\.\.", "[cloud] OLD simulation still running: stopping it ..."),
    (r"\[cloud\] MQTT tentativo", "[cloud] MQTT attempt"),
    (r"\[cloud\] acqua del cloud al (\S+) \(stimato dalla camera\), (\d+) dischi",
     r"[cloud] cloud water at \1 (estimated by the camera), \2 discs"),
    (r"\[cloud\] acqua del cloud NON impostata \(dischi con motore:", "[cloud] cloud water NOT set (discs with motor:"),
    (r"\[cloud\] bocca della persona: comandata", "[cloud] person's mouth: commanded"),
    (r"\[cloud\] bocca della persona: NON comandabile \(niente motori testa_\*_x\)", "[cloud] person's mouth: NOT commandable (no testa_*_x motors)"),
    (r"\[cloud\] flusso bordo->bocca: twin flusso_bocca pronto \(SOLO GRAFICA\)", "[cloud] rim->mouth flow: flusso_bocca twin ready (GRAPHICS ONLY)"),
    (r"\[cloud\] flusso bordo->bocca: NON disponibile \(manca il twin flusso_bocca con il motore flusso_bocca_x\): il resto va lo stesso",
     "[cloud] rim->mouth flow: NOT available (no flusso_bocca twin with motor flusso_bocca_x): everything else works"),
    (r"\[cloud\] prova di risposta (\d+)/8: ", r"[cloud] response test \1/8: "),
    (r"NON arrivata in 6 s", "NOT arrived in 6 s"), (r"-> NON buona", "-> NOT good"),
    (r"\[cloud\] contatto previsto: bordo (\S+) mm avanti, (\S+) mm su, (\S+) mm di lato rispetto al labbro del cloud",
     r"[cloud] predicted contact: rim \1 mm forward, \2 mm up, \3 mm sideways from the cloud lip"),
    (r"\[cloud\] (\w+): bordo-labbro (\S+) mm \(avanti (\S+), su (\S+), lato (\S+)\) \| gemello (\S+) mm, labbro spinto (\S+) mm",
     r"[cloud] \1: rim-lip \2 mm (forward \3, up \4, side \5) | twin \6 mm, lip pushed \7 mm"),
    (r"il cloud è in RITARDO durante \"(.*?)\" \(fermo da (\S+) s\):", r'the cloud is DELAYED during "\1" (still for \2 s):'),
    (r"ripartito verso il comando giusto dopo (\S+) s di ritardo", r"restarted toward the right command after \1 s of delay"),
    (r"\[cloud\] registro salvato:", "[cloud] log saved:"), (r"\[cloud\] \(registro:", "[cloud] (log:"),
    (r"\[cloud\] STOP prima di muovere:", "[cloud] STOP before moving:"),
    (r"\[cloud\] persona o labbro non trovati nel gemello: labbro NON allineato", "[cloud] person or lip not found in the twin: lip NOT aligned"),
    (r"il cloud non risponde in modo affidabile \(servono 3 prove buone di fila\): mi fermo PRIMA di toccare il bicchiere\. "
     r"Riprova piu' tardi\.",
     "the cloud does not respond reliably (3 good tests in a row are needed): I stop BEFORE touching the glass. Try again later."),
    (r"il bicchiere d'acqua nel cloud è a (\S+) mm da quello del piano", r"the cloud water glass is \1 mm from the plan glass"),
    (r"con gli oggetti del cloud il piano urterebbe:", "with the cloud objects the plan would collide:"),
    (r"nel cloud il bordo entrerebbe nel labbro di (\S+) mm \(max (\S+)\): non mi avvicino alla bocca",
     r"in the cloud the rim would enter the lip by \1 mm (max \2): I do not approach the mouth"),
    (r"nel cloud il bicchiere è a (\S+) mm da dove dovrebbe essere fra le dita: NON chiudo",
     r"in the cloud the glass is \1 mm from where it should be between the fingers: I do NOT close"),
    (r"presa fallita nel cloud: il bicchiere non è salito", "grasp failed in the cloud: the glass did not rise"),
    (r"nel cloud il bicchiere è scivolato/caduto", "in the cloud the glass slipped/fell"),
    (r"più in là che nel gemello", "further than in the twin"),
    (r"nel cloud il bicchiere è a (\S+) mm da dove lo prevede CareBot: non mi avvicino alla bocca",
     r"in the cloud the glass is \1 mm from where CareBot expects it: I do not approach the mouth"),
    (r"posa fuori dai limiti del cloud in", "pose outside the cloud limits in"), (r"\(NON la mando\)", "(NOT sent)"),
    (r"il braccio del cloud non arriva alla fine di", "the cloud arm does not reach the end of"),
    (r"Cyberwave in coda:", "Cyberwave queued:"),
    (r"SO-101 nel cloud NON in HOME: prima", "cloud SO-101 NOT at HOME: first run"),
    (r"Cyberwave non collegato \(vedi il messaggio all'avvio\)", "Cyberwave not connected (see the start-up message)"),
    (r"cloud non collegato", "cloud not connected"),
    (r"simulazione cloud accesa: scena NON modificata", "cloud simulation running: scene NOT changed"),
    (r"locale:", "local:"),
    # ---- glass selection (vision/cup_selector.py) ----
    (r"\[selezionato\] scelto", "[selected] chose"), (r"\[selezionato\]", "[selected]"),
    (r"\[chiedi_conferma\]", "[ask_confirmation]"), (r"\[nessuno\]", "[none]"),
    (r"scelto (#\d+)", r"chose \1"),
    (r"Il colore non dice con certezza che bevanda è: confermi\?", "The colour does not say for sure which drink it is: do you confirm?"),
    (r"liquido trasparente \(forse acqua\)", "clear liquid (maybe water)"),
    (r"liquido scuro \(forse caffè, tè o cola\)", "dark liquid (maybe coffee, tea or cola)"),
    (r"altro liquido", "other liquid"), (r"contenuto incerto", "uncertain content"),
    (r"posizione sconosciuta", "unknown position"), (r", livello (\d+)%", r", level \1%"),
    (r"nessun dato dalla camera \(posizione_bicchiere_v3 è avviato con --udp\?\)",
     "no data from the camera (is posizione_bicchiere_v3 running with --udp?)"),
    (r"la camera si è spostata \((\S+) px\): calibrazione da verificare", r"the camera moved (\1 px): calibration to be checked"),
    (r"marker ArUco non visti ora \(visti: (.*?)\): non uso la vecchia calibrazione",
     r"ArUco markers not seen now (seen: \1): I do not use the old calibration"),
    (r"calibrazione ArUco", "ArUco calibration"),
    (r"il bicchiere (#\d+) non è utilizzabile adesso", r"glass \1 cannot be used now"), (r"\(non lo vedo\)", "(I do not see it)"),
    (r"il bicchiere (#\d+) è vuoto", r"glass \1 is empty"),
    (r"il contenuto del bicchiere (#\d+) è incerto", r"the content of glass \1 is uncertain"),
    (r"ci sono (\d+) bicchieri con (.*?): quale vuoi\? \(di' il numero\)", r"there are \1 glasses with \2: which one do you want? (say the number)"),
    (r"vedo (.*): è questo che vuoi\?", r"I see \1: is this the one you want?"),
    (r"non sono sicuro del contenuto:", "I am not sure about the content:"),
    (r"\. Quale vuoi\? \(di' il numero\)", ". Which one do you want? (say the number)"),
    (r"nessun bicchiere con liquido", "no glass with liquid"), (r"nessun bicchiere con", "no glass with"),
    (r"\(vedo:", "(I see:"), (r"; vuoti:", "; empty:"),
    (r"bicchiere_perso", "glass_lost"), (r"fuori_workspace", "out_of_workspace"), (r"confidenza_bassa", "low_confidence"),
    (r"appena_comparso", "just_appeared"), (r"coordinate_mancanti", "missing_coordinates"),
    (r"\(blu\)", "(blue)"),
    # ---- other start-up lines ----
    (r"\[ik\] SO-101:", "[ik] SO-101:"),
    (r"\[mujoco\] simulazione LOCALE \(nessun robot, nessun cloud\)", "[mujoco] LOCAL simulation (no robot, no cloud)"),
    (r"\[llm\] cervello:", "[llm] brain:"),
    (r"\[llm\] Ollama non risponde su (\S+): uso le regole fisse \(avvia: ollama serve\)",
     r"[llm] Ollama does not answer on \1: using the fixed rules (start: ollama serve)"),
    (r"\[errore\]", "[error]"),
    # ---- safety reasons (English already, keep the bilingual voice words visible) ----
    (r"say 'riprendi' first", "say 'resume' first"), (r"say 'riprendi' to continue", "say 'resume' to continue"),
    (r"camera data stale: dati della camera vecchi di (\S+) s \(camera ferma o comunicazione persa\)",
     r"camera data stale: camera data \1 s old (camera stopped or link lost)"),
    (r"foto della camera vecchia di (\S+) s \(limite misurato (\S+) s\)", r"camera photo \1 s old (measured limit \2 s)"),
    (r"\(vecchia, markers", "(old, markers"),
    (r"\(voce: ", "(voice: "), (r"by voce\b", "by voice"), (r"\(tastiera", "(keyboard"), (r"by tastiera\b", "by keyboard"),
]
# single words go LAST, after every full sentence that contains them
_WORDS = {r"qualità", r"rumore", r"inclinato", r"gradi", r"bevuti", r"bordo-labbro", r"labbro spinto", r"\bvuoto\b",
          r"liquido_trasparente", r"liquido_scuro", r"SIMULATA\b", r"locale:"}
_PAIRS = [x for x in _PAIRS if x[0] not in _WORDS] + [x for x in _PAIRS if x[0] in _WORDS]
_RX = [(re.compile(a), b) for a, b in _PAIRS]


def tr(text, force_en: bool = False) -> str:
    """translate a message to the interface language (only presentation); force_en: always to English
    (used for the reasons SPOKEN to an English-speaking person, whatever the terminal language)"""
    if (LANG != "en" and not force_en) or not isinstance(text, str) or not text:
        return text
    for rx, rep in _RX:
        text = rx.sub(rep, text)
    return text


def _print_tr(*args, **kw):
    _print(*(tr(a) if isinstance(a, str) else a for a in args), **kw)


def set_lang(lang: str) -> None:
    """'en' = English interface (print wrapped), anything else = original Italian"""
    global LANG
    LANG = "en" if lang == "en" else "it"
    builtins.print = _print_tr if LANG == "en" else _print
