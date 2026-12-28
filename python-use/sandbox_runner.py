#!/usr/bin/env python3
"""
Audit-hook sandbox for run_python.

Invoked as: python -I sandbox_runner.py <workspace> <script>

The source screen in agent/tools/guardrails.js rejects obvious escape hatches,
but a regex can always be bypassed. This runner installs a CPython audit hook
before the user script runs, enforcing at runtime:
  - reads only from the workspace, the Python runtime and safe system paths
    (no .env, SQLite DBs, source tree, other users' workspaces, /proc secrets)
  - writes/mutations only inside the workspace
  - no network sockets / DNS lookups
  - no subprocesses, exec/fork, ctypes native loads
It works on macOS and Linux even when bubblewrap is unavailable; on Linux with
bwrap it runs as an additional layer inside the namespace sandbox.
"""
import os
import runpy
import sys
import traceback


def _real(path):
    try:
        return os.path.realpath(path)
    except Exception:
        return os.path.abspath(path)


def _within(path, root):
    if path == root:
        return True
    return path.startswith(root + os.sep)


def _build_roots(workspace):
    read_roots = [workspace]
    write_roots = [workspace]

    # Python runtime + venv (read-only).
    for candidate in (
        sys.prefix,
        sys.base_prefix,
        sys.exec_prefix,
        sys.base_exec_prefix,
        os.path.dirname(os.__file__),
    ):
        if candidate:
            read_roots.append(_real(candidate))

    # System runtime paths that interpreters/libraries need to read. Never
    # include all of /etc or /proc: they can contain secrets or other
    # processes' environment.
    safe_system = [
        "/usr",
        "/lib",
        "/lib64",
        "/bin",
        "/sbin",
        "/etc/ssl",
        "/etc/ca-certificates",
        "/etc/localtime",
        "/etc/ld.so.cache",
        "/usr/share/zoneinfo",
        "/dev/null",
        "/dev/urandom",
        "/dev/random",
        "/proc/cpuinfo",
        "/proc/meminfo",
    ]
    for candidate in safe_system:
        if os.path.exists(candidate):
            read_roots.append(_real(candidate))
            if candidate in ("/dev/null", "/dev/urandom", "/dev/random"):
                write_roots.append(_real(candidate))

    # A few /proc/self files are needed by NumPy/OpenBLAS; allow only exact
    # files, never the whole /proc tree or /proc/<pid>/environ.
    proc_self = _real("/proc/self") if os.path.exists("/proc/self") else None
    if proc_self:
        for name in ("status", "maps", "stat", "statm", "cgroup", "mountinfo", "auxv"):
            candidate = _real(os.path.join(proc_self, name))
            if os.path.exists(candidate):
                read_roots.append(candidate)

    return [_real(r) for r in read_roots if r], [_real(r) for r in write_roots if r]


def _path_variants(value):
    """Yield string paths for str/bytes/PathLike/non-fd values."""
    if isinstance(value, int):
        return []
    try:
        if isinstance(value, bytes):
            text = os.fsdecode(value)
        else:
            text = os.fspath(value)
            if isinstance(text, bytes):
                text = os.fsdecode(text)
    except Exception:
        return []
    if not text:
        return []
    return [text]


def _is_write_open(mode, flags):
    if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
        return True
    if isinstance(flags, int):
        write_bits = (
            getattr(os, "O_WRONLY", 1)
            | getattr(os, "O_RDWR", 2)
            | getattr(os, "O_CREAT", 64)
            | getattr(os, "O_TRUNC", 512)
            | getattr(os, "O_APPEND", 1024)
        )
        if flags & write_bits:
            return True
    return False


class SandboxViolation(PermissionError):
    pass


def main():
    argv = sys.argv[1:]
    if len(argv) < 2:
        print("run_python sandbox: missing workspace or script", file=sys.stderr)
        return 2
    workspace = _real(argv[0])
    script = _real(argv[1])
    script_args = argv[2:]

    if not _within(script, workspace):
        print("run_python sandbox blocked: script is outside the workspace", file=sys.stderr)
        return 1

    read_roots, write_roots = _build_roots(workspace)

    def is_readable(path):
        for root in read_roots:
            if _within(path, root):
                return True
        return False

    def is_writable(path):
        for root in write_roots:
            if _within(path, root):
                return True
        return False

    def deny(message):
        raise SandboxViolation("run_python sandbox blocked: " + message)

    def check_read(value, what="path"):
        for raw in _path_variants(value):
            path = _real(raw)
            if not is_readable(path):
                deny("read outside allowed paths: " + str(raw))

    def check_write(value, what="path"):
        for raw in _path_variants(value):
            path = _real(raw)
            if not is_writable(path):
                deny("write outside workspace: " + str(raw))

    blocked_events = {
        "socket.connect",
        "socket.bind",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.sethostname",
        "urllib.Request",
        "http.client.connect",
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.posix_spawn",
        "os.spawn",
        "os.fork",
        "os.forkpty",
        "pty.spawn",
        "ctypes.dlopen",
        "ctypes.dlsym",
        "os.startfile",
        "webbrowser.open",
    }

    def audit_hook(event, args):
        # ctypes is screened out of user code by the source guard, but NumPy
        # legitimately imports ctypes internally (on Windows that loads the
        # bare system DLL name "kernel32"). Allow bare system DLL names and
        # loads from inside the allowed read roots (venv / Python prefix);
        # anything with a path outside those roots is still denied.
        if event == "ctypes.dlopen":
            raw = args[0] if args else None
            text = None
            try:
                if isinstance(raw, bytes):
                    text = os.fsdecode(raw)
                elif raw is not None:
                    text = os.fspath(raw)
                    if isinstance(text, bytes):
                        text = os.fsdecode(text)
            except Exception:
                text = None
            if text is None or ("/" not in text and "\\" not in text and os.sep not in text):
                return
            check_read(text)
            return
        if event == "ctypes.dlsym":
            return
        if event in blocked_events:
            deny(event)
            return

        if event == "open":
            path, mode, flags = args
            if isinstance(path, int):
                if _is_write_open(mode, flags):
                    # Reopening an inherited fd for writing is never needed.
                    deny("writable fd reopen")
                return
            if _is_write_open(mode, flags):
                check_write(path)
            else:
                check_read(path)
            return

        if event in ("os.listdir", "os.scandir"):
            check_read(args[0])
            return

        if event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.truncate", "os.utime"):
            check_write(args[0])
            return

        if event in ("os.rename", "os.replace", "os.link", "os.symlink"):
            check_write(args[0])
            check_write(args[1])
            return

        if event == "shutil.rmtree":
            check_write(args[0])
            return

    os.chdir(workspace)
    # Keep the historical import semantics: script directory (and workspace)
    # are importable, but nothing else from the host project is.
    sys.path.insert(0, os.path.dirname(script))
    if workspace not in sys.path:
        sys.path.insert(0, workspace)
    sys.argv = [script] + script_args

    sys.addaudithook(audit_hook)

    status = 0
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None:
            status = 0
        elif isinstance(code, int):
            status = code
        else:
            print(code, file=sys.stderr)
            status = 1
    except SandboxViolation as exc:
        print(str(exc), file=sys.stderr)
        status = 1
    except BaseException:
        traceback.print_exc()
        status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
