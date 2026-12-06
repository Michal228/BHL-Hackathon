"""SEDNO: node simulator. Type an emergency call, watch the agents work, see the result.

Run:  .venv/bin/streamlit run sedno/node/symulator.py

Uses the real pipeline (sedno.agents.shrink.skroc) on the real local model. Each agent step is
shown live as it starts and ends; afterwards: the short text, fact table, variants, a timeline of
who worked when, and the §5.1 card. The last run is saved and can be replayed without the LLM.
"""
from __future__ import annotations

import asyncio
import json
import queue
import sys
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path

import httpx
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sedno.agents.shrink import WARIANTY, WynikSkrotu, skroc, uzupelnij  # noqa: E402
from sedno.common import stats  # noqa: E402
from sedno.common.llm import ROOT, VAR, config  # noqa: E402
from sedno.common.models import Typ, Wiadomosc  # noqa: E402
from sedno.node.acp_server import encode_packet  # noqa: E402

LAST_RUN = VAR / "node" / "symulator_ostatni.json"
FIXTURES = ROOT / "tests" / "fixtures" / "wezwania.jsonl"

# One lane per agent. Colours: first four slots of the dataviz reference palette, fixed order.
AGENCI = {
    "tlumacz": {"nazwa": "Tłumacz PL→EN", "ikona": ":material/translate:", "kolor": "#6a4ce2"},
    "skracacz": {"nazwa": "Skracacz", "ikona": ":material/content_cut:", "kolor": "#257de0"},
    "fakty": {"nazwa": "Weryfikator: fakty", "ikona": ":material/checklist:", "kolor": "#f47230"},
    "porownanie": {"nazwa": "Weryfikator: porównanie", "ikona": ":material/compare_arrows:", "kolor": "#00b894"},
    "wybor": {"nazwa": "Wybór wariantu", "ikona": ":material/rule:", "kolor": "#f2a600"},
}
OCENA_ZNAK = {"zachowany": "✓", "zmieniony": "≠", "brak": "✗"}

st.set_page_config(page_title="SEDNO · symulator węzła", page_icon=":material/cell_tower:", layout="wide")


# --- helpers ----------------------------------------------------------------------------------

