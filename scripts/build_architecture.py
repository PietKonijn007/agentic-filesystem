#!/usr/bin/env python3
"""Draw the deployed architecture: docs/architecture.svg (for slides), docs/architecture.html (with details) and
docs/guide/architecture.html, the part that build_guide.py puts in the workshop guide (without the benchmark)."""
from html import escape
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
W, H = 1480, 1050
TOP = 84  # height of the upper row of services
GREEN, BLUE, RED = "#00a862", "#2f6fde", "#c2410c"
out = []


def text(x, y, value, size=14, weight=400, anchor="start", color=None, extra=""):
    fill = color or "currentColor"
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}" fill="{fill}" stroke="none"{extra}>{escape(value)}</text>')


def frame(x, y, w, h, title, dash="7 5", color="currentColor", width=1.4):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" stroke="{color}" stroke-width="{width}"' + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")
    text(x + 12, y + 21, title, 14, 600)


def box(x, y, w, h, title, *lines, color="currentColor", width=1.5):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" stroke="{color}" stroke-width="{width}"/>')
    top = y + h / 2 - 8.5 * len(lines) + 5
    for i, line in enumerate((title, *lines)):
        text(x + w / 2, round(top + 17 * i, 1), line, 14 if i == 0 else 13, 600 if i == 0 else 400, "middle")


def arrow(path, color="currentColor", width=1.6, dash=None, end=True):
    marker = {GREEN: "g", BLUE: "b", RED: "r"}.get(color, "k")
    out.append(f'<path d="{path}" stroke="{color}" stroke-width="{width}"' + (f' stroke-dasharray="{dash}"' if dash else "")
               + (f' marker-end="url(#arch-{marker})"' if end else "") + "/>")


markers = "".join(f'<marker id="arch-{i}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="{c}" stroke="none"/></marker>'
                  for i, c in (("k", "currentColor"), ("g", GREEN), ("b", BLUE), ("r", RED)))
label = ("Agents run in AgentCore microVMs in private subnets and reach their own home volume and the shared company data on FSx for "
         "NetApp ONTAP over NFS. Storage administration is possible only through a separate Lambda function.")


def volume(x, y, w, name, *rules):
    box(x, y, w, 68, name, *rules, color=GREEN, width=1.8)


