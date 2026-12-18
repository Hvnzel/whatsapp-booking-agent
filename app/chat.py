import re
import unicodedata
from datetime import date, datetime

TIME_SLOTS = [f"{hour:02d}:00" for hour in range(9, 18)]

SERVICE_KEYWORDS = {
    "corte y barba": "Corte y barba",
    "corte": "Corte de cabello",
    "barba": "Arreglo de barba",
    "afeitado": "Afeitado clásico",
    "cejas": "Diseño de cejas",
}

SERVICES = list(dict.fromkeys(SERVICE_KEYWORDS.values()))

WEEKDAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower().strip())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def match_service(value: str | None) -> str | None:
    if not value:
        return None
    text = normalize(value)
    for service in SERVICES:
        if normalize(service) == text:
            return service
    for keyword, service in SERVICE_KEYWORDS.items():
        if re.search(rf"\b{keyword}\b", text):
            return service
    return None


def normalize_time_slot(value: str | None) -> str | None:
    if not value:
        return None
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", value.strip())
    if not match:
        return None
    hour, minutes = int(match[1]), int(match[2])
    if hour > 23 or minutes > 59:
        return None
    return f"{hour:02d}:{minutes:02d}"


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def describe_date(value: date) -> str:
    return f"{WEEKDAY_NAMES[value.weekday()]} {value.isoformat()}"


def is_past(booking_date: date, time_slot: str, now: datetime | None = None) -> bool:
    return datetime.fromisoformat(f"{booking_date.isoformat()}T{time_slot}") <= (now or datetime.now())
