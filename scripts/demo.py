#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3>=1.40"]
# ///
"""Drive the demo: invoke the agent runtime or the ONTAP operations Lambda."""
import argparse
import json
import sys
import uuid

import boto3
from botocore.config import Config

REGION = "us-east-1"
session = boto3.Session(region_name=REGION)


def output(stack, key):
    stacks = session.client("cloudformation").describe_stacks(StackName=f"agentic-fs-{stack}")["Stacks"]
    return next(o["OutputValue"] for o in stacks[0]["Outputs"] if o["OutputKey"] == key)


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
    a.add_argument("--home", help="home volume to open; default is the agent's own")
    s = sub.add_parser("stop", help="stop an AgentCore session")
    s.add_argument("session")
    s.add_argument("--agent", default="platform", choices=["platform", "finance", "marketing"])
    o = sub.add_parser("ops", help="run an ONTAP operation")
    o.add_argument("action", choices=["configure", "snapshot", "restore", "snapshots", "prepare-data", "lock-data", "agent-homes"])
    o.add_argument("--volume", default="agent_ws")
    o.add_argument("--snapshot", default="before-rogue-run")
    args = p.parse_args()

    if args.cmd == "ops":
        client = session.client("lambda", config=Config(read_timeout=200, retries={"max_attempts": 0}))
        event = {"action": args.action, "volume": args.volume, "snapshot": args.snapshot}
        if args.action in ("prepare-data", "lock-data", "agent-homes"):
            event["clients"] = {"finance": output("data", "FinanceCidr"), "marketing": output("data", "MarketingCidr")}
        r = client.invoke(FunctionName=output("storage", "OpsFunctionName"), Payload=json.dumps(event))
        body, failed = json.loads(r["Payload"].read()), "FunctionError" in r
    else:
        client = session.client("bedrock-agentcore", config=Config(read_timeout=620, retries={"max_attempts": 0}))
        role = args.agent
        arn = output("runtime", "RuntimeArn") if role == "platform" else output("data", f"{role.title()}RuntimeArn")
        if args.cmd == "stop":
            client.stop_runtime_session(agentRuntimeArn=arn, runtimeSessionId=args.session)
            body, failed = {"stopped": args.session}, False
        else:
            sid = args.session or f"demo-{uuid.uuid4()}"
            r = client.invoke_agent_runtime(
                agentRuntimeArn=arn, runtimeSessionId=sid, contentType="application/json",
                payload=json.dumps({"action": args.action, "volume": args.volume,
                                    "workspace": args.workspace, "text": args.text,
                                    "claim_uid": args.claim_uid, "home": args.home, "thread": args.thread}).encode())
            body = json.loads(r["response"].read())
            failed = "error" in body or "error" in body.get("result", {})
            body = {"session": sid, **body}
    print(json.dumps(body, indent=2))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
