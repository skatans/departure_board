"""Preview and Waveshare display adapters"""

import logging
import os
import sys

from PIL import Image


class PreviewDisplay:
    width = 800
    height = 480

    def __init__(self, publisher):
        self.publisher = publisher

    def display(self, black, red):
        self.publisher(
            black=Image.frombytes("1", (self.width, self.height), black),
            red=Image.frombytes("1", (self.width, self.height), red),
            width=self.width,
            height=self.height,
        )

    def getbuffer(self, image):
        return image.tobytes()

    def init(self):
        logging.info("Preview mode: no physical display")

    def init_partial(self):
        pass

    def display_partial(self, black, x_start, y_start, x_end, y_end):
        pass

    def sleep(self):
        pass

    def wake(self):
        pass

    def shutdown(self):
        pass


class WaveshareDisplay:
    def __init__(self, epd, epdconfig):
        self.epd = epd
        self.epdconfig = epdconfig
        self.width = epd.width
        self.height = epd.height

    def display(self, black, red):
        self.epd.display(black, red)

    def getbuffer(self, image):
        return self.epd.getbuffer(image)

    def init(self):
        self.epd.init()

    def init_partial(self):
        self.epd.init_part()

    def display_partial(self, black, x_start, y_start, x_end, y_end):
        self.epd.display_Partial(
            black, x_start, y_start, x_end, y_end
        )

    def sleep(self):
        self.epd.sleep()

    def wake(self):
        self.epd.init()

    def shutdown(self):
        try:
            self.sleep()
        finally:
            self.epdconfig.module_exit(cleanup=True)


def create_display(preview_mode, projects_dir, libdir):
    """Create the preview or physical display adapter"""

    if preview_mode:
        if projects_dir not in sys.path:
            sys.path.append(projects_dir)

        from epd_preview import publish
        return PreviewDisplay(publish)

    if libdir not in sys.path:
        sys.path.insert(0, libdir)

    from waveshare_epd import epd7in5b_V2

    return WaveshareDisplay(
        epd7in5b_V2.EPD(),
        epd7in5b_V2.epdconfig,
    )


def get_aligned_partial_region(image, region):
    """Return a byte-aligned partial image and its coordinates"""

    left, top, right, bottom = region

    left = (left // 8) * 8
    right = ((right + 7) // 8) * 8

    region = (left, top, right, bottom)

    return image.crop(region).tobytes("raw"), region
