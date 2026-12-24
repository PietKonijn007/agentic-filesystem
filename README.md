# Agentic File System demo

Demo of Option A from the white paper "The Agentic File System": agents on
Amazon Bedrock AgentCore with durable, governed state on Amazon FSx for NetApp ONTAP.

- [Design and demo plan](docs/design.md)
- [Customer lab guide](docs/demo-guide.html), built by `scripts/build_guide.py`
- [Verified facts and white paper corrections](docs/findings.md)

Status: scenes 0 to 6 passed in AWS on 24 December 2026 (us-east-1, smallest system).
The finance and marketing agents use LangChain with Amazon Nova Pro. Not done: scene 7
(files vs MCP), and a run with Claude, which this account can't use yet.

## Deploy

Needs the AWS CLI, credentials for the demo account, and `uv`. Region: us-east-1.

    scripts/deploy.sh foundation   # network, endpoints, registry, build project
    scripts/deploy.sh image        # builds the container in CodeBuild
    scripts/deploy.sh storage      # FSx for ONTAP: about $0.30/hour from here
    scripts/deploy.sh runtime      # AgentCore Runtime
    scripts/deploy.sh data         # documents volume, finance and marketing agents
    scripts/deploy.sh clone        # publishes skills, clones one home volume per agent

    scripts/deploy.sh destroy      # deletes everything, including data

Set `MODEL_ID` before the `data` step to use another Bedrock model with tool support.
AWS keeps a final backup of each deleted volume; `destroy` lists the backups so you can delete them.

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
- `ops/`: Lambda for ONTAP export policies, agent homes, snapshot and restore; the only holder of storage admin credentials
- `scripts/`: deploy and demo commands
