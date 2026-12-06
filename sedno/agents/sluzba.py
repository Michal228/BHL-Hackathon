"""Prepare a service reply using the same verified shortening as the node."""

from dataclasses import dataclass, replace
from uuid import uuid4

from sedno.agents.shrink import WynikSkrotu, skroc, slowa
from sedno.common import codec, stats
from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.hq.models import Role


@dataclass(frozen=True)
class ReplyPreview:
    token: str
    result: WynikSkrotu
    stats: dict

    def submission(self) -> dict:
        return {
            "token": self.token, "text": self.result.skrot,
            "original": self.result.wariant == "oryginal", "stats": self.stats,
        }


class ServiceAgent:
    def __init__(self, shorten=skroc, encode=codec.encode):
        self.shorten = shorten
        self.encode = encode

    async def preview(self, role: Role, case: dict, text: str, *, on_event=None) -> ReplyPreview:
        result = await self.shorten(text, on_event=on_event)
        if result.wariant != "oryginal" and slowa(result.skrot) > 62:
            result = replace(result, skrot=result.oryginal, wariant="oryginal")
        message = Wiadomosc(
            Typ.ODP, case["wezel"], case["nr"], result.skrot,
            Sluzba[role], result.wariant == "oryginal",
        )
        return ReplyPreview(uuid4().hex, result, stats.staty(result, self.encode(message)))
