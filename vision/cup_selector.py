"""Selezione del bicchiere (V11) — logica pura, senza camera e senza robot (facile da testare).

Ingresso: la fotografia dei bicchieri del CupsUDPListener (posizione_bicchiere_v3) + cosa vuole la persona.
Uscita: un dizionario con "esito":
  - "selezionato"      -> UN solo candidato valido (poi serve comunque il "sì" della persona: R9)
  - "chiedi_conferma"  -> più candidati, oppure contenuto incerto: la persona deve scegliere
  - "rifiuto"          -> niente da scegliere, oppure dati non affidabili (mai indovinare)

Regole:
  * Il colore NON prova che bevanda è: si parla di "liquido trasparente" / "liquido scuro" CANDIDATO.
  * Un bicchiere vuoto non viene MAI scelto.
  * Dati vecchi, calibrazione ArUco non valida o camera appena spostata -> rifiuto.
  * Bicchiere perso (non visto da troppo), senza coordinate o fuori dal tavolo -> escluso.
  * Z: non c'è (una sola camera): resta dichiarata NON valida, mai inventata.
"""
from __future__ import annotations

import re

TRASPARENTE, SCURO = "liquido_trasparente", "liquido_scuro"

PAROLE = {
    TRASPARENTE: ["acqua", "water", "eau", "ماء", "الماء", "مويه", "maa"],
    SCURO: ["caffè", "caffe", "caffé", "caffèlatte", "coffee", "café", "cafe", "قهوة", "tè", "thé", "tea",
            "شاي", "cola", "coca"],
}

NOMI = {TRASPARENTE: "liquido trasparente (forse acqua)", SCURO: "liquido scuro (forse caffè, tè o cola)",
        "altro_liquido": "altro liquido", "vuoto": "vuoto", "incerto": "contenuto incerto"}

DEFAULT = {
    "max_eta_messaggio_s": 1.0,      # se la camera non manda da più di così: dati obsoleti
    "max_eta_foto_s": None,          # V11.2: età massima della FOTO, da decidere con tools/misura_latenza.py
    "max_eta_bicchiere_s": 1.5,      # bicchiere non visto da più di così: perso
    "min_visto_s": 1.0,              # bicchiere appena comparso: aspetta che si stabilizzi
    "min_confidenza": 0.4,           # confidenza YOLO del bicchiere
    "margine_tavolo_cm": 5.0,        # fuori dal rettangolo dei marker (+ margine) = fuori workspace
    "bevande_movimento": [TRASPARENTE],   # per ora il robot porterà alla bocca solo il trasparente
}


def info_age(snap: dict) -> float:
    """Età misurata dell'informazione: dalla FOTO se la camera lo dice (posizione_bicchiere_v3.1, include
    l'elaborazione), altrimenti dall'arrivo del messaggio."""
    if snap.get("eta_dato_s") is not None:
        return max(snap.get("eta_messaggio_s", 0.0), snap["eta_dato_s"])
    return snap.get("eta_messaggio_s", 0.0)


def stale(snap: dict, max_msg_s: float, max_foto_s) -> str | None:
    """V11.2: dati obsoleti? Due controlli separati:
      - arrivo del messaggio (comunicazione persa / camera ferma): sempre;
      - età della FOTO: solo quando max_foto_s è stato DECISO dalle misure (tools/misura_latenza.py).
        Finché è None l'età della foto viene solo registrata (le soglie non si alzano alla cieca)."""
    if snap["eta_messaggio_s"] > max_msg_s:
        return f"dati della camera vecchi di {snap['eta_messaggio_s']:.1f} s (camera ferma o comunicazione persa)"
    if max_foto_s is not None and snap.get("eta_dato_s") is not None and snap["eta_dato_s"] > max_foto_s:
        return f"foto della camera vecchia di {snap['eta_dato_s']:.1f} s (limite misurato {max_foto_s:.1f} s)"
    return None


def parole(text: str) -> list[str]:
    return re.findall(r"[\w\u0600-\u06FFèéàùòì]+", text.lower().replace("’", "'"))   # d'acqua -> d, acqua


def richiesta_bevanda(text: str) -> str | None:
    """'voglio bere acqua' -> trasparente, 'voglio un caffè' -> scuro, 'voglio bere' -> None (da chiedere)."""
    w = set(parole(text))
    trovati = [k for k, lista in PAROLE.items() if w & set(lista)]
    return trovati[0] if len(trovati) == 1 else None


def scegli_id(text: str) -> int | None:
    """'il numero 3', '#3', 'il 3' -> 3."""
    m = re.search(r"#?\b(\d{1,3})\b", text)
    if m:
        return int(m.group(1))
    numeri = {"uno": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "one": 1, "two": 2, "three": 3,
              "un": 1, "deux": 2, "trois": 3}
    for p in parole(text):
        if p in numeri:
            return numeri[p]
    return None


def descrivi(c: dict) -> str:
    pos = f"X={c['X_cm']:.1f} Y={c['Y_cm']:.1f} cm" if c.get("X_cm") is not None else "posizione sconosciuta"
    liv = f", livello {c['livello']}%" if c.get("livello") is not None else ""
    return f"#{c.get('id')} {NOMI.get(c.get('contenuto'), c.get('contenuto'))} ({pos}{liv})"


