# Security review of the agentic file system lab

Reviewed on 24 December 2026: all templates and code, the live AWS settings, and probes run from inside
the finance agent's container. The probes wrote nothing to the data volumes and sent no data out.

**Conclusion.** The central claim holds: ONTAP, not the agent, decides which volumes and files an agent can use.
The review found eight serious weaknesses. Most were fixed the same day; the table below shows what is fixed and what
is still open. The lab is suitable for made-up data and demonstrations. Before real data goes in, close the open
points for 7 and 8, and repeat the tests from inside a container.

## Status after the fixes, 24 December 2026

| # | Finding | Status | What was checked afterwards | Still open |
|---|---|---|---|---|
| 1 | Writable root folder | Fixed | ONTAP lists the read-only policy on the root volume | Mount test from inside an agent |
| 2 | Data can leave through S3 or DNS | Fixed | S3 endpoint allows only the ECR image layers; DNS firewall blocks all names that are not allowed | Download and DNS test from inside an agent. The DNS list allows all AWS names in the Region |
| 3 | Storage function has full control | Fixed | Restore was refused by the wrong function and on a volume that is not allowed; the functions sign in as administrator of one storage virtual machine | A separate function with the file system password remains, for setup and removal. It can purge deleted volumes for good, but refuses while an agent home or the documents volume exists |
| 4 | Users share memory | Fixed | Felix could not see what Fiona had stored; Fiona could, in a new session. A user of another department was refused | - |
| 5 | Test functions and root shell | Fixed | Finance refused `read`, `home`, `survey` and `wipe`. The platform runtime refused `read`. The shell was refused on both | `LAB_CHECKS=on` brings the test functions back for the workshop: turn it off afterwards |
| 6 | Nobody would notice an attack | Mostly fixed | Audit trail is delivering, flow logs and GuardDuty are active, ransomware check runs every five minutes, and a test alarm arrived by email | The alarm was triggered by hand; detection of a real attack was not simulated. No ONTAP file access audit, no ransomware detection on the shared company data |
| 7 | No copy outside the file system | Partly fixed | Daily backups, kept for 7 days | Multi-AZ, backups in another account, tamperproof snapshots |
| 8 | Long-lived administrator key | **Open** | Left out of this round on request | Everything |
| 9 | Platform runtime can act as any department | Partly fixed | It now only loads data and publishes skills | It is still deployed |
| 10 | Prompt injection can persist | Partly fixed | One direct attack was refused; three normal questions passed. Each memory records its source | A filter does not catch everything. Memories are not reviewed by a person |
| 11 | Identity depends on the network address | Partly fixed | One security group per agent | Kerberos |
| 12 | File traffic is not encrypted by the client | **Open** | - | Ask AWS whether this path is encrypted automatically; otherwise Kerberos or IPsec |
| 13 | Agent roles too wide | Fixed | Deployed: one role per agent, with its own logs and one model | Budget alarm |
| 14 | Build can change silently | Mostly fixed | Image and packages pinned by hash, fixed tags, scan on push | Image signing |
| 15 | Benchmark agent runs model-written commands | Removed with the lab | - | It comes back when you deploy the benchmark: delete it after the measurements |
| 16 | One agent can slow down others | Mostly fixed | 32 MBps limit on each home; request size and parallel questions are limited | Limits per user |

The first review used a root shell inside the container. That shell is now blocked, so those tests were not repeated.
"Fixed" for 1 and 2 therefore rests on the live settings, not on a new attempt from inside.

Everything below is the original review, before the fixes.

How each finding was established: **tested** (seen in the live lab), **settings** (read from the live AWS
settings) or **code** (follows from the code, not tried).

## What holds

