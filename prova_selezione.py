"""CareBot V11 — PROVA DI SELEZIONE DEL BICCHIERE con la camera UGREEN (NESSUN MOVIMENTO).

1) Terminale 1 (camera):   cd ~/posizione_bicchiere_v3 && ./avvia.sh --udp 127.0.0.1:5006
   (senza camera:          python vision/finto_ugreen.py   -> manda 3 bicchieri finti)
2) Terminale 2 (CareBot):  ~/carebot_venv/bin/python prova_selezione.py
   poi scrivi: "voglio bere acqua", "voglio un caffè", "voglio bere", "3", "sì", "no", "stop", "riprendi"
   oppure:     ... prova_selezione.py --voice        (microfono, Whisper come main.py)
               ... prova_selezione.py --say "voglio bere acqua" --say "sì"

Cosa fa: la frase -> Perception Agent (intent select_cup) -> scelta del bicchiere -> domanda di conferma.
Cosa NON fa: nessun piano, nessun movimento, nessun backend reale. Lo STOP passa dall'Orchestrator e dal
Safety Controller come sempre: finché è attivo, anche la selezione viene rifiutata.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from carebot import ROOT, build, load_config
from protocols.messages import Message
from safety.safety_controller import is_no, is_resume, is_stop, is_yes
from vision.cup_selector import descrivi, scegli_id
from vision.cups_udp import CupsUDPListener


class ProvaSelezione:
    def __init__(self, bus, listener, log_path: Path | None = None):
        self.bus, self.listener = bus, listener
        self.pending: dict | None = None     # ultima selezione che aspetta risposta
        self.log_path = log_path

    def _perception(self, payload: dict) -> Message:
        return self.bus.send(Message("prova_selezione", "perception", "select_cup", payload, "sel"))

    def frase(self, text: str) -> dict:
        safety = self.bus.agents["orchestrator"].safety
        t0 = time.time()
        if is_stop(text):
            self.pending = None
            r = self.bus.send(Message("user", "orchestrator", "user_input", {"text": text}))
            res = {"esito": "stop", "motivo": "STOP: Safety Controller bloccato. Di' 'riprendi'.",
                   "report": r.payload.get("status")}
        elif is_resume(text):
            self.bus.send(Message("user", "orchestrator", "user_input", {"text": text}))
            res = {"esito": "ripreso", "motivo": "blocco di sicurezza tolto"}
        elif safety.latched:
            res = {"esito": "rifiuto", "codice": "stop_attivo", "motivo": "STOP attivo: di' 'riprendi' prima"}
        elif self.pending and is_no(text):
            self.pending = None
            res = {"esito": "annullato", "motivo": "va bene, non scelgo niente"}
        elif self.pending and is_yes(text) and self.pending.get("esito") == "selezionato":
            cid = self.pending["bicchiere"]["id"]
            r = self._perception({"drink": self.pending["voluto"], "cup_id": cid})   # ricontrollo ADESSO
            sel = r.payload if r.ok else {"esito": "rifiuto", "motivo": r.error, **(r.payload or {})}
            self.pending = None
            if sel.get("esito") == "selezionato":
                res = {**sel, "esito": "confermato",
                       "motivo": f"confermato {descrivi(sel['bicchiere'])}. FASE 1: nessun movimento"
                                 + ("" if sel["movimento_permesso"] else " (e questo liquido non verrebbe portato alla bocca)")}
            else:
                res = {**sel, "esito": "rifiuto", "motivo": f"non più valido: {sel.get('motivo')}"}
        elif self.pending and self.pending.get("esito") == "chiedi_conferma" and scegli_id(text) is not None:
            r = self._perception({"drink": self.pending.get("voluto"), "cup_id": scegli_id(text)})
            res = r.payload if r.ok else {"esito": "rifiuto", "motivo": r.error, **(r.payload or {})}
            self.pending = res if res.get("esito") in ("selezionato", "chiedi_conferma") else None
        else:
            r = self._perception({"text": text})
            res = r.payload if r.ok else {"esito": "rifiuto", "motivo": r.error, **(r.payload or {})}
            self.pending = res if res.get("esito") in ("selezionato", "chiedi_conferma") else None
        res["ms"] = round((time.time() - t0) * 1000, 1)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "frase": text,
                                    **{k: v for k, v in res.items() if k != "snapshot"}},
                                   ensure_ascii=False, default=str) + "\n")
        return res


def stampa_scena(snap: dict | None) -> None:
    if snap is None:
        print("  camera: NESSUN DATO")
        return
    cal = snap["calibrazione"]
    print(f"  camera: ultimo messaggio {snap['eta_messaggio_s']} s fa | calibrazione {cal.get('stato')} "
          f"(marker {cal.get('marker_visti')}, valida per movimento: {cal.get('valida_per_movimento')})")
    for c in snap["bicchieri"]:
        print(f"    {descrivi(c)}  conf {c.get('confidenza')}  visto da {c.get('visto_da_s')} s  "
              f"ultimo {c.get('eta_s')} s fa  Z: {'valida' if c.get('z_valida') else 'NON disponibile'}")


def main() -> int:
    ap = argparse.ArgumentParser(description="CareBot V11: selezione del bicchiere (senza movimento)")
    ap.add_argument("--say", action="append", help="frase (si può ripetere)")
    ap.add_argument("--voice", action="store_true", help="microfono (INVIO e parla)")
    ap.add_argument("--lang", choices=["it", "en", "fr", "ar"], default=None)
    ap.add_argument("--attesa", type=float, default=2.0, help="secondi per ricevere i primi dati della camera")
    ap.add_argument("--pausa", type=float, default=0.3, help="secondi fra una --say e la successiva")
    a = ap.parse_args()

    cfg = load_config()
    u = cfg.get("ugreen", {})
    listener = CupsUDPListener(u.get("udp_host", "127.0.0.1"), u.get("udp_port", 5006),
                               forget_s=u.get("forget_s", 3.0)).start()
    print(f"[ugreen] in ascolto su {listener.host}:{listener.port} (posizione_bicchiere_v3 --udp ...)")
    bus = build(cfg, cups_listener=listener)       # backend dry_run: niente si muove
    log = ROOT / "logs" / f"selezione_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    prova = ProvaSelezione(bus, listener, log)
    time.sleep(a.attesa)
    print(f"[ugreen] messaggi ricevuti: {listener.count}\n")

    def run(text: str) -> None:
        print(f"Persona: {text}")
        res = prova.frase(text)
        stampa_scena(res.get("snapshot") or listener.snapshot())
        print(f"  ==> {res['esito'].upper()}: {res.get('motivo')}  ({res['ms']} ms)\n")

    if a.say:
        for t in a.say:
            run(t)
            time.sleep(a.pausa)
    elif a.voice:
        from main import make_stt
        from voice.audio import record_wav
        stt = make_stt(cfg)
        wav = ROOT / "logs" / "last_input.wav"
        secs = cfg["voice"]["record_seconds"]
        while True:
            try:
                cmd = input("[INVIO = parla, 'exit' = esci] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd in {"exit", "esci", "quit"}:
                break
            if cmd:
                run(cmd)
                continue
            print("🎙️  Sto ascoltando...")
            record_wav(wav, secs, cfg["voice"]["mic_device"])
            tr = stt.transcribe(wav, language=a.lang, allowed=cfg["voice"]["languages"],
                                preferred=cfg["voice"].get("preferred_lang"))
            if tr.text:
                run(tr.text)
            else:
                print("[whisper] non ho sentito niente.\n")
    else:
        print("Scrivi una frase ('exit' per uscire).\n")
        while True:
            try:
                t = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if t.lower() in {"exit", "esci", "quit"}:
                break
            if t:
                run(t)
    listener.stop()
    print(f"Log: {log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
