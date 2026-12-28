"""Turn an agent's Entra token into a Kerberos ticket for the file server. Design: docs/ticket-broker.md.

Who may call this service is not decided here: on AWS that is IAM, for the front door's role only.
Everything that decides which ticket is returned comes from the signed token, the agent list and the settings.
"""
import json
import os
import re
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass

import jwt

AGENT_IDENTITY = "11"  # value of xms_act_fct and xms_sub_fct for an agent; 13 is an agent's user account
CLOCK_SKEW = 60
MAX_TOKEN = 16 * 1024
SESSION = re.compile(r"[A-Za-z0-9_-]{33,256}")  # the form that AgentCore requires
ACCOUNT = re.compile(r"[a-z][a-z0-9-]{0,30}")
GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class Refused(Exception):
    """The answer is no. The reason goes to the log, never to the caller."""


class Unavailable(Exception):
    """No answer is possible now. The front door may try again while the current ticket lasts."""


@dataclass(frozen=True)
class Settings:
    tenant: str
    audience: str
    service: str  # the file server, such as nfs/files.lab.test
    realm: str
    role: str = "Files.Ticket"
    max_token_age: int = 300
    ticket_lifetime: int = 3600


@dataclass(frozen=True)
class Ticket:
    client: str
    server: str
    ends: int


# ------------------------------------------------------------------ the token

