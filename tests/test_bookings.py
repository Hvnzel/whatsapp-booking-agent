from datetime import date, timedelta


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


def test_index_serves_web_interface(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
