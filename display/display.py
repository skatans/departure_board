"""E-paper display areas and refresh coordinator"""

import logging
import time
from datetime import datetime

from PIL import Image, ImageDraw

from display.drivers import get_aligned_partial_region

FULL_REFRESH_INTERVAL = 600


def clear_area(image, region):
    """Clear a rectangular area of an image"""
    left, top, right, bottom = region
    ImageDraw.Draw(image).rectangle(
        (left, top, right - 1, bottom - 1),
        fill=255,
    )


class ClockArea:
    region = (580, 24, 800, 104)

    def __init__(self, width, font):
        self.width = width
        self.font = font

    def draw(self, image):
        clear_area(image, self.region)

        draw = ImageDraw.Draw(image)
        text = datetime.now().astimezone().strftime("%H:%M")
        bbox = draw.textbbox((0, 0), text, font=self.font)
        x = self.width - (bbox[2] - bbox[0]) - 30

        draw.text((x, 35), text, font=self.font, fill=0)


class DepartureArea:
    region = (520, 168, 800, 436)

    def __init__(self, font):
        self.font = font

    def build_rows(self, departures):
        """Group upcoming departures by route and destination"""
        rows = {}

        for departure in sorted(
            departures,
            key=lambda item: item["departure_at"],
        ):
            key = (
                departure["transport_mode"],
                departure["line"],
                departure["destination"],
            )

            if key not in rows:
                rows[key] = {"key": key, "group": []}

            if len(rows[key]["group"]) < 3:
                rows[key]["group"].append(departure)

        return list(rows.values())[:5]

    def draw(self, black, red, departures):
        """Draw departure times, routes and countdowns"""
        draw = ImageDraw.Draw(black)
        draw_red = ImageDraw.Draw(red)

        if not departures:
            draw.text(
                (30, 175),
                "Inga avgångar hittades",
                font=self.font,
                fill=0,
            )
            return

        for index, row in enumerate(self.build_rows(departures)):
            y = 175 + index * 52
            _, line, destination = row["key"]
            group = row["group"]

            draw.text((30, y), group[0]["time"], font=self.font, fill=0)
            draw_red.text((125, y), line, font=self.font, fill=0)

            if len(destination) > 20:
                destination = destination[:19] + "..."

            draw.text((220, y), destination, font=self.font, fill=0)

            countdowns = "  ".join(
                f"{item['minutes']} min" for item in group
            )
            draw.text((520, y), countdowns, font=self.font, fill=0)

    def refresh_countdowns(self, image, departures):
        """Redraw only departure countdowns"""
        clear_area(image, self.region)
        draw = ImageDraw.Draw(image)

        for index, row in enumerate(self.build_rows(departures)):
            y = 175 + index * 52
            countdowns = "  ".join(
                f"{item['minutes']} min" for item in row["group"]
            )
            draw.text((520, y), countdowns, font=self.font, fill=0)


class WeatherArea:
    def __init__(self, font, font_huge):
        self.font = font
        self.font_huge = font_huge

    def draw(self, black, red, weather):
        """Draw temperatures and precipitation forecast"""
        draw = ImageDraw.Draw(black)
        draw_red = ImageDraw.Draw(red)

        current = weather["current_temp"]
        low = weather["today_low"]
        high = weather["today_high"]

        draw.text(
            (30, 35),
            "--°" if current is None else f"{current:.1f}°",
            font=self.font_huge,
            fill=0,
        )
        draw.text(
            (150, 40),
            "--°" if high is None else f"H {high:.0f}°",
            font=self.font,
            fill=0,
        )
        draw.text(
            (150, 70),
            "--°" if low is None else f"L {low:.0f}°",
            font=self.font,
            fill=0,
        )

        left, right, bottom = 220, 500, 125
        draw.line((left, bottom, right, bottom), fill=0)

        rain = weather["rain_values"]
        max_rain = max(max(rain), 0.1)

        points = [
            (
                left + int(i * (right - left) / (len(rain) - 1)),
                bottom - int(value / max_rain * 70),
            )
            for i, value in enumerate(rain)
        ]

        if len(points) > 1:
            draw_red.line(points, fill=0, width=3)

        for minutes in (30, 60, 90):
            x = left + int((right - left) * minutes / 90)
            bbox = draw.textbbox((0, 0), str(minutes), font=self.font)
            width = bbox[2] - bbox[0]
            x -= width if minutes == 90 else width // 2

            draw.text((x, bottom + 3), str(minutes), font=self.font, fill=0)


class DepartureBoard:
    def __init__(self, display, font, font_huge, preview_mode=False):
        self.display = display
        self.width = display.width
        self.height = display.height
        self.preview_mode = preview_mode

        self.clock = ClockArea(self.width, font_huge)
        self.departures = DepartureArea(font)
        self.weather = WeatherArea(font, font_huge)

        self.weather_data = None
        self.base_black = None
        self.base_red = None
        self.partial_mode = False
        self.last_full_refresh = 0
        self.displayed_row_signature = None

        try:
            self.display.init()
        except Exception:
            try:
                self.display.shutdown()
            except Exception:
                logging.exception(
                    "Could not clean up failed display initialization"
                )
            raise

    def refresh(self, departures, weather_data):
        """Choose between full and partial display refreshes."""
        weather_changed = weather_data != self.weather_data
        rows_changed = (
            self.get_row_signature(departures)
            != self.displayed_row_signature
        )
        refresh_due = (
            time.monotonic() - self.last_full_refresh
            >= FULL_REFRESH_INTERVAL
        )

        if (
            self.base_black is None
            or weather_changed
            or rows_changed
            or refresh_due
        ):
            self._refresh_full(departures, weather_data)
        else:
            self._refresh_dynamic(departures)

    def _refresh_full(self, departures, weather_data):
        """Redraw the complete display"""
        if self.partial_mode and not self.preview_mode:
            self.display.init()
            self.partial_mode = False

        self.weather_data = weather_data.copy()

        black = Image.new("1", (self.width, self.height), 255)
        red = Image.new("1", (self.width, self.height), 255)

        self.weather.draw(black, red, self.weather_data)
        self.clock.draw(black)
        self.departures.draw(black, red, departures)

        logging.info("Updating e-Paper display...")
        self.display.display(
            self.display.getbuffer(black),
            self.display.getbuffer(red),
        )

        self.base_black = black.copy()
        self.base_red = red.copy()
        self.displayed_row_signature = self.get_row_signature(departures)
        self.last_full_refresh = time.monotonic()

    def _refresh_dynamic(self, departures):
        """Update clock and countdowns using partial refresh"""
        if self.base_black is None:
            return

        black = self.base_black.copy()
        self.clock.draw(black)
        self.departures.refresh_countdowns(black, departures)

        if self.preview_mode:
            self.display.display(
                self.display.getbuffer(black),
                self.display.getbuffer(self.base_red),
            )
        else:
            if not self.partial_mode:
                self.display.init_partial()
                self.partial_mode = True

            for area in (self.departures, self.clock):
                buffer, region = get_aligned_partial_region(
                    black,
                    area.region,
                )
                self.display.display_partial(buffer, *region)

        self.base_black = black.copy()

    def get_row_signature(self, departures):
        """Identify changes to the visible departure rows"""
        return tuple(
            (row["key"], row["group"][0]["time"])
            for row in self.departures.build_rows(departures)
        )

    def shutdown(self):
        """Shut down the display."""
        self.display.shutdown()
