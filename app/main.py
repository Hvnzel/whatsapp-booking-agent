import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from app.chat import (
    SERVICES,
    TIME_SLOTS,
    describe_date,
    is_past,
    match_service,
    normalize_time_slot,
    parse_date,
)
from app.database import (
    clear_chat_history,
    get_booked_slots,
    get_db,
    get_recent_messages,
    init_db,
    save_chat_message,
)
from app.llm_agent import AgentDecision, DaySchedule, LLMError, ask_agent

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
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="default", min_length=1, max_length=100)

    @field_validator("message", "session_id")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("no puede estar vacío")
        return value


class ChatResponse(BaseModel):
    reply: str
    action: str
    session_id: str
    booking: Booking | None = None


class ChatHistoryItem(BaseModel):
    role: str
    content: str
    created_at: str


class ChatHistory(BaseModel):
    session_id: str
    messages: list[ChatHistoryItem]


class ChatCleared(BaseModel):
    session_id: str
    deleted: int


def slot_taken_message(booking_date: date, time_slot: str) -> str:
    return f"El horario {time_slot} del {booking_date.isoformat()} ya está reservado. Por favor elige otro horario."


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
    taken = get_booked_slots(booking_date.isoformat())
    return [slot for slot in TIME_SLOTS if slot not in taken and not is_past(booking_date, slot)]


SCHEDULE_DAYS = 7


def upcoming_schedule(today: date, days: int = SCHEDULE_DAYS) -> list[DaySchedule]:
    schedule = []
    for offset in range(days):
        day = today + timedelta(days=offset)
        taken = get_booked_slots(day.isoformat())
        schedule.append(
            DaySchedule(
                day=day,
                free=[slot for slot in TIME_SLOTS if slot not in taken and not is_past(day, slot)],
                taken=sorted(taken),
            )
        )
    return schedule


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
        return f"Lo siento, no quedan horarios libres para el {describe_date(booking_date)}. ¿Quieres probar otro día?"
    return f"Horarios libres para el {describe_date(booking_date)}: {', '.join(slots)}."


FIELD_LABELS = {
    "client_name": "tu nombre",
    "service": "el servicio",
    "booking_date": "la fecha",
    "time_slot": "la hora",
}


def _join_labels(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} y {labels[-1]}"


def handle_check_availability(decision: AgentDecision) -> str:
    today = date.today()
    booking_date = parse_date(decision.booking_date) or today
    if booking_date < today:
        return f"El {describe_date(booking_date)} ya pasó. " + _format_slots(today, available_slots(today))
    slots = available_slots(booking_date)
    reply = _format_slots(booking_date, slots)
    return f"{reply} ¿Cuál prefieres?" if slots else reply


def handle_create_booking(decision: AgentDecision) -> tuple[str, Booking | None]:
    client_name = decision.client_name
    service = match_service(decision.service)
    booking_date = parse_date(decision.booking_date)
    time_slot = normalize_time_slot(decision.time_slot)

    values = {"client_name": client_name, "service": service, "booking_date": booking_date, "time_slot": time_slot}
    missing = [FIELD_LABELS[field] for field, value in values.items() if value is None]
    if missing:
        reply = f"¡Con gusto agendo tu cita! Solo me falta {_join_labels(missing)}."
        if decision.service and service is None:
            reply += f" Los servicios disponibles son: {', '.join(SERVICES)}."
        if booking_date and time_slot is None and booking_date >= date.today():
            reply += " " + _format_slots(booking_date, available_slots(booking_date))
        return reply, None

    if time_slot not in TIME_SLOTS:
        return (
            f"El horario {time_slot} no es válido: atendemos con citas de 1 hora en punto, "
            f"de {TIME_SLOTS[0]} a {TIME_SLOTS[-1]}. " + _format_slots(booking_date, available_slots(booking_date)),
            None,
        )

    try:
        booking = create_booking(
            BookingCreate(client_name=client_name, service=service, booking_date=booking_date, time_slot=time_slot)
        )
    except SlotUnavailableError as error:
        alternative_date = max(booking_date, date.today())
        return f"{error} " + _format_slots(alternative_date, available_slots(alternative_date)), None

    return (
        f"✅ ¡Listo, {booking.client_name}! Tu cita de {booking.service} quedó confirmada "
        f"para el {describe_date(booking.booking_date)} a las {booking.time_slot}. ¡Te esperamos!",
        booking,
    )


@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatMessage) -> ChatResponse:
    session_id = payload.session_id
    save_chat_message(session_id, "user", payload.message)

    try:
        decision = ask_agent(get_recent_messages(session_id), upcoming_schedule(date.today()))
    except LLMError as error:
        return ChatResponse(action="error", session_id=session_id, reply=str(error))

    booking = None
    if decision.action == "check_availability":
        reply = handle_check_availability(decision)
    elif decision.action == "create_booking":
        reply, booking = handle_create_booking(decision)
    else:
        reply = decision.reply or "¿En qué te puedo ayudar? Puedo consultar horarios o agendar tu cita."

    save_chat_message(session_id, "assistant", reply)
    return ChatResponse(action=decision.action, session_id=session_id, reply=reply, booking=booking)


@app.get("/chat/{session_id}", response_model=ChatHistory)
def chat_history(session_id: str) -> ChatHistory:
    return ChatHistory(session_id=session_id, messages=get_recent_messages(session_id, limit=100))


@app.delete("/chat/{session_id}", response_model=ChatCleared)
def clear_chat(session_id: str) -> ChatCleared:
    return ChatCleared(session_id=session_id, deleted=clear_chat_history(session_id))
