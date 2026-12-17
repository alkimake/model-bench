"""HTTP client. Only the host process knows the server credential."""

import http.client
import json
import os
from urllib.parse import urlsplit


class Endpoint:
    def __init__(self, url):
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "Expected an HTTP(S) API base URL without credentials, query or fragment"
            )
        self.connect = (
            http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        )
        self.host = parts.hostname
        self.port = parts.port
        prefix = parts.path.rstrip("/")
        self.chat = prefix + "/chat/completions"
        self.native = prefix.removesuffix("/v1")
        self.headers = {"Content-Type": "application/json"}
        if token := os.getenv("MODELBENCH_API_KEY"):
            self.headers["Authorization"] = "Bearer " + token

    def post(self, body, timeout=360, route=None):
        path = self.native + route if route else self.chat
        conn = self.connect(self.host, self.port, timeout=timeout)
        try:
            conn.request("POST", path, json.dumps(body), self.headers)
            response = conn.getresponse()
            if response.status != 200:
                response.close()
                raise RuntimeError(
                    f"HTTP {response.status} at {path}. Check URL, model, context and credentials."
                )
            return response
        finally:
            conn.close()

    def complete(self, body, timeout=360, route=None):
        with self.post(body, timeout, route) as response:
            data = json.load(response)
        if (
            not isinstance(data, dict)
            or data.get("error")
            or (not route and not data.get("choices"))
        ):
            raise RuntimeError("Invalid completion response")
        if data.get("model") and data["model"] != body["model"]:
            raise RuntimeError(
                "Response model does not match requested id. Use the server's canonical id."
            )
        return data
