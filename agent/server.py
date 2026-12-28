"""AgentCore HTTP server: mounts ONTAP volumes as root, does file work as uid 1000.

An agent accepts one action, `ask`, from a signed-in user. The scripted checks of the lab bypass the model,
so they work only when the stack was deployed with LAB_CHECKS=on. Never use that setting with real data.
"""
import base64
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NFS_SERVER = os.environ.get("NFS_SERVER", "")
MOUNT_ROOT = os.environ.get("MOUNT_ROOT", "/mnt")
VOLUMES = {"agent_ws", "golden", "finance_home", "marketing_home"}
ACTIONS = {"probe", "append", "read", "wipe"}
DATA_ACTIONS = {"seed", "survey", "search"}  # work on the shared documents volume
DATA_VOLUME = "dept_docs"
HOME_ACTIONS = {"publish", "home"}  # skills, and an agent's own memory, context and state
AGENT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent.py")
AGENT_ID = 1000
LAB_CHECKS = os.environ.get("LAB_CHECKS") == "on"
ROLE = os.environ.get("AGENT_ROLE", "")  # empty on the platform runtime
if ROLE:
    ALLOWED = {"ask"} | ({"survey", "search", "home"} if LAB_CHECKS else set())
else:  # the platform runtime loads data; it cannot act as an agent
    ALLOWED = {"seed", "publish"} | (ACTIONS | {"survey", "search", "krbcheck"} if LAB_CHECKS else set())
MAX_BODY = 64 * 1024
MAX_TASK = 8000
asks = threading.BoundedSemaphore(4)  # model runs at the same time in one session
FILEOPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fileops.py")
KRBCHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "krbcheck.py")
mount_lock = threading.Lock()
client_id = None


def set_nfs_client_id():
    """Give this microVM its own NFS identity before the first mount.

    The Linux NFSv4 client identifies itself by hostname. If microVMs share one, ONTAP
    takes them for the same client and parallel mounts fail.
    """
    global client_id
    if client_id is None:
        name = f"agent-{uuid.uuid4().hex}"
        socket.sethostname(name)
        client_id = name


def ensure_mounted(volume):
    target = os.path.join(MOUNT_ROOT, volume)
    with mount_lock:
        if os.path.ismount(target):
            return target, 0.0
        set_nfs_client_id()
        os.makedirs(target, exist_ok=True)
        start = time.monotonic()
        result = subprocess.run(
            ["mount", "-t", "nfs", "-o", "nfsvers=4.1,proto=tcp,hard,nosuid,nodev",
             f"{NFS_SERVER}:/{volume}", target],
            capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise RuntimeError(f"mount failed: {result.stderr.strip()}")
        return target, round(time.monotonic() - start, 3)


def signed_in_user(headers):
    """Return the user ID from the caller's token.

    AgentCore has already checked the signature, the issuer, the client and the group (see AuthorizerConfiguration
    in infra/data.yaml), and is the only way to reach this server. The group is checked again as a second barrier.
    """
    scheme, _, token = (headers.get("Authorization") or "").partition(" ")
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        raise PermissionError("sign in first") from None
    user = str(claims.get("sub", ""))
    if scheme.lower() != "bearer" or ROLE not in claims.get("cognito:groups", []) or not re.fullmatch(r"[0-9a-f-]{36}", user):
        raise PermissionError("this user may not use this agent")
    return user


def run_fileop(args, as_root=False, uid=AGENT_ID):
    ids = {} if as_root else {"user": uid, "group": uid, "extra_groups": []}
    result = subprocess.run([sys.executable, FILEOPS, *args], capture_output=True,
                            text=True, timeout=60, env={}, **ids)
    if not result.stdout:
        raise RuntimeError(result.stderr.strip()[-500:])
    return json.loads(result.stdout)


def handle_data(action, payload):
    # A client can claim any user ID. ONTAP decides whether to believe it.
    uid = int(payload.get("claim_uid") or AGENT_ID)
    if uid not in (1000, 2001, 2002):
        raise ValueError("unknown claim_uid")
    target, _ = ensure_mounted(DATA_VOLUME)
    if action == "seed":
        return {"result": {str(u): run_fileop(["seed", target], uid=u) for u in (1000, 2001, 2002)}}
    args = [action, target] + ([str(payload.get("text", ""))] if action == "search" else [])
    return {"agent": os.environ.get("AGENT_ROLE", "platform"), "client": client_id,
            "result": run_fileop(args, uid=uid)}


def handle_home(action, payload, user):
    role = ROLE or "platform"
    volume = "golden" if action == "publish" else payload.get("home") or f"{role}_home"
    if volume not in VOLUMES:
        raise ValueError("this agent has no home volume")
    target, _ = ensure_mounted(volume)
    return {"agent": role, "volume": volume, "result": run_fileop([action, target] + ([user] if action == "home" else []))}


def handle_ask(payload, user):
    """Run the LangChain agent as uid 1000, on this user's part of its home and the shared data volume."""
    role = ROLE
    task, thread = str(payload.get("text", "")).strip(), payload.get("thread") or "main"
    if not task or len(task) > MAX_TASK or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", thread):
        raise ValueError("ask needs a text of at most 8,000 characters and a valid conversation name")
    home, _ = ensure_mounted(f"{role}_home")
    data, _ = ensure_mounted(DATA_VOLUME)
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "MODEL_ID", "GUARDRAIL_ID", "GUARDRAIL_VERSION") or k.startswith("AWS_")}
    result = subprocess.run(
        [sys.executable, AGENT], text=True, capture_output=True, timeout=600,
        input=json.dumps({"role": role, "home": home, "user": user, "data": data, "task": task, "thread": thread}),
        env={**keep, "HOME": "/tmp"}, user=AGENT_ID, group=AGENT_ID, extra_groups=[])
    if not result.stdout.strip():
        raise RuntimeError(result.stderr.strip()[-500:])
    return {"agent": role, "client": client_id, "result": json.loads(result.stdout.strip().splitlines()[-1])}


