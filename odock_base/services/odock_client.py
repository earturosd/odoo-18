# Part of Odock. Proprietary: see the LICENSE file for full copyright and licensing details.
"""The only place that talks to an Odock control plane (adapted from Sudoo.sh panel_client).

Every request carries a scoped Odock API token (`Authorization: Bearer <api-token>`, org-bound,
revocable — see the control plane's `api_tokens`). Answers are bare JSON (objects/lists);
errors are FastAPI problem details ({"detail": ...}), turned into OdockError with the server's
own message. Odock has no signed-request or busy-retry contract, so unlike the Sudoo panel
client there is no HMAC, nonce or Retry-After replay here.
"""

import json
import re
from urllib.parse import quote, urlencode, urlsplit

import requests

API_PREFIX = "/api/v1"
TIMEOUT_SECONDS = 20
MAX_ANSWER_BYTES = 2 * 1024 * 1024
# Odock environment names: lowercase slug, at most 80 chars (EnvironmentCreate).
INSTANCE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def environment_path(env_id):
    """`/environments/<uuid>`, refusing anything that is not an environment UUID."""
    if not UUID_RE.match(env_id or ""):
        raise OdockError("This is not a valid Odock environment id.", kind="bad_name")
    return f"/environments/{quote(env_id)}"


class OdockError(Exception):
    """Odock refused a request or could not be reached. `kind` names the problem and `values` fill its
    message; OdockServer._panel_message turns them into the user's language."""

    def __init__(self, message, status=None, kind=None, **values):
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.values = values


class OdockClient:
    """A token-authenticated connection to one Odock control plane: OdockClient(url, token).get(path)."""

    def __init__(self, url, token):
        self.url = (url or "").rstrip("/")
        self.token = token or ""

    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def post(self, path, body=None, idempotency_key=None):
        return self.request("POST", path, body=body or {}, idempotency_key=idempotency_key)

    def patch(self, path, body):
        return self.request("PATCH", path, body=body)

    def delete(self, path, body=None):
        return self.request("DELETE", path, body=body)

    def request(self, method, path, params=None, body=None, idempotency_key=None, with_meta=False):
        """Send one request to API_PREFIX + path; returns the decoded JSON answer (None for 204),
        or (data, {}) with `with_meta` (the Odock API has no meta envelope).
        Raises OdockError on any failure. `idempotency_key` is sent as a header when given; the
        Odock API does not deduplicate on it (yet), so callers must not rely on a replay.
        """
        if not (self.url and self.token):
            raise OdockError("The Odock address and API token are both needed.", kind="incomplete")
        data = self._send(method, path, params, body, idempotency_key)
        return (data, {}) if with_meta else data

    def _send(self, method, path, params, body, idempotency_key):
        full_path = API_PREFIX + path + (("?" + urlencode(params)) if params else "")
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        host = urlsplit(self.url).netloc
        try:
            answer = requests.request(
                method,
                self.url + full_path,
                data=raw or None,
                headers=headers,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
                stream=True,
            )
            content = answer.raw.read(MAX_ANSWER_BYTES + 1, decode_content=True) if answer.raw else b""
        except requests.RequestException as error:
            raise OdockError(
                f"The Odock server at {host} could not be reached ({error.__class__.__name__}).",
                kind="unreachable",
                host=host,
                reason=error.__class__.__name__,
            ) from error
        if len(content) > MAX_ANSWER_BYTES:
            raise OdockError(
                f"The Odock server at {host} sent an answer that is too large.", kind="too_large", host=host
            )
        if 300 <= answer.status_code < 400:
            raise OdockError(
                f"The Odock server at {host} answered with a redirect. Check the server address.",
                kind="redirect",
                host=host,
            )
        if answer.status_code == 204:
            return None
        payload = self._json(content)
        if answer.status_code >= 400:
            detail = payload.get("detail") or payload.get("message") or answer.reason
            if isinstance(detail, list):  # FastAPI validation errors
                detail = "; ".join(str(item.get("msg") or item) for item in detail)
            raise OdockError(
                f"Odock refused this: {detail}", answer.status_code, kind="refused", detail=str(detail)
            )
        return payload

    @staticmethod
    def _json(content):
        """The answer as parsed JSON (dict or list); {} when empty or not JSON."""
        try:
            payload = json.loads(content or b"{}")
        except ValueError:
            return {}
        return payload if isinstance(payload, (dict, list)) else {}
