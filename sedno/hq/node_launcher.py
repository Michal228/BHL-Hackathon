"""Attach the existing node ACP agent to the ether for the full demo."""

import asyncio

from acp import run_agent
from acp.stdio import stdio_streams

from sedno.link.udp import UdpLink
from sedno.node.acp_server import NodeAgent, wczytaj_model_ac

from .settings import ether_port


async def main():
    output_stream, input_stream = await stdio_streams()
    error = wczytaj_model_ac()
    if error:
        raise SystemExit(f"Model AC węzła: {error}")
    agent = NodeAgent()
    with UdpLink(ether_port("wezel")) as link:
        agent.link = link
        # NodeAgent registers this callback on its own link during construction.
        link.on_receive(agent._on_receive)
        if not await asyncio.to_thread(link.wait_ready):
            raise SystemExit("Brak połączenia z eterem. Uruchom python -m sedno.sim.eter.")
        await run_agent(agent, input_stream, output_stream)


if __name__ == "__main__":
    asyncio.run(main())
