from utils.areaTypes import AreaType
from dataclasses import dataclass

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
