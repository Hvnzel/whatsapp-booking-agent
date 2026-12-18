from datetime import date, datetime, timedelta
from json import dumps

import httpx
import pytest

from app import llm_agent
from app.llm_agent import DaySchedule, ask_agent, build_system_prompt


def tomorrow() -> str:
    return (date.today() + timedelta(days=1)).isoformat()


def decision(action="reply", reply="", **fields):
    data = {"action": action, "reply": reply, "client_name": None, "service": None, "booking_date": None, "time_slot": None}
    data.update(fields)
    return data


class FakeOllama:
    """Sustituye httpx.post dentro de app.llm_agent y devuelve respuestas programadas."""

    def __init__(self):
        self.responses: list = []
        self.requests: list[dict] = []

    def queue(self, *responses):
        self.responses.extend(responses)

    def __call__(self, url, json=None, timeout=None):
        self.requests.append({"url": url, "json": json})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        content = response if isinstance(response, str) else dumps(response)
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": content}},
            request=httpx.Request("POST", url),
        )


@pytest.fixture
def ollama(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setattr(llm_agent.httpx, "post", fake)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "modelo-prueba")
    return fake


def chat(client, message, session_id="sesion-1"):
    response = client.post("/chat", json={"message": message, "session_id": session_id})
    assert response.status_code == 200
    return response.json()


def test_multiturn_conversation_checks_availability_then_books(client, ollama):
    client.post(
        "/bookings",
        json={"client_name": "Ana", "service": "Corte de cabello", "booking_date": tomorrow(), "time_slot": "10:00"},
    )
    ollama.queue(
        decision("check_availability", "Déjame revisar.", booking_date=tomorrow()),
        decision("reply", "¡Perfecto! ¿A nombre de quién y qué servicio quieres?", booking_date=tomorrow(), time_slot="11:00"),
        decision(
            "create_booking",
            "Agendando...",
            client_name="Carlos Gómez",
            service="corte y barba",
            booking_date=tomorrow(),
            time_slot="11:00",
        ),
    )

    first = chat(client, "¿Qué horarios tienen libres mañana?")
    assert first["action"] == "check_availability"
    assert first["session_id"] == "sesion-1"
    assert tomorrow() in first["reply"]
    assert "09:00" in first["reply"] and "11:00" in first["reply"]
    assert "10:00" not in first["reply"]

    second = chat(client, "Me sirve a las 11")
    assert second["action"] == "reply"
    assert second["booking"] is None

    third = chat(client, "Soy Carlos Gómez, quiero corte y barba")
    assert third["action"] == "create_booking"
    assert third["booking"]["client_name"] == "Carlos Gómez"
    assert third["booking"]["service"] == "Corte y barba"
    assert third["booking"]["booking_date"] == tomorrow()
    assert third["booking"]["time_slot"] == "11:00"
    assert "confirmada" in third["reply"]

    last_request = ollama.requests[-1]
    assert last_request["url"] == "http://ollama.test:11434/api/chat"
    assert last_request["json"]["model"] == "modelo-prueba"
    assert last_request["json"]["format"] == "json"
    messages = last_request["json"]["messages"]
    assert messages[0]["role"] == "system"
    assert [m["role"] for m in messages[1:]] == ["user", "assistant", "user", "assistant", "user"]
    assert messages[1]["content"] == "¿Qué horarios tienen libres mañana?"
    assert messages[2]["content"] == first["reply"]
    assert messages[-1]["content"] == "Soy Carlos Gómez, quiero corte y barba"

    bookings = client.get("/bookings").json()
    assert [(b["client_name"], b["time_slot"]) for b in bookings] == [("Ana", "10:00"), ("Carlos Gómez", "11:00")]

    history = client.get("/chat/sesion-1").json()["messages"]
    assert len(history) == 6
    assert history[-1] == {**history[-1], "role": "assistant", "content": third["reply"]}