def handle(payload, headers):
    action = payload.get("action", "probe")
    if action not in ALLOWED:
        raise PermissionError("this action is not available here")
    user = signed_in_user(headers) if ROLE else None
    if action == "krbcheck":  # as root, like a mount; touches no storage
        result = subprocess.run([sys.executable, KRBCHECK], capture_output=True, text=True, timeout=120)
        if not result.stdout:
            raise RuntimeError(result.stderr.strip()[-500:])
        return {"result": json.loads(result.stdout)}
    if action in DATA_ACTIONS:
        return handle_data(action, payload)
    if action == "ask":
        if not asks.acquire(blocking=False):
            raise ValueError("too many questions at the same time in this session")
        try:
            return handle_ask(payload, user)
        finally:
            asks.release()
    if action in HOME_ACTIONS:
        return handle_home(action, payload, user)
    volume = payload.get("volume", "agent_ws")
    workspace = payload.get("workspace", "demo")
    if action not in ACTIONS or volume not in VOLUMES:
        raise ValueError("unknown action or volume")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", workspace):
        raise ValueError("invalid workspace name")

    target, mount_seconds = ensure_mounted(volume)
    path = os.path.join(target, workspace)
    args = [action, path] + ([str(payload.get("text", ""))] if action == "append" else [])
    out = {"volume": volume, "mount_seconds": mount_seconds, "result": run_fileop(args)}
    if action == "probe":
        # With root squash in place, root in the container must not be able to write.
        out["root_squashed"] = "PermissionError" in run_fileop(["probe", path], as_root=True).get("error", "")
    return out


class Handler(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/ping":
            self.reply({"status": "Healthy"})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/invocations":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= MAX_BODY:
                raise ValueError("the request is too large")
            self.reply(handle(json.loads(self.rfile.read(size) or b"{}"), self.headers))
        except (ValueError, PermissionError) as e:  # written for the caller
            self.reply({"error": f"{type(e).__name__}: {e}"})
        except Exception as e:  # details go to the log, which the caller cannot read
            reference = uuid.uuid4().hex[:12]
            print(f"error {reference}: {type(e).__name__}: {e}", flush=True)
            self.reply({"error": f"{type(e).__name__}: {e}" if LAB_CHECKS else f"internal error, reference {reference}"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
