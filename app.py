#!/usr/bin/python
# -*- coding:utf-8 -*-

import requests
import time
import sys
import os
import json
import logging

from datetime import datetime

# PATHS
APP_DIR = os.path.dirname(os.path.realpath(__file__))
PROJECTS_DIR = os.path.dirname(APP_DIR)

picdir = os.path.join(APP_DIR, 'pic')
libdir = os.path.join(APP_DIR, 'lib')

# If preview mode, add the projects directory to the path so we can import epd_preview
# preview mode needs the epd_preview module to function
PREVIEW_MODE = (
    '--preview' in sys.argv
    # could also be enabled by setting the environment variable EPD_MODE=preview
    #or os.environ.get('EPD_MODE', '').lower() == 'preview'
)

if PREVIEW_MODE:
    sys.path.append(PROJECTS_DIR)

from PIL import Image, ImageDraw, ImageFont

# --------------------------------------------------
# Select preview or physical display driver based on the mode
# Define a mock display class for preview mode
# or import the physical display driver for normal mode
# --------------------------------------------------
if PREVIEW_MODE:
    from epd_preview import publish

    # a mock display that simulates the e-Paper display in preview mode
    class PreviewDisplay:
        width = 800
        height = 480

        # display the black and red buffers in the preview window
        def display(self, black_buffer, red_buffer):
            publish(
                black=Image.frombytes('1', (self.width, self.height), black_buffer),
                red=Image.frombytes('1', (self.width, self.height), red_buffer),
                width=self.width,
                height=self.height,
            )

        # convert the image to a byte buffer for display
        def getbuffer(self, image):
            return image.tobytes()

        def init(self):
            logging.info("Preview mode: physical display not initialized")

        def init_part(self):
            logging.info("Preview mode: partial refresh is simulated")

        def display_Partial(self, black_buffer, x_start, y_start, x_end, y_end):
            pass

        def sleep(self):
            pass

    # in preview mode, no need to import the physical display driver, so set epd7in5b_V2 to None
    epd7in5b_V2 = None
else:
    if os.path.exists(libdir):
        sys.path.insert(0, libdir)
    from waveshare_epd import epd7in5b_V2

# --------------------------------------------------
# SETTINGS
# --------------------------------------------------

from config import API_KEY, ALLOWED_DEPARTURES, SITE_IDS, STATION_NAME, SUBTITLE

# Function to get the API URL for a given site ID
def get_api_url(site_id):
    return (
        "https://realtime-api.trafiklab.se/v1/"
        f"departures/{site_id}?key={API_KEY}"
    )

# Fetch new departure data every 10 minutes
UPDATE_INTERVAL = 600
# Recalculate clock/countdowns every minute without fetching data
DYNAMIC_UPDATE_INTERVAL = 60
# Keep track of the last successful departures to display in case of API errors
last_departures = []

logging.basicConfig(level=logging.INFO)

epd = None
board = None
font_title = None
font = None


def departure_is_allowed(transport_mode, line, destination):
    if ALLOWED_DEPARTURES is None:
        return True

    if (transport_mode, line) in ALLOWED_DEPARTURES:
        return True

    return (transport_mode, line, destination) in ALLOWED_DEPARTURES


# --------------------------------------------------
# GET DEPARTURES FROM SL API
# --------------------------------------------------

