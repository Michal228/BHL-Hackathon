"""Values shared by the headquarters application and its clients."""

from enum import StrEnum


class Role(StrEnum):
    OPER = "OPER"
    PSP = "PSP"
    PRM = "PRM"
    POL = "POL"


class Priority(StrEnum):
    RED = "czerwony"
    YELLOW = "żółty"
    GREEN = "zielony"


class HQError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
