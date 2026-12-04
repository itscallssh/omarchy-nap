"""Smart nap for terminals and editors.

A terminal or editor unit holds whatever the user started in it: a shell
waiting at its prompt, or a build, a server, an AI agent. It naps only when
it is truly idle, judged from /proc of the processes in its cgroup:

  agent    an AI coding agent runs in it (anywhere in the unit, under an
           editor too). They wait on the network for long stretches with
           almost no CPU, so CPU alone would call them idle.
  job      a foreground job on one of its terminals that isn't a shell, an
           editor or a key-driven TUI waiting for input (tpgid == pgrp).
  build    a known long-running worker (cargo, make, npm, node, docker,
           ssh, tail -f, ...) started from a shell, in the foreground or the
           background. One started by an editor (a language server) doesn't
           count; its CPU still does.
  serving  one of its processes listens on a TCP port (a dev server).
  busy     the unit used more than cpuPercent of a core, or wrote output,
           at some point in the last quietSeconds.

Pure functions over a process table, so tests can feed any table.
"""

import os

SHELLS = {"bash", "zsh", "fish", "sh", "dash", "ksh", "mksh", "tcsh", "csh", "nu", "xonsh",
          "elvish", "ion", "oil", "osh", "ysh", "pwsh"}
EDITORS = {"nvim", "vim", "vi", "nano", "micro", "hx", "helix", "emacs", "emacs-nox", "kak",
           "kakoune", "ne", "joe", "mg", "jed", "code", "code-oss", "codium", "cursor", "electron",
           "zed", "zed-editor", "java", "idea", "pycharm", "goland", "clion", "webstorm",
           "rider", "rustrover", "neovide", "nvim-qt"}
# Key-driven TUIs that only redraw when a key comes in. Their CPU still counts.
IDLE_TUIS = {"less", "more", "most", "man", "btop", "htop", "top", "nvtop", "atop", "glances",
             "yazi", "ranger", "lf", "nnn", "mc", "vifm", "lazygit", "lazydocker", "tig",
             "gitui", "impala", "bluetui", "wiremix", "ncdu", "tmux", "zellij", "screen",
             "herdr", "fzf", "gum", "omarchy-menu", "walker"}
# Multiplexers: their server holds other terminals' sessions.
MULTIPLEXERS = {"tmux", "zellij", "screen", "herdr"}
AGENTS = {"claude", "codex", "opencode", "aider", "gemini", "crush", "pi", "omp", "ori", "grok",
          "openclaw", "agy", "hermes", "copilot", "cursor-agent", "muse", "kimi", "qwen", "dsh",
          "mcode", "freebuff", "kilo", "devin", "amp", "goose", "cline", "droid", "qodo",
          "omarchy-agent", "llama-server", "llama-cli", "ollama", "lms"}
WORKERS = {"cargo", "rustc", "make", "gmake", "ninja", "cmake", "meson", "gcc", "g++", "cc", "c++",
           "cc1", "cc1plus", "clang", "clang++", "ld", "lld", "mold", "go", "npm", "npx", "pnpm",
           "yarn", "bun", "bunx", "deno", "node", "nodejs", "python", "python3", "pytest", "uv",
           "pip", "ruby", "bundle", "rails", "rake", "php", "gradle", "mvn", "dotnet", "zig",
           "ghc", "stack", "cabal", "mix", "elixir", "erl", "beam.smp", "docker", "podman",
           "docker-compose", "kubectl", "ssh", "mosh-client", "sftp", "scp", "rsync", "wget",
           "curl", "yt-dlp", "ffmpeg", "terraform", "ansible", "ansible-playboo", "makepkg",
           "pacman", "yay", "paru", "git", "watch", "sleep", "timeout", "nix", "bazel", "buck2",
           "tsc", "vite", "webpack", "esbuild", "jest", "vitest", "cypress", "playwright"}
FOLLOW_FLAGS = {"-f", "-F", "--follow", "--follow=name", "--follow=descriptor"}
FOLLOWERS = {"tail", "journalctl", "less", "kubectl", "docker", "podman"}


def _base(arg):
    return os.path.basename(arg.split("\0", 1)[0]) if arg else ""


def read_proc(pid, proc="/proc"):
    """One process's row, or None once it's gone."""
    base = os.path.join(proc, str(pid))
    try:
        with open(os.path.join(base, "stat"), "rb") as fh:
            raw = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    try:
        lpar, rpar = raw.index("("), raw.rindex(")")
        comm = raw[lpar + 1:rpar]
        f = raw[rpar + 2:].split()
        row = {"pid": int(pid), "comm": comm, "state": f[0], "ppid": int(f[1]), "pgrp": int(f[2]),
               "session": int(f[3]), "tty": int(f[4]), "tpgid": int(f[5]),
               "cpu": (int(f[11]) + int(f[12]))}
    except (ValueError, IndexError):
        return None
    try:
        with open(os.path.join(base, "cmdline"), "rb") as fh:
            row["argv"] = [a.decode("utf-8", "replace") for a in fh.read(4096).split(b"\0") if a][:8]
    except OSError:
        row["argv"] = []
    row["wchar"] = 0
    try:
        with open(os.path.join(base, "io")) as fh:
            for line in fh:
                if line.startswith("wchar:"):
                    row["wchar"] = int(line.split()[1])
                    break
    except (OSError, ValueError, IndexError):
        pass
    return row


