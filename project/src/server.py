"""HTTP interface for running the RDQ simulation from a browser."""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import json
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from rdq import CHUNK_SIZE, MAX_RETRIES, RTO_NS, WINDOW
from rdq.config import CONFIG, simulator_hosts
from simulate import CASES


SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
WEB_DIR = SRC_DIR / "web"
# Keep run storage relative to the launch path, including the legacy src symlink.
RUNS_DIR = Path(__file__).absolute().parents[1] / "web_runs"
SIMULATE = SRC_DIR / "simulate.py"
ALL_CASES = "all"
_SERVER = CONFIG["server"]
_SIMULATION = CONFIG["simulation"]
MAX_INPUT_BYTES = _SERVER["max_input_bytes"]
MAX_BODY_BYTES = _SERVER["max_body_bytes"]
MAX_ACTIVE_RUNS = _SERVER["max_active_runs"]
MIN_FREE_DISK_BYTES = _SERVER["min_free_disk_bytes"]
RUN_ID_BYTES = _SERVER["run_id_bytes"]
RUN_ID_PATTERN = re.compile(rf"^[a-f0-9]{{{RUN_ID_BYTES * 2}}}$")
SAFE_FILE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".trace": "text/plain; charset=utf-8",
    ".bin": "application/octet-stream",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


def clean_input_name(name):
    if not isinstance(name, str):
        return "input.bin"
    cleaned = "".join(character for character in name if character.isprintable())
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return cleaned[:255] or "input.bin"


def configuration():
    return {
        "cases": list(CASES),
        "all_case": ALL_CASES,
        "max_input_bytes": MAX_INPUT_BYTES,
        "protocol": {
            "chunk_size": CHUNK_SIZE,
            "window": WINDOW,
            "rto_ms": RTO_NS / 1_000_000,
            "max_retries": MAX_RETRIES,
        },
        "link": {
            "data_rate": f"{_SIMULATION['link']['data_rate_mbps']:g} Mbps",
            "delay": f"{_SIMULATION['link']['delay_ms']:g} ms",
            "sender": f"{simulator_hosts()[0]}:{_SIMULATION['ports'][0]}",
            "receiver": f"{simulator_hosts()[1]}:{_SIMULATION['ports'][1]}",
        },
    }