def get_departures_for_site(site_id):

    # try fetching the departures (limited to two attempts for now)
    for attempt in range(2):
        response = requests.get(
            get_api_url(site_id),
            timeout=15
        )

        # Handle rate limiting by retrying after the specified time
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            try:
                wait_seconds = int(retry_after)
            except (TypeError, ValueError):
                wait_seconds = 60

            if attempt == 0:
                logging.warning(
                    "SL API rate limit reached; retrying in %s seconds",
                    wait_seconds
                )
                time.sleep(wait_seconds)
                continue

        response.raise_for_status()
        break

    # yay departures from the response
    data = response.json()
    departures = data.get("departures", [])

    # current time in the local timezone
    now = datetime.now().astimezone()
    # filtered, refined departures are collecter here
    results = []

    for dep in departures:
        # skip canceled departures
        if dep.get("canceled"):
            continue

        # convert the expected departure time from ISO format to a datetime object
        expected = datetime.fromisoformat(
            dep["realtime"]
        ).astimezone()

        # calculate minutes until departure
        minutes = int((expected - now).total_seconds() / 60)

        # Only get departures that are more than 5 minutes away
        if minutes > 5:
            # parse info from this departure item
            transport_mode = dep["route"]["transport_mode"]
            line = dep["route"]["designation"]
            destination = dep["route"]["destination"]["name"]

            # filter departures based on the whitelist if it's set
            if not departure_is_allowed(transport_mode, line, destination):
                continue

            # add departure to refined results list
            results.append({
                "time": expected.strftime("%H:%M"),
                "minutes": minutes,
                "destination": destination,
                "line": line,
                "transport_mode": transport_mode,
                "departure_at": expected
            })

    # sort the departures by minutes until departure
    results.sort(key=lambda x: x["minutes"])

    return results


def get_departures(site_ids):
    # fetch each configured stop and combine the normalized departure results
    if isinstance(site_ids, str):
        site_ids = [site_ids]

    results = []

    for site_id in site_ids:
        logging.info("Fetching departures for site %s...", site_id)
        results.extend(get_departures_for_site(site_id))

    # sort the combined list so the nearest departure is shown first
    results.sort(key=lambda x: x["departure_at"])
    return results


# --------------------------------------------------
# DRAW DEPARTURE BOARD
# --------------------------------------------------
'''
The board is 800 x 480 pixels. The coordinates are hardcoded right now as follows:
- The title is drawn at (30, 20)
- The subtitle is drawn at (30, 85)
    - these two could be replaced by weather forecast to have better use for the space
- The current time is drawn at (epd.width - 30, 35)
    - time should be refreshed every minute without fetching new data
- A horizontal line is drawn from (30, 145) to (epd.width - 30, 145)
- Then, the departure lines:
    - the departures are drawn starting at y=175, with each departure taking up 52 pixels in height.
    - the departure time is drawn at (30, y)
    - the line designation is drawn at (125, y)
    - the destination is drawn at (220, y)
    - the countdowns (minutes until departure) are drawn at (520, y)
        - these are updated every minute without fetching new data
'''

class HeaderArea:
    def __init__(self, width, height, title, subtitle, title_font, font):
        self.width = width
        self.height = height
        self.title = title
        self.subtitle = subtitle
        self.title_font = title_font
        self.font = font
        self.black = None
        self.red = None

    def draw(self):
        # draw static header elements only once
        if self.black is not None:
            return

        self.black = Image.new('1', (self.width, self.height), 255)
        self.red = Image.new('1', (self.width, self.height), 255)

        draw = ImageDraw.Draw(self.black)
        draw_red = ImageDraw.Draw(self.red)

        draw.text((30, 20), self.title, font=self.title_font, fill=0)
        draw_red.text((30, 85), self.subtitle, font=self.font, fill=0)
        draw.line((30, 145, self.width - 30, 145), fill=0, width=2)


class ClockArea:
    def __init__(self, width, font):
        self.width = width
        self.font = font
        self.region = (480, 0, 800, 140)

    def draw(self, black):
        left, top, right, bottom = self.region

        # Explicitly clear the entire clock area
        draw = ImageDraw.Draw(black)
        draw.rectangle(
            (left, top, right - 1, bottom - 1),
            fill=255
        )

        # Draw the new clock
        now = datetime.now().astimezone()
        time_text = now.strftime("%H:%M")

        bbox = draw.textbbox((0, 0), time_text, font=self.font)
        text_width = bbox[2] - bbox[0]

        x = self.width - text_width - 30
        y = 35

        draw.text(
            (x, y),
            time_text,
            font=self.font,
            fill=0
        )


