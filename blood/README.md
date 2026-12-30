<!--
SPDX-FileCopyrightText: Durant Schoon <durant.schoon@gmail.com>

SPDX-License-Identifier: MPL-2.0
-->

# The `blood` member: gafro-blood

This is the Blood member of the harness. The checkout it drives is
`gafro-blood`, a port of gafro to the Blood language. Unlike the C++ and
Rust members, it keeps no adapter source here. The checkout ships its own
contract runner, `bench/contract_main.blood`, and this repository only
builds it and runs it.

```
make benchmark-smoke IMPLEMENTATIONS=blood BLOOD_PATH=/path/to/gafro-blood
make benchmark       IMPLEMENTATIONS=blood BLOOD_PATH=/path/to/gafro-blood
python3 -m benchmark_harness.cli benchmark --profile full --implementations blood \
    --blood-path /path/to/gafro-blood --blood blood
```

## How the checkout is found

`benchmark_harness/cli.py` looks for the checkout by its marker,
`package.blood`, in the same places as every other member: `../gafro-blood`,
`../gafro-blood/gafro-blood` and `egafro-blood/gafro-blood`, each relative to
this checkout's parent and grandparent. `--blood-path` (`BLOOD_PATH=` in the
Makefile) names the checkout explicitly. `--blood` (`BLOOD=`) names the
`blood` executable; the default is `blood` on `PATH`.

## It is built from an export of `HEAD`, never in the checkout

A Blood package may contain no symbolic links. `blood build` reads the whole
package directory and refuses a symlink anywhere in it, even one git
ignores. A working checkout often carries such links: editor and tooling
overlays live beside the sources without being part of them. So the harness
never builds in the checkout:

1. It reads the checkout's revision and dirty flag with `git`.
2. It writes `git archive HEAD` into a temporary directory.
3. It runs the member's own `make bench-build` there, passing the resolved
   executable as `BLOOD=`. This keeps the build flags the member's. Today they
   are `--release --opt 3 --lto thin` by default, with `BLOOD_CPU` unset.
   `BLOOD_LTO` chooses the link-time optimisation: `thin` by default, `off`
   and `full` the other values, each recorded in the row's
   `implementation.flags` (`lto: thin`, `lto: off`, `lto: full`).
4. It runs the result, `bench/contract_main`, with `--profile`,
   `--revision`, `--dirty` and `--compiler`. The compiler is the first line
   of `blood --version`, read from within the exported package so the
   member's toolchain pin (`package.blood` `toolchain:`) applies, as it does
   to the build.

The runner prints a `gafro-benchmark-result/v1` bundle on stdout and its
progress on stderr. The two streams are kept separate, and both are
preserved in the run directory. Each row declares its own flags in
`implementation.flags`, plus `host.system` and `host.machine` from the
runner's own process. Each row's `host` object also carries
`load_average_1min`, the 1-minute load when the runner starts, and
`scalar_chain_ns`, a scalar-chain calibration timed before the first row,
whose figure tells a run on a performance core from one on an efficiency
core.

## A dirty checkout is refused

The export holds `HEAD` only. If the checkout has uncommitted changes, the
binary would not contain them, but the row would carry the checkout's
revision and a `dirty: true` flag that claims it does. Rather than measure
one tree and report another, the harness stops before building. It exits
with `gafro-blood checkout has uncommitted changes; the Blood member is
built from HEAD and would misreport them`. That is the same route as a
missing executable or a missing contract runner: the run directory keeps
a `diagnostic.txt` and publishes no comparison. To measure local edits,
commit them first, even on a scratch branch.

## What it supports

All 19 workload ids in `contracts/workloads-v1.json` are `supported`. That
includes the two `dense_geometric_product/f64/orthogonal*` rows, because
gafro-blood has an orthogonal-basis multivector. Each row checks its own
oracle before it is timed.
