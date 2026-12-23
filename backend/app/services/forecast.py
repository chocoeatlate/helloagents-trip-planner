"""高德未覆盖的行程日，按北京时间汇总 Open-Meteo 同城逐小时预报。"""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from math import isfinite
from time import monotonic

import requests

from ..models.schemas import WeatherInfo

# https://open-meteo.com/en/docs （WMO 天气现象代码）
_CODES = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻雨", 57: "冻雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒", 80: "阵雨", 81: "阵雨",
    82: "强阵雨", 85: "阵雪", 86: "大雪", 95: "雷雨", 96: "雷雨伴冰雹", 99: "雷雨伴冰雹",
}


def _period(hours):
    # 同一风险等级选出现次数最多的天气，避免正午晴天掩盖傍晚的雷雨。
    def severity(code):
        if code in (56, 57, 65, 66, 67, 75, 82, 86, 95, 96, 99):
            return 2
        return int(code >= 45)

    counts = Counter(code for code, _ in hours)
    return _CODES[max(counts, key=lambda c: (severity(c), counts[c]))]


@lru_cache(maxsize=64)
def _hourly(latitude: float, longitude: float, bucket: int):
    response = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={"latitude": latitude, "longitude": longitude, "hourly": "temperature_2m,weather_code",
                "timezone": "Asia/Shanghai", "forecast_days": 16},
        timeout=(3, 6),
    )
    response.raise_for_status()
    series = response.json()["hourly"]
    periods = defaultdict(dict)
    for stamp, code, temp in zip(series["time"], series["weather_code"], series["temperature_2m"]):
        if type(code) is not int or code not in _CODES or type(temp) not in (int, float) or not isfinite(temp):
            continue
        instant = datetime.fromisoformat(stamp)
        periods[instant.date().isoformat()][instant.hour] = (code, temp)
    forecasts = []
    for day, values in periods.items():
        if len(values) != 24:
            continue
        daytime = [values[h] for h in range(6, 18)]
        night = [values[h] for h in range(18, 24)]
        forecasts.append(WeatherInfo(
            date=day, source="Open-Meteo",
            day_weather=_period(daytime), day_temp=round(max(t for _, t in daytime)),
            night_weather=_period(night), night_temp=round(min(t for _, t in night)),
        ))
    return forecasts


def travel_forecast(first: str, last: str, center, primary: list[WeatherInfo]) -> list[WeatherInfo]:
    today = datetime.now(timezone(timedelta(hours=8))).date()
    by_date = {f.date: f for f in primary if first <= f.date <= last}
    start = max(today, date.fromisoformat(first))
    end = min(date.fromisoformat(last), today + timedelta(days=15))
    if center and any((start + timedelta(days=i)).isoformat() not in by_date
                      for i in range((end - start).days + 1)):
        try:
            extra = _hourly(round(center.latitude, 2), round(center.longitude, 2), int(monotonic() // 1800))
        except (requests.RequestException, ValueError, KeyError, TypeError, OverflowError):
            extra = []
        for f in extra:
            if start.isoformat() <= f.date <= end.isoformat():
                by_date.setdefault(f.date, f)
    return [by_date[day] for day in sorted(by_date)]