class DepartureArea:
    def __init__(self, font):
        self.font = font
        # region is [left, top, right, bottom] for PIL crop and partial refresh
        self.region = (520, 168, 800, 436)

    def group_departures(self, departures):
        # group matching route and destination departures
        groups = {}
        for dep in departures:
            key = (
                dep["transport_mode"],
                dep["line"],
                dep["destination"]
            )
            if key not in groups:
                groups[key] = []
            if len(groups[key]) < 3:
                groups[key].append(dep)
        return groups

    def build_rows(self, departures):
        # build display rows once so time and countdown columns stay synchronized
        sorted_departures = sorted(departures, key=lambda dep: dep["departure_at"])
        rows = []

        for dep in sorted_departures:
            key = (
                dep["transport_mode"],
                dep["line"],
                dep["destination"]
            )

            row = next((item for item in rows if item["key"] == key), None)
            if row is None:
                row = {"key": key, "group": []}
                rows.append(row)

            if len(row["group"]) < 3:
                row["group"].append(dep)

        return rows[:5]

    def draw(self, black, red, departures):
        draw = ImageDraw.Draw(black)
        draw_red = ImageDraw.Draw(red)
        y = 175

        if not departures:
            draw.text((30, y), "Inga avganger hittades", font=self.font, fill=0)
            return

        for row in self.build_rows(departures):
            mode, line, destination = row["key"]
            group = row["group"]

            draw.text((30, y), group[0]["time"], font=self.font, fill=0)
            draw_red.text((125, y), line, font=self.font, fill=0)

            if len(destination) > 20:
                destination = destination[:19] + "..."
            draw.text((220, y), destination, font=self.font, fill=0)

            countdowns = "  ".join(
                str(dep["minutes"])+ " min" for dep in group
            )
            draw.text((520, y), countdowns, font=self.font, fill=0)
            y += 52

    def refresh_countdowns(self, black, departures):
        draw = ImageDraw.Draw(black)
        left, top, right, bottom = self.region
        draw.rectangle((left, top, right - 1, bottom - 1), fill=255)

        y = 175
        for row in self.build_rows(departures):
            group = row["group"]
            countdowns = "  ".join(
                str(dep["minutes"])+ " min" for dep in group
            )
            draw.text((520, y), countdowns, font=self.font, fill=0)
            y += 52


class DepartureBoard:
    def __init__(self, display, font_title, font):
        self.display = display
        self.width = display.width
        self.height = display.height
        self.header = HeaderArea(
            self.width, self.height, STATION_NAME, SUBTITLE,
            font_title, font
        )
        self.clock = ClockArea(self.width, font_title)
        self.departures = DepartureArea(font)
        self.base_black = None
        self.base_red = None
        self.dynamic_refresh_count = 0
        self.partial_mode = False
        self.displayed_row_signature = None

    def refresh_full(self, departures):
        # return to normal full-refresh mode if necessary
        if not PREVIEW_MODE and self.partial_mode:
            self.display.init()
            self.partial_mode = False

        live_departures = self.get_live_departures(departures)

        # create a complete black and red frame
        black = Image.new('1', (self.width, self.height), 255)
        red = Image.new('1', (self.width, self.height), 255)

        self.header.draw()
        if self.header.black is not None:
            black.paste(self.header.black, (0, 0))
            red.paste(self.header.red, (0, 0))

        self.clock.draw(black)
        self.departures.draw(black, red, live_departures)

        # keep a copy for minute refreshes
        self.base_black = black.copy()
        self.base_red = red.copy()
        self.displayed_row_signature = self.get_row_signature(live_departures)

        logging.info("Updating e-Paper display...")
        self.display.display(
            self.display.getbuffer(black),
            self.display.getbuffer(red)
        )

    def refresh_dynamic(self, departures):
        # copy the cached frame before changing dynamic values
        if self.base_black is None:
            return

        live_departures = self.get_live_departures(departures)
        live_signature = self.get_row_signature(live_departures)

        if live_signature != self.displayed_row_signature:
            self.dynamic_refresh_count = 0
            self.refresh_full(live_departures)
            return

        self.dynamic_refresh_count += 1

        # full refresh every ten minutes to remove accumulated ghosting
        if self.dynamic_refresh_count >= 10:
            self.dynamic_refresh_count = 0
            self.refresh_full(departures)
            return

        black = self.base_black.copy()
        red = self.base_red.copy()
        draw = ImageDraw.Draw(black)

        # clear old dynamic values before drawing the new minute values
        self.clock.draw(black)

        self.departures.refresh_countdowns(black, live_departures)

        if PREVIEW_MODE:
            self.display.display(
                self.display.getbuffer(black),
                self.display.getbuffer(red)
            )
        else:
            # partial refresh
            if not self.partial_mode:
                self.display.init_part()
                self.partial_mode = True

            clock_region = black.crop(self.clock.region)
            countdown_region = black.crop(self.departures.region)

            clock_left, clock_top, clock_right, clock_bottom = self.clock.region
            departure_left, departure_top, departure_right, departure_bottom = self.departures.region

            self.display.display_Partial(
                clock_region.tobytes(),
                clock_left,
                clock_top,
                clock_right,
                clock_bottom
            )
            self.display.display_Partial(
                countdown_region.tobytes(),
                departure_left,
                departure_top,
                departure_right,
                departure_bottom
            )

    def get_live_departures(self, departures):
        # recalculate countdowns and row order before drawing
        now = datetime.now().astimezone()
        live_departures = []

        for dep in departures:
            expected = dep.get("departure_at")
            if expected is None:
                continue

            minutes = int((expected - now).total_seconds() / 60)
            if minutes > 5:
                live_dep = dep.copy()
                live_dep["minutes"] = minutes
                live_dep["time"] = expected.strftime("%H:%M")
                live_departures.append(live_dep)

        live_departures.sort(key=lambda dep: dep["departure_at"])
        return live_departures

    def get_row_signature(self, departures):
        # include row order and first departure time, but not countdown-only changes
        signature = []

        for row in self.departures.build_rows(departures):
            signature.append((
                row["key"],
                row["group"][0]["time"]
            ))

        return tuple(signature)


