#!/bin/bash
# Runs Nap's tests. With NAP_TEST_CGROUP=1 it also runs the real-freezer
# integration tests, which need sudo to lay out an app.slice the way the
# systemd user manager does (in a throwaway VM or container).
set -euo pipefail
cd "$(dirname "$0")"
if [[ ${NAP_TEST_CGROUP:-0} == 1 ]]; then
  base=/sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/app.slice
  for name in spin player term; do
    sudo mkdir -p "$base/app-Hyprland-$name-ab12cd.scope"
  done
  sudo chown -R "$(id -u):$(id -g)" /sys/fs/cgroup/user.slice
fi
python3 -m unittest -v test_smart test_napd test_instances test_serving test_recovery
