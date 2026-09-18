# Local validation

77 offline tests passed: 11 Xen replay/summary/control tests, 9 native-runner regressions, 13 required-counter tests, 7 summary regressions and 37 generator/controller/metric regressions. The summary-specific changes were also checked with the Xen tests after editing.

The checks cover matching build/mode/options; importing the exact native RSS and UDP map; removing unavailable CPU bits without changing the measured mappings; keeping the UDP sequence and equal aggregate rates; retaining the eight-flow UDP policy during four-flow tests; optional TCP recording and a shared single-flow prefix; mandatory counters; independent eight-queue TX qualification; record/replay behavior; refusing to overwrite a contract; and preserving the reference in captured source bundles.

Counter tests verify that missing preflight/before counters prevent traffic, missing after counters preserve raw evidence without declaring completion, missing values do not become zero, and reset/wrap/boot checks remain active.

The eight-flow target uses the completed native reference from archive `gicv4-netbench-v4-all-20260918T134912Z-433e5f.tar.gz`. Its exact source JSON SHA256 is `d37879be93e297d726d42277cac466606bc4ed7dbbbfa2320ec532d2981e72e9`.

No AWS SSH connection, hardware change, Xen hypercall or traffic run was performed locally. Live boot, IRQ and counter checks remain necessary and are part of the runner. Native and Xen have different total CPU counts; this difference is documented rather than hidden.