# --------------------------------------------------
# DYNAMIC MINUTE UPDATE
# --------------------------------------------------


def seconds_until_next_minute():
    # calculate remaining wall-clock seconds until the next minute
    now = datetime.now().astimezone()
    seconds_into_minute = now.second + (now.microsecond / 1_000_000)
    return DYNAMIC_UPDATE_INTERVAL - seconds_into_minute


def schedule_next_dynamic_update():
    # schedule from monotonic time but align to wall-clock minute boundaries
    return time.monotonic() + seconds_until_next_minute()


# --------------------------------------------------
# CACHE
# --------------------------------------------------

# Cache successful API results locally so the board can start without a fresh fetch.
CACHE_FILE = os.path.join(APP_DIR, "departure_cache.json")


def save_departure_cache(departures):
    # save normalized departures as json with a fetch timestamp
    serializable_departures = []

    for dep in departures:
        cached_dep = dep.copy()
        departure_at = cached_dep.get("departure_at")
        if departure_at is not None:
            cached_dep["departure_at"] = departure_at.isoformat()
        serializable_departures.append(cached_dep)

    cache = {
        "updated_at": datetime.now().astimezone().isoformat(),
        "departures": serializable_departures,
    }

    temporary_file = CACHE_FILE + ".tmp"
    # write and rename atomically so readers never see a partial cache
    with open(temporary_file, "w", encoding="utf-8") as cache_file:
        json.dump(cache, cache_file, ensure_ascii=False, indent=2)
    os.replace(temporary_file, CACHE_FILE)


def load_departure_cache():
    # load cached departures and restore their departure datetimes
    if not os.path.exists(CACHE_FILE):
        # create an empty cache immediately; the first api fetch will populate it
        save_departure_cache([])
        logging.info("Created empty departure cache at %s", CACHE_FILE)

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as cache_file:
            cache = json.load(cache_file)

        updated_at = datetime.fromisoformat(
            cache["updated_at"].replace("Z", "+00:00")
        ).astimezone()

        now = datetime.now().astimezone()
        departures = []

        for dep in cache.get("departures", []):
            departure_at = datetime.fromisoformat(
                dep["departure_at"].replace("Z", "+00:00")
            ).astimezone()

            minutes = int((departure_at - now).total_seconds() / 60)
            if minutes > 5:
                cached_dep = dep.copy()
                cached_dep["departure_at"] = departure_at
                cached_dep["minutes"] = minutes
                cached_dep["time"] = departure_at.strftime("%H:%M")
                departures.append(cached_dep)

        departures.sort(key=lambda x: x["departure_at"])
        return departures, updated_at

    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
        logging.warning("Could not load departure cache: %s", error)
        return [], None


