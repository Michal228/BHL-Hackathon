# SEDNO link and simulator

Start the local ether with `python -m sedno.sim.eter`. It binds to
`127.0.0.1`, with UDP ports 7001 for the node and 7002 for headquarters.
Send `{"mode":"lora"}` or `{"mode":"dobry"}` as a JSON POST to
`http://127.0.0.1:7070/mode`. The process appends delivery metadata to
`var/eter/frames.jsonl`. Use `--seed` for repeatable simulated losses and
`--log-path` to choose another log file.

Configure the same verified arithmetic model in each application process
before opening the link. See [the model format](ac_model_format.md).

```python
from time import sleep

from sedno.common.models import Typ, Wiadomosc
from sedno.link.udp import UdpLink

with UdpLink(7001) as link:
    link.on_receive(print)
    if not link.wait_ready():
        raise RuntimeError("local ether unavailable")
    delivery_id = link.submit(Wiadomosc(Typ.ZGL, 7, 1, "Tamka 12"))
    while (state := link.delivery(delivery_id))["status"] in ("queued", "sending"):
        sleep(0.1)
    print(state)
```

Keep the link open while polling for `delivered` or `failed`. Delivery
status also includes the number of transmission attempts. The receiver's
callback is synchronous and runs on the UDP worker, so keep it short.
A successful callback queues the ACK. A callback that raises leaves the
message eligible for another attempt. The link absorbs ACK packets.
Use `MemoryLink.pair()` for two in-process endpoints.

Packet fields are MSB-first. The packet body's zero padding precedes the
CRC byte. ODP uses six padding bits after the arithmetic payload and
has five bytes of overhead. In an original, the six-bit value 63
introduces an eight-bit word count for 0–254. Value 255 introduces the
complete word count in ULEB128. Each message supports up to 1 MiB of
decoded UTF-8.

Packets up to 51 B travel directly. A larger packet is split into parts
of up to 43 B. Each fragment has this byte layout:

| Bytes | Field |
|---|---|
| 1 | Type marker 3 (2 bits), packet type (2 bits), zero padding (4 bits) |
| 1 + 1 | Node and message number |
| 2 + 2 | Zero-based part index and total part count, big-endian |
| 1–43 | Packet bytes |
| 1 | CRC-8 over the fragment header and data |

A receiver validates the reassembled packet before delivering it and
acknowledges identical retransmissions without calling the callback again.
