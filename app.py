#!/usr/bin/python
# -*- coding:utf-8 -*-

import requests
import time
import sys
import os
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

from config import ALLOWED_DEPARTURES, SITE_ID, STATION_NAME

# Function to get the API URL for a given site ID
# Useful if we want to fetch several stations in the future
def get_api_url(site_id):
    return (
        "https://transport.integration.sl.se/v1/"
        f"sites/{site_id}/departures"
    )

# How often to update the display (in seconds)
UPDATE_INTERVAL = 300
# Keep track of the last successful departures to display in case of API errors
last_departures = []

logging.basicConfig(level=logging.INFO)

epd = None


def departure_is_allowed(transport_mode, line, destination):
    if ALLOWED_DEPARTURES is None:
        return True

    if (transport_mode, line) in ALLOWED_DEPARTURES:
        return True

    return (transport_mode, line, destination) in ALLOWED_DEPARTURES


# --------------------------------------------------
# GET DEPARTURES FROM SL API
# --------------------------------------------------

def get_departures(site_id):

    # try fetching the departures (limited to two attempts for now)
    for attempt in range(2):
        response = requests.get(
            get_api_url(site_id),
            params={
                "forecast": 60
            },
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
        # convert the expected departure time from ISO format to a datetime object
        expected = datetime.fromisoformat(
            dep["expected"].replace("Z", "+00:00")
        ).astimezone()

        # calculate minutes until departure
        minutes = int((expected - now).total_seconds() / 60)

        # Only get departures that are more than 5 minutes away
        if minutes > 5:
            # parse info from this departure item
            transport_mode = dep.get("line", {}).get("transport_mode", "")
            line = dep.get("line", {}).get("designation", "")
            destination = dep.get("destination", "")

            # filter departures based on the whitelist if it's set
            if not departure_is_allowed(transport_mode, line, destination):
                continue

            # add departure to refined results list
            results.append({
                "time": expected.strftime("%H:%M"),
                "minutes": minutes,
                "destination": dep.get("destination", ""),
                "line": dep.get("line", {}).get("designation", ""),
                "transport_mode": dep.get("line", {}).get("transport_mode", "")
            })

    # sort the departures by minutes until departure
    results.sort(key=lambda x: x["minutes"])

    return results


# --------------------------------------------------
# DRAW DEPARTURE BOARD
# --------------------------------------------------

def display_departures(departures):
    # the e-display object, global for main loop access
    global epd

    # create the images for the black and red layers
    black = Image.new('1', (epd.width, epd.height), 255)
    red = Image.new('1', (epd.width, epd.height), 255)

    # create drawing objects for the black and red layers
    draw = ImageDraw.Draw(black)
    draw_red = ImageDraw.Draw(red)

    # load fonts for title, main text, and small text
    font_title = ImageFont.truetype(os.path.join(picdir, 'Font.ttc'), 48)
    font = ImageFont.truetype(os.path.join(picdir, 'Font.ttc'), 24)
    font_small = ImageFont.truetype(os.path.join(picdir, 'Font.ttc'), 16)

    # draw the title and subtitle on the display
    draw.text((30, 20), STATION_NAME, font=font_title, fill=0)
    draw_red.text((30, 85), "BUSS / TUNNELBANA", font=font, fill=0)

    # get and draw the current time on the display
    now = datetime.now().astimezone()
    time_text = now.strftime("%H:%M")
    time_box = draw.textbbox((0, 0), time_text, font=font)
    draw.text((epd.width - (time_box[2] - time_box[0]) - 30, 35),
              time_text, font=font, fill=0)

    # horizontal line to separate the header from the departures
    draw.line((30, 145, epd.width - 30, 145), fill=0, width=2)

    # starting y-coordinate for the departures list
    y = 175

    if not departures:
        draw.text((30, y), "Inga avganger hittades", font=font, fill=0)
    else:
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

        for (mode, line, destination), group in list(groups.items())[:5]:
            # display the time for the first departure in the group
            draw.text((30, y), group[0]["time"], font=font, fill=0)

            # optionally a letter for Bus/Metro
            #mode_mark = "B" if mode == "BUS" else "M" if mode == "METRO" else ""
            #draw_red.text((100, y), mode_mark, font=font_small, fill=0)
            draw_red.text((125, y), line, font=font, fill=0)

            # truncate destination if it's too long
            if len(destination) > 20:
                destination = destination[:19] + "..."
            draw.text((220, y), destination, font=font, fill=0)

            # the three next departures, displayed as minutes until departure
            countdowns = "  ".join(
                str(dep["minutes"]) + " min" for dep in group
            )
            draw.text((520, y), countdowns, font=font, fill=0)

            # increment y-coordinate for the next departure entry
            y += 52

    logging.info("Updating e-Paper display...")
    epd.display(epd.getbuffer(black), epd.getbuffer(red))


# --------------------------------------------------
# MAIN PROGRAM
# get and display the departures, errors shown in the log
# --------------------------------------------------

try:

    logging.info("Starting Bergshamra departure board")

    if PREVIEW_MODE:
        epd = PreviewDisplay()
        logging.info("Starting preview mode")
    else:
        epd = epd7in5b_V2.EPD()
        logging.info("Initialising display...")

    epd.init()

    while True:

        try:

            logging.info("Fetching departures...")

            departures = get_departures(SITE_ID)

            last_departures[:] = departures

            for dep in departures:
                print(
                    dep["time"],
                    "Line", dep["line"],
                    dep["destination"],
                    str(dep["minutes"])+ " min"
                )

            display_departures(departures)

        except requests.RequestException as e:

            logging.error("SL API error: %s", e)

            if last_departures:
                logging.info("Displaying last successful departure data")
                display_departures(last_departures)

        except Exception as e:

            logging.exception("Update error: %s", e)

        logging.info(
            "Next update in %s seconds",
            UPDATE_INTERVAL
        )

        time.sleep(UPDATE_INTERVAL)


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