| Control | Result | Basis |
|---|---|---|
| Finance agent, as container root, mounts marketing_home, golden, agent_ws or contract_docs | Refused by ONTAP | tested |
| Finance agent claims the marketing user ID | Ignored; marketing files stay denied | tested |
| Finance agent writes to shared company data | Denied | tested |
| Agent reaches the ONTAP administration API, SSH, SMB or iSCSI | Ports closed; only NFS 2049 is open | tested |
| Agent reads the storage administrator password | Denied by IAM | tested |
| Agent opens an internet website | No connection | tested |
| Agent reads another agent's log events | Denied by IAM | tested |
| LangChain agent process | Runs as uid 1000, has no shell tool, and path checks block `..` | code |
| Metadata service | Version 2 required on all five runtimes | settings |
| Public access | No internet or NAT gateway; bucket blocks public access; Lambda has no resource policy | settings |
| Known vulnerabilities | None reported by the ECR basic scan of both deployed images, or by pip-audit for the Python requirements | tested |

## High: fix before using real data

### 1. An agent container can write to the root of the storage virtual machine
**Tested.** From the finance container, root can mount `/`, sees the names of all volumes, and ONTAP reports write
permission. No file was written to prove it. The root volume still has its default export policy; the project sets
policies only on its own volumes.
**Impact:** the root folder is a place where separated agents could exchange files. New volumes may also be open to all
agents until their own policy is set. The LangChain process (uid 1000) could not write there, so an attacker first
needs root in the container.
**Fix:** in the operations Lambda, change the `default` policy to read-only with root squashed. Clients still need read
access to `/` to reach volumes below it. Set the final export policy when a volume is created, not afterwards.

### 2. "No internet" does not stop data from leaving
**Tested.** From the finance container, a file in an S3 bucket outside this account downloaded without credentials,
and the public name `example.com` resolved. All seven VPC endpoints allow every action on every resource.
**Impact:** code running in an agent could upload to an attacker's bucket, or hide data in DNS lookups. The present
agent tools cannot do this. An agent with a shell, such as the benchmark agent, could.
**Fix:** limit the S3 endpoint to the ECR layer bucket, and the other endpoints to this account's resources and roles.
Add a Route 53 Resolver DNS Firewall that allows only the required AWS names.

### 3. Permission to call the operations Lambda equals full control of storage
**Code.** The function uses `fsxadmin`, the administrator of the whole file system. The caller chooses the volume and
the client address range. For example, `benchmark-open` with another volume replaces that volume's access rules and
makes it writable, as the file owner, for any range. `restore` accepts any volume.
**Fix:** use an ONTAP account limited to this storage virtual machine and to the needed calls. Take address ranges
from configuration, not from the request. Allow only named volumes per action. Split snapshot, restore and access
rules into functions with separate IAM permissions, and require approval for restore.

### 4. All users of one agent share its memory and conversations
**Code.** The home belongs to the agent, not to the person using it. The caller supplies the conversation name, with
`main` as default, and nothing checks who started it. Memory from all users goes into every prompt.
**Impact:** one user can continue another's conversation, see its content or plant false facts. This matters most for
the business case with hundreds of users.
**Fix:** take the user from a verified token (AgentCore supports JWT authorizers), never from the request. Keep state and
memory per user, and add shared agent memory only after review.

### 5. Test functions and a root shell bypass the agent
**Tested.** The finance runtime accepts the lab's test actions. `read` returned saved conversations directly, without
the model. By the same code path, `wipe` can delete the agent's memory. Separately, the AgentCore command API
(`InvokeAgentRuntimeCommand`) gave a root shell in the container.
**Impact:** anyone allowed to call the runtime can use the test actions. The shell needs its own API call, which broad
AgentCore or administrator permissions include. ONTAP's limits still apply in both cases.
**Fix:** build a production image that accepts only `ask`. Deny the command API to everyone except an emergency role.

