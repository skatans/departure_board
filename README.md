# E-Ink Departure Board

A Python departure board for the Waveshare 7.5-inch red/black e-Paper display. It fetches departures from SL and displays them grouped by line/destination, max 3 next departures.


## Running the app

```bash
python3 main.py
```

## Configuration

Edit `config.py` to change:

- `SITE_ID`: SL stop/site ID.
- `STATION_NAME`: station title shown on the display.
- `DEPARTURE_MINUTES_CUTOFF`: hide departures with this many minutes or less remaining.
- `ALLOWED_DEPARTURES`: two-part entries allow all directions for a line; three-part entries restrict filtering to a destination.

Set `ALLOWED_DEPARTURES = None` to show all departures.

## Requirements

SPI needs to be enabled in Raspberry Pi configuration and any system packages needed by the Waveshare hardware library installed

## Third-party code

The display implementation under `lib/waveshare_epd/` is the Waveshare e-Paper library and is used under its original project license. It is not an original implementation of this project.

Waveshare project: https://github.com/waveshareteam/e-Paper