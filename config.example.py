# API key
API_KEY = ""

# Station and departure-board settings

SITE_IDS = ["740001179"]
STATION_NAME = "Karolinska institutet norra"
DEPARTURE_MINUTES_CUTOFF = 5

# Optional whitelist. Use None to show every departure.
# Two-part entries keep both directions: ("METRO", "14")
# Three-part entries keep only one direction:
ALLOWED_DEPARTURES = []

# Weather forecast location and refresh interval
WEATHER_LAT = 59.334591
WEATHER_LON = 18.063240
WEATHER_UPDATE_INTERVAL = 1800
