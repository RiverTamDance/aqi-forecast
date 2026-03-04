"""
AQI Morning Forecast — Ottawa (near Tom Brown Arena)

Fetches the next 24 hours of air quality data from Open-Meteo and sends
a summary email at 8:00 AM every day. Hours exceeding the AQI threshold
are highlighted so you can plan your day.
"""

import os
import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime
from zoneinfo import ZoneInfo

import sys

import requests
import schedule
import time
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("aqi_forecast.log"),
    ],
)
log = logging.getLogger(__name__)

AQI_THRESHOLD = 50
LATITUDE = 45.40807
LONGITUDE = -75.72265
TIMEZONE = "America/Toronto"
SEND_TIME = "8:00"

API_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

AQI_LEVELS = [
    (50,  "Good",                           "#a8e05f", "#2d5a1b"),
    (100, "Moderate",                       "#fdd74b", "#7a5700"),
    (150, "Unhealthy for Sensitive Groups", "#fe9b57", "#7a2e00"),
    (200, "Unhealthy",                      "#fe6a69", "#7a0000"),
    (300, "Very Unhealthy",                 "#a97abc", "#3d1a5e"),
    (500, "Hazardous",                      "#a87383", "#4a0018"),
]


def aqi_style(aqi: int | None) -> tuple[str, str, str]:
    """Return (label, background colour, text colour) for an AQI value."""
    if aqi is None:
        return "N/A", "#eeeeee", "#555555"
    for threshold, label, bg, fg in AQI_LEVELS:
        if aqi <= threshold:
            return label, bg, fg
    return "Hazardous", "#a87383", "#4a0018"


def fmt_hour(dt: datetime) -> str:
    """Format a datetime as '8 AM' without a leading zero, cross-platform."""
    return dt.strftime("%I %p").lstrip("0")


