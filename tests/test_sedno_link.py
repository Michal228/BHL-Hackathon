import json
import time
from collections import deque
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from sedno.common import codec
from sedno.common.crc import CrcError
from sedno.common.models import Ack, Sluzba, Typ, Wiadomosc
from sedno.link.airtime import airtime_seconds
from sedno.link.api import MemoryLink, ReliableLink
from sedno.link.frames import MTU, Reassembler, fragment
from sedno.link.udp import UdpLink
from sedno.sim.eter import Ether, EtherServer


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def message(number=1, text="Tamka 12", *, original=False):
    return Wiadomosc(Typ.ZGL, 7, number, text, oryginal=original)


def test_fragmentation_boundary_crc_and_out_of_order(ac_model):
    packet = codec.encode(message(text="0" * 150))
    frames = fragment(packet)
    assert len(frames) > 2
    assert len(frames[0]) == MTU
    receiver = Reassembler()
    damaged = frames[0][:-1] + bytes([frames[0][-1] ^ 1])
    with pytest.raises(CrcError):
        receiver.accept(damaged, 0)
    for frame in reversed(frames[1:]):
        assert receiver.accept(frame, 0) is None
        assert receiver.accept(frame, 0) is None
    assert receiver.accept(frames[0], 0) == packet
    assert codec.decode(packet) == message(text="0" * 150)
    header = packet[:3]
    assert fragment(header.ljust(51, b"\x00")) == (header.ljust(51, b"\x00"),)
    assert list(map(len, fragment(header.ljust(52, b"\x00")))) == [51, 17]


def test_memory_link_delivers_and_pairs(ac_model):
    sender, receiver = MemoryLink.pair()
    received = []
    receiver.on_receive(received.append)
    packet = message()
    id = sender.submit(packet)
    assert sender.delivery(id) == {"status": "delivered", "attempts": 1}
    assert received == [packet]
    loopback = MemoryLink()
    loopback.on_receive(received.append)
    assert loopback.delivery(loopback.submit(packet))["status"] == "delivered"
    assert received == [packet, packet]


@pytest.mark.parametrize("drop_ack", [False, True])
def test_retry_with_lost_fragment_or_ack_and_no_duplicate_callback(ac_model, drop_ack):
    clock = Clock()
    to_sender, to_receiver = deque(), deque()
    sender = ReliableLink(to_receiver.append, clock=clock)
    receiver = ReliableLink(to_sender.append, clock=clock)
    received = []
    receiver.on_receive(received.append)
    packet = message(text="x" * 150)
    id = sender.submit(packet)
    sender.tick()
    if not drop_ack:
        to_receiver.popleft()
    while to_receiver:
        receiver.receive(to_receiver.popleft())
    receiver.tick()
    assert len(to_sender) == int(drop_ack)
    to_sender.clear()
    clock.now += 60
    sender.tick()
    while to_receiver:
        receiver.receive(to_receiver.popleft())
    receiver.tick()
    sender.receive(to_sender.popleft())
    assert received == [packet]
    assert sender.delivery(id) == {"status": "delivered", "attempts": 2}


def test_failure_after_three_retries(ac_model):
    clock = Clock()
    frames = []
    sender = ReliableLink(frames.append, clock=clock)
    id = sender.submit(message())
    for _ in range(5):
        sender.tick()
        clock.now += 60
    assert len(frames) == 4
    assert sender.delivery(id) == {"status": "failed", "attempts": 4}


def test_priorities_and_service_replies_with_same_wire_id(ac_model, tmp_path):
    clock = Clock()
    forwarded = []

    def forward(side, frame):
        forwarded.append(frame)
        return True

    ether = Ether(forward, tmp_path / "log", clock=clock, mode="dobry")
    request = message()
    reply_a = Wiadomosc(Typ.ODP, 7, 1, "w wodzie", Sluzba.PSP)
    reply_b = Wiadomosc(Typ.ODP, 7, 1, "ranny", Sluzba.PRM)
    for packet in (request, reply_a, Ack(7, 1)):
        ether.submit(0, codec.encode(packet))
    ether.advance()
    assert [codec.decode(frame) for frame in forwarded] == [Ack(7, 1), reply_a, request]

    sender, receiver = MemoryLink.pair()
    seen = []
    receiver.on_receive(seen.append)
    assert sender.delivery(sender.submit(reply_a))["status"] == "delivered"
    assert sender.delivery(sender.submit(reply_b))["status"] == "delivered"
    assert seen == [reply_a, reply_b]


