"""ONTAP operations the agent must not be able to perform itself.

One file, five Lambda functions. ACTIONS says what each may do, so that IAM can grant them separately:
  access    secure-root, configure, prepare-data, lock-data, agent-homes, benchmark-open, benchmark-lock
  snapshot  snapshot, snapshots
  restore   restore
  monitor   check-ransomware (on a schedule)
  bootstrap svm-certificate, purge-deleted: during setup and removal only, and the only one that signs in as fsxadmin

Events: {"action": "...", "volume": "...", "snapshot": "..."}. The caller names an action and at most a volume from
the list for that action. Network ranges come from the configuration, never from the caller.
The others sign in as vsadmin, which administers this storage virtual machine only, not the file system. Its endpoint
uses a certificate that it signed itself, so they accept exactly the one that bootstrap read over the
connection to the file system, which AWS certifies.
"""
import base64
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

POLICY = "agents"
AGENT_ID = 1000
DATA_VOLUME = "dept_docs"
DEPARTMENTS = {"finance": 2001, "marketing": 2002}
HOMES = {f"{name}_home" for name in DEPARTMENTS}
HOME_MBPS = 32  # so that one agent cannot take all the throughput of the file system
VOLUMES = {  # what each action may touch
    "configure": {"agent_ws", "golden"},
    "benchmark-open": {"contract_docs"}, "benchmark-lock": {"contract_docs"},
    "snapshot": {"agent_ws", "golden", DATA_VOLUME} | HOMES,
    "snapshots": {"agent_ws", "golden", DATA_VOLUME} | HOMES,
    "restore": {"agent_ws"} | HOMES,
}
_auth = None


def auth():
    global _auth
    if _auth is None:
        import boto3
        value = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["SECRET_ARN"])
        s = json.loads(value["SecretString"])
        _auth = base64.b64encode(f"{s['username']}:{s['password']}".encode()).decode()
    return _auth


def tls():
    pinned = os.environ.get("SVM_CERTIFICATE")
    if not pinned:  # the file system's own endpoint, with a certificate from AWS
        return ssl.create_default_context(cafile=os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsx-ca.pem"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False  # this one certificate is the only one accepted, whatever the host is called
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cadata=base64.b64decode(pinned).decode())
    return context


def call(method, path, body=None, **query):
    url = f"https://{os.environ['ONTAP_HOST']}/api{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(
        url, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Basic {auth()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=tls()) as r:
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


def department_rules(write=False):
    return [identity_rule(os.environ[f"{name.upper()}_CIDR"], uid, write) for name, uid in DEPARTMENTS.items()]


def secure_root():
    """Close the two doors that ONTAP leaves open by default.

    Clients pass through the root folder to reach a volume, so they may read it, but nobody may write there.
    The policy "default" loses its rules: a new volume then admits nobody until it gets its own policy.
    """
    path = "/storage/volumes"
    root = call("GET", path, **{"svm.name": os.environ["SVM"], "is_svm_root": "true"})["records"][0]
    ensure_policy("svm-root", [{
        "clients": [{"match": os.environ["VPC_CIDR"]}, {"match": os.environ["MCP_CIDR"]}], "protocols": ["nfs4"],
        "ro_rule": ["sys"], "rw_rule": ["never"], "superuser": ["none"], "anonymous_user": "65534"}])
    call("PATCH", f"{path}/{root['uuid']}", {"nas": {"export_policy": {"name": "svm-root"}}})
    ensure_policy("default", [])
    policies = call("GET", path, **{"svm.name": os.environ["SVM"], "fields": "nas.export_policy.name"})["records"]
    return {v["name"]: v["nas"]["export_policy"]["name"] for v in policies}


def data_volume(mode):
    for name, uid in DEPARTMENTS.items():
        ensure("/name-services/unix-groups", name, {"id": uid})
        ensure("/name-services/unix-users", name, {"id": uid, "primary_gid": uid})
    ensure_policy("dept-data", [platform_rule()] + department_rules())
    path = volume_path(DATA_VOLUME)
    call("PATCH", path, {"nas": {"export_policy": {"name": "dept-data"},
                                 "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": mode}})
    return call("GET", path, fields="nas")


def agent_homes():
    """Each home is a clone of the golden volume that only its own agent can mount.

    Files from the golden volume belong to AGENT_ID, so the agent can read but not change them.
    The sticky top folder lets the agent add its own folders but not remove or rename skills.
    """
    out = {}
    for name, uid in DEPARTMENTS.items():
        volume = policy = f"{name}_home"
        ensure_policy(policy, [identity_rule(os.environ[f"{name.upper()}_CIDR"], uid, write=True)])
        path = volume_path(volume)
        call("PATCH", path, {"nas": {"export_policy": {"name": policy},
                                     "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": 1777},
                             "qos": {"policy": {"max_throughput_mbps": HOME_MBPS}}})
        enable_ransomware_protection(path)
        info = call("GET", path, fields="nas.export_policy.name,anti_ransomware.state,clone.is_flexclone,qos.policy")
        out[volume] = {"export_policy": info["nas"]["export_policy"]["name"],
                       "is_flexclone": info["clone"]["is_flexclone"],
                       "anti_ransomware": info["anti_ransomware"]["state"],
                       "max_throughput_mbps": info.get("qos", {}).get("policy", {}).get("max_throughput_mbps")}
    return out


