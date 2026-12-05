#!/bin/bash
# Runs Nap's tests. With NAP_TEST_CGROUP=1 it also runs the real-kernel
# tests (freezer, memory.reclaim, SIGKILL recovery), which need sudo to lay
# out an app.slice the way the systemd user manager does (in a throwaway VM
# or container, not your desktop session).
#
#   tests/run.sh                        unit, state-machine and fuzz tests
#   NAP_TEST_CGROUP=1 tests/run.sh      plus the real-kernel tests
#   NAP_FUZZ_SEEDS=400 tests/run.sh     a longer fuzz run
#   python3 tests/bench/bench.py        the CPU / latency benchmark (sudo)
set -euo pipefail
cd "$(dirname "$0")"
if [[ ${NAP_TEST_CGROUP:-0} == 1 ]]; then
  base=/sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/app.slice
  for name in spin player term; do
    sudo mkdir -p "$base/app-Hyprland-$name-ab12cd.scope"
  done
  # The memory and cpu controllers down to the app units, as systemd enables
  # them, so memory.reclaim exists. Best effort: some containers refuse.
  d=/sys/fs/cgroup
  for part in user.slice user-$(id -u).slice user@$(id -u).service app.slice; do
    sudo sh -c "echo +memory +cpu > $d/cgroup.subtree_control" 2>/dev/null || true
    d=$d/$part
  done
  sudo chown -R "$(id -u):$(id -g)" /sys/fs/cgroup/user.slice
fi
python3 -m unittest -v test_smart test_napd test_instances test_serving test_recovery \
  test_away test_terminals test_messenger test_memory_energy test_special test_split test_review5 test_fuzz test_real15
node model.test.js
