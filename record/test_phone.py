import socketserver
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import phone


class TestPhone(unittest.TestCase):
    def test_pair(self):
        commands = []

        class Device(socketserver.StreamRequestHandler):
            def handle(self):
                code, command = self.rfile.readline().decode().strip().split(" ", 1)
                if code == "1234":
                    commands.append(command)
                    state = command.split()[1] if command.startswith("start ") else "idle"
                    self.wfile.write(f"OK 100 200 {state}\n".encode())

        with socketserver.TCPServer(("127.0.0.1", 0), Device) as server, tempfile.TemporaryDirectory() as tmp:
            connect = phone.socket.create_connection
            def local(address, timeout):
                return connect(server.server_address, timeout)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch("phone.socket.create_connection", local), patch("getpass.getpass", return_value="1234"):
                    def fail():
                        raise ValueError("trial failed")
                    with self.assertRaises(ValueError):
                        phone.paired_record(fail, "localhost", tmp)
                    self.assertEqual(commands[0], "status")
                    self.assertEqual(commands[2], "stop " + commands[1].split()[1])
                    self.assertEqual(len((Path(tmp)/"phone_timing.csv").read_text().splitlines()), 4)
                    with self.assertRaises(RuntimeError):
                        phone.request("localhost", "bad", "stop")
            finally:
                server.shutdown()

    def test_standalone(self):
        self.assertEqual(phone.paired_record(lambda: 42, None, None), 42)
