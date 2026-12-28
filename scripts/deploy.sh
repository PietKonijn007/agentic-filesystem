#!/usr/bin/env bash
# Usage: scripts/deploy.sh all|foundation|image|storage|runtime|data|clone|security|benchmark|benchmark-remote|benchmark-delete|kerberos-check|kerberos-check-delete|status|destroy
# LAB_CHECKS=on enables the scripted workshop exercises (runtime, data). Never use it with real data.
# ALERT_EMAIL=... sends ransomware alerts there (storage). GUARDDUTY=off skips GuardDuty (security).
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_PAGER="" AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
PREFIX=agentic-fs
LAB_CHECKS=${LAB_CHECKS:-off}
MODEL_ID=${MODEL_ID:-us.amazon.nova-pro-v1:0} # Claude: us.anthropic.claude-sonnet-4-6
AZ_ID=use1-az4 # supported by AgentCore Runtime

output() { aws cloudformation describe-stacks --stack-name "$PREFIX-$1" \
  --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
deploy() { local name=$1; shift
  aws cloudformation deploy --stack-name "$PREFIX-$name" --template-file "infra/$name.yaml" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --tags project=$PREFIX "$@"; }
hash_of() { cat "$@" | shasum -a 256 | cut -c1-12; }
image_tag() { hash_of agent/Dockerfile agent/requirements.txt agent/*.py; }

benchmark_image() { # sets $image
  local tag bucket id s
  tag="bench-$(hash_of benchmark/Dockerfile benchmark/requirements.txt benchmark/*.py)"
  image="$(output foundation RepositoryUri):$tag"
  aws ecr describe-images --repository-name "$(output foundation RepositoryName)" --image-ids imageTag="$tag" >/dev/null 2>&1 && return
  mkdir -p .build && rm -f .build/benchmark.zip
  (cd benchmark && zip -q ../.build/benchmark.zip Dockerfile requirements.txt ./*.py)
  bucket=$(output foundation ArtifactBucket)
  aws s3 cp .build/benchmark.zip "s3://$bucket/$tag.zip"
  id=$(aws codebuild start-build --project-name "$(output foundation BuildProject)" --source-location-override "$bucket/$tag.zip" \
    --environment-variables-override name=TAG,value="$tag" --query build.id --output text)
  while :; do
    s=$(aws codebuild batch-get-builds --ids "$id" --query 'builds[0].buildStatus' --output text)
    [ "$s" = IN_PROGRESS ] || break; sleep 10
  done
  echo "Build $id: $s"; [ "$s" = SUCCEEDED ]
}

case "${1:-}" in
all) # the whole lab, without the benchmark
  for step in foundation image storage runtime data clone security; do echo "== $step"; scripts/deploy.sh $step; done ;;
foundation)
  az=$(aws ec2 describe-availability-zones --zone-ids $AZ_ID --query 'AvailabilityZones[0].ZoneName' --output text)
  s3=$(aws ec2 describe-managed-prefix-lists --filters Name=prefix-list-name,Values=com.amazonaws.$AWS_REGION.s3 \
    --query 'PrefixLists[0].PrefixListId' --output text)
  deploy foundation --parameter-overrides AvailabilityZone="$az" S3PrefixListId="$s3" ;;
image)
  tag=$(image_tag)
  if aws ecr describe-images --repository-name "$(output foundation RepositoryName)" --image-ids imageTag="$tag" >/dev/null 2>&1; then
    echo "Image $tag already built"; exit 0; fi
  mkdir -p .build && rm -f .build/agent.zip
  (cd agent && zip -q ../.build/agent.zip Dockerfile requirements.txt ./*.py)
  bucket=$(output foundation ArtifactBucket)
  aws s3 cp .build/agent.zip "s3://$bucket/agent-$tag.zip"
  id=$(aws codebuild start-build --project-name "$(output foundation BuildProject)" --source-location-override "$bucket/agent-$tag.zip" \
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
  storage() { deploy storage --parameter-overrides FoundationStack=$PREFIX-foundation OpsCodeBucket="$bucket" OpsCodeKey="$key" "$@"; }
  storage ${ALERT_EMAIL:+AlertEmail="$ALERT_EMAIL"}
  # The storage virtual machine signs its own certificate. Run this step again when it is renewed.
  storage SvmCertificate="$(scripts/demo.py ops svm-certificate | python3 -c 'import json,sys; print(json.load(sys.stdin)["certificate"])')"
  scripts/demo.py ops secure-root # before any data exists
  scripts/demo.py ops configure --volume agent_ws
  scripts/demo.py ops configure --volume golden ;;
runtime)
  deploy runtime --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage LabChecks="$LAB_CHECKS" \
    ImageUri="$(output foundation RepositoryUri):$(image_tag)" ;;
data)
  deploy data --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage ModelId="$MODEL_ID" LabChecks="$LAB_CHECKS" \
    ImageUri="$(output foundation RepositoryUri):$(image_tag)"
  scripts/demo.py ops prepare-data
  scripts/demo.py agent seed
  scripts/demo.py ops lock-data ;;
clone)
  scripts/demo.py agent publish # skills go into the golden volume before it is cloned
  deploy clone --parameter-overrides StorageStack=$PREFIX-storage
  scripts/demo.py ops agent-homes ;;
security) # audit trail, flow logs, GuardDuty, and an end date for the agents' logs
  deploy security --parameter-overrides FoundationStack=$PREFIX-foundation ThreatDetection="${GUARDDUTY:-on}"
  for g in $(aws logs describe-log-groups --log-group-name-prefix /aws/bedrock-agentcore/runtimes/agentic_fs_ --query 'logGroups[].logGroupName' --output text); do
    aws logs put-retention-policy --log-group-name "$g" --retention-in-days 90
  done ;;
benchmark) # files against MCP; needs foundation and storage
  benchmark_image
  deploy benchmark --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage ImageUri="$image"
  scripts/benchmark.py seed ;;
benchmark-remote) # adds an MCP server in another network; run 'benchmark' first
  benchmark_image
  secret=$PREFIX-mcp-tls
  if ! aws secretsmanager describe-secret --secret-id $secret >/dev/null 2>&1; then
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 90 -subj /CN=agentic-fs-mcp \
      -keyout "$tmp/key.pem" -out "$tmp/cert.pem" 2>/dev/null
    python3 -c 'import json,sys; print(json.dumps({k: open(f"{sys.argv[1]}/{k}.pem").read() for k in ("cert", "key")}))' "$tmp" >"$tmp/both.json"
    aws secretsmanager create-secret --name $secret --secret-string "file://$tmp/both.json" >/dev/null
  fi
  arn=$(aws secretsmanager describe-secret --secret-id $secret --query ARN --output text)
  cert=$(aws secretsmanager get-secret-value --secret-id $secret --query SecretString --output text | python3 -c 'import base64,json,sys; print(base64.b64encode(json.load(sys.stdin)["cert"].encode()).decode())')
  scripts/benchmark.py open-remote
  # The storage's DNS name resolves only in the network of the agents, so the servers get its address.
  nfs=$(aws fsx describe-storage-virtual-machines --query "StorageVirtualMachines[?Endpoints.Nfs.DNSName=='$(output storage NfsServer)'].Endpoints.Nfs.IpAddresses[0]" --output text)
  # Keep what works when a step fails, so that running this again continues from there.
  deploy mcp-remote --disable-rollback --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage \
    ImageUri="$image" TlsSecretArn="$arn" NfsAddress="$nfs"
  deploy benchmark --parameter-overrides FoundationStack=$PREFIX-foundation StorageStack=$PREFIX-storage ImageUri="$image" \
    RemoteUrl="$(output mcp-remote Url)" RemoteTokenArn="$(output mcp-remote TokenArn)" RemoteCert="$cert" ;;
benchmark-delete)
  for s in benchmark mcp-remote; do
    aws cloudformation delete-stack --stack-name $PREFIX-$s
    aws cloudformation wait stack-delete-complete --stack-name $PREFIX-$s
  done
  aws secretsmanager delete-secret --secret-id $PREFIX-mcp-tls --force-delete-without-recovery >/dev/null 2>&1 || true ;;
kerberos-check) # can AgentCore mount with Kerberos? Needs only foundation and image, no storage
  deploy kerberos-check --parameter-overrides FoundationStack=$PREFIX-foundation \
    ImageUri="$(output foundation RepositoryUri):$(image_tag)"
  scripts/demo.py kerberos-check ;;
kerberos-check-delete)
  aws cloudformation delete-stack --stack-name $PREFIX-kerberos-check
  aws cloudformation wait stack-delete-complete --stack-name $PREFIX-kerberos-check ;;
status)
  aws cloudformation describe-stacks --output table \
    --query "Stacks[?starts_with(StackName,'$PREFIX-')].[StackName,StackStatus]" ;;
destroy)
  read -r -p "Delete all $PREFIX stacks and their data? Type 'destroy': " answer
  [ "$answer" = destroy ] || exit 1
  bucket=$(output foundation ArtifactBucket 2>/dev/null || true)
  for s in security kerberos-check benchmark mcp-remote clone data runtime storage foundation; do
    if [ $s = foundation ] && [ -n "$bucket" ]; then # the bucket keeps old versions, which must go first
      for kind in Versions DeleteMarkers; do
        list=$(aws s3api list-object-versions --bucket "$bucket" --query "{Objects: $kind[].{Key:Key,VersionId:VersionId}}" --output json)
        case $list in *VersionId*) aws s3api delete-objects --bucket "$bucket" --delete "$list" >/dev/null ;; esac
      done
    fi
    # ONTAP keeps deleted clones for 12 hours, and refuses to delete the golden volume until they are purged.
    if [ $s = storage ] && [ -n "$(output storage FileSystemId 2>/dev/null || true)" ]; then
      echo "Purging deleted volumes from ONTAP's recovery queue"
      scripts/demo.py ops purge-deleted || echo "The purge failed. If the storage cannot be deleted now, see 'Remove' in README.md."
    fi
    echo "Deleting $PREFIX-$s"
    aws cloudformation delete-stack --stack-name "$PREFIX-$s"
    if ! aws cloudformation wait stack-delete-complete --stack-name "$PREFIX-$s"; then
      aws cloudformation describe-stack-events --stack-name "$PREFIX-$s" \
        --query "StackEvents[?ResourceStatus=='DELETE_FAILED'].[LogicalResourceId,ResourceStatusReason]" --output text | head -3
      echo "NOT REMOVED: $PREFIX-$s. What is left still costs money. See 'Remove' in README.md, then run destroy again."
      exit 1
    fi
  done
  aws secretsmanager delete-secret --secret-id $PREFIX-mcp-tls --force-delete-without-recovery >/dev/null 2>&1 || true
  echo "The bucket with the audit trail stays (agentic-fs-security-auditbucket-...). Delete it yourself if you do not need it."
  echo "FSx backups left in this Region (check for final backups, which are billed):"
  aws fsx describe-backups --query 'Backups[].[BackupId,Type,Lifecycle]' --output text ;;
*) sed -n 2,4p "$0"; exit 1 ;;
esac
