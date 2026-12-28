"""Run the ticket service on this computer. For tests: it has no check of the caller, which IAM does on AWS."""
import base64
import json
import os
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt

import ticket_service as service

CONFIG = os.environ.get("CONFIG", "/config")
settings = service.Settings(**json.loads(os.environ["SETTINGS"]))


def load(name):
    with open(os.path.join(CONFIG, name)) as f:
        return json.load(f)


def answer(headers, body):
    """Return the HTTP status and reply. Keys and agent list are read each time, so a change counts at once."""
    reference, session = uuid.uuid4().hex[:12], None
    try:
        try:
            request = json.loads(body)
        except ValueError:
            raise service.Refused("the request is not JSON") from None
        session = request.get("session") if isinstance(request, dict) else None
        scheme, _, token = (headers.get("Authorization") or "").partition(" ")
        if scheme != "Bearer":
            raise service.Refused("no token")
        try:
            keys = {k["kid"]: jwt.PyJWK(k).key for k in load("keys.json")["keys"]}
            rows = load("agents.json")
        except (OSError, ValueError, KeyError, jwt.PyJWTError) as e:
            raise service.Unavailable(f"keys or agent list: {type(e).__name__}") from None
        row, data, ends, token_id = service.issue(token, request, settings, keys, rows, service.ticket_from_key)
        service.log("issued", agent=row["account"], oid=row["oid"], session=session, token=token_id, ends=ends)
        return 200, {"agent": row["account"], "ends": ends, "ticket": base64.b64encode(data).decode()}
    except service.Refused as e:
        service.log("refused", reason=str(e), session=str(session)[:256], reference=reference)
        return 403, {"error": "refused", "reference": reference}
    except service.Unavailable as e:
        service.log("unavailable", reason=str(e), session=str(session)[:256], reference=reference)
        return 503, {"error": "unavailable", "reference": reference}
    except Exception as e:  # a fault must never end in a ticket, or tell the caller more
        service.log("failed", reason=type(e).__name__, reference=reference)
        return 500, {"error": "failed", "reference": reference}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = self.headers.get("Content-Length", "")
        if self.path != "/ticket" or not size.isdecimal() or int(size) > 4096:
            return self.send_error(400)
        status, reply = answer(self.headers, self.rfile.read(int(size)))
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
