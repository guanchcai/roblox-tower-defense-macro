import copy
import time
from dataclasses import dataclass

import cv2
import mss
import numpy as np
from rapidocr import RapidOCR
from rapidocr.ch_ppocr_rec.typings import TextRecInput
from rapidocr.utils.process_img import get_rotate_crop_image

from macroapp.vision.area import Area, AreaType
from macroapp.vision.roblox_window import capture_roblox

# RapidOCR's default enlarges every image until its short side is 736 px before
# looking for text, so reading a small saved spot cost as much as a whole
# window (1.3 s instead of 0.17 s). Only shrink images, and only big ones.
OCR_PARAMS = {"Det.limit_type": "max", "Det.limit_side_len": 2000}

# ...but the text finder is unreliable on very small pictures: it read a
# saved spot's "Play" as "lay" at one margin and fine at others. Pictures with
# a short side below this are enlarged first, which read it at every margin
MIN_SIDE = 192

# What read_window_biggest_first remembers of the window: its text boxes are
# looked for again after this many seconds...
WINDOW_TEXT_AGE = 2.0
# ...and a box found again within this many pixels of where it was keeps the
# text read in it, without reading it again
SAME_BOX = 3


@dataclass
class _Box:
    corners: object             # RapidOCR's corner points, in the picture it was found in
    place: tuple                # (x, y, w, h) on screen
    read: tuple | None = None   # (text, confidence), once read


@dataclass
class _Seen:
    region: tuple    # (x, y, w, h) on screen
    taken: float     # time.monotonic() of the picture
    image: object    # the picture, as the boxes were found in it
    boxes: list      # _Box, biggest text first


def _box_area(corners, offset_x, offset_y, text="", scale=1.0):
    """RapidOCR's 4 corner points, in a picture enlarged `scale` times, as an
    Area in screen coordinates."""
    xs = [int(p[0] / scale) for p in corners]
    ys = [int(p[1] / scale) for p in corners]
    bx, by = min(xs), min(ys)
    return Area(text, offset_x + bx, offset_y + by, max(xs) - bx, max(ys) - by,
                AreaType.READABLE, text)


def _read_before(place, old):
    """What was read in the box of `old` (a list of _Box) at `place`, give or
    take SAME_BOX pixels, or None if there was none or it wasn't read."""
    for box in old:
        if box.read is not None and all(abs(a - b) <= SAME_BOX for a, b in zip(place, box.place)):
            return box.read
    return None


def _enlarged(image):
    """`image` scaled up so its short side is at least MIN_SIDE, and how many times."""
    scale = MIN_SIDE / min(image.shape[:2])
    if scale <= 1:
        return image, 1.0
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC), scale


class ScreenReader:
    def __init__(self):
        self.engine = RapidOCR(params=OCR_PARAMS)
        self.sct = mss.MSS()

    def capture(self, x, y, w, h):
        """A picture of a region of the screen as a BGR numpy array.

        Inside the Roblox window it's taken from Roblox itself, so the macro
        can read Roblox while other windows are in front of it; anywhere else
        (or if that fails) it's a plain screenshot.
        """
        roblox = capture_roblox()
        if roblox is not None:
            window, image = roblox
            left, top = x - window.x, y - window.y
            if left >= 0 and top >= 0 and left + w <= window.w and top + h <= window.h:
                return image[top:top + h, left:left + w]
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
        image, scale, found = self._find_boxes(image)
        for corners in found:
            text, confidence = self._recognise(image, corners)
            if confidence >= min_confidence:
                yield _box_area(corners, offset_x, offset_y, text, scale)

    _seen = None  # _Seen: what read_window_biggest_first last saw

    def read_window_biggest_first(self, x, y, w, h, min_confidence=0.4):
        """read_biggest_first for the whole Roblox window, remembering what it saw.

        Reads within WINDOW_TEXT_AGE seconds of each other share one picture:
        a box one of them read isn't read again, so looking for text that
        isn't there reads the window once, not on every check. After that the
        window's boxes are found again; one in the same place as before (within
        SAME_BOX pixels) keeps its text without being read, the rest are new,
        and boxes no longer there are forgotten. So new text in exactly the
        place of old text goes unnoticed until its box changes.
        """
        seen = self._seen
        region = (x, y, w, h)
        if seen is None or seen.region != region or time.monotonic() - seen.taken >= WINDOW_TEXT_AGE:
            old = seen.boxes if seen is not None and seen.region == region else []
            taken = time.monotonic()
            image, scale, found = self._find_boxes(self.capture(x, y, w, h))
            boxes = []
            for corners in found:
                area = _box_area(corners, x, y, scale=scale)
                place = (area.x, area.y, area.w, area.h)
                boxes.append(_Box(corners, place, _read_before(place, old)))
            seen = self._seen = _Seen(region, taken, image, boxes)
        for box in seen.boxes:
            if box.read is None:
                box.read = self._recognise(seen.image, box.corners)
            text, confidence = box.read
            if confidence >= min_confidence:
                yield Area(text, *box.place, AreaType.READABLE, text)

    def _find_boxes(self, image):
        """Where `image` has text: the picture they're in (see _enlarged), how
        many times it was enlarged, and the boxes' corners, biggest text first.
        This is the quick part; reading what a box says is _recognise."""
        # RapidOCR keeps use_det/use_cls/use_rec from one call to the next, so
        # every call says all three
        image, scale = _enlarged(image)
        found = self.engine(image, use_det=True, use_cls=False, use_rec=False)
        if found.boxes is None:
            return image, scale, []
        return image, scale, sorted(found.boxes, reverse=True,
                                    key=lambda c: max(p[1] for p in c) - min(p[1] for p in c))

    def _recognise(self, image, corners):
        """(text, confidence) of one box from _find_boxes.

        One box at a time: reading several pads each to the widest of them,
        and sorted by height that padding is big (whole window: 10 s, vs
        13.5 s six at a time). RapidOCR has no public way to read only some
        boxes, so this uses its recogniser directly (checked against rapidocr 3.10).
        """
        crop = get_rotate_crop_image(image, copy.deepcopy(corners))
        result = self.engine._load_rec_model()(TextRecInput(img=[crop]))
        return result.txts[0], result.scores[0]

    def read_image(self, image, offset_x=0, offset_y=0, min_confidence=0.4):
        """OCR an already captured image. Offsets convert boxes to screen coordinates."""
        image, scale = _enlarged(image)
        result = self.engine(image, use_det=True, use_cls=True, use_rec=True)
        if result.boxes is None:  # no text found
            return []

        return [_box_area(corners, offset_x, offset_y, text, scale)
                for corners, text, confidence in zip(result.boxes, result.txts, result.scores)
                if confidence >= min_confidence]
