"""Fetch and cache weather forecasts from MET Norway"""

import json
import logging
import os
from datetime import datetime, timedelta

import requests


class WeatherService:
    FORECAST_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
    NOWCAST_URL = "https://api.met.no/weatherapi/nowcast/2.0/complete"
    RAIN_SAMPLES = 18
    FORECAST_MINUTES = 90

    def __init__(self, latitude, longitude, cache_ttl=1800, timeout=15):
        self.latitude = latitude
        self.longitude = longitude
        self.cache_ttl = cache_ttl
        self.timeout = timeout

        project_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        self.cache_file = os.path.join(project_dir, "weather_cache.json")

        self.session = requests.Session()
        self.session.headers["User-Agent"] = "epd-departure-board/1.0"

    @staticmethod
    def parse_time(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()

    @staticmethod
    def empty_weather():
        return {
            "current_temp": None,
            "today_low": None,
            "today_high": None,
            "rain_values": [0.0] * WeatherService.RAIN_SAMPLES,
        }

    def refresh(self):
        """Use fresh cached weather or fetch a new forecast"""
        cached, updated_at = self.load_cache()

        if cached and updated_at:
            age = (datetime.now().astimezone() - updated_at).total_seconds()
            if 0 <= age < self.cache_ttl:
                return cached

        try:
            weather = self.fetch_forecast()
            self.save_cache(weather)
            logging.info("Weather forecast updated")
            return weather

        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            logging.warning("Weather update failed: %s", error)

            if cached:
                logging.info("Using cached weather forecast")
                return cached

            return self.empty_weather()

    def get_data(self, url):
        response = self.session.get(
            url,
            params={"lat": self.latitude, "lon": self.longitude},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()["properties"]["timeseries"]

    def get_rain(self, data):
        details = data.get("instant", {}).get("details", {})

        rain = details.get("precipitation_rate")
        if rain is None:
            rain = details.get("precipitation_amount")
        if rain is None:
            rain = data.get("next_1_hours", {}).get(
                "details", {}
            ).get("precipitation_amount", 0)

        return max(0.0, float(rain or 0))

    def fetch_forecast(self):
        """Fetch current temperature, daily range and upcoming rain"""
        now = datetime.now().astimezone()

        forecast = [
            (self.parse_time(item["time"]), item["data"])
            for item in self.get_data(self.FORECAST_URL)
        ]

        _, nearest = min(
            forecast,
            key=lambda item: abs((item[0] - now).total_seconds()),
        )

        current_temp = nearest["instant"]["details"]["air_temperature"]

        today_temps = [
            data["instant"]["details"]["air_temperature"]
            for timestamp, data in forecast
            if timestamp.date() == now.date()
            and "air_temperature" in data["instant"]["details"]
        ]

        end_time = now + timedelta(minutes=self.FORECAST_MINUTES)

        rain_values = [
            self.get_rain(item["data"])
            for item in self.get_data(self.NOWCAST_URL)
            if now <= self.parse_time(item["time"]) <= end_time
        ][:self.RAIN_SAMPLES]

        if rain_values:
            rain_values.extend(
                [rain_values[-1]] * (self.RAIN_SAMPLES - len(rain_values))
            )
        else:
            rain_values = [0.0] * self.RAIN_SAMPLES

        return {
            "current_temp": round(current_temp, 1),
            "today_low": round(min(today_temps), 1) if today_temps else None,
            "today_high": round(max(today_temps), 1) if today_temps else None,
            "rain_values": rain_values,
        }

    def load_cache(self):
        """Load cached weather data"""
        try:
            with open(self.cache_file, encoding="utf-8") as file:
                cache = json.load(file)

            updated_at = self.parse_time(cache["updated_at"])

            weather = {
                key: cache[key]
                for key in ("current_temp", "today_low", "today_high", "rain_values")
            }

            return weather, updated_at

        except FileNotFoundError:
            return None, None

        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            logging.warning("Could not load weather cache: %s", error)
            return None, None

    def save_cache(self, weather):
        """Save weather data atomically"""
        cache = {
            "updated_at": datetime.now().astimezone().isoformat(),
            **weather,
        }

        temporary_file = self.cache_file + ".tmp"

        with open(temporary_file, "w", encoding="utf-8") as file:
            json.dump(cache, file, ensure_ascii=False)

        os.replace(temporary_file, self.cache_file)

    def close(self):
        self.session.close()