def test_tail_of_previous_retry_does_not_block_next_fragmented_reply(ac_model):
    clock = Clock()
    receiver = ReliableLink(lambda frame: None, clock=clock)
    received = []
    receiver.on_receive(received.append)
    first = Wiadomosc(Typ.ODP, 7, 1, "x" * 150, Sluzba.PSP)
    second = Wiadomosc(Typ.ODP, 7, 1, "y" * 200, Sluzba.PRM)
    first_frames = fragment(codec.encode(first))
    for frame in (*first_frames[1:], *first_frames, *fragment(codec.encode(second))):
        receiver.receive(frame)
    assert received == [first, second]


def test_lora_integration_delivers_ten_messages(ac_model, tmp_path):
    clock = Clock()
    endpoints = []
    log_path = tmp_path / "frames.jsonl"

    def forward(side, frame):
        endpoints[side].receive(frame)
        return True

    ether = Ether(forward, log_path, seed=42, clock=clock)
    endpoints.extend(
        ReliableLink(lambda frame, side=side: ether.submit(side, frame), clock=clock)
        for side in (0, 1)
    )
    node, hq = endpoints
    at_node, at_hq = [], []
    node.on_receive(at_node.append)
    hq.on_receive(at_hq.append)
    reports = [message(index) for index in range(4)]
    reports.append(message(4, " ".join(["Żółć 🚒"] * 130), original=True))
    replies = [
        Wiadomosc(Typ.ODP, 7, index, "ranny w wodzie", Sluzba.PSP) for index in range(5)
    ]

    delivered = []
    for link, packets in [(node, reports), (hq, replies)]:
        for packet in packets:
            id = link.submit(packet)
            for _ in range(20_000):
                node.tick()
                hq.tick()
                ether.advance()
                state = link.delivery(id)
                if state["status"] in ("delivered", "failed"):
                    break
                clock.now += 0.1
            assert state["status"] == "delivered"
            delivered.append(state)
    assert at_hq == reports
    assert at_node == replies
    assert any(state["attempts"] > 1 for state in delivered)
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(delivered) == 10
    assert any(record["reason"] == "loss" for record in records)
    assert any(record["bytes"] == MTU for record in records)
    assert all(record["bytes"] <= MTU and record["mode"] == "lora" for record in records)
    assert all(record["airtime_s"] == airtime_seconds(record["bytes"]) for record in records)


def test_airtime_and_lora_mtu(tmp_path):
    assert airtime_seconds(4) == pytest.approx(0.827392)
    assert airtime_seconds(51) == pytest.approx(2.465792)
    log_path = tmp_path / "frames.jsonl"
    ether = Ether(lambda side, frame: pytest.fail("oversized frame forwarded"), log_path)
    ether.submit(0, b"\x00" * 52)
    ether.advance()
    assert json.loads(log_path.read_text(encoding="utf-8"))["reason"] == "mtu"


def test_udp_and_http_service_on_loopback(ac_model, tmp_path):
    with EtherServer(node_port=0, hq_port=0, http_port=0, seed=1,
                     log_path=tmp_path / "udp.jsonl") as server:
        with UdpLink(server.udp_ports[0]) as node, UdpLink(server.udp_ports[1]) as hq:
            assert node.wait_ready() and hq.wait_ready()
            url = f"http://127.0.0.1:{server.http_port}/mode"
            with pytest.raises(HTTPError) as error:
                urlopen(Request(url, data=b'{"mode":"bad"}'), timeout=2)
            assert error.value.code == 400
            error.value.close()
            with urlopen(Request(url, data=b'{"mode":"dobry"}'), timeout=2) as response:
                assert json.load(response) == {"mode": "dobry"}
            received = []
            hq.on_receive(received.append)
            packet = message()
            id = node.submit(packet)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and node.delivery(id)["status"] != "delivered":
                time.sleep(0.01)
            assert node.delivery(id) == {"status": "delivered", "attempts": 1}
            assert received == [packet]
