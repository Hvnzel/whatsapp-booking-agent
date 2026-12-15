from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("app.database.DATABASE_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as test_client:
        yield test_client


def tomorrow() -> str:
    return (date.today() + timedelta(days=1)).isoformat()


def booking_payload(**overrides):
    payload = {
        "client_name": "Juan Pérez",
        "service": "Corte de cabello",
        "booking_date": tomorrow(),
        "time_slot": "10:00",
    }
    payload.update(overrides)
    return payload


def test_create_booking_succeeds(client):
    response = client.post("/bookings", json=booking_payload())

    assert response.status_code == 201
    body = response.json()
    assert body["id"] > 0
    assert body["client_name"] == "Juan Pérez"
    assert body["service"] == "Corte de cabello"
    assert body["booking_date"] == tomorrow()
    assert body["time_slot"] == "10:00"
    assert body["status"] == "confirmed"


def test_duplicate_date_and_time_is_rejected(client):
    assert client.post("/bookings", json=booking_payload()).status_code == 201

    response = client.post("/bookings", json=booking_payload(client_name="Ana"))

    assert response.status_code == 400
    assert "ya está reservado" in response.json()["detail"]
    assert len(client.get("/bookings").json()) == 1


def test_same_time_on_different_date_is_allowed(client):
    other_day = (date.today() + timedelta(days=2)).isoformat()
    assert client.post("/bookings", json=booking_payload()).status_code == 201
    assert client.post("/bookings", json=booking_payload(booking_date=other_day)).status_code == 201


def test_invalid_time_slot_is_rejected(client):
    response = client.post("/bookings", json=booking_payload(time_slot="22:00"))

    assert response.status_code == 422


def test_past_date_is_rejected(client):
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    response = client.post("/bookings", json=booking_payload(booking_date=yesterday))

    assert response.status_code == 400
    assert client.get("/bookings").json() == []


def test_list_bookings_ordered_by_date_and_time(client):
    day_after = (date.today() + timedelta(days=2)).isoformat()
    client.post("/bookings", json=booking_payload(booking_date=day_after, time_slot="09:00"))
    client.post("/bookings", json=booking_payload(time_slot="15:00"))
    client.post("/bookings", json=booking_payload(time_slot="11:00"))

    bookings = client.get("/bookings").json()

    assert [(b["booking_date"], b["time_slot"]) for b in bookings] == [
        (tomorrow(), "11:00"),
        (tomorrow(), "15:00"),
        (day_after, "09:00"),
    ]


def test_chat_shows_available_slots(client):
    client.post("/bookings", json=booking_payload(time_slot="10:00"))

    response = client.post("/chat", json={"message": "¿Qué horarios tienen disponibles mañana?"})

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "availability"
    assert tomorrow() in body["reply"]
    assert "09:00" in body["reply"]
    assert "10:00" not in body["reply"]


def test_chat_creates_booking(client):
    response = client.post(
        "/chat",
        json={"message": "Hola, quiero agendar un corte y barba, me llamo Carlos Gómez, para mañana a las 3 de la tarde"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "booking"
    assert body["booking"]["client_name"] == "Carlos Gómez"
    assert body["booking"]["service"] == "Corte y barba"
    assert body["booking"]["booking_date"] == tomorrow()
    assert body["booking"]["time_slot"] == "15:00"
    assert "confirmada" in body["reply"]

    bookings = client.get("/bookings").json()
    assert len(bookings) == 1
    assert bookings[0]["client_name"] == "Carlos Gómez"


def test_chat_rejects_occupied_slot(client):
    client.post("/bookings", json=booking_payload(time_slot="11:00"))

    response = client.post(
        "/chat", json={"message": f"Quiero reservar un afeitado, soy Luis, el {tomorrow()} a las 11:00"}
    )

    body = response.json()
    assert body["booking"] is None
    assert "ya está reservado" in body["reply"]
    assert len(client.get("/bookings").json()) == 1


def test_chat_parses_name_and_explicit_date(client):
    response = client.post(
        "/chat",
        json={"message": f"Quiero reservar barba a nombre de María López el {tomorrow()} a las 9 de la mañana"},
    )

    booking = response.json()["booking"]
    assert booking["client_name"] == "María López"
    assert booking["service"] == "Arreglo de barba"
    assert booking["booking_date"] == tomorrow()
    assert booking["time_slot"] == "09:00"


def test_chat_understands_morning_and_half_hours(client):
    response = client.post(
        "/chat", json={"message": "Quiero reservar un corte, soy Ana, mañana a las 9 por la mañana"}
    )
    assert response.json()["booking"]["booking_date"] == tomorrow()
    assert response.json()["booking"]["time_slot"] == "09:00"

    response = client.post(
        "/chat", json={"message": "Quiero reservar un corte, soy Luis, mañana a las 10 y media"}
    )
    body = response.json()
    assert body["booking"] is None
    assert "10:30 no está disponible" in body["reply"]

    response = client.post(
        "/chat", json={"message": "Quiero reservar barba, soy Eva, mañana a las 11 am porque trabajo por la tarde"}
    )
    assert response.json()["booking"]["time_slot"] == "11:00"


def test_chat_asks_for_missing_details(client):
    response = client.post("/chat", json={"message": "Quiero agendar una cita"})

    body = response.json()
    assert body["intent"] == "booking"
    assert body["booking"] is None
    assert "tu nombre" in body["reply"]
    assert client.get("/bookings").json() == []


def test_index_serves_web_interface(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
