#!/usr/bin/env bash
# Rehearses per-agent identity with Kerberos on this computer. Needs Docker; uses privileged containers.
# Two agents of the same type: same image, same network, same local user ID 1000. Only their tickets differ.
# Tickets come from the ticket service in broker/, in exchange for a test token that looks like Entra's.
# This script plays the front door. Needs uv as well, to sign the test tokens.
set -euo pipefail
cd "$(dirname "$0")"
net=agentic-fs-krb files=agentic-fs-krb-files keys=agentic-fs-krb-keys back=agentic-fs-krb-back
config=$(mktemp -d); mkdir "$config/public"
entra() { uv run -q --python 3.12 --with-requirements ../../broker/requirements.txt python -B ../../broker/fake_entra.py "$@"; }
stop_agent() { # unmount first: a container with a hard NFS mount cannot be removed once its server is gone
  docker exec "agentic-fs-$1" timeout 20 umount -f -l /mnt/files >/dev/null 2>&1 || true
  docker rm -f "agentic-fs-$1" >/dev/null 2>&1 || true
}
cleanup() {
  stop_agent fin-a; stop_agent fin-b
  docker rm -f $files agentic-fs-broker-1h agentic-fs-broker-1m >/dev/null 2>&1 || true
  docker volume rm $net $keys >/dev/null 2>&1 || true
  docker network rm $net $back >/dev/null 2>&1 || true
}
trap 'cleanup; rm -rf "$config"' EXIT; cleanup
entra setup "$config"

docker build -q -t agentic-fs-krb-server . >/dev/null
docker build -q -t agentic-fs-krb-agent ../../agent >/dev/null
docker build -q -t agentic-fs-krb-broker ../../broker >/dev/null
docker network create $net >/dev/null
docker network create $back >/dev/null
docker run -d --name $files --hostname files.lab.test --network $net --network-alias files.lab.test --privileged \
  -v $net:/srv/nfs -v $keys:/keys agentic-fs-krb-server >/dev/null
docker network connect --alias files.lab.test $back $files
for _ in $(seq 60); do docker logs $files 2>&1 | grep -q READY && break; sleep 1; done
docker logs $files 2>&1 | grep -q READY || { docker logs $files; echo "the server did not start"; exit 1; }

