"""
Connects to the backend's WebSocket and prints every event as it
arrives. This is the real end-to-end test for component 4: run this
alongside the actual backend server and the actual Telegram listener,
send yourself a test message, and watch it flow all the way through --
Telegram -> listener -> database -> backend polling -> this script.

Setup (three things running at once, in separate terminals):
    1. uvicorn backend_api:app
    2. python telegram_listener.py
    3. python test_websocket_live.py   (this script)

Then message yourself in the test group and watch this terminal --
should print a "new_signal_trade" (or "new_analysis_entry") event
within ~1.5 seconds of the listener finishing processing it.
"""
import asyncio
import json

import websockets

WS_URL = "ws://localhost:8000/ws"


async def listen():
    print(f"Connecting to {WS_URL} ...")
    async with websockets.connect(WS_URL) as ws:
        print("Connected. Waiting for events -- send yourself a test message now.\n")
        while True:
            message = await ws.recv()
            event = json.loads(message)
            print(f"[{event['type']}] {json.dumps(event['data'], indent=2)}\n")


if __name__ == "__main__":
    try:
        asyncio.run(listen())
    except KeyboardInterrupt:
        print("\nStopped.")
