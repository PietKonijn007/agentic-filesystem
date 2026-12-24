# Agentic File System demo

Demo of Option A from the white paper "The Agentic File System": agents on
Amazon Bedrock AgentCore with durable, governed state on Amazon FSx for NetApp ONTAP.

- [Design and demo plan](docs/design.md)
- [Customer lab guide](docs/demo-guide.html), built by `scripts/build_guide.py`
- [Verified facts and white paper corrections](docs/findings.md)

Status: infrastructure written and linted. Nothing is deployed or tested in AWS.
Covers scenes 0, 1, 3 and 4. Scenes 2 (governed reads) and 5 (files vs MCP) and the
Claude agent are not built; the container currently runs scripted file actions.

## Deploy

Needs the AWS CLI, credentials for the demo account, and `uv`. Region: us-east-1.

    scripts/deploy.sh foundation   # network, endpoints, registry, build project
    scripts/deploy.sh image        # builds the container in CodeBuild
    scripts/deploy.sh storage      # FSx for ONTAP: about $0.30/hour from here
    scripts/deploy.sh runtime      # AgentCore Runtime

    scripts/deploy.sh destroy      # deletes everything, including data

## Run

    # Scene 0: mount. Pass: content returned, uid 1000, root_squashed true
    scripts/demo.py agent probe

    # Scene 1: persistence. The second session has a new ID and a new microVM
    scripts/demo.py agent append --text "step 1 done"
    scripts/demo.py stop <session ID printed above>
    scripts/demo.py agent read

    # Scene 3: rollback. A snapshot restore reverts the whole volume
    scripts/demo.py ops snapshot --snapshot before-rogue-run
    scripts/demo.py agent wipe
    scripts/demo.py ops restore --snapshot before-rogue-run
    scripts/demo.py agent read

    # Scene 4: golden context as a FlexClone
    scripts/demo.py agent append --volume golden --text "shared skill"
    scripts/deploy.sh clone
    scripts/demo.py agent read --volume agent_clone

## Layout

- `infra/`: one CloudFormation template per stage
- `probe/`: container; mounts as root, does file work as uid 1000
- `ops/`: Lambda for ONTAP export policy, snapshot and restore; the only holder of storage admin credentials
- `scripts/`: deploy and demo commands
