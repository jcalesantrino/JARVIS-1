# JARVIS-1

Event-driven personal assistant core in Python.

## Project Structure

```text
src/
  jarvis/
    __init__.py
    bus.py
pyproject.toml
.env.example
.gitignore
```

## Setup

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env
```

## Quick Example

```python
import asyncio
from jarvis import Event, EventBus


async def main() -> None:
    bus = EventBus()

    async def on_greeting(event: Event) -> None:
        print(f"Received {event.name}: {event.payload}")

    bus.subscribe("greeting", on_greeting)
    await bus.publish(Event(name="greeting", payload={"message": "Hello"}))


if __name__ == "__main__":
    asyncio.run(main())
```
