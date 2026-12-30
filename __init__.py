"""Next three trains from a chosen station (National Rail OpenLDBWS)."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from xml.sax.saxutils import escape

from src.plugins.base import PluginBase, PluginResult

URL = "https://lite.realtime.nationalrail.co.uk/OpenLDBWS/ldb11.asmx"
BODY = """<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"
 xmlns:typ="http://thalesgroup.com/RTTI/2013-11-28/Token/types"
 xmlns:ldb="http://thalesgroup.com/RTTI/2017-10-01/ldb/">
<soap:Header><typ:AccessToken><typ:TokenValue>{token}</typ:TokenValue></typ:AccessToken></soap:Header>
<soap:Body><ldb:GetDepartureBoardRequest><ldb:numRows>10</ldb:numRows>
<ldb:crs>{crs}</ldb:crs>{flt}</ldb:GetDepartureBoardRequest></soap:Body>
</soap:Envelope>"""
LABELS = {"GLQ": "Q", "GLC": "C", "GCL": "C"}
GREEN, RED = "{66}", "{63}"   # each shows as one coloured tile


def local(el):
    return el.tag.rsplit("}", 1)[-1]


def departures(token, station, code):
    """Return (serviceID, std, etd, destination code) for each train."""
    flt = "" if code == "ANY" else (
        f"<ldb:filterCrs>{code}</ldb:filterCrs><ldb:filterType>to</ldb:filterType>")
    r = requests.post(
        URL, data=BODY.format(token=escape(token), crs=station, flt=flt),
        headers={"Content-Type": "application/soap+xml; charset=utf-8"},
        timeout=10)
    r.raise_for_status()
    out = []
    for group in ET.fromstring(r.content).iter():
        if local(group) != "trainServices":
            continue
        for service in group:
            f = {local(c): c for c in service}
            dest = next(e.text for e in f["destination"].iter() if local(e) == "crs")
            out.append((f["serviceID"].text, f["std"].text, f["etd"].text, dest))
    return out


def status(etd):
    if etd == "On time":
        return GREEN
    if etd == "Cancelled":
        return RED
    if ":" in etd:
        return etd.replace(":", "")   # new expected time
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
            try:
                for sid, std, etd, final in departures(key.strip(), station, code):
                    dest = final if code == "ANY" else code
                    trains.setdefault(sid, (std, LABELS.get(dest, dest), etd))
            except (requests.RequestException, ET.ParseError,
                    KeyError, StopIteration) as e:
                errors.append(f"{code}: {e}")

        now = datetime.now(ZoneInfo("Europe/London"))
        now_min = now.hour * 60 + now.minute

        def order(t):  # copes with midnight and late-running trains
            h, m = map(int, t[0].split(":"))
            return (h * 60 + m - now_min + 120) % 1440

        walk = int(self.config.get("walk_minutes", 12))

        def catchable(t):  # leaves no sooner than the walk to the station
            std, _, etd = t
            h, m = map(int, (etd if ":" in etd else std).split(":"))
            return (h * 60 + m - now_min + 720) % 1440 - 720 >= walk

        ordered = [t for t in sorted(trains.values(), key=order) if catchable(t)]
        lines = [f"{std.replace(':', '')} {dest} {status(etd)}"
                 for std, dest, etd in ordered[:3]]
        if not lines:
            if errors:
                return PluginResult(available=False, error="; ".join(errors))
            lines = ["NO TRAINS"]
        lines += [""] * (3 - len(lines))
        data = {f"train_{i}": line for i, line in enumerate(lines, 1)}
        data["station"] = station
        # Next train to each terminus, read by the Local Transport plugin.
        for name, label in (("glq", "Q"), ("glc", "C")):
            data[name] = next(
                (f"{label}{std.replace(':', '')}{status(etd)}"
                 for std, dest, etd in ordered if dest == label),
                f"{label}----")
        return PluginResult(available=True, data=data, formatted_lines=lines)
