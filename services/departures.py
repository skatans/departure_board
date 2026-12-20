"""Fetch and cache departures from the SL realtime API"""

import json
import logging
import os
from datetime import datetime

import requests


class DepartureRateLimit(requests.RequestException):
    def __init__(self, retry_after, site_id):
        self.retry_after = retry_after
        self.site_id = site_id
        super().__init__(f"SL rate limit for site {site_id}")


class DepartureService:
    API_URL = "https://realtime-api.trafiklab.se/v1/departures/{site_id}"

    def __init__(
        self,
        api_key,
        allowed_departures=None,
        timeout=15,
        *,
        minutes_cutoff,
    ):
        self.api_key = api_key
        self.allowed_departures = allowed_departures
        self.timeout = timeout
        self.minutes_cutoff = minutes_cutoff

        project_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        self.cache_file = os.path.join(project_dir, "departure_cache.json")

    @staticmethod
    def parse_time(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()

    def is_allowed(self, mode, line, destination):
        """Filter departures based on the allowed_departures whitelist"""
        if self.allowed_departures is None:
            return True

        return (
            (mode, line) in self.allowed_departures
            or (mode, line, destination) in self.allowed_departures
        )

    def get_departures_for_site(self, site_id):
        """Fetch departures for a single site from the SL realtime API
        Returns:
            list[dict]: Departures containing:
                - departure_at (datetime): scheduled departure time
                - transport_mode (str): transport type
                - line (str): line designation
                - destination (str): destination name
        """

        response = requests.get(
            self.API_URL.format(site_id=site_id),
            params={"key": self.api_key},
            timeout=self.timeout,
        )

        # main loop handles rate limit exceptions, so raise a custom exception here
        if response.status_code == 429:
            try:
                retry_after = int(response.headers.get("Retry-After", 60))
            except (TypeError, ValueError):
                retry_after = 60

            raise DepartureRateLimit(retry_after, site_id)

        # raise an exception for other HTTP errors (4xx, 5xx)
        response.raise_for_status()

        departures = []

        # iterate through departures to build the list to return
        for item in response.json().get("departures", []):
            if item.get("canceled"):
                continue

            departure_at = self.parse_time(item["realtime"])

            route = item["route"]
            mode = route["transport_mode"]
            line = route["designation"]
            destination = route["destination"]["name"]

            if not self.is_allowed(mode, line, destination):
                continue

            departures.append({
                "departure_at": departure_at,
                "transport_mode": mode,
                "line": line,
                "destination": destination,
            })

        return departures

    def get_departures(self, site_ids):
        """Fetch departures for one or more sites from the SL realtime API"""
        # accept a single site ID as well as a list of IDs
        if isinstance(site_ids, str):
            site_ids = [site_ids]

        departures = []

        # collect departures from all configured sites
        for site_id in site_ids:
            logging.info("Fetching departures for site %s...", site_id)
            departures.extend(self.get_departures_for_site(site_id))

        # return all departures sorted by departure time
        return sorted(departures, key=lambda item: item["departure_at"])

    def get_live_departures(self, departures, now=None):
        now = now or datetime.now().astimezone()
        live = []

        for departure in departures:
            minutes = int(
                (departure["departure_at"] - now).total_seconds() / 60
            )

            if minutes > self.minutes_cutoff:
                live.append({
                    **departure,
                    "minutes": minutes,
                    "time": departure["departure_at"].strftime("%H:%M"),
                })

        return live

    def save_cache(self, departures):
        cache = {
            "updated_at": datetime.now().astimezone().isoformat(),
            "departures": [
                {
                    **departure,
                    "departure_at": departure["departure_at"].isoformat(),
                }
                for departure in departures
            ],
        }

        temporary_file = self.cache_file + ".tmp"

        with open(temporary_file, "w", encoding="utf-8") as file:
            json.dump(cache, file, ensure_ascii=False, indent=2)

        os.replace(temporary_file, self.cache_file)

    def load_cache(self):
        try:
            with open(self.cache_file, encoding="utf-8") as file:
                cache = json.load(file)

            updated_at = self.parse_time(cache["updated_at"])

            departures = [
                {
                    **departure,
                    "departure_at": self.parse_time(departure["departure_at"]),
                }
                for departure in cache.get("departures", [])
            ]

            return departures, updated_at

        except FileNotFoundError:
            return [], None

        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            logging.warning("Could not load departure cache: %s", error)
            return [], None
