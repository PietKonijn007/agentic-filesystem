#!/usr/bin/env bash
# Usage: scripts/deploy.sh foundation|image|storage|runtime|data|clone|status|destroy
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_PAGER="" AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
PREFIX=agentic-fs
MODEL_ID=${MODEL_ID:-us.amazon.nova-pro-v1:0} # Claude: us.anthropic.claude-sonnet-4-6
AZ_ID=use1-az4 # supported by AgentCore Runtime

output() { aws cloudformation describe-stacks --stack-name "$PREFIX-$1" \
  --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
deploy() { local name=$1; shift
  aws cloudformation deploy --stack-name "$PREFIX-$name" --template-file "infra/$name.yaml" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --tags project=$PREFIX "$@"; }
hash_of() { cat "$@" | shasum -a 256 | cut -c1-12; }
image_tag() { hash_of agent/Dockerfile agent/requirements.txt agent/*.py; }

case "${1:-}" in
foundation)
  az=$(aws ec2 describe-availability-zones --zone-ids $AZ_ID --query 'AvailabilityZones[0].ZoneName' --output text)
  deploy foundation --parameter-overrides AvailabilityZone="$az" ;;
image)
  tag=$(image_tag)
  if aws ecr describe-images --repository-name "$(output foundation RepositoryName)" --image-ids imageTag="$tag" >/dev/null 2>&1; then
    echo "Image $tag already built"; exit 0; fi
  mkdir -p .build && rm -f .build/agent.zip
  (cd agent && zip -q ../.build/agent.zip Dockerfile requirements.txt ./*.py)
  aws s3 cp .build/agent.zip "s3://$(output foundation ArtifactBucket)/agent.zip"
  id=$(aws codebuild start-build --project-name "$(output foundation BuildProject)" \
    --environment-variables-override name=TAG,value="$tag" --query build.id --output text)
  while :; do
    s=$(aws codebuild batch-get-builds --ids "$id" --query 'builds[0].buildStatus' --output text)
    [ "$s" = IN_PROGRESS ] || break; sleep 10
  done
  echo "Build $id: $s"; [ "$s" = SUCCEEDED ] ;;
storage)
  mkdir -p .build && rm -f .build/ops.zip
  curl -fsS https://fsx-aws-certificates.s3.amazonaws.com/bundle-us-east-1.pem -o .build/fsx-ca.pem
  zip -qj .build/ops.zip ops/handler.py .build/fsx-ca.pem
  key="ops-$(hash_of ops/handler.py .build/fsx-ca.pem).zip"
  bucket=$(output foundation ArtifactBucket)
  aws s3 cp .build/ops.zip "s3://$bucket/$key"
  echo "Creating FSx for ONTAP: about \$0.30/hour until 'destroy'."
  deploy storage --parameter-overrides FoundationStack=$PREFIX-foundation OpsCodeBucket="$bucket" OpsCodeKey="$key"
  scripts/demo.py ops configure --volume agent_ws
  scripts/demo.py ops configure --volume golden ;;
runtime)
  deploy runtime --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage \
    ImageUri="$(output foundation RepositoryUri):$(image_tag)" ;;
data)
  deploy data --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage ModelId="$MODEL_ID" \
    ImageUri="$(output foundation RepositoryUri):$(image_tag)"
  scripts/demo.py ops prepare-data
  scripts/demo.py agent seed
  scripts/demo.py ops lock-data ;;
clone)
  scripts/demo.py agent publish # skills go into the golden volume before it is cloned
  deploy clone --parameter-overrides StorageStack=$PREFIX-storage
  scripts/demo.py ops agent-homes ;;
status)
  aws cloudformation describe-stacks --output table \
    --query "Stacks[?starts_with(StackName,'$PREFIX-')].[StackName,StackStatus]" ;;
destroy)
  read -r -p "Delete all $PREFIX stacks and their data? Type 'destroy': " answer
  [ "$answer" = destroy ] || exit 1
  bucket=$(output foundation ArtifactBucket 2>/dev/null || true)
  for s in clone data runtime storage foundation; do
    if [ $s = foundation ] && [ -n "$bucket" ]; then aws s3 rm "s3://$bucket" --recursive --quiet; fi
    echo "Deleting $PREFIX-$s"
    aws cloudformation delete-stack --stack-name "$PREFIX-$s"
    aws cloudformation wait stack-delete-complete --stack-name "$PREFIX-$s"
  done
  echo "FSx backups left in this Region (check for final backups, which are billed):"
  aws fsx describe-backups --query 'Backups[].[BackupId,Type,Lifecycle]' --output text ;;
*) sed -n 2p "$0"; exit 1 ;;
esac
