"""Attack the ticket service. Run: uv run --with-requirements broker/requirements.txt python -m unittest discover broker

Each attack changes one thing in a request that would otherwise succeed, and must be refused for the expected reason.
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

import jwt
from cryptography.hazmat.primitives import serialization

import fake_entra as entra
import ticket_service as service

NOW = 1_800_000_000
OTHER = "99999999-9999-9999-9999-999999999999"
SESSION = {"session": "session-0123456789-0123456789-0123456789"}
SETTINGS = service.Settings(tenant=entra.TENANT, audience=entra.AUDIENCE, service="nfs/files.lab.test", realm="LAB.TEST")
KEY, ATTACKER = entra.new_key(), entra.new_key()
KEYS = {"key-1": KEY.public_key()}


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def cache(holder="fin-a", tickets=(("fin-a", "nfs/files.lab.test"),), ends=NOW + 3600, realm="LAB.TEST"):
    """Build a Kerberos credential cache."""
    def block(b):
        return struct.pack(">I", len(b)) + b

    def principal(name):
        parts = name.split("/")
        return struct.pack(">II", 1, len(parts)) + block(realm.encode()) + b"".join(block(p.encode()) for p in parts)
    out = struct.pack(">HH", 0x0504, 0) + principal(holder)
    for client, server in tickets:
        out += principal(client) + principal(server) + struct.pack(">H", 18) + block(b"k" * 32)
        out += struct.pack(">IIIIBIII", NOW, NOW, ends, 0, 0, 0, 0, 0) + block(b"ticket") + block(b"")
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.asked = []

    def kerberos(self, account, _settings):
        self.asked.append(account)
        return cache(account, ((account, "nfs/files.lab.test"),))

    def issue(self, token=None, request=SESSION, rows=None, get=None, now=NOW, **changes):
        token = entra.sign(entra.claims(now=NOW, **changes), KEY) if token is None else token
        return service.issue(token, request, SETTINGS, KEYS, entra.rows() if rows is None else rows, get or self.kerberos, now)

    def refused(self, reason, **how):
        with self.assertRaisesRegex(service.Refused, reason):
            self.issue(**how)
        self.assertEqual(self.asked, [], "Kerberos was asked although the request was refused")


class Works(Base):
    def test_each_agent_gets_its_own_ticket(self):
        for agent in entra.AGENTS:
            row, data, ends, _ = self.issue(token=entra.sign(entra.claims(agent, NOW), KEY))
            self.assertEqual((row["account"], ends), (agent, NOW + 3600))
            self.assertEqual(service.read_tickets(data)[0], f"{agent}@LAB.TEST")

    def test_limits_of_time(self):
        self.issue(now=NOW + 300)
        self.issue(now=NOW - 60)


class ForgedTokens(Base):
    def test_signed_by_someone_else(self):
        self.refused("InvalidSignature", token=entra.sign(entra.claims(now=NOW), ATTACKER))

    def test_unknown_key(self):
        self.refused("unknown key", token=entra.sign(entra.claims(now=NOW), ATTACKER, kid="key-2"))

    def test_no_key_named(self):
        self.refused("unknown key", token=jwt.encode(entra.claims(now=NOW), KEY, algorithm="RS256"))

    def test_unsigned(self):
        head = b64(json.dumps({"alg": "none", "kid": "key-1"}).encode())
        self.refused("not RS256", token=(head + b"." + b64(json.dumps(entra.claims(now=NOW)).encode()) + b".").decode())

    def test_public_key_used_as_a_password(self):
        public = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        text = b64(json.dumps({"alg": "HS256", "kid": "key-1"}).encode()) + b"." + b64(json.dumps(entra.claims(now=NOW)).encode())
        self.refused("not RS256", token=(text + b"." + b64(hmac.new(public, text, hashlib.sha256).digest())).decode())

    def test_changed_after_signing(self):
        head, _, signature = entra.sign(entra.claims("fin-b", NOW), KEY).split(".")
        body = b64(json.dumps(entra.claims("fin-a", NOW)).encode()).decode()
        self.refused("InvalidSignature", token=f"{head}.{body}.{signature}")

    def test_rubbish(self):
        for token in ("", "a", "a.b.c", "..", "\x00", "é.é.é"):
            self.refused("not valid|not RS256", token=token)
        self.refused("too large", token="a" * 20000)


class TokensForSomethingElse(Base):
    def test_audience(self):
        self.refused("InvalidAudience", aud=OTHER)
        self.refused("InvalidAudience", aud=[OTHER, entra.AUDIENCE])  # one that also opens something else

    def test_issuer(self):
        self.refused("InvalidIssuer", iss=f"https://login.microsoftonline.com/{OTHER}/v2.0")
        self.refused("InvalidIssuer", iss=f"https://sts.windows.net/{entra.TENANT}/")
        self.refused("InvalidIssuer", iss=f"https://login.microsoftonline.com/{entra.TENANT}/v2.0.evil.test")

    def test_tenant(self):
        self.refused("another tenant", tid=OTHER)
        self.refused("another tenant", tid=None)

    def test_role(self):
        for roles in (None, [], ["Files.Read"], "Files.Ticket", ["files.ticket"], {"Files.Ticket": 1}):
            self.refused("was not granted", roles=roles)


class Time(Base):
    def test_expired(self):
        self.refused("expired", exp=NOW)

    def test_old_but_not_expired(self):
        self.refused("too old", now=NOW + 301)

    def test_from_the_future(self):
        self.refused("future", nbf=NOW + 61)
        self.refused("future", iat=NOW + 61)

    def test_strange_times(self):
        for value in ("1800000000", True, 1.8e9, [NOW]):
            for name in ("iat", "nbf", "exp"):
                self.refused("not a whole number|token not valid", **{name: value})

    def test_missing(self):
        for name in ("iat", "nbf", "exp", "aud", "iss"):
            self.refused("MissingRequiredClaim|InvalidIssuer|InvalidAudience", **{name: None})


class NotAnAgent(Base):
    def test_person(self):
        self.refused("token of a user", idtyp="user")
        self.refused("token of a user", idtyp=None)
        self.refused("token of a user", scp="Files.Ticket")

    def test_agent_user_account_or_ordinary_app(self):
        for value in ("13", "3 9", "", None, 11, ["11"]):
            self.refused("subject is not an agent", xms_sub_fct=value)
            self.refused("actor is not an agent", xms_act_fct=value)

    def test_number_that_contains_eleven(self):
        for value in ("110", "3 211", "1 1", "3,9,11"):
            self.refused("not an agent", xms_act_fct=value)
            self.refused("not an agent", xms_sub_fct=value)


class AgentList(Base):
    def test_unknown_agent(self):
        self.refused("0 rows", oid=OTHER)
        self.refused("0 rows", rows=[])

    def test_no_usable_object_id(self):
        for value in (None, "", "fin-a", 7, entra.AGENTS["fin-a"] + "\n"):
            self.refused("no object ID", oid=value)

    def change(self, **values):
        rows = entra.rows()
        rows[0].update(values)
        return rows

    def test_status(self):
        for status in ("disabled", "", None, "ACTIVE", True):
            self.refused("not active", rows=self.change(status=status))

    def test_two_rows(self):
        self.refused("2 rows", rows=entra.rows() + entra.rows()[:1])

    def test_two_agents_with_one_account(self):
        self.refused("share one account", rows=self.change(account="fin-b"))

    def test_other_type(self):
        self.refused("blueprint differs", xms_par_app_azp=OTHER)
        self.refused("blueprint differs", xms_par_app_azp=None)
        self.refused("blueprint differs", xms_par_app_azp=None, rows=self.change(blueprint=None))

    def test_account_that_is_an_option_or_path(self):
        for account in ("-c", "../fin-b", "fin-b@LAB.TEST", "fin a", "", None, "fin-a\n"):
            self.refused("account name", rows=self.change(account=account))


class Requests(Base):
    def test_asking_for_more(self):
        for extra in ({"agent": "fin-b"}, {"lifetime": 86400}, {"service": "krbtgt/LAB.TEST"}):
            self.refused("session ID only", request={**SESSION, **extra})

    def test_strange_requests(self):
        for request in ({}, [], None, "session"):
            self.refused("session ID only", request=request)
        for session in ("short", "a" * 257, "a" * 40 + "\n", None, 7):
            self.refused("session ID is not valid", request={"session": session})


class WrongTickets(Base):
    """The Kerberos side goes wrong. This must not become a ticket either."""

    def unusable(self, data, reason):
        with self.assertRaisesRegex(service.Unavailable, reason):
            self.issue(get=lambda *_: data)

    def test_ticket_of_another_agent(self):
        self.unusable(cache("fin-b", (("fin-b", "nfs/files.lab.test"),)), "another ticket")
        self.unusable(cache("fin-a", (("fin-b", "nfs/files.lab.test"),)), "another ticket")
        self.unusable(cache("fin-b", (("fin-a", "nfs/files.lab.test"),)), "another ticket")
        self.unusable(cache(realm="EVIL.TEST"), "another ticket")

    def test_ticket_for_more_than_files(self):
        self.unusable(cache(tickets=(("fin-a", "krbtgt/LAB.TEST"),)), "another ticket")
        self.unusable(cache(tickets=(("fin-a", "nfs/files.lab.test"), ("fin-a", "krbtgt/LAB.TEST"))), "another ticket")
        self.unusable(cache(tickets=()), "another ticket")

    def test_end_time(self):
        self.unusable(cache(ends=NOW + 86400), "end time")
        self.unusable(cache(ends=NOW), "end time")

    def test_unreadable(self):
        whole = cache()
        for data in (b"", b"rubbish", *(whole[:n] for n in range(len(whole)))):
            self.unusable(data, "cannot be read|another ticket")
        self.unusable(whole[:-4] + struct.pack(">I", 99), "cut off")
        self.unusable(b"\x05\x03" + whole[2:], "unknown format")


class Kinit(Base):
    """The program that asks the Kerberos server, replaced by a script."""

    def run_with(self, script, reason, error=service.Unavailable):
        with tempfile.TemporaryDirectory() as folder:
            if script is not None:
                with open(f"{folder}/kinit", "w") as f:
                    f.write("#!/bin/sh\n" + script)
                os.chmod(f"{folder}/kinit", 0o755)
            with mock.patch.dict(os.environ, {"PATH": folder}), self.assertRaisesRegex(error, reason):
                self.issue(get=service.ticket_from_key)

    def test_disabled_account_is_a_refusal(self):
        self.run_with("echo \"kinit: Client's credentials have been revoked\" >&2; exit 1", "disabled", service.Refused)

    def test_no_answer_is_not_a_refusal(self):
        self.run_with("echo 'Cannot contact any KDC' >&2; exit 1", "Cannot contact")
        self.run_with(None, "FileNotFound")

    def test_success_without_a_ticket(self):
        with self.assertRaises(FileNotFoundError):  # the server turns any such fault into "failed"
            self.run_with("exit 0", "")


if __name__ == "__main__":
    unittest.main()