def fetch_forecast() -> dict | None:
    params = {
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "hourly": "us_aqi,european_aqi,pm10,pm2_5,nitrogen_dioxide,ozone",
        "timezone": TIMEZONE,
        "forecast_days": 2,
    }
    try:
        resp = requests.get(API_URL, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        log.error("Failed to fetch forecast: %s", e)
        return None


def extract_next_24(data: dict) -> list[dict]:
    """Pull the next 24 hourly slots starting from the current hour."""
    times   = data["hourly"]["time"]
    us_aqi  = data["hourly"].get("us_aqi",          [None] * len(times))
    eu_aqi  = data["hourly"].get("european_aqi",    [None] * len(times))
    pm25    = data["hourly"].get("pm2_5",            [None] * len(times))
    pm10    = data["hourly"].get("pm10",             [None] * len(times))
    no2     = data["hourly"].get("nitrogen_dioxide", [None] * len(times))
    o3      = data["hourly"].get("ozone",            [None] * len(times))

    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    hours = []
    for i, t in enumerate(times):
        dt = datetime.fromisoformat(t)
        if dt >= now:
            hours.append({
                "time":    dt,
                "us_aqi":  us_aqi[i],
                "eu_aqi":  eu_aqi[i],
                "pm2_5":   pm25[i],
                "pm10":    pm10[i],
                "no2":     no2[i],
                "o3":      o3[i],
            })
        if len(hours) == 24:
            break
    return hours


def build_plain(hours: list[dict], bad_hours: list[dict]) -> str:
    date_str = datetime.now().strftime("%A, %B %d %Y")
    lines = [
        f"Ottawa AQI Morning Forecast — {date_str}",
        f"Near Tom Brown Arena",
        "=" * 52,
        "",
    ]

    if not bad_hours:
        lines.append(f"All clear! AQI stays at or below {AQI_THRESHOLD} for all 24 hours.")
    else:
        bad_times = ", ".join(fmt_hour(h["time"]) for h in bad_hours)
        lines.append(f"{len(bad_hours)} hour(s) will exceed AQI {AQI_THRESHOLD}: {bad_times}")

    lines += ["", f"{'Time':<9} {'US AQI':>7}  {'EU AQI':>7}  {'PM2.5':>6}  Status", "-" * 52]

    for h in hours:
        flag = "! " if (h["us_aqi"] or 0) > AQI_THRESHOLD else "  "
        us   = str(h["us_aqi"]) if h["us_aqi"] is not None else "N/A"
        eu   = str(h["eu_aqi"]) if h["eu_aqi"] is not None else "N/A"
        pm   = f"{h['pm2_5']:.1f}" if h["pm2_5"] is not None else "N/A"
        label, _, _ = aqi_style(h["us_aqi"])
        lines.append(f"{flag}{fmt_hour(h['time']):<8} {us:>7}  {eu:>7}  {pm:>6}  {label}")

    lines += ["", "Data: Open-Meteo Air Quality API — https://open-meteo.com/"]
    return "\n".join(lines)


def build_html(hours: list[dict], bad_hours: list[dict]) -> str:
    date_str = datetime.now().strftime("%A, %B %d, %Y")

    if not bad_hours:
        summary_html = (
            f'<p style="color:#2d5a1b;font-weight:bold;font-size:1.1em;">'
            f'All clear! AQI stays at or below {AQI_THRESHOLD} for all 24 hours.</p>'
        )
    else:
        bad_times = ", ".join(fmt_hour(h["time"]) for h in bad_hours)
        summary_html = (
            f'<p style="color:#7a0000;font-weight:bold;font-size:1.1em;">'
            f'{len(bad_hours)} hour(s) will exceed AQI {AQI_THRESHOLD}: {bad_times}</p>'
        )

    rows = ""
    for h in hours:
        label, bg, fg = aqi_style(h["us_aqi"])
        highlight = 'font-weight:bold;' if (h["us_aqi"] or 0) > AQI_THRESHOLD else ''
        us  = str(h["us_aqi"]) if h["us_aqi"] is not None else "—"
        eu  = str(h["eu_aqi"]) if h["eu_aqi"] is not None else "—"
        pm  = f"{h['pm2_5']:.1f}" if h["pm2_5"] is not None else "—"
        pm10 = f"{h['pm10']:.1f}" if h["pm10"] is not None else "—"
        rows += (
            f'<tr style="{highlight}">'
            f'<td style="padding:5px 12px;">{fmt_hour(h["time"])}</td>'
            f'<td style="padding:5px 12px;text-align:center;'
            f'background:{bg};color:{fg};border-radius:4px;">{us}</td>'
            f'<td style="padding:5px 12px;text-align:center;">{eu}</td>'
            f'<td style="padding:5px 12px;text-align:center;">{pm}</td>'
            f'<td style="padding:5px 12px;text-align:center;">{pm10}</td>'
            f'<td style="padding:5px 12px;'
            f'background:{bg};color:{fg};border-radius:4px;">{label}</td>'
            f'</tr>\n'
        )

    return f"""\
<!DOCTYPE html>
<html>
<body style="font-family:sans-serif;max-width:640px;margin:auto;color:#222;">
  <h2 style="margin-bottom:2px;">Ottawa AQI Morning Forecast</h2>
  <p style="margin-top:0;color:#666;">{date_str} &nbsp;·&nbsp; Near Tom Brown Arena</p>
  <hr>
  {summary_html}
  <table style="border-collapse:collapse;width:100%;margin-top:12px;">
    <thead>
      <tr style="background:#f0f0f0;text-align:left;">
        <th style="padding:6px 12px;">Time</th>
        <th style="padding:6px 12px;text-align:center;">US AQI</th>
        <th style="padding:6px 12px;text-align:center;">EU AQI</th>
        <th style="padding:6px 12px;text-align:center;">PM2.5</th>
        <th style="padding:6px 12px;text-align:center;">PM10</th>
        <th style="padding:6px 12px;">Status</th>
      </tr>
    </thead>
    <tbody>
{rows}    </tbody>
  </table>
  <p style="margin-top:20px;color:#999;font-size:0.85em;">
    Data from <a href="https://open-meteo.com/">Open-Meteo Air Quality API</a>
  </p>
</body>
</html>"""


def send_email(hours: list[dict], bad_hours: list[dict]) -> None:
    sender    = os.environ["GMAIL_ADDRESS"]
    password  = os.environ["GMAIL_APP_PASSWORD"]
    recipient = os.environ.get("NOTIFY_EMAIL", sender)
    date_str  = datetime.now().strftime("%a %b %d")

    if bad_hours:
        subject = f"Ottawa AQI Forecast {date_str} — {len(bad_hours)} bad hour(s)"
    else:
        subject = f"Ottawa AQI Forecast {date_str} — All clear"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = sender
    msg["To"]      = recipient
    msg.attach(MIMEText(build_plain(hours, bad_hours), "plain"))
    msg.attach(MIMEText(build_html(hours, bad_hours),  "html"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password)
            server.sendmail(sender, recipient, msg.as_string())
        log.info("Forecast email sent to %s", recipient)
    except smtplib.SMTPException as e:
        log.error("Failed to send email: %s", e)


def run() -> None:
    log.info("Fetching 24-hour AQI forecast…")
    data = fetch_forecast()
    if data is None:
        return

    hours     = extract_next_24(data)
    bad_hours = [h for h in hours if (h["us_aqi"] or 0) > AQI_THRESHOLD]

    log.info(
        "%d of next 24 hours exceed AQI threshold of %d",
        len(bad_hours), AQI_THRESHOLD,
    )
    send_email(hours, bad_hours)


def main() -> None:
    if "--once" in sys.argv:
        run()
        return
    log.info("AQI Forecast scheduler started. Daily email at %s.", SEND_TIME)
    run()  # send immediately on first start so you can verify it works
    schedule.every().day.at(SEND_TIME).do(run)
    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