def verified_claims(token, settings, keys, now):
    """Return the claims of a token that Entra issued for this service. `keys` maps a key ID to a public key."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN:
        raise Refused("no token, or too large")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":  # never let the token choose how it is checked
            raise Refused("algorithm is not RS256")
        key = keys.get(header.get("kid"))
        if key is None:
            raise Refused("signed with an unknown key")
        # The times are checked below, against one clock that tests can set.
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=settings.audience,
                            issuer=f"https://login.microsoftonline.com/{settings.tenant}/v2.0",
                            options={"require": ["exp", "nbf", "iat", "aud", "iss"], "strict_aud": True,
                                     "verify_exp": False, "verify_nbf": False, "verify_iat": False})
    except jwt.PyJWTError as e:
        raise Refused(f"token not valid: {type(e).__name__}") from None
    times = [claims[name] for name in ("iat", "nbf", "exp")]
    if any(type(t) is not int for t in times):
        raise Refused("a time in the token is not a whole number")
    issued, starts, ends = times
    if ends <= now:
        raise Refused("token has expired")
    if starts > now + CLOCK_SKEW or issued > now + CLOCK_SKEW:
        raise Refused("token is from the future")
    if now - issued > settings.max_token_age:
        raise Refused("token is too old: request a new one from Entra for every ticket")
    return claims


def values(claim):
    """Entra writes several values as text, separated by spaces. Compare whole values: 110 is not 11."""
    return claim.split() if isinstance(claim, str) else []


def check_agent(claims, settings):
    """Accept only an agent that acts for itself and was given the right to get tickets."""
    if claims.get("tid") != settings.tenant:
        raise Refused("another tenant")
    if claims.get("idtyp") != "app" or claims.get("scp") not in (None, "", "/"):
        raise Refused("token of a user, or on behalf of one")
    if AGENT_IDENTITY not in values(claims.get("xms_act_fct")):
        raise Refused("the actor is not an agent identity")
    if AGENT_IDENTITY not in values(claims.get("xms_sub_fct")):
        raise Refused("the subject is not an agent identity")
    roles = claims.get("roles")
    if not isinstance(roles, list) or settings.role not in roles:
        raise Refused(f"role {settings.role} was not granted")


def find_agent(claims, rows):
    """Return the one active row of this agent."""
    oid = claims.get("oid")
    if not isinstance(oid, str) or not GUID.fullmatch(oid):
        raise Refused("no object ID")
    found = [r for r in rows if r.get("oid") == oid]
    if len(found) != 1:
        raise Refused(f"{len(found)} rows for this agent, expected 1")
    row = found[0]
    if row.get("status") != "active":
        raise Refused("agent is not active")
    # An extra check, not the basis of the decision: Microsoft advises against that for this claim.
    if not row.get("blueprint") or claims.get("xms_par_app_azp") != row["blueprint"]:
        raise Refused("blueprint differs from the agent list")
    account = row.get("account")
    if not isinstance(account, str) or not ACCOUNT.fullmatch(account):
        raise Refused("account name in the agent list is not valid")
    if sum(r.get("account") == account for r in rows) != 1:
        raise Refused("two agents share one account")
    return row


# ------------------------------------------------------------------ the ticket

def read_tickets(data):
    """Read a Kerberos credential cache (file format 4): who holds it, and which tickets are in it."""
    at = 0

    def take(form):
        nonlocal at
        size = struct.calcsize(form)
        if at + size > len(data):
            raise ValueError("cut off")
        value = struct.unpack_from(form, data, at)[0]
        at += size
        return value

    def block():
        nonlocal at
        size = take(">I")
        if at + size > len(data):
            raise ValueError("cut off")
        at += size
        return data[at - size:at]

    def principal():
        take(">I")
        count, realm = take(">I"), block().decode()
        return "/".join(block().decode() for _ in range(count)) + "@" + realm

    if take(">H") != 0x0504:
        raise ValueError("unknown format")
    header = take(">H")
    at += header
    holder, tickets = principal(), []
    while at < len(data):
        client, server = principal(), principal()
        take(">H"), block()  # the session key
        _, _, ends, _ = (take(">I") for _ in range(4))
        take(">B"), take(">I")
        for _ in range(2):  # addresses and authorisation data
            for _ in range(take(">I")):
                take(">H"), block()
        block(), block()
        if not server.endswith("@X-CACHECONF:"):  # settings of the library, not tickets
            tickets.append(Ticket(client, server, ends))
    return holder, tickets


def check_ticket(data, account, settings, now):
    """Look at what came back before handing it over: one ticket, of this agent, for the file server only."""
    try:
        holder, tickets = read_tickets(data)
    except (ValueError, struct.error) as e:
        raise Unavailable(f"the ticket cannot be read: {e}") from None
    client, server = f"{account}@{settings.realm}", f"{settings.service}@{settings.realm}"
    if holder != client or [(t.client, t.server) for t in tickets] != [(client, server)]:
        raise Unavailable("the Kerberos server returned another ticket than requested")
    if not now < tickets[0].ends <= now + settings.ticket_lifetime + CLOCK_SKEW:
        raise Unavailable("the ticket has a wrong end time")
    return tickets[0].ends


def ticket_from_key(account, settings, key_folder="/keys"):
    """Get a ticket with the agent's own key. This is the fallback in the design; delegation would replace it."""
    with tempfile.TemporaryDirectory() as folder:  # new for each request, so no earlier ticket can be returned
        cache = os.path.join(folder, "ticket")
        command = ["kinit", "-S", settings.service, "-k", "-t", os.path.join(key_folder, account),
                   "-l", f"{settings.ticket_lifetime}s", "-c", f"FILE:{cache}", f"{account}@{settings.realm}"]
        try:
            r = subprocess.run(command, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unavailable(f"kinit: {type(e).__name__}") from None
        if r.returncode:
            message = r.stderr.strip()[-200:]
            if "revoked" in message:  # how Kerberos reports a disabled account
                raise Refused("the directory account is disabled")
            raise Unavailable(f"kinit: {message}")
        with open(cache, "rb") as f:
            return f.read()


# ------------------------------------------------------------------ together

def issue(token, request, settings, keys, rows, get_ticket, now=None):
    """Return (row, ticket, end time, token ID) or raise Refused or Unavailable."""
    now = int(time.time()) if now is None else now
    if not isinstance(request, dict) or set(request) != {"session"}:  # nothing else can influence the answer
        raise Refused("the request may contain a session ID only")
    if not isinstance(request["session"], str) or not SESSION.fullmatch(request["session"]):
        raise Refused("session ID is not valid")
    claims = verified_claims(token, settings, keys, now)
    check_agent(claims, settings)
    row = find_agent(claims, rows)
    data = get_ticket(row["account"], settings)
    return row, data, check_ticket(data, row["account"], settings, now), claims.get("uti")


def log(result, **fields):
    """One line of JSON, so that text from a request cannot forge a second line."""
    print(json.dumps({"ticket": result, **fields}), flush=True)
