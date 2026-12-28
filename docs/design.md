# Design and demo plan

## Definition

An agentic file system is a persistent, identity-governed, observable and
multi-tenant file layer under ephemeral agents. Files go through the file
system; actions go through MCP.

## What the demo must show

| # | Scene | Pass condition |
|---|---|---|
| 0 | Mount spike | AgentCore container mounts an ONTAP volume over NFSv4.1, then reads, writes and locks a file |
| 1 | Persistence | Session is stopped mid-task; a new session with a different ID resumes from files on the volume |
| 2 | Data by agent identity | Finance and marketing agents mount the same documents volume without MCP or an API; each reads only shared files and its own folder, even when it claims the other user ID |
| 3 | Rollback | A rogue run deletes or overwrites the workspace; a snapshot restores it; recovery time is recorded |
| 4 | Golden image, private homes | Each agent's home is a FlexClone of the golden volume; it can't change the skills or mount another agent's home |
| 5 | Real agents | Finance and marketing LangChain agents answer correctly from one shared copy of the data, continue from their own memory and state in new sessions, and are refused each other's files |
| 6 | Undo one agent | A false memory is removed by restoring one home; the other agent is unchanged |
| 7 | File path vs MCP | Same questions, documents and model over direct files and a separate MCP server; correct answers, time from p50 to p99 and tokens are compared |

Scene 0 gates everything else. Scene 7 was measured with up to 300 agents, see [the business case](business-case.html).

## Architecture (single account, us-east-1)

- One VPC, private subnets, no NAT gateway. VPC endpoints for the AWS services used.
- FSx for ONTAP, Single-AZ, smallest size. One SVM to start; a second SVM later for tenant isolation.
- Volumes: `golden` (approved skills), `finance_home` and `marketing_home` (FlexClones of golden), `dept_docs` (company data shared by all agents, read only), `agent_ws` (workspace for scenes 0, 1 and 3).
- Home layout: `skills/` belongs to the platform team and is read only for the agent. `memory/`, `context/`, `state/` and `outputs/` are private to the agent. Each home's export policy admits only its own agent's subnet; the platform subnet can't mount it.
- The program, not the model, writes the task history, the current context and a checkpoint after each step. The model writes facts and reports, and the program checks that a requested report exists.
- Agent identity for data: one runtime, IAM role and subnet per agent role. The ONTAP export policy maps each subnet to one UNIX user (`ro_rule none`, `anonymous_user <uid>`) and allows no writes. The client-supplied user ID is ignored. S3 access points are the alternative when identity must be tied to IAM. One identity per agent, with Kerberos, is planned: see [kerberos.md](kerberos.md).
- AgentCore Runtime, platform version V2, VPC mode. The container runs as root to mount NFS on first invocation at `/mnt/<volume>`; file work runs as uid 1000.
- Agent: Python, LangChain `create_agent` with six file tools, model set by `MODEL_ID` (Amazon Nova Pro tested). It has no shell tool.
- Ops Lambda in the VPC calls the ONTAP REST API for export policy, snapshot and restore. FlexClones are created by CloudFormation. Credentials in Secrets Manager. The agent role has no access to it.

## Simplifications against the white paper

- One account instead of management, shared services, workstream and data accounts, so no Transit Gateway.
- UNIX identities instead of Active Directory.
- Explicit snapshots drive the rollback scene. ARP/AI is enabled, but its trigger is not something to rely on live with a small dataset.
- Out of scope: DII, FPolicy, SnapLock, SnapMirror and Option B.

## Risks

1. AWS documents NFS mounts inside the container but names only EFS and S3 Files. It worked with FSx for ONTAP in our test; confirm AWS support before production use.
2. The container mounts as root. NFS export rules must squash root, or the agent bypasses file permissions.
3. FSx for ONTAP bills while it exists. Tear it down between work periods.
