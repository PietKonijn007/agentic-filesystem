# Kerberos: one identity per agent

Status, 28 December 2026: rehearsed on a laptop with a Linux NFS server. **Not yet tested on AgentCore or ONTAP.**
The deployed lab still uses one identity per subnet, see [design.md](design.md).

## Why

Today ONTAP recognises an agent by its subnet, so all finance agents are the same user. With Kerberos, each agent
shows a ticket. Two agents of the same type can then have different rights on the same subnet.

## Design

| Part | Role |
|---|---|
| Agent type | A golden volume (skills, starting memory) and a group with the rights of the type |
| Agent | Its own Entra identity, Active Directory account, UNIX user and home volume, cloned from the golden volume |
| Extra rights | Membership of further groups, such as `payroll` |
| Tools | AgentCore Gateway checks the agent's Entra token |
| Files | ONTAP accepts only `krb5p`: proof of identity, and encrypted traffic |
| Ticket broker | Outside the container. Checks the agent's Entra identity and hands a short ticket to its session, see [ticket-broker.md](ticket-broker.md) |

1. The broker decides which agent a session is, and gets that agent's Entra token. The container never does: the
   credential for it could be used to become any agent of the same type.
2. It checks the token and gets a ticket for that agent, valid for the file server only.
3. The container receives the ticket, starts `rpc.gssd` and mounts its home and the documents with `sec=krb5p`.
4. The broker sends a new ticket during long sessions. If it refuses, access ends when the last ticket does.

Whoever controls the broker can act as any agent. It is the most sensitive part of the design.

### Choices

- **Ticket lifetime: one hour.** This is the longest that a disabled agent keeps access. To cut access at once, also
  stop its session.
- **One agent per microVM.** Everything in a container can use the ticket in it, so agents must not share one.
- **Active Directory for the real design, MIT Kerberos for the first ONTAP test,** because that is cheaper to run.
- **A volume per agent stays.** Kerberos proves who asks; the volume makes it possible to undo one agent.

## What the rehearsal showed

`local/kerberos/test.sh` starts a Kerberos server, an NFS server and two finance agents. Both agents use the lab's
image, the same network and the same local user ID. Only their tickets differ. The tickets come from the
[ticket service](ticket-broker.md), in exchange for test tokens. All checks passed:

| Check | Result |
|---|---|
| Both agents read contracts, the right of their type | Allowed |
| Only fin-a, with an extra right, reads payroll | fin-a allowed, fin-b denied |
| fin-b tries as root, and with fin-a's user ID | Denied |
| fin-b opens fin-a's home | Denied |
| fin-b writes, locks, renames and appends in its own home | Allowed; the server records fin-b as owner |
| Mount without Kerberos | Refused |
| fin-b is disabled | No new ticket; access ended when its one-minute ticket did, after 61 seconds |
| fin-a gets a new ticket while mounted | Keeps working |
| Agents hold a ticket for the file server only, and cannot reach the Kerberos server | Everything above works |

The rehearsal has no Entra, no front door, no Active Directory and no ONTAP. The script plays the front door and signs
the test tokens.

## Gates

Stop at the first one that fails.

| # | Question | How | Needs |
|---|---|---|---|
| 1 | Does the design work with a standard NFS server? | `local/kerberos/test.sh` | Docker and uv. **Passed** |
| 2 | Can an AgentCore container use Kerberos for NFS? | `scripts/deploy.sh foundation`, `image`, `kerberos-check` | AWS, no storage |
| 3 | Does ONTAP accept the tickets and apply groups? | MIT Kerberos server on EC2; realm, SPN and export rules on ONTAP | FSx for ONTAP |
| 4 | Does the whole chain work, from Entra to file? | Broker, Active Directory, two agents of one type | Entra tenant, directory |

Gate 2 matters most. Kerberos needs support in the kernel, which belongs to AgentCore and cannot be added to an image.
AWS does not mention Kerberos in its documentation of mounts. `kerberos-check` answers `ready`, `blocked` with the
reason, or `unclear` with a log. If it is blocked, use a subnet and file user per agent, or S3 access points for documents.

## Still open

- Whether `vsadmin` may configure Kerberos on FSx for ONTAP, or only `fsxadmin`.
- What a `hard` mount does when the ticket expires. The rehearsal used `softerr`; the agent uses `hard`.
- The speed of `krb5p`. The benchmark was measured without encryption by the client.
- Kerberos does not stop an agent from acting on a false memory through a tool. That needs a check on the action.
