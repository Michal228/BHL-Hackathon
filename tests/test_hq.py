"""Headquarters storage, role boundaries and delivery behavior."""

import asyncio
import time
from threading import Thread

import pytest

from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.hq.api import HeadquartersServer
from sedno.hq.client import HeadquartersClient
from sedno.hq.db import Database
from sedno.hq.models import HQError, Priority, Role
from sedno.hq.service import Headquarters
from sedno.link.api import MemoryLink
from sedno.link.udp import UdpLink
from sedno.sim.eter import EtherServer


def incoming(nr=3, text="Tamka 12"):
    return Wiadomosc(Typ.ZGL, 7, nr, text)


def start_hq(tmp_path, link):
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()
    return hq


def test_persistence_repeat_and_wire_number_wrap(tmp_path, ac_model):
    _, link = MemoryLink.pair()
    hq = start_hq(tmp_path, link)
    hq.receive(incoming())
    restarted = start_hq(tmp_path, link)
    restarted.receive(incoming())
    assert [case["id"] for case in restarted.queue(Role.OPER)] == [1]
    for offset in range(1, 256):
        restarted.receive(incoming((3 + offset) % 256))
    restarted.receive(incoming())
    assert restarted.queue(Role.OPER)[-1]["id"] == 257
    assert len(restarted.queue(Role.OPER)) == 257


def test_routing_history_and_reply_idempotency(tmp_path, ac_model):
    node, link = MemoryLink.pair()
    hq = start_hq(tmp_path, link)
    seen = []
    node.on_receive(seen.append)
    assert node.delivery(node.submit(incoming()))["status"] == "delivered"
    assert hq.queue(Role.PRM) == []
    proposal = hq.propose(Role.OPER, 1, Priority.RED, [Role.PRM], "Pilna sprawa.")
    with pytest.raises(HQError) as denied:
        hq.decide(Role.PRM, 1, Priority.YELLOW, [Role.PRM], 0)
    assert denied.value.status == 403
    assert hq.decide(Role.OPER, 1, Priority.YELLOW, [Role.PRM, Role.PSP], 0, proposal["id"])["revision"] == 1
    assert hq.statistics(Role.OPER) == {"decisions": 1, "with_proposal": 1, "agreed": 0}
    with pytest.raises(HQError) as stale:
        hq.decide(Role.OPER, 1, Priority.GREEN, [Role.PRM], 0)
    assert stale.value.status == 409
    with pytest.raises(HQError):
        hq.detail(Role.POL, 1)
    assert hq.transfer(Role.PSP, 1, Role.POL) == {"added": True}
    assert hq.transfer(Role.PSP, 1, Role.POL) == {"added": False}
    assert len(hq.queue(Role.POL)) == 1
    payload = {"token": "preview-1", "text": "Pomoc jest w drodze", "original": False, "stats": {}}
    assert hq.send_reply(Role.PRM, 1, **payload)["status"] == "delivered"
    assert hq.send_reply(Role.PRM, 1, **payload)["status"] == "delivered"
    assert seen == [Wiadomosc(Typ.ODP, 7, 3, payload["text"], Sluzba.PRM)]
    assert hq.detail(Role.PSP, 1)["replies"][0]["text"] == payload["text"]
    assert [event["kind"] for event in hq.events(Role.POL)] == ["decision", "transfer", "reply", "reply"]
    assert start_hq(tmp_path, link).detail(Role.PRM, 1)["replies"][0]["status"] == "delivered"


def test_pending_delivery_is_unknown_after_restart(tmp_path, ac_model):
    node, link = MemoryLink.pair()
    hq = start_hq(tmp_path, link)
    node.submit(incoming())
    hq.decide(Role.OPER, 1, Priority.RED, [Role.PRM], 0)
    # The node has no receive callback, so it will not acknowledge the reply.
    result = hq.send_reply(Role.PRM, 1, "preview", "Pomoc jest w drodze", False, {})
    assert result["status"] == "sending"
    _, replacement = MemoryLink.pair()
    restarted = start_hq(tmp_path, replacement)
    assert restarted.detail(Role.PRM, 1)["replies"][0]["status"] == "unknown"


@pytest.mark.parametrize("mode", ["dobry", "lora"])
def test_http_and_udp_round_trip(tmp_path, ac_model, mode):
    with EtherServer(node_port=0, hq_port=0, http_port=0, mode=mode, seed=3,
                     log_path=tmp_path / "frames.jsonl") as ether:
        with UdpLink(ether.udp_ports[0]) as node, UdpLink(ether.udp_ports[1]) as link:
            hq = start_hq(tmp_path, link)
            received = []
            node.on_receive(received.append)
            assert node.wait_ready() and link.wait_ready()
            with HeadquartersServer(("127.0.0.1", 0), hq) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()

                async def scenario():
                    operator = HeadquartersClient(server.server_address, Role.OPER)
                    service = HeadquartersClient(server.server_address, Role.PSP)
                    node.submit(incoming())
                    deadline = time.monotonic() + 15
                    while not await operator.request("queue"):
                        assert time.monotonic() < deadline
                        await asyncio.sleep(0.1)
                    await operator.request("decide", case_id=1, priority=Priority.RED,
                                           services=[Role.PSP], revision=0)
                    await service.request("reply", case_id=1, token="preview", text="Straż w drodze",
                                          original=False, stats={})
                    deadline = time.monotonic() + 15
                    while (await service.request("detail", case_id=1))["replies"][0]["status"] != "delivered":
                        assert time.monotonic() < deadline
                        await asyncio.sleep(0.1)

                try:
                    asyncio.run(scenario())
                    assert received == [Wiadomosc(Typ.ODP, 7, 3, "Straż w drodze", Sluzba.PSP)]
                finally:
                    server.shutdown()
                    thread.join()


def test_closing_an_intervention(tmp_path, ac_model):
    from sedno.hq.service import Headquarters
    from sedno.hq.db import Database
    from sedno.link.api import MemoryLink
    from sedno.common.models import Typ, Wiadomosc
    node, link = MemoryLink.pair()
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()
    node.submit(Wiadomosc(Typ.ZGL, 1, 1, "tamka 12 pożar"))
    hq.decide(Role.OPER, 1, Priority.RED, [Role.PSP], 0)
    assert hq.close(Role.OPER, 1) == {"closed": True}
    assert hq.close(Role.OPER, 1) == {"closed": False}
    assert hq.queue(Role.OPER) == [] and hq.queue(Role.PSP) == []
    assert hq.board(Role.OPER)["closed"] == 1
    assert hq.detail(Role.OPER, 1)["closed_at"]          # history stays
    with pytest.raises(HQError):
        hq.close(Role.PSP, 1)
