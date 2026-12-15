# WhatsApp Booking Agent

Agente de reservas por WhatsApp construido con **Python 3.12** y **FastAPI**. Expone una API HTTP que servirá de backend para recibir mensajes de WhatsApp y gestionar citas/reservas, persistiendo los datos en **SQLite**.

## Estructura

```
app/
  main.py       # Aplicación FastAPI (endpoint GET /health)
  database.py   # Configuración inicial de SQLite
tests/
  test_health.py
requirements.txt
```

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

El servidor queda disponible en http://127.0.0.1:8000. Comprueba que funciona con:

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