def draw(benchmark):
    """Return the drawing as SVG with two free places: root attributes and background."""
    out.clear()
    up = 0 if benchmark else 116  # without the benchmark the lower part moves up
    more = 140 if benchmark else 0  # room for the network of the separate MCP server
    X = [232 + i * 175 for i in range(7)]

    # Identity, protection and records
    frame(210, 14, 1256, 1026 - up + more + TOP, "AWS Region us-east-1")
    box(X[0], 46, 151, 76, "Cognito user pool", "users sign in,", "groups per agent", color=BLUE)
    box(X[1], 46, 151, 76, "Bedrock Guardrail", "stops injected", "instructions")
    box(X[2], 46, 151, 76, "VPC flow logs", "every network", "connection")
    box(X[3], 46, 151, 76, "CloudTrail", "calls to agents and", "storage functions")
    box(X[4], 46, 151, 76, "GuardDuty", "threat detection for", "the account")
    box(X[5], 46, 151, 76, "DNS Firewall", "allows AWS and", "internal names only")
    box(X[6], 46, 151, 76, "CloudWatch alarm", "possible", "ransomware")
    arrow(f"M{X[0] + 75} 122V{62 + TOP - 2}", BLUE)
    out.append(f'<g transform="translate(0 {TOP})">')
    # People
    box(20, 74, 160, 76, "Agent users", "sign in with a token", "from the user pool")
    box(20, 978 - up, 160, 58, "Operator", "snapshot and restore")

    # Region and managed services
    box(X[0], 62, 151, 100, "Bedrock AgentCore", "one microVM", "for each session,", "platform V2, ARM64", color=BLUE)
    box(X[1], 62, 151, 100, "Amazon Bedrock", *(("Nova Pro: agents", "Kimi K2.5:", "benchmark") if benchmark else ("language model", "Nova Pro")))
    box(X[2], 62, 151, 100, "CloudWatch Logs", *(("agent and", "MCP server logs") if benchmark else ("agent logs",)))
    box(X[3], 62, 151, 100, "Secrets Manager", "storage admin", "passwords")
    box(X[4], 62, 151, 100, "Amazon ECR", "container images", "for all runtimes")
    box(X[5], 62, 151, 100, "AWS CodeBuild", "builds the", "ARM64 images")
    box(X[6], 62, 151, 100, "Amazon S3", "source packages")
    arrow(f"M{X[6]} 112H{X[5] + 153}")
    arrow(f"M{X[5]} 112H{X[4] + 153}")
    arrow("M180 112H230", BLUE)

    # VPC
    frame(232, 212, 1212, 782 - up, "")
    text(590, 233, "VPC 10.42.0.0/16 in one Availability Zone, no internet or NAT gateway", 14, 600)

    # Lane from AgentCore to the runtimes
    lanes = (438, 600, 762, 936) if benchmark else (438, 600)
    arrow(f"M262 162V{lanes[-1]}", BLUE, end=False)
    for y in lanes:
        arrow(f"M262 {y}H314", BLUE)
    text(272, 280, "AgentCore starts the containers", 13, color=BLUE)
    text(272, 298, "in these subnets", 13, color=BLUE)

    box(490, 258, 170, 58, "S3 gateway endpoint", "only image layers")
    arrow("M575 258V190H1380V164")

    # Department agents
    frame(300, 360, 330, 136, "Finance subnet 10.42.11.0/24")
    box(316, 394, 298, 88, "Finance agent runtime", "LangChain, own role and security group", "mounts as root, works as uid 1000")
    frame(300, 522, 330, 136, "Marketing subnet 10.42.12.0/24")
    box(316, 556, 298, 88, "Marketing agent runtime", "LangChain, own role and security group", "mounts as root, works as uid 1000")

    if benchmark:
        frame(300, 684, 330, 296, "Benchmark subnet 10.42.16.0/22 (temporary)")
        box(316, 718, 298, 78, "Benchmark agent runtime", "up to 300 sessions at once")
        box(316, 830, 298, 44, "AgentCore interface endpoint")
        box(316, 908, 298, 58, "MCP server runtime", "20 warm sessions")
        arrow("M465 796V828")
        arrow("M465 874V906")
        text(475, 817, "MCP over HTTPS", 13)

    # Platform subnet
    frame(764, 240, 664, 740 - up, "Platform subnet 10.42.1.0/24")
    out.append('<rect x="788" y="274" width="616" height="62" rx="5" stroke="currentColor" stroke-width="1.5"/>')
    text(1096, 299, "Interface endpoints (AWS PrivateLink)", 14, 600, "middle")
    text(1096, 319, "bedrock-runtime, ecr.api, ecr.dkr, logs, secretsmanager. Refuse credentials of other accounts", 13, 400, "middle")
    arrow("M1110 274V182H482V164")
    arrow("M1110 182H657V164")
    arrow("M1110 182H832V164")
    arrow("M1110 182H1007V164", end=True)
    text(1122, 262, "private HTTPS", 13)

    # FSx
    out.append(f'<rect x="788" y="360" width="616" height="{476 - up}" rx="8" stroke="{GREEN}" stroke-width="3"/>')
    text(806, 384, "Amazon FSx for NetApp ONTAP", 16, 600)
    text(806, 404, "Single-AZ, 1,024 GiB SSD, 128 MBps. Backups daily, kept 7 days. Root folder read-only", 13)

    volume(806, 424, 270, "finance_home", "finance subnet only, as uid 2001", "skills read-only, rest writable")
    volume(806, 512, 270, "dept_docs: company data", "each department reads shared data", "and its own folder")
    volume(806, 600, 270, "marketing_home", "marketing subnet only, as uid 2002", "skills read-only, rest writable")
    if benchmark:
        volume(806, 750, 270, "contract_docs", "1,800 contracts for the benchmark", "benchmark networks only, read-only")
    volume(1176, 512, 212, "golden", "approved skills", "platform subnet only")
    volume(1176, 750 if benchmark else 600, 212, "agent_ws", "scripted exercises", "platform subnet only")
    arrow("M1176 536H1126V458H1078", GREEN, 1.6, "5 4")
    arrow("M1176 556H1126V634H1078", GREEN, 1.6, "5 4")
    text(1136, 452, "FlexClone, one home", 13)
    text(1136, 470, "for each agent", 13)
    if benchmark:
        text(1104, 680, "Scheduled snapshots: all but contract_docs", 12)
        text(1104, 698, "Ransomware protection: both homes, golden", 12)
        text(1104, 716, "and agent_ws", 12)
    else:
        text(806, 700, "Scheduled snapshots: all volumes. Ransomware protection: both homes, golden and agent_ws", 13)

    # NFS paths
    arrow("M614 458H804", GREEN, 2.4)
    arrow("M614 474H700V538H804", GREEN, 2.4)
    arrow("M614 572H700V554H804", GREEN, 2.4)
    arrow("M614 634H804", GREEN, 2.4)
    if benchmark:
        arrow("M614 770H804", GREEN, 2.4)
        arrow("M614 937H710V798H804", GREEN, 2.4)
        text(642, 760, "NFS 4.1", 13, 600, color=GREEN)
    text(642, 448, "NFS 4.1 (TCP 2049)", 13, 600, color=GREEN)

    # Platform runtime and Lambda
    box(806, 888 - up, 270, 78, "Platform runtime", "publishes skills, creates data,", "runs scripted checks")
    box(1144, 888 - up, 244, 78, "Operations functions", "separate for access rules,", "snapshots, restore, alerts")
    arrow(f"M940 {888 - up}V{838 - up}", GREEN, 2.4)
    text(952, 868 - up, "NFS 4.1", 13, 600, color=GREEN)
    arrow(f"M1266 {888 - up}V{838 - up}", RED, 2, "6 4")
    text(1278, 868 - up, "ONTAP REST (443)", 13, 600, color=RED)
    arrow(f"M180 {1016 - up}H1266V{968 - up}", RED, 2, "6 4")
    text(300, 1010 - up, "invokes with IAM", 13, color=RED)

    if benchmark:
        frame(232, 1040, 1212, 122, "Separate MCP server network 10.43.0.0/16 (temporary)")
        box(560, 1082, 200, 62, "MCP servers", "two EC2 instances,", "8 processors each")
        box(850, 1082, 200, 62, "Network Load Balancer", "internal")
        arrow("M614 786H655V1030H950V1080")
        arrow("M850 1113H762")
        arrow("M735 1082V812H804", GREEN, 2.4)
        text(962, 1076, "MCP over TLS, with a token", 13)
        text(1070, 1118, "Peered with the VPC above, same Availability Zone", 13)
    out.append("</g>")
    height = H - up + more + TOP
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" role="img" aria-label="{label}" fill="none" '
            f'font-family="Inter,Helvetica,Arial,sans-serif"{{}}><defs>{markers}</defs>{{}}' + "".join(out) + "</svg>")


