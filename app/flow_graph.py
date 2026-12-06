"""The agent graph drawn with React Flow (pip: streamlit-flow-component, JS bundled = works offline).

React Flow gives us zoom, pan, drag, minimap, click-to-select and natively animated edges ("data flows").
We only translate app/agents_view.py:flow_data() (pure, unit-tested) into React Flow nodes and edges:
- node colour = status (grey waits, orange works, green done, red error, faded skipped);
- the text the agent is writing right now is shown in its node (token stream), with time and token count;
- edges into a working agent are animated; finished edges are green with what flowed over them.
"""
from __future__ import annotations

from streamlit_flow import streamlit_flow
from streamlit_flow.elements import StreamlitFlowEdge, StreamlitFlowNode
from streamlit_flow.state import StreamlitFlowState

POS = {  # pixels, left -> right
    "START": (0, 230), "skracacz": (190, 40), "fakty": (190, 420), "porownanie": (520, 230),
    "poprawka": (690, 10), "wybor": (860, 230), "oryginal": (980, 440), "END": (1200, 245),
}
STYLE = {  # status -> (background, border)
    "idle": ("#f8f9fa", "#ced4da"), "running": ("#fff4e6", "#f08c00"), "done": ("#ebfbee", "#2f9e44"),
    "error": ("#fff5f5", "#e03131"), "skipped": ("#f8f9fa", "#e9ecef"),
}
BADGE = {"idle": "⚪ czeka", "running": "🟠 pracuje", "done": "🟢 gotowe", "error": "🔴 błąd", "skipped": "⚪ pominięty"}
EDGE_COLOR = {"idle": "#ced4da", "taken": "#2f9e44", "active": "#f08c00"}
TAIL = 160  # characters of the text being written shown in a node


def _fmt(seconds: float) -> str:
    return f"{seconds:.1f} s".replace(".", ",")


def node_content(n: dict, now: float | None) -> str:
    """Markdown inside a node: title, status line, and the agent's output (or the text being written)."""
    if n["id"] in ("START", "END"):
        return f"**{n['label']}**"
    status = BADGE.get(n["status"], n["status"])
    if n["status"] == "running" and n.get("started") is not None and now is not None:
        status += f" · ⏱ {_fmt(now - n['started'])}"
        if n.get("tokens"):
            status += f" · ✍️ {n['tokens']} tok"
    elif n.get("seconds"):
        status += f" · {_fmt(n['seconds'])}"
    if n["status"] == "running":
        body = n["output"] if n.get("writing") else "⏳ czeka na model…"
        body = ("…" + body[-TAIL:]) if len(body) > TAIL else body
        body = f"`{body}▍`" if n.get("writing") else body
    else:
        body = n.get("output", "")
    return f"**{n['label']}**  \n{status}  \n{body}"


def node_style(n: dict) -> dict:
    bg, border = STYLE.get(n["status"], STYLE["idle"])
    small = n["id"] in ("START", "END")
    style = {"background": bg, "border": f"2px solid {border}", "borderRadius": "12px",
             "width": "120px" if small else "260px", "fontSize": "13px", "textAlign": "left" if not small else "center",
             "padding": "8px", "transition": "all .4s"}
    if n["status"] == "running":
        style["boxShadow"] = "0 0 0 4px rgba(240,140,0,.35), 0 0 18px rgba(240,140,0,.55)"
    if n["status"] == "skipped":
        style["opacity"] = 0.45
    if n.get("selected"):
        style["outline"] = "3px solid #1c7ed6"
    return style


def to_state(data: dict, positions: dict | None = None) -> StreamlitFlowState:
    """flow_data(...) -> React Flow state. `positions` keeps nodes where the user dragged them."""
    positions = positions or {}
    nodes = []
    for n in data["nodes"]:
        node_type = "input" if n["id"] == "START" else "output" if n["id"] == "END" else "default"
        nodes.append(StreamlitFlowNode(
            id=n["id"], pos=positions.get(n["id"], POS[n["id"]]), data={"content": node_content(n, data["now"])},
            node_type=node_type, source_position="right", target_position="left",
            selectable=True, draggable=True, style=node_style(n)))
    edges = []
    for e in data["edges"]:
        color = EDGE_COLOR[e["state"]]
        edges.append(StreamlitFlowEdge(
            id=f"{e['from']}-{e['to']}", source=e["from"], target=e["to"], edge_type="default",
            animated=e["state"] == "active", label=e["label"], label_show_bg=bool(e["label"]),
            label_style={"fontWeight": 700, "fill": color if e["state"] != "idle" else "#868e96"},
            marker_end={"type": "arrowclosed", "color": color},
            style={"stroke": color, "strokeWidth": 2 if e["state"] == "idle" else 3.5}))
    return StreamlitFlowState(nodes=nodes, edges=edges)


def flow_graph(data: dict, *, key: str, positions: dict | None = None) -> StreamlitFlowState:
    """Draw / update the graph in place (same key). Returns the state; .selected_id = clicked node."""
    return streamlit_flow(key, to_state(data, positions), height=620, fit_view=True, show_controls=True,
                          show_minimap=False, get_node_on_click=True, pan_on_drag=True, allow_zoom=True,
                          min_zoom=0.3, hide_watermark=True)