def benchmark_volume(volume, write):
    ensure_policy(volume, [identity_rule(os.environ["BENCHMARK_CIDR"], AGENT_ID, write),
                           identity_rule(os.environ["MCP_CIDR"], AGENT_ID)])
    path = volume_path(volume)
    call("PATCH", path, {"nas": {"export_policy": {"name": volume}, "uid": AGENT_ID, "gid": AGENT_ID, "unix_permissions": 755}})
    return {"volume": volume, "writable": write}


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


def svm_certificate():
    name = os.environ["SVM"]
    records = call("GET", "/security/certificates", type="server", fields="public_certificate,expiry_time,common_name,scope,svm.name")["records"]
    own = [r for r in records if r["common_name"] == name and r.get("svm", {}).get("name", name) == name]
    if not own:
        raise RuntimeError(f"no certificate named {name}: " + json.dumps([{k: r.get(k) for k in ("common_name", "scope", "svm")} for r in records]))
    newest = max(own, key=lambda r: r["expiry_time"])
    return {"certificate": base64.b64encode(newest["public_certificate"].encode()).decode(), "expires": newest["expiry_time"]}


def purge_deleted():
    """Empty ONTAP's recovery queue, so that the golden volume can be deleted.

    ONTAP keeps a deleted volume for 12 hours. A deleted clone still counts as a clone in that time, and ONTAP refuses
    to delete its parent. This ends the chance to bring deleted volumes back, so it runs only when the lab is being
    removed: as long as a home or the documents volume exists, it refuses.
    """
    svm, path = os.environ["SVM"], "/private/cli/volume/recovery-queue"
    live = {v["name"] for v in call("GET", "/storage/volumes", **{"svm.name": svm})["records"]} & (HOMES | {DATA_VOLUME})
    if live:
        raise RuntimeError(f"refused, these volumes still exist: {', '.join(sorted(live))}")

    def queue():
        return [r["volume"] for r in call("GET", path, vserver=svm).get("records", [])]
    found = left = queue()
    for volume in found:
        try:
            call("POST", f"{path}/purge", {"vserver": svm, "volume": volume})
        except RuntimeError as e:  # ONTAP forgets a finished purge job at once; the queue shows whether it worked
            if "GET /cluster/jobs/" not in str(e) or ": 404 " not in str(e):
                raise
    for _ in range(12):
        left = queue()
        if not left:
            return {"purged": found}
        time.sleep(5)
    raise RuntimeError(f"still in the recovery queue: {', '.join(left)}")


def check_ransomware():
    """Log a line that starts with RANSOMWARE_ALERT for each suspicious volume. A CloudWatch alarm watches for it."""
    found = call("GET", "/storage/volumes", **{
        "svm.name": os.environ["SVM"], "fields": "anti_ransomware.state,anti_ransomware.attack_probability"})["records"]
    out = {}
    for v in found:
        arp = v.get("anti_ransomware", {})
        out[v["name"]] = {"state": arp.get("state"), "attack_probability": arp.get("attack_probability")}
        if arp.get("attack_probability") in ("low", "moderate", "high"):
            print(f"RANSOMWARE_ALERT volume={v['name']} probability={arp['attack_probability']}")
    return out


def handler(event, _context):
    action = event["action"]
    if action not in os.environ["ACTIONS"].split(","):
        raise ValueError(f"this function does not perform {action!r}")
    volume = event.get("volume")
    if action in VOLUMES and volume not in VOLUMES[action]:
        raise ValueError(f"{action} is not allowed on volume {volume!r}")
    name = event.get("snapshot")
    if action in ("snapshot", "restore") and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", str(name or "")):
        raise ValueError("invalid snapshot name")
    print(json.dumps({"action": action, "volume": volume, "snapshot": name}))

    if action == "svm-certificate":
        return svm_certificate()
    if action == "purge-deleted":
        return purge_deleted()
    if action == "secure-root":
        return secure_root()
    if action == "configure":
        return configure(volume)
    if action == "prepare-data":  # sticky and writable, so each owner can create its own folder
        return data_volume(1777)
    if action == "lock-data":
        return data_volume(755)
    if action == "agent-homes":
        return agent_homes()
    if action in ("benchmark-open", "benchmark-lock"):  # writable only while the contracts are created
        return benchmark_volume(volume, action == "benchmark-open")
    if action == "check-ransomware":
        return check_ransomware()
    if action == "snapshots":
        records = call("GET", f"{volume_path(volume)}/snapshots", fields="create_time")["records"]
        return [{"name": r["name"], "created": r["create_time"]} for r in records]
    return {"snapshot": snapshot, "restore": restore}[action](volume, name)
