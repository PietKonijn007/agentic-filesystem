# Verified facts and white paper corrections

Checked 24 December 2026 against AWS documentation.

## Check before publishing white paper v0.2

| White paper says | AWS documentation says | Source |
|---|---|---|
| AgentCore Gateway defaults to 200 tool calls/s per account (sections 2 and 3B) | 2,000 TPS per gateway and per account | [limits] |
| S3 Files mounts need the same account and VPC (sections 1 and 7) | Still true for VPC mode. PUBLIC mode on platform V2 needs the same account and Region, but no subnets or security groups | [fs-config] |
| Second-generation FSx for ONTAP: 12 HA pairs, 72 GBps, 2.4M IOPS (section 3D) | Correct, but a third generation is now listed: 12 HA pairs, 216 GBps, 8.64M IOPS | [ha] |
| AgentCore supports the ONTAP NFS mount (section 4) | Self-mounted NFS is supported on V2; the page names EFS and S3 Files, not FSx for ONTAP. Confirmed by our own test, see below | [mounts] |

## Confirmed

- Session storage: preview, 1 GB per session, 14-day idle expiry, reset on version update. [limits] [fs-config]
- Session: 15 minutes idle by default, 8 hours maximum by default. [limits]
- Gateway tool-call payload: 6 MB. [limits]
- Self-mounting needs platform V2, root (`USER 0`) and VPC access to TCP 2049. [mounts]
- S3 access points for ONTAP: one UNIX or Windows identity each; both the access point policy and the file system must allow the request; ONTAP 9.17.1 or later; same account and Region. [s3ap] [s3ap-limits]
- ARP: no extra cost, no learning period on FlexVol volumes, automatic locked snapshots. [arp]

- Smallest FSx for ONTAP: 1,024 GiB SSD per HA pair; 128 MBps on SINGLE_AZ_1. [fsx-api] [fsx-cfn]
- FlexClone is available natively on `AWS::FSx::Volume` through `CloneConfiguration` (live CloudFormation schema).
- AgentCore Runtime in us-east-1 supports use1-az1, az2, az4 and az6 (az6 on V2 only). [vpc]

- ONTAP export rules: with `rorule none`, a client whose security type is not listed reads as the anonymous user set by `-anon`; `rwrule never` blocks all writes. NetApp CLI reference, `vserver export-policy rule create`.

## Mount on the first request, not at startup

AgentCore starts sessions from a copy of a started container. An NFS mount made at startup is copied with it, so many
sessions share one connection and identity. Mount on the first request, and give each session its own host name first.
The finance and marketing agents do this. See [the benchmark](benchmark/README.md).

## Test results, 24 December 2026

Single runs on the smallest system with small sample data.

| Test | Result |
|---|---|
| Mount FSx for ONTAP from an AgentCore container (V2, NFSv4.1) | Works. 3.6 s first mount; later sessions 0.1 to 4.2 s |
| Root squash | Root in the container cannot write |
| Persistence | A new session read the file left by a stopped session |
| Rollback after deleting all files | Restored in 1.2 s |
| Data by identity | Finance and marketing each read only shared files and their own folder; no writes |
| Marketing agent claims the finance user ID | Still denied |
| Same claim from the platform subnet (standard AUTH_SYS) | Payroll was readable |
| Department agent mounts the private workspace volume | Denied |
| Search 204 files | 4,042,770 characters scanned, 432 returned |
| FlexClone | Contains golden data; changes do not reach the parent |
| Agent changes, adds or replaces a skill in its home | Denied |
| Agent mounts the other agent's home | Denied, both ways |
| Finance agent (LangChain, Nova Pro) reviews 2027 contracts | Correct: 8 contracts, 287,300 a year; report saved |
| New conversation, answer from memory | Same figures, without opening the contract data |
| New session continues the conversation | Loaded 8 messages; correct follow-up answer |
| Marketing agent reads the same shared register | Same figures |
| Finance reads campaigns, marketing reads payroll | Agent tried; file system denied |
| False fact, then restore of `finance_home` | Fact gone in 1.2 s, earlier work kept, marketing unchanged |

### Parallel agents need unique NFS client names

With the default hostname, 11 of 32 parallel sessions failed to mount ("Protocol not
supported", "Operation not permitted"). After each session set a unique hostname before
mounting, 48 of 48 succeeded. The likely cause is that microVMs present the same NFSv4
client identity; the original hostnames were not recorded. Worth adding to white paper section 4.

### Agent quality needs its own checks

The first version in AWS wrongly reported no contracts for 2027 and claimed a report it had not
saved. Fixes: the CSV tool shows an example row when nothing matches and supports comparisons,
and the program checks that the report exists. In the last local round, 6 of 6 runs had correct
key figures. Nova Pro still sometimes skips a skill step, such as reading the spending policy.

### Deleting a volume leaves a backup

Each of the five clone volumes deleted through CloudFormation left a final FSx backup, which is billed.

### Deleted clones block the golden volume for 12 hours

Seen while removing the lab on 24 December 2026. FSx refused to delete the golden volume ("one or more clones") although
its clones were gone: ONTAP keeps deleted volumes in a recovery queue for 12 hours, and a deleted clone still counts.
Purging the queue as `fsxadmin` through ONTAP's REST interface solved it. `scripts/deploy.sh destroy` now does this.

## Not verified

- `destroy` with the built-in purge, in a complete run on AWS. The same purge calls worked by hand.
- The agent with Claude. The account's Claude models answered "not available for this account".

- QoS and FPolicy behaviour on FSx for ONTAP.
- Whether an NFS mount survives an AgentCore stop and resume. Remount on every new microVM.

## Cost estimate

us-east-1 example rates from [pricing]: $0.125/GB-month SSD and $0.72/MBps-month, Single-AZ.
At the minimum size: 1,024 x 0.125 + 128 x 0.72 = about $220/month, or $0.30/hour.
VPC endpoints, AgentCore and Bedrock usage are extra.

[limits]: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/bedrock-agentcore-limits.html
[fs-config]: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-filesystem-configurations.html
[mounts]: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-fuse-mounts.html
[ha]: https://docs.aws.amazon.com/fsx/latest/ONTAPGuide/HA-pairs.html
[s3ap]: https://docs.aws.amazon.com/fsx/latest/ONTAPGuide/s3-ap-manage-access-fsxn.html
[s3ap-limits]: https://docs.aws.amazon.com/fsx/latest/ONTAPGuide/access-point-for-fsxn-restrictions-limitations-naming-rules.html
[arp]: https://docs.aws.amazon.com/fsx/latest/ONTAPGuide/ARP.html
[fsx-api]: https://docs.aws.amazon.com/fsx/latest/APIReference/API_CreateFileSystem.html
[fsx-cfn]: https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-fsx-filesystem-ontapconfiguration.html
[vpc]: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-vpc.html
[pricing]: https://aws.amazon.com/fsx/netapp-ontap/pricing/