def test_sessions_keep_separate_histories(client, ollama):
    ollama.queue(decision("reply", "Hola A"), decision("reply", "Hola B"))

    chat(client, "Mensaje de A", session_id="a")
    chat(client, "Mensaje de B", session_id="b")

    sent = ollama.requests[-1]["json"]["messages"][1:]
    assert sent == [{"role": "user", "content": "Mensaje de B"}]


def test_session_id_defaults_to_default(client, ollama):
    ollama.queue(decision("reply", "¡Hola! ¿En qué te ayudo?"))

    body = client.post("/chat", json={"message": "Hola"}).json()

    assert body["session_id"] == "default"
    assert body["reply"] == "¡Hola! ¿En qué te ayudo?"
    assert len(client.get("/chat/default").json()["messages"]) == 2


def test_backend_rejects_duplicate_slot_even_if_llm_tries_to_book(client, ollama):
    client.post(
        "/bookings",
        json={"client_name": "Ana", "service": "Corte de cabello", "booking_date": tomorrow(), "time_slot": "11:00"},
    )
    ollama.queue(
        decision(
            "create_booking",
            "¡Listo, tu cita está confirmada!",
            client_name="Luis",
            service="Afeitado clásico",
            booking_date=tomorrow(),
            time_slot="11:00",
        )
    )

    body = chat(client, "Soy Luis, quiero afeitado mañana a las 11")

    assert body["booking"] is None
    assert "ya está reservado" in body["reply"]
    assert "confirmada" not in body["reply"]
    assert "12:00" in body["reply"]
    assert len(client.get("/bookings").json()) == 1


def test_backend_rejects_past_date_even_if_llm_tries_to_book(client, ollama):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    ollama.queue(
        decision(
            "create_booking",
            "¡Listo!",
            client_name="Luis",
            service="Corte de cabello",
            booking_date=yesterday,
            time_slot="10:00",
        )
    )

    body = chat(client, "Agéndame ayer a las 10")

    assert body["booking"] is None
    assert "ya pasaron" in body["reply"]
    assert client.get("/bookings").json() == []


def test_create_booking_with_missing_fields_asks_for_them(client, ollama):
    ollama.queue(decision("create_booking", "¡Listo!", service="corte", booking_date=tomorrow()))

    body = chat(client, "Quiero un corte mañana")

    assert body["booking"] is None
    assert "tu nombre" in body["reply"]
    assert "la hora" in body["reply"]
    assert "09:00" in body["reply"]
    assert client.get("/bookings").json() == []


def test_create_booking_rejects_invalid_time_slot(client, ollama):
    ollama.queue(
        decision("create_booking", client_name="Eva", service="Cejas", booking_date=tomorrow(), time_slot="10:30")
    )

    body = chat(client, "Soy Eva, cejas mañana a las 10 y media")

    assert body["booking"] is None
    assert "10:30 no es válido" in body["reply"]
    assert client.get("/bookings").json() == []


@pytest.mark.parametrize(
    "error",
    [ConnectionError("connection refused"), httpx.ConnectError("connection refused")],
)
def test_friendly_message_when_ollama_is_down(client, ollama, error):
    ollama.queue(error)

    response = client.post("/chat", json={"message": "Hola", "session_id": "caida"})

    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "error"
    assert body["booking"] is None
    assert "Ollama" in body["reply"]
    assert "ollama serve" in body["reply"]
    assert "http://ollama.test:11434" in body["reply"]


def test_friendly_message_on_timeout(client, ollama):
    ollama.queue(httpx.ReadTimeout("timeout"))

    body = chat(client, "Hola")

    assert body["action"] == "error"
    assert "tardó demasiado" in body["reply"]
    assert "ollama serve" in body["reply"]


def test_friendly_message_on_invalid_json(client, ollama):
    ollama.queue("esto no es json", decision("bailar", "ok"))

    first = chat(client, "Hola")
    second = chat(client, "Hola otra vez")

    assert first["action"] == "error" and "no pude entender" in first["reply"]
    assert second["action"] == "error" and "no pude entender" in second["reply"]
    assert "ollama serve" in first["reply"] and "ollama serve" in second["reply"]


