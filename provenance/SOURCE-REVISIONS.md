# Tested Xen source revisions

| Measurements | Recorded source revision |
| --- | --- |
| NVMe OFF and ON | `aec76182a69a2d6661f41d884b22eb5ed1027bfc` |
| Network BASE | `856904bb004eec8fb06fecf3ade59e75ed4c2e48` |
| Network OFF and ON | `aec76182a69a2d6661f41d884b22eb5ed1027bfc` |
| Supporting mainline/GICv3 FVP controls | `6a21252a742ec021a814e124b88d273da37065db` |

The network builds also used local instrumentation changes. Their hashes are recorded as `source_overlay_sha256` in [network-base.json](builds/network-base.json) and [network-gicv4.json](builds/network-gicv4.json). The commit hashes alone do not include those changes. NVMe used the source revision recorded in [nvme.json](builds/nvme.json), without an uncommitted patch.

The complete configurations and compiler/build records are in [builds/](builds/). Build IDs are kept there to match the original logs to the binaries used in testing. The published source below includes the network instrumentation changes.

FVP source revisions come from the saved host metadata. Some Xen tool queries inside Dom0 failed; the raw errors are retained with those runs. The older scheduler diagnostic notes refer to the instrumented revision `022d4709fc`.

## Published source

These branches contain the tested source, including the network instrumentation. Published NVMe/GICv4 commit IDs differ from the recorded IDs after a commit-metadata correction; the source trees are unchanged. Original build records above are retained. The network tips additionally commit the instrumentation overlays used for those builds.

| Measurements | Branch | Pinned source |
| --- | --- | --- |
| NVMe OFF/ON | [gicv4-bench-v3-nvme](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-nvme) | [22ba7e5f0b9b](https://github.com/xakep-amatop/xen/tree/22ba7e5f0b9b1888a8029134f4c50ae474d46626) |
| Network OFF/ON | [gicv4-bench-v3](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3) | [2b54d02e5bb6](https://github.com/xakep-amatop/xen/tree/2b54d02e5bb6c038396c8aae5bd9dad00cc3697e) |
| Network BASE | [gicv4-bench-v3-base](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-base) | [3ca5b5197ebd](https://github.com/xakep-amatop/xen/tree/3ca5b5197ebdba070637d5f64934d478ef8988ed) |

The tested series extends the GICv4.0 RFC with GICv4.1 ITS commands, vPE table and residency handling, default doorbells, direct vSGIs and interrupt-state fixes. These results apply to the extended series.

[Additional changes after the rebased GICv4.0 part](https://github.com/xakep-amatop/xen/compare/c368b2ece40787d3fa333b1b824e0dc89dd585c9...2b54d02e5bb6c038396c8aae5bd9dad00cc3697e).
