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
| 2 | Governed reads | Two agent roles use two S3 access points with different ONTAP identities; the finance file is readable by one and denied to the other by file permissions |
| 3 | Rollback | A rogue run deletes or overwrites the workspace; a snapshot restores it; recovery time is recorded |
| 4 | Golden context | A new agent workspace is a FlexClone of a golden volume; creation time and extra space are recorded |
| 5 | File path vs MCP | Same question, same documents, two access paths; tokens, tool calls and elapsed time are compared |

Scene 0 gates everything else. Scenes 1-3 are the core demo; 4-5 follow.

## Architecture (single account, us-east-1)

- One VPC, private subnets, no NAT gateway. VPC endpoints for the AWS services used.
- FSx for ONTAP, Single-AZ, smallest size. One SVM to start; a second SVM later for tenant isolation.
- Volumes: `golden` (skills, prompts, reference files), `agent_ws` (workspace), `agent_clone` (FlexClone of golden). `dept_docs` (governed documents) comes with scene 2.
- AgentCore Runtime, platform version V2, VPC mode. The container runs as root to mount NFS on first invocation at `/mnt/<volume>`; file work runs as uid 1000.
- Agent (not built yet): Python, file and shell tools, Claude on Bedrock.
- Ops Lambda in the VPC calls the ONTAP REST API for export policy, snapshot and restore. FlexClones are created by CloudFormation. Credentials in Secrets Manager. The agent role has no access to it.

## Simplifications against the white paper

- One account instead of management, shared services, workstream and data accounts, so no Transit Gateway.
- UNIX identities instead of Active Directory.
- Explicit snapshots drive the rollback scene. ARP/AI is enabled, but its trigger is not something to rely on live with a small dataset.
- Out of scope: DII, FPolicy, SnapLock, SnapMirror and Option B.

## Risks

1. AWS documents NFS mounts inside the container but names only EFS and S3 Files. FSx for ONTAP is untested here.
2. The container mounts as root. NFS export rules must squash root, or the agent bypasses file permissions.
3. FSx for ONTAP bills while it exists. Tear it down between work periods.
