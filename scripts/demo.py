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
    a.add_argument("action", choices=["probe", "append", "read", "wipe"])
    a.add_argument("--volume", default="agent_ws")
    a.add_argument("--workspace", default="demo")
    a.add_argument("--text", default="")
    a.add_argument("--session", help="reuse a session ID; default is a new session")
    s = sub.add_parser("stop", help="stop an AgentCore session")
    s.add_argument("session")
    o = sub.add_parser("ops", help="run an ONTAP operation")
    o.add_argument("action", choices=["configure", "snapshot", "restore", "snapshots"])
    o.add_argument("--volume", default="agent_ws")
    o.add_argument("--snapshot", default="before-rogue-run")
    args = p.parse_args()

    if args.cmd == "ops":
        client = session.client("lambda", config=Config(read_timeout=200, retries={"max_attempts": 0}))
        r = client.invoke(FunctionName=output("storage", "OpsFunctionName"), Payload=json.dumps(
            {"action": args.action, "volume": args.volume, "snapshot": args.snapshot}))
        body, failed = json.loads(r["Payload"].read()), "FunctionError" in r
    else:
        client = session.client("bedrock-agentcore")
        arn = output("runtime", "RuntimeArn")
        if args.cmd == "stop":
            client.stop_runtime_session(agentRuntimeArn=arn, runtimeSessionId=args.session)
            body, failed = {"stopped": args.session}, False
        else:
            sid = args.session or f"demo-{uuid.uuid4()}"
            r = client.invoke_agent_runtime(
                agentRuntimeArn=arn, runtimeSessionId=sid, contentType="application/json",
                payload=json.dumps({"action": args.action, "volume": args.volume,
                                    "workspace": args.workspace, "text": args.text}).encode())
            body = json.loads(r["response"].read())
            failed = "error" in body or "error" in body.get("result", {})
            body = {"session": sid, **body}
    print(json.dumps(body, indent=2))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