svg = draw(True)
(DOCS / "architecture.svg").write_text(svg.format(' color="#0b0b10"', f'<rect width="{W}" height="{H}" fill="#fff"/>'))


def table(head, rows):
    return ('<div class="scroll"><table class="stack"><thead><tr>' + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f'<td data-l="{h}">{c}</td>' for h, c in zip(head, r)) + "</tr>" for r in rows) + "</tbody></table></div>")


access = ["Volume", "Who can mount it", "Identity ONTAP uses", "Rights"], [
    ["Root folder /", "The whole VPC, and the subnet reserved for a separate MCP server", "The uid the client sends; root is refused", "Read-only: volume names only"],
    ["finance_home", "Finance subnet", "Always uid 2001", "Skills read-only; memory, context, state and reports writable"],
    ["marketing_home", "Marketing subnet", "Always uid 2002", "Skills read-only; memory, context, state and reports writable"],
    ["dept_docs", "Finance and marketing subnets", "Always uid 2001 or 2002", "Read-only: shared folder and own department"],
    ["dept_docs", "Platform subnet", "The uid the client sends; root is refused", "Creates and maintains the data"],
    ["golden", "Platform subnet", "The uid the client sends; root is refused", "Platform team publishes skills"],
    ["agent_ws", "Platform subnet", "The uid the client sends; root is refused", "Read and write"],
    ["contract_docs", "Benchmark subnet", "Always uid 1000", "Read-only"],
    ["contract_docs", "Subnet of the separate MCP server (benchmark)", "Always uid 1000", "Read-only"]]