start_broker() { # name, ticket lifetime in seconds, port. It is on a network that the agents cannot reach
  docker run -d --name "agentic-fs-broker-$1" --network $back -p "127.0.0.1:$3:8090" --read-only --tmpfs /tmp --cap-drop ALL \
    -v $keys:/keys:ro -v "$config/public:/config:ro" -v "$PWD/krb5.conf:/etc/krb5.conf:ro" \
    -e SETTINGS='{"tenant": "aaaabbbb-0000-cccc-1111-dddd2222eeee", "audience": "00001111-aaaa-2222-bbbb-3333cccc4444",
      "service": "nfs/files.lab.test", "realm": "LAB.TEST", "ticket_lifetime": '"$2"'}' agentic-fs-krb-broker >/dev/null
}
start_broker 1h 3600 18090
start_broker 1m 60 18091
sleep 2
session=session-0123456789-0123456789-0123456789
ask() { # token, lifetime, request: prints the HTTP status, and leaves the reply in $config/reply
  local port=18090; [ "$2" = 1m ] && port=18091
  curl -s -m 30 -o "$config/reply" -w '%{http_code}' "http://127.0.0.1:$port/ticket" -H "Authorization: Bearer $1" -d "$3"
}
give_ticket() { # agent, lifetime
  local token; token=$(entra token "$config" "$1")
  [ "$(ask "$token" "$2" "{\"session\": \"$session\"}")" = 200 ] || return 1
  python3 -c 'import base64,json,sys; r=json.load(open(sys.argv[1])); assert r["agent"] == sys.argv[2]; sys.stdout.buffer.write(base64.b64decode(r["ticket"]))' \
    "$config/reply" "$1" >"$config/ticket" || return 1
  docker exec -i "agentic-fs-$1" sh -c \
    'umask 077; cat >/tmp/new; cp /tmp/new /tmp/krb5cc_0; install -o 1000 -g 1000 -m 600 /tmp/new /tmp/krb5cc_1000; rm /tmp/new' <"$config/ticket"
}
start_agent() { # softerr: give up when the server is gone. The real agent uses hard, which would lock up Docker here
  docker run -d --name "agentic-fs-$1" --network $net --privileged -v "$PWD/agent-krb5.conf:/etc/krb5.conf:ro" agentic-fs-krb-agent sleep 3600 >/dev/null
  give_ticket "$1" "$2"
  docker exec "agentic-fs-$1" sh -c 'mkdir -p /var/lib/nfs/rpc_pipefs /mnt/files && mount -t rpc_pipefs sunrpc /var/lib/nfs/rpc_pipefs && rpc.gssd -n &&
    mount -t nfs -o nfsvers=4.1,proto=tcp,sec=krb5p,softerr,timeo=50,retrans=2,nosuid,nodev files.lab.test:/ /mnt/files'
}
failed=0
expect() { # allowed|denied, description, container, user ID, command
  local got=denied; docker exec -u "$4" "agentic-fs-$3" timeout 60 sh -c "$5" >/dev/null 2>&1 && got=allowed
  if [ $got = "$1" ]; then echo "ok    $2: $got"; else echo "FAIL  $2: $got, expected $1"; failed=1; fi
}
start_agent fin-a 1h
start_agent fin-b 1h
if docker exec agentic-fs-fin-b grep -q krbtgt /tmp/krb5cc_1000; then echo "FAIL  the ticket is good for more than files"; failed=1
else echo "ok    fin-b holds a ticket for the file server only"; fi
F=/mnt/files/finance H=/mnt/files/homes
expect allowed "fin-a reads contracts (right of the type)"       fin-a 1000 "cat $F/contracts.csv"
expect allowed "fin-b reads contracts (right of the type)"       fin-b 1000 "cat $F/contracts.csv"
expect allowed "fin-a reads payroll (its own extra right)"       fin-a 1000 "cat $F/payroll.csv"
expect denied  "fin-b reads payroll"                             fin-b 1000 "cat $F/payroll.csv"
expect denied  "fin-b reads payroll as root in its container"    fin-b 0    "cat $F/payroll.csv"
expect denied  "fin-b claims fin-a's user ID 3001"               fin-b 3001 "cat $F/payroll.csv"
expect allowed "fin-b writes, locks and renames in its home"     fin-b 1000 "cd $H/fin-b && flock x.lock sh -c 'echo 1 >x.tmp && mv x.tmp x && echo 2 >>x'"
expect denied  "fin-b opens fin-a's home"                        fin-b 1000 "ls $H/fin-a"
expect denied  "fin-b mounts without Kerberos (sec=sys)"         fin-b 0    "mkdir -p /mnt/sys && mount -t nfs -o nfsvers=4.1,sec=sys,soft,retry=0 files.lab.test:/ /mnt/sys && ls /mnt/sys/finance"
owner=$(docker exec $files stat -c %U /srv/nfs/homes/fin-b/x 2>/dev/null || true)
if [ "$owner" = fin-b ]; then echo "ok    the server records fin-b as the owner"; else echo "FAIL  owner is '$owner'"; failed=1; fi

answers() { # expected status, description, token, request
  local got; got=$(ask "$3" 1h "$4")
  if [ "$got" = "$1" ] && { [ "$1" = 200 ] || ! grep -q '"ticket"' "$config/reply"; }; then echo "ok    $2: $got"
  else echo "FAIL  $2: $got, expected $1"; failed=1; fi
}
token=$(entra token "$config" fin-b)
answers 200 "the service gives fin-b a ticket" "$token" "{\"session\": \"$session\"}"
answers 403 "fin-b's token with a request for fin-a" "$token" "{\"session\": \"$session\", \"agent\": \"fin-a\"}"
answers 403 "fin-b's token with one character changed" "${token%?????}AAAAA" "{\"session\": \"$session\"}"
answers 403 "no token" "" "{\"session\": \"$session\"}"
expect denied  "fin-b reaches the ticket service"                fin-b 1000 "python3.12 -c 'import socket; socket.create_connection((\"$(docker inspect agentic-fs-broker-1h --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')\", 8090), 5)'"

# Taking access away. Both agents start again with a ticket of one minute; only fin-a gets a new one.
stop_agent fin-a; stop_agent fin-b
start_agent fin-a 1m
start_agent fin-b 1m
expect allowed "fin-b reads contracts with a short ticket"       fin-b 1000 "cat $F/contracts.csv"
python3 - "$config/public/agents.json" <<'P'
import json, os, sys
rows = json.load(open(sys.argv[1]))
next(r for r in rows if r["account"] == "fin-b")["status"] = "disabled"
json.dump(rows, open(sys.argv[1] + ".new", "w")); os.replace(sys.argv[1] + ".new", sys.argv[1])
P
if give_ticket fin-b 1h 2>/dev/null; then echo "FAIL  fin-b still gets a ticket after it was disabled"; failed=1
else echo "ok    fin-b gets no new ticket after it was disabled"; fi
expect allowed "fin-b still reads until its old ticket ends"     fin-b 1000 "cat $F/contracts.csv"
give_ticket fin-a 1h
start=$SECONDS
until ! docker exec -u 1000 agentic-fs-fin-b timeout 20 cat $F/contracts.csv >/dev/null 2>&1; do
  [ $((SECONDS - start)) -lt 600 ] || break; sleep 5; done
echo "      fin-b lost access $((SECONDS - start)) seconds later"
expect denied  "fin-b reads contracts after its ticket ended"    fin-b 1000 "cat $F/contracts.csv"
expect allowed "fin-a goes on working with its renewed ticket"   fin-a 1000 "cat $F/payroll.csv && echo 3 >$H/fin-a/y"
# The second switch: the account in the directory. Then the directory does not answer at all.
token=$(entra token "$config" fin-a)
docker exec $files kadmin.local -q "modprinc -allow_tix fin-a" >/dev/null 2>&1
answers 403 "fin-a is disabled in the directory only" "$token" "{\"session\": \"$session\"}"
docker exec $files kadmin.local -q "modprinc +allow_tix fin-a" >/dev/null 2>&1
docker exec $files pkill krb5kdc
answers 503 "the directory is down: try again, not refused" "$token" "{\"session\": \"$session\"}"
if docker logs agentic-fs-broker-1h 2>&1 | grep -qF "$token"; then echo "FAIL  a token is in the log"; failed=1; else echo "ok    no token in the log"; fi
if [ -n "${SHOW_ERRORS:-}" ]; then
  docker logs agentic-fs-broker-1h
  docker exec -u 1000 agentic-fs-fin-b timeout 20 cat $F/contracts.csv || echo "exit $?"
  docker exec -u 1000 agentic-fs-fin-a ls $H/fin-b || true
  docker exec agentic-fs-fin-a sh -c "mkdir -p /mnt/sys; timeout 30 mount -t nfs -o nfsvers=4.1,sec=sys,soft,retry=0 files.lab.test:/ /mnt/sys; ls /mnt/sys" || true
fi
exit $failed
