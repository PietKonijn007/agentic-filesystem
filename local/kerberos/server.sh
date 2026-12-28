#!/bin/bash
# Kerberos server and NFS server in one container. Prints READY when agents can mount.
set -euo pipefail
kdb5_util create -s -r LAB.TEST -P "$(head -c 24 /dev/urandom | base64)" >/dev/null
kadmin.local -q "addprinc -randkey nfs/files.lab.test" >/dev/null
kadmin.local -q "ktadd nfs/files.lab.test" >/dev/null

# Two agents of the same type. The type gives both the group finance; only fin-a gets the extra right payroll.
groupadd -g 2001 finance; groupadd -g 2101 payroll
useradd -u 3001 -g finance -G payroll fin-a
useradd -u 3002 -g finance fin-b
mkdir -p /keys && chmod 700 /keys
for agent in fin-a fin-b; do
  kadmin.local -q "addprinc -randkey $agent" >/dev/null
  kadmin.local -q "ktadd -k /keys/$agent $agent" >/dev/null # for the ticket service: agents get a ticket, never the key
done
chown -R 1500 /keys # the ticket service, which reads them from a shared volume
krb5kdc

mkdir -p /srv/nfs/finance /srv/nfs/homes
echo "contract,annual_value" >/srv/nfs/finance/contracts.csv
echo "employee,salary" >/srv/nfs/finance/payroll.csv
chown -R root:finance /srv/nfs/finance; chmod 750 /srv/nfs/finance; chmod 640 /srv/nfs/finance/contracts.csv
chown root:payroll /srv/nfs/finance/payroll.csv; chmod 640 /srv/nfs/finance/payroll.csv
for agent in fin-a fin-b; do install -d -o $agent -g finance -m 700 /srv/nfs/homes/$agent; done

cat >/etc/idmapd.conf <<'C'
[General]
Domain = lab.test
Local-Realms = LAB.TEST
[Translation]
Method = nsswitch
GSS-Methods = nsswitch
C
echo '/srv/nfs *(rw,fsid=0,no_subtree_check,sec=krb5p)' >/etc/exports # no other security type is accepted
mountpoint -q /proc/fs/nfsd || mount -t nfsd nfsd /proc/fs/nfsd
mkdir -p /var/lib/nfs/rpc_pipefs
mount -t rpc_pipefs sunrpc /var/lib/nfs/rpc_pipefs
echo 10 >/proc/fs/nfsd/nfsv4leasetime; echo 10 >/proc/fs/nfsd/nfsv4gracetime
mkdir -p /run/gssproxy /var/lib/gssproxy/clients /var/lib/gssproxy/rcache
gssproxy -D # checks the tickets for the NFS server
echo 1 >/proc/net/rpc/use-gss-proxy
rpc.nfsd -N 3 -V 4 4
exportfs -ra
rpc.mountd -N 3 -F &
sleep 11 # the server refuses new files until its grace period ends
echo READY
wait
