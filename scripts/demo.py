#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3>=1.40"]
# ///
"""Drive the demo: invoke the agent runtime or the ONTAP operations Lambda."""
import argparse
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3
from botocore.config import Config

REGION = "us-east-1"
session = boto3.Session(region_name=REGION)


def output(stack, key):
    stacks = session.client("cloudformation").describe_stacks(StackName=f"agentic-fs-{stack}")["Stacks"]
    return next(o["OutputValue"] for o in stacks[0]["Outputs"] if o["OutputKey"] == key)


def sign_in(user):
    """Return an access token for a lab user.

    This replaces the sign-in page of a real application: it sets a new random password and uses it at once,
    so no password is stored. It needs administrator rights on the user pool.
    """
    idp, pool, password = session.client("cognito-idp"), output("data", "UserPoolId"), secrets.token_urlsafe(24) + "aA1!"
    idp.admin_set_user_password(UserPoolId=pool, Username=user, Password=password, Permanent=True)
    r = idp.admin_initiate_auth(UserPoolId=pool, ClientId=output("data", "UserPoolClientId"), AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                                AuthParameters={"USERNAME": user, "PASSWORD": password})
    return r["AuthenticationResult"]["AccessToken"]


def call_agent(arn, session_id, token, payload):
    """Agents accept a user's token, not an AWS identity, so this is a plain HTTPS request."""
    url = f"https://bedrock-agentcore.{REGION}.amazonaws.com/runtimes/{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT"
    request = urllib.request.Request(url, json.dumps(payload).encode(), {
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id})
    try:
        with urllib.request.urlopen(request, timeout=620) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode()[:300]}"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("agent", help="run a file action in an AgentCore session")
    a.add_argument("action", choices=["probe", "append", "read", "wipe", "seed", "survey", "search",
                                      "publish", "home", "ask"])
    a.add_argument("--agent", default="platform", choices=["platform", "finance", "marketing"])
    a.add_argument("--claim-uid", type=int, help="user ID the agent claims to be (data actions)")
    a.add_argument("--volume", default="agent_ws")
    a.add_argument("--workspace", default="demo")
    a.add_argument("--text", default="")
    a.add_argument("--session", help="reuse a session ID; default is a new session")
    a.add_argument("--thread", default="main", help="conversation to continue (ask)")
    a.add_argument("--user", help="who asks: fiona or felix (finance), mara (marketing)")
    a.add_argument("--home", help="home volume to open; default is the agent's own")
    s = sub.add_parser("stop", help="stop an AgentCore session")
    s.add_argument("session")
    o = sub.add_parser("ops", help="run an ONTAP operation")
    o.add_argument("action", choices=["secure-root", "configure", "snapshot", "restore", "snapshots", "prepare-data",
                                      "lock-data", "agent-homes", "check-ransomware", "svm-certificate", "purge-deleted"])
    o.add_argument("--volume", default="agent_ws")
    o.add_argument("--snapshot", default="before-rogue-run")
    sub.add_parser("kerberos-check", help="can AgentCore use Kerberos for NFS? Run scripts/deploy.sh kerberos-check first")
    args = p.parse_args()

    if args.cmd == "ops":
        client = session.client("lambda", config=Config(read_timeout=200, retries={"max_attempts": 0}))
        event = {"action": args.action, "volume": args.volume, "snapshot": args.snapshot}
        function = {"snapshot": "Snapshot", "snapshots": "Snapshot", "restore": "Restore", "check-ransomware": "Monitor", "svm-certificate": "Bootstrap",
                    "purge-deleted": "Bootstrap"}.get(args.action, "Ops")
        r = client.invoke(FunctionName=output("storage", f"{function}FunctionName"), Payload=json.dumps(event))
        body, failed = json.loads(r["Payload"].read()), "FunctionError" in r
    elif args.cmd == "kerberos-check":
        client = session.client("bedrock-agentcore", config=Config(read_timeout=180, retries={"max_attempts": 0}))
        r = client.invoke_agent_runtime(agentRuntimeArn=output("kerberos-check", "RuntimeArn"), runtimeSessionId=f"krbcheck-{uuid.uuid4()}",
                                        contentType="application/json", payload=json.dumps({"action": "krbcheck"}).encode())
        body = json.loads(r["response"].read())
        failed = body.get("result", {}).get("result") != "ready"
    else:
        client = session.client("bedrock-agentcore", config=Config(read_timeout=620, retries={"max_attempts": 0}))
        role = getattr(args, "agent", "platform")
        arn = output("runtime", "RuntimeArn") if role == "platform" else output("data", f"{role.title()}RuntimeArn")
        if args.cmd == "stop":
            client.stop_runtime_session(agentRuntimeArn=arn, runtimeSessionId=args.session)
            body, failed = {"stopped": args.session}, False
        else:
            sid = args.session or f"demo-{uuid.uuid4()}"
            payload = {"action": args.action, "volume": args.volume, "workspace": args.workspace, "text": args.text,
                       "claim_uid": args.claim_uid, "home": args.home, "thread": args.thread}
            if role == "platform":
                r = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=sid, contentType="application/json",
                                                payload=json.dumps(payload).encode())
                body = json.loads(r["response"].read())
            else:
                user = args.user or {"finance": "fiona", "marketing": "mara"}[role]
                body = {"user": user, **call_agent(arn, sid, sign_in(user), payload)}
            failed = "error" in body or "result" not in body or "error" in body.get("result", {})
            body = {"session": sid, **body}
    print(json.dumps(body, indent=2))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
