import ephem
from datetime import datetime, timedelta
import json
import pytz

# Конфигурация
LATITUDE = '47.9097'
LONGITUDE = '33.3918'
ELEVATION = 100  # 100 метров над уровнем моря
YEAR = datetime.now().year
TIMEZONE = pytz.timezone('Europe/Kiev')

def calculate_full_day_elements(sunrise, sunset):
    elements = {
        'Akasha': [],
        'Air': [],
        'Fire': [],
        'Water': [],
        'Earth': []
    }

    current_time = sunrise
    element_order = ['Akasha', 'Air', 'Fire', 'Water', 'Earth']
    element_index = 0

    next_sunrise = sunrise + timedelta(days=1)

    while current_time < next_sunrise:
        element = element_order[element_index % 5]
        end_time = current_time + timedelta(minutes=24)

        elements[element].append({
            "start": current_time.strftime("%H:%M"),
            "end": end_time.strftime("%H:%M")
        })

        current_time = end_time
        element_index += 1

    return elements

def generate_calendar_data():
    observer = ephem.Observer()
    observer.lat = LATITUDE
    observer.lon = LONGITUDE
    observer.elev = ELEVATION
    observer.horizon = '0'  # Устанавливаем горизонт для точности расчетов

    calendar_data = []
    date = datetime(YEAR, 1, 1, tzinfo=pytz.UTC)

    while date.year == YEAR:
        observer.date = date
        # Расчет времени в UTC
        sunrise_utc = ephem.localtime(observer.next_rising(ephem.Sun()))
        sunset_utc = ephem.localtime(observer.next_setting(ephem.Sun()))
        moonrise_utc = ephem.localtime(observer.next_rising(ephem.Moon()))
        moonset_utc = ephem.localtime(observer.next_setting(ephem.Moon()))

        # Локализация в Europe/Kiev
        try:
            sunrise = TIMEZONE.localize(sunrise_utc, is_dst=False)
        except (pytz.exceptions.AmbiguousTimeError, pytz.exceptions.NonExistentTimeError):
            sunrise = TIMEZONE.localize(sunrise_utc, is_dst=False)

        try:
            sunset = TIMEZONE.localize(sunset_utc, is_dst=False)
        except (pytz.exceptions.AmbiguousTimeError, pytz.exceptions.NonExistentTimeError):
            sunset = TIMEZONE.localize(sunset_utc, is_dst=False)

        try:
            moonrise = TIMEZONE.localize(moonrise_utc, is_dst=False)
        except (pytz.exceptions.AmbiguousTimeError, pytz.exceptions.NonExistentTimeError):
            moonrise = TIMEZONE.localize(moonrise_utc, is_dst=False)

        try:
            moonset = TIMEZONE.localize(moonset_utc, is_dst=False)
        except (pytz.exceptions.AmbiguousTimeError, pytz.exceptions.NonExistentTimeError):
            moonset = TIMEZONE.localize(moonset_utc, is_dst=False)

        # Фаза луны
        moon = ephem.Moon()
        moon.compute(observer)
        lunar_day = int((observer.date - ephem.previous_new_moon(observer.date)) / ephem.hour / 24) + 1

        if lunar_day == 1:
            phase = "Новолуние"
            direction = ""
        elif lunar_day <= 14:
            phase = "Растущая"
            direction = "left" if lunar_day in [1, 2, 3, 7, 8, 9, 13, 14] else "right"
        elif lunar_day == 15:
            phase = "Полнолуние"
            direction = ""
        else:
            phase = "Убывающая"
            direction = "right" if lunar_day in [15, 16, 17, 21, 22, 23, 27, 28, 29] else "left"

        # Lucky days
        weekday = date.strftime("%a")
        is_lucky = False
        lucky_type = ""
        if weekday in ["Wed", "Thu", "Fri"] and phase == "Растущая":
            is_lucky = True
            lucky_type = "left"
        elif weekday in ["Tue", "Sat", "Sun"] and phase == "Убывающая":
            is_lucky = True
            lucky_type = "right"

        calendar_data.append({
            "date": date.strftime("%Y-%m-%d"),
            "day": date.day,
            "weekday": date.strftime("%a"),
            "phase": phase,
            "lunar_day": lunar_day,
            "direction": direction,
            "is_lucky": is_lucky,
            "lucky_type": lucky_type,
            "sunrise": sunrise.strftime("%H:%M"),
            "sunset": sunset.strftime("%H:%M"),
            "moonrise": moonrise.strftime("%H:%M"),
            "moonset": moonset.strftime("%H:%M"),
            "elements": calculate_full_day_elements(sunrise, sunset)
        })

        date += timedelta(days=1)

    return calendar_data

if __name__ == "__main__":
    data = {
        "year": YEAR,
        "location": {
            "timezone": "Europe/Kiev",
            "elevation": ELEVATION
        },
        "lucky_days_rules": {
            "left": ["Ср", "Чт", "Пт (растущая луна)"],
            "right": ["Вт", "Сб", "Вс (убывающая луна)"]
        },
        "calendar": generate_calendar_data()
    }

    with open("moon_data.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("Данные календаря сохранены в moon_data.json")