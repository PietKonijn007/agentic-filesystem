#!/usr/bin/env bash
# Rehearses per-agent identity with Kerberos on this computer. Needs Docker; uses privileged containers.
# Two agents of the same type: same image, same network, same local user ID 1000. Only their tickets differ.
set -euo pipefail
cd "$(dirname "$0")"
net=agentic-fs-krb files=agentic-fs-krb-files
stop_agent() { # unmount first: a container with a hard NFS mount cannot be removed once its server is gone
  docker exec "agentic-fs-$1" timeout 20 umount -f -l /mnt/files >/dev/null 2>&1 || true
  docker rm -f "agentic-fs-$1" >/dev/null 2>&1 || true
}
cleanup() {
  stop_agent fin-a; stop_agent fin-b
  docker rm -f $files >/dev/null 2>&1 || true
  docker volume rm $net >/dev/null 2>&1 || true
  docker network rm $net >/dev/null 2>&1 || true
}
trap cleanup EXIT; cleanup

docker build -q -t agentic-fs-krb-server . >/dev/null
docker build -q -t agentic-fs-krb-agent ../../agent >/dev/null
docker network create $net >/dev/null
docker run -d --name $files --hostname files.lab.test --network $net --network-alias files.lab.test --privileged \
  -v $net:/srv/nfs agentic-fs-krb-server >/dev/null
for _ in $(seq 60); do docker logs $files 2>&1 | grep -q READY && break; sleep 1; done
docker logs $files 2>&1 | grep -q READY || { docker logs $files; echo "the server did not start"; exit 1; }

give_ticket() { # agent, lifetime: what a ticket broker would do after checking the agent's Entra token
  # Start without a file and stop at the first error, or an earlier ticket, perhaps of another agent, is handed over.
  docker exec $files rm -f /tmp/ticket &&
    docker exec $files kinit -k -t "/keys/$1" -l "$2" -c /tmp/ticket "$1" &&
    docker exec $files cat /tmp/ticket | docker exec -i "agentic-fs-$1" sh -c \
      'umask 077; cat >/tmp/new; cp /tmp/new /tmp/krb5cc_0; install -o 1000 -g 1000 -m 600 /tmp/new /tmp/krb5cc_1000; rm /tmp/new'
}
start_agent() { # softerr: give up when the server is gone. The real agent uses hard, which would lock up Docker here
  docker run -d --name "agentic-fs-$1" --network $net --privileged -v "$PWD/krb5.conf:/etc/krb5.conf:ro" agentic-fs-krb-agent sleep 3600 >/dev/null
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

# Taking access away. Both agents start again with a ticket of one minute; only fin-a gets a new one.
stop_agent fin-a; stop_agent fin-b
start_agent fin-a 1m
start_agent fin-b 1m
expect allowed "fin-b reads contracts with a short ticket"       fin-b 1000 "cat $F/contracts.csv"
docker exec $files kadmin.local -q "modprinc -allow_tix fin-b" >/dev/null 2>&1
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
if [ -n "${SHOW_ERRORS:-}" ]; then
  docker exec -u 1000 agentic-fs-fin-b timeout 20 cat $F/contracts.csv || echo "exit $?"
  docker exec -u 1000 agentic-fs-fin-a ls $H/fin-b || true
  docker exec agentic-fs-fin-a sh -c "mkdir -p /mnt/sys; timeout 30 mount -t nfs -o nfsvers=4.1,sec=sys,soft,retry=0 files.lab.test:/ /mnt/sys; ls /mnt/sys" || true
fi
exit $failed
