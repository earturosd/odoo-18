# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""OdockClient against a fake transport: bearer auth, bare-JSON answers, FastAPI error details."""

import json
from unittest.mock import patch

import requests
from odoo.tests import TransactionCase, tagged

from ..services import odock_client
from ..services.odock_client import OdockClient, OdockError, environment_path


class FakeRaw:
    def __init__(self, content):
        self._content = content

    def read(self, size, decode_content=False):
        return self._content[:size]


class FakeResponse:
    def __init__(self, status_code=200, payload=None, reason="OK"):
        self.status_code = status_code
        self.reason = reason
        self.headers = {}
        self.raw = FakeRaw(json.dumps(payload).encode() if payload is not None else b"")


@tagged("post_install", "-at_install")
class TestOdockClient(TransactionCase):
    def capture(self, response):
        captured = {}

        def fake_request(method, url, data=None, headers=None, **kwargs):
            captured.update(method=method, url=url, data=data, headers=headers or {}, kwargs=kwargs)
            return response

        return captured, fake_request

    def test_bearer_token_and_api_prefix(self):
        """Requests go to <base>/api/v1<path> with only the bearer token (no Sudoo signing headers)."""
        captured, fake = self.capture(FakeResponse(200, {"id": "x"}))
        with patch.object(odock_client.requests, "request", side_effect=fake):
            answer = OdockClient("https://panel.example.com/", "tok123").get("/environments/abc")
        self.assertEqual(answer, {"id": "x"})
        self.assertEqual(captured["url"], "https://panel.example.com/api/v1/environments/abc")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer tok123")
        self.assertNotIn("X-Sudoo-Signature", captured["headers"])
        self.assertFalse(captured["kwargs"].get("allow_redirects", True))

    def test_list_answer_and_204(self):
        """A bare list comes back as-is; 204 answers None."""
        _, fake = self.capture(FakeResponse(200, [{"id": "1"}, {"id": "2"}]))
        with patch.object(odock_client.requests, "request", side_effect=fake):
            self.assertEqual(len(OdockClient("https://p.example.com", "t").get("/projects/x/environments")), 2)
        _, fake204 = self.capture(FakeResponse(204, None))
        with patch.object(odock_client.requests, "request", side_effect=fake204):
            self.assertIsNone(OdockClient("https://p.example.com", "t").delete("/environments/x"))

    def test_refusal_carries_the_detail(self):
        """A FastAPI {"detail": "..."} refusal surfaces the server's own message and status."""
        _, fake = self.capture(FakeResponse(409, {"detail": "El servidor no está disponible"}))
        with patch.object(odock_client.requests, "request", side_effect=fake):
            with self.assertRaises(OdockError) as raised:
                OdockClient("https://p.example.com", "t").post("/projects/x/environments", body={})
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(raised.exception.values["detail"], "El servidor no está disponible")

    def test_validation_detail_list_is_joined(self):
        """FastAPI validation errors (list detail) become one readable message."""
        payload = {"detail": [{"msg": "field required"}, {"msg": "bad value"}]}
        _, fake = self.capture(FakeResponse(422, payload))
        with patch.object(odock_client.requests, "request", side_effect=fake):
            with self.assertRaises(OdockError) as raised:
                OdockClient("https://p.example.com", "t").post("/projects/x/environments", body={})
        self.assertIn("field required", raised.exception.values["detail"])

    def test_incomplete_credentials(self):
        """Missing address or token refuses before any network."""
        with self.assertRaises(OdockError) as raised:
            OdockClient("", "t").get("/x")
        self.assertEqual(raised.exception.kind, "incomplete")
        with self.assertRaises(OdockError):
            OdockClient("https://p.example.com", "").get("/x")

    def test_unreachable_and_redirect(self):
        """Connection errors and redirects are OdockError with the host named, never raw requests errors."""
        with patch.object(odock_client.requests, "request", side_effect=requests.ConnectionError("down")):
            with self.assertRaises(OdockError) as raised:
                OdockClient("https://p.example.com", "t").get("/x")
        self.assertEqual(raised.exception.kind, "unreachable")
        _, fake = self.capture(FakeResponse(302, None, reason="Found"))
        with patch.object(odock_client.requests, "request", side_effect=fake):
            with self.assertRaises(OdockError) as raised:
                OdockClient("https://p.example.com", "t").get("/x")
        self.assertEqual(raised.exception.kind, "redirect")

    def test_environment_path_requires_uuid(self):
        """environment_path accepts only UUIDs (it becomes part of the address)."""
        good = "11111111-1111-4111-8111-111111111111"
        self.assertEqual(environment_path(good), f"/environments/{good}")
        for bad in ("", "sales-demo", "../admin", None):
            with self.subTest(bad=bad), self.assertRaises(OdockError):
                environment_path(bad)
