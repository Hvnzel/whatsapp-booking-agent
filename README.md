# WhatsApp Booking Agent

Agente de reservas por WhatsApp construido con **Python 3.12** y **FastAPI**. Expone una API HTTP que servirá de backend para recibir mensajes de WhatsApp y gestionar citas/reservas, persistiendo los datos en **SQLite**. Las conversaciones las interpreta un **LLM local vía [Ollama](https://ollama.com)** con memoria por sesión; el backend valida cada reserva antes de guardarla.

## Demo

![Demo del asistente de reservas con Ollama (Gemma 4)](docs/demo-chat.png)

## Estructura

```
app/
  main.py         # Aplicación FastAPI (endpoints, orquestación del chat e interfaz web)
  llm_agent.py    # Cliente de Ollama: system prompt, llamada a /api/chat y validación del JSON
  chat.py         # Reglas del negocio: servicios, horarios y normalización de datos
  database.py     # SQLite: tablas bookings y chat_messages (memoria de conversación)
  static/
    index.html    # Interfaz web: chat tipo WhatsApp + tabla de citas en vivo
tests/
  test_health.py
  test_bookings.py
  test_chat_llm.py  # Pruebas del chat con Ollama simulado (mocks)
.env.example
requirements.txt
```

## Endpoints

| Método | Ruta        | Descripción |
|--------|-------------|-------------|
| GET    | `/`         | Interfaz web del simulador |
| GET    | `/health`   | Estado del servicio |
| GET    | `/bookings` | Lista las citas ordenadas por fecha y hora |
| POST   | `/bookings` | Agenda una cita (`client_name`, `service`, `booking_date`, `time_slot`). Devuelve 400 si el horario ya está ocupado |
| POST   | `/chat`     | Asistente con LLM: `{"message": "...", "session_id": "..."}` (`session_id` opcional, por defecto `"default"`) |
| GET    | `/chat/{session_id}` | Historial reciente de la conversación |
| DELETE | `/chat/{session_id}` | Borra la conversación para empezar de cero |

Horarios de atención: citas de 1 hora, cada hora en punto de 09:00 a 17:00.

### Cómo funciona `/chat`

1. Se guarda el mensaje del usuario en `chat_messages`.
2. Se envían a Ollama los últimos 12 mensajes de la sesión junto con un system prompt que incluye la fecha/hora del servidor, los servicios, las reglas de horario y los horarios libres/ocupados reales de los próximos 7 días.
3. El modelo responde un JSON `{"action", "reply", "client_name", "service", "booking_date", "time_slot"}` y el backend actúa según `action`:
   - `check_availability`: responde con los horarios libres reales de SQLite para `booking_date`.
   - `create_booking`: valida que estén los 4 datos, que no sea fecha/hora pasada y que no haya conflicto; solo entonces guarda y confirma. Si algo falla, pide el dato o propone horarios libres.
   - `reply`: devuelve el texto del modelo.
4. Se guarda la respuesta final en `chat_messages`.

Si Ollama no está encendido, tarda demasiado o responde un JSON inválido, `/chat` responde `200` con `"action": "error"` y un mensaje en español explicando cómo verificar Ollama.

## Requisitos

- Python 3.12
- [Ollama](https://ollama.com) con el modelo configurado descargado:

```bash
ollama pull gemma4
ollama serve   # si no está corriendo ya como app/servicio
```

## Configuración

Copia `.env.example` a `.env` y ajusta los valores (el archivo `.env` está ignorado por git):

| Variable | Por defecto | Descripción |
|----------|-------------|-------------|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | URL de Ollama |
| `OLLAMA_MODEL` | `gemma4` | Modelo a usar |
| `OLLAMA_TIMEOUT` | `60` | Segundos máximos de espera por respuesta |
| `DATABASE_PATH` | `booking.db` | Archivo SQLite |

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

Las pruebas simulan las respuestas de Ollama con `monkeypatch`, así que no necesitan Ollama corriendo.
