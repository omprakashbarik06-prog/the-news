"""The network widgets, each with a timeout and a silent absence.

A widget that cannot answer is left out of the page. It is never allowed to raise, and
never allowed to hold the edition: a paper that does not print because a weather API was
slow is a worse paper than one that prints without a weather box.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

TIMEOUT = 8.0
UA = "TheNewsBot/0.1 (+https://github.com/omprakashbarik06-prog/the-news)"

#: Bhubaneswar, the edition city.
CITY = "Bhubaneswar"
LAT, LON = 20.2961, 85.8245


#: Wikipedia's On This Day feed is 1.3 MB for a single date. A 400 KB cap truncated it,
#: json.loads failed, and the widget silently returned nothing - the box simply vanished
#: from the page with no error. The cap is generous now, and a response that is cut off
#: is reported rather than passed on as a parse failure.
MAX_BYTES = 4_000_000


def _get(url: str, *, timeout: float = TIMEOUT, limit: int = MAX_BYTES) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(limit + 1)
    except Exception as exc:                      # noqa: BLE001 - absence is the design
        log.info("widget unavailable: %s (%s)", url.split("?")[0], type(exc).__name__)
        return None
    if len(body) > limit:
        log.info("widget truncated at %d bytes: %s", limit, url.split("?")[0])
        return None
    return body


def weather() -> str:
    """Today in Bhubaneswar: the temperature, the sky, and the air."""
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={LAT}&longitude={LON}"
           "&current=temperature_2m,relative_humidity_2m,apparent_temperature,"
           "precipitation,weather_code,wind_speed_10m"
           "&daily=temperature_2m_max,temperature_2m_min,precipitation_sum"
           "&timezone=Asia%2FKolkata&forecast_days=1")
    raw = _get(url)
    if not raw:
        return ""
    try:
        data = json.loads(raw)
        cur = data["current"]
        day = data["daily"]
        lines = [
            f"Temperature {cur['temperature_2m']:.0f}\u00b0C, "
            f"feels like {cur['apparent_temperature']:.0f}\u00b0C",
            f"High {day['temperature_2m_max'][0]:.0f}\u00b0C, "
            f"low {day['temperature_2m_min'][0]:.0f}\u00b0C",
            f"Humidity {cur['relative_humidity_2m']:.0f} per cent, "
            f"wind {cur['wind_speed_10m']:.0f} km/h",
            f"Rain expected {day['precipitation_sum'][0]:.1f} mm",
        ]
        return "\n\n".join(lines)
    except Exception:
        return ""


def air_quality() -> str:
    url = ("https://air-quality-api.open-meteo.com/v1/air-quality"
           f"?latitude={LAT}&longitude={LON}&current=pm2_5,pm10,us_aqi"
           "&timezone=Asia%2FKolkata")
    raw = _get(url)
    if not raw:
        return ""
    try:
        cur = json.loads(raw)["current"]
        aqi = cur.get("us_aqi")
        band = ("good" if aqi is None or aqi <= 50 else
                "moderate" if aqi <= 100 else
                "unhealthy for sensitive groups" if aqi <= 150 else "unhealthy")
        return (f"Air: PM2.5 {cur.get('pm2_5', 0):.0f} \u00b5g/m\u00b3, "
                f"PM10 {cur.get('pm10', 0):.0f}, index {aqi if aqi is not None else 0:.0f} "
                f"({band})")
    except Exception:
        return ""


def markets() -> str:
    """The closing levels. Yahoo for the indices and commodities, Frankfurter for USD/INR."""
    rows: list[str] = []
    # indices first, then commodities, then the rupee: the order a reader scans
    for label, symbol in (("Sensex", "^BSESN"), ("Nifty 50", "^NSEI"),
                          ("Bank Nifty", "^NSEBANK"), ("Nifty Midcap 50", "^NSEMDCP50"),
                          ("S&P 500", "^GSPC"),
                          ("Gold", "GC=F"), ("Silver", "SI=F"),
                          ("Brent crude", "BZ=F"), ("Crude", "CL=F"),
                          ("Copper", "HG=F")):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/"
               f"{urllib.parse.quote(symbol)}?range=1d&interval=1d")
        raw = _get(url)
        if not raw:
            continue
        try:
            result = json.loads(raw)["chart"]["result"][0]["meta"]
            price = result.get("regularMarketPrice")
            prev = result.get("chartPreviousClose") or result.get("previousClose")
            if price is None:
                continue
            change = ""
            if prev:
                delta = price - prev
                change = f" ({delta:+,.0f}, {delta / prev * 100:+.1f}%)"
            rows.append(f"{label}: {price:,.0f}{change}")
        except Exception:
            continue
    raw = _get("https://api.frankfurter.app/latest?from=USD&to=INR")
    if raw:
        try:
            rate = json.loads(raw)["rates"]["INR"]
            rows.append(f"Rupee: {rate:.2f} to the dollar")
        except Exception:
            pass
    return "\n\n".join(rows)


def on_this_day(day) -> str:
    """What happened on this date, credited to Wikipedia."""
    url = (f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/all/"
           f"{day:%m}/{day:%d}")
    raw = _get(url)
    if not raw:
        return ""
    try:
        data = json.loads(raw)
        picked = (data.get("selected") or data.get("events") or [])[:5]
        lines = []
        for item in picked:
            year = item.get("year")
            text = (item.get("text") or "").strip()
            if not text:
                continue
            lines.append(f"{year}: {text}" if year else text)
        return "\n\n".join(lines)
    except Exception:
        return ""
