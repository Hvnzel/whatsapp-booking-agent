import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError, field_validator

from app.chat import SERVICES, TIME_SLOTS, describe_date, parse_date

load_dotenv()

DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "gemma4"
DEFAULT_OLLAMA_TIMEOUT = 60.0


@dataclass(frozen=True)
class OllamaSettings:
    base_url: str
    model: str
    timeout: float


def get_settings() -> OllamaSettings:
    try:
        timeout = float(os.getenv("OLLAMA_TIMEOUT", DEFAULT_OLLAMA_TIMEOUT))
    except ValueError:
        timeout = DEFAULT_OLLAMA_TIMEOUT
    return OllamaSettings(
        base_url=os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL).rstrip("/"),
        model=os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL),
        timeout=timeout,
    )


def public_url(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit(parts._replace(netloc=host))


class AgentDecision(BaseModel):
    action: Literal["reply", "check_availability", "create_booking"]
    reply: str = ""
    client_name: str | None = None
    service: str | None = None
    booking_date: str | None = None
    time_slot: str | None = None

    @field_validator("reply", mode="before")
    @classmethod
    def coerce_reply(cls, value: object) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("client_name", "service", "booking_date", "time_slot", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        value = str(value).strip()
        return value if value and value.lower() not in {"null", "none"} else None


class LLMError(Exception):
    """Error controlado con un mensaje listo para mostrar al usuario."""


@dataclass(frozen=True)
class DaySchedule:
    day: date
    free: list[str]
    taken: list[str]


RESPONSE_FORMAT = (
    '{"action": "reply" | "check_availability" | "create_booking", '
    '"reply": "texto para el usuario", "client_name": string|null, "service": string|null, '
    '"booking_date": "YYYY-MM-DD"|null, "time_slot": "HH:MM"|null}'
)


def build_system_prompt(now: datetime, schedule: list[DaySchedule]) -> str:
    agenda = "\n".join(
        f"- {describe_date(day.day)}: libres [{', '.join(day.free) or 'ninguno'}]; "
        f"ocupados [{', '.join(day.taken) or 'ninguno'}]"
        for day in schedule
    )
    return f"""Eres el recepcionista de una barbería y atiendes por WhatsApp. Eres amable, cercano y conciso; escribes en español natural, con frases cortas.

Fecha y hora actual del servidor: {describe_date(now.date())}, {now.strftime('%H:%M')}.

Servicios disponibles: {', '.join(SERVICES)}.

Reglas de horario:
- Las citas duran exactamente 1 hora y solo empiezan en punto: {', '.join(TIME_SLOTS)}.
- No se puede reservar en fechas u horas que ya pasaron.
- No se puede reservar un horario que ya esté ocupado.

Agenda real (consultada ahora en la base de datos):
{agenda}

Para agendar necesitas los 4 datos: nombre del cliente, servicio, fecha y hora. Usa todo el historial de la conversación para recordar los datos que el cliente ya te dio y pide solo los que falten. Convierte expresiones como "mañana" o "el viernes" a fechas YYYY-MM-DD y horas como "3 de la tarde" a HH:MM (24 h). Si un mensaje empieza con "[mensaje del ...]", se envió ese día: interpreta sus fechas relativas respecto a esa fecha, no a hoy.

Responde SIEMPRE y únicamente con un objeto JSON con esta estructura exacta:
{RESPONSE_FORMAT}

Elige "action" así:
- "check_availability": el cliente pregunta qué horarios hay libres; indica la fecha en booking_date.
- "create_booking": el cliente quiere reservar y ya confirmó los 4 datos; complétalos todos.
- "reply": cualquier otra conversación (saludos, dudas, pedir un dato que falta).
En "reply" escribe el mensaje para el cliente. Incluye en los demás campos todos los datos de la reserva que ya conozcas y usa null en los que no sepas. Nunca confirmes una cita por tu cuenta: el sistema la valida y confirma."""


def _extract_json(content: str) -> dict:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            raise
        data = json.loads(match[0])
    if not isinstance(data, dict):
        raise ValueError("la respuesta no es un objeto JSON")
    return data


def _history_content(item: dict[str, str], today: date) -> str:
    sent_on = parse_date((item.get("created_at") or "")[:10])
    if sent_on and sent_on != today:
        return f"[mensaje del {describe_date(sent_on)}] {item['content']}"
    return item["content"]


def ask_agent(history: list[dict[str, str]], schedule: list[DaySchedule], now: datetime | None = None) -> AgentDecision:
    settings = get_settings()
    check_hint = (
        f"Para verificar que Ollama esté encendido, ejecuta `ollama serve` (o abre la app de Ollama) "
        f"y comprueba que responda en {public_url(settings.base_url)}."
    )
    now = now or datetime.now()
    messages = [{"role": "system", "content": build_system_prompt(now, schedule)}]
    messages += [{"role": item["role"], "content": _history_content(item, now.date())} for item in history]
    payload = {
        "model": settings.model,
        "messages": messages,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2},
    }

    try:
        response = httpx.post(
            f"{settings.base_url}/api/chat",
            json=payload,
            timeout=httpx.Timeout(settings.timeout, connect=5.0),
        )
        response.raise_for_status()
    except httpx.TimeoutException as error:
        raise LLMError(
            f"⏳ El asistente (Ollama, modelo {settings.model}) tardó demasiado en responder. "
            "Intenta de nuevo en un momento; si persiste, revisa que el equipo no esté saturado "
            f"o aumenta OLLAMA_TIMEOUT en el archivo .env. {check_hint}"
        ) from error
    except httpx.HTTPStatusError as error:
        raise LLMError(
            f"⚠️ Ollama respondió con un error ({error.response.status_code}). "
            f"Verifica que el modelo esté descargado con `ollama pull {settings.model}` "
            f"y que OLLAMA_MODEL en tu .env sea correcto. {check_hint}"
        ) from error
    except (httpx.HTTPError, OSError) as error:
        raise LLMError(
            f"🔌 No pude conectarme con el asistente de IA (Ollama) en {public_url(settings.base_url)}. "
            "Verifica que Ollama esté encendido (ejecuta `ollama serve` o abre la app de Ollama), "
            f"que el modelo esté disponible con `ollama pull {settings.model}` y que OLLAMA_BASE_URL "
            "en tu .env sea correcta."
        ) from error

    try:
        content = response.json()["message"]["content"]
        return AgentDecision.model_validate(_extract_json(content))
    except (ValueError, KeyError, TypeError, ValidationError) as error:
        raise LLMError(
            "🤔 El asistente devolvió una respuesta que no pude entender. "
            "¿Puedes repetir tu mensaje? Si sigue pasando, prueba con otro modelo en OLLAMA_MODEL. "
            f"{check_hint}"
        ) from error