# --------------------------------------------------
# MAIN PROGRAM
# get and display the departures, errors shown in the log
# --------------------------------------------------

def main():
    global epd, font_title, font, board

    try:
        logging.info("Starting departure board")

        if PREVIEW_MODE:
            epd = PreviewDisplay()
            logging.info("Starting preview mode")
        else:
            epd = epd7in5b_V2.EPD()
            logging.info("Initialising display...")

        epd.init()
        font_title = ImageFont.truetype(os.path.join(picdir, 'Font.ttc'), 48)
        font = ImageFont.truetype(os.path.join(picdir, 'Font.ttc'), 24)
        board = DepartureBoard(epd, font_title, font)

        departures = []
        cached_departures, cached_updated_at = load_departure_cache()
        next_fetch = 0

        # use cache only while it is less than ten minutes old
        if cached_departures and cached_updated_at is not None:
            cache_age = (
                datetime.now().astimezone() - cached_updated_at
            ).total_seconds()

            if 0 <= cache_age < UPDATE_INTERVAL:
                departures = cached_departures
                last_departures[:] = departures
                logging.info(
                    "Using cached departure data (%d seconds old)",
                    int(cache_age)
                )
                board.refresh_full(departures)
                next_fetch = time.monotonic() + (UPDATE_INTERVAL - cache_age)
            else:
                logging.info("Departure cache is stale; fetching new data")

        next_dynamic_update = schedule_next_dynamic_update()

        while True:
            current_time = time.monotonic()

            if current_time >= next_fetch:
                try:
                    logging.info("Fetching new departure data...")

                    departures = get_departures(SITE_IDS)
                    # cache and display the latest successful fetch
                    last_departures[:] = departures
                    save_departure_cache(departures)
                    board.refresh_full(departures)

                except requests.RequestException as e:
                    logging.error("SL API error: %s", e)

                    if last_departures:
                        # fall back to the last successful departure list
                        departures = list(last_departures)
                        logging.info("Displaying last successful departure data")
                        board.refresh_full(departures)

                except Exception as e:
                    logging.exception("Update error: %s", e)

                next_fetch = time.monotonic() + UPDATE_INTERVAL

            if current_time >= next_dynamic_update:
                # refresh the clock and countdown values at the minute boundary
                logging.info("Refreshing dynamic fields...")
                if departures:
                    board.refresh_dynamic(departures)
                next_dynamic_update = schedule_next_dynamic_update()

            now_monotonic = time.monotonic()
            sleep_seconds = min(
                max(0, next_fetch - now_monotonic),
                max(0, next_dynamic_update - now_monotonic)
            )
            # sleep briefly but never miss a nearby scheduled update
            time.sleep(max(0.01, min(1, sleep_seconds)))

    except KeyboardInterrupt:
        logging.info("Stopping departure board...")

    except Exception:
        logging.exception("Fatal error")

    finally:
        if epd is not None:
            try:
                epd.sleep()
            except Exception:
                pass

            if not PREVIEW_MODE:
                epd7in5b_V2.epdconfig.module_exit(cleanup=True)

        logging.info("Display sleeping")


if __name__ == "__main__":
    # try to load departures from the cache at startup
    try:
        cached_departures, updated_at = load_departure_cache()

        if cached_departures:
            logging.info("Loaded %d departures from cache", len(cached_departures))
            for dep in cached_departures:
                print(
                    dep["time"],
                    "Line", dep["line"],
                    dep["destination"],
                    str(dep["minutes"])+ " min"
                )
        else:
            logging.info("No valid departures found in cache")

    except Exception as e:
        logging.exception("Error loading departure cache: %s", e)

    main()
