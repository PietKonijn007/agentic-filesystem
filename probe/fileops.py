"""One file operation on a workspace directory. Runs as the agent's UNIX user."""
import fcntl
import json
import os
import shutil
import sys


def probe(ws):
    path = os.path.join(ws, "probe.txt")
    with open(path + ".tmp", "w") as f:
        fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write("written over NFS\n")
        f.flush()
        os.fsync(f.fileno())
    os.rename(path + ".tmp", path)
    with open(path) as f:
        content = f.read().strip()
    st = os.stat(path)
    return {"content": content, "uid": st.st_uid, "gid": st.st_gid, "locked": True}


def append(ws, text):
    with open(os.path.join(ws, "notes.txt"), "a") as f:
        f.write(text + "\n")
    return read(ws)


def read(ws):
    files = {}
    for name in sorted(os.listdir(ws)):
        path = os.path.join(ws, name)
        if os.path.isfile(path):
            with open(path, errors="replace") as f:
                files[name] = f.read(4096)
    return {"files": files}


def wipe(ws):
    """The rogue agent: delete everything in the workspace."""
    names = os.listdir(ws)
    for name in names:
        path = os.path.join(ws, name)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    return {"deleted": len(names)}


ACTIONS = {"probe": probe, "append": append, "read": read, "wipe": wipe}

if __name__ == "__main__":
    action, workspace, *args = sys.argv[1:]
    try:
        os.makedirs(workspace, exist_ok=True)
        print(json.dumps(ACTIONS[action](workspace, *args)))
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        sys.exit(1)
