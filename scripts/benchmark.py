#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3>=1.40"]
# ///
"""Measure how fast many agents answer the same questions through files and through MCP."""
import argparse
import json
import resource
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "benchmark"))
import corpus  # noqa: E402

ARMS = ["files", "files_same_tools", "mcp_tuned", "mcp_basic"]
# The MCP server in its own network, with extra delay in milliseconds to imitate distance (tuned) and a basic one.
REMOTE_ARMS = [f"mcp_remote_{kind}_{ms}ms" for kind in ("tuned", "basic") for ms in (0, 20, 80)]
ALL_ARMS = ARMS + REMOTE_ARMS
KINDS = ["lookup", "portfolio", "analysis"]
TEST_PORTFOLIOS = 50  # 50-59 were used to tune prompts and tools, so they are not measured
MCP_SERVERS = 20
aws = boto3.Session(region_name="us-east-1")


def output(stack, key):
    found = aws.client("cloudformation").describe_stacks(StackName=f"agentic-fs-{stack}")["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in found if o["OutputKey"] == key)


def split(arm):
    """mcp_remote_tuned_20ms -> the path that the agent knows, and the delay."""
    return (arm.rsplit("_", 1)[0], int(arm.rsplit("_", 1)[1][:-2])) if arm in REMOTE_ARMS else (arm, None)


distance = None


def set_distance(ms):
    """Delay every reply of the separate MCP servers. Their own access to storage is not delayed."""
    global distance
    if ms is None or ms == distance:
        return
    script = ["set -e", "d=$(ip -o -4 route show to default | awk '{print $5}' | head -1)", "tc qdisc del dev $d root 2>/dev/null || true"]
    if ms:
        script += ["tc qdisc add dev $d root handle 1: prio bands 4", f"tc qdisc add dev $d parent 1:4 handle 40: netem delay {ms}ms limit 200000",
                   "tc filter add dev $d parent 1: protocol ip u32 match ip sport 8443 0xffff flowid 1:4"]
    script.append("tc qdisc show dev $d | head -3")
    group = aws.client("autoscaling").describe_auto_scaling_groups(AutoScalingGroupNames=[output("mcp-remote", "GroupName")])
    ids = [i["InstanceId"] for i in group["AutoScalingGroups"][0]["Instances"]]
    ssm = aws.client("ssm")
    command = ssm.send_command(InstanceIds=ids, DocumentName="AWS-RunShellScript", Parameters={"commands": script})["Command"]["CommandId"]
    for i in ids:
        for _ in range(60):
            time.sleep(1)
            try:
                r = ssm.get_command_invocation(CommandId=command, InstanceId=i)
            except ssm.exceptions.InvocationDoesNotExist:
                continue
            if r["Status"] not in ("Pending", "InProgress", "Delayed"):
                break
        if r["Status"] != "Success":
            raise SystemExit(f"could not set the delay: {r['StandardErrorContent']}")
    distance = ms


class Agents:
    def __init__(self, count):
        self.count, self.arn = count, output("benchmark", "AgentRuntimeArn")
        run = uuid.uuid4().hex
        self.sessions = [f"bench-agent-{run}-{i:04}" for i in range(count)]
        self.servers = [f"bench-mcp-{run}-{i:04}" for i in range(MCP_SERVERS)]
        self.client = aws.client("bedrock-agentcore", config=Config(
            max_pool_connections=count + 10, connect_timeout=20, read_timeout=400, retries={"max_attempts": 0}))
        self.pool = ThreadPoolExecutor(count)

    def call(self, i, **payload):
        start = time.monotonic()
        try:
            r = self.client.invoke_agent_runtime(agentRuntimeArn=self.arn, runtimeSessionId=self.sessions[i],
                                                 contentType="application/json", payload=json.dumps(payload).encode())
            body = json.loads(r["response"].read())
        except Exception as e:  # noqa: BLE001 - count every failure
            body = {"error": f"{type(e).__name__}: {e}"}
        return {**body, "client_seconds": round(time.monotonic() - start, 3)}

    def start(self):
        """Start agents and MCP servers before the clock runs. AWS allows 25 new sessions a second."""
        def prepare(i):
            time.sleep(i / 15)
            for _ in range(4):
                r = self.call(i, action="prepare")
                if "result" in r:
                    return r
                time.sleep(3)
            return r
        ready = list(self.pool.map(prepare, range(self.count)))
        failed = [r["error"] for r in ready if "error" in r]
        if failed:
            raise SystemExit(f"{len(failed)} agents did not start: {failed[0]}")

        def warm_server(i):
            for _ in range(4):  # AWS can answer "session operation in progress, please retry"
                r = self.call(i % self.count, action="tool_latency", arm="mcp_tuned", portfolio="p55", server_session=self.servers[i])
                if "result" in r:
                    return r
                time.sleep(3)
            return r
        warm = list(self.pool.map(warm_server, range(MCP_SERVERS)))
        failed = [r["error"] for r in warm if "error" in r]
        if failed:
            raise SystemExit(f"{len(failed)} MCP servers did not start: {failed[0]}")
        # One question that is not measured, so that no path pays for the first connection to the model.
        q = corpus.question("lookup", 55, 0)
        first = list(self.pool.map(lambda i: self.call(i, action="ask", arm="files_same_tools", portfolio="p55", text=q["text"]),
                                   range(self.count)))
        clients = {r["result"]["client"] for r in ready}
        if len(clients) < self.count or not all(r["result"]["ready"] for r in ready):
            raise SystemExit(f"{self.count} agents have only {len(clients)} storage connections of their own")
        return {"mount_seconds": [r["result"]["mount_seconds"] for r in ready],
                "warm_up_failures": sum("error" in r for r in first)}

    def together(self, job):
        """Run one job per user, all released at the same moment."""
        gate = threading.Barrier(self.count)

        def one(u):
            gate.wait()
            return job(u)
        return list(self.pool.map(one, range(self.count)))


def percentile(values, p):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(p / 100 * len(values)))], 3) if values else None


