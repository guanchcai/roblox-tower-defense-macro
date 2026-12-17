from dataclasses import dataclass
from enum import Enum


class AreaType(Enum):
    BUTTON = 0
    READABLE = 1
    READABLE_BUTTON = 2


# A box area with anchor on the top left
@dataclass(frozen=True)
class Area:
    label: str
    x: int
    y: int
    w: int
    h: int
    area_type: AreaType
    content: str | None = None

    @property
    def center(self):
        """The middle of the area as a whole pixel (x, y), e.g. where to click it."""
        return self.x + self.w // 2, self.y + self.h // 2
