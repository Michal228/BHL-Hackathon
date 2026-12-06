"""Client for the local headquarters API."""

import httpx

from .models import HQError, Role


class HeadquartersClient:
    def __init__(self, address: tuple[str, int], role: Role):
        self.base_url = f"http://{address[0]}:{address[1]}"
        self.role = role

    async def request(self, action: str, **params):
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=10, trust_env=False) as client:
                response = await client.post(f"/{action}", json={"role": self.role, **params})
            data = response.json()
        except (httpx.HTTPError, ValueError):
            raise HQError(503, "API centrali jest niedostępne.") from None
        if response.is_error:
            raise HQError(response.status_code, data["error"])
        return data