### 6. Nobody would notice an attack
**Settings.** There is no CloudTrail trail, GuardDuty, VPC flow log, Security Hub or Inspector, no logging of model
calls, and no alert for ransomware events. CloudTrail's free event history covers only 90 days of management events.
The project sets up no ONTAP file access audit.
**Fix:** turn on an organization trail with data events for AgentCore and Lambda, GuardDuty and VPC flow logs. Enable
ONTAP auditing on sensitive volumes, and send ransomware and snapshot events to the security team.

### 7. There is no copy outside the file system
**Settings.** Automatic backups are off and the system runs in one Availability Zone. Snapshots protect against a bad
agent. They do not protect against someone with `fsxadmin` or permission to delete the file system.
**Fix:** use Multi-AZ, daily backups to a separate account, and SnapLock or tamperproof snapshots for critical data.

### 8. The AWS account relies on one long-lived administrator key
**Settings.** The IAM user that deploys the lab has AdministratorAccess, an access key created in June 2025, and no MFA
device. A second administrator user has no password or key. A stolen key would bypass every control above.
**Fix:** move to IAM Identity Center with MFA and short sessions, then delete the key. Remove the unused user.

## Medium

| # | Finding | Basis | Fix |
|---|---|---|---|
| 9 | **The platform runtime can act as any department.** It claimed the finance user ID and read finance files. This is by design for loading data, but it stays deployed | tested | Remove it after setup, or restrict who can call it |
| 10 | **Prompt injection can persist.** Text in a document could make the agent call `remember`; that fact then enters every later prompt. The prompt warns against this, but a warning is not a control. No Bedrock Guardrails are configured | code, settings | Review or label new memories, record their source, add Guardrails, and take snapshots of memory |
| 11 | **Identity depends on the network address.** Anything placed in the finance subnet with the agent security group is finance to ONTAP. NFS here has no Kerberos | tested, code | Restrict who can create network interfaces there; use one security group per agent; use Kerberos where required |
| 12 | **File traffic is not encrypted by the client.** Whether AWS encrypts this path automatically was not verified | code | Ask AWS; otherwise use Kerberos with privacy (`krb5p`) or IPsec |
| 13 | **Agent roles are wider than needed.** They may write to the log groups of all AgentCore runtimes in the account and call all Anthropic and Nova models. Their credentials are readable by the agent process | tested, code | One role per agent, limited to its own logs and one model; set a budget alarm |
| 14 | **The container build can change silently.** The base image has no fixed version, and indirect Python packages are not pinned. The source zip can be overwritten. Scan on push is off | code, settings | Pin by digest and hash, version the bucket, scan on push, sign images |
| 15 | **The benchmark agent runs shell commands written by the model.** They run as the same user as the server, so they can reach its credentials. Only ONTAP makes the folder read-only | code | Delete the stack after the test; in production run commands as a separate user without network access |
| 16 | **One agent can slow down the others.** No limits on file throughput, request size or concurrent sessions are set | code | ONTAP QoS per volume, request limits, quotas |

## Low

- Logs are kept forever and use the default AWS encryption key. Set retention periods.
- Error replies include internal details such as server names. Return a reference number instead.
- The administrator password is not rotated automatically.
- The bucket has no rule that requires TLS. Old build packages remain for 30 days.
- Security groups allow all outbound traffic. With no internet route the effect is small, but narrow rules are clearer.

## Order of work

1. **Now, small changes:** root volume policy (1), S3 endpoint policy (2), access key and MFA (8), Lambda input checks (3).
2. **Before a customer pilot:** production image (5), user identity (4), logging and alerts (6), DNS Firewall (2), narrower roles (13).
3. **Before production:** backups and Multi-AZ (7), NFS encryption (12), memory review and Guardrails (10), pinned and signed images (14).

## Not covered

- No attack was attempted on AgentCore isolation, ONTAP or other AWS services themselves.
- Injected instructions were not tested against the model, and the marketing runtime was not probed separately.
- ONTAP's own settings were not read directly; finding 1 comes from what a client sees.
- Compliance requirements such as GDPR or DORA were not assessed.
