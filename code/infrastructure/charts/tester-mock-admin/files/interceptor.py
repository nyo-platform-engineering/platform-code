"""Bridge the official tester's credential-free admin API to PVMBG."""
import http.client
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def translate(path, body):
    if path not in ("/admin/schema-version", "/admin/outage"):
        raise ValueError("unsupported admin route")
    if not isinstance(body, dict):
        raise ValueError("JSON object required")
    if path == "/admin/schema-version" and "version" in body:
        if set(body) != {"version"} or type(body["version"]) is not int or body["version"] not in (1, 2, 3):
            raise ValueError("version must be 1, 2, or 3 without other fields")
        if body["version"] == 3:
            return {"mode": "rename_field"}
        return {"enabled": body["version"] == 2}
    if path == "/admin/outage":
        if set(body) != {"enabled"} or type(body["enabled"]) is not bool:
            raise ValueError("enabled boolean required")
    elif not ((set(body) == {"enabled"} and type(body["enabled"]) is bool)
              or (set(body) == {"mode"} and isinstance(body["mode"], str))):
        raise ValueError("provide enabled, mode, or version")
    return body


def handler(token, allowed_ips, upstream_host, upstream_port):
    allowed = {ipaddress.ip_address(ip) for ip in allowed_ips}
    if not token or not allowed or any(ip.is_unspecified or ip.is_multicast for ip in allowed):
        raise ValueError("token and explicit tester node IPs required")

    class Interceptor(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *_):
            # Never write bearer tokens or admin payloads to logs.
            pass

        def reply(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, b'{"ok":true}')
            else:
                self.reply(404, b'{"error":"admin routes only"}')

        def do_POST(self):
            peer = ipaddress.ip_address(self.client_address[0])
            peer = getattr(peer, "ipv4_mapped", None) or peer
            if peer not in allowed:
                self.reply(403, b'{"error":"tester node required"}')
                return
            if self.path not in ("/admin/schema-version", "/admin/outage"):
                self.reply(404, b'{"error":"admin routes only"}')
                return
            if self.headers.get("Transfer-Encoding"):
                self.reply(400, b'{"error":"Content-Length required"}')
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384:
                    self.reply(413, b'{"error":"body limit is 16 KiB"}')
                    return
                payload = json.dumps(translate(self.path, json.loads(self.rfile.read(size)))).encode()
            except (ValueError, UnicodeError):
                self.reply(400, b'{"error":"invalid admin payload"}')
                return
            upstream = http.client.HTTPConnection(upstream_host, upstream_port, timeout=5)
            try:
                upstream.request("POST", self.path, payload, {
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/json",
                })
                response = upstream.getresponse()
                body = response.read(65537)
                if len(body) > 65536:
                    self.reply(502, b'{"error":"upstream response too large"}')
                else:
                    self.reply(response.status, body, response.getheader("Content-Type", "application/json"))
            except (OSError, http.client.HTTPException):
                self.reply(502, b'{"error":"upstream unavailable"}')
            finally:
                upstream.close()

    return Interceptor


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8089), handler(
        os.environ["PVMBG_TOKEN"], os.environ["ALLOWED_NODE_IPS"].split(","),
        os.environ.get("UPSTREAM_HOST", "pvmbg"), int(os.environ.get("UPSTREAM_PORT", "8082")),
    ))
    server.serve_forever()
