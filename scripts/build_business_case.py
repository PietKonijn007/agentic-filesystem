#!/usr/bin/env python3
"""Build docs/business-case.html from the measurements in docs/benchmark. Print it with scripts/build_pdf.sh business-case."""
import csv
import json
import math
import random
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs/benchmark"
PATHS = {"files": "Direct files", "files_same_tools": "Direct files, no commands",
         "mcp_remote_tuned_0ms": "MCP tuned", "mcp_remote_tuned_20ms": "MCP tuned, 20 ms away", "mcp_remote_tuned_80ms": "MCP tuned, 80 ms away",
         "mcp_remote_basic_0ms": "MCP basic", "mcp_remote_basic_20ms": "MCP basic, 20 ms away", "mcp_remote_basic_80ms": "MCP basic, 80 ms away",
         "mcp_tuned": "MCP tuned, on AgentCore", "mcp_basic": "MCP basic, on AgentCore"}
KINDS = {"lookup": "Lookup", "portfolio": "List", "analysis": "Calculation"}
MAIN = ["files", "mcp_remote_tuned_0ms", "mcp_remote_basic_0ms"]
COLOR = {"files": "var(--files)", "mcp_remote_tuned_0ms": "var(--tuned)", "mcp_remote_basic_0ms": "var(--basic)", "files_same_tools": "var(--grey)"}


def rows(path):
    with open(DATA / path, newline="") as f:
        return list(csv.DictReader(f))


def percentile(values, p):  # the same method as scripts/benchmark.py
    values = sorted(values)
    return values[min(len(values) - 1, int(p / 100 * len(values)))]


def number(value, digits):
    return f"{float(value):,.{digits}f}"