def test_delete_chat_clears_only_that_session(client, ollama):
    ollama.queue(decision("reply", "Hola 1"), decision("reply", "Hola 2"), decision("reply", "Empezamos de cero"))
    chat(client, "Hola", session_id="borrar")
    chat(client, "Hola", session_id="conservar")

    response = client.delete("/chat/borrar")

    assert response.status_code == 200
    assert response.json() == {"session_id": "borrar", "deleted": 2}
    assert client.get("/chat/borrar").json()["messages"] == []
    assert len(client.get("/chat/conservar").json()["messages"]) == 2

    chat(client, "Nuevo inicio", session_id="borrar")
    assert ollama.requests[-1]["json"]["messages"][1:] == [{"role": "user", "content": "Nuevo inicio"}]


def test_history_sent_to_llm_is_limited_to_recent_messages(client, ollama):
    ollama.queue(*[decision("reply", f"Respuesta {i}") for i in range(8)])

    for i in range(8):
        chat(client, f"Mensaje {i}")

    sent = ollama.requests[-1]["json"]["messages"][1:]
    assert len(sent) == 12
    assert sent[-1] == {"role": "user", "content": "Mensaje 7"}


def test_system_prompt_includes_rules_services_and_schedule():
    now = datetime(2026, 12, 17, 15, 30)
    schedule = [
        DaySchedule(day=date(2026, 12, 17), free=["16:00", "17:00"], taken=["09:00"]),
        DaySchedule(day=date(2026, 12, 18), free=["09:00", "11:00"], taken=["10:00"]),
    ]

    prompt = build_system_prompt(now, schedule)

    assert "jueves 2026-12-17, 15:30" in prompt
    assert "Corte de cabello" in prompt and "Diseño de cejas" in prompt
    assert "1 hora" in prompt and "ya pasaron" in prompt
    assert "viernes 2026-12-18: libres [09:00, 11:00]; ocupados [10:00]" in prompt
    assert '"action": "reply" | "check_availability" | "create_booking"' in prompt


def test_system_prompt_uses_real_bookings_from_sqlite(client, ollama):
    client.post(
        "/bookings",
        json={"client_name": "Ana", "service": "Corte de cabello", "booking_date": tomorrow(), "time_slot": "14:00"},
    )
    ollama.queue(decision("reply", "Hola"))

    chat(client, "Hola")

    system_prompt = ollama.requests[-1]["json"]["messages"][0]["content"]
    line = next(line for line in system_prompt.splitlines() if tomorrow() in line)
    assert "ocupados [14:00]" in line
    assert "14:00" not in line.split("ocupados")[0]


def test_messages_from_previous_days_are_tagged_with_their_date(ollama):
    ollama.queue(decision("reply", "ok"))
    history = [
        {"role": "user", "content": "Quiero cita mañana", "created_at": "2026-12-16T20:00:00"},
        {"role": "assistant", "content": "¿A qué hora?", "created_at": "2026-12-16T20:00:05"},
        {"role": "user", "content": "A las 10", "created_at": "2026-12-17T09:00:00"},
    ]

    ask_agent(history, [], now=datetime(2026, 12, 17, 9, 0))

    sent = [m["content"] for m in ollama.requests[-1]["json"]["messages"][1:]]
    assert sent == [
        "[mensaje del miércoles 2026-12-16] Quiero cita mañana",
        "[mensaje del miércoles 2026-12-16] ¿A qué hora?",
        "A las 10",
    ]


@pytest.mark.parametrize("password", ["secreto", "sec[reto"])
def test_error_messages_hide_credentials_in_ollama_url(client, ollama, monkeypatch, password):
    monkeypatch.setenv("OLLAMA_BASE_URL", f"https://usuario:{password}@ollama.test:11434")
    ollama.queue(httpx.ConnectError("refused"), httpx.ReadTimeout("timeout"))

    for _ in range(2):
        reply = chat(client, "Hola")["reply"]
        assert password not in reply and "usuario" not in reply
        assert "https://ollama.test:11434" in reply