def controlla_bicchiere(c: dict, cal: dict, cfg: dict) -> str | None:
    """None se il bicchiere è utilizzabile, altrimenti il motivo (codice)."""
    if c.get("eta_s", 0) > cfg["max_eta_bicchiere_s"]:
        return "bicchiere_perso"
    if c.get("X_cm") is None or c.get("Y_cm") is None:
        return "coordinate_mancanti"
    w, d = (cal.get("misure_cm") or [None, None])[:2]
    m = cfg["margine_tavolo_cm"]
    if w is not None and d is not None and not (-m <= c["X_cm"] <= w + m and -m <= c["Y_cm"] <= d + m):
        return "fuori_workspace"
    if c.get("confidenza") is not None and c["confidenza"] < cfg["min_confidenza"]:
        return "confidenza_bassa"
    if c.get("visto_da_s") is not None and c["visto_da_s"] < cfg["min_visto_s"]:
        return "appena_comparso"
    return None


def seleziona(snap: dict | None, voluto: str | None, cfg: dict | None = None, scelto_id: int | None = None) -> dict:
    cfg = {**DEFAULT, **(cfg or {})}
    out = {"esito": "rifiuto", "voluto": voluto, "bicchiere": None, "candidati": [], "esclusi": [],
           "codice": "", "motivo": "", "z_valida": False, "movimento_permesso": False}

    # 1) dati della camera
    if snap is None:
        return {**out, "codice": "nessun_dato", "motivo": "nessun dato dalla camera (posizione_bicchiere_v3 è avviato con --udp?)"}
    why = stale(snap, cfg["max_eta_messaggio_s"], cfg.get("max_eta_foto_s"))
    if why:
        return {**out, "codice": "dati_obsoleti", "motivo": why}

    # 2) calibrazione ArUco
    cal = snap.get("calibrazione") or {}
    out["calibrazione"] = cal.get("stato")
    if not cal.get("valida_per_movimento"):
        if cal.get("camera_spostata"):
            why = f"la camera si è spostata ({cal.get('spostamento_marker_px')} px): calibrazione da verificare"
        elif cal.get("stato") == "vecchia":
            why = f"marker ArUco non visti ora (visti: {cal.get('marker_visti')}): non uso la vecchia calibrazione"
        else:
            why = f"calibrazione ArUco {cal.get('stato', 'assente')}"
        return {**out, "codice": "calibrazione_non_valida", "motivo": why}

    # 3) bicchieri utilizzabili
    validi = []
    for c in snap.get("bicchieri", []):
        why = controlla_bicchiere(c, cal, cfg)
        if why:
            out["esclusi"].append({"id": c.get("id"), "motivo": why})
        else:
            validi.append(c)
    pieni = [c for c in validi if c.get("contenuto") in (TRASPARENTE, SCURO, "altro_liquido")]
    incerti = [c for c in validi if c.get("contenuto") == "incerto"]

    # 3b) la persona ha scelto un numero
    if scelto_id is not None:
        c = next((c for c in validi if c.get("id") == scelto_id), None)
        if c is None:
            gone = next((e for e in out["esclusi"] if e["id"] == scelto_id), None)
            return {**out, "codice": gone["motivo"] if gone else "bicchiere_perso",
                    "motivo": f"il bicchiere #{scelto_id} non è utilizzabile adesso"
                              + (f" ({gone['motivo']})" if gone else " (non lo vedo)")}
        if c.get("contenuto") == "vuoto":
            return {**out, "codice": "vuoto", "motivo": f"il bicchiere #{scelto_id} è vuoto"}
        if c.get("contenuto") not in (TRASPARENTE, SCURO, "altro_liquido"):
            return {**out, "esito": "chiedi_conferma", "codice": "incerto", "candidati": [c],
                    "motivo": f"il contenuto del bicchiere #{scelto_id} è incerto"}
        return _uno(out, c, cfg)

    # 4) candidati
    cand = pieni if voluto is None else [c for c in pieni if c.get("contenuto") == voluto]
    if len(cand) == 1 and voluto is not None:
        return {**_uno(out, cand[0], cfg), "incerti": [x.get("id") for x in incerti]}
    if len(cand) >= 1:
        cosa = "bevanda" if voluto is None else NOMI[voluto]
        return {**out, "esito": "chiedi_conferma", "codice": "piu_candidati" if len(cand) > 1 else "quale_bevanda",
                "candidati": cand,
                "motivo": (f"ci sono {len(cand)} bicchieri con {cosa}: quale vuoi? (di' il numero)" if len(cand) > 1
                           else f"vedo {descrivi(cand[0])}: è questo che vuoi?")}
    if incerti:
        return {**out, "esito": "chiedi_conferma", "codice": "incerto", "candidati": incerti,
                "motivo": "non sono sicuro del contenuto: "
                          + "; ".join(descrivi(c) for c in incerti) + ". Quale vuoi? (di' il numero)"}
    vuoti = [c for c in validi if c.get("contenuto") == "vuoto"]
    altri = [descrivi(c) for c in pieni]
    why = ("nessun bicchiere con " + (NOMI[voluto] if voluto else "liquido")
           + (f" (vedo: {'; '.join(altri)})" if altri else "")
           + (f"; vuoti: {', '.join('#' + str(c['id']) for c in vuoti)}" if vuoti else ""))
    return {**out, "codice": "nessun_candidato", "motivo": why}


def _uno(out: dict, c: dict, cfg: dict) -> dict:
    ok_move = c.get("contenuto") in cfg["bevande_movimento"]
    note = "" if ok_move else " Per ora il robot NON porta alla bocca questo tipo di liquido (potrebbe essere caldo)."
    return {**out, "esito": "selezionato", "codice": "ok", "bicchiere": c, "candidati": [c],
            "movimento_permesso": ok_move,
            "motivo": f"scelto {descrivi(c)}. Il colore non dice con certezza che bevanda è: confermi?" + note}
