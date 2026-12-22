"""SO-101 CareBot — V8 (bevuta + IK del SO-101 + backend MuJoCo locale + Safety Controller + cervello LLM con Google ADK + Ollama, voce, YOLOE in MuJoCo, bocca dalla webcam, backend dry-run).

Uso:
    ~/carebot_venv/bin/python main.py --say "Vorrei un po' d'acqua"      # testo
    ~/carebot_venv/bin/python main.py --say "Vorrei un po' d'acqua" --speak  # testo + risposta a voce
    ~/carebot_venv/bin/python main.py --wav prova.wav --speak             # file audio
    ~/carebot_venv/bin/python main.py --voice                             # microfono (INVIO per parlare)
    ~/carebot_venv/bin/python main.py                                     # testo interattivo
    ~/carebot_venv/bin/python main.py --sim --say "voglio bere"           # V3: bicchiere da YOLOE nella scena MuJoCo
    ~/carebot_venv/bin/python main.py --sim --voice                       # V3 + microfono
    ~/carebot_venv/bin/python main.py --sim --webcam --voice              # V4: la bocca è la TUA (mouth_tracking_v1)
    ~/carebot_venv/bin/python main.py --llm --sim --say "ho la bocca secca"  # V5: decide l'LLM (Ollama)
    ~/carebot_venv/bin/python main.py --llm --sim --webcam --voice        # V5: tutto insieme

Nessun Cloud, nessun robot fisico. Con --sim legge solo la scena MuJoCo locale (gratis).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from carebot import ROOT, build, load_config, make_backend, make_kinematics, make_scene_client, user_says


def make_speaker(cfg: dict):
    from voice.tts import PiperTTS
    v = cfg["voice"]
    tts = PiperTTS(ROOT / v["piper_voices_dir"], v["piper_voices"])
    missing = [lang for lang, ok in tts.available().items() if not ok]
    if missing:
        print(f"[voce] voci Piper mancanti per: {', '.join(missing)} (vedi README)\n")
    return tts.speak


def make_stt(cfg: dict):
    from voice.stt import WhisperSTT
    v = cfg["voice"]
    print(f"[voce] carico Whisper '{v['stt_model']}' su {v['stt_device']} ...")
    t0 = time.time()
    stt = WhisperSTT(v["stt_model"], v["stt_device"], v["stt_compute_type"])
    print(f"[voce] pronto in {time.time() - t0:.1f} s\n")
    return stt


def main() -> int:
    ap = argparse.ArgumentParser(description="SO-101 CareBot V9")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--say", help="frase dell'utente come testo")
    src.add_argument("--wav", type=Path, help="file audio WAV da trascrivere con Whisper")
    src.add_argument("--voice", action="store_true", help="microfono: premi INVIO e parla")
    ap.add_argument("--speak", action="store_true", help="risposte a voce con Piper")
    ap.add_argument("--lang", choices=["it", "en", "fr", "ar"],
                    help="forza la lingua del microfono (es. --lang it); senza: la riconosce Whisper")
    ap.add_argument("--seconds", type=int, help="secondi di registrazione (default dal config)")
    ap.add_argument("--sim", action="store_true",
                    help="V3: bicchiere (YOLOE) e bocca dalla scena MuJoCo di so101_bere_v4")
    ap.add_argument("--no-yolo", action="store_true",
                    help="con --sim: posizioni vere della scena, senza YOLOE (controllo dei calcoli)")
    ap.add_argument("--llm", action="store_true",
                    help="V5: cervello LLM (Google ADK + Ollama). Se Ollama non risponde: regole fisse")
    ap.add_argument("--webcam", action="store_true",
                    help="V4: bocca da mouth_tracking_v1 via UDP (avvialo prima con --udp 127.0.0.1:5005)")
    ap.add_argument("--ik", action="store_true", help="V7: giunti veri con la IK del SO-101 (serve MuJoCo)")
    ap.add_argument("--port", default=None, help="V10: porta del SO-101 (es. /dev/ttyACM0)")
    ap.add_argument("--muovi-robot-vero", action="store_true",
                    help="V10: con --backend lerobot il robot VERO si muove (altrimenti SOLA LETTURA)")
    ap.add_argument("--stadio", choices=["senza_persona", "manichino", "persona"], default=None,
                    help="V10 R16: stadio delle prove sul robot vero")
    ap.add_argument("--backend", choices=["dry_run", "mujoco", "lerobot", "fake_robot"], default=None,
                    help="dry_run (default) oppure mujoco = simulazione fisica LOCALE (attiva anche --ik)")
    ap.add_argument("--video", default="", help="con --backend mujoco: salva il video (es. logs/carebot_v7.mp4)")
    ap.add_argument("--no-stop-keys", action="store_true",
                    help="V9: NON ascoltare la tastiera mentre il braccio si muove (sconsigliato)")
    ap.add_argument("--stop-voice", action="store_true",
                    help="V9: ascolta 'basta'/'stop' dal microfono mentre il braccio si muove (sempre attivo con --voice)")
    ap.add_argument("--viewer", action="store_true", help="con --backend mujoco: finestra 3D di MuJoCo")
    ap.add_argument("--real-time", action="store_true", help="con --backend mujoco: velocità reale")
    ap.add_argument("--verbose", action="store_true", help="mostra i waypoint del dry-run")
    ap.add_argument("--no-log", action="store_true", help="non salvare il log JSONL")
    args = ap.parse_args()

    cfg = load_config()
    speaker = make_speaker(cfg) if (args.speak or args.voice) else None
    client = make_scene_client(cfg, no_yolo=args.no_yolo) if args.sim else None
    if client:
        print(f"[percezione] scena: {cfg['perception']['scene_dir']}  python: {cfg['perception']['python']}\n")
    listener = None
    if args.webcam:
        from vision.mouth_udp import MouthUDPListener
        h = cfg["human_tracking"]
        listener = MouthUDPListener(h["udp_host"], h["udp_port"]).start()
        print(f"[webcam] in ascolto su {h['udp_host']}:{h['udp_port']} "
              f"(mouth_tracking.py --udp {h['udp_host']}:{h['udp_port']})\n")
    backend_name = args.backend or cfg.get("backend", "dry_run")
    if args.video and not args.viewer:
        import os
        os.environ.setdefault("MUJOCO_GL", "egl")   # video senza finestra (come la percezione V3.1)
    if backend_name in ("lerobot", "fake_robot"):                    # V10
        lr = cfg.setdefault("lerobot", {})
        if args.port:
            lr["port"] = args.port
        if args.stadio:
            lr["stage"] = args.stadio
        move = backend_name == "fake_robot" or args.muovi_robot_vero
        if backend_name == "lerobot" and args.muovi_robot_vero:
            print("\n" + "!" * 70)
            print("  ROBOT VERO: il SO-101 SI MUOVERÀ.  stadio:", lr.get("stage", "senza_persona"))
            print("  - mano sull'interruttore dell'alimentazione   - occhiali   - bicchiere di PLASTICA")
            print("  - QUALSIASI TASTO = STOP mentre si muove       - velocità ridotta (time_scale",
                  lr.get("time_scale", 2.0), ")")
            print("!" * 70)
            if input("Scrivi MUOVI per continuare: ").strip() != "MUOVI":
                print("Annullato: nessun movimento.")
                return 0
            if not lr.get("calibrated", False):
                print("La mappa dei giunti NON è calibrata (lerobot.calibrated=false): il robot NON si muoverà.\n"
                      "Prima: python -m backends.leggi_so101 --port ...")
        cfg["_move_real_robot"] = move
        args.ik = True
    kin = None
    if args.ik or backend_name == "mujoco":
        kin = make_kinematics(cfg)
        print(f"[ik] SO-101: {cfg['motion']['scene_xml']}\n")
    backend = make_backend(backend_name, args.verbose, cfg, video=args.video, viewer=args.viewer,
                           real_time=args.real_time)
    if backend_name in ("lerobot", "fake_robot"):
        print(f"[robot] {backend.label}\n[robot] posizione del bicchiere: dalla scena (mettilo nello stesso punto"
              f" sul tavolo vero)\n")
    if backend_name == "mujoco":
        print(f"[mujoco] simulazione LOCALE (nessun robot, nessun cloud)"
              f"{'  video: ' + args.video if args.video else ''}\n")
    bus = build(cfg, log=not args.no_log, verbose=args.verbose, speaker=speaker, scene_client=client,
                mouth_listener=listener, kinematics=kin, backend=backend)

    # ---- V9: STOP DURANTE IL MOVIMENTO ----
    from safety.stop_monitor import KeyboardStop, StopMonitor, VoiceStop
    sources = []
    if not args.no_stop_keys:
        k = KeyboardStop()
        if k.available():
            sources.append(k)
    stop_stt = None
    if args.voice or args.stop_voice:
        from voice.audio import check_tools
        if check_tools():
            print("[stop] microfono non disponibile (manca arecord): stop a voce DISATTIVATO\n")
        else:
            stop_stt = make_stt(cfg)
            sm = cfg["voice"].get("stop_stt_model")
            if sm:
                from voice.stt import resolve_model
                sm = resolve_model(sm, ROOT)
            if sm and sm != cfg["voice"]["stt_model"]:     # V9.0.4: modello più veloce solo per lo stop
                from voice.stt import WhisperSTT
                print(f"[stop] carico Whisper '{sm}' per lo stop a voce ...")
                stop_model = WhisperSTT(sm, cfg["voice"].get("stt_device", "cpu"),
                                        cfg["voice"].get("stt_compute_type", "int8"))
            else:
                stop_model = stop_stt
            sources.append(VoiceStop(stop_model, cfg["voice"], verbose=True))   # stampa cosa sente
    safety = bus.agents["orchestrator"].safety
    bus.agents["execution"].monitor = StopMonitor(safety, backend, sources)
    names = [type(x).__name__ for x in sources]
    print("[stop] mentre il braccio si muove: "
          + ("QUALSIASI TASTO = STOP" if "KeyboardStop" in names else "tastiera NON attiva")
          + (" | voce: 'basta' / 'stop' = STOP" if "VoiceStop" in names else "")
          + ". Poi 'riprendi' per sbloccare.\n")
    if backend_name == "mujoco" and not args.real_time:
        print("[stop] consiglio: aggiungi --real-time, altrimenti la simulazione è più veloce della realtà"
              " e non fai in tempo a premere.\n")

    brain = None
    if args.llm:
        from brain.llm_brain import LLMBrain, ollama_alive
        L = cfg["llm"]
        if ollama_alive(L["ollama_url"]):
            brain = LLMBrain(bus, L["model"], speaker=speaker, ollama_url=L["ollama_url"],
                             think=L.get("think", False))
            print(f"[llm] cervello: {L['model']} (Ollama {L['ollama_url']})\n")
        else:
            print(f"[llm] Ollama non risponde su {L['ollama_url']}: uso le regole fisse (avvia: ollama serve)\n")

    def run(text: str, lang: str | None = None) -> None:
        print(f"Human{f' [{lang}]' if lang else ''}: {text}\n")
        if brain is not None:
            from agents.conversation_agent import guess_lang, match
            reply_lang = lang or guess_lang(text, match(text)[1], cfg["llm"].get("default_lang", "it"))
            try:
                brain.chat(text, reply_lang)
                if brain.tools.calls:
                    print(f"[llm] strumenti usati: {brain.tools.calls}\n")
                return
            except Exception as exc:
                print(f"[llm] errore ({type(exc).__name__}: {exc}): uso le regole fisse\n")
        report = user_says(bus, text, lang)
        print(f"[report] {report.payload}\n")
        if client:
            seen = [m for m in bus.history if m.intent == "object_result" and m.task_id == report.payload.get("task_id")]
            if seen and seen[-1].ok:
                p = seen[-1].payload
                print(f"[percezione] {p.get('source')}: tutti gli oggetti visti = {p.get('all_objects')}")
                if p.get("image"):
                    print(f"[percezione] foto con i riquadri: {p['image']}")
                print()
        if listener:
            mr = [m for m in bus.history if m.intent == "mouth_result" and m.task_id == report.payload.get("task_id")]
            if mr and mr[-1].ok:
                p = mr[-1].payload
                print(f"[webcam] bocca camera {p.get('camera_position_m')} m -> base {p.get('position_m')} m, "
                      f"aperta={p.get('mouth_open')}, affidabilità {p.get('reliability')}, calibrata={p.get('calibrated')}\n")

    def run_audio(wav: Path, stt) -> None:
        v = cfg["voice"]
        tr = stt.transcribe(wav, language=args.lang, allowed=v["languages"],
                            preferred=v.get("preferred_lang"), min_prob=v.get("retry_below_prob", 0.0))
        print(f"[whisper] lingua={tr.lang} (prob {tr.lang_prob}{', rifatta' if tr.retried else ''}), "
              f"qualità {tr.avg_logprob}, rumore {tr.no_speech_prob}, audio {tr.seconds} s")
        if not tr.text:
            print("[whisper] non ho sentito niente.\n")
            return
        v = cfg["voice"]
        if tr.no_speech_prob > v.get("noise_max_no_speech", 0.6) or tr.avg_logprob < v.get("noise_min_avg_logprob", -1.0):
            print(f"[whisper] audio poco chiaro ('{tr.text}'): ripeti, per favore.\n")
            return
        sure = args.lang or tr.retried or tr.lang_prob >= v["min_lang_prob"]
        lang = tr.lang if sure else None
        run(tr.text, lang)

    if args.say:
        run(args.say)
    elif args.wav:
        run_audio(args.wav, make_stt(cfg))
    elif args.voice:
        from voice.audio import check_tools, record_wav
        missing = check_tools()
        if missing:
            print(f"Mancano: {missing}. Installa con: sudo apt install alsa-utils")
            return 1
        stt = stop_stt or make_stt(cfg)
        secs = args.seconds or cfg["voice"]["record_seconds"]
        wav = ROOT / "logs" / "last_input.wav"
        print(f"Premi INVIO e parla per {secs} secondi. 's'+INVIO = STOP, 'r'+INVIO = riprendi, 'exit' = esci.\n")
        while True:
            try:
                cmd = input("[INVIO = registra] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if cmd in {"exit", "quit", "esci"}:
                break
            if cmd in {"s", "stop"}:            # ARRESTO D'EMERGENZA da tastiera: s + INVIO
                run("stop")
                continue
            if cmd in {"r", "riprendi"}:        # sblocco da tastiera: r + INVIO
                run("riprendi")
                continue
            print("🎙️  Sto ascoltando...")
            record_wav(wav, secs, cfg["voice"]["mic_device"])
            run_audio(wav, stt)
    else:
        print("CareBot V10.0.1 — scrivi una richiesta, 'exit' per uscire.\n")
        while True:
            try:
                text = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if text.lower() in {"exit", "quit", "esci"}:
                break
            if text:
                run(text)
    if listener:
        listener.stop()
    if hasattr(backend, "close"):
        out = backend.close()
        if out:
            print(f"[robot] {out}" if backend_name in ("lerobot", "fake_robot") else f"[mujoco] video: {out}")
        rep = getattr(backend, "report", None) or {}
        si = getattr(backend, "stop_info", None)
        if si and "drift_after_stop_mm" in si:
            print(f"[stop] fermato a t={si['sim_t']} s: la pinza si è spostata ancora di {si['drift_after_stop_mm']} mm,"
                  f" bicchiere inclinato {si['glass_tilt_deg']} gradi"
                  + (f", ancora in mano ({si['glass_in_gripper_mm']} mm)" if si.get("glass_in_gripper_mm") is not None else ""))
        if rep.get("glass_back_on_table"):
            g = rep["glass_back_on_table"]
            print(f"[mujoco] bicchiere rimesso sul tavolo a {g['offset_xy_mm']} mm dal punto di partenza")
        if hasattr(backend, "drink_summary"):
            ds = backend.drink_summary()
            print(f"[acqua] livello {ds['level_start_mm']} -> {ds['level_end_mm']} mm, bevuti {ds['ml']} ml "
                  f"({ds['sips_reached_lip']}/{ds['sips_done']} sorsi arrivati al labbro)")
            for x in ds["sips"]:
                print(f"[acqua] sorso {x['sip']}: inclinato {x['tilt_deg']} gradi (minimo {x['min_tilt_deg']}),"
                      f" {x['ml']} ml")
        for k in sorted(x for x in rep if x.endswith("_hold")):
            r = rep[k]
            print(f"[mujoco] {k}: inclinato {r['tilt_deg']} gradi, bordo-labbro {r['rim_to_lip_mm']} mm,"
                  f" labbro spinto {r['lip_mm']} mm, faccia {r['face']}")
    if bus.log_path:
        print(f"Log salvato in: {bus.log_path}")
    return 0


if __name__ == "__main__":
    import os
    code = main()
    sys.stdout.flush()
    # uscita immediata: evita il crash (segfault) di OpenGL/finestra MuJoCo alla chiusura di Python
    os._exit(code or 0)
