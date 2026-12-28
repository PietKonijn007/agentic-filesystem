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
| Ticket broker | Checks the agent's Entra token and returns a short ticket. It holds the keys; the agent never does |

1. The container gets an Entra token and shows it to the broker.
2. The broker checks that the agent is enabled in Entra and returns a ticket for that agent only.
3. The container starts `rpc.gssd` and mounts its home and the documents with `sec=krb5p`.
4. The broker renews the ticket during long sessions. If it refuses, access ends when the last ticket does.

Entra and Active Directory accounts are separate. The broker keeps the link between them, and is the most
sensitive part of the design: whoever controls it can act as any agent.

### Choices

- **Ticket lifetime: one hour.** This is the longest that a disabled agent keeps access. To cut access at once, also
  stop its session.
- **One agent per microVM.** Everything in a container can use the ticket in it, so agents must not share one.
- **Active Directory for the real design, MIT Kerberos for the first ONTAP test,** because that is cheaper to run.
- **A volume per agent stays.** Kerberos proves who asks; the volume makes it possible to undo one agent.

## What the rehearsal showed

`local/kerberos/test.sh` starts a Kerberos server, an NFS server and two finance agents. Both agents use the lab's
image, the same network and the same local user ID. Only their tickets differ. All checks passed:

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

The rehearsal has no Entra, no broker, no Active Directory and no ONTAP: the script hands out the tickets itself.

## Gates

Stop at the first one that fails.

| # | Question | How | Needs |
|---|---|---|---|
| 1 | Does the design work with a standard NFS server? | `local/kerberos/test.sh` | Docker. **Passed** |
| 2 | Can an AgentCore container use Kerberos for NFS? | `scripts/deploy.sh foundation`, `image`, `kerberos-check` | AWS, no storage |
| 3 | Does ONTAP accept the tickets and apply groups? | MIT Kerberos server on EC2; realm, SPN and export rules on ONTAP | FSx for ONTAP |
| 4 | Does the whole chain work, from Entra to file? | Broker, Active Directory, two agents of one type | Entra tenant, directory |

Gate 2 matters most. Kerberos needs support in the kernel, which belongs to AgentCore and cannot be added to an image.
AWS does not mention Kerberos in its documentation of mounts. `kerberos-check` answers `ready`, `blocked` with the
reason, or `unclear` with a log. If it is blocked, use a subnet and file user per agent, or S3 access points for documents.

## Still open

- Whether `vsadmin` may configure Kerberos on FSx for ONTAP, or only `fsxadmin`.
- What a `hard` mount does when the ticket expires. The rehearsal used `softerr`; the agent uses `hard`.
- Network: agents need the Kerberos server on port 88, unless the broker also supplies the ticket for the file server.
  The DNS firewall must allow the realm's names.
- The speed of `krb5p`. The benchmark was measured without encryption by the client.
- Kerberos does not stop an agent from acting on a false memory through a tool. That needs a check on the action.
