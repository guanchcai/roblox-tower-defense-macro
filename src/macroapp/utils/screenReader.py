import mss
import numpy as np
from rapidocr import RapidOCR

from utils.area import Area
from utils.areaTypes import AreaType


class ScreenReader:
    def __init__(self):
        self.engine = RapidOCR()
        self.sct = mss.MSS()

    def capture(self, x, y, w, h):
        """Screenshot a region of the screen as a BGR numpy array."""
        shot = self.sct.grab({"left": x, "top": y, "width": w, "height": h})
        return np.array(shot)[:, :, :3]  # drop the alpha channel

    def read(self, x, y, w, h, min_confidence=0.4):
        """Read all text inside a screen region.

        Returns a list of Areas in screen coordinates, each boxing one piece of
        text, with the text in `content`.
        """
        image = self.capture(x, y, w, h)
        return self.read_image(image, x, y, min_confidence)

    def read_area(self, area, **kwargs):
        return self.read(area.x, area.y, area.w, area.h, **kwargs)

    def find(self, text, x, y, w, h, **kwargs):
        """Return the first box whose text contains `text` (case-insensitive), or None."""
        # TODO: two buttons with the same text on screen at once (e.g. two "Play"s,
        # rare) can't be told apart: this returns whichever is read first. Fix later
        # by giving buttons unique names separate from their text, picking the match
        # closest to the button's stored position, and reporting rather than guessing
        # when there's no stored position yet.
        for found in self.read(x, y, w, h, **kwargs):
            if text.lower() in found.content.lower():
                return found
        return None

    def read_image(self, image, offset_x=0, offset_y=0, min_confidence=0.4):
        """OCR an already captured image. Offsets convert boxes to screen coordinates."""
        result = self.engine(image)
        if result.boxes is None:  # no text found
            return []

        results = []
        for corners, text, confidence in zip(result.boxes, result.txts, result.scores):
            if confidence < min_confidence:
                continue

            # RapidOCR gives 4 corner points; turn them into x, y, w, h
            xs = [int(p[0]) for p in corners]
            ys = [int(p[1]) for p in corners]
            bx, by = min(xs), min(ys)
            bw, bh = max(xs) - bx, max(ys) - by

            results.append(Area(text, offset_x + bx, offset_y + by, bw, bh,
                                AreaType.READABLE, text))
        return results
