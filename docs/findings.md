# Verified facts and white paper corrections

Checked 24 December 2026 against AWS documentation.

## Check before publishing white paper v0.2

| White paper says | AWS documentation says | Source |
|---|---|---|
| AgentCore Gateway defaults to 200 tool calls/s per account (sections 2 and 3B) | 2,000 TPS per gateway and per account | [limits] |
| S3 Files mounts need the same account and VPC (sections 1 and 7) | Still true for VPC mode. PUBLIC mode on platform V2 needs the same account and Region, but no subnets or security groups | [fs-config] |
| Second-generation FSx for ONTAP: 12 HA pairs, 72 GBps, 2.4M IOPS (section 3D) | Correct, but a third generation is now listed: 12 HA pairs, 216 GBps, 8.64M IOPS | [ha] |
| AgentCore supports the ONTAP NFS mount (section 4) | Self-mounted NFS is supported on V2; the page names EFS and S3 Files, not FSx for ONTAP | [mounts] |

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

## Not verified

- QoS and FPolicy behaviour on FSx for ONTAP.
- Whether deleting FSx volumes through CloudFormation leaves final backups. `deploy.sh destroy` lists any that remain.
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
