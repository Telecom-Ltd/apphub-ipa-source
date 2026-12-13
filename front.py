#!/usr/bin/env python3
"""Front server for the London VPS (replaces the old static-only server).

- https://example.com/  -> static Surge module files (unchanged)
- https://example.com/       -> reverse proxy to IPA site on :8080
- http://...                      -> ACME challenge webroot + HTTPS redirect
TLS certificates are selected by SNI.
"""
import http.client
import http.server
import mimetypes
import os
import ssl
import threading
from pathlib import Path
from urllib.parse import unquote, urlparse

STATIC_ROOT = Path("/opt/surge-modules/www")
ACME_ROOT = Path("/opt/acme-webroot")
IPA_HOST_PREFIX = "ipa."
IPA_UPSTREAM = ("127.0.0.1", 8080)

CERTS = {
    "example.com": ("/opt/surge-modules/fullchain.pem",
                              "/opt/surge-modules/key.pem"),
    "example.com": ("/opt/ipa-site/fullchain.pem",
                         "/opt/ipa-site/key.pem"),
}


def make_ctx(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


CONTEXTS = {host: make_ctx(*paths) for host, paths in CERTS.items()
            if os.path.exists(paths[0])}
DEFAULT_CTX = CONTEXTS.get("example.com") or next(iter(CONTEXTS.values()))


def sni_callback(sock, server_name, _ctx):
    ctx = CONTEXTS.get((server_name or "").lower())
    if ctx is not None:
        sock.context = ctx


class FrontHandler(http.server.BaseHTTPRequestHandler):
    server_version = "Front/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 180

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {self.headers.get('Host','')} {fmt % args}",
              flush=True)

    def _host(self):
        return (self.headers.get("Host") or "").split(":")[0].lower()

    def _handle(self):
        if self._host().startswith(IPA_HOST_PREFIX):
            self._proxy()
        else:
            self._static()

    do_GET = _handle
    do_HEAD = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle

    def _static(self):
        if self.command not in ("GET", "HEAD"):
            self.send_error(405)
            return
        path = unquote(urlparse(self.path).path)
        target = (STATIC_ROOT / path.lstrip("/")).resolve()
        if STATIC_ROOT.resolve() not in target.parents and target != STATIC_ROOT.resolve():
            self.send_error(403)
            return
        if target.is_dir():
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return
        data_len = target.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type",
                         mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(data_len))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(target, "rb") as f:
            while chunk := f.read(65536):
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break

    def _proxy(self):
        length = int(self.headers.get("Content-Length") or 0)
        conn = http.client.HTTPConnection(*IPA_UPSTREAM, timeout=60)
        try:
            conn.putrequest(self.command, self.path, skip_host=True,
                            skip_accept_encoding=True)
            for k, v in self.headers.items():
                if k.lower() in ("connection", "keep-alive", "proxy-connection",
                                 "transfer-encoding"):
                    continue
                conn.putheader(k, v)
            conn.putheader("X-Forwarded-Proto", "https")
            conn.putheader("X-Forwarded-For", self.address_string())
            conn.endheaders()
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                conn.send(chunk)
                remaining -= len(chunk)
            resp = conn.getresponse()
            self.send_response_only(resp.status, resp.reason)
            for k, v in resp.getheaders():
                if k.lower() in ("connection", "keep-alive", "transfer-encoding"):
                    continue
                self.send_header(k, v)
            self.end_headers()
            if self.command == "HEAD":
                return
            while chunk := resp.read(1024 * 1024):
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
        except (ConnectionRefusedError, TimeoutError, OSError) as e:
            try:
                body = f"upstream unavailable: {e}".encode()
                self.send_response(502)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                pass
        finally:
            conn.close()


class HttpHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} http {fmt % args}", flush=True)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path.startswith("/.well-known/acme-challenge/"):
            target = (ACME_ROOT / path.lstrip("/")).resolve()
            if ACME_ROOT.resolve() in target.parents and target.is_file():
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(404)
            return
        host = (self.headers.get("Host") or "").split(":")[0]
        self.send_response(301)
        self.send_header("Location", f"https://{host}{self.path}")
        self.send_header("Content-Length", "0")
        self.end_headers()


def main():
    ACME_ROOT.mkdir(parents=True, exist_ok=True)
    http_server = http.server.ThreadingHTTPServer(("0.0.0.0", 80), HttpHandler)
    http_server.daemon_threads = True
    threading.Thread(target=http_server.serve_forever, daemon=True).start()

    DEFAULT_CTX.sni_callback = sni_callback

    class TLSServer(http.server.ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 128

        def get_request(self):
            sock, addr = self.socket.accept()
            sock.settimeout(20)  # handshake must not stall the accept loop
            return sock, addr

        def process_request_thread(self, request, client_address):
            try:
                tls = DEFAULT_CTX.wrap_socket(request, server_side=True)
            except Exception:
                try:
                    request.close()
                except Exception:
                    pass
                return
            tls.settimeout(180)
            super().process_request_thread(tls, client_address)

    https_server = TLSServer(("0.0.0.0", 443), FrontHandler)
    print("front server on 80/443", flush=True)
    https_server.serve_forever()


if __name__ == "__main__":
    main()
