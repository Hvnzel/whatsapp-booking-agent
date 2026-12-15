import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

TIME_SLOTS = [f"{hour:02d}:00" for hour in range(9, 18)]

SERVICES = {
    "corte y barba": "Corte y barba",
    "corte": "Corte de cabello",
    "barba": "Arreglo de barba",
    "afeitado": "Afeitado clásico",
    "cejas": "Diseño de cejas",
}

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}

WEEKDAYS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "domingo": 6,
}

BOOKING_KEYWORDS = ("agendar", "agenda", "agendame", "reservar", "reserva", "apartar", "quiero una cita", "sacar una cita")
AVAILABILITY_KEYWORDS = ("disponib", "horario", "libre", "hueco", "que horas", "a que hora", "cuando")
GREETING_KEYWORDS = ("hola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "hey")

NAME_PATTERN = re.compile(
    r"\b(?i:me llamo|mi nombre es|soy|a nombre de)\s+"
    r"([A-Za-zÁÉÍÓÚÑÜáéíóúñü]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+)*)"
)


@dataclass
class BookingRequest:
    client_name: str | None
    service: str | None
    booking_date: date | None
    time_slot: str | None

    def missing_fields(self) -> list[str]:
        labels = {
            "client_name": "tu nombre",
            "service": "el servicio",
            "booking_date": "la fecha",
            "time_slot": "la hora",
        }
        return [label for field, label in labels.items() if getattr(self, field) is None]


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def detect_intent(message: str) -> str:
    text = normalize(message)
    if any(keyword in text for keyword in BOOKING_KEYWORDS):
        return "booking"
    if any(keyword in text for keyword in AVAILABILITY_KEYWORDS):
        return "availability"
    if any(re.search(rf"\b{keyword}\b", text) for keyword in GREETING_KEYWORDS):
        return "greeting"
    return "unknown"


def extract_date(message: str, today: date) -> date | None:
    text = normalize(message)

    if match := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        return _safe_date(int(match[1]), int(match[2]), int(match[3]))

    if match := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", text):
        year = int(match[3]) if match[3] else today.year
        return _safe_date(year, int(match[2]), int(match[1]), roll_from=None if match[3] else today)

    months = "|".join(MONTHS)
    if match := re.search(rf"\b(\d{{1,2}}) de ({months})(?: de(?:l)? (\d{{4}}))?", text):
        year = int(match[3]) if match[3] else today.year
        return _safe_date(year, MONTHS[match[2]], int(match[1]), roll_from=None if match[3] else today)

    if "pasado manana" in text:
        return today + timedelta(days=2)
    if re.search(r"(?<!de la )(?<!por la )(?<!en la )\bmanana\b", text):
        return today + timedelta(days=1)
    if re.search(r"\bhoy\b", text):
        return today

    for name, weekday in WEEKDAYS.items():
        if re.search(rf"\b{name}\b", text):
            return today + timedelta(days=(weekday - today.weekday()) % 7)

    return None


def _safe_date(year: int, month: int, day: int, roll_from: date | None = None) -> date | None:
    try:
        result = date(year, month, day)
    except ValueError:
        return None
    if roll_from and result < roll_from:
        return _safe_date(year + 1, month, day)
    return result


def extract_time(message: str) -> str | None:
    text = normalize(message)
    hour: int | None = None
    minutes = 0
    meridiem = ""

    if match := re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm|a\.m\.|p\.m\.)?", text):
        hour, minutes, meridiem = int(match[1]), int(match[2]), match[3] or ""
    elif match := re.search(r"\ba las (\d{1,2})(?: y (media|cuarto))?\s*(am|pm|a\.m\.|p\.m\.)?", text):
        hour, meridiem = int(match[1]), match[3] or ""
        minutes = {"media": 30, "cuarto": 15}.get(match[2], 0)
    elif match := re.search(r"\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.)", text):
        hour, meridiem = int(match[1]), match[2]

    if hour is None:
        return None

    if meridiem:
        is_pm, is_am = meridiem.startswith("p"), meridiem.startswith("a")
    else:
        is_pm = bool(re.search(r"(?:de|por|en) la (?:tarde|noche)", text))
        is_am = bool(re.search(r"(?:de|por|en) la manana", text))
    if is_pm and hour < 12:
        hour += 12
    elif not is_am and 1 <= hour < 9:
        hour += 12

    if hour > 23 or minutes > 59:
        return None
    return f"{hour:02d}:{minutes:02d}"


def extract_service(message: str) -> str | None:
    text = normalize(message)
    for keyword, service in SERVICES.items():
        if re.search(rf"\b{keyword}\b", text):
            return service
    return None


def extract_name(message: str) -> str | None:
    if match := NAME_PATTERN.search(message):
        return match[1].strip().title()
    return None


def parse_booking_request(message: str, today: date) -> BookingRequest:
    return BookingRequest(
        client_name=extract_name(message),
        service=extract_service(message),
        booking_date=extract_date(message, today),
        time_slot=extract_time(message),
    )
