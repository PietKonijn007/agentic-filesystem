# Benchmark results: files against MCP

The [business case](../business-case.html) explains these results and shows every percentile in tables.

Measured on 24 December 2026 in us-east-1. Agents answer questions about 1,800 example contracts on FSx for NetApp ONTAP
(SINGLE_AZ_1, 1,024 GiB, 128 MBps). Model: Kimi K2.5 on Amazon Bedrock. All agents of a round ask at the same moment.

**Use the files in this folder** (`answers.csv`, `searches.csv`, `percentiles.csv`, from `raw/v4-30.json` and `raw/v4-300.json`).

## 300 agents, 600 questions per path, no failed questions

"Calculations" are the 192 questions per path that count and add about 12 contracts.

| Path | Correct | Calculations correct | p50 s | p95 s | p99 s | Input tokens |
|---|---|---|---|---|---|---|
| Files, with commands | 98% | 93% | 7.6 | 16.1 | 21.0 | 6,729 |
| Files, same tools as tuned MCP | 90% | 68% | 5.5 | 17.8 | 24.6 | 4,066 |
| Separate MCP server, tuned | 91% | 72% | 5.4 | 17.5 | 23.0 | 4,077 |
| Tuned, 20 ms further away | 88% | 68% | 5.5 | 18.4 | 24.0 | 4,042 |
| Tuned, 80 ms further away | 90% | 69% | 5.7 | 16.7 | 21.0 | 4,034 |
| Separate MCP server, basic | 77% | 71% | 8.0 | 21.1 | 25.5 | 15,014 |
| Basic, 20 ms further away | 79% | 70% | 8.4 | 22.4 | 25.6 | 15,206 |
| Basic, 80 ms further away | 79% | 74% | 8.3 | 21.5 | 25.3 | 14,783 |

One search without a model, repeated, 300 agents at once: files p50 0.28 s and p99 0.32 s; separate tuned MCP server
p50 0.39 s and p99 0.76 s. With 30 agents both take about 0.04 s.

## What it shows

- Agents that can run commands on the files calculate correctly more often. With the same tools, files and MCP score alike.
  An MCP server with a calculation tool was not tested.
- The model takes most of the time. Files with commands are about 2 s slower at p50. At p99 the difference from tuned MCP
  is within the noise: 600 questions put only 6 above p99.
- Under load, a search on files is faster and steadier than one through the MCP server.
- Extra distance was simulated between the agents and the MCP server, not between the MCP server and the storage.
- `fsx-metrics.csv` holds the storage load per minute for the whole day.

## Earlier runs, with known flaws

| Folder | Raw files | Flaw |
|---|---|---|
| `earlier/v2` | `v2-*` | Agents shared copied NFS connections. MCP ran on AgentCore, whose request limit left some questions unanswered |
| `earlier/v3` | `v3-*` | Agents shared copied NFS connections, and the separate MCP server sent replies about 40 ms late |

AgentCore starts sessions from a copy of a started container. A mount made at startup is copied too: 300 agents reported
only two different mount times. Twice, after an update of the agent, file access then stalled for about ten minutes.
The stall did not return once each session mounted on its first request; that this was the cause is likely, not proven.
