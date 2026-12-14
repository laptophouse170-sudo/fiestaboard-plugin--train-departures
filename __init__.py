"""Next three trains from a chosen station (National Rail Live Departure Board)."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from src.plugins.base import PluginBase, PluginResult

URL = ("https://api1.raildata.org.uk/1010-live-departure-board-dep1_2/"
       "LDBWS/api/20220120/GetDepartureBoard/")
LABELS = {"GLQ": "QST", "GLC": "CEN", "GCL": "CEN"}


def status(etd):
    if etd == "On time":
        return "OK"
    if etd == "Cancelled":
        return "CXL"
    if ":" in etd:
        return etd          # new expected time
    return "LATE"           # "Delayed", no estimate


class TrainDeparturesPlugin(PluginBase):
    @property
    def plugin_id(self):
        return "train_departures"

    def fetch_data(self) -> PluginResult:
        key = self.config.get("api_key")
        if not key:
            return PluginResult(available=False, error="API key missing")
        station = (self.config.get("station") or "HYN").strip().upper()
        raw = (self.config.get("destinations") or "ANY").upper()
        codes = [c.strip() for c in raw.split(",") if c.strip()] or ["ANY"]
        if "ANY" in codes:
            codes = ["ANY"]
        if not all(re.fullmatch("[A-Z]{3}", c) for c in [station] + codes):
            return PluginResult(available=False,
                                error="Station codes must be 3 letters")

        trains, errors = {}, []
        for code in codes:
            params = {"numRows": 10}
            if code != "ANY":
                params.update(filterCrs=code, filterType="to")
            try:
                r = requests.get(URL + station, headers={"x-apikey": key},
                                 params=params, timeout=10)
                r.raise_for_status()
                for s in r.json().get("trainServices") or []:
                    dest = s["destination"][0]["crs"] if code == "ANY" else code
                    trains.setdefault(s["serviceID"],
                                      (s["std"], LABELS.get(dest, dest), s["etd"]))
            except (requests.RequestException, ValueError,
                    KeyError, IndexError) as e:
                errors.append(f"{code}: {e}")

        now = datetime.now(ZoneInfo("Europe/London"))
        now_min = now.hour * 60 + now.minute

        def order(t):  # copes with midnight and late-running trains
            h, m = map(int, t[0].split(":"))
            return (h * 60 + m - now_min + 120) % 1440

        lines = [f"{std} {dest} {status(etd)}"[:15]
                 for std, dest, etd in sorted(trains.values(), key=order)[:3]]
        if not lines:
            if errors:
                return PluginResult(available=False, error="; ".join(errors))
            lines = ["NO TRAINS"]
        lines += [""] * (3 - len(lines))
        data = {f"train_{i}": line for i, line in enumerate(lines, 1)}
        data["station"] = station
        return PluginResult(available=True, data=data, formatted_lines=lines)
