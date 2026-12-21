import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from bleak import BleakClient

DEVICE_ADDRESS = "FD:AD:E2:AB:36:01"
CHARACTERISTIC_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

HOST = "127.0.0.1"
PORT = 8765

CONNECT_TIMEOUT = 10
RECONNECT_DELAY = 2
WRITE_TIMEOUT = 2

VALID_COMMANDS = {
    "F": "FORWARD",
    "R": "RIGHT",
    "L": "LEFT",
    "S": "STOP",
    "N": "NEUTRAL"
}

ble_client = None
event_loop = None
connection_lost = None


def is_connected():
    client = ble_client
    return client is not None and client.is_connected


def request_reconnect():
    """Ask the connection loop to drop the link and reconnect (thread-safe)."""
    if event_loop is not None and connection_lost is not None:
        event_loop.call_soon_threadsafe(connection_lost.set)


class GestureHandler(BaseHTTPRequestHandler):

    def respond(self, status, message):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()
        self.wfile.write(message.encode("utf-8"))

    def do_OPTIONS(self):
        print("Received HTTP OPTIONS preflight request")
        self.respond(200, "Preflight OK")

    def do_GET(self):
        print("Received HTTP GET:", self.path)

        parsed = urlparse(self.path)

        if parsed.path == "/status":
            self.respond(200, "connected" if is_connected() else "disconnected")
            return

        if parsed.path != "/gesture":
            self.respond(404, "Unknown endpoint")
            return

        params = parse_qs(parsed.query)
        command = params.get("command", [""])[0].upper()

        if command not in VALID_COMMANDS:
            self.respond(400, "Invalid command")
            return

        client = ble_client

        if client is None or not client.is_connected:
            self.respond(503, "Car not connected, reconnecting")
            return

        try:
            future = asyncio.run_coroutine_threadsafe(
                client.write_gatt_char(
                    CHARACTERISTIC_UUID,
                    command.encode("utf-8"),
                    response=True
                ),
                event_loop
            )

            future.result(timeout=WRITE_TIMEOUT)

            print(f"Sent: {VALID_COMMANDS[command]} ({command})")
            self.respond(200, f"Sent {VALID_COMMANDS[command]}")

        except Exception as error:
            print("BLE transmission error:", repr(error))
            request_reconnect()
            self.respond(503, "BLE transmission failed, reconnecting")

    def log_message(self, format, *args):
        print("HTTP:", format % args)


async def connection_loop():
    """Keep the Bluetooth link alive, reconnecting whenever it drops."""
    global ble_client, connection_lost

    connection_lost = asyncio.Event()

    def on_disconnect(_client):
        event_loop.call_soon_threadsafe(connection_lost.set)

    while True:
        connection_lost.clear()
        client = BleakClient(
            DEVICE_ADDRESS,
            disconnected_callback=on_disconnect
        )

        try:
            print("Connecting to the car's Bluetooth module...")
            await client.connect(timeout=CONNECT_TIMEOUT)

            ble_client = client
            print("BLE connected successfully!")

            await connection_lost.wait()
            print("BLE connection lost.")

        except Exception as error:
            print("BLE connection attempt failed:", repr(error))

        finally:
            ble_client = None

            try:
                await client.disconnect()
            except Exception:
                pass

        print(f"Retrying in {RECONNECT_DELAY} seconds...")
        await asyncio.sleep(RECONNECT_DELAY)


async def main():
    global event_loop

    event_loop = asyncio.get_running_loop()

    server = ThreadingHTTPServer(
        (HOST, PORT),
        GestureHandler
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True
    )
    thread.start()

    print(f"Gesture server running at http://{HOST}:{PORT}")
    print("Waiting for gesture commands...")

    try:
        await connection_loop()

    finally:
        print("Stopping HTTP server...")
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBridge stopped.")
