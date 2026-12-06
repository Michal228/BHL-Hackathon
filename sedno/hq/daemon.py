"""Entrypoint for the headquarters database, radio link and HTTP API."""

import logging

from sedno.link.udp import UdpLink

from .api import HeadquartersServer
from .db import Database
from .service import Headquarters
from .settings import api_address, configure_codec, database_path, ether_port


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    configure_codec()
    address = api_address()
    database = Database(database_path())
    with UdpLink(ether_port("sztab")) as link, HeadquartersServer(address, Headquarters(database, link)) as server:
        server.headquarters.start()
        if not link.wait_ready():
            raise SystemExit("Brak połączenia z eterem. Uruchom python -m sedno.sim.eter.")
        logging.info("Centrala SEDNO działa na %s:%d", *address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
