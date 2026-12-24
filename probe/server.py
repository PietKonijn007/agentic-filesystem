"""AgentCore HTTP server: mounts ONTAP volumes as root, does file work as uid 1000."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NFS_SERVER = os.environ.get("NFS_SERVER", "")
MOUNT_ROOT = os.environ.get("MOUNT_ROOT", "/mnt")
VOLUMES = {"agent_ws", "golden", "agent_clone"}
ACTIONS = {"probe", "append", "read", "wipe"}
AGENT_ID = 1000
FILEOPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fileops.py")
mount_lock = threading.Lock()


def ensure_mounted(volume):
    target = os.path.join(MOUNT_ROOT, volume)
    with mount_lock:
        if os.path.ismount(target):
            return target, 0.0
        os.makedirs(target, exist_ok=True)
        start = time.monotonic()
        result = subprocess.run(
            ["mount", "-t", "nfs", "-o", "nfsvers=4.1,proto=tcp,hard,nosuid,nodev",
             f"{NFS_SERVER}:/{volume}", target],
            capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise RuntimeError(f"mount failed: {result.stderr.strip()}")
        return target, round(time.monotonic() - start, 3)


def run_fileop(args, as_root=False):
    ids = {} if as_root else {"user": AGENT_ID, "group": AGENT_ID, "extra_groups": []}
    result = subprocess.run([sys.executable, FILEOPS, *args], capture_output=True,
                            text=True, timeout=60, env={}, **ids)
    if not result.stdout:
        raise RuntimeError(result.stderr.strip()[-500:])
    return json.loads(result.stdout)


def handle(payload):
    action = payload.get("action", "probe")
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
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.reply(handle(json.loads(raw or b"{}")))
        except Exception as e:
            print(f"error: {type(e).__name__}: {e}")
            self.reply({"error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