def sek(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") + " s"


@st.cache_data(ttl=10, show_spinner=False)
def ollama_status() -> tuple[bool, list[str]]:
    try:
        tags = httpx.get(config()["ollama"].rstrip("/") + "/api/tags", timeout=2).json()
        return True, [m["name"] for m in tags.get("models", [])]
    except Exception:
        return False, []


@st.cache_data(show_spinner=False)
def przyklady() -> dict[str, str]:
    out = {}
    for line in FIXTURES.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[" ".join(r["tekst"].split()[:5]) + "…"] = r["tekst"]
    return out


def etykieta(ev: dict, koniec: bool) -> str:
    a = AGENCI.get(ev["krok"], {"nazwa": ev["krok"], "ikona": ":material/bolt:"})
    runda = f" · runda {ev['runda']}" if ev.get("runda", 1) and ev.get("runda", 1) > 1 else ""
    label = f"{a['ikona']} {a['nazwa']}{runda}"
    if not koniec:
        return f":shimmer[{a['nazwa']}{runda} pracuje…]"
    if ev.get("faza") == "blad":
        return f"{label} · błąd"
    k = ev["krok"]
    if k == "skracacz":
        label += f" → {len(ev.get('warianty', {}))} warianty"
    elif k == "fakty":
        label += f" → {len(ev.get('fakty', []))} faktów"
    elif k == "porownanie":
        v = ev.get("werdykty", {})
        label += " → " + ", ".join(f"{n} {'✓' if x['przechodzi'] else '✗'}" for n, x in v.items())
    elif k == "wybor":
        label += f" → {ev.get('wariant')}"
    start = ev.get("t_start")
    okno = f"{sek(start)} → {sek(ev['t'])}" if start is not None else sek(ev["t"])
    return label + f" · {okno}"


def szczegoly(ev: dict) -> str:
    k = ev["krok"]
    if ev.get("faza") == "blad":
        return f"Błąd LLM: `{ev.get('blad')}`. Wysyłam oryginał (nic nie ginie)."
    if k == "tlumacz":
        return f"EN: {ev.get('tekst_en', '')}"
    if k == "skracacz":
        lines = [f"- **{n}** ({len(t.split())} słów): {t}" for n, t in ev.get("warianty", {}).items()]
        if ev.get("braki"):
            lines.insert(0, "Poprawki z poprzedniej rundy: " + "; ".join(ev["braki"]))
        return "\n".join(lines)
    if k == "fakty":
        txt = "\n".join(f"{i}. {f}" for i, f in enumerate(ev.get("fakty", []), 1))
        if ev.get("prywatne"):
            txt += "\n\nSzum, do usunięcia: " + "; ".join(ev["prywatne"])
        if ev.get("dopytaj"):
            txt += "\n\nDo dopytania: " + " ".join(ev["dopytaj"])
        return txt
    if k == "porownanie":
        return "\n".join(
            f"- **{n}** ✓ wszystkie fakty, nic nie dodano" if v["przechodzi"]
            else f"- **{n}** ✗ " + "; ".join(v["problemy"])
            for n, v in ev.get("werdykty", {}).items()
        )
    if k == "wybor":
        if ev.get("wariant") == "oryginal":
            return f"Wysyłam oryginał: {ev.get('powod', 'żaden skrót nie przeszedł')}."
        return f"Najkrótszy wariant, który przeszedł: **{ev['wariant']}**"
    return ""


def odcinki(events: list[dict]) -> list[dict]:
    """Start/end time of every agent step, from the event stream."""
    open_, out = {}, []
    for ev in events:
        key = (ev["krok"], ev.get("runda", 1))
        if ev.get("faza") == "start":
            open_[key] = ev["t"]
        else:
            start = open_.pop(key, ev["t"])
            out.append({"krok": ev["krok"], "runda": ev.get("runda", 1), "start": start, "koniec": ev["t"]})
    return out


# --- running the real pipeline in a worker thread -----------------------------------------------

def uruchom(tekst: str, q: queue.Queue) -> None:
    t0 = time.perf_counter()

    def on_event(ev: dict) -> None:
        q.put(("ev", {**ev, "t": time.perf_counter() - t0}))

    try:
        q.put(("wynik", asyncio.run(skroc(tekst, on_event=on_event))))
    except Exception as e:  # shown in the UI, never a traceback
        q.put(("blad", repr(e)))


def przebieg_na_zywo(tekst: str) -> dict | None:
    q: queue.Queue = queue.Queue()
    threading.Thread(target=uruchom, args=(tekst, q), daemon=True).start()
    events: list[dict] = []
    kroki: dict[tuple, object] = {}
    starty: dict[tuple, float] = {}
    with st.status(":shimmer[Agenci pracują]", type="compact", expanded=True) as box:
        while True:
            kind, data = q.get()
            if kind == "ev":
                key = (data["krok"], data.get("runda", 1))
                if data.get("faza") == "start":
                    starty[key] = data["t"]
                else:
                    data["t_start"] = starty.pop(key, data["t"])
                events.append(data)
                if data.get("faza") == "start":
                    kroki[key] = box.status(etykieta(data, False), type="default", state="running")
                else:
                    step = kroki.pop(key, None) or box.status("", type="default")
                    step.markdown(szczegoly(data))
                    step.update(label=etykieta(data, True),
                                state="error" if data.get("faza") == "blad" else "complete")
            elif kind == "wynik":
                w: WynikSkrotu = data
                box.update(label=f"Agenci skończyli w {sek(w.czasy.get('razem', 0))}", state="complete",
                           expanded=False)
                return {"id": uuid.uuid4().hex, "tekst": tekst, "wynik": asdict(w), "events": events}
            else:
                box.update(label="Przebieg przerwany", state="error")
                st.error(f"Nie udało się: {data}", title="Błąd przebiegu")
                return None


# --- rendering a finished run -----------------------------------------------------------------

def kroki_z_historii(msg: dict) -> None:
    w = msg["wynik"]
    with st.status(f"Agenci skończyli w {sek(w['czasy'].get('razem', 0))}", type="compact", state="complete"):
        for ev in msg["events"]:
            if ev.get("faza") == "start":
                continue
            with st.status(etykieta(ev, True), type="default",
                           state="error" if ev.get("faza") == "blad" else "complete"):
                st.markdown(szczegoly(ev))


def os_czasu(msg: dict) -> None:
    spans = odcinki(msg["events"])
    if not spans:
        st.caption("Brak kroków do pokazania.")
        return
    lanes = [AGENCI[k]["nazwa"] for k in AGENCI if any(s["krok"] == k for s in spans)]
    end = max(s["koniec"] for s in spans)
    data = []
    for s in spans:
        a = AGENCI.get(s["krok"], {"nazwa": s["krok"], "kolor": "#666666"})
        # instant steps (code, not LLM) still get a visible sliver
        stop = max(s["koniec"], s["start"] + end * 0.006)
        runda = f" (runda {s['runda']})" if s["runda"] > 1 else ""
        data.append({
            "name": f"{a['nazwa']}{runda}: {sek(s['start'])} → {sek(s['koniec'])}",
            "coords": [[s["start"], a["nazwa"]], [stop, a["nazwa"]]],
            "lineStyle": {"color": a["kolor"]},
        })
    st.echarts_chart(
        {
            "tooltip": {"formatter": "{b}"},
            "grid": {"left": 170, "right": 24, "top": 16, "bottom": 36},
            "xAxis": {"type": "value", "min": 0, "max": round(end * 1.02, 2), "name": "s",
                      "nameLocation": "end"},
            "yAxis": {"type": "category", "data": lanes[::-1]},
            "series": [{
                "type": "lines", "coordinateSystem": "cartesian2d",
                "lineStyle": {"width": 18, "opacity": 1, "cap": "round"},
                "data": data,
            }],
        },
        height=60 + 44 * len(lanes),
        alt="Kto i kiedy pracował: Skracacz i Weryfikator-fakty równolegle, potem porównanie i wybór",
        key=f"czas_{msg['id']}",
    )
    st.caption("Skracacz i Weryfikator-fakty startują równocześnie; Weryfikator nie widzi skrótów, "
               "gdy wypisuje fakty.")


def wynik(msg: dict) -> None:
    w = WynikSkrotu(**msg["wynik"])
    m = Wiadomosc(typ=Typ.ZGL, wezel=1, nr=0, tekst=w.skrot, oryginal=w.wariant == "oryginal")
    pakiet, kodek = encode_packet(m)
    s = stats.staty(w, pakiet)

    ev_fakty = next((e for e in msg["events"] if e["krok"] == "fakty" and e.get("faza") == "koniec"), {})
    dopytaj = ev_fakty.get("dopytaj") or []
    brakuje = [] if msg.get("wymuszone") else (ev_fakty.get("brakuje") or [])
    if brakuje:
        pytanie = next((q for q in dopytaj if any(x in q.lower() for x in ("adres", "gdzie", "miejsc"))),
                       "Gdzie dokładnie jesteście?")
        st.error(f"Brakuje adresu (miejsca zdarzenia). Zapytaj zgłaszającego: **{pytanie}**",
                 title="Nie można wysłać", icon=":material/block:")
        with st.form(key=f"uzupelnij_{msg['id']}", border=True):
            odp = st.text_input("Odpowiedź zgłaszającego", placeholder="np. Hoża 8, drugie piętro")
            with st.container(horizontal=True):
                ok = st.form_submit_button("Uzupełnij i przelicz", icon=":material/refresh:", type="primary")
                bez = st.form_submit_button("Wyślij bez adresu", icon=":material/warning:",
                                            help="Tylko gdy zgłaszający naprawdę nie zna miejsca")
        if ok and odp.strip():
            st.session_state["do_przeliczenia"] = (uzupelnij(msg["tekst"], {"adres": odp}), False)
            st.rerun()
        elif ok:
            st.warning("Wpisz odpowiedź zgłaszającego.")
        if bez:
            st.session_state["do_przeliczenia"] = (
                uzupelnij(msg["tekst"], {"adres": "nieznany, zgłaszający nie zna miejsca"}), True)
            st.rerun()
    else:
        st.success("Gotowe do wysłania" + (" (operator wymusił wysyłkę bez adresu)" if msg.get("wymuszone") else ""),
                   icon=":material/check_circle:")
        if dopytaj:
            st.info("\n".join(f"- {q}" for q in dopytaj), title="Dopytaj zgłaszającego", icon=":material/help:")
    if w.wariant == "oryginal":
        st.warning("Żaden skrót nie zachował wszystkich faktów, więc wysyłamy oryginał (nic nie ginie).",
                   title="Wysyłka oryginału", icon=":material/shield:")
    st.markdown(f"#### {w.skrot}")
    st.badge(f"wariant: {w.wariant}", icon=":material/content_cut:", color="blue")
    st.badge(f"runda {w.runda}", icon=":material/replay:", color="gray")

    with st.container(horizontal=True):
        st.metric("Słowa", f"{s['oryginal']['slowa']} → {s['skrot']['slowa']}",
                  f"{s['skrot']['redukcja_slow_pct']}%", delta_color="inverse", border=True)
        st.metric("Zgodność faktów", f"{s['zgodnosc']['zachowane']}/{s['zgodnosc']['fakty']}",
                  border=True)
        st.metric("Pakiet", f"{s['pakiet']['bajty']} B", f"{s['pakiet']['redukcja_vs_utf8_pct']}% vs UTF-8",
                  delta_color="inverse", border=True)
        st.metric("LoRa SF12", sek(s["lora"]["s_sedno"]), f"zamiast {sek(s['lora']['s_utf8'])}",
                  delta_color="off", border=True)
        st.metric("Czas agentów", sek(w.czasy.get("razem", 0)), border=True)
    if "atrapa" in kodek:
        st.caption(f"Pakiet: {kodek}. Kodek arytmetyczny nie zadziałał, więc bajty są zawyżone.")
    else:
        st.caption("Pakiet: kodek arytmetyczny od A (model z config.yaml).")

    fakty_tab, warianty_tab, czas_tab, karta_tab = st.tabs(
        [":material/checklist: Fakty", ":material/content_cut: Warianty", ":material/timeline: Oś czasu",
         ":material/receipt_long: Karta"])
    with fakty_tab:
        key = w.wariant if w.runda <= 1 else f"{w.wariant}_r{w.runda}"
        oceny = {o["fakt"]: o for o in w.oceny.get(key, [])}
        rows = []
        for f in w.fakty:
            o = oceny.get(f, {"ocena": "zachowany" if w.wariant == "oryginal" else "brak", "fragment": ""})
            rows.append({"": OCENA_ZNAK[o["ocena"]], "fakt z oryginału": f,
                         "fragment skrótu": o["fragment"] or ("(cały oryginał)" if w.wariant == "oryginal" else "—"),
                         "ocena": o["ocena"]})
        st.dataframe(pd.DataFrame(rows), hide_index=True,
                     alt=f"Fakty z oryginału i ich cytaty w skrócie: {s['zgodnosc']['zachowane']} z "
                         f"{s['zgodnosc']['fakty']} zachowanych")
    with warianty_tab:
        rows = []
        for key, oc in w.oceny.items():
            nazwa, _, r = key.partition("_r")
            tekst = next((e["warianty"].get(nazwa) for e in reversed(msg["events"])
                          if e["krok"] == "skracacz" and e.get("faza") == "koniec"
                          and e.get("runda", 1) == (int(r) if r else 1) and "warianty" in e), "")
            rows.append({
                "wariant": key, "słowa": len(tekst.split()) if tekst else None, "tekst": tekst,
                "werdykt": "✓ wysłany" if key == (w.wariant if w.runda <= 1 else f"{w.wariant}_r{w.runda}")
                else ("✗" if key in w.odrzucone else "✓"),
                "problemy": "; ".join(w.odrzucone.get(key, [])),
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True,
                     column_config={"tekst": st.column_config.TextColumn(width="large"),
                                    "problemy": st.column_config.TextColumn(width="large")},
                     alt="Wszystkie warianty skrótu z werdyktem Weryfikatora")
    with czas_tab:
        os_czasu(msg)
    with karta_tab:
        st.code(stats.karta(s), language=None)


def pokaz(msg: dict) -> None:
    with st.chat_message("user", avatar=":material/emergency:"):
        st.markdown(msg["tekst"])
    with st.chat_message("assistant", avatar=":material/cell_tower:"):
        kroki_z_historii(msg)
        wynik(msg)


# --- page -------------------------------------------------------------------------------------

msgs: list[dict] = st.session_state.setdefault("przebiegi", [])

with st.sidebar:
    st.header("SEDNO · węzeł")
    ok, modele = ollama_status()
    model = config()["model"]
    if ok and model in modele:
        st.success(f"Ollama działa, model `{model}`", icon=":material/check_circle:")
    elif ok:
        st.warning(f"Ollama działa, ale brak modelu `{model}`", icon=":material/warning:")
    else:
        st.error("Ollama nie odpowiada: skróty nie powstaną, poleci oryginał", icon=":material/error:")
    st.caption("Wszystko lokalnie, bez internetu.")
    if st.button("Wczytaj ostatni przebieg", icon=":material/history:", width="stretch", key="wczytaj",
                 disabled=not LAST_RUN.exists(), help="Odtwarza zapisany przebieg bez LLM"):
        msgs.append({**json.loads(LAST_RUN.read_text(encoding="utf-8")), "id": uuid.uuid4().hex})
    if st.button("Wyczyść", icon=":material/delete_sweep:", width="stretch", disabled=not msgs, key="wyczysc"):
        msgs.clear()
        st.rerun()

st.title("Symulator węzła SEDNO")
st.caption("Wpisz chaotyczne wezwanie. Skracacz i Weryfikator skrócą je do stylu telegraficznego, "
           "sprawdzą, czy nie zgubiono żadnego faktu, i pokażą, kto i kiedy pracował.")

for msg in msgs:
    pokaz(msg)

wymuszone = False
if pending := st.session_state.pop("do_przeliczenia", None):
    prompt_pending, wymuszone = pending
else:
    prompt_pending = None
prompt = st.chat_input("Treść wezwania, np. „pomocy na Tamce 12 autobus wjechał do wody…”", submit_mode="disable",
                       key="wezwanie")
prompt = prompt or prompt_pending
if not msgs:
    slot = st.empty()
    picked = slot.pills("Przykładowe wezwania", list(przyklady()), key="przyklad")
    if picked:
        prompt = przyklady()[picked]
    if prompt:
        slot.empty()

if prompt:
    with st.chat_message("user", avatar=":material/emergency:"):
        st.markdown(prompt)
    with st.chat_message("assistant", avatar=":material/cell_tower:"):
        run = przebieg_na_zywo(prompt)
        if run:
            run["wymuszone"] = wymuszone
            wynik(run)
    if run:
        msgs.append(run)
        LAST_RUN.parent.mkdir(parents=True, exist_ok=True)
        LAST_RUN.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
