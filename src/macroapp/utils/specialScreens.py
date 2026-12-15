from utils.screen import Screen

# Screens with preset must have labels

class PlayingScreen(Screen):
    def __init__(self):
        super().__init__()
        self.areas["start"] = None
        self.areas["replay"] = None
        self.areas["next"] = None
        