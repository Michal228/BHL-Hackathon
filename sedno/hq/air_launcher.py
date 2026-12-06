"""Run the local ether, headquarters API, and Dyspozytor ACP in one Air process."""

import asyncio
import logging
from contextlib import ExitStack
from threading import Thread

from acp import run_agent
from acp.stdio import stdio_streams

from sedno.agents.operator import OperatorAgent
from sedno.common.llm import VAR, config
from sedno.link.udp import UdpLink
from sedno.node.local_ollama import ensure_local_ollama
from sedno.sim.eter import EtherServer

from .acp_server import HeadquartersAgent
from .api import HeadquartersServer
from .client import HeadquartersClient
from .db import Database
from .models import Role
from .service import Headquarters
from .settings import api_address, configure_codec, database_path, ether_port


async def main():
    # Bind stdio before creating any background services. Only ACP may write to stdout.
    output_stream, input_stream = await stdio_streams()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    configure_codec()
    if config()["ollama"].rstrip("/") == "http://127.0.0.1:11434":
        try:
            await asyncio.to_thread(ensure_local_ollama)
        except (RuntimeError, OSError) as exc:
            logging.warning("Ollama niedostępna: %s", exc)
    cfg = config().get("eter", {})
    with ExitStack() as stack:
        stack.enter_context(EtherServer(
            node_port=ether_port("wezel"), hq_port=ether_port("sztab"),
            http_port=int(cfg.get("http", 7070)), mode=cfg.get("tryb", "lora"),
            log_path=VAR / "eter" / "frames.jsonl",
        ))
        link = stack.enter_context(UdpLink(ether_port("sztab")))
        if not await asyncio.to_thread(link.wait_ready):
            raise RuntimeError("Eter nie zarejestrował centrali.")
        headquarters = Headquarters(Database(database_path()), link)
        headquarters.start()
        address = api_address()
        server = stack.enter_context(HeadquartersServer(address, headquarters))
        thread = Thread(target=server.serve_forever, name="sedno-hq-api", daemon=True)
        thread.start()
        try:
            agent = HeadquartersAgent(Role.OPER, HeadquartersClient(address, Role.OPER), OperatorAgent())
            await run_agent(agent, input_stream, output_stream)
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
