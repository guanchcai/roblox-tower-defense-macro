import copy

import mss
import numpy as np
from rapidocr import RapidOCR
from rapidocr.ch_ppocr_rec.typings import TextRecInput
from rapidocr.utils.process_img import get_rotate_crop_image

from utils.area import Area
from utils.areaTypes import AreaType

# RapidOCR's default enlarges every image until its short side is 736 px before
# looking for text, so reading a small saved spot cost as much as a whole
# window (1.3 s instead of 0.17 s). Only shrink images, and only big ones.
OCR_PARAMS = {"Det.limit_type": "max", "Det.limit_side_len": 2000}

# Boxes read at a time by read_biggest_first. Reading in batches pads every
# box to the widest in the batch, and sorting by height (not width) makes that
# padding big, so one at a time was fastest (whole window: 10 s vs 13.5 s for 6)
RECOGNISE_BATCH = 1


def _box_area(corners, offset_x, offset_y, text=""):
    """RapidOCR's 4 corner points as an Area in screen coordinates."""
    xs = [int(p[0]) for p in corners]
    ys = [int(p[1]) for p in corners]
    bx, by = min(xs), min(ys)
    return Area(text, offset_x + bx, offset_y + by, max(xs) - bx, max(ys) - by,
                AreaType.READABLE, text)


class ScreenReader:
    def __init__(self):
        self.engine = RapidOCR(params=OCR_PARAMS)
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

    def read_biggest_first(self, x, y, w, h, min_confidence=0.4):
        """Like read, but hands back each box as soon as it's read, biggest
        text first, so a caller looking for something can stop early.

        Finding where text is takes about 1-2 s for a whole window; reading
        what each box says is the slow part (about 5 s for a busy screen), and
        stopping early skips most of it. Buttons have big text, so they tend to
        come first.
        """
        image = self.capture(x, y, w, h)
        yield from self.read_image_biggest_first(image, x, y, min_confidence)

    def read_image_biggest_first(self, image, offset_x=0, offset_y=0, min_confidence=0.4):
        """read_biggest_first on an already captured image."""
        # RapidOCR keeps use_det/use_cls/use_rec from one call to the next, so
        # every call says all three
        found = self.engine(image, use_det=True, use_cls=False, use_rec=False)
        if found.boxes is None:
            return
        corners = sorted(found.boxes, key=lambda c: max(p[1] for p in c) - min(p[1] for p in c),
                         reverse=True)
        # RapidOCR has no public way to read only some boxes, so this uses its
        # recogniser directly (checked against rapidocr 3.10)
        recogniser = self.engine._load_rec_model()
        for start in range(0, len(corners), RECOGNISE_BATCH):
            batch = corners[start:start + RECOGNISE_BATCH]
            crops = [get_rotate_crop_image(image, copy.deepcopy(c)) for c in batch]
            result = recogniser(TextRecInput(img=crops))
            for c, text, confidence in zip(batch, result.txts, result.scores):
                if confidence >= min_confidence:
                    yield _box_area(c, offset_x, offset_y, text)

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
        result = self.engine(image, use_det=True, use_cls=True, use_rec=True)
        if result.boxes is None:  # no text found
            return []

        return [_box_area(corners, offset_x, offset_y, text)
                for corners, text, confidence in zip(result.boxes, result.txts, result.scores)
                if confidence >= min_confidence]
