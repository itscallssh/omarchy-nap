# Benchmark results

One run of `python3 tests/bench/bench.py --seconds 12`, 2026-12-04, in a 2-CPU aarch64 Linux 6.12 VM
with a fake Hyprland and synthetic apps: a sandbox, not a desktop. Real apps on a real desktop will differ,
mostly in how much they use while hidden; `nap proof` measures your own.

CPU use, in % of one core, measured over 12 s per phase from each app's cgroup cpu.stat:

| app | Nap off | napping | saved | dozing (messenger tier) | saved |
|---|---:|---:|---:|---:|---:|
| busy | 99.89 | 7.96 | 92% | 38.30 | 62% |
| timer | 3.01 | 0.25 | 92% | 0.51 | 83% |
| idle | 0.00 | 0.00 | - | 0.00 | - |
| network | 0.04 | 0.01 | - | 0.01 | - |

napd's own CPU while everything naps: 0.24% of a core (napping), 0.33% (dozing).

Message round trip to the network app (ms): | p50 | p95 | max |
|---|---:|---:|---:|
| off | 0 | 0 | 0 |
| nap | 0 | 2503 | 2504 |
| doze | 0 | 1001 | 1001 |

Wake latency, Hyprland workspace event -> app running again: p50 1 ms, p95 2 ms, max 2 ms (n=15).
Wake latency, bare kernel thaw (cgroup.freeze 0) -> app running: p50 0 ms, p95 0 ms, max 0 ms (n=40).

Kernel 6.12.110+, aarch64, 2 CPUs.