def table(pids, proc="/proc"):
    out = {}
    for pid in pids:
        row = read_proc(pid, proc)
        if row is not None:
            out[row["pid"]] = row
    return out


def names(row):
    """comm, and the basenames of argv[0] and of the script an interpreter
    runs (node /usr/bin/gemini is "gemini")."""
    out = {row.get("comm", "")}
    argv = row.get("argv") or []
    if argv:
        out.add(_base(argv[0]))
        if _base(argv[0]) in ("node", "nodejs", "bun", "deno", "python", "python3", "env", "sh", "bash"):
            for a in argv[1:3]:
                if a and not a.startswith("-"):
                    out.add(_base(a))
                    break
    out.discard("")
    return out


def is_agent(row):
    if names(row) & AGENTS:
        return True
    argv = row.get("argv") or []
    # npx @anthropic-ai/claude-code, bunx opencode-ai, and the like.
    joined = " ".join(argv[:4]).lower()
    return any(k in joined for k in ("claude-code", "@openai/codex", "opencode-ai", "@google/gemini-cli"))


def is_follow(row):
    argv = row.get("argv") or []
    return row.get("comm") in FOLLOWERS and any(a in FOLLOW_FLAGS for a in argv[1:])


def started_by_editor(row, procs):
    """Walks up to the first shell or editor inside the unit: True when an
    editor comes first (a language server, an extension host)."""
    seen = 0
    pid = row.get("ppid")
    while pid in procs and seen < 64:
        seen += 1
        parent = procs[pid]
        n = names(parent)
        if n & SHELLS:
            return False
        if n & EDITORS:
            return True
        pid = parent.get("ppid")
    return False


def holders(procs, window_pids=(), listeners=()):
    """Why this unit can't nap right now, judged from the table alone:
    (reason, pid) or ("", None). Reasons in order: agent, serving, job, build."""
    listeners = set(listeners)
    for pid, row in sorted(procs.items()):
        if is_agent(row):
            return "agent", pid
    for pid in sorted(procs):
        if pid in listeners:
            return "serving", pid
    for pid, row in sorted(procs.items()):
        if pid in window_pids or row.get("state") in ("Z", "X"):
            continue
        n = names(row)
        if row.get("tty", 0) > 0 and row.get("tpgid", -1) > 0 and row.get("pgrp") == row.get("tpgid"):
            if is_follow(row):
                return "job", pid
            # An editor's own children (language servers, :make) share its
            # process group; their CPU counts, their presence doesn't.
            if not (n & (SHELLS | EDITORS | IDLE_TUIS)) and not started_by_editor(row, procs):
                return "job", pid
    for pid, row in sorted(procs.items()):
        if pid in window_pids or row.get("state") in ("Z", "X"):
            continue
        n = names(row)
        if is_follow(row) or (n & WORKERS):
            if row.get("tty", 0) > 0 and not started_by_editor(row, procs):
                return "build", pid
    return "", None


def mux_servers(procs):
    """Multiplexer servers in the unit (no controlling terminal)."""
    return {row["comm"] for row in procs.values()
            if row.get("comm") in MULTIPLEXERS and row.get("tty", 0) == 0}


def mux_clients(procs):
    return {row["comm"] for row in procs.values()
            if row.get("comm") in MULTIPLEXERS and row.get("tty", 0) > 0}


class Activity:
    """CPU and output of one unit over time: busy if, at any reading in the
    last quiet_s, the unit used over cpu_percent of a core or wrote output
    (wchar) outside the window-owning processes."""

    def __init__(self):
        self.cpu = None        # cgroup usage_usec
        self.wchar = None
        self.t = None
        self.busy_at = None

    def feed(self, now, usage_usec, wchar, cpu_percent):
        busy = False
        if self.t is not None and now > self.t:
            dt = now - self.t
            if usage_usec is not None and self.cpu is not None:
                if (usage_usec - self.cpu) / 1e6 / dt * 100.0 > cpu_percent:
                    busy = True
            if self.wchar is not None and wchar > self.wchar:
                busy = True
        else:
            # The first reading knows nothing yet: count it as busy, so a
            # unit never naps on a single sample.
            busy = True
        if usage_usec is not None:
            self.cpu = usage_usec
        self.wchar = wchar
        self.t = now
        if busy:
            self.busy_at = now
        return busy

    def quiet_for(self, now):
        return 0.0 if self.busy_at is None else now - self.busy_at
