"""Unit tests for ScreenReader's logic, with RapidOCR and mss faked.

Run with:
    python tests/screenReaderUnitTests.py

(tests/screenReaderTests.py is different: it runs the real OCR on images in
tests/assets and shows what it read.)
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

import utils.screenReader as screenReader  # noqa: E402
from utils.screenReader import OCR_PARAMS, ScreenReader  # noqa: E402


def corners(x, y, w, h):
    """A box as RapidOCR gives it: 4 corner points, as a numpy array."""
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], dtype=np.float32)


class FakeEngine:
    """Stands in for RapidOCR. `boxes` is [(x, y, w, h, text, confidence)].

    Each box is painted on the image in its own shade, so the fake recogniser
    can tell from a crop which box it was given."""

    def __init__(self, boxes):
        self.boxes = boxes
        self.calls = []        # the keyword arguments of every engine call
        self.recognised = []   # texts the recogniser was asked for, in order

    def image(self, w=400, h=300):
        image = np.zeros((h, w, 3), dtype=np.uint8)
        for i, (x, y, bw, bh, _, _) in enumerate(self.boxes):
            image[y:y + bh, x:x + bw] = 10 * (i + 1)
        return image

    def __call__(self, image, **kwargs):
        self.calls.append(kwargs)
        if not self.boxes:
            return SimpleNamespace(boxes=None, txts=None, scores=None)
        return SimpleNamespace(boxes=[corners(*b[:4]) for b in self.boxes],
                               txts=[b[4] for b in self.boxes],
                               scores=[b[5] for b in self.boxes])

    def _load_rec_model(self):
        def recognise(rec_input):
            txts, scores = [], []
            for crop in rec_input.img:
                i = int(round(crop.mean() / 10)) - 1
                txts.append(self.boxes[i][4])
                scores.append(self.boxes[i][5])
                self.recognised.append(self.boxes[i][4])
            return SimpleNamespace(txts=txts, scores=scores)
        return recognise


def reader_with(engine):
    reader = ScreenReader.__new__(ScreenReader)  # skip __init__: no real OCR or mss
    reader.engine = engine
    return reader


BOXES = [(10, 10, 60, 20, "small", 0.9),
         (100, 50, 120, 60, "Play", 0.95),
         (10, 200, 100, 40, "medium", 0.9)]


class TestBiggestFirst(unittest.TestCase):
    def test_biggest_text_first_with_offsets(self):
        engine = FakeEngine(BOXES)
        reader = reader_with(engine)
        got = list(reader.read_image_biggest_first(engine.image(), 1000, 500))
        self.assertEqual([a.content for a in got], ["Play", "medium", "small"])
        self.assertEqual((got[0].x, got[0].y, got[0].w, got[0].h), (1100, 550, 120, 60))

    def test_reads_only_what_is_asked_for(self):
        engine = FakeEngine(BOXES)
        reading = reader_with(engine).read_image_biggest_first(engine.image())
        self.assertEqual(next(reading).content, "Play")
        reading.close()
        self.assertEqual(engine.recognised, ["Play"])

    def test_low_confidence_skipped(self):
        engine = FakeEngine(BOXES + [(250, 150, 100, 80, "smudge", 0.2)])
        got = list(reader_with(engine).read_image_biggest_first(engine.image()))
        self.assertNotIn("smudge", [a.content for a in got])

    def test_no_text(self):
        engine = FakeEngine([])
        self.assertEqual(list(reader_with(engine).read_image_biggest_first(engine.image())), [])

    def test_read_biggest_first_screenshots_the_region(self):
        engine = FakeEngine(BOXES)
        reader = reader_with(engine)
        with mock.patch.object(reader, "capture", return_value=engine.image()) as capture:
            got = list(reader.read_biggest_first(5, 6, 400, 300))
        capture.assert_called_once_with(5, 6, 400, 300)
        self.assertEqual(got[0].x, 105)


class TestEngineSettings(unittest.TestCase):
    def test_every_call_says_all_three_steps(self):
        # RapidOCR remembers use_det/use_cls/use_rec between calls: a
        # detection-only search once left read() with no text at all
        engine = FakeEngine(BOXES)
        reader = reader_with(engine)
        list(reader.read_image_biggest_first(engine.image()))
        reader.read_image(engine.image())
        for kwargs in engine.calls:
            self.assertEqual(set(kwargs) & {"use_det", "use_cls", "use_rec"},
                             {"use_det", "use_cls", "use_rec"}, kwargs)
        self.assertEqual(engine.calls[-1], {"use_det": True, "use_cls": True, "use_rec": True})

    def test_read_image_still_reads_text_after_a_biggest_first_read(self):
        engine = FakeEngine(BOXES)
        reader = reader_with(engine)
        list(reader.read_image_biggest_first(engine.image()))
        self.assertEqual(sorted(a.content for a in reader.read_image(engine.image())),
                         ["Play", "medium", "small"])

    def test_small_images_not_enlarged(self):
        with mock.patch.object(screenReader, "RapidOCR") as rapidocr, \
                mock.patch.object(screenReader.mss, "MSS"):
            ScreenReader()
        rapidocr.assert_called_once_with(params=OCR_PARAMS)
        self.assertEqual(OCR_PARAMS["Det.limit_type"], "max")


if __name__ == "__main__":
    unittest.main()
