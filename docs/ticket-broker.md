# Ticket broker: from an Entra agent identity to a file ticket

28 December 2026. **The ticket service is built and tested on a laptop, with test tokens** (`broker/`). The front door, the
directory and the pipeline are design only, and nothing has met a real Entra token. This belongs to
[kerberos.md](kerberos.md) and assumes that AgentCore and ONTAP pass gates 2 and 3 there.

## The decision that shapes everything

**The agent's container never proves who it is. It is told.**

The obvious design lets the container get an Entra token and trade it for a ticket. That is unsafe. On AWS, an IAM role
authenticates as the agent *blueprint*, and the request then names the agent it wants to be. Microsoft's documentation
says that a blueprint can impersonate many agent identities, and we found no way to limit a role to one of them [aws]
[flow]. A finance agent that could reach this credential could ask to be any other finance agent.

So a service outside the container decides which agent a session is, gets the ticket and hands it in. The container has
nothing with which it could request a token or ticket, and no network route to the broker, Entra or the Kerberos server.

## Parts

| Part | Does | Can not |
|---|---|---|
| **Front door** | Signs in the user, checks that they may use this agent, starts the session, gets the agent's Entra token, passes on the ticket | Create a ticket |
| **Ticket service** | Checks the agent's Entra token, looks up the file user, returns a ticket | Start sessions, or obtain Entra tokens |
| **Agent list** | One row per agent: Entra object ID, blueprint, directory account, UNIX user ID, home volume, status | Be changed by either service |
| **Directory** | Issues the tickets. Contains agents only, no people | |
| **Agent container** | Receives a ticket, mounts, works | Ask for a ticket |

The front door and the ticket service are separate because the front door handles text from users. A fault there must
not expose the right to issue tickets.

## One session, step by step

1. A user signs in at the front door and asks for agent `fin-b`.
2. The front door checks that this user may use `fin-b`, and creates a random session ID. It records session, agent and user.
3. It proves its AWS role to Entra as the blueprint and requests a token for `fin-b`, valid only for the ticket service.
4. It sends that token and the session ID to the ticket service.
5. The ticket service checks the token (below), finds the row of `fin-b`, and gets a ticket for the file server.
6. The front door calls the runtime with the session ID, the agent, the user, the ticket and the question.
7. The container stores the ticket, mounts the home of `fin-b` and the documents with `krb5p`, and answers.

**Renewal:** 30 minutes after each ticket the front door repeats steps 3 to 5 and sends the new ticket to the same
session. If a step refuses, it stops the session. If a step does not answer, it tries again until the ticket ends.

**Tools:** AgentCore Gateway wants an Entra token of the agent. The front door requests a second one, valid for the
gateway only, and sends it along with the ticket. A token for one agent and one service is safe to hand over; the
credential of the blueprint is not.

### Rules for the container

- The runtime accepts calls from the front door's IAM role only. Users can no longer call it directly.
- The first ticket fixes the agent of the session. A ticket for another agent is refused, so a microVM never changes identity.
- The ticket is written with mode 0600 and replaced by rename. It never appears in a log, an error or a prompt.
- Its own IAM role may not call `sts:GetWebIdentityToken`, the first step to becoming the blueprint.
- Without a valid ticket there is no mount, and so no work.

## What the ticket service checks

All must hold. Otherwise it refuses, logs the reason and tells the caller nothing more.

| Check | Value |
|---|---|
| Caller | IAM role of the front door |
| Signature and issuer | RS256 with Entra's signing keys; `iss` is the v2.0 issuer of our tenant, and `tid` is our tenant |
| Audience | The ticket service itself, and nothing else |
| Permission | `roles` contains `Files.Ticket` |
| Kind of identity | `idtyp` is `app`, no `scp`, and `xms_act_fct` and `xms_sub_fct` contain 11: an agent acting for itself [claims] |
| Blueprint | `xms_par_app_azp` equals the blueprint in the agent's row. Extra only: Microsoft advises against basing access on it |
| Agent | `oid` has exactly one row, with status `active`, and no other agent has the same account |
| Age | Issued less than 5 minutes ago, so that every renewal passes Entra again. Microsoft's sample token is valid for eight hours |
| Ticket | What Kerberos returned is one ticket, of this agent, for the file server, for at most the set time |

The request contains no agent name, user ID or lifetime. All of these come from the token, the agent list and the
configuration, so a caller cannot influence them.

The answer is a ticket for one service, `nfs/` of our storage, valid for one hour. The rehearsal confirms that such a
ticket is enough: all checks pass although the agents have no route to the Kerberos server. If it is stolen, it opens
that agent's files for at most an hour, and nothing else.

### What it does not check

- **Which session belongs to which agent.** It records the session ID but gives a ticket to any agent under it. The front
  door keeps that link, and the container must refuse a change of agent.
- **Whether a token was used before.** Within five minutes, the same token gives the same agent another ticket. Only the
  front door can call the service, so this gains nothing new.

## Test results

