"""SEDNO for the jury: the caller's phone, the agents at work, the operator. One screen, real pipeline.

Run:  .venv/bin/streamlit run app/sala.py

Left: the caller's phone (no GSM, LoRa only). Middle: the agents' timeline, the numbers and a LoRa race
against plain text. Right: the single operator. Everything goes through the same code as the
JetBrains Air agents: Skracacz + Weryfikator, codec, link, HQ database and the Operator agent.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import replace
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SEDNO_OLLAMA", "http://127.0.0.1:8093")

from sedno.agents.operator import OperatorAgent  # noqa: E402
from sedno.agents.shrink import WynikSkrotu, skroc, slowa, uzupelnij  # noqa: E402
from sedno.common import codec, stats  # noqa: E402
from sedno.common.llm import LLMError  # noqa: E402
from sedno.common.models import Sluzba, Typ, Wiadomosc  # noqa: E402
from sedno.hq.db import Database  # noqa: E402
from sedno.hq.models import Priority, Role  # noqa: E402
from sedno.hq.presentation import board_context, board_text, queue_text  # noqa: E402
from sedno.hq.rozmowa import policz, rozpoznaj  # noqa: E402
from sedno.hq.service import Headquarters  # noqa: E402
from sedno.link.api import MemoryLink  # noqa: E402
from sedno.node.acp_server import wczytaj_model_ac  # noqa: E402
from sedno.node.audio_api import start_embedded  # noqa: E402
from sedno.node.local_ollama import ensure_local_ollama  # noqa: E402
from sedno.node.whisper_model import ModelDownloadError  # noqa: E402

st.set_page_config(page_title="SEDNO · 112 bez zasięgu", page_icon=":material/sos:", layout="wide",
                   initial_sidebar_state="collapsed")


@st.cache_resource
def local_services() -> tuple[str | None, str | None]:
    audio_error = None
    try:
        start_embedded()
    except (ModelDownloadError, RuntimeError, OSError) as exc:
        audio_error = str(exc)
    ollama_error = None
    try:
        ensure_local_ollama()
    except (RuntimeError, OSError) as exc:
        ollama_error = str(exc)
    return audio_error, ollama_error


AUDIO_SERVICE_ERROR, OLLAMA_SERVICE_ERROR = local_services()

# The phone frame is the one custom style (the user asked for a phone look); everything else is theme.
st.html("""<style>
.st-key-telefon { max-width: 370px; margin: 0 auto; padding: 6px 14px 12px; border-radius: 44px;
  background: #050506; border: 9px solid #26262b; box-shadow: 0 0 0 1px #3b3b42, 0 28px 70px rgba(0,0,0,.6); }
.st-key-op_historia:focus, .st-key-tel_historia:focus { outline: 1px solid #3b3b42; border-radius: 10px; }
.st-key-naglowek { margin-top: -26px; }
.st-key-notch { width: 120px; height: 20px; margin: 0 auto -6px; border-radius: 0 0 16px 16px; background: #26262b; }
</style>""")

# Chat windows take focus on click, so arrow keys scroll them, and they follow the newest message.
st.html("""<script>
(function () {
  const fix = () => document.querySelectorAll('.st-key-op_historia, .st-key-tel_historia').forEach(el => {
    if (!el.hasAttribute('tabindex')) { el.setAttribute('tabindex', '0'); el.addEventListener('click', () => el.focus()); }
    if (el.dataset.n !== String(el.scrollHeight)) { el.dataset.n = String(el.scrollHeight); el.scrollTop = el.scrollHeight; }
  });
  fix(); setInterval(fix, 700);
})();
</script>""", unsafe_allow_javascript=True)

def _typ_kroku() -> str:
    """Timeline steps need a recent Streamlit; older versions get plain boxes."""
    try:
        import typing
        from streamlit.elements.lib import layout_utils
        return "step" if "step" in typing.get_args(layout_utils.ExpandableType) else "default"
    except (ImportError, AttributeError):
        return "default"


TYP_KROKU = _typ_kroku()

KOLOR = {Priority.RED: ":red-badge[:material/emergency: Czerwony]", Priority.YELLOW: ":orange-badge[Żółty]",
         Priority.GREEN: ":green-badge[Zielony]"}
KOLOR_TXT = {Priority.RED: "Czerwony", Priority.YELLOW: "Żółty", Priority.GREEN: "Zielony"}
SLUZBA = {Role.PSP: ("Straż", ":material/fire_truck:"), Role.PRM: ("Pogotowie", ":material/ambulance:"),
          Role.POL: ("Policja", ":material/local_police:")}
KROKI = {"tlumacz": "Tłumacz", "skracacz": "Skracacz", "fakty": "Weryfikator · fakty",
         "porownanie": "Weryfikator · porównanie", "wybor": "Wybór najkrótszego zgodnego"}
IKONA_KROKU = {"skracacz": ":material/content_cut:", "fakty": ":material/checklist:",
               "porownanie": ":material/compare_arrows:", "wybor": ":material/verified:", "tlumacz": ":material/translate:"}




@st.cache_resource
def swiat():
    blad = wczytaj_model_ac()
    node, hq_link = MemoryLink.pair()
    hq = Headquarters(Database(Path(tempfile.mkdtemp(prefix="sedno_")) / "hq.sqlite3"), hq_link)
    hq.start()
    skrzynka: list[Wiadomosc] = []
    node.on_receive(lambda m: skrzynka.append(m) if m.typ == Typ.ODP else None)
    return {"node": node, "hq": hq, "skrzynka": skrzynka, "nr": [0], "kodek": blad}


S = swiat()
HQ: Headquarters = S["hq"]
ss = st.session_state
for k, v in {"tel": [], "op": [], "kroki": [], "kroki_tytul": "", "wynik": None, "czeka_adres": None,
             "do_wyslania": None, "wyscig": None, "szkic": None, "etap": "start",
             "odebrane": len(S["skrzynka"]), "tel_draft": ""}.items():  # a new session sees only its own replies
    ss.setdefault(k, v)

SCENARIUSZE = {
    ":material/directions_bus: Autobus w wodzie": "pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam "
        "kobieta w ciąży i starsza pani na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały",
    ":material/power_off: Respirator bez prądu": "proszę przyjechać na Oboźną 7 trzecie piętro nie ma prądu od rana "
        "mój tata jest pod respiratorem domowym bateria wystarczy na jakieś 2 godziny nie mamy agregatu",
    ":material/personal_injury: Bez adresu": "złamałem nogę",
}
# pipeline diagram: the active stage glows
ETAPY = [("tel", "Telefon"), ("agenci", "Agenci"), ("weryf", "Weryfikacja"), ("kod", "Koder"),
         ("lora", "LoRa"), ("op", "Operator"), ("sl", "Służby")]




def pasek_etapow(aktywny: str, gotowe: set[str]) -> None:
    with st.container(horizontal=True, gap="xsmall", vertical_alignment="center"):
        for k, n in ETAPY:
            st.badge(n, color="red" if k == aktywny else "green" if k in gotowe else "gray",
                     icon=":material/radio_button_checked:" if k == aktywny else
                     ":material/check:" if k in gotowe else None)


KOLEJNOSC = [k for k, _ in ETAPY]


def etap(k: str) -> None:
    ss.etap = k


def sek(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") + " s"


def rozpoznaj_audio(audio: bytes, mime_type: str) -> str:
    """Ask only the local ASR server; the text remains editable until Send is clicked."""
    request = urllib.request.Request(
        "http://127.0.0.1:8093/api/transcribe", data=audio,
        headers={"Content-Type": mime_type or "audio/wav"}, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=210) as response:
            return json.load(response)["text"]
    except urllib.error.HTTPError as exc:
        try:
            reason = json.loads(exc.read().decode("utf-8"))["error"]
        except (ValueError, KeyError):
            reason = f"HTTP {exc.code}"
        raise RuntimeError(reason) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Lokalne rozpoznawanie nie działa. Sprawdź model Whisper i uruchom ekran ponownie.") from exc


def sluzby_md(services) -> str:
    return " ".join(f"{SLUZBA[Role(s)][1]} {SLUZBA[Role(s)][0]}" for s in services) or "brak przydziału"


# --- agents (real pipeline, live timeline) ------------------------------------------------------

def _praca(tekst: str, q: queue.Queue) -> None:
    t0 = time.perf_counter()
    try:
        q.put(("wynik", asyncio.run(skroc(tekst, on_event=lambda e: q.put(("ev", {**e, "t": time.perf_counter() - t0}))))))
    except Exception as e:
        q.put(("blad", repr(e)))


def opis(ev: dict) -> str:
    k = ev["krok"]
    if k == "skracacz":
        return "\n".join(f"- **{n}** · {len(t.split())} sł. · {t}" for n, t in ev.get("warianty", {}).items())
    if k == "fakty":
        out = "\n".join(f"- {f}" for f in ev.get("fakty", []))
        if ev.get("prywatne"):
            out += "\n\n:gray[Szum do usunięcia: " + "; ".join(ev["prywatne"]) + "]"
        return out
    if k == "porownanie":
        return "\n".join(f"- **{n}** " + (":green[✓ wszystkie fakty]" if v["przechodzi"] else ":red[✗] " + "; ".join(v["problemy"]))
                         for n, v in ev.get("werdykty", {}).items())
    if k == "wybor":
        return f"Wysyłamy wariant **{ev.get('wariant')}**"
    return ""


def tytul(ev: dict, start: float | None = None) -> str:
    k = ev["krok"]
    r = ev.get("runda", 1)
    t = f"{IKONA_KROKU.get(k, '')} {KROKI.get(k, k)}" + (f" · runda {r}" if r > 1 else "")
    if k == "porownanie" and ev.get("werdykty"):
        t += " · " + " ".join(("✓" if v["przechodzi"] else "✗") + n for n, v in ev["werdykty"].items())
    if start is not None:
        t += f"  ·  {sek(start)} → {sek(ev['t'])}"
    return t


def agenci(tekst: str, miejsce, naglowek: str) -> tuple[WynikSkrotu | None, dict]:
    q: queue.Queue = queue.Queue()
    threading.Thread(target=_praca, args=(tekst, q), daemon=True).start()
    otwarte, starty, info, zdarzenia = {}, {}, {}, []
    with miejsce.status(f":shimmer[{naglowek}]", type="compact", expanded=True) as box:
        while True:
            kind, ev = q.get()
            if kind == "ev":
                key = (ev["krok"], ev.get("runda", 1))
                if ev.get("faza") == "start":
                    starty[key] = ev["t"]
                    otwarte[key] = box.status(f":shimmer[{tytul(ev)}]", type=TYP_KROKU, state="running")
                    continue
                ev["t_start"] = starty.get(key, ev["t"])
                zdarzenia.append(ev)
                if ev["krok"] == "fakty":
                    info = ev
                krok = otwarte.pop(key, None) or box.status("", type=TYP_KROKU)
                krok.markdown(opis(ev))
                krok.update(label=tytul(ev, ev["t_start"]), state="error" if ev.get("faza") == "blad" else "complete")
            elif kind == "wynik":
                box.update(label=f"{naglowek} · gotowe w {sek(ev.czasy.get('razem', 0))}", state="complete", expanded=False)
                ss.kroki, ss.kroki_tytul = zdarzenia, f"{naglowek} · gotowe w {sek(ev.czasy.get('razem', 0))}"
                return ev, info
            else:
                box.update(label="Błąd", state="error")
                return None, {}


def kroki_z_pamieci(miejsce) -> None:
    if not ss.kroki:
        return
    with miejsce.status(ss.kroki_tytul, type="compact", state="complete", expanded=True):
        for ev in ss.kroki:
            with st.status(tytul(ev, ev["t_start"]), type=TYP_KROKU, state="error" if ev.get("faza") == "blad" else "complete"):
                st.markdown(opis(ev))


# --- caller -> ether -> HQ ----------------------------------------------------------------------

def ramka(typ: str, w: WynikSkrotu, pakiet: bytes) -> dict:
    s = stats.staty(w, pakiet)
    return {"typ": typ, "bajty": pakiet, "s": s, "tekst": w.skrot, "nowy": True}


def nadaj(w: WynikSkrotu) -> None:
    S["nr"][0] = (S["nr"][0] + 1) % 256
    m = Wiadomosc(Typ.ZGL, 1, S["nr"][0], w.skrot, oryginal=w.wariant == "oryginal")
    pakiet = codec.encode(m)
    ss.wyscig = ramka("Zgłoszenie", w, pakiet)
    etap("op")
    przed = {c["id"] for c in HQ.queue(Role.OPER)}
    S["node"].submit(m)
    ss.tel.append({"rola": "sedno", "tekst": f":material/cell_tower: Wysłane przez LoRa · {len(pakiet)} B. "
                                           "Centrala ma Twoje zgłoszenie."})
    ss.do_wyslania = None
    nowe = [c["id"] for c in HQ.queue(Role.OPER) if c["id"] not in przed]
    if nowe:
        otworz(nowe[0])  # the operator agent reacts at once


def otworz(case_id: int) -> None:
    case = HQ.detail(Role.OPER, case_id)
    proposal = case["proposal"]
    if not case["priority"] and not proposal:
        try:
            p, dt = asyncio.run(OperatorAgent().propose(case["text"]))
            proposal = HQ.propose(Role.OPER, case_id, **p)
            ss.op.append({"rola": "agent", "tekst": f"**#{case_id}** · proponuję {KOLOR[proposal['priority']]} · "
                                                    f"{sluzby_md(proposal['services'])}"
                                                    + (f" · {p['place']}" if p.get("place") else "")
                                                    + f"\n\n:gray[{proposal['reason']}]"})
        except LLMError:
            ss.op.append({"rola": "agent", "tekst": "Model niedostępny, wybierz kolor i służby ręcznie."})
    src = case if case["priority"] else (proposal or case)
    ss.szkic = {"id": case_id, "priority": src.get("priority"), "services": list(src.get("services") or []),
                "proposal_id": proposal["id"] if proposal and not case["priority"] else None,
                "revision": case["revision"], "ok": bool(case["priority"])}


def zatwierdz() -> None:
    d = ss.szkic
    if not d or not d["priority"] or not d["services"]:
        ss.op.append({"rola": "agent", "tekst": "Wybierz kolor i co najmniej jedną służbę."})
        return
    HQ.decide(Role.OPER, d["id"], d["priority"], d["services"], d["revision"], d["proposal_id"])
    ss.op.append({"rola": "system", "tekst": f"Zatwierdzono **#{d['id']}** · {KOLOR[d['priority']]} · {sluzby_md(d['services'])}"})
    ss.szkic = {**d, "revision": d["revision"] + 1, "proposal_id": None, "ok": True}
    etap("sl")
    st.toast(f"#{d['id']} · służby zadysponowane", icon=":material/check_circle:")


def zakoncz(case_id: int) -> None:
    if HQ.close(Role.OPER, case_id)["closed"]:
        ss.op.append({"rola": "system", "tekst": f"Interwencja **#{case_id}** zakończona."})
        st.toast(f"#{case_id} · interwencja zakończona", icon=":material/task_alt:")
        if ss.szkic and ss.szkic["id"] == case_id:
            ss.szkic = None


def odpowiedz(tekst: str, sluzba, miejsce) -> None:
    d = ss.szkic
    case = HQ.detail(Role.OPER, d["id"]) if d else None
    if not case or not case["services"]:
        ss.op.append({"rola": "agent", "tekst": "Najpierw zatwierdź służby dla zgłoszenia."})
        return
    sluzba = sluzba if sluzba in case["services"] else Role(case["services"][0])
    w, _ = agenci(tekst, miejsce, f"Odpowiedź · {SLUZBA[sluzba][0]}")
    if not w:
        return
    if w.wariant != "oryginal" and slowa(w.skrot) > 62:
        w = replace(w, skrot=w.oryginal, wariant="oryginal")
    m = Wiadomosc(Typ.ODP, case["wezel"], case["nr"], w.skrot, Sluzba[sluzba.value], w.wariant == "oryginal")
    pakiet = codec.encode(m)
    fr = ramka("Odpowiedź", w, pakiet)
    HQ.send_reply(Role.OPER, d["id"], uuid.uuid4().hex, w.skrot, w.wariant == "oryginal", fr["s"], service=sluzba)
    ss.wyscig = fr
    etap("lora")
    ss.op.append({"rola": "system", "tekst": f"Odpowiedź jako {SLUZBA[sluzba][1]} {SLUZBA[sluzba][0]} · {len(pakiet)} B"})


def operator_pisze(tekst: str, miejsce) -> None:
    ss.op.append({"rola": "ty", "tekst": tekst})
    i = rozpoznaj(tekst, Role.OPER)
    if i.akcja == "kolejka":
        ss.op.append({"rola": "agent", "tekst": queue_text(HQ.queue(Role.OPER))})
    elif i.akcja in ("tablica", "statystyki"):
        ss.op.append({"rola": "agent", "tekst": board_text(HQ.board(Role.OPER), service=i.dodaj[0] if len(i.dodaj) == 1 else None)})
    elif i.akcja == "otworz" and i.zgloszenie:
        otworz(i.zgloszenie)
    elif i.akcja in ("decyzja", "zatwierdz"):
        if i.zgloszenie and (not ss.szkic or ss.szkic["id"] != i.zgloszenie):
            otworz(i.zgloszenie)
        if not ss.szkic:
            ss.op.append({"rola": "agent", "tekst": "Nie ma otwartego zgłoszenia."})
            return
        d = ss.szkic
        if i.zgloszenie and i.dodaj:
            d["services"] = sorted(set(i.dodaj) - set(i.usun))
        elif i.dodaj or i.usun:
            d["services"] = sorted((set(d["services"]) | set(i.dodaj)) - set(i.usun))
        if i.priorytet:
            d["priority"] = i.priorytet
        if i.akcja == "zatwierdz" or i.zgloszenie or i.zatwierdz:
            zatwierdz()
    elif i.akcja == "zakoncz" and i.zgloszenie:
        zakoncz(i.zgloszenie)
    elif i.akcja == "odpowiedz":
        odpowiedz(i.tresc, i.dodaj[0] if len(i.dodaj) == 1 else None, miejsce)
    elif i.akcja == "pytanie":
        board = HQ.board(Role.OPER)
        fakt = policz(tekst, board)
        try:
            ss.op.append({"rola": "agent", "tekst": fakt or asyncio.run(OperatorAgent().answer(tekst, board_context(board)))})
        except LLMError:
            ss.op.append({"rola": "agent", "tekst": board_text(board)})
    else:
        ss.op.append({"rola": "agent", "tekst": "Spróbuj: „kto gdzie jedzie”, „1 czerwony straż i pogotowie”, "
                                                "„odpowiedz jako pogotowie: karetka za 10 minut”."})


# --- page ----------------------------------------------------------------------------------------

BEZCZYNNY = ss.etap == "start" and not ss.tel and not ss.op

# A real run of the agents on the flagship call (recorded); bytes and airtime computed live by the real codec.
PRZYKLAD_WEZWANIE = SCENARIUSZE[":material/directions_bus: Autobus w wodzie"]
PRZYKLAD_SEDNO = ("tamka 12. autobus wjechał do wody. w środku ciężarna i seniorka na wózku. "
                  "kierowca krwawi z głowy. drzwi zablokowane, ludzie nie mogą wyjść.")


@st.cache_data
def liczby_przykladu() -> dict:
    pakiet = codec.encode(Wiadomosc(Typ.ZGL, 1, 1, PRZYKLAD_SEDNO))
    b0, b1, b2 = len(PRZYKLAD_WEZWANIE.encode()), len(PRZYKLAD_SEDNO.encode()), len(pakiet)
    (t0, r0), (t2, r2) = stats.czas_lora(b0), stats.czas_lora(b2)
    return {"b0": b0, "b1": b1, "b2": b2, "t0": t0, "t2": t2, "r0": r0, "r2": r2, "hex": pakiet.hex(" ")}


L = liczby_przykladu()
with st.container(horizontal=True, vertical_alignment="top", gap="medium"):
    with st.container(gap=None, key="naglowek"):
        st.markdown("# :red[:material/sos:] SEDNO")
        st.markdown(":gray[**Blackout, brak zasięgu GSM.**] Telefon wysyła wezwanie przez **LoRa**. Lokalni "
                    "**agenci AI** wyciągają z niego sedno i pilnują, by nie zginął żaden fakt, a nasz "
                    f"**autorski model kompresji** ściska je z **:red[{L['b0']} B] do :green[{L['b2']} B]**. "
                    "Zero internetu, wszystko na laptopie.")
    pas = lambda nazwa, b, kolor: (  # noqa: E731
        f'<div style="display:flex;align-items:center;gap:10px;margin:5px 0;font:500 13px Inter,sans-serif">'
        f'<div style="width:118px;color:#a1a1aa">{nazwa}</div>'
        f'<div style="flex:1;background:#1c1c20;border-radius:6px;height:14px">'
        f'<div style="width:{100 * b / L["b0"]:.0f}%;height:14px;border-radius:6px;background:{kolor}"></div></div>'
        f'<div style="width:52px;text-align:right;color:#f4f4f5;font-weight:700">{b} B</div></div>')
    st.html('<div style="padding:10px 14px;border:1px solid #2e2e33;border-radius:12px;background:#151518">'
            + pas("Zwykły tekst", L["b0"], "#e5484d") + pas("Agenci AI", L["b1"], "#f59e0b")
            + pas("Autorski koder", L["b2"], "#22c55e")
            + f'<div style="font:12px Inter,sans-serif;color:#a1a1aa;margin-top:6px">Eter LoRa: '
              f'<b style="color:#22c55e">{sek(L["t2"])}</b> zamiast <b style="color:#e5484d">{sek(L["t0"])}</b> · '
              f'<b style="color:#f4f4f5">-{100 - round(100 * L["b2"] / L["b0"])}%</b> bajtów</div></div>', width=470)

c_tel, c_flow, c_op = st.columns([1.0, 1.35, 1.15], gap="large")

# incoming replies -> phone
for m in S["skrzynka"][ss.odebrane:]:
    nazwa, ikona = SLUZBA[Role(m.sluzba.name)]
    ss.tel.append({"rola": "sluzba", "tekst": f"{ikona} **{nazwa}** · {m.tekst}"})
ss.odebrane = len(S["skrzynka"])

# LEFT: the caller's phone
with c_tel:
    with st.container(key="telefon"):
        st.container(key="notch")
        with st.container(horizontal=True):
            st.caption("21:47")
            st.space("stretch")
            st.caption(":material/signal_cellular_off: brak GSM · :material/settings_input_antenna: LoRa")
        st.markdown("**:material/sos: SOS · SEDNO**", text_alignment="center")
        with st.container(height=280, border=False, key="tel_historia"):
            if not ss.tel:
                st.space("large")
                st.markdown("# :red[:material/emergency_share:]", text_alignment="center")
                st.markdown("**Brak zasięgu sieci**", text_alignment="center")
                st.caption("SEDNO wyśle Twoje wezwanie przez LoRa. Napisz, co się stało i gdzie jesteś, "
                           "albo wybierz przykład.", text_alignment="center")
                st.space("small")
                wybor = st.pills("Przykład", list(SCENARIUSZE), key="scen", label_visibility="collapsed")
                if wybor and wybor != ss.get("ostatni_scenariusz"):
                    ss.tel_draft = SCENARIUSZE[wybor]
                    ss.ostatni_scenariusz = wybor
            for msg in ss.tel:
                avatar = {"ty": ":material/person:", "sedno": ":material/sos:", "sluzba": ":material/local_hospital:"}[msg["rola"]]
                with st.chat_message("user" if msg["rola"] == "ty" else "assistant", avatar=avatar):
                    st.markdown(msg["tekst"])
            if ss.do_wyslania:
                w = ss.do_wyslania
                if st.button(f"Wyślij do centrali · {len(codec.encode(Wiadomosc(Typ.ZGL, 1, 0, w.skrot)))} B",
                             icon=":material/send:", type="primary", width="stretch", key="wyslij"):
                    nadaj(w)
                    st.rerun()
        nagranie = st.audio_input("Nagraj wezwanie", sample_rate=16000, key="tel_audio")
        if AUDIO_SERVICE_ERROR:
            st.caption(f"Rozpoznawanie głosu niedostępne: {AUDIO_SERVICE_ERROR}")
        if nagranie:
            audio_bytes = nagranie.getvalue()
            digest = hashlib.sha256(audio_bytes).hexdigest()
            if digest != ss.get("ostatnie_audio"):
                ss.ostatnie_audio = digest
                with st.spinner("Rozpoznaję mowę lokalnie…"):
                    try:
                        ss.tel_draft = rozpoznaj_audio(audio_bytes, nagranie.type)
                        ss.audio_error = None
                    except (RuntimeError, ValueError, KeyError) as exc:
                        ss.audio_error = str(exc)
                if not ss.audio_error:
                    st.rerun()
        if ss.get("audio_error"):
            st.error(ss.audio_error)
        if ss.pop("wyczysc_tel_draft", False):
            ss.tel_draft = ""
        st.text_area("Treść wezwania", key="tel_draft", height=112,
                     placeholder="Gdzie jesteś? Co się stało? Sprawdź tekst po nagraniu.")
        wpis = None
        if st.button("Wyślij", icon=":material/send:", type="primary", width="stretch", key="tel_send"):
            wpis = ss.tel_draft.strip()
            if not wpis:
                st.warning("Najpierw wpisz lub nagraj wezwanie.")
            else:
                ss.wyczysc_tel_draft = True

# MIDDLE: the agents and the ether
with c_flow:
    st.subheader("Agenci w pracy", anchor=False)
    poz = KOLEJNOSC.index(ss.etap) if ss.etap in KOLEJNOSC else -1
    gotowe = set(KOLEJNOSC[:poz]) if poz > 0 else set()
    if not (ss.etap == "start" and not wpis):
        pasek_etapow(ss.etap, gotowe)
    na_zywo = st.container()
    if wpis:
        etap("agenci")
        tekst = uzupelnij(ss.czeka_adres, {"adres": wpis}) if ss.czeka_adres else wpis
        ss.czeka_adres = None
        ss.tel.append({"rola": "ty", "tekst": wpis})
        w, info = agenci(tekst, na_zywo, "Skracacz ‖ Weryfikator")
        if w:
            ss.wynik = w
            if info.get("brakuje"):
                ss.czeka_adres = tekst
                etap("tel")
                ss.tel.append({"rola": "sedno", "tekst": "Nie wiem, gdzie jesteś. **Podaj adres** albo charakterystyczne miejsce, "
                                                        "bez tego nie mogę wezwać pomocy."})
            else:
                etap("kod")
                ss.do_wyslania = w
                ss.tel.append({"rola": "sedno", "tekst": f"Wyślę służbom: **{w.skrot}**"})
        st.rerun()
    kroki_z_pamieci(na_zywo)

    fr = ss.wyscig
    if fr:
        s = fr["s"]
        with st.container(horizontal=True):
            st.metric("Słowa", f"{s['oryginal']['slowa']} → {s['skrot']['slowa']}", f"{s['skrot']['redukcja_slow_pct']}%",
                      delta_color="inverse", border=True)
            st.metric("Bajty", f"{s['oryginal']['bajty_utf8']} → {s['pakiet']['bajty']}",
                      f"{s['pakiet']['redukcja_vs_utf8_pct']}%", delta_color="inverse", border=True)
            st.metric("LoRa SF12", sek(s["lora"]["s_sedno"]), f"zamiast {sek(s['lora']['s_utf8'])}", delta_color="off",
                      border=True)
        st.markdown(f"**{fr['typ']} w eterze** · :gray[{len(fr['bajty'])} B · {s['lora']['ramki_sedno']} ramka LoRa]")
        p1, p2 = st.empty(), st.empty()
        a, b = max(s["lora"]["s_sedno"], 0.01), max(s["lora"]["s_utf8"], 0.01)
        if fr.pop("nowy", False):
            for k in range(41):
                t = b * k / 40
                p1.progress(min(1.0, t / a), text=f"SEDNO · {sek(min(t, a))}" + (" · dostarczone" if t >= a else ""))
                p2.progress(min(1.0, t / b), text=f"Zwykły SMS · {sek(t)}")
                time.sleep(b * 0.5 / 40)
        p1.progress(1.0, text=f"SEDNO · {sek(a)} · dostarczone")
        p2.progress(1.0, text=f"Zwykły SMS · {sek(b)}")
        with st.expander("Pakiet na żywo", icon=":material/data_object:"):
            st.code(" ".join(f"{x:02x}" for x in fr["bajty"]), language=None, wrap_lines=True)
            st.caption(f"„{fr['tekst']}”")
    elif not ss.kroki:
        with st.container(border=True):
            st.markdown("**Przykład** :gray[· wybierz scenariusz w telefonie, a zobaczysz to na żywo]")
            st.caption(f"Wezwanie: „{PRZYKLAD_WEZWANIE}”")
            st.markdown(f":material/content_cut: **{PRZYKLAD_SEDNO}**  \n:green[:material/verified: 9/9 faktów zachowanych]")
            st.code(L["hex"], language=None, wrap_lines=True)
            st.progress(1.0, text=f"Zwykły tekst · {L['b0']} B · {sek(L['t0'])} w eterze")
            st.progress(L["b1"] / L["b0"], text=f"Po agentach · {L['b1']} B")
            st.progress(L["b2"] / L["b0"], text=f"Po autorskim koderze · {L['b2']} B · {sek(L['t2'])} w eterze")

# RIGHT: the single operator
with c_op:
    st.subheader("Centrala", anchor=False)
    board = HQ.board(Role.OPER)
    with st.container(horizontal=True):
        st.metric("Do decyzji", board["waiting_for_decision"], border=True)
        for r in (Role.PSP, Role.PRM, Role.POL):
            st.metric(f"{SLUZBA[r][1]} {SLUZBA[r][0]}", board["by_service"].get(r.value, 0), border=True)

    if not board["cases"]:
        with st.container(border=True, horizontal_alignment="center"):
            st.space("small")
            st.markdown("## :green[:material/support_agent:]", text_alignment="center")
            st.markdown("**Operator czeka na zgłoszenie**", text_alignment="center")
            st.caption("Gdy wezwanie dotrze przez LoRa, Agent Operatora od razu zaproponuje priorytet i służby. "
                       "Decyzję zawsze zatwierdza człowiek.", text_alignment="center")
            st.space("small")
    if board.get("closed"):
        st.caption(f":material/task_alt: Zakończone interwencje: {board['closed']}")
    for c in board["cases"][:4]:
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            kolor = KOLOR.get(c["priority"], ":gray-badge[Do decyzji]")
            st.markdown(f"**#{c['id']}** {kolor}  \n{c.get('place') or c['text'][:42]}  \n:gray[{sluzby_md([x['service'] for x in c['services']])}]")
            if st.button("", icon=":material/open_in_new:", key=f"otw_{c['id']}", type="tertiary", help="Otwórz"):
                otworz(c["id"])
                st.rerun()
            if st.button("Zakończ interwencję", icon=":material/task_alt:", key=f"zak_{c['id']}", type="secondary"):
                zakoncz(c["id"])
                st.rerun()

    d = ss.szkic
    if d and not d.get("ok"):
        with st.container(border=True):
            st.markdown(f"**Decyzja · #{d['id']}**")
            d["priority"] = st.segmented_control("Priorytet", list(Priority), format_func=lambda p: KOLOR_TXT[p],
                                                 default=d["priority"], key=f"pri_{d['id']}_{d['revision']}",
                                                 label_visibility="collapsed")
            d["services"] = sorted(st.pills("Służby", [Role.PSP, Role.PRM, Role.POL], selection_mode="multi",
                                            format_func=lambda r: f"{SLUZBA[Role(r)][1]} {SLUZBA[Role(r)][0]}",
                                            default=d["services"], key=f"sl_{d['id']}_{d['revision']}",
                                            label_visibility="collapsed"))
            if st.button("Zadysponuj", type="primary", icon=":material/check:", width="stretch",
                         key=f"ok_{d['id']}_{d['revision']}"):
                zatwierdz()
                st.rerun()

    with st.container(height=210 if ss.op else "content", border=False, key="op_historia"):
        for msg in ss.op:
            avatar = {"ty": ":material/support_agent:", "agent": ":material/smart_toy:", "system": ":material/check_circle:"}[msg["rola"]]
            with st.chat_message("user" if msg["rola"] == "ty" else "assistant", avatar=avatar):
                st.markdown(msg["tekst"])
    zdanie = st.chat_input("Wciel się w operatora ratunkowego i zarządzaj zdarzeniami…", key="op_in")
    if zdanie:
        with c_flow:
            operator_pisze(zdanie, na_zywo)
        st.rerun()

with st.sidebar:
    st.caption("Demo")
    if OLLAMA_SERVICE_ERROR:
        st.warning(OLLAMA_SERVICE_ERROR, icon=":material/warning:")
    if S["kodek"]:
        st.warning(f"Kodek: {S['kodek']}", icon=":material/warning:")
    if st.button("Nowa sesja", icon=":material/restart_alt:", width="stretch"):
        st.cache_resource.clear()
        ss.clear()
        st.rerun()
