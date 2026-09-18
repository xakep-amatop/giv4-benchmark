# AWS specification used in the combined report

Source: [Amazon EBS-optimized instance types](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ebs-optimized.html), AWS documentation.

The c7g.metal row specifies maximum EBS performance of 20,000 Mbit/s, 2,500 MB/s and 80,000 IOPS. The documentation characterizes IOPS using 16 KiB requests. The NVMe measurements in this package use 4 KiB reads and show approximately 80.1k IOPS at total QD48/64. This is consistent with the instance-level IOPS ceiling. The saved primary-volume metadata independently records 80,000 provisioned IOPS.

The report uses this specification to explain the constraint on peak throughput. It does not infer a hidden throttling counter or claim that every lower-QD result is limited by this ceiling.