| Test | Result |
|---|---|
| `broker/test_ticket_service.py`: forged, altered, old and misdirected tokens, people and ordinary apps, faults in the agent list, extra request fields, wrong tickets from Kerberos | 37 of 37 tests pass |
| The service weakened in 45 ways, one at a time | The tests noticed 43. In the other two a second check refuses the same thing |
| `local/kerberos/test.sh`: agents work on files with tickets from the service | All 24 checks pass |
| Agent disabled in the list, or in the directory only | 403, no ticket |
| Directory down | 503, so the front door can tell a fault from a refusal |

The tests found one fault in the service, in the code that reads tickets, and gaps in themselves, now closed.
Not covered: the check of the caller (IAM), fetching and renewing Entra's keys, load, and constrained delegation. The
service uses the fallback below: one key per agent.

## How it gets a ticket without the agents' keys

**Preferred: constrained delegation.** Active Directory lets one service account request a ticket on behalf of another
account (S4U2Self and S4U2Proxy), for listed services only [kcd]. The ticket service has one key, may only request
tickets for `nfs/` of our storage, and no agent needs a password that anyone knows.

This account can request a ticket for *any* user of its directory, except accounts marked as sensitive. That is why the
directory must contain agents only. ONTAP must also map only the known agents, and refuse all other names.

**Fallback: one key per agent**, encrypted with KMS. Easier to build and what the rehearsal does, but there are as many
long-lived keys to protect and rotate as there are agents.

## Taking access away

| Action | Effect |
|---|---|
| Set the agent's row to `disabled` | No new ticket. Access ends within one hour |
| Disable the agent in Entra | Should have the same effect. The pages we read do not say so: **test it** |
| Stop the session as well | Access ends at once, unless the ticket was copied out of the container |
| Remove the file user's rights in ONTAP | Ends access for copied tickets too |

In an emergency do all four, in this order. If Entra or the directory is down, running sessions continue until their
ticket ends and no new ones start.

## A new agent, and an old one

**Create:** agent identity from the type's blueprint; directory account; a UNIX user ID that was never used before;
groups of the type; a home cloned from the type's golden volume; the row, as `active`, last.
**Remove:** row to `disabled`; stop sessions; take a snapshot of the home; delete the directory account and the agent
identity. Keep the row, so that its user ID is never given to another agent.

This needs rights that neither service has. Run it as a separate pipeline, with approval for rights beyond the type.

## What can go wrong

| Attack | What stops it | What remains |
|---|---|---|
| An agent is taken over by text it read | It holds a files-only ticket, a gateway-only token and its narrow IAM role | It can misuse its own rights |
| An agent copies its ticket out | One hour; the storage is reachable only inside the network | Another container there could use it |
| A user asks for an agent they may not use | The front door checks every request | A fault in that check |
| The front door is taken over | It cannot create tickets, or act for agents of other blueprints | **It can act as every agent of its blueprint.** Use one front door role per blueprint |
| The ticket service is taken over | A directory with agents only, tickets for storage only | **It can act as every agent.** Small, no user input, few people with access |
| Someone changes the agent list | Changes only through the pipeline, and logged | Whoever controls the pipeline |
| A valid agent acts on a false memory | Nothing here | Needs a check in the tool itself |

Each issue and refusal is logged with the agent, session, user, token ID and end time. Alert on refusals, on an agent
with more sessions than expected, and on tickets without a matching session.

## Changes to the lab

- `agent/server.py`: accept a ticket, start `rpc.gssd`, mount with `krb5p`, refuse a change of agent. It now reads the user
  from a token; it would get the user from the front door instead.
- `infra/data.yaml`: one runtime per type instead of per agent, called with IAM.
- New: front door, ticket service, agent list, directory. The ticket service needs a subnet that reaches Entra's signing
  keys and the directory. The agents' network does not change.
- `ops/handler.py`: Kerberos on the storage, a file user and home per agent, export rules that accept only `krb5p`.

## Build order

1. **Ticket service on this computer**, with test tokens we sign ourselves and the rehearsal's Kerberos server. **Done.**
2. **Container side**, in the same rehearsal: ticket by request, renewal, refusal of a second identity.
3. **Real Entra tokens**: does disabling an agent stop new tokens, and how soon? Do the claims match the table?
4. **Directory**: does constrained delegation work with the directory we choose, and with ONTAP?

Pass gate 2 before step 2: a blocked AgentCore makes the broker useless.

## Open questions

- Whether AWS Managed Microsoft AD lets us set up constrained delegation with protocol transition. We found no answer.
- Microsoft limits platforms like ours to 250 agent identities per blueprint [faq]. More agents need more blueprints.
- Whether AgentCore keeps request bodies in any log, because the ticket travels in one.
- The Entra agent claims are new. Check them against a real token before relying on their values.

[aws]: https://learn.microsoft.com/en-us/entra/agent-id/integrate-aws-agent
[flow]: https://learn.microsoft.com/en-us/entra/agent-id/agent-autonomous-app-oauth-flow
[claims]: https://learn.microsoft.com/en-us/entra/agent-id/agent-token-claims
[kcd]: https://learn.microsoft.com/en-us/windows-server/security/kerberos/kerberos-constrained-delegation-overview
[faq]: https://learn.microsoft.com/en-us/entra/agent-id/faq
