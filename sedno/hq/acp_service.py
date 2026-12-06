"""Service commands and reply approval in Air."""

from sedno.common.stats import karta

from .models import HQError
from .presentation import NAMES, STATUSES, detail_text, parse_service, quote

COMMANDS = {
    "odpowiedz": "Przygotuj odpowiedź: /odpowiedz <id> <tekst>",
    "wyslij": "Wróć do zatwierdzenia ostatniego podglądu odpowiedzi",
    "przekaz": "Dodaj służbę: /przekaz <id> <PSP|PRM|POL>",
    "statystyki": "Pokaż statystyki odpowiedzi służby",
}


class ServiceChat:
    def __init__(self, chat, client, agent, role):
        self.chat, self.client, self.agent, self.role = chat, client, agent, role
        self.pending = None

    async def open(self, case):
        await self.chat.say(detail_text(case))

    async def reply(self, text, *, case_id=None):
        # Reuse the node's display of the shared shortening events and facts.
        from sedno.node.acp_server import opis_kroku, tabela_faktow, tytul_kroku

        case_id = self.chat.case_id if case_id is None else case_id
        if case_id is None:
            await self.chat.say("Najpierw otwórz zgłoszenie poleceniem /zgloszenie <id>.")
            return
        case = await self.client.request("detail", case_id=case_id)
        self.chat.case_id = case_id
        tools = {}

        async def progress(event):
            key = event["krok"], event.get("runda", 1)
            title = tytul_kroku(event)
            if event["faza"] == "start":
                tools[key] = await self.chat.start_tool(title)
                return
            tool = tools.pop(key, None) or await self.chat.start_tool(title)
            if "s" in event:
                title += f" · {event['s']:.1f} s"
            body = opis_kroku(event) if event["faza"] != "blad" else "Błąd skracania. Do podglądu trafia oryginał."
            await self.chat.finish_tool(tool, title, body, ok=event["faza"] != "blad")

        try:
            preview = await self.agent.preview(self.role, case, text, on_event=progress)
        finally:
            for tool in tools.values():
                await self.chat.finish_tool(tool, "Przerwano", "", ok=False)
        size = preview.stats["pakiet"]["bajty"]
        codec = await self.chat.start_tool("📦 Kodek", kind="other")
        await self.chat.finish_tool(codec, f"📦 Kodek · {size} B", "Nagłówek, odpowiedź i CRC")
        self.pending = case_id, preview
        await self.chat.say(f"**Odpowiedź do #{case_id}**\n\n{quote(preview.result.skrot)}\n\n"
                            f"**Fakty**\n\n{tabela_faktow(preview.result)}\n\n{quote(karta(preview.stats))}")
        await self.send()

    async def send(self):
        if self.pending is None:
            raise HQError(400, "Brak podglądu. Przygotuj najpierw odpowiedź.")
        case_id, preview = self.pending
        size = preview.stats["pakiet"]["bajty"]
        selected = await self.chat.permission(
            f"Wysłać odpowiedź do #{case_id} ({size} B)?", preview.result.skrot, [("send", "Wyślij")],
        )
        if selected is None:
            await self.chat.say("Odpowiedź pozostaje w podglądzie. Użyj /wyslij, aby wrócić do zatwierdzenia.")
            return
        result = await self.client.request("reply", case_id=case_id, **preview.submission())
        self.pending = None
        await self.chat.say(f"Odpowiedź do #{case_id} · {STATUSES[result['status']]}.")

    async def handle(self, command, rest):
        args = rest.split()
        if command == "odpowiedz" and len(args) >= 2:
            case, text = rest.split(maxsplit=1)
            await self.reply(text, case_id=int(case.removeprefix("#")))
        elif command == "wyslij" and not args:
            await self.send()
        elif command == "przekaz" and len(args) == 2:
            case_id, service = int(args[0].removeprefix("#")), parse_service(args[1])
            result = await self.client.request("transfer", case_id=case_id, service=service)
            text = f"Dodano służbę {NAMES[service]} do #{case_id}." if result["added"] else (
                f"Służba {NAMES[service]} ma już dostęp do #{case_id}."
            )
            await self.chat.say(text)
        elif command == "statystyki" and not args:
            stats = await self.client.request("statistics")
            states = [f"- {STATUSES[status]} · {count}" for status, count in stats["statuses"].items()]
            await self.chat.say("\n".join([
                f"**Odpowiedzi służby · {stats['replies']}**",
                *states,
                f"Dostarczone pakiety · {stats['packet_bytes']} B · {stats['airtime_seconds']:.1f} s LoRa",
            ]))
        else:
            await self.chat.say("Polecenia służby: /kolejka, /zgloszenie, /odpowiedz, /wyslij, /przekaz, /statystyki.")
