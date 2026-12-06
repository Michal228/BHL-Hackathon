"""SEDNO: operations room for the jury. One screen, the real pipeline, every step visible.

Run:  .venv/bin/streamlit run app/sala.py

Left: help point (node) - the call, the agents at work, the packet. Middle: the ether - bytes and a
LoRa race against plain UTF-8. Right: headquarters - one operator who talks in plain sentences,
approves the agent's proposal and answers the node. Everything runs in this process through the same
code as the JetBrains Air agents: Skracacz + Weryfikator, codec, link, HQ database, Operator agent.
"""
from __future__ import annotations

import asyncio
import queue
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sedno.agents.operator import OperatorAgent  # noqa: E402
from sedno.agents.shrink import WynikSkrotu, skroc, slowa, uzupelnij  # noqa: E402
from sedno.common import codec, stats  # noqa: E402
from sedno.common.llm import LLMError  # noqa: E402
from sedno.common.models import Sluzba, Typ, Wiadomosc  # noqa: E402
from sedno.hq.db import Database  # noqa: E402
from sedno.hq.models import Priority, Role  # noqa: E402
from sedno.hq.presentation import COLORS, NAMES, board_context, board_text, queue_text  # noqa: E402
from sedno.hq.rozmowa import policz, rozpoznaj  # noqa: E402
from sedno.hq.service import Headquarters  # noqa: E402
from sedno.link.api import MemoryLink  # noqa: E402
from sedno.node.acp_server import wczytaj_model_ac  # noqa: E402

st.set_page_config(page_title="SEDNO · sala operacyjna", page_icon=":material/emergency:", layout="wide")

ETAPY = ["📞 Wezwanie", "🤖 Skracacz ‖ Fakty", "🔎 Porównanie", "📦 Kodek", "📡 Eter", "🏢 Centrala",
         "🧑‍✈️ Operator", "🚒🚑🚓 Służby", "↩️ Odpowiedź"]
IKONY = {Role.PSP: "🚒", Role.PRM: "🚑", Role.POL: "🚓"}
KROKI = {"tlumacz": "🌐 Tłumacz", "skracacz": "✂️ Skracacz", "fakty": "📋 Weryfikator: fakty",
         "porownanie": "🔎 Weryfikator: porównanie", "wybor": "✅ Wybór wariantu"}


# --- shared world: link pair, HQ database, codec (one per server process) ----------------------

@st.cache_resource
def swiat():
    blad = wczytaj_model_ac()
    node, hq_link = MemoryLink.pair()
    db_path = Path(tempfile.mkdtemp(prefix="sedno_sala_")) / "hq.sqlite3"
    hq = Headquarters(Database(db_path), hq_link)
    hq.start()
    skrzynka: list[Wiadomosc] = []  # replies that reached the node
    node.on_receive(lambda m: skrzynka.append(m) if m.typ == Typ.ODP else None)
    return {"node": node, "hq": hq, "skrzynka": skrzynka, "nr": [0], "kodek_blad": blad}


S = swiat()
HQ: Headquarters = S["hq"]
ss = st.session_state
ss.setdefault("etap", -1)
ss.setdefault("wezel", [])          # node chat: dicts {kto, tekst, ...}
ss.setdefault("eter", [])           # frames {kier, typ, bajty, utf8, s_sedno, s_utf8, tekst}
ss.setdefault("operator", [])       # operator chat: {kto, tekst}
ss.setdefault("szkic", None)        # operator's decision draft {case_id, priority, services, proposal_id, revision}
ss.setdefault("oczekuje", None)     # node call waiting for address
ss.setdefault("ostatni", None)      # last node result waiting for "Nadaj"


