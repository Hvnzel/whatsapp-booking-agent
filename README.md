# WhatsApp Booking Agent

Agente de reservas por WhatsApp construido con **Python 3.12** y **FastAPI**. Expone una API HTTP que servirá de backend para recibir mensajes de WhatsApp y gestionar citas/reservas, persistiendo los datos en **SQLite**.

## Estructura

```
app/
  main.py         # Aplicación FastAPI (endpoints, simulador de chat e interfaz web)
  chat.py         # Interpretación de mensajes en español (intención, nombre, servicio, fecha, hora)
  database.py     # Configuración de SQLite (tabla bookings)
  static/
    index.html    # Interfaz web: chat tipo WhatsApp + tabla de citas en vivo
tests/
  test_health.py
  test_bookings.py
requirements.txt
```

## Endpoints

| Método | Ruta        | Descripción |
|--------|-------------|-------------|
| GET    | `/`         | Interfaz web del simulador |
| GET    | `/health`   | Estado del servicio |
| GET    | `/bookings` | Lista las citas ordenadas por fecha y hora |
| POST   | `/bookings` | Agenda una cita (`client_name`, `service`, `booking_date`, `time_slot`). Devuelve 400 si el horario ya está ocupado |
| POST   | `/chat`     | Simulador del asistente: `{"message": "..."}` |

Horarios de atención: citas cada hora de 09:00 a 17:00.

Ejemplos de mensajes para `/chat`:

- `¿Qué horarios tienen libres mañana?`
- `Quiero agendar un corte y barba, me llamo Carlos Gómez, el 2026-12-20 a las 3 de la tarde`

## Requisitos

- Python 3.12

## Instalación

```bash
python3.12 -m venv .venv
source .venv/bin/activate   # En Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Ejecutar el servidor localmente

```bash
uvicorn app.main:app --reload
```

El servidor queda disponible en http://127.0.0.1:8000. Abre esa URL en el navegador para usar el simulador. Comprueba que funciona con:

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok"}
```

La documentación interactiva está en http://127.0.0.1:8000/docs.

La base de datos SQLite se crea al arrancar en `booking.db` (configurable con la variable de entorno `DATABASE_PATH`).

## Ejecutar las pruebas

```bash
pytest
```
