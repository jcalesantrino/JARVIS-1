import asyncio

from jarvis import Event, EventBus


def test_publish_delivers_to_subscriber() -> None:
    async def run() -> None:
        bus = EventBus()
        received: list[Event] = []

        async def handler(event: Event) -> None:
            received.append(event)

        bus.subscribe("ping", handler)
        event = Event(topic="ping", payload={"ok": True})
        await bus.publish(event)

        assert received == [event]

    asyncio.run(run())


def test_publish_ignores_unrelated_topics() -> None:
    async def run() -> None:
        bus = EventBus()
        received: list[Event] = []

        async def handler(event: Event) -> None:
            received.append(event)

        bus.subscribe("ping", handler)
        await bus.publish(Event(topic="pong", payload={}))

        assert received == []

    asyncio.run(run())