network = ["Security group", "Accepts", "From"], [
    ["FSx for ONTAP", "TCP 2049 (NFS)", "Each agent's own security group"],
    ["FSx for ONTAP", "TCP 443 (ONTAP REST)", "Security group of the operations functions"],
    ["Interface endpoints", "TCP 443", "The whole VPC"],
    ["AgentCore endpoint", "TCP 443", "Benchmark subnet"],
    ["MCP load balancer", "TCP 8443 (TLS and a token)", "Benchmark subnet"],
    ["FSx for ONTAP", "TCP 2049 (NFS)", "Subnet of the separate MCP server (benchmark)"],
    ["Agents and functions", "Nothing", "No inbound rules. Outbound only to the storage and the endpoints"]]
stacks = ["CloudFormation stack", "What it creates"], [
    ["agentic-fs-foundation", "VPC, platform subnet, security groups, endpoints with policies, DNS firewall, image registry, build project, S3 bucket"],
    ["agentic-fs-storage", "FSx for ONTAP, storage virtual machine, golden and agent_ws, secrets, operations functions, ransomware alarm"],
    ["agentic-fs-runtime", "Platform runtime and its role"],
    ["agentic-fs-data", "dept_docs, user pool, guardrail, and a subnet, security group, role and runtime per agent"],
    ["agentic-fs-clone", "finance_home and marketing_home, cloned from golden"],
    ["agentic-fs-security", "Audit trail, network flow logs, GuardDuty"],
    ["agentic-fs-benchmark", "Temporary: contract_docs, benchmark subnet, agent runtime, MCP server and AgentCore endpoint"],
    ["agentic-fs-mcp-remote", "Temporary benchmark part: separate network, load balancer and two MCP servers"]]
