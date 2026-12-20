
#!/usr/bin/env python3
"""Entry point for the e-paper departure board."""

import logging
import os
import sys
import time
from datetime import datetime

import requests
from PIL import ImageFont

from config import (
    API_KEY,
    ALLOWED_DEPARTURES,
    DEPARTURE_MINUTES_CUTOFF,
    SITE_IDS,
    WEATHER_LAT,
    WEATHER_LON,
    WEATHER_UPDATE_INTERVAL,
)
from display.display import DepartureBoard
from display.drivers import create_display
from services.departures import DepartureRateLimit, DepartureService
from services.weather import WeatherService


APP_DIR = os.path.dirname(os.path.realpath(__file__))
PROJECTS_DIR = os.path.dirname(APP_DIR)
PIC_DIR = os.path.join(APP_DIR, "pic")
LIB_DIR = os.path.join(APP_DIR, "lib")

UPDATE_INTERVAL = 600
PREVIEW_MODE = "--preview" in sys.argv


def schedule_next_dynamic_update():
    """Return a monotonic deadline for the next minute"""
    now = datetime.now().astimezone()
    seconds = 60 - now.second - now.microsecond / 1_000_000
    return time.monotonic() + seconds


class DepartureBoardApp:
    def __init__(self):
        self.departure_service = DepartureService(
            API_KEY,
            ALLOWED_DEPARTURES,
            minutes_cutoff=DEPARTURE_MINUTES_CUTOFF,
        )
        self.weather_service = WeatherService(
            WEATHER_LAT,
            WEATHER_LON,
            cache_ttl=WEATHER_UPDATE_INTERVAL,
        )

        font_path = os.path.join(PIC_DIR, "Font.ttc")
        display = create_display(PREVIEW_MODE, PROJECTS_DIR, LIB_DIR)

        self.board = DepartureBoard(
            display,
            ImageFont.truetype(font_path, 24),
            ImageFont.truetype(font_path, 64),
            preview_mode=PREVIEW_MODE,
        )

        self.departures = []
        self.weather_data = self.weather_service.empty_weather()

        self.rate_limit_retried = False
        self.next_fetch = 0
        self.next_dynamic_update = 0
        self.next_weather_fetch = 0

    def initialize(self):
        """Load cached data and render the initial board"""
        logging.info("Starting departure board")

        self.departures, updated_at = self.departure_service.load_cache()

        if self.departures and updated_at:
            age = time.time() - updated_at.timestamp()

            if 0 <= age < UPDATE_INTERVAL:
                self.next_fetch = time.monotonic() + UPDATE_INTERVAL - age
                logging.info("Using cached departures (%d seconds old)", age)
            else:
                logging.info("Departure cache is stale")

        self.weather_data = self.weather_service.refresh()

        self.refresh_board()

        self.next_dynamic_update = schedule_next_dynamic_update()
        self.next_weather_fetch = time.monotonic() + WEATHER_UPDATE_INTERVAL

    def run(self):
        """Run the application update loop"""
        while True:
            now = time.monotonic()

            if now >= self.next_fetch:
                self.update_departures()

            if now >= self.next_dynamic_update:
                self.update_dynamic_fields()

            if now >= self.next_weather_fetch:
                self.update_weather()

            next_update = min(
                self.next_fetch,
                self.next_dynamic_update,
                self.next_weather_fetch,
            )

            time.sleep(max(0.01, min(1, next_update - time.monotonic())))

    def update_departures(self):
        """Fetch, cache and display new departures"""
        retry_delay = UPDATE_INTERVAL

        try:
            logging.info("Fetching departures...")
            departures = self.departure_service.get_departures(SITE_IDS)

        except DepartureRateLimit as error:
            if self.rate_limit_retried:
                logging.error("SL rate limit persisted; retrying later")
                self.rate_limit_retried = False
            else:
                self.rate_limit_retried = True
                retry_delay = max(1, error.retry_after)
                logging.warning("SL rate limit; retrying in %s seconds", retry_delay)

        except requests.RequestException as error:
            self.rate_limit_retried = False
            logging.error("SL API error: %s", error)
            self.refresh_board()

        except Exception:
            self.rate_limit_retried = False
            logging.exception("Departure fetch error")

        else:
            self.rate_limit_retried = False
            self.departures = departures

            try:
                self.departure_service.save_cache(departures)
            except Exception:
                logging.exception("Could not save departure cache")

            self.refresh_board()

        self.next_fetch = time.monotonic() + retry_delay

    def refresh_board(self):
        """Pass current data to the board for rendering"""
        try:
            live = self.departure_service.get_live_departures(self.departures)
            self.board.refresh(live, self.weather_data)
        except Exception:
            logging.exception("Could not display departures")

    def update_weather(self):
        """Refresh weather and update the board"""
        try:
            logging.info("Refreshing weather...")
            self.weather_data = self.weather_service.refresh()
            self.refresh_board()
        except Exception:
            logging.exception("Weather update failed")
        finally:
            self.next_weather_fetch = time.monotonic() + WEATHER_UPDATE_INTERVAL

    def update_dynamic_fields(self):
        """Refresh current data; the board chooses full or partial refresh"""
        try:
            self.refresh_board()
        finally:
            self.next_dynamic_update = schedule_next_dynamic_update()

    def shutdown(self):
        """Release display and network resources."""
        try:
            self.board.shutdown()
            logging.info("Display sleeping")
        except Exception:
            logging.exception("Could not shut down display")

        try:
            self.weather_service.close()
        except Exception:
            logging.exception("Could not close weather service")


def main():
    logging.basicConfig(level=logging.INFO)
    app = DepartureBoardApp()

    try:
        app.initialize()
        app.run()
    except KeyboardInterrupt:
        logging.info("Stopping departure board...")
    except Exception:
        logging.exception("Fatal error")
        raise
    finally:
        app.shutdown()


if __name__ == "__main__":
    main()
