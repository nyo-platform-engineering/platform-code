"""Exercise the real adapter against an HTTP upstream, including trust boundaries."""
import http.client
import importlib.util
import json
from pathlib import Path
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = Path(__file__).resolve().parents[1] / 'charts/tester-mock-admin/files/interceptor.py'
spec = importlib.util.spec_from_file_location('interceptor', SCRIPT)
interceptor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(interceptor)


class InterceptorTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.upstream_status = 200
        case = self

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                case.requests.append((self.path, dict(self.headers), json.loads(body)))
                self.send_response(case.upstream_status)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        self.upstream = self.serve(Upstream)
        self.adapter = self.make_adapter(['127.0.0.1'])

    def serve(self, handler):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def make_adapter(self, allowed):
        return self.serve(interceptor.handler('test-secret', allowed, '127.0.0.1', self.upstream.server_port))

    def request(self, path, body=None, *, headers=None, server=None, method='POST'):
        connection = http.client.HTTPConnection('127.0.0.1', (server or self.adapter).server_port, timeout=2)
        self.addCleanup(connection.close)
        payload = json.dumps(body) if body is not None else ''
        connection.request(method, path, payload, headers or {})
        response = connection.getresponse()
        response.read()
        return response.status

    def test_schema_translation_and_injected_credentials(self):
        for version, expected in [(2, {'enabled': True}), (3, {'mode': 'rename_field'}), (1, {'enabled': False})]:
            self.assertEqual(self.request('/admin/schema-version', {'version': version}), 200)
            path, headers, body = self.requests[-1]
            self.assertEqual(path, '/admin/schema-version')
            self.assertEqual(body, expected)
            self.assertEqual(headers['Authorization'], 'Bearer test-secret')

    def test_existing_admin_payloads_and_outage(self):
        for path, body in [('/admin/schema-version', {'enabled': False}),
                           ('/admin/schema-version', {'mode': 'rename_field'}),
                           ('/admin/outage', {'enabled': True}),
                           ('/admin/outage', {'enabled': False})]:
            self.assertEqual(self.request(path, body), 200)
            self.assertEqual(self.requests[-1][2], body)

    def test_untrusted_peer_cannot_spoof_forwarded_headers(self):
        denied = self.make_adapter(['192.168.56.10'])
        status = self.request('/admin/schema-version', {'version': 2}, server=denied,
                              headers={'X-Forwarded-For': '192.168.56.10', 'X-Real-IP': '192.168.56.10'})
        self.assertEqual(status, 403)
        self.assertEqual(self.requests, [])

    def test_only_explicit_admin_routes_are_forwarded(self):
        for path in ['/volcanic-reports', '/admin/other', '/admin/schema-version?other=1', 'http://other/admin/schema-version']:
            self.assertEqual(self.request(path, {'version': 2}), 404)
        self.assertEqual(self.request('/volcanic-reports', method='GET'), 404)
        self.assertEqual(self.request('/health', method='GET'), 200)
        self.assertEqual(self.requests, [])

    def test_invalid_schema_payloads_are_rejected_before_upstream(self):
        for body in [{}, [], {'version': 0}, {'version': 4}, {'version': True}, {'version': '2'},
                     {'version': 2, 'enabled': True}, {'enabled': 'true'}]:
            self.assertEqual(self.request('/admin/schema-version', body), 400)
        self.assertEqual(self.requests, [])

    def test_oversized_and_chunked_payloads_are_rejected(self):
        self.assertEqual(self.request('/admin/schema-version', {'mode': 'x' * 17000}), 413)
        self.assertEqual(self.request('/admin/schema-version', {'version': 2},
                                      headers={'Transfer-Encoding': 'chunked'}), 400)
        self.assertEqual(self.requests, [])

    def test_caller_authorization_is_never_forwarded(self):
        self.assertEqual(self.request('/admin/schema-version', {'version': 2},
                                      headers={'Authorization': 'Bearer caller-token'}), 200)
        self.assertEqual(self.requests[-1][1]['Authorization'], 'Bearer test-secret')

    def test_upstream_errors_are_preserved(self):
        self.upstream_status = 401
        self.assertEqual(self.request('/admin/schema-version', {'version': 2}), 401)

    def test_empty_trust_configuration_fails_closed(self):
        for token, allowed in [('', ['127.0.0.1']), ('test-secret', []), ('test-secret', ['0.0.0.0'])]:
            with self.assertRaises(ValueError):
                interceptor.handler(token, allowed, '127.0.0.1', 8082)


if __name__ == '__main__':
    unittest.main()
