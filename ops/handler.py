"""ONTAP operations the agent must not be able to perform itself.

Events: {"action": "configure"|"snapshot"|"restore"|"snapshots", "volume": "...", "snapshot": "..."}
        {"action": "prepare-data"|"lock-data", "clients": {"finance": "<cidr>", "marketing": "<cidr>"}}
        {"action": "agent-homes", "clients": {...}}
"""
import base64
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

POLICY = "agents"
AGENT_ID = 1000
DATA_VOLUME = "dept_docs"
DEPARTMENTS = {"finance": 2001, "marketing": 2002}
_auth = None


def auth():
    global _auth
    if _auth is None:
        import boto3
        value = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["SECRET_ARN"])
        s = json.loads(value["SecretString"])
        _auth = base64.b64encode(f"{s['username']}:{s['password']}".encode()).decode()
    return _auth


def call(method, path, body=None, **query):
    url = f"https://{os.environ['ONTAP_HOST']}/api{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(
        url, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Basic {auth()}", "Content-Type": "application/json"})
    ca = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsx-ca.pem")
    try:
        with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context(cafile=ca)) as r:
            out = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ONTAP {method} {path}: {e.code} {e.read().decode()[:500]}") from None
    if "job" in out:
        wait(out["job"]["uuid"])
    return out


def wait(job):
    for _ in range(120):
        state = call("GET", f"/cluster/jobs/{job}", fields="state,message")
        if state["state"] == "success":
            return
        if state["state"] in ("failure", "error"):
            raise RuntimeError(f"ONTAP job failed: {state.get('message')}")
        time.sleep(1)
    raise TimeoutError(f"ONTAP job {job} did not finish")


def volume_path(name):
    found = call("GET", "/storage/volumes", **{"name": name, "svm.name": os.environ["SVM"]})["records"]
    if len(found) != 1:
        raise ValueError(f"volume {name!r} not found")
    return f"/storage/volumes/{found[0]['uuid']}"


def platform_rule():
    """The platform subnet: NFS user IDs are accepted, root is squashed."""
    return {"clients": [{"match": os.environ["CLIENT_CIDR"]}], "protocols": ["nfs4"],
            "ro_rule": ["sys"], "rw_rule": ["sys"], "superuser": ["none"], "anonymous_user": "65534"}


def identity_rule(cidr, uid, write=False):
    """A department subnet: every request is treated as one user, whatever ID the client sends."""
    return {"clients": [{"match": cidr}], "protocols": ["nfs4"],
            "ro_rule": ["none"], "rw_rule": ["none" if write else "never"], "superuser": ["none"], "anonymous_user": str(uid)}


def ensure(path, name, body):
    svm = os.environ["SVM"]
    if not call("GET", path, **{"name": name, "svm.name": svm})["records"]:
        call("POST", path, {"name": name, "svm": {"name": svm}, **body})


def ensure_policy(name, rules):
    path = "/protocols/nfs/export-policies"
    ensure(path, name, {})
    policy = call("GET", path, **{"name": name, "svm.name": os.environ["SVM"]})["records"][0]
    call("PATCH", f"{path}/{policy['id']}", {"rules": rules})


def data_volume(clients, mode):
    for name, uid in DEPARTMENTS.items():
        ensure("/name-services/unix-groups", name, {"id": uid})
        ensure("/name-services/unix-users", name, {"id": uid, "primary_gid": uid})
    ensure_policy("dept-data", [platform_rule()] + [
        identity_rule(clients[name], uid) for name, uid in DEPARTMENTS.items()])
    path = volume_path(DATA_VOLUME)
    call("PATCH", path, {"nas": {"export_policy": {"name": "dept-data"},
                                 "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": mode}})
    return call("GET", path, fields="nas")


def agent_homes(clients):
    """Each home is a clone of the golden volume that only its own agent can mount.

    Files from the golden volume belong to AGENT_ID, so the agent can read but not change them.
    The sticky top folder lets the agent add its own folders but not remove or rename skills.
    """
    out = {}
    for name, uid in DEPARTMENTS.items():
        volume = policy = f"{name}_home"
        ensure_policy(policy, [identity_rule(clients[name], uid, write=True)])
        path = volume_path(volume)
        call("PATCH", path, {"nas": {"export_policy": {"name": policy},
                                     "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": 1777}})
        enable_ransomware_protection(path)
        info = call("GET", path, fields="nas.export_policy.name,anti_ransomware.state,clone.is_flexclone")
        out[volume] = {"export_policy": info["nas"]["export_policy"]["name"],
                       "is_flexclone": info["clone"]["is_flexclone"],
                       "anti_ransomware": info["anti_ransomware"]["state"]}
    return out


def enable_ransomware_protection(path):
    if call("GET", path, fields="anti_ransomware.state")["anti_ransomware"]["state"] != "enabled":
        call("PATCH", path, {"anti_ransomware": {"state": "enabled"}})


def configure(volume):
    """Squash root, give the volume to the agent user and enable ransomware protection."""
    ensure_policy(POLICY, [platform_rule()])
    path = volume_path(volume)
    call("PATCH", path, {"nas": {
        "export_policy": {"name": POLICY}, "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": 755}})
    enable_ransomware_protection(path)
    return call("GET", path, fields="nas,anti_ransomware.state,clone.is_flexclone,space.used")


def snapshot(volume, name):
    call("POST", f"{volume_path(volume)}/snapshots", {"name": name})
    return {"snapshot": name}


def restore(volume, name):
    start = time.monotonic()
    call("PATCH", volume_path(volume), {}, **{"restore_to.snapshot.name": name})
    return {"restored": name, "seconds": round(time.monotonic() - start, 2)}


def handler(event, _context):
    action, volume = event["action"], event.get("volume", "agent_ws")
    if action == "configure":
        return configure(volume)
    if action == "prepare-data":  # sticky and writable, so each owner can create its own folder
        return data_volume(event["clients"], 1777)
    if action == "lock-data":
        return data_volume(event["clients"], 755)
    if action == "agent-homes":
        return agent_homes(event["clients"])
    if action == "snapshots":
        records = call("GET", f"{volume_path(volume)}/snapshots", fields="create_time")["records"]
        return [{"name": r["name"], "created": r["create_time"]} for r in records]
    if action in ("snapshot", "restore"):
        return {"snapshot": snapshot, "restore": restore}[action](volume, event["snapshot"])
    raise ValueError(f"unknown action {action!r}")
