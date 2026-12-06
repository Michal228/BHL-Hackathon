"""Attach the existing node ACP agent to the ether for the full demo."""

import asyncio
import logging

from acp import run_agent
from acp.stdio import stdio_streams

from sedno.link.udp import UdpLink
from sedno.node.acp_server import NodeAgent, wczytaj_model_ac
from sedno.node.local_ollama import ensure_local_ollama
from sedno.common.llm import config

from .settings import ether_port


async def main():
    output_stream, input_stream = await stdio_streams()
    error = wczytaj_model_ac()
    if error:
        raise SystemExit(f"Model AC węzła: {error}")
    if config()["ollama"].rstrip("/") == "http://127.0.0.1:11434":
        try:
            await asyncio.to_thread(ensure_local_ollama)
        except (RuntimeError, OSError) as exc:
            logging.warning("Ollama niedostępna: %s", exc)
    agent = NodeAgent()
    with UdpLink(ether_port("wezel")) as link:
        agent.link = link
        # NodeAgent registers this callback on its own link during construction.
        link.on_receive(agent._on_receive)
        # The node may be opened before Dyspozytor. UdpLink keeps registering and
        # starts its reliable outbox as soon as the local ether appears.
        await run_agent(agent, input_stream, output_stream)


if __name__ == "__main__":
    asyncio.run(main())
