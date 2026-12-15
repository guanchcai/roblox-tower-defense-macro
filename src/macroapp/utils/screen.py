from utils.area import Area

class Screen:
    def __init__(self):
        # Region of areas
        self.areas = {}

    def add_area(self, label, x, y, w, h, type, content = None):
        self.areas[label] = Area(label, x, y, w, h, type, content)