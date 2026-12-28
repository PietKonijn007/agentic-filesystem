"""Can this container's kernel use Kerberos for NFS? Needs no storage, no Kerberos server and no network.

A mount with sec=krb5 needs two things from the kernel: the krb5 security mechanism, and a pipe (rpc_pipefs) through
which it asks the program rpc.gssd for a ticket. Containers share the kernel of the platform, so neither can be
installed in the image. This check starts rpc.gssd, tries to mount from a dummy server in this container, and looks
for the kernel's request in the log of rpc.gssd. The mount itself always fails: there is no ticket and no real server.

    ready      the kernel asked rpc.gssd for a krb5 ticket: the client side works
    blocked    a required part is missing; `reason` says which
    unclear    everything seems present, but no request was seen; read `gssd_log`
"""
import gzip
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time

PIPEFS = "/var/lib/nfs/rpc_pipefs"
OPTIONS = ("CONFIG_NFS_V4_1", "CONFIG_SUNRPC_GSS", "CONFIG_RPCSEC_GSS_KRB5", "CONFIG_MODULES")
UPCALL = re.compile(r"mech=krb5")


def command(*args, timeout=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()[-400:]
    except FileNotFoundError:
        return 127, f"{args[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def kernel_options():
    """Read the kernel's build options, if it publishes them. y is built in, m is a module, n is absent."""
    try:
        with gzip.open("/proc/config.gz", "rt") as f:
            found = dict(line.strip().split("=", 1) for line in f if line.startswith("CONFIG_"))
    except OSError:
        return None
    return {name: found.get(name, "n") for name in OPTIONS}


def answer_empty_calls(connection):
    """Say yes to every call. The kernel first sends an empty one (NULL) and asks for a ticket only after the answer."""
    try:
        with connection, connection.makefile("rb") as stream:
            while len(header := stream.read(4)) == 4:
                call = stream.read(int.from_bytes(header, "big") & 0x7FFFFFFF)
                reply = call[:4] + struct.pack(">5I", 1, 0, 0, 0, 0)  # a reply, accepted, no signature, success
                connection.sendall(struct.pack(">I", 0x80000000 | len(reply)) + reply)
    except OSError:
        pass


def dummy_server():
    listener = socket.create_server(("127.0.0.1", 0))
    held = []

    def accept():
        while True:
            try:
                connection = listener.accept()[0]
            except OSError:
                return
            held.append(connection)
            threading.Thread(target=answer_empty_calls, args=(connection,), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()

    def close():
        listener.close()
        for connection in held:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    return listener.getsockname()[1], close


def verdict(out):
    """Decide from what was seen, most certain evidence first."""
    if out["upcall_seen"]:
        return "ready", "the kernel asked rpc.gssd for a krb5 ticket"
    if not out["pipefs"]["mounted"]:
        return "blocked", "rpc_pipefs cannot be mounted, so the kernel cannot ask for tickets"
    if not out["gssd_running"]:
        return "blocked", "rpc.gssd does not run"
    options = out["kernel_options"]
    if options and options["CONFIG_RPCSEC_GSS_KRB5"] == "n":
        return "blocked", "this kernel was built without RPCSEC_GSS_KRB5"
    if options and options["CONFIG_RPCSEC_GSS_KRB5"] == "m" and out["modprobe"]["code"]:
        return "blocked", "the krb5 mechanism is a kernel module and it cannot be loaded"
    return "unclear", "no request for a ticket was seen"


def check():
    out = {"kernel": os.uname().release, "kernel_options": kernel_options()}
    code, text = command("modprobe", "rpcsec_gss_krb5")
    out["modprobe"] = {"code": code, "output": text}

    os.makedirs(PIPEFS, exist_ok=True)
    mounted_here = False
    if not os.path.ismount(PIPEFS):
        code, text = command("mount", "-t", "rpc_pipefs", "sunrpc", PIPEFS)
        mounted_here = code == 0
        out["pipefs"] = {"mounted": mounted_here, "output": text}
    else:
        out["pipefs"] = {"mounted": True, "output": "was already mounted"}
    out.update(gssd_running=False, upcall_seen=False, mount_output="", gssd_log="")

    gssd = shutil.which("rpc.gssd") or "/usr/sbin/rpc.gssd"
    if out["pipefs"]["mounted"] and os.path.exists(gssd):
        port, close = dummy_server()
        target = tempfile.mkdtemp()
        with tempfile.TemporaryFile("w+") as log:
            # -n: use the ticket in root's cache, not a key in /etc/krb5.keytab, as the real agent would
            daemon = subprocess.Popen([gssd, "-f", "-n", "-vvv", "-rrr", "-p", PIPEFS], stdout=log, stderr=subprocess.STDOUT)
            mount = None
            try:
                time.sleep(2)
                out["gssd_running"] = daemon.poll() is None
                if out["gssd_running"]:
                    mount = subprocess.Popen(
                        ["mount", "-t", "nfs", "-o", f"nfsvers=4.1,proto=tcp,sec=krb5,port={port},soft,timeo=20,retrans=1,retry=0",
                         "127.0.0.1:/", target], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                    for _ in range(20):
                        time.sleep(1)
                        log.seek(0)
                        if UPCALL.search(log.read()) or mount.poll() is not None:
                            break
                    time.sleep(1)  # let rpc.gssd finish its line
            finally:
                close()  # ends the wait of the mount
                if mount:
                    try:
                        out["mount_output"] = mount.communicate(timeout=20)[0].strip()[-400:]
                    except subprocess.TimeoutExpired:
                        mount.kill()
                        out["mount_output"] = "still waiting after 20 seconds; stopped"
                daemon.terminate()
                try:
                    daemon.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    daemon.kill()
                log.seek(0)
                text = log.read()
        out["upcall_seen"] = bool(UPCALL.search(text))
        out["gssd_log"] = text[-2000:]
        command("umount", "-f", "-l", target)
    if mounted_here:
        command("umount", "-l", PIPEFS)
    out["result"], out["reason"] = verdict(out)
    return out


if __name__ == "__main__":
    print(json.dumps(check()))
