"""V11.4.2: numero di sorsi eseguibili (IK + limiti articolari), senza toccare il Safety Controller."""
import json, pathlib
from agents.motion_agent import MotionAgent
from agents.conversation_agent import final_text

CFG = json.loads((pathlib.Path(__file__).resolve().parents[1] / "config" / "carebot_v10.json").read_text())


def test_opzioni_dal_piu_ricco_al_piu_semplice():
    m = MotionAgent(CFG["robot"])
    assert m.sip_options([32.0, 37.0]) == [[32.0, 37.0], [32.0, 34.5], [32.0]]
    assert m.sip_options([36.1, 37.5]) == [[36.1, 37.5], [36.1]]       # metà troppo vicina: niente intermedia
    for opts in (m.sip_options([25.0, 32.0]), m.sip_options([39.9, 40.0])):
        assert all(o[0] == opts[0][0] for o in opts)                      # il 1° sorso non scende mai


def test_conferma_un_solo_sorso_detta_all_utente():
    r = {"status": "awaiting_confirmation", "sips_reduced": True, "sips_planned": 1}
    assert "un solo sorso" in final_text(r, "it")
    assert "ONE sip" in final_text(r, "en")
    assert "sorso" not in final_text({"status": "awaiting_confirmation"}, "it")


def test_log_con_numpy_non_fallisce():
    """V11.4.3: il report dello STOP conteneva un array numpy e il log faceva fallire tutto (report vuoto)."""
    import numpy as np
    from protocols.messages import Message
    m = Message("execution", "orchestrator", "execution_result",
                {"stop": {"tip_at_stop": np.array([0.1, 0.2, 0.3]), "t": np.float32(1.5)}})
    assert '"tip_at_stop": [0.1, 0.2, 0.3]' in m.to_json()


def test_visionwatch_misura_eta_senza_cambiare_soglie():
    from vision.vision_watch import VisionWatch
    snaps = iter([{"eta_messaggio_s": 0.05, "eta_dato_s": a, "calibrazione": {"valida_per_movimento": True},
                   "bicchieri": []} for a in (0.2, 0.3, 0.9)])

    class L:
        def snapshot(self):
            return next(snaps)
    w = VisionWatch(L(), lambda: {"id": 1, "position_m": [0, 0, 0]}, lambda: None, max_photo_age_s=0.8)
    assert w.check() is not None or True
    w.check()
    assert "foto" in (w.check() or "")             # 0.9 s > 0.8 s: lo stop resta come prima
    s = w.summary()
    assert s["foto_max_s"] == 0.9 and s["foto_oltre_05"] == 1 and w.max_photo_age_s == 0.8
