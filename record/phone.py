"""Optional Phone IMU client. Uses only the Python standard library."""
import argparse
import csv
import getpass
import socket
import time
from pathlib import Path


def request(host, code, command, directory=None):
    with socket.create_connection((host, 8765), timeout=4) as sock:
        if command.startswith("start "):
            # Opening the preferred camera and then its backup can take two timeouts.
            sock.settimeout(12)
        before = time.time_ns()
        sock.sendall(f"{code} {command}\n".encode())
        with sock.makefile("rb") as stream:
            reply = stream.readline(512).decode().strip()
        after = time.time_ns()
    parts = reply.split()
    if len(parts) != 4 or parts[0] != "OK":
        raise RuntimeError(reply or "No reply. Check pairing code and phone status.")
    print("Phone IMU", reply)
    if directory:
        path = Path(directory) / "phone_timing.csv"
        with path.open("a", newline="") as f:
            writer = csv.writer(f)
            if f.tell() == 0:
                writer.writerow(["command", "pc_send_unix_ns", "pc_receive_unix_ns",
                                 "phone_elapsed_ns", "phone_unix_ms", "state"])
            writer.writerow([command, before, after, *parts[1:]])
    return parts[3]


def paired_record(record, host, directory):
    if not host:
        return record()
    code = getpass.getpass("Phone IMU code: ").strip()
    trial = f"muse_{time.time_ns()}"
    if request(host, code, "status", directory) != "idle":
        raise RuntimeError("Phone already recording")
    try:
        request(host, code, f"start {trial} 200", directory)
        record()
    finally:
        try:
            request(host, code, f"stop {trial}", directory)
        except Exception as exc:
            print("Check phone and stop manually if needed.", exc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("host")
    parser.add_argument("action", choices=["start", "stop", "status"])
    parser.add_argument("trial", nargs="?", default="remote")
    parser.add_argument("--hz", type=int, choices=[50, 100, 200], default=200)
    args = parser.parse_args()
    cmd = f"start {args.trial} {args.hz}" if args.action == "start" else args.action
    request(args.host, getpass.getpass("Phone IMU code: ").strip(), cmd)
