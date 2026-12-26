from __future__ import annotations

from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
import urllib.request

from naiba import net
from naiba.core.web_content import MAX_OUTPUT_CHARS
from naiba.tools.providers.core import ToolContext, _tool_http_request


class HttpRequestWebContentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/page")
                    self.end_headers()
                    return
                body = b"<!doctype html><html><head><style>SECRET_STYLE</style><script>SECRET_SCRIPT</script></head><body><main><p>HTTP_TOOL_BODY_551</p><a href='/story'>Story</a></main></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_POST(self):
                body = b"<html><body>write-response</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def invoke(self, path="/page", method="GET", max_bytes=100000):
        ctx = ToolContext(workspace=Path("."), python_executable="python", command_timeout=1, mcp_registry=None)
        return _tool_http_request(ctx, {"url": self.url + path, "method": method, "max_bytes": max_bytes})

    def test_get_extracts_html_and_uses_redirect_target(self):
        output = self.invoke("/redirect")
        self.assertIn("HTTP 200", output)
        self.assertIn("HTTP_TOOL_BODY_551", output)
        self.assertIn(self.url + "/page", output)
        self.assertNotIn("SECRET_SCRIPT", output)
        self.assertNotIn("SECRET_STYLE", output)
        self.assertIn(self.url + "/story", output)
        self.assertLessEqual(len(output), MAX_OUTPUT_CHARS)

    def test_post_keeps_existing_raw_body_behavior(self):
        self.assertIn("<html><body>write-response</body></html>", self.invoke("/page", "POST"))

    def test_json_keeps_existing_raw_behavior(self):
        class Response:
            status = 200
            headers = {"Content-Type": "application/json"}
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self, size): return b'{"ok":true,"html":"<div>"}'[:size]
        old = net.open
        net.open = lambda *_a, **_kw: Response()
        try:
            ctx = ToolContext(workspace=Path("."), python_executable="python", command_timeout=1, mcp_registry=None)
            self.assertIn('{"ok":true,"html":"<div>"}', _tool_http_request(ctx, {"url": "https://example.test", "method": "GET"}))
        finally:
            net.open = old


if __name__ == "__main__":
    unittest.main()