page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agentic file system architecture</title>
<meta name="claude:search" content="Architecture diagram of an agentic file system lab on AWS. It shows Bedrock AgentCore agents in private subnets, their home volumes and shared company data on FSx for NetApp ONTAP, an MCP benchmark, and the separate storage administration path. Tables list access rules, network rules and stacks. White page with a large labelled diagram and green accents.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&family=Space+Grotesk:wght@500&display=swap">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fff,#07130d);--ink:light-dark(#0b0b10,#e6f2eb);--line:light-dark(#c5dfd2,#28483a);--soft:light-dark(#47524c,#a9bfb3)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 Inter,system-ui,sans-serif;overflow-x:clip}}
h1,h2{{font-family:"Space Grotesk",Inter,sans-serif;font-weight:500;line-height:1.1;text-wrap:balance}}
h1{{font-size:clamp(32px,4.4vw,48px);margin:0 0 12px}}h2{{font-size:clamp(24px,3vw,32px);margin:0 0 12px}}
header{{background:#00a862;color:#07130d}}header p{{max-width:70ch;font-size:17px;margin:0}}
header,section{{padding:clamp(24px,3.6vw,48px) max(3vw,16px)}}header>*,section>*{{max-width:1480px;margin-inline:auto}}
section p{{max-width:none}}section p span{{display:block;max-width:70ch}}
figure{{margin:0 auto}}figure svg{{display:block;width:100%;min-width:1080px;height:auto}}figcaption{{color:var(--soft);font-size:15px;margin-top:12px;max-width:90ch}}
.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%}}th,td{{text-align:start;vertical-align:top;padding:10px 16px 10px 0;border-bottom:1px solid var(--line)}}td:first-child{{font-weight:600}}
@page{{size:A3 landscape;margin:8mm}}
@media print{{:root{{color-scheme:light}}body{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}header{{padding:4mm 8mm}}header h1{{font-size:26px;max-width:none;margin:0 0 4px}}header p{{max-width:none;font-size:14px}}section{{padding:4mm 8mm}}figure svg{{min-width:0;width:auto;max-width:100%;height:226mm;margin:auto}}figcaption{{max-width:none;margin-top:4px;font-size:13px}}.scroll{{overflow:visible}}section,table,tr,figure{{break-inside:avoid}}h2{{break-after:avoid}}}}
@media(max-width:600px){{.stack thead{{display:none}}.stack tr{{display:grid;padding-block:10px;border-bottom:1px solid var(--line)}}.stack td{{border:0;padding:3px 0}}}}
</style></head><body>
<header><h1>Every agent has its own home, and all agents share one set of data</h1>
<p>This is the lab as deployed in AWS on 24 December 2026, including the benchmark. It was removed after the tests. Users sign in, and each agent accepts only its own group. Agents reach storage only as files, over a private network. Storage administration takes a separate path that agents can't use.</p></header>
<section><figure><div class="scroll" tabindex="0" role="region" aria-label="Architecture diagram, scrolls sideways on small screens">{svg.format("", "")}</div>
<figcaption>Green lines carry files, blue lines start agents, and dashed orange lines are storage administration. The benchmark subnet and both MCP servers exist only to compare file access with MCP.</figcaption></figure></section>
<section><h2>The storage system decides who sees what</h2><p><span>ONTAP ties each agent subnet to one fixed user and ignores the user ID that an agent claims.</span></p>{table(*access)}</section>
<section><h2>Only two kinds of traffic reach the storage</h2>{table(*network)}</section>
<section><h2>Each part is its own stack</h2><p><span>You can deploy, update or remove them separately, as long as you keep the order below.</span></p>{table(*stacks)}</section>
<section><h2>Before you use this in production</h2><ul><li>Use a Multi-AZ file system, subnets in more than one Availability Zone, and backups in a separate account.</li><li>Size the FSx throughput for your number of agents. This lab uses the smallest setting.</li><li>NFS traffic here isn't encrypted by the client. Decide whether you need Kerberos or another form of encryption.</li><li>AWS documents mounting NFS inside AgentCore with EFS and S3 Files as examples. It worked with FSx for ONTAP in our tests; confirm support with AWS.</li></ul></section>
</body></html>"""
(DOCS / "architecture.html").write_text(page)


def lab(part):
    """The same table without the rows that exist only for the benchmark."""
    head, rows = part
    return table(head, [row for row in rows if not any(w in " ".join(row) for w in ("Benchmark", "benchmark"))])


(DOCS / "guide/architecture.html").write_text(f"""<h3 id="architecture" style="margin-top:44px">The full architecture in AWS</h3>
<p>This is everything the setup steps below create. Follow the green lines first: they are the only way an agent reaches its data.</p>
<figure class="wide"><div class="scroll" tabindex="0" role="region" aria-label="Full architecture diagram, scrolls sideways on small screens">{draw(False).format("", "")}</div>
<figcaption>Green lines carry files, blue lines start agents, and dashed orange lines are storage administration, which agents can't use.</figcaption></figure>
<div class="arch"><details open><summary>Who can mount each volume</summary><p>ONTAP ties each agent subnet to one fixed user and ignores the user ID that an agent claims.</p>{lab(access)}</details>
<details><summary>Which network traffic is allowed</summary>{lab(network)}</details>
<details><summary>What each CloudFormation stack creates</summary><p>You create them in this order during setup.</p>{lab(stacks)}</details></div>
""")
print("docs/architecture.svg, docs/architecture.html and docs/guide/architecture.html written")
