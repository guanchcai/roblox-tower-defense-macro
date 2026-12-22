"""Unit tests for ScreenReader's logic, with RapidOCR, mss and the Roblox
window faked.

Run with:
    python tests/test_screen_reader.py

(tests/bench/ocr_bench.py is different: it runs the real OCR on images in
tests/assets and shows what it read.)
"""
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

import macroapp.vision.screen_reader as screenReader
from macroapp.vision.area import Area, AreaType
from macroapp.vision.screen_reader import OCR_PARAMS, ScreenReader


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


class TestWindowText(unittest.TestCase):
    """read_window_biggest_first shares what it read for WINDOW_TEXT_AGE seconds,
    and after that keeps the texts of boxes that haven't moved."""

    REGION = (1000, 500, 400, 300)

    def setUp(self):
        self.engine = FakeEngine(list(BOXES))
        self.reader = reader_with(self.engine)
        self.clock = 0.0
        for patcher in (mock.patch.object(screenReader.time, "monotonic", lambda: self.clock),
                        mock.patch.object(self.reader, "capture", lambda *region: self.engine.image())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def read(self, stop_at=None):
        """The texts read, stopping after `stop_at` like a search that found it."""
        texts = []
        for box in self.reader.read_window_biggest_first(*self.REGION):
            texts.append(box.content)
            if box.content == stop_at:
                break
        return texts

    def finds(self):
        return sum(call["use_det"] and not call["use_rec"] for call in self.engine.calls)

    def test_reads_share_one_picture(self):
        self.assertEqual(self.read(stop_at="Play"), ["Play"])
        self.clock = 1.9
        self.assertEqual(self.read(), ["Play", "medium", "small"])
        self.assertEqual(self.engine.recognised, ["Play", "medium", "small"])  # Play read once
        self.assertEqual(self.finds(), 1)

    def test_in_screen_coordinates(self):
        box = next(self.reader.read_window_biggest_first(*self.REGION))
        self.assertEqual((box.x, box.y, box.w, box.h), (1100, 550, 120, 60))

    def test_later_keeps_the_text_of_boxes_still_there(self):
        self.read()
        self.engine.boxes = [BOXES[0], BOXES[1], (250, 150, 100, 30, "new", 0.9)]  # medium gone
        self.engine.recognised.clear()
        self.clock = 2.0
        self.assertEqual(self.read(), ["Play", "new", "small"])
        self.assertEqual(self.engine.recognised, ["new"])
        self.assertEqual(self.finds(), 2)

    def test_a_box_that_moved_is_read_again(self):
        x, y, w, h, text, confidence = BOXES[1]
        for dx, read_again in [(3, False), (4, True)]:
            with self.subTest(dx=dx):
                self.engine.boxes, self.reader._seen = list(BOXES), None
                self.read()
                self.engine.boxes = [(x + dx, y, w, h, text, confidence)]
                self.engine.recognised.clear()
                self.clock += 2
                self.read()
                self.assertEqual(self.engine.recognised, ["Play"] if read_again else [])

    def test_another_region_starts_again(self):
        self.read()
        self.engine.recognised.clear()
        list(self.reader.read_window_biggest_first(0, 0, 400, 300))
        self.assertEqual(self.engine.recognised, ["Play", "medium", "small"])

    def test_low_confidence_read_once_and_skipped(self):
        self.engine.boxes.append((250, 150, 100, 80, "smudge", 0.2))
        self.assertNotIn("smudge", self.read())
        self.assertNotIn("smudge", self.read())
        self.assertEqual(self.engine.recognised.count("smudge"), 1)


class SizeEngine(FakeEngine):
    """A FakeEngine that remembers the size of the last picture it was given."""
    def __call__(self, image, **kwargs):
        self.size = image.shape[:2]
        return super().__call__(image, **kwargs)


class TestSmallPictures(unittest.TestCase):
    # A 96x64 picture is read 3 times bigger (short side MIN_SIDE = 192), so
    # the engine's box at (30, 60) is at (10, 20) in the picture
    def test_enlarged_and_boxes_scaled_back(self):
        engine = SizeEngine([(30, 60, 150, 60, "Play", 0.9)])
        got = reader_with(engine).read_image(np.zeros((64, 96, 3), np.uint8), 1000, 500)
        self.assertEqual(engine.size, (192, 288))
        self.assertEqual([(a.x, a.y, a.w, a.h, a.content) for a in got], [(1010, 520, 50, 20, "Play")])

    def test_biggest_first_too(self):
        engine = SizeEngine([(30, 60, 150, 60, "Play", 0.9)])
        got = list(reader_with(engine).read_image_biggest_first(np.zeros((64, 96, 3), np.uint8)))
        self.assertEqual(engine.size, (192, 288))
        self.assertEqual([(a.x, a.y, a.w, a.h) for a in got], [(10, 20, 50, 20)])

    def test_big_pictures_left_alone(self):
        engine = SizeEngine(BOXES)
        reader_with(engine).read_image(engine.image())
        self.assertEqual(engine.size, (300, 400))


class TestCapture(unittest.TestCase):
    """Inside Roblox, capture crops the picture asked from the window itself;
    anywhere else it falls back to a screenshot."""

    WINDOW = Area("Roblox", 100, 50, 400, 300, AreaType.READABLE)

    def capture(self, x, y, w, h, roblox="window"):
        picture = np.arange(300 * 400 * 3, dtype=np.uint32).reshape(300, 400, 3)
        if roblox == "window":
            roblox = (self.WINDOW, picture)
        reader = ScreenReader.__new__(ScreenReader)
        reader.sct = mock.Mock()
        reader.sct.grab.return_value = np.full((h, w, 4), 7, dtype=np.uint8)
        with mock.patch.object(screenReader, "capture_roblox", return_value=roblox):
            return reader.capture(x, y, w, h), picture, reader.sct.grab

    def test_inside_roblox_crops_the_window_picture(self):
        got, picture, grab = self.capture(110, 70, 50, 40)
        np.testing.assert_array_equal(got, picture[20:60, 10:60])
        grab.assert_not_called()

    def test_whole_window(self):
        got, picture, grab = self.capture(100, 50, 400, 300)
        np.testing.assert_array_equal(got, picture)
        grab.assert_not_called()

    def test_partly_outside_roblox_is_a_screenshot(self):
        for region in [(90, 70, 50, 40), (110, 40, 50, 40), (460, 70, 50, 40), (110, 320, 50, 40)]:
            with self.subTest(region=region):
                got, _, grab = self.capture(*region)
                grab.assert_called_once()
                self.assertEqual(got.shape, (40, 50, 3))
                self.assertTrue((got == 7).all())

    def test_no_roblox_is_a_screenshot(self):
        got, _, grab = self.capture(110, 70, 50, 40, roblox=None)
        grab.assert_called_once_with({"left": 110, "top": 70, "width": 50, "height": 40})
        self.assertTrue((got == 7).all())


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
