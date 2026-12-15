import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from app.chat import SERVICES, TIME_SLOTS, detect_intent, extract_date, parse_booking_request
from app.database import get_db, init_db

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="WhatsApp Booking Agent", lifespan=lifespan)


class SlotUnavailableError(Exception):
    pass


class BookingCreate(BaseModel):
    client_name: str = Field(min_length=1)
    service: str = Field(min_length=1)
    booking_date: date
    time_slot: str

    @field_validator("client_name", "service")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("no puede estar vacío")
        return value

    @field_validator("time_slot")
    @classmethod
    def validate_time_slot(cls, value: str) -> str:
        value = value.strip()
        if len(value) == 4 and value[1] == ":":
            value = f"0{value}"
        if value not in TIME_SLOTS:
            raise ValueError(f"horario no válido; usa uno de: {', '.join(TIME_SLOTS)}")
        return value


class Booking(BaseModel):
    id: int
    client_name: str
    service: str
    booking_date: date
    time_slot: str
    status: str


class ChatMessage(BaseModel):
    message: str = Field(min_length=1)


class ChatResponse(BaseModel):
    reply: str
    intent: str
    booking: Booking | None = None


def slot_taken_message(booking_date: date, time_slot: str) -> str:
    return f"El horario {time_slot} del {booking_date.isoformat()} ya está reservado. Por favor elige otro horario."


def is_past(booking_date: date, time_slot: str) -> bool:
    return datetime.fromisoformat(f"{booking_date.isoformat()}T{time_slot}") <= datetime.now()


def create_booking(data: BookingCreate) -> Booking:
    if is_past(data.booking_date, data.time_slot):
        raise SlotUnavailableError("No se pueden agendar citas en fechas u horarios que ya pasaron.")
    with get_db() as connection:
        existing = connection.execute(
            "SELECT 1 FROM bookings WHERE booking_date = ? AND time_slot = ? AND status = 'confirmed'",
            (data.booking_date.isoformat(), data.time_slot),
        ).fetchone()
        if existing:
            raise SlotUnavailableError(slot_taken_message(data.booking_date, data.time_slot))
        try:
            cursor = connection.execute(
                "INSERT INTO bookings (client_name, service, booking_date, time_slot) VALUES (?, ?, ?, ?)",
                (data.client_name, data.service, data.booking_date.isoformat(), data.time_slot),
            )
        except sqlite3.IntegrityError as error:
            raise SlotUnavailableError(slot_taken_message(data.booking_date, data.time_slot)) from error
        row = connection.execute("SELECT * FROM bookings WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return Booking(**dict(row))


def available_slots(booking_date: date) -> list[str]:
    with get_db() as connection:
        rows = connection.execute(
            "SELECT time_slot FROM bookings WHERE booking_date = ? AND status = 'confirmed'",
            (booking_date.isoformat(),),
        ).fetchall()
    taken = {row["time_slot"] for row in rows}
    return [slot for slot in TIME_SLOTS if slot not in taken and not is_past(booking_date, slot)]


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/bookings", response_model=list[Booking])
def list_bookings() -> list[Booking]:
    with get_db() as connection:
        rows = connection.execute("SELECT * FROM bookings ORDER BY booking_date, time_slot, id").fetchall()
    return [Booking(**dict(row)) for row in rows]


@app.post("/bookings", response_model=Booking, status_code=201)
def add_booking(data: BookingCreate) -> Booking:
    try:
        return create_booking(data)
    except SlotUnavailableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _format_slots(booking_date: date, slots: list[str]) -> str:
    if not slots:
        return f"Lo siento, no quedan horarios libres para el {booking_date.isoformat()}. ¿Quieres probar otro día?"
    return f"Horarios libres para el {booking_date.isoformat()}: {', '.join(slots)}."


HELP_MESSAGE = (
    "Puedo ayudarte a consultar horarios o agendar una cita. Ejemplos:\n"
    "• \"¿Qué horarios tienen libres mañana?\"\n"
    "• \"Quiero agendar un corte, me llamo Juan, mañana a las 10:00\"\n"
    f"Servicios: {', '.join(dict.fromkeys(SERVICES.values()))}."
)


@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatMessage) -> ChatResponse:
    today = date.today()
    message = payload.message
    intent = detect_intent(message)

    if intent == "availability":
        booking_date = extract_date(message, today) or today
        return ChatResponse(intent=intent, reply=_format_slots(booking_date, available_slots(booking_date)))

    if intent == "booking":
        request = parse_booking_request(message, today)
        missing = request.missing_fields()
        if missing:
            return ChatResponse(
                intent=intent,
                reply=(
                    f"¡Con gusto agendo tu cita! Me falta {', '.join(missing)}. "
                    "Envíame todo en un mensaje, por ejemplo: "
                    "\"Quiero agendar un corte, me llamo Juan, mañana a las 10:00\"."
                ),
            )
        if request.booking_date < today:
            return ChatResponse(intent=intent, reply="No puedo agendar citas en fechas pasadas. ¿Qué otro día te sirve?")
        if request.time_slot not in TIME_SLOTS:
            return ChatResponse(
                intent=intent,
                reply=(
                    f"El horario {request.time_slot} no está disponible (atendemos con citas de {TIME_SLOTS[0]} a {TIME_SLOTS[-1]}, cada hora). "
                    + _format_slots(request.booking_date, available_slots(request.booking_date))
                ),
            )
        try:
            booking = create_booking(
                BookingCreate(
                    client_name=request.client_name,
                    service=request.service,
                    booking_date=request.booking_date,
                    time_slot=request.time_slot,
                )
            )
        except SlotUnavailableError as error:
            return ChatResponse(
                intent=intent,
                reply=f"{error} " + _format_slots(request.booking_date, available_slots(request.booking_date)),
            )
        return ChatResponse(
            intent=intent,
            booking=booking,
            reply=(
                f"✅ ¡Listo, {booking.client_name}! Tu cita de {booking.service} quedó confirmada "
                f"para el {booking.booking_date.isoformat()} a las {booking.time_slot}. ¡Te esperamos!"
            ),
        )

    if intent == "greeting":
        return ChatResponse(intent=intent, reply=f"¡Hola! 💈 Bienvenido a la barbería. {HELP_MESSAGE}")

    return ChatResponse(intent=intent, reply=f"No te entendí del todo. {HELP_MESSAGE}")
