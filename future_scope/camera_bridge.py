"""QR External Phone Camera Bridge for NHAI DPR-Guard.

Starts a lightweight background HTTP server on the laptop's Wi-Fi LAN IP so an
appraisal officer can scan a QR code from their phone, snap a photo of a GAD,
drawing, or printed DPR schedule, and push it directly into the active session.
"""

from __future__ import annotations

import io
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import qrcode
from PIL import Image


def get_local_lan_ip() -> str:
    """Returns the laptop's active LAN IPv4 address (for same-Wi-Fi phone access)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def generate_qr_png_bytes(url: str) -> bytes:
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_MOBILE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>NHAI DPR-Guard — External Camera</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#F4F7FB; color:#1E293B; margin:0; padding:18px; }
  .card { max-width:460px; margin:0 auto; background:#FFFFFF; border:1px solid #D6E0EB; border-top:4px solid #12325B; border-radius:8px; padding:18px; }
  h2 { margin:0 0 6px 0; font-size:1.25rem; color:#12325B; }
  p { font-size:0.9rem; color:#475569; margin-top:0; }
  .btn { display:block; width:100%; padding:13px; border:none; border-radius:6px; font-size:1rem; font-weight:600; cursor:pointer; margin-top:12px; }
  .btn-primary { background:#12325B; color:#FFFFFF; }
  .btn-pick { background:#FAF7F0; color:#12325B; border:1px solid #C8D4E3; text-align:center; box-sizing:border-box; }
  #preview { width:100%; margin-top:12px; border-radius:6px; display:none; border:1px solid #D6E0EB; }
  #status { margin-top:12px; font-size:0.9rem; font-weight:600; }
</style>
</head>
<body>
  <div class="card">
    <h2>NHAI DPR-Guard Camera</h2>
    <p>Capture a GAD drawing, Typical Cross Section, or Schedule page to send directly to your laptop.</p>
    <label class="btn btn-pick">
      Open Camera / Select Photo
      <input id="camInput" type="file" accept="image/*" capture="environment" style="display:none;" />
    </label>
    <img id="preview" alt="Captured preview" />
    <button id="sendBtn" class="btn btn-primary" disabled>Upload Photo to Laptop</button>
    <div id="status"></div>
  </div>
<script>
  const input = document.getElementById("camInput");
  const preview = document.getElementById("preview");
  const sendBtn = document.getElementById("sendBtn");
  const statusEl = document.getElementById("status");
  let chosenFile = null;

  input.addEventListener("change", (e) => {
    chosenFile = e.target.files[0];
    if (!chosenFile) return;
    preview.src = URL.createObjectURL(chosenFile);
    preview.style.display = "block";
    sendBtn.disabled = false;
    statusEl.textContent = "Ready: " + chosenFile.name;
    statusEl.style.color = "#12325B";
  });

  sendBtn.addEventListener("click", async () => {
    if (!chosenFile) return;
    sendBtn.disabled = true;
    statusEl.textContent = "Uploading to laptop...";
    const params = new URLSearchParams(window.location.search);
    const token = params.get("token") || "";
    const fd = new FormData();
    fd.append("file", chosenFile, chosenFile.name || "capture.jpg");
    try {
      const resp = await fetch("/upload?token=" + encodeURIComponent(token), { method: "POST", body: fd });
      const data = await resp.json();
      if (resp.ok) {
        statusEl.textContent = "Uploaded: " + data.saved_as + " — Click Refresh on laptop.";
        statusEl.style.color = "#1F6F50";
      } else {
        statusEl.textContent = "Rejected: " + (data.error || resp.status);
        statusEl.style.color = "#9B2C2C";
      }
    } catch (err) {
      statusEl.textContent = "Connection error: " + err;
      statusEl.style.color = "#9B2C2C";
    } finally {
      sendBtn.disabled = false;
    }
  });
</script>
</body>
</html>
"""


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that ignores abrupt mobile client disconnects (WinError 10054)."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def handle_error(self, request: object, client_address: object) -> None:
        # Mobile browsers frequently close speculative/keep-alive sockets abruptly
        return


def _extract_multipart_file(raw: bytes, ctype: str) -> tuple[bytes, str]:
    if "multipart/form-data" not in ctype or "boundary=" not in ctype:
        return raw, ".jpg"
    boundary_str = ctype.split("boundary=")[-1].split(";")[0].strip().strip('"')
    boundary = boundary_str.encode("utf-8")
    for part in raw.split(b"--" + boundary):
        if b'name="file"' not in part:
            continue
        sep = b"\r\n\r\n" if b"\r\n\r\n" in part else b"\n\n"
        if sep not in part:
            continue
        hdr, payload = part.split(sep, 1)
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        elif payload.endswith(b"\n"):
            payload = payload[:-1]
        ext = ".png" if b".png" in hdr.lower() or b"image/png" in hdr.lower() else ".jpg"
        return payload, ext
    return raw, ".jpg"


class CameraBridgeServer:
    """Thread-safe local HTTP receiver for external phone camera uploads via QR."""

    def __init__(self, capture_dir: Path, preferred_port: int = 8502) -> None:
        self.capture_dir = capture_dir
        self.capture_dir.mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_urlsafe(8)
        self.port = self._bind_port(preferred_port)
        self._server: Optional[_QuietThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def _bind_port(self, start_port: int) -> int:
        for port in range(start_port, start_port + 20):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return port
        return start_port

    def start(self) -> None:
        if self._server is not None:
            return
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                try:
                    super().setup()
                    self.connection.settimeout(15.0)
                except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, OSError):
                    self.close_connection = True

            def log_message(self, format: str, *args: object) -> None:
                return

            def handle(self) -> None:
                try:
                    super().handle()
                except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, OSError):
                    return

            def finish(self) -> None:
                try:
                    super().finish()
                except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, OSError):
                    return

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                if parsed.path == "/favicon.ico":
                    self.send_response(204)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                if qs.get("token", [""])[0] != bridge.token:
                    self._send_json(403, {"error": "Invalid session token"})
                    return
                if parsed.path in ("/", "/capture"):
                    body = _MOBILE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                if parsed.path != "/upload" or qs.get("token", [""])[0] != bridge.token:
                    self._send_json(403, {"error": "Invalid session token"})
                    return

                ctype = self.headers.get("Content-Type", "")
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 50 * 1024 * 1024:
                    self._send_json(400, {"error": "Invalid or oversized payload"})
                    return

                raw = self.rfile.read(length)
                img_bytes, ext = _extract_multipart_file(raw, ctype)

                # Verify payload is a real image before saving
                try:
                    with Image.open(io.BytesIO(img_bytes)) as im:
                        im.verify()
                except Exception:
                    self._send_json(400, {"error": "Uploaded file is not a valid image."})
                    return

                fname = f"phone_cam_{int(time.time())}_{secrets.token_hex(2)}{ext}"
                out_path = bridge.capture_dir / fname
                out_path.write_bytes(img_bytes)
                self._send_json(200, {"ok": True, "saved_as": fname})

        self._server = _QuietThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def get_url(self, host_ip: Optional[str] = None) -> str:
        ip = host_ip or get_local_lan_ip()
        return f"http://{ip}:{self.port}/capture?token={self.token}"

    def list_captures(self) -> list[Path]:
        return sorted(
            [p for p in self.capture_dir.iterdir() if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
