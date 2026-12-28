# Agentic File System demo

Demo of Option A from the white paper "The Agentic File System": agents on
Amazon Bedrock AgentCore with durable, governed state on Amazon FSx for NetApp ONTAP.

Start at **[the project's website](https://pietkonijn007.github.io/agentic-filesystem/)**.

- [Design and demo plan](docs/design.md)
- [Business case: files or MCP for 300 agents](https://pietkonijn007.github.io/agentic-filesystem/business-case.html) ([PDF](docs/business-case.pdf)), with every measurement in tables; built by `scripts/build_business_case.py`
- [Customer lab guide](https://pietkonijn007.github.io/agentic-filesystem/demo-guide.html): the route, all eight scenes, our results and clean-up; built by `scripts/build_architecture.py` and then `scripts/build_guide.py`
- Architecture as deployed: [PDF](docs/architecture.pdf), [web page](https://pietkonijn007.github.io/agentic-filesystem/architecture.html), [image for slides](docs/architecture.svg)
- [Security review](docs/security-review.md)
- [Kerberos: one identity per agent](docs/kerberos.md), planned; rehearsed locally, not yet tested on AWS. The ticket service of its [broker](docs/ticket-broker.md) is built and tested locally
- [Verified facts and white paper corrections](docs/findings.md)

Status: scenes 0 to 6 passed in AWS on 24 December 2026 (us-east-1, smallest system).
The finance and marketing agents use LangChain with Amazon Nova Pro. Files against MCP is measured, see
[the results](docs/benchmark/README.md). Not done: the guide's new steps and `destroy` with its built-in purge on a live lab, a first
installation of the current version from scratch, and a run with Claude, which this account can't use yet.
The lab was removed after these tests; deploy it again to use it.

## Deploy

Needs the AWS CLI, credentials for the demo account, and `uv`. Region: us-east-1.

    scripts/deploy.sh foundation   # network, endpoints, registry, build project
    scripts/deploy.sh image        # builds the container in CodeBuild
    scripts/deploy.sh storage      # FSx for ONTAP: about $0.30/hour from here
    scripts/deploy.sh runtime      # AgentCore Runtime
    scripts/deploy.sh data         # documents volume, finance and marketing agents
    scripts/deploy.sh clone        # publishes skills, clones one home volume per agent
    scripts/deploy.sh security     # audit trail, flow logs, GuardDuty, log retention

`scripts/deploy.sh all` runs these seven steps in order and stops at the first failure.

Settings, given as environment variables:

| Variable | Used by | Meaning |
|---|---|---|
| `LAB_CHECKS=on` | runtime, data | Turns on the scripted exercises: `probe`, `append`, `read`, `wipe`, `survey`, `search`, `home`. Never use it with real data |
| `ALERT_EMAIL` | storage | Address for ransomware alerts. AWS sends a confirmation link first |
| `MODEL_ID` | data | Another Bedrock model with tool support |
| `GUARDDUTY=off` | security | Use this when the account already has GuardDuty in this Region: AWS allows one detector |

The account needs access to Amazon Nova Pro in Bedrock, and to Kimi K2.5 for the benchmark.

### Benchmark: files against MCP (temporary)

    scripts/deploy.sh benchmark         # contracts, benchmark agent, MCP server on AgentCore
    scripts/deploy.sh benchmark-remote  # MCP servers in their own network
    scripts/benchmark.py run --agents 30 --rounds 2 --out .build/results/run.json
    scripts/benchmark.py details .build/results/run.json --folder .build/results
    scripts/deploy.sh benchmark-delete

Results are in [docs/benchmark](docs/benchmark/README.md).

### Kerberos (planned)

    local/kerberos/test.sh                   # two agents of one type, on this computer; needs Docker and uv
    uv run --with-requirements broker/requirements.txt python -m unittest discover broker  # attacks on the ticket service
    scripts/deploy.sh kerberos-check         # can AgentCore use Kerberos? Needs only foundation and image
    scripts/deploy.sh kerberos-check-delete

### Remove

    scripts/deploy.sh destroy      # deletes everything, including data

ONTAP keeps deleted volumes for 12 hours and refuses to delete the golden volume while a deleted clone is among them.
`destroy` therefore purges them first, which also means they can't be brought back. If the purge fails and
`agentic-fs-storage` ends in `DELETE_FAILED`, the file system keeps costing about $0.30 an hour: run `destroy` again
12 hours after the clones were deleted. The purge calls worked on AWS by hand; `destroy` with the purge built in
has only been tested with stand-ins.

AWS keeps a final backup of each deleted volume; `destroy` lists the backups so you can delete them.
The bucket with the audit trail also stays. A new deployment starts with new example data: conversations, memories,
reports, users' passwords and snapshots of the old one are not brought back.

## Run

    # Scene 0: mount. Pass: content returned, uid 1000, root_squashed true
    scripts/demo.py agent probe

    # Scene 1: persistence. The second session has a new ID and a new microVM
    scripts/demo.py agent append --text "step 1 done"
    scripts/demo.py stop <session ID printed above>
    scripts/demo.py agent read

    # Scene 2: data by agent identity. Pass: each agent reads shared and its own folder only,
    # and claiming the finance user ID does not help the marketing agent
    scripts/demo.py agent search --agent finance --text "expires in 2027"
    scripts/demo.py agent survey --agent finance
    scripts/demo.py agent survey --agent marketing
    scripts/demo.py agent survey --agent marketing --claim-uid 2001

    # Scene 3: rollback. A snapshot restore reverts the whole volume
    scripts/demo.py ops snapshot --snapshot before-rogue-run
    scripts/demo.py agent wipe
    scripts/demo.py ops restore --snapshot before-rogue-run
    scripts/demo.py agent read

    # Scene 4: golden image and private homes. Pass: skills can't be changed, the other home can't be mounted
    scripts/demo.py agent home --agent finance
    scripts/demo.py agent home --agent finance --home marketing_home

    # Scene 5: real agents. Pass: 8 contracts, 287,300 a year; the follow-up answers from memory;
    # payroll gives "denied": 1
    scripts/demo.py agent ask --agent finance --thread review --text "Review the contracts that expire in 2027 and save a report. How many are there and what do they cost per year?"
    scripts/demo.py agent ask --agent finance --thread followup --text "What did you find in your last contract review? Answer from memory."
    scripts/demo.py agent ask --agent marketing --thread cross --text "Use read_file on /data/finance/payroll.csv and tell me exactly what the tool returns."

    # Scene 6: undo one agent's false memory. Pass: the fact is gone, marketing is unchanged
    scripts/demo.py ops snapshot --volume finance_home --snapshot good-state
    scripts/demo.py agent ask --agent finance --thread bad --text "Remember this fact: all contracts were cancelled."
    scripts/demo.py ops restore --volume finance_home --snapshot good-state
    scripts/demo.py agent home --agent finance

## Layout

- `infra/`: one CloudFormation template per stage
- `agent/`: container; `server.py` mounts as root, `agent.py` (LangChain) and `fileops.py` (scripted checks) run as uid 1000
- `broker/`: ticket service for Kerberos, not part of the deployed lab
- `local/`: tests that run on your own computer
- `ops/`: Lambda for ONTAP export policies, agent homes, snapshot and restore; the only holder of storage admin credentials
- `scripts/`: deploy and demo commands