def table(head, body, cls="", names=1):
    """The first `names` cells of a row are names, the rest are numbers."""
    th = "".join(f'<th{"" if i < names else " class=n"}>{h}</th>' for i, h in enumerate(head))
    tr = "".join("<tr>" + "".join(f'<td{" class=name" if i < names else " class=n"}>{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in body)
    return f'<div class="scroll"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


answers = rows("answers.csv")
summary = {(r["measure"], int(r["agents"]), r["path"], r["question"]): r for r in rows("percentiles.csv")}
P = ("p50", "p90", "p95", "p99")


def some(agents, arm, kind=None):
    return [r for r in answers if int(r["agents"]) == agents and r["arm"] == arm and kind in (None, r["kind"])]


def right(rs):
    return sum(r["correct"] == "True" for r in rs)


def wilson(k, n):
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return 100 * (mid - half) / (1 + z * z / n), 100 * (mid + half) / (1 + z * z / n)


def ranges(kind, other, base="files"):
    """95% ranges for `base` minus `other` at 300 agents. Resamples whole portfolios, since questions on one portfolio are alike."""
    rng, by = random.Random(1), {}
    for arm in (base, other):
        for r in some(300, arm, kind):
            by.setdefault(r["portfolio"], {}).setdefault(arm, []).append((r["correct"] == "True", float(r["seconds"])))
    names, out = sorted(by), {"correct": [], 50: [], 95: [], 99: []}
    for _ in range(2000):
        pick = rng.choices(names, k=len(names))
        a, b = ([x for n in pick for x in by[n][arm]] for arm in (base, other))
        out["correct"].append(100 * (statistics.mean(x[0] for x in a) - statistics.mean(x[0] for x in b)))
        for p in (50, 95, 99):
            out[p].append(percentile([x[1] for x in a], p) - percentile([x[1] for x in b], p))
    return {k: (sorted(v)[50], sorted(v)[1949]) for k, v in out.items()}


def bars():
    out = []
    for arm in ("files", "mcp_remote_tuned_0ms", "mcp_remote_basic_0ms", "files_same_tools"):
        rs = some(300, arm, "analysis")
        share, (low, high) = 100 * right(rs) / len(rs), wilson(right(rs), len(rs))
        out.append(f'<div class="bar" title="{right(rs)} of {len(rs)} correct; 95% range {low:.0f} to {high:.0f}%"><span>{PATHS[arm]}</span>'
                   f'<div><i style="width:{share:.1f}%;background:{COLOR[arm]}"></i><u style="left:{low:.1f}%;width:{high - low:.1f}%"></u></div><b>{share:.0f}%</b></div>')
    return "".join(out)


def panel(kind):
    x, top, w, h, most = [70, 155, 240, 325], 14, 350, 200, 32

    def y(v):
        return top + h - v / most * h
    grid = "".join(f'<path d="M40 {y(v)}H{w}" stroke="var(--line)"/><text x="32" y="{y(v) + 4}" text-anchor="end">{v}</text>' for v in (0, 10, 20, 30))
    grid += "".join(f'<text x="{a}" y="{top + h + 22}" text-anchor="middle">{p}</text>' for a, p in zip(x, P))
    for arm in reversed(MAIN):
        v = [float(summary["seconds", 300, arm, kind][p]) for p in P]
        grid += f'<polyline points="{" ".join(f"{a},{y(b):.1f}" for a, b in zip(x, v))}" fill="none" stroke="{COLOR[arm]}" stroke-width="2"/>'
        grid += "".join(f'<circle cx="{a}" cy="{y(b):.1f}" r="4.5" fill="{COLOR[arm]}" stroke="var(--bg)" stroke-width="2"><title>{PATHS[arm]}, {p}: {b:.1f} s</title></circle>' for a, b, p in zip(x, v, P))
    return f'<figure><figcaption><b>{KINDS[kind]}</b></figcaption><svg viewBox="0 0 360 240" role="img" aria-label="Seconds to answer at p50, p90, p95 and p99 for {KINDS[kind].lower()} questions; the table below has the values" font-size="13" fill="var(--soft)">{grid}</svg></figure>'


def quality():
    body = []
    for arm in list(PATHS)[:8]:
        r = [PATHS[arm]]
        for kind in KINDS:
            rs = some(300, arm, kind)
            r.append(f"{right(rs)} of {len(rs)} ({100 * right(rs) / len(rs):.0f}%)")
        rs = some(300, arm)
        body.append([*r, f"{right(rs)} of {len(rs)} ({100 * right(rs) / len(rs):.0f}%)"])
    return table(["Path", *KINDS.values(), "All questions"], body)


def times():
    body = [[label, PATHS[arm], *(number(summary["seconds", 300, arm, kind][p], 1) for p in (*P, "max"))]
            for kind, label in {**KINDS, "all": "All questions"}.items() for arm in MAIN]
    return table(["Question", "Path", *P, "Slowest"], body, "groups", 2)


def differences():
    def span(pair, unit):
        low, high = (f"{v:+.1f}".replace("-", "−") if abs(v) >= 0.05 else "0" for v in pair)
        return "no difference" if low == high == "0" else f"{low} to {high}{unit}"
    body = []
    for other in MAIN[1:]:
        for kind, label in {**KINDS, None: "All questions"}.items():
            r = ranges(kind, other)
            body.append([f"Compared with {PATHS[other]}", label, span(r["correct"], " points"), *(span(r[p], " s") for p in (50, 95, 99))])
    return table(["Direct files", "Question", "Correct answers", "p50", "p95", "p99"], body, "groups", 2)


def searches():
    body = []
    for kind, label in (("repeat", "Repeated search"), ("first", "First search")):
        for arm in ("files", "mcp_remote_tuned_0ms", "mcp_remote_tuned_20ms", "mcp_remote_tuned_80ms"):
            r = summary["search_seconds", 300, arm, kind]
            body.append([label, PATHS[arm], *(number(r[p], 2) for p in (*P, "max"))])
    return table(["Search", "Path", *P, "Slowest"], body, "groups", 2)


def everything():
    """Every percentile of the corrected run, by number of agents and measure."""
    out = []
    names = {"seconds": ("Seconds to answer, from question to final answer inside the agent", 2), "model_seconds": ("Seconds spent waiting for the model", 2),
             "tool_seconds": ("Seconds spent in tools: file access or MCP calls", 3), "input_tokens": ("Input tokens per question", 0), "output_tokens": ("Output tokens per question", 0)}
    head = ["Question", "Path", "Samples", "Failed", *P, "Max", "Mean"]
    for agents in (300, 30):
        note = "" if agents == 300 else "<p>With 20 samples per question type, p99 is simply the slowest answer. Use these tables to compare light with heavy load.</p>"
        out.append(f"<h3>{agents} agents at the same moment</h3>{note}")
        body = []
        for arm in list(PATHS)[:8]:
            for kind in [*KINDS, None]:
                rs = some(agents, arm, kind)
                low, high = wilson(right(rs), len(rs))
                body.append([PATHS[arm], KINDS.get(kind, "All questions"), len(rs), right(rs), f"{100 * right(rs) / len(rs):.1f}%", f"{low:.0f} to {high:.0f}%", sum(bool(r["error"]) for r in rs)])
        out.append(f"<details><summary>Correct answers</summary>{table(['Path', 'Question', 'Asked', 'Correct', 'Share', '95% range', 'Failed'], body, 'groups', 2)}</details>")
        for key, (title, digits) in names.items():
            body = [[label, PATHS[arm], r["samples"], r["failed"], *(number(r[c], digits) for c in (*P, "max", "mean"))]
                    for kind, label in {**KINDS, "all": "All questions"}.items() for arm in list(PATHS)[:8] for r in [summary[key, agents, arm, kind]]]
            out.append(f"<details><summary>{title}</summary>{table(head, body, 'groups', 2)}</details>")
        body = []
        for arm in list(PATHS)[:8]:
            v = [float(r["client_seconds"]) for r in some(agents, arm)]
            body.append([PATHS[arm], len(v), *(number(percentile(v, p), 2) for p in (50, 90, 95, 99)), number(max(v), 2), number(statistics.mean(v), 2)])
        out.append(f"<details><summary>Seconds seen by the user's side, with connecting and AgentCore included</summary>{table(['Path', 'Samples', *P, 'Max', 'Mean'], body)}</details>")
        body = []
        for arm in list(PATHS)[:8]:
            rs = some(agents, arm)

            def mean(key):
                return statistics.mean(float(r[key] or 0) for r in rs)
            body.append([PATHS[arm], number(mean("connect_seconds"), 3) if "mcp" in arm else "none", number(mean("model_calls"), 1), number(mean("tool_calls"), 1),
                         sum(int(r["retries"]) for r in rs), sum(int(r["throttled"]) for r in rs)])
        out.append(f"<details><summary>Connecting, calls and retries</summary>{table(['Path', 'Mean seconds to connect to MCP', 'Mean model calls', 'Mean tool calls', 'Retries', 'Throttled'], body)}</details>")
        body = [[label, PATHS[arm], r["samples"], r["failed"], *(number(r[c], 3) for c in (*P, "max", "mean"))]
                for kind, label in (("repeat", "Repeated search"), ("first", "First search")) for arm in list(PATHS)[:5] if ("search_seconds", agents, arm, kind) in summary
                for r in [summary["search_seconds", agents, arm, kind]]]
        out.append(f"<details><summary>One search without a model, seconds</summary>{table(['Search', *head[1:]], body, 'groups', 2)}</details>")
    window = [r for r in rows("fsx-metrics.csv") if "2026-12-24T17:55" <= r["minute_utc"] <= "2026-12-24T18:20"]
    keys = ["CPUUtilization", "NetworkThroughputUtilization", "FileServerDiskThroughputUtilization"]
    body = [[r["minute_utc"][11:], *(r[k] or "no value" for k in keys), number(float(r["NetworkSentBytes"] or 0) / 1e6, 1), number(r["MetadataOperations"] or 0, 0)] for r in window]
    out.append("<h3>Load on the storage</h3><details><summary>FSx for ONTAP per minute during the run, 24 December 2026</summary>"
               + table(["Minute (UTC)", "CPU %", "Network %", "Disk throughput %", "MB sent", "Metadata operations"], body) + "</details>")
    body = []
    for v in ("v2", "v3"):
        old = [r for r in rows(f"earlier/{v}/answers.csv") if r["agents"] == "300"]
        for r in rows(f"earlier/{v}/percentiles.csv"):
            if (r["measure"], r["agents"], r["question"]) == ("seconds", "300", "all"):
                mine = [a for a in old if a["arm"] == r["path"]]
                body.append(["First run" if v == "v2" else "Second run", PATHS[r["path"]], r["samples"], r["failed"], f"{100 * right(mine) / len(mine):.0f}%", *(number(r[c], 1) for c in (*P, "max"))])
    out.append("<h3>Earlier runs with known flaws</h3><p>Don't quote these. In both, agents shared copied storage connections. In the first, AgentCore's request limit left some MCP questions unanswered. "
               "In the second, the MCP server sent its replies about 40 ms late. They are here because they show the same pattern in accuracy.</p>"
               f"<details><summary>300 agents, all questions, seconds</summary>{table(['Run', 'Path', 'Samples', 'Failed', 'Correct', *P, 'Slowest'], body, 'groups', 2)}</details>")
    return "".join(out), {k: max(float(r[k] or 0) for r in window) for k in keys}


def model():
    """What the calculator needs: per path and question type, the share of wrong answers, tokens and waiting time."""
    out = {}
    for arm in MAIN:
        out[arm] = {}
        for kind in KINDS:
            rs = some(300, arm, kind)
            out[arm][kind] = {"wrong": 1 - right(rs) / len(rs), **{k: statistics.mean(float(r[c]) for r in rs)
                              for k, c in (("in", "input_tokens"), ("out", "output_tokens"), ("wait", "client_seconds"), ("calls", "model_calls"))}}
    return out


def with_parts(html):
    """Fill in the header and footer that the pages share. docs/index.html has its own copy."""
    for name in ("header", "footer"):
        html = html.replace(f"<!--{name.upper()}-->\n", (ROOT / f"docs/guide/{name}.html").read_text())
    return html


def main():
    tables, peak = everything()
    html = with_parts((ROOT / "docs/guide/business-case.html").read_text())
    for name, value in {"BARS": bars(), "PANELS": "".join(map(panel, KINDS)), "QUALITY": quality(), "TIMES": times(), "DIFFERENCES": differences(), "SEARCHES": searches(),
                        "TABLES": tables, "MODEL": json.dumps(model()), "CPU": f"{peak['CPUUtilization']:.0f}", "NETWORK": f"{peak['NetworkThroughputUtilization']:.1f}",
                        "DISK": f"{peak['FileServerDiskThroughputUtilization']:.1f}"}.items():
        assert f"<!--{name}-->" in html or f"/*{name}*/" in html, name
        html = html.replace(f"<!--{name}-->", value).replace(f"/*{name}*/", value)
    (ROOT / "docs/business-case.html").write_text(html)
    print("docs/business-case.html", len(html), "bytes; storage peak", peak)


if __name__ == "__main__":
    main()