def measure(agents, arm, shift):
    def user(u):
        portfolio, kind = u % TEST_PORTFOLIOS, KINDS[(u + u // TEST_PORTFOLIOS) % 3]
        q = corpus.question(kind, portfolio, u // 3)
        # Another session per path, so that no path profits from files an agent has already read.
        r = agents.call((u + shift) % agents.count, action="ask", arm=split(arm)[0], portfolio=f"p{portfolio:02}", text=q["text"],
                        server_session=agents.servers[u % MCP_SERVERS])
        result = r.get("result")
        return {"user": u, "arm": arm, "kind": kind, "portfolio": portfolio, "client_seconds": r["client_seconds"],
                "error": r.get("error"), "correct": bool(result) and corpus.correct(kind, result["answer"], q["expect"]),
                **(result or {})}
    set_distance(split(arm)[1])
    return agents.together(user)


def data_path(agents, arm, shift, repeat=5):
    """The same search without a model, from all agents at the same moment."""
    set_distance(split(arm)[1])
    return agents.together(lambda u: {"arm": arm, **agents.call(
        (u + shift) % agents.count, action="tool_latency", arm=split(arm)[0], portfolio=f"p{u % TEST_PORTFOLIOS:02}", repeat=repeat,
        server_session=agents.servers[u % MCP_SERVERS])})


def report(rows):
    print(f"{'question':10}{'path':24}{'n':>5}{'failed':>7}{'correct':>8}{'p50 s':>7}{'p95 s':>7}{'model':>7}{'tools':>7}"
          f"{'tok in':>8}{'tok out':>8}{'retries':>8}{'throttled':>10}")
    for kind in KINDS + ["all"]:
        for arm in ALL_ARMS:
            some = [r for r in rows if r["arm"] == arm and kind in (r["kind"], "all")]
            ok = [r for r in some if not r["error"]]
            if not ok:
                continue

            def mid(key):
                return statistics.median(r[key] for r in ok)

            def mean(key):
                return statistics.mean(r[key] for r in ok)
            print(f"{kind:10}{arm:24}{len(some):5}{len(some) - len(ok):7}{sum(r['correct'] for r in some) / len(some):8.0%}"
                  f"{mid('seconds'):7.2f}{percentile([r['seconds'] for r in ok], 95):7.2f}{mid('model_seconds'):7.2f}{mid('tool_seconds'):7.3f}"
                  f"{mean('model_calls'):6.1f}{mean('input_tokens'):8.0f}{mean('output_tokens'):8.0f}{sum(r['retries'] for r in ok):8}{sum(r.get('throttled', 0) for r in ok):10}")


def write_details(files, folder):
    """Every measurement as CSV, and a table of percentiles, so that others can check the numbers."""
    folder.mkdir(parents=True, exist_ok=True)
    answers, searches, summary = [], [], []
    for run, f in enumerate(files, 1):
        data = json.loads(f.read_text())
        for r in data["answers"]:
            answers.append({"agents": data["agents"], "run": run, **{k: r.get(k) for k in (
                "round", "arm", "kind", "portfolio", "user", "correct", "seconds", "connect_seconds", "model_seconds", "tool_seconds",
                "client_seconds", "model_calls", "input_tokens", "output_tokens", "retries", "throttled")},
                "tool_calls": len(r.get("tool_calls") or []), "error": (r["error"] or "")[:80]})
        for n, r in enumerate(data["data_path"]):
            for i, seconds in enumerate(r.get("result", {}).get("all", [None])):
                searches.append({"agents": data["agents"], "run": run, "arm": r["arm"], "sample": n, "search": i + 1,
                                 "seconds": seconds, "error": r.get("error", "")[:80]})

    def add(measure, agents, arm, kind, rows, key):
        values = [r[key] for r in rows if r[key] is not None]
        if values:
            summary.append({"measure": measure, "agents": agents, "path": arm, "question": kind, "samples": len(rows),
                            "failed": len(rows) - len(values), **{f"p{p}": percentile(values, p) for p in (50, 90, 95, 99)},
                            "max": max(values), "mean": round(statistics.mean(values), 3)})
    for agents in sorted({r["agents"] for r in answers + searches}):
        for arm in ALL_ARMS:
            for kind in KINDS + ["all"]:
                rows = [r for r in answers if r["agents"] == agents and r["arm"] == arm and kind in (r["kind"], "all")]
                for key in ("seconds", "model_seconds", "tool_seconds", "input_tokens", "output_tokens"):
                    add(key, agents, arm, kind, rows, key)
            for kind, first in (("first", True), ("repeat", False)):
                add("search_seconds", agents, arm, kind, [r for r in searches if r["agents"] == agents and r["arm"] == arm
                                                          and (r["search"] == 1) == first], "seconds")
    import csv
    for name, rows in (("answers", answers), ("searches", searches), ("percentiles", summary)):
        with open(folder / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows(rows)
        print(folder / f"{name}.csv", len(rows), "rows")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="create the contracts, then make the volume read-only")
    r = sub.add_parser("run")
    r.add_argument("--agents", type=int, default=300)
    r.add_argument("--rounds", type=int, default=1)
    r.add_argument("--repeat", type=int, default=5, help="searches per agent in the data path test")
    r.add_argument("--skip-model", action="store_true", help="measure only the data path")
    r.add_argument("--arms", nargs="+", choices=ALL_ARMS, default=ARMS)
    r.add_argument("--search-arms", nargs="+", choices=ALL_ARMS, default=["files", "mcp_tuned"], help="paths in the data path test")
    r.add_argument("--out", type=Path, required=True)
    sub.add_parser("open-remote", help="let the separate MCP server read the contracts")
    s = sub.add_parser("report")
    s.add_argument("files", type=Path, nargs="+")
    d = sub.add_parser("details", help="write every measurement and the percentiles as CSV files")
    d.add_argument("files", type=Path, nargs="+")
    d.add_argument("--folder", type=Path, default=ROOT / "docs/benchmark")
    args = p.parse_args()

    if args.cmd in ("seed", "open-remote"):
        lam = aws.client("lambda", config=Config(read_timeout=200, retries={"max_attempts": 0}))

        def ops(action):
            r = lam.invoke(FunctionName=output("storage", "OpsFunctionName"), Payload=json.dumps(
                {"action": action, "volume": "contract_docs"}))
            body = json.loads(r["Payload"].read())
            if "FunctionError" in r:
                raise SystemExit(json.dumps(body, indent=2))
            print(body)
        if args.cmd == "seed":
            ops("benchmark-open")
            print(Agents(1).call(0, action="seed"))
        ops("benchmark-lock")
        return
    if args.cmd == "details":
        write_details(args.files, args.folder)
        return
    if args.cmd == "report":
        report([row for f in args.files for row in json.loads(f.read_text())["answers"]])
        return

    resource.setrlimit(resource.RLIMIT_NOFILE, (4096, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    agents = Agents(args.agents)
    out = {"agents": args.agents, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "answers": [], "data_path": []}
    out |= agents.start()
    print(f"{args.agents} agents and {MCP_SERVERS} MCP servers are ready; warm-up failures: {out['warm_up_failures']}", flush=True)
    shift = 0
    for arm in args.search_arms + args.search_arms[::-1]:
        shift += 7
        rows = data_path(agents, arm, shift, args.repeat)
        good = [r["result"] for r in rows if "result" in r]
        print(f"data path {arm:22} failed {len(rows) - len(good)}  first p50 {percentile([g['first'] for g in good], 50)}"
              f" p95 {percentile([g['first'] for g in good], 95)}  repeat p50 {percentile([g['median'] for g in good], 50)}"
              f" p95 {percentile([g['median'] for g in good], 95)}  throttled {sum(g['throttled'] for g in good)}", flush=True)
        out["data_path"] += rows
    if not args.skip_model:
        for n in range(args.rounds):
            for arm in args.arms if n % 2 == 0 else args.arms[::-1]:
                shift += 7
                start = time.monotonic()
                rows = measure(agents, arm, shift)
                out["answers"] += [{**r, "round": n} for r in rows]
                print(f"round {n + 1} {arm}: {sum(not r['error'] for r in rows)} answers in {time.monotonic() - start:.0f} s", flush=True)
                args.out.write_text(json.dumps(out))
                time.sleep(15)
        report(out["answers"])
        print("errors:", {r["error"][:160] for r in out["answers"] if r["error"]} or "none")
    args.out.write_text(json.dumps(out))


if __name__ == "__main__":
    main()