class RunManager:
    def __init__(self, runs_dir=RUNS_DIR):
        self.runs_dir = runs_dir
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._runs = {}
        self._lock = threading.Lock()
        self._execution = threading.Lock()
        self._admission = threading.Lock()

    def create(self, case, input_bytes, input_name):
        # Serialize admission only. Queued runs also need disk for traces and outputs.
        with self._admission:
            with self._lock:
                active = sum(r['status'] in ('queued', 'running') for r in self._runs.values())
            if active >= MAX_ACTIVE_RUNS:
                raise BlockingIOError('Simulation queue full. Please retry shortly.')
            if shutil.disk_usage(self.runs_dir).free < MIN_FREE_DISK_BYTES:
                raise BlockingIOError('Insufficient server storage for a new simulation.')
            return self._create(case, input_bytes, input_name)

    def _create(self, case, input_bytes, input_name):
        run_id = secrets.token_hex(RUN_ID_BYTES)
        run_dir = self.runs_dir / run_id
        run_dir.mkdir()
        input_path = None
        if input_bytes is not None:
            input_path = run_dir / "input.bin"
            input_path.write_bytes(input_bytes)
        state = {
            "id": run_id,
            "case": case,
            "input_name": input_name if input_bytes is not None else None,
            "input_size": len(input_bytes) if input_bytes is not None else None,
            "status": "queued",
            "total_cases": len(CASES) if case == ALL_CASES else 1,
            "completed_cases": [],
            "logs": [],
            "results": None,
            "files": [],
            "error": None,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
        }
        with self._lock:
            self._runs[run_id] = state
        threading.Thread(
            target=self._execute,
            args=(run_id, run_dir, case, input_path),
            daemon=True,
        ).start()
        return copy.deepcopy(state)

    def get(self, run_id):
        with self._lock:
            state = self._runs.get(run_id)
            return copy.deepcopy(state) if state is not None else None

    def _change(self, run_id, **fields):
        with self._lock:
            self._runs[run_id].update(fields)

    def _finish(self, run_id, run_dir, status, results=None, error=None):
        with self._lock:
            self._runs[run_id].update(
                status=status,
                results=results,
                error=error,
                finished_at=time.time(),
                files=self._list_files(run_dir),
            )

    def _execute(self, run_id, run_dir, case, input_path):
        with self._execution:
            self._change(run_id, status="running", started_at=time.time())
            command = [
                sys.executable,
                "-B",
                str(SIMULATE),
                "--case",
                case,
                "--output-dir",
                str(run_dir),
            ]
            if input_path is not None:
                command.extend(["--input", str(input_path)])
            try:
                process = subprocess.Popen(
                    command,
                    cwd=str(ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
            except OSError as error:
                self._finish(run_id, run_dir, status="failed", error=str(error))
                return

            assert process.stdout is not None
            for line in process.stdout:
                text = line.rstrip("\r\n")
                completed = self._completed_case(text)
                with self._lock:
                    state = self._runs[run_id]
                    state["logs"].append(text)
                    if completed and completed not in state["completed_cases"]:
                        state["completed_cases"].append(completed)

            returncode = process.wait()
            if returncode != 0:
                state = self.get(run_id)
                message = next(
                    (
                        line
                        for line in reversed(state["logs"])
                        if "RDQ simulation failed" in line
                    ),
                    f"src/simulate.py exited with code {returncode}",
                )
                self._finish(run_id, run_dir, status="failed", error=message)
                return

            try:
                results = json.loads(
                    (run_dir / "summary.json").read_text(encoding="utf-8")
                )
            except (OSError, ValueError) as error:
                self._finish(
                    run_id,
                    run_dir,
                    status="failed",
                    error=f"could not read summary.json: {error}",
                )
                return

            self._finish(
                run_id,
                run_dir,
                status="succeeded",
                results=results,
            )

    @staticmethod
    def _completed_case(line):
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] in CASES and " exact match |" in line:
            return parts[0]
        return None

    @staticmethod
    def _list_files(run_dir):
        if not run_dir.is_dir():
            return []
        files = []
        for path in sorted(run_dir.iterdir()):
            if (
                path.is_file()
                and not path.is_symlink()
                and SAFE_FILE_PATTERN.match(path.name)
            ):
                files.append({"name": path.name, "size": path.stat().st_size})
        return files


class RDQHandler(BaseHTTPRequestHandler):
    server_version = "RDQWeb/1.0"

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/config":
            self._send_json(HTTPStatus.OK, configuration())
            return
        if path.startswith("/api/runs/"):
            self._serve_run_route(path)
            return
        if path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        self._serve_static(path)

    def do_POST(self):
        if urlparse(self.path).path != "/api/runs":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return

        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "missing body"})
            return
        try:
            length = int(length_header)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid content length"})
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "request body is too large"},
            )
            return

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON body"})
            return
        if not isinstance(payload, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "expected a JSON object"})
            return

        case = payload.get("case", ALL_CASES)
        if case not in (ALL_CASES, *CASES):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"unknown case: {case}"},
            )
            return

        input_bytes = None
        input_name = None
        input_data = payload.get("input")
        if input_data is not None:
            if not isinstance(input_data, dict):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "input must be an object or null"},
                )
                return
            encoded = input_data.get("content_base64")
            if not isinstance(encoded, str):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "input.content_base64 must be a string"},
                )
                return
            try:
                input_bytes = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "input.content_base64 is not valid base64"},
                )
                return
            if len(input_bytes) > MAX_INPUT_BYTES:
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": f"input exceeds {MAX_INPUT_BYTES} bytes"},
                )
                return
            input_name = clean_input_name(input_data.get("name"))

        try:
            state = self.server.manager.create(case, input_bytes, input_name)
        except BlockingIOError as exc:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        self._send_json(
            HTTPStatus.ACCEPTED,
            state,
            {"Location": f"/api/runs/{state['id']}"},
        )

    def _serve_run_route(self, path):
        segments = path.strip("/").split("/")
        if len(segments) == 3 and segments[:2] == ["api", "runs"]:
            run_id = segments[2]
            if not RUN_ID_PATTERN.match(run_id):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "run not found"})
                return
            state = self.server.manager.get(run_id)
            if state is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "run not found"})
                return
            self._send_json(HTTPStatus.OK, state)
            return

        if (
            len(segments) == 5
            and segments[:2] == ["api", "runs"]
            and segments[3] == "files"
        ):
            run_id = segments[2]
            name = unquote(segments[4])
            if not RUN_ID_PATTERN.match(run_id) or not SAFE_FILE_PATTERN.match(name):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "file not found"})
                return
            run_dir = (self.server.manager.runs_dir / run_id).resolve()
            target = (run_dir / name).resolve()
            if (
                target.parent != run_dir
                or not target.is_file()
                or target.is_symlink()
            ):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "file not found"})
                return
            content_type = CONTENT_TYPES.get(
                target.suffix.lower(), "application/octet-stream"
            )
            self._send_bytes(
                HTTPStatus.OK,
                target.read_bytes(),
                content_type,
                {"Content-Disposition": f'attachment; filename="{name}"'},
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _serve_static(self, path):
        relative = "index.html" if path == "/" else unquote(path).lstrip("/")
        web_root = WEB_DIR.resolve()
        target = (WEB_DIR / relative).resolve()
        if (
            target != web_root
            and web_root not in target.parents
        ) or not target.is_file() or target.is_symlink():
            self._send_bytes(
                HTTPStatus.NOT_FOUND,
                b"not found",
                "text/plain; charset=utf-8",
            )
            return
        content_type = CONTENT_TYPES.get(
            target.suffix.lower(), "application/octet-stream"
        )
        self._send_bytes(
            HTTPStatus.OK,
            target.read_bytes(),
            content_type,
            {"Cache-Control": "no-store"},
        )

    def _send_json(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        extra = {"Cache-Control": "no-store"}
        if headers:
            extra.update(headers)
        self._send_bytes(
            status,
            body,
            "application/json; charset=utf-8",
            extra,
        )

    def _send_bytes(self, status, body, content_type, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format, *args):
        return


class RDQServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, manager):
        self.manager = manager
        super().__init__(address, RDQHandler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=_SERVER["host"])
    parser.add_argument("--port", type=int, default=_SERVER["port"])
    args = parser.parse_args()

    manager = RunManager()
    server = RDQServer((args.host, args.port), manager)
    print(f"RDQ web interface: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