def sek(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") + " s"


def pasek_etapow() -> None:
    cols = st.columns(len(ETAPY), gap="small")
    for i, (col, nazwa) in enumerate(zip(cols, ETAPY)):
        stan = "done" if i < ss.etap else "now" if i == ss.etap else "todo"
        with col:
            if stan == "now":
                st.markdown(f":orange-background[**{nazwa}**]")
            elif stan == "done":
                st.markdown(f":green[{nazwa}]")
            else:
                st.markdown(f":gray[{nazwa}]")


# --- node: run the real pipeline with live agent steps -------------------------------------------

def _w_watku(tekst: str, q: queue.Queue) -> None:
    t0 = time.perf_counter()
    try:
        w = asyncio.run(skroc(tekst, on_event=lambda e: q.put(("ev", {**e, "t": time.perf_counter() - t0}))))
        q.put(("wynik", w))
    except Exception as e:
        q.put(("blad", repr(e)))


def agenci_na_zywo(tekst: str, kontener) -> tuple[WynikSkrotu | None, dict]:
    q: queue.Queue = queue.Queue()
    threading.Thread(target=_w_watku, args=(tekst, q), daemon=True).start()
    otwarte, starty, info = {}, {}, {}
    with kontener.status(":shimmer[Agenci pracują…]", type="compact", expanded=True) as box:
        while True:
            kind, ev = q.get()
            if kind == "ev":
                key = (ev["krok"], ev.get("runda", 1))
                nazwa = KROKI.get(ev["krok"], ev["krok"]) + (f" · runda {key[1]}" if key[1] > 1 else "")
                if ev["krok"] in ("skracacz", "fakty"):
                    ss.etap = 1
                elif ev["krok"] in ("porownanie", "wybor"):
                    ss.etap = 2
                if ev.get("faza") == "start":
                    starty[key] = ev["t"]
                    otwarte[key] = box.status(f":shimmer[{nazwa}]", type="step", state="running")
                    continue
                if ev["krok"] == "fakty":
                    info = ev
                krok = otwarte.pop(key, None) or box.status(nazwa, type="step")
                okno = f"{sek(starty.get(key, ev['t']))} → {sek(ev['t'])}"
                if ev["krok"] == "skracacz":
                    krok.markdown("\n".join(f"- **{n}** ({len(t.split())} sł.): {t}" for n, t in ev.get("warianty", {}).items()))
                elif ev["krok"] == "fakty":
                    krok.markdown("\n".join(f"- {f}" for f in ev.get("fakty", []))
                                  + ("\n\n_Szum usunięty:_ " + "; ".join(ev["prywatne"]) if ev.get("prywatne") else ""))
                elif ev["krok"] == "porownanie":
                    krok.markdown("\n".join(f"- **{n}** {'✓' if v['przechodzi'] else '✗ ' + '; '.join(v['problemy'])}"
                                            for n, v in ev.get("werdykty", {}).items()))
                elif ev["krok"] == "wybor":
                    krok.markdown(f"Wysyłamy: **{ev.get('wariant')}**")
                krok.update(label=f"{nazwa} · {okno}", state="error" if ev.get("faza") == "blad" else "complete")
            elif kind == "wynik":
                box.update(label=f"Agenci skończyli w {sek(ev.czasy.get('razem', 0))}", state="complete", expanded=False)
                return ev, info
            else:
                box.update(label="Błąd", state="error")
                st.error(ev)
                return None, {}


def nadaj(w: WynikSkrotu) -> None:
    """Node -> ether -> HQ, with a LoRa race against plain UTF-8."""
    S["nr"][0] = (S["nr"][0] + 1) % 256
    m = Wiadomosc(Typ.ZGL, 1, S["nr"][0], w.skrot, oryginal=w.wariant == "oryginal")
    pakiet = codec.encode(m)
    s = stats.staty(w, pakiet)
    ss.eter.append({"kier": "węzeł → centrala", "typ": "ZGL", "bajty": pakiet, "utf8": s["oryginal"]["bajty_utf8"],
                    "s_sedno": s["lora"]["s_sedno"], "s_utf8": s["lora"]["s_utf8"], "tekst": w.skrot, "nowy": True})
    S["node"].submit(m)
    ss.wezel.append({"kto": "system", "tekst": f"📡 Nadano zgłoszenie (nr {m.nr}): {len(pakiet)} B zamiast "
                                              f"{s['oryginal']['bajty_utf8']} B UTF-8."})
    ss.etap = 5
    ss.ostatni = None


# --- operator: plain sentences, the agent's proposal, approval, replies --------------------------

def op_say(tekst: str, kto: str = "operator_agent") -> None:
    ss.operator.append({"kto": kto, "tekst": tekst})


def otworz(case_id: int) -> None:
    case = HQ.detail(Role.OPER, case_id)
    proposal = case["proposal"]
    if not case["priority"] and not proposal:
        try:
            p, dt = asyncio.run(OperatorAgent().propose(case["text"]))
            proposal = HQ.propose(Role.OPER, case_id, **p)
            op_say(f"🤖 **Agent Operatora** ({sek(dt)}) proponuje dla #{case_id}: {COLORS[proposal['priority']]} · "
                   + ", ".join(f"{IKONY[s]} {NAMES[s]}" for s in proposal["services"])
                   + (f" · miejsce: {p['place']}" if p.get("place") else "") + f"\n\n_{proposal['reason']}_")
        except LLMError:
            op_say("Agent niedostępny. Wybierz kolor i służby ręcznie.")
    src = case if case["priority"] else (proposal or case)
    ss.szkic = {"case_id": case_id, "priority": src.get("priority"), "services": list(src.get("services") or []),
                "proposal_id": proposal["id"] if proposal and not case["priority"] else None,
                "revision": case["revision"]}
    ss.etap = max(ss.etap, 6)


def zatwierdz() -> None:
    d = ss.szkic
    if not d or not d["priority"] or not d["services"]:
        op_say("Wybierz kolor i co najmniej jedną służbę.")
        return
    HQ.decide(Role.OPER, d["case_id"], d["priority"], d["services"], d["revision"], d["proposal_id"])
    op_say(f"✅ Zatwierdzono #{d['case_id']} · {COLORS[d['priority']]} · "
           + ", ".join(f"{IKONY[s]} {NAMES[s]}" for s in d["services"]), kto="system")
    ss.szkic = {**d, "revision": d["revision"] + 1, "proposal_id": None, "zatwierdzone": True}
    ss.etap = 7


def odpowiedz(tekst: str, sluzba: Role | None, kontener) -> None:
    d = ss.szkic
    if not d:
        op_say("Najpierw otwórz zgłoszenie.")
        return
    case = HQ.detail(Role.OPER, d["case_id"])
    if not case["services"]:
        op_say("Najpierw zatwierdź służby.")
        return
    sluzba = sluzba if sluzba in case["services"] else case["services"][0]
    w, _ = agenci_na_zywo(tekst, kontener)
    if not w:
        return
    if w.wariant != "oryginal" and slowa(w.skrot) > 62:
        w = replace(w, skrot=w.oryginal, wariant="oryginal")
    m = Wiadomosc(Typ.ODP, case["wezel"], case["nr"], w.skrot, Sluzba[sluzba], w.wariant == "oryginal")
    pakiet = codec.encode(m)
    s = stats.staty(w, pakiet)
    HQ.send_reply(Role.OPER, d["case_id"], uuid.uuid4().hex, w.skrot, w.wariant == "oryginal", s, service=sluzba)
    ss.eter.append({"kier": "centrala → węzeł", "typ": "ODP", "bajty": pakiet, "utf8": s["oryginal"]["bajty_utf8"],
                    "s_sedno": s["lora"]["s_sedno"], "s_utf8": s["lora"]["s_utf8"], "tekst": w.skrot, "nowy": True})
    op_say(f"↩️ Odpowiedź jako {IKONY[sluzba]} {NAMES[sluzba]}: „{w.skrot}” ({len(pakiet)} B)", kto="system")
    ss.etap = 8


def rozmowa_operatora(tekst: str, kontener) -> None:
    ss.operator.append({"kto": "ty", "tekst": tekst})
    i = rozpoznaj(tekst, Role.OPER)
    if i.akcja == "kolejka":
        op_say(queue_text(HQ.queue(Role.OPER)))
    elif i.akcja in ("tablica", "statystyki"):
        op_say(board_text(HQ.board(Role.OPER), service=i.dodaj[0] if len(i.dodaj) == 1 else None))
    elif i.akcja == "otworz" and i.zgloszenie:
        otworz(i.zgloszenie)
    elif i.akcja == "decyzja":
        if i.zgloszenie and (not ss.szkic or ss.szkic["case_id"] != i.zgloszenie):
            otworz(i.zgloszenie)
        if not ss.szkic:
            op_say("Najpierw otwórz zgłoszenie.")
            return
        d = ss.szkic
        if i.zgloszenie and i.dodaj:
            d["services"] = sorted(set(i.dodaj) - set(i.usun))
        elif i.dodaj or i.usun:
            d["services"] = sorted((set(d["services"]) | set(i.dodaj)) - set(i.usun))
        if i.priorytet:
            d["priority"] = i.priorytet
        if i.zgloszenie or i.zatwierdz:
            zatwierdz()
        else:
            op_say(f"Szkic #{d['case_id']}: {COLORS.get(d['priority'], 'kolor?')} · "
                   + ", ".join(NAMES[s] for s in d["services"]) + ". Napisz „zatwierdź”.")
    elif i.akcja == "zatwierdz":
        if i.zgloszenie:
            otworz(i.zgloszenie)
        zatwierdz()
    elif i.akcja == "odpowiedz":
        odpowiedz(i.tresc, i.dodaj[0] if len(i.dodaj) == 1 else None, kontener)
    elif i.akcja == "pytanie":
        board = HQ.board(Role.OPER)
        fakt = policz(tekst, board)
        if fakt:
            op_say(fakt)
        else:
            try:
                op_say("🤖 " + asyncio.run(OperatorAgent().answer(tekst, board_context(board))))
            except LLMError:
                op_say(board_text(board))
    else:
        op_say("Pisz zwyczajnie: „pokaż kolejkę”, „otwórz 1”, „1 czerwony straż i pogotowie”, "
               "„kto gdzie jedzie”, „odpowiedz jako pogotowie: karetka za 10 minut”.")


# --- page ----------------------------------------------------------------------------------------

st.title("SEDNO · sala operacyjna")
st.caption("Blackout. Brak sieci komórkowej. Punkt pomocy nadaje wezwanie przez LoRa do centrali. "
           "Wszystko lokalnie: model językowy, kodek, łącze i baza centrali działają na tym laptopie.")
with st.sidebar:
    st.header("Sterowanie")
    if S["kodek_blad"]:
        st.warning(f"Kodek: {S['kodek_blad']}", icon=":material/warning:")
    else:
        st.success("Kodek arytmetyczny gotowy", icon=":material/check_circle:")
    tempo = st.slider("Tempo animacji eteru", 0.2, 1.0, 0.5, help="1 = czas rzeczywisty LoRa")
    if st.button("Nowa sesja (czysta baza)", icon=":material/restart_alt:", width="stretch"):
        st.cache_resource.clear()
        ss.clear()
        st.rerun()

pasek_etapow()
st.divider()
lewa, srodek, prawa = st.columns([1.15, 0.85, 1.25], gap="large")

# LEFT: help point
with lewa:
    st.subheader("📟 Punkt pomocy")
    for odp in S["skrzynka"][len([x for x in ss.wezel if x["kto"] == "sluzba"]):]:
        ss.wezel.append({"kto": "sluzba", "tekst": f"{IKONY.get(Role(odp.sluzba.name), '')} "
                                                   f"**{NAMES[Role(odp.sluzba.name)]}:** {odp.tekst}"})
    with st.container(height=260, border=True):
        for msg in ss.wezel:
            ikona = {"ty": ":material/person:", "system": ":material/cell_tower:", "sluzba": ":material/local_hospital:"}[msg["kto"]]
            with st.chat_message(msg["kto"], avatar=ikona):
                st.markdown(msg["tekst"])
    agenci_box = st.container()
    with st.form("wezwanie", clear_on_submit=True, border=False):
        etykieta = "Odpowiedź zgłaszającego (adres)" if ss.oczekuje else "Treść wezwania"
        tekst = st.text_area(etykieta, height=80, placeholder="np. pomocy na Tamce 12 autobus wjechał do wody…",
                             key="tekst_wezwania")
        wyslij = st.form_submit_button("Uzupełnij i przelicz" if ss.oczekuje else "Wyślij do agentów",
                                       icon=":material/smart_toy:", type="primary", width="stretch")
    if wyslij and tekst.strip():
        if ss.oczekuje:
            tekst_pelny = uzupelnij(ss.oczekuje, {"adres": tekst})
            ss.oczekuje = None
        else:
            tekst_pelny = tekst
        ss.wezel.append({"kto": "ty", "tekst": tekst_pelny})
        ss.etap = 0
        w, info = agenci_na_zywo(tekst_pelny, agenci_box)
        if w:
            ss.etap = 3
            if info.get("brakuje"):
                ss.oczekuje = tekst_pelny
                ss.wezel.append({"kto": "system", "tekst": "⛔ **Nie można nadać: brakuje adresu.** Zapytaj zgłaszającego, "
                                                         "gdzie jest, i wpisz odpowiedź poniżej."})
            else:
                ss.ostatni = {"w": w, "dopytaj": info.get("dopytaj") or []}
        st.rerun()
    if ss.ostatni:
        w = ss.ostatni["w"]
        pakiet = codec.encode(Wiadomosc(Typ.ZGL, 1, 0, w.skrot, oryginal=w.wariant == "oryginal"))
        s = stats.staty(w, pakiet)
        with st.container(border=True):
            st.markdown(f"**Skrót:** {w.skrot}")
            c1, c2, c3 = st.columns(3)
            c1.metric("Słowa", f"{s['oryginal']['slowa']} → {s['skrot']['slowa']}", f"{s['skrot']['redukcja_slow_pct']}%",
                      delta_color="inverse")
            c2.metric("Bajty", f"{s['oryginal']['bajty_utf8']} → {s['pakiet']['bajty']}",
                      f"{s['pakiet']['redukcja_vs_utf8_pct']}%", delta_color="inverse")
            c3.metric("Fakty", f"{s['zgodnosc']['zachowane']}/{s['zgodnosc']['fakty']}")
            if ss.ostatni["dopytaj"]:
                st.caption("Warto dopytać: " + " ".join(ss.ostatni["dopytaj"]))
            if st.button("📡 Nadaj przez LoRa", type="primary", width="stretch", key="nadaj"):
                nadaj(w)
                st.rerun()

# MIDDLE: ether
with srodek:
    st.subheader("📡 Eter (LoRa SF12)")
    if not ss.eter:
        st.info("Tu przelecą pakiety. Każdy bajt kosztuje czas nadawania.", icon=":material/settings_input_antenna:")
    for ramka in reversed(ss.eter[-4:]):
        with st.container(border=True):
            st.markdown(f"**{ramka['typ']}** · {ramka['kier']} · **{len(ramka['bajty'])} B** (UTF-8: {ramka['utf8']} B)")
            st.code(" ".join(f"{b:02x}" for b in ramka["bajty"][:40]) + (" …" if len(ramka["bajty"]) > 40 else ""),
                    language=None)
            p1, p2 = st.empty(), st.empty()
            total = max(ramka["s_utf8"], 0.1)
            if ramka.pop("nowy", False):  # race animation once, scaled by the slider
                steps = 30
                for k in range(steps + 1):
                    t = total * k / steps
                    p1.progress(min(1.0, t / max(ramka["s_sedno"], 0.01)),
                                text=f"SEDNO · {sek(min(t, ramka['s_sedno']))} / {sek(ramka['s_sedno'])}")
                    p2.progress(min(1.0, t / total), text=f"Zwykły tekst UTF-8 · {sek(t)} / {sek(ramka['s_utf8'])}")
                    time.sleep(total * tempo / steps)
            p1.progress(1.0, text=f"SEDNO · {sek(ramka['s_sedno'])} ✓")
            p2.progress(1.0, text=f"Zwykły tekst UTF-8 · {sek(ramka['s_utf8'])}")
            st.caption(f"„{ramka['tekst']}”")
    if ss.eter:
        tot_s = sum(r["s_sedno"] for r in ss.eter)
        tot_u = sum(r["s_utf8"] for r in ss.eter)
        st.metric("Czas w eterze łącznie", sek(tot_s), f"zamiast {sek(tot_u)}", delta_color="off")

# RIGHT: headquarters, one operator
with prawa:
    st.subheader("🏢 Centrala · Operator")
    board = HQ.board(Role.OPER)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Do decyzji", board["waiting_for_decision"])
    k2.metric("🚒 Straż", board["by_service"].get("PSP", 0))
    k3.metric("🚑 Pogotowie", board["by_service"].get("PRM", 0))
    k4.metric("🚓 Policja", board["by_service"].get("POL", 0))

    with st.container(height=230, border=True):
        if not board["cases"]:
            st.caption("Kolejka pusta. Nadaj wezwanie z punktu pomocy.")
        for c in board["cases"]:
            kolor = COLORS.get(c["priority"], "⚪ Do decyzji")
            sluzby = " ".join(IKONY[x["service"]] for x in c["services"]) or "—"
            cols = st.columns([3, 1], vertical_alignment="center")
            cols[0].markdown(f"**#{c['id']}** {kolor} · {c.get('place') or c['text'][:40]} · {sluzby}")
            if cols[1].button("Otwórz", key=f"otworz_{c['id']}", width="stretch"):
                otworz(c["id"])
                st.rerun()

    d = ss.szkic
    if d:
        with st.container(border=True):
            st.markdown(f"**Decyzja dla #{d['case_id']}**" + (" · ✅ zatwierdzona" if d.get("zatwierdzone") else ""))
            kolor = st.segmented_control("Priorytet", list(Priority), format_func=lambda p: COLORS[p],
                                         default=d["priority"], key=f"kolor_{d['case_id']}_{d['revision']}")
            sluzby = st.pills("Służby", [Role.PSP, Role.PRM, Role.POL], selection_mode="multi",
                              format_func=lambda r: f"{IKONY[r]} {NAMES[r]}", default=d["services"],
                              key=f"sluzby_{d['case_id']}_{d['revision']}")
            d["priority"], d["services"] = kolor, sorted(sluzby)
            if st.button("Zatwierdź przydział", type="primary", width="stretch", icon=":material/check:",
                         key=f"zatw_{d['case_id']}_{d['revision']}"):
                zatwierdz()
                st.rerun()

    with st.container(height=230, border=True):
        for msg in ss.operator:
            avatar = {"ty": ":material/person:", "operator_agent": ":material/smart_toy:", "system": ":material/check_circle:"}[msg["kto"]]
            with st.chat_message(msg["kto"], avatar=avatar):
                st.markdown(msg["tekst"])
    op_box = st.container()
    with st.form("operator_form", clear_on_submit=True, border=False):
        zdanie = st.text_input("Napisz do centrali", key="zdanie_operatora",
                               placeholder="np. kto gdzie jedzie · odpowiedz jako pogotowie: karetka za 10 minut")
        if st.form_submit_button("Wyślij", icon=":material/send:", width="stretch") and zdanie.strip():
            rozmowa_operatora(zdanie, op_box)
            st.rerun()
