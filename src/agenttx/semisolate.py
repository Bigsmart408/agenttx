"""Shared/incremental semisolate pool backed by binpash/try -N DIR."""
from __future__ import annotations
import base64, hashlib, json, os, pwd, re, shlex, shutil, signal, stat, struct, subprocess, tempfile, time, threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple
from . import bpf_trace
from .effects import SummaryEntry, diff_summaries, parse_try_summary
from .ledger import Effect, EffectKind
from .layers import LayerStore, _remove_overlay_tree
from .snapshot import _try_reflink
from .file_index import UpperdirTopology
from .object_identity import HardlinkGroup
from .trace import parse_strace_effects

_WHITEOUT_DIGEST = "<agenttx:whiteout>"
# ``bpf_persistent`` is retained as a compatibility spelling for saved
# sessions; both names select the same session-persistent tracer.  The removed
# per-step attach implementation is not restored by this alias.
_TRACE_BACKENDS = ("auto", "strace", "bpf", "bpf_persistent")
_BPF_MARKER_PREFIX = ".agenttx-bpf-marker-"
_BPF_MARKER_HOLD = "hold"
_BPF_MARKER_GO = "go"
_CAPTURE_CAP_CHARS = 8_000_000
_MAX_BPF_WORKER_ATTEMPTS = 3
_WORKER_SHUTDOWN_TIMEOUT_S = 30
_TRY_PROBE_CACHE: Dict[Tuple[str, int], Tuple[bool, str]] = {}
_TRY_PROBE_LOCK = threading.Lock()


class _WorkerNotDispatched(RuntimeError):
    """Known pre-dispatch worker failure for which one-shot retry is safe."""


class _WorkerCommandUncertain(RuntimeError):
    """Worker failed after dispatch may have executed the command."""



def _drain_capped(stream, max_chars: int) -> str:
    """Read a pipe to EOF while keeping at most max_chars in memory."""
    chunks: List[str] = []
    total = 0
    truncated = False
    while True:
        buf = stream.read(65536)
        if not buf:
            break
        if total >= max_chars:
            truncated = True
            continue
        remain = max_chars - total
        chunks.append(buf[:remain])
        total += min(len(buf), remain)
        if len(buf) > remain:
            truncated = True
    text_out = "".join(chunks)
    if truncated:
        text_out += "\n[agenttx: output truncated]\n"
    return text_out


def _kill_session(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


def _iter_upper_entries(
    directory: Path, *, with_stat: bool = False, raw_paths: bool = False, observer=None
) -> Iterator:
    """Walk an unmounted upperdir without losing mode-000 descendants."""
    original_mode = stat.S_IMODE(os.lstat(directory).st_mode)
    access_mode = original_mode | stat.S_IRUSR | stat.S_IXUSR
    changed_mode = access_mode != original_mode
    if changed_mode:
        os.chmod(directory, access_mode)
    try:
        if observer is not None:
            observer(directory, original_mode)
        with os.scandir(directory) as scan:
            entries = list(scan)
        for entry in entries:
            path = entry.path if raw_paths else Path(entry.path)
            try:
                entry_stat = entry.stat(follow_symlinks=False)
                mode = entry_stat.st_mode
            except FileNotFoundError:
                # A background service may unlink a temporary path after
                # scandir. It is absent from the observed filesystem state.
                continue
            yield (path, entry_stat) if with_stat else path
            if stat.S_ISDIR(mode):
                try:
                    yield from _iter_upper_entries(
                        path, with_stat=with_stat, raw_paths=raw_paths, observer=observer
                    )
                except FileNotFoundError:
                    if os.path.lexists(path):
                        raise
    finally:
        if changed_mode:
            try:
                os.chmod(directory, original_mode)
            except FileNotFoundError:
                pass


def _grant_upper_commit_access(
    directory: Path, modes: Dict[Path, int], visitor=None
) -> None:
    directory_stat = os.lstat(directory)
    directory_mode = stat.S_IMODE(directory_stat.st_mode)
    accessible_mode = (
        directory_mode | stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
    )
    if accessible_mode != directory_mode:
        modes[directory] = directory_mode
        os.chmod(directory, accessible_mode)

    with os.scandir(directory) as scan:
        entries = list(scan)
    for entry in entries:
        path = entry.path
        entry_stat = entry.stat(follow_symlinks=False)
        entry_mode = entry_stat.st_mode
        if visitor is not None:
            visitor(path, entry_stat)
        if stat.S_ISDIR(entry_mode):
            _grant_upper_commit_access(path, modes, visitor)
        elif stat.S_ISREG(entry_mode):
            original_mode = stat.S_IMODE(entry_mode)
            readable_mode = original_mode | stat.S_IRUSR
            if readable_mode != original_mode:
                modes[path] = original_mode
                os.chmod(path, readable_mode)


def _restore_upper_modes(modes: Dict[Path, int]) -> None:
    for path, mode in sorted(
        modes.items(),
        key=lambda item: os.fspath(item[0]).count("/"),
        reverse=True,
    ):
        try:
            os.chmod(path, mode)
        except FileNotFoundError:
            continue


def _hash_regular_preserving_mode(path: Path, mode: int, prefix: bytes) -> str:
    original_mode = stat.S_IMODE(mode)
    readable_mode = original_mode | stat.S_IRUSR
    changed_mode = readable_mode != original_mode
    if changed_mode:
        os.chmod(path, readable_mode)
    try:
        digest = hashlib.sha256(prefix)
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    finally:
        if changed_mode:
            os.chmod(path, original_mode)


def _default_try_bin() -> Path:
    root = Path(__file__).resolve().parents[2]
    wrapper = root / "scripts" / "try-wrapper.sh"
    if wrapper.exists():
        return wrapper
    raise FileNotFoundError("scripts/try-wrapper.sh not found")


def _probe_try_backend(try_bin: Path, workspace: Path) -> tuple[bool, str]:
    """Return whether try can execute one no-op in this host namespace."""
    if os.environ.get("AGENTTX_ASSUME_TRY_AVAILABLE") == "1":
        return True, "validated by parent supervisor"
    key = (str(try_bin.resolve()), os.geteuid())
    with _TRY_PROBE_LOCK:
        cached = _TRY_PROBE_CACHE.get(key)
        if cached is not None:
            return cached
        probe = Path(tempfile.mkdtemp(prefix="agenttx-try-probe-", dir="/tmp"))
        sandbox = probe / "sandbox"
        sandbox.mkdir()
        try:
            env = {**os.environ, "PWD": str(workspace)}
            probe_timeout = float(os.environ.get("AGENTTX_TRY_PROBE_TIMEOUT_S", "90"))
            result = subprocess.run(
                [str(try_bin), "-N", str(sandbox), "--", "/bin/true"],
                cwd=str(workspace), env=env, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                timeout=probe_timeout, check=False,
            )
            detail_lines = (result.stderr or result.stdout or "").strip().splitlines()
            detail = detail_lines[-1] if detail_lines else f"rc={result.returncode}"
            outcome = (result.returncode == 0, detail)
            if outcome[0]:
                _TRY_PROBE_CACHE[key] = outcome
            return outcome
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            try:
                _remove_overlay_tree(probe)
            except OSError:
                # A just-exited try process can briefly retain entries under
                # its temporary root. Probe cleanup must not replace a valid
                # execution result with an unrelated teardown exception.
                shutil.rmtree(probe, ignore_errors=True)

def _descendant_pids(root: int) -> set:
    """Return `root` and every live descendant pid, walked from /proc.

    The eBPF tracer's syscall tracepoints are global, so the userspace parser
    needs the seed's process tree to filter events.  The walk runs when the
    probes have attached (ATXBPF_READY): the try sandbox's setup forks happen
    before attach and are invisible to in-kernel fork tracking, so they must
    be discovered here; forks after the snapshot are recovered from traced
    clone/fork/vfork/clone3 exits in the parser.
    """
    seen = {root}
    frontier = [root]
    while frontier:
        pid = frontier.pop()
        try:
            tids = os.listdir(f"/proc/{pid}/task")
        except OSError:
            continue
        for tid in tids:
            try:
                with open(f"/proc/{pid}/task/{tid}/children", "r") as handle:
                    children = [int(item) for item in handle.read().split()]
            except OSError:
                continue
            for child in children:
                if child not in seen:
                    seen.add(child)
                    frontier.append(child)
    return seen


@dataclass
class StepResult:
    step_index: int
    returncode: int
    stdout: str
    stderr: str
    summary_before: Dict[str, SummaryEntry]
    summary_after: Dict[str, SummaryEntry]
    duration_s: float
    effects: List[Effect] = field(default_factory=list)
    tracer: Optional[str] = None

@dataclass
class SharedSemisolate:
    workspace: Path
    try_bin: Path = field(default_factory=_default_try_bin)
    sandbox_dir: Optional[Path] = None
    hide_network: bool = False
    trace_reads: bool = True
    trace_backend: str = "auto"
    _owns_sandbox: bool = False
    _step_count: int = 0
    _closed: bool = False
    _cached_summary: Dict[str, SummaryEntry] = field(default_factory=dict)
    _cached_digests: Dict[str, str] = field(default_factory=dict)
    _upper_topology: Optional[UpperdirTopology] = field(default=None, repr=False)
    _cmd_script: Optional[Path] = None
    persistent_worker: bool = True
    tool_user: Optional[str] = None
    _worker_process: Optional[subprocess.Popen] = None
    _worker_script: Optional[Path] = None
    _worker_strace_path: Optional[Path] = None
    _worker_strace_offset: int = 0
    _worker_strace_state: dict = field(default_factory=dict)
    _pending_snapshot_changes: Optional[List[str]] = None
    _worker_crash_once: bool = False
    _worker_failure_count: int = 0
    _bpf_state: Optional[dict] = None
    # The sole eBPF backend is session-persistent.  The former per-step
    # attach implementation was removed because its teardown dominated every
    # short command and was not a meaningful production mode.
    _bpf_persistent_proc: Optional[subprocess.Popen] = None
    _bpf_persistent_seed: Optional[int] = None
    _bpf_persistent_lines: List[str] = field(default_factory=list)
    _bpf_persistent_lock: threading.Lock = field(default_factory=threading.Lock)
    _bpf_persistent_reader: Optional[threading.Thread] = None
    layers: Optional[LayerStore] = None

    def __post_init__(self) -> None:
        self.workspace = Path(self.workspace).resolve()
        if self.tool_user is not None:
            if os.geteuid() != 0:
                raise RuntimeError('tool_user requires a root namespace coordinator')
            account = pwd.getpwnam(self.tool_user)
            if account.pw_uid == 0:
                raise ValueError('tool_user must be an original non-root task account')
        self.try_bin = Path(self.try_bin)
        if self.trace_backend not in _TRACE_BACKENDS:
            raise ValueError(
                f"trace_backend must be one of {_TRACE_BACKENDS}, "
                f"got {self.trace_backend!r}"
            )
        if self.trace_reads:
            strace_present = shutil.which("strace") is not None
            if self.trace_backend == "strace" and not strace_present:
                raise RuntimeError(
                    "automatic dependency tracing requires strace; "
                    "construct SharedSemisolate(trace_reads=False) to opt out"
                )
            if self.trace_backend in {"bpf", "bpf_persistent"}:
                static_ok, static_detail = bpf_trace.bpf_static_available()
                if not static_ok:
                    raise RuntimeError(
                        "automatic dependency tracing requires a working eBPF "
                        f"tracer; construct SharedSemisolate(trace_reads=False) "
                        f"to opt out. bpf probe: {static_detail}"
                    )
            elif not strace_present and not bpf_trace.bpf_static_available()[0]:
                raise RuntimeError(
                    "automatic dependency tracing requires strace or a "
                    "working eBPF tracer; construct "
                    "SharedSemisolate(trace_reads=False) to opt out"
                )
        if self.sandbox_dir is None:
            self.sandbox_dir = Path(tempfile.mkdtemp(prefix="agenttx-sandbox-", dir="/tmp"))
            self._owns_sandbox = True
        if self.layers is None:
            self.layers = LayerStore(self.sandbox_dir / "layers", defer_materialization=True)
        else:
            self.sandbox_dir = Path(self.sandbox_dir)
            self.sandbox_dir.mkdir(parents=True, exist_ok=True)

        try_ok, detail = _probe_try_backend(self.try_bin, self.workspace)
        if not try_ok:
            raise RuntimeError(
                "try overlay backend is unavailable; run the AgentTX runtime "
                f"with root on this host. try probe: {detail}"
            )
        if self.layers is None:
            self.layers = LayerStore(self.sandbox_dir / "layers", defer_materialization=True)

    @property
    def session_dir(self) -> Path:
        assert self.sandbox_dir is not None
        return self.sandbox_dir

    def _run_try(
        self,
        args: Sequence[str],
        cwd: Optional[Path] = None,
        timeout_s: Optional[float] = None,
    ) -> subprocess.CompletedProcess:
        start_dir = Path(cwd or self.workspace).resolve()
        env = os.environ.copy()
        # Upstream try records its chroot START_DIR from the shell's $PWD.
        # subprocess cwd= changes the kernel cwd but deliberately leaves the
        # inherited environment untouched, so a stale PWD would make commands
        # start in the benchmark runner/repository instead of the workspace.
        env["PWD"] = str(start_dir)
        argv = [str(self.try_bin), *args]
        proc = subprocess.Popen(
            argv,
            cwd=str(start_dir),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        stdout_box: List[str] = []
        stderr_box: List[str] = []

        def _reader(src, dest: List[str]) -> None:
            dest.append(_drain_capped(src, _CAPTURE_CAP_CHARS) if src is not None else "")

        t_out = threading.Thread(target=_reader, args=(proc.stdout, stdout_box), daemon=True)
        t_err = threading.Thread(target=_reader, args=(proc.stderr, stderr_box), daemon=True)
        t_out.start()
        t_err.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_session(proc)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        t_out.join(timeout=20)
        t_err.join(timeout=20)
        stdout = stdout_box[0] if stdout_box else ""
        stderr = stderr_box[0] if stderr_box else ""
        if timed_out:
            returncode = 124
            stderr = (stderr + f"\nexternal harness timeout after {float(timeout_s):.1f}s").strip()
        else:
            returncode = 1 if proc.returncode is None else proc.returncode
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    # ------------------------------------------------------------------
    # Trace backend selection (strace vs eBPF)
    # ------------------------------------------------------------------

    def _resolve_step_backend(self) -> Tuple[str, str]:
        """Choose the tracing backend for this step; fails closed."""
        if self.trace_backend == "strace":
            return "strace", "strace"
        self._ensure_bpf_state()
        assert self._bpf_state is not None
        if self._bpf_state["available"]:
            return "bpf", self._bpf_state["detail"]
        if self.trace_backend in {"bpf", "bpf_persistent"}:
            raise RuntimeError(
                f"trace backend {self.trace_backend!r} requested but eBPF tracing is "
                f"unavailable: {self._bpf_state['detail']}"
            )
        return "strace", "strace (eBPF unavailable)"

    def _ensure_bpf_state(self) -> None:
        """Attach-precheck the eBPF tracer once per session and cache it."""
        if self._bpf_state is not None:
            return
        script, resolved, detail = bpf_trace.resolve_bpf_script()
        self._bpf_state = {
            "available": bool(script),
            "script": script,
            "resolved": resolved,
            "detail": detail,
        }

    def _persistent_bpf_read_loop(self, process: subprocess.Popen) -> None:
        """Drain a long-lived bpftrace stdout pipe without blocking steps."""
        stream = process.stdout
        if stream is None:
            return
        try:
            for line in iter(stream.readline, ""):
                with self._bpf_persistent_lock:
                    self._bpf_persistent_lines.append(line)
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _persistent_bpf_snapshot(self) -> List[str]:
        with self._bpf_persistent_lock:
            return list(self._bpf_persistent_lines)

    def _start_persistent_bpf(self, seed: int) -> None:
        """Attach bpftrace once for the session's persistent worker.

        The generated script still emits global tracepoint events.  Per-step
        process-tree snapshots and the existing parser provide the isolation
        boundary, while the reader thread keeps the tracer alive between
        commands and avoids a per-step SIGINT/attach cycle.
        """
        self._ensure_bpf_state()
        assert self._bpf_state is not None and self._bpf_state["script"]
        if (
            self._bpf_persistent_proc is not None
            and self._bpf_persistent_proc.poll() is None
            and self._bpf_persistent_seed == seed
        ):
            return
        self._stop_persistent_bpf()
        binary = bpf_trace.bpftrace_binary()
        assert binary is not None
        process = subprocess.Popen(
            [
                *bpf_trace.bpftrace_quiet_flag(),
                binary,
                "-e",
                self._bpf_state["script"],
                str(seed),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, **bpf_trace.bpftrace_strlen_env()},
            text=True,
            bufsize=1,
        )
        self._bpf_persistent_proc = process
        self._bpf_persistent_seed = seed
        with self._bpf_persistent_lock:
            self._bpf_persistent_lines.clear()
        reader = threading.Thread(
            target=self._persistent_bpf_read_loop,
            args=(process,),
            name="agenttx-bpftrace-reader",
            daemon=True,
        )
        self._bpf_persistent_reader = reader
        reader.start()
        wanted = f"{bpf_trace.READY_LINE} {seed}"
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if any(line.startswith(wanted) for line in self._persistent_bpf_snapshot()):
                return
            if process.poll() is not None:
                break
            time.sleep(0.02)
        rc = process.poll()
        self._stop_persistent_bpf()
        raise RuntimeError(
            f"persistent bpftrace did not become ready within 30.0s (rc={rc})"
        )

    def _stop_persistent_bpf(self) -> None:
        process = self._bpf_persistent_proc
        reader = self._bpf_persistent_reader
        self._bpf_persistent_proc = None
        self._bpf_persistent_reader = None
        self._bpf_persistent_seed = None
        if process is None:
            return
        try:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                process.wait(timeout=10)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=5)
            except Exception:
                pass
        if reader is not None and reader.is_alive():
            reader.join(timeout=2)

    def _run_step_bpf_persistent(
        self,
        command: Sequence[str],
        flags: Sequence[str],
        _attempt: int = 1,
    ) -> Tuple[subprocess.CompletedProcess, List[Effect], float]:
        """Run one step while reusing a session-level bpftrace attachment.

        Persistent mode requires the existing persistent try worker.  If that
        worker cannot be dispatched, we stop the tracer and restart the same
        session-persistent worker/tracer path; the removed per-step attach
        fallback is unavailable.
        """
        if not self.persistent_worker:
            raise RuntimeError(
                "the eBPF backend requires the persistent try worker; "
                "the removed per-step attach path is not available"
            )
        assert self.sandbox_dir is not None
        session_token = hashlib.sha256(
            str(self.sandbox_dir).encode("utf-8")
        ).hexdigest()[:12]
        tag = f"{session_token}-{os.getpid()}-{self._step_count}"
        marker_name = f"{_BPF_MARKER_PREFIX}{tag}"
        marker_logical = Path("/tmp") / marker_name
        marker_upper = self.sandbox_dir / "upperdir" / "tmp" / marker_name
        marker_upper.parent.mkdir(parents=True, exist_ok=True)
        marker_upper.write_text(_BPF_MARKER_HOLD)
        released = False
        cp: Optional[subprocess.CompletedProcess] = None
        collect: Optional[Callable[[], subprocess.CompletedProcess]] = None
        traced_tree: Optional[set] = None
        start_line = 0
        t0 = time.perf_counter()
        try:
            request = {
                "argv": list(command),
                "cwd": str(self.workspace),
                "hold_marker": str(marker_logical),
            }
            try:
                self._dispatch_worker(request)
            except Exception as exc:
                self._worker_failure_count += 1
                self._stop_persistent_bpf()
                self._stop_worker()
                self._repair_worker_sandbox()
                if _attempt >= _MAX_BPF_WORKER_ATTEMPTS:
                    raise RuntimeError(
                        f"persistent bpf worker failed {_attempt} times"
                    ) from exc
                # Restart the persistent worker and tracer.  The former
                # per-step attach fallback is intentionally gone.
                return self._run_step_bpf_persistent(
                    command, flags, _attempt=_attempt + 1
                )
            assert self._worker_process is not None
            seed = self._worker_process.pid
            self._start_persistent_bpf(seed)
            start_line = len(self._persistent_bpf_snapshot())
            traced_tree = _descendant_pids(seed)
            collect = lambda: self._collect_worker_response(list(command))
            self._signal_release(marker_upper)
            released = True
            cp = collect()
        finally:
            if not released:
                try:
                    self._signal_release(marker_upper)
                except Exception:
                    pass
        # Give the reader a short grace period to receive the final syscall
        # exits before slicing this step's stream.  The tracer stays attached.
        for _ in range(3):
            time.sleep(0.003)
        lines = self._persistent_bpf_snapshot()
        text = "".join(lines[start_line:])
        if not text:
            # bpftrace 0.9.x can delay pipe writes under load; one bounded retry
            # avoids turning a successful command into a false empty trace.
            time.sleep(0.02)
            lines = self._persistent_bpf_snapshot()
            text = "".join(lines[start_line:])
        if cp is None:
            raise RuntimeError("persistent eBPF worker returned no result")
        if (
            self._bpf_persistent_proc is None
            or self._bpf_persistent_proc.poll() is not None
        ):
            raise RuntimeError("persistent bpftrace exited during the step")
        try:
            effects = bpf_trace.parse_bpf_effects(
                text, self.workspace, allowed_pids=traced_tree
            )
            return cp, effects, time.perf_counter() - t0
        finally:
            marker_upper.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # eBPF-traced step execution
    # ------------------------------------------------------------------

    def _signal_release(self, marker_upper: Path) -> None:
        """Flip the release marker to "go", unblocking the traced command.

        The marker file is pre-created with a "hold" payload in the overlay
        upperdir; the traced command (worker or one-shot bash) polls its
        content through the sandbox's mount.  A FIFO cannot serve this
        handshake: FIFO pipe pairing does not cross the OverlayFS mount
        boundary, because pipes are allocated against the superblock's user
        namespace — a reader inside the sandbox never pairs with a writer on
        the host upperdir (verified on this kernel in both directions).
        """
        marker_upper.write_text(_BPF_MARKER_GO)

    def refresh_summary(self) -> Dict[str, SummaryEntry]:
        assert self.sandbox_dir is not None
        try:
            if not any(self.sandbox_dir.iterdir()):
                self._cached_summary = {}
                return self._cached_summary
        except FileNotFoundError:
            self._cached_summary = {}
            return self._cached_summary
        self._stop_worker()
        cp = self._run_try(["summary", str(self.sandbox_dir)])
        self._cached_summary = parse_try_summary(cp.stdout)
        return self._cached_summary

    def upperdir_digests(self) -> Dict[str, str]:
        """Fingerprint materialized overlay entries relevant to the ledger.

        Content is hashed on every scan: metadata and file notifications alone
        cannot detect all writes through persistent writable memory mappings.
        File fingerprints include metadata so repeated chmod/chown/touch calls are
        visible even when content is unchanged. Directories are tracked only below
        the transaction workspace; this excludes try's root-level mount scaffolding
        while preserving empty-directory effects created by agent tools.
        """
        assert self.sandbox_dir is not None
        upper = self.sandbox_dir / "upperdir"
        out: Dict[str, str] = {}
        if not upper.exists():
            return out
        upper_prefix_length = len(os.fspath(upper)) + 1
        workspace_prefix = os.fspath(self.workspace).rstrip("/") + "/"
        if self._upper_topology is None:
            self._upper_topology = UpperdirTopology()
        for entry, entry_stat in self._upper_topology.entries(upper, _iter_upper_entries):
            try:
                mode = entry_stat.st_mode
                relative_name = entry[upper_prefix_length:]
                logical = "/" + relative_name
                parent, _, name = logical.rpartition("/")

                # Read tracing writes an internal raw log into /tmp inside the
                # overlay, and the eBPF backend leaves a release marker there.
                # Ignore crash leftovers and never expose them as effects.
                if relative_name.startswith("tmp/") and "/" not in relative_name[4:] and (
                    name.startswith(".agenttx-strace-")
                    or name.startswith(_BPF_MARKER_PREFIX)
                ):
                    continue

                # Only character device 0/0 is an OverlayFS whiteout. Task
                # root filesystems can also contain real device nodes.
                if name == ".wh..wh..opq":
                    out[parent or "/"] = "<agenttx:opaque-directory>"
                    continue
                if name.startswith(".wh."):
                    out[parent + "/" + name[4:]] = _WHITEOUT_DIGEST
                    continue
                if stat.S_ISCHR(mode) and entry_stat.st_rdev == os.makedev(0, 0):
                    out[logical] = _WHITEOUT_DIGEST
                    continue

                metadata = (
                    f"{stat.S_IMODE(mode):o}:{entry_stat.st_uid}:"
                    f"{entry_stat.st_gid}:{entry_stat.st_mtime_ns}:"
                    f"{entry_stat.st_dev}:{entry_stat.st_ino}:{entry_stat.st_nlink}"
                ).encode("ascii")
                if stat.S_ISLNK(mode):
                    target = os.readlink(entry).encode("utf-8", "surrogateescape")
                    payload = b"link\0" + metadata + b"\0" + target
                elif stat.S_ISREG(mode):
                    out[logical] = _hash_regular_preserving_mode(
                        entry, mode, b"file\0" + metadata + b"\0"
                    )
                    continue
                elif stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
                    node = f"{stat.S_IFMT(mode)}:{entry_stat.st_rdev}".encode("ascii")
                    payload = b"device\0" + metadata + b"\0" + node
                elif stat.S_ISFIFO(mode):
                    payload = b"fifo\0" + metadata
                elif stat.S_ISSOCK(mode):
                    payload = b"socket\0" + metadata
                elif stat.S_ISDIR(mode):
                    if not logical.startswith(workspace_prefix):
                        continue
                    # Child creation changes directory mtime, but the child itself
                    # is already an effect. Excluding mtime avoids spurious rewrites.
                    directory_metadata = (
                        f"{stat.S_IMODE(mode):o}:{entry_stat.st_uid}:{entry_stat.st_gid}"
                    ).encode("ascii")
                    payload = b"directory\0" + directory_metadata
                else:
                    continue
                out[logical] = hashlib.sha256(payload).hexdigest()
            except OSError:
                continue
        return out

    def _write_cmd_script(self, argv: Sequence[str]) -> Path:
        # Reuse one private script per semisolate.  try still needs a stable
        # executable path, but creating a temporary directory, chmod-ing, and
        # recursively deleting it on every step dominated short commands.
        if self._cmd_script is None:
            cmd_dir = Path(tempfile.mkdtemp(prefix="agenttx-cmd-", dir="/tmp"))
            self._cmd_script = cmd_dir / "cmd.sh"
            self._cmd_script.touch(mode=0o700)
            if self.tool_user:
                cmd_dir.chmod(0o755)
                self._cmd_script.chmod(0o755)
        script = self._cmd_script
        large_login = (len(argv) == 3 and Path(argv[0]).name == "bash"
                       and argv[1] == "-lc" and len(argv[2].encode("utf-8")) >= 64 * 1024)
        if large_login:
            # Execute the login shell from a file instead of passing its body
            # as an exec argument. Preserve login initialization and its flags.
            body = "#!/bin/bash -l\n" + argv[2] + "\n"
        elif len(argv) >= 3 and Path(argv[0]).name == "bash" and argv[1] == "-c":
            body = "#!/bin/bash\nset -e\n" + argv[2] + "\n"
        else:
            body = "#!/bin/bash\nset -e\n" + " ".join(shlex.quote(a) for a in argv) + "\n"
        # Linux limits each exec argument to roughly 128 KiB. Large file
        # writes cannot travel as one `bash -c` argument. Use a fresh script
        # name so an earlier overlay copy cannot hide the current command.
        if len(body.encode("utf-8")) >= 64 * 1024:
            fd, name = tempfile.mkstemp(prefix="large-", suffix=".sh", dir=script.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o755 if self.tool_user else 0o700)
                stream.write(body)
            return Path(name)
        script.write_text(body, encoding="utf-8")
        return script

    def _hold_script(self) -> Path:
        """Return the eBPF hold script used by the one-shot try path.

        The hold must be a script file, not an inline ``bash -c`` string:
        try word-splits inline arguments when it builds script_to_execute.sh
        (verified on this host), so semicolons and quotes in the hold logic
        would be mangled.  The script lives next to the command script, which
        is already visible inside the sandbox via the /tmp overlay.
        """
        parent = (
            self._cmd_script.parent
            if self._cmd_script is not None
            else Path(tempfile.mkdtemp(prefix="agenttx-cmd-", dir="/tmp"))
        )
        hold = parent / "hold.sh"
        if not hold.exists():
            hold.write_text(
                "#!/bin/bash\n"
                "# AgentTX eBPF hold: wait for the release marker, then exec.\n"
                'while [ "$(cat "$1" 2>/dev/null)" != "go" ]; '
                "do sleep 0.01; done\n"
                "shift\n"
                'exec "$@"\n',
                encoding="utf-8",
            )
            hold.chmod(0o700)
        return hold

    def _ensure_worker(self) -> None:
        if self._worker_process is not None and self._worker_process.poll() is None:
            return
        if self._cmd_script is None:
            raise RuntimeError("command script must exist before starting worker")
        worker_source = Path(__file__).with_name("try_worker.py")
        self._worker_script = self._cmd_script.parent / "worker.py"
        self._worker_script.write_bytes(worker_source.read_bytes())
        self._worker_script.chmod(0o700)
        assert self.sandbox_dir is not None
        flags = ["-N", str(self.sandbox_dir)]
        if self.hide_network:
            flags.insert(0, "-x")
        worker_command = [os.environ.get("AGENTTX_WORKER_PYTHON", "python3"), str(self._worker_script)]
        trace_file = None
        # Trace the session worker and all its children, rather than waiting
        # for every daemon forked by each individual command. A daemonized
        # tracer is not the worker's parent: foreground completion still
        # returns promptly, while background syscalls remain traced until
        # the namespace is shut down. The inherited fd targets a host-owned
        # log outside the overlay, so snapshots never copy their own trace.
        if self.trace_reads and self._resolve_step_backend()[0] == "strace":
            self._worker_strace_path = self.session_dir / f"worker-strace-{time.time_ns()}.log"
            self._worker_strace_offset = 0
            self._worker_strace_state = {}
            trace_file = self._worker_strace_path.open("ab")
            worker_command = [
                shutil.which("strace"), "-D", "-f", "-qq", "-yy", "-s", "4096",
                "--trace=%file,process", "-o", f"/proc/self/fd/{trace_file.fileno()}",
                *worker_command,
            ]
        # Startup failures otherwise disappear behind the worker framing error.
        # Keep only the worker/namespace diagnostics, not model request data.
        try:
            with (self.session_dir / "worker.stderr.log").open("ab") as worker_stderr:
                process = subprocess.Popen(
                    [str(self.try_bin), *flags, "--", *worker_command],
                    cwd=str(self.workspace),
                    env={**os.environ, "PWD": str(self.workspace)},
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=worker_stderr,
                    bufsize=0,
                    start_new_session=True,
                    pass_fds=(trace_file.fileno(),) if trace_file is not None else (),
                )
        finally:
            if trace_file is not None:
                trace_file.close()
        self._worker_process = process
        assert process.stdin is not None and process.stdout is not None
        try:
            ready = self._read_worker_frame(process.stdout)
            if ready.get("ready") is not True:
                raise RuntimeError("try worker did not become ready")
            if self._worker_strace_path is not None and not ready.get("tracer_pid"):
                raise RuntimeError("session strace did not attach to the worker")
        except Exception as exc:
            diagnostics = (self.session_dir / "worker.stderr.log").read_text(errors="replace")[-2000:]
            self._stop_worker()
            raise RuntimeError(f"try worker startup failed: {diagnostics}") from exc

    def _read_worker_strace(self) -> List[Effect]:
        """Consume complete new records with bounded buffers and deduplication.

        Compilers can emit gigabytes of trace between tool calls. Read only
        the bytes present on entry, parse batches, and retain unique effects
        rather than loading the entire log/string/line list into memory.
        """
        if self._worker_strace_path is None:
            return []
        effects = set()
        with self._worker_strace_path.open("rb") as stream:
            stream.seek(self._worker_strace_offset)
            remaining = os.fstat(stream.fileno()).st_size - stream.tell()
            pending = b""
            while remaining > 0:
                chunk = stream.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                pending += chunk
                end = pending.rfind(b"\n") + 1
                if end:
                    effects.update(parse_strace_effects(
                        pending[:end].decode("utf-8", "replace"), self.workspace,
                        state=self._worker_strace_state,
                    ))
                    self._worker_strace_offset += end
                    pending = pending[end:]
        return sorted(effects, key=lambda effect: (effect.path, effect.kind.value))

    def inject_worker_crash_once(self) -> None:
        """Inject one persistent-worker failure before its next request.

        This is an evaluation hook, not a normal execution path.  Killing the
        worker before dispatch leaves the command for the fail-safe one-shot
        fallback in :meth:`run`, so crash recovery can be measured without
        intentionally duplicating filesystem effects.
        """
        if self._worker_process is None or self._worker_process.poll() is not None:
            raise RuntimeError("try worker is not running")
        self._worker_crash_once = True

    @property
    def worker_failure_count(self) -> int:
        """Number of worker failures that triggered recovery or restart."""
        return self._worker_failure_count

    @staticmethod
    def _read_worker_frame(stream) -> dict:
        def read_exact(size: int) -> bytes:
            chunks = bytearray()
            while len(chunks) < size:
                chunk = stream.read(size - len(chunks))
                if not chunk:
                    raise RuntimeError("try worker exited before responding")
                chunks.extend(chunk)
            return bytes(chunks)

        header = read_exact(4)
        (size,) = struct.unpack("!I", header)
        if size > 128 * 1024 * 1024:
            raise RuntimeError("try worker response is too large")
        body = read_exact(size)
        value = json.loads(body.decode("utf-8"))
        if not isinstance(value, dict):
            raise RuntimeError("invalid try worker response")
        return value

    def _run_worker(
        self,
        command: Sequence[str],
        cwd: Path,
        timeout_s: Optional[float] = None,
    ) -> subprocess.CompletedProcess:
        request = {
            "argv": list(command),
            "cwd": str(cwd),
            "timeout_s": timeout_s,
            "require_tracer": self._worker_strace_path is not None,
        }
        try:
            self._dispatch_worker(request)
        except _WorkerNotDispatched:
            raise
        except Exception as exc:
            raise _WorkerCommandUncertain(
                "try worker failed during dispatch; refusing automatic replay"
            ) from exc
        try:
            return self._collect_worker_response(list(command))
        except Exception as exc:
            raise _WorkerCommandUncertain(
                "try worker failed after dispatch; refusing automatic replay"
            ) from exc

    def _dispatch_worker(self, request: dict) -> None:
        self._ensure_worker()
        assert self._worker_process is not None
        assert self._worker_process.stdin is not None
        # Startup/restart establishes the tracer; even a first trusted command
        # must verify it when this session uses persistent strace.
        request = dict(request, require_tracer=self._worker_strace_path is not None)
        body = json.dumps(request, separators=(",", ":")).encode("utf-8")
        if self._worker_crash_once:
            self._worker_crash_once = False
            proc = self._worker_process
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise _WorkerNotDispatched("injected persistent-worker crash")
        self._worker_process.stdin.write(struct.pack("!I", len(body)))
        self._worker_process.stdin.write(body)
        self._worker_process.stdin.flush()

    def _collect_worker_response(self, argv: Sequence[str]) -> subprocess.CompletedProcess:
        assert self._worker_process is not None
        assert self._worker_process.stdout is not None
        response = self._read_worker_frame(self._worker_process.stdout)
        if "error" in response:
            raise RuntimeError(str(response["error"]))
        stdout = base64.b64decode(response.get("stdout", ""))
        stderr_value = response.get("stderr", "")
        if isinstance(stderr_value, str) and response.get("returncode") is not None:
            try:
                stderr = base64.b64decode(stderr_value)
            except Exception:
                stderr = stderr_value.encode("utf-8", "replace")
        else:
            stderr = b""
        return subprocess.CompletedProcess(
            list(argv),
            int(response.get("returncode", 1)),
            stdout.decode("utf-8", "replace"),
            stderr.decode("utf-8", "replace"),
        )

    def _stop_worker(self) -> None:
        # A persistent tracer is tied to the worker's process tree.  Stop it
        # before tearing down or rebuilding that tree (refresh/commit/rollback
        # call this method as their synchronization point).
        self._stop_persistent_bpf()
        process = self._worker_process
        self._worker_process = None
        self._worker_script = None
        self._worker_strace_path = None
        self._worker_strace_offset = 0
        self._worker_strace_state = {}
        if process is None:
            return
        repair_sandbox = process.poll() is not None
        try:
            if process.poll() is None and process.stdin is not None:
                request = json.dumps({"op": "shutdown"}, separators=(",", ":")).encode("utf-8")
                # A command interrupted while reading its response may leave
                # an incomplete frame on stdout. Never read an acknowledgement
                # here: it can wait forever before reaching the bounded wait.
                # Likewise, a busy worker must not block shutdown on stdin.
                frame = struct.pack("!I", len(request)) + request
                descriptor = process.stdin.fileno()
                os.set_blocking(descriptor, False)
                if os.write(descriptor, frame) != len(frame):
                    raise RuntimeError("incomplete worker shutdown request")
            process.wait(timeout=_WORKER_SHUTDOWN_TIMEOUT_S)
        except Exception:
            repair_sandbox = True
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if repair_sandbox:
            # The try wrapper can die while its unshare/PID namespace is
            # still alive and owns the protocol pipe. Reap this worker's own
            # process group before repairing files or starting a replacement.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self._repair_worker_sandbox()

    def _repair_worker_sandbox(self) -> None:
        """Remove stale try mount scaffolding after a worker process loss."""
        assert self.sandbox_dir is not None
        # A killed try namespace cannot run its normal unmount/cleanup trap.
        # The upperdir is the speculative state we must retain; all other
        # generated mount scaffolding can be recreated by the one-shot path.
        for name in ("temproot", "workdir", "hidedir", "mergerdir"):
            _remove_overlay_tree(self.sandbox_dir / name)
        for name in (
            "mounts",
            "mounts.updated",
            "mount_and_execute.sh",
            "chroot_executable.sh",
            "script_to_execute.sh",
            "hide",
            "include",
            "exclude",
            "mount.log",
            "error.log",
            ".agenttx_cleanup",
        ):
            path = self.sandbox_dir / name
            if path.exists() or os.path.lexists(path):
                _remove_overlay_tree(path)
        (self.sandbox_dir / "upperdir").mkdir(parents=True, exist_ok=True)

    def _task_user_environment(self) -> List[str]:
        account = pwd.getpwnam(self.tool_user)
        return ['HOME='+account.pw_dir, 'USER='+account.pw_name,
                'LOGNAME='+account.pw_name, 'SHELL='+account.pw_shell]

    def run(
        self,
        argv: Sequence[str],
        *,
        trace_reads: Optional[bool] = None,
        timeout_s: Optional[float] = None,
    ) -> StepResult:
        if self._closed:
            raise RuntimeError("SharedSemisolate is closed")
        assert self.sandbox_dir is not None
        before = dict(self._cached_summary)
        dig_before = dict(self._cached_digests)
        should_trace_reads = (
            self.trace_reads if trace_reads is None else trace_reads
        )
        assert self.layers is not None and self.sandbox_dir is not None
        upper = self.sandbox_dir / "upperdir"
        self.layers.snapshot_before(
            self._step_count,
            upper,
            fingerprints=dig_before,
            changed_paths=self._pending_snapshot_changes,
        )
        flags = ["-N", str(self.sandbox_dir)]
        if self.hide_network:
            flags.insert(0, "-x")
        script = self._write_cmd_script(argv)
        # The script already has a fixed bash shebang and executable mode;
        # executing it directly avoids an extra shell parse in every try call.
        # A task can copy up the reusable script's inode (for example through
        # shell metadata updates). Later host edits are then hidden by that
        # upper copy. Send the current body as an argv value to the persistent
        # worker, which already preserves argument boundaries; one-shot try
        # still needs a script path to avoid its inline word splitting.
        command = (["bash", "-c", script.read_text(encoding="utf-8")]
                   if self.persistent_worker and script == self._cmd_script else [str(script)])
        # `try` mounts a private /tmp and /run for the command namespace. Put
        # the trace outside the workspace on a persistent overlay mount so it
        # survives namespace teardown, then remove it before collecting writes.
        # Sending it to stderr
        # would expose the raw syscall log to an interactive agent as command
        # output and multiply the model context on every subsequent turn.
        trace_path: Optional[Path] = None
        trace_upper_path: Optional[Path] = None
        tracer: Optional[str] = None
        trace_effects: List[Effect] = []
        session_strace = False
        if should_trace_reads:
            backend, _detail = self._resolve_step_backend()
            if self.tool_user and backend != 'strace':
                raise RuntimeError('tool_user currently requires strace or untraced commands')
            if backend == "bpf":
                cp, trace_effects, duration = self._run_step_bpf_persistent(
                    command, flags
                )
                tracer = "bpf"
            else:
                tracer = "strace"
                strace_bin = shutil.which("strace")
                assert strace_bin is not None  # validated during initialization
                if self.persistent_worker:
                    self._ensure_worker()
                    session_strace = self._worker_strace_path is not None
                if session_strace:
                    # Catch background reads since the preceding command too.
                    trace_effects.extend(self._read_worker_strace())
            if backend == "strace" and not session_strace:
                trace_root = Path(
                    os.environ.get("AGENTTX_TRACE_SPOOL_ROOT", "/home")
                ).resolve()
                if not trace_root.is_dir() or trace_root.is_relative_to(self.workspace):
                    raise RuntimeError(
                        "trace spool must be an existing directory outside the workspace"
                    )
                trace_path = trace_root / (
                    f".agenttx-strace-{os.getpid()}-{self._step_count}-{time.time_ns()}"
                )
                trace_upper_path = upper.joinpath(*trace_path.relative_to("/").parts)
                command = [
                    strace_bin, "-yy", "-f", "-s", "4096", "--seccomp-bpf",
                    "--trace=%file,process", "-o", str(trace_path),
                    *(["-u", self.tool_user, "env", *self._task_user_environment()] if self.tool_user else []),
                    *command,
                ]

        if self.tool_user and tracer is None:
            command = ['runuser', '-u', self.tool_user, '--', 'env',
                       *self._task_user_environment(), *command]
        elif self.tool_user and session_strace:
            command = ['runuser', '-u', self.tool_user, '--', 'env',
                       *self._task_user_environment(), *command]
        if tracer != "bpf":
            t0 = time.perf_counter()
            if self.persistent_worker:
                try:
                    cp = self._run_worker(command, self.workspace, timeout_s)
                except _WorkerNotDispatched:
                    # A worker failure must not change correctness. Restarting
                    # is safe only for the explicit pre-dispatch failure hook.
                    self._worker_failure_count += 1
                    self._stop_worker()
                    self._repair_worker_sandbox()
                    if session_strace:
                        self._ensure_worker()
                        cp = self._run_worker(command, self.workspace, timeout_s)
                    else:
                        cp = self._run_try([*flags, "--", *command], cwd=self.workspace, timeout_s=timeout_s)
                except _WorkerCommandUncertain:
                    self._worker_failure_count += 1
                    self._stop_worker()
                    self._repair_worker_sandbox()
                    raise
            else:
                cp = self._run_try([*flags, "--", *command], cwd=self.workspace, timeout_s=timeout_s)
            duration = time.perf_counter() - t0

        if session_strace:
            trace_effects.extend(self._read_worker_strace())
        elif self._worker_strace_path is not None:
            # Trusted/untraced operations must not leak reads into the next
            # agent step, but still advance cwd/unfinished syscall state.
            self._read_worker_strace()
        if trace_path is not None:
            assert trace_upper_path is not None
            try:
                trace_text = trace_upper_path.read_text(
                    encoding="utf-8", errors="replace"
                )
            except FileNotFoundError:
                trace_text = ""
            finally:
                trace_upper_path.unlink(missing_ok=True)
            if not trace_text.strip():
                raise RuntimeError(
                    "strace did not produce dependency output in the workspace "
                    f"(command_rc={cp.returncode}, stderr={cp.stderr[-1000:]!r})"
                )
            trace_effects = parse_strace_effects(trace_text, self.workspace)

        # Digests alone detect writes/deletes without a second try summary process.
        dig_after = self.upperdir_digests()
        self._cached_digests = dig_after
        effects_by_path = {}
        for path, h in dig_after.items():
            if dig_before.get(path) != h:
                kind = EffectKind.DELETE if h == _WHITEOUT_DIGEST else EffectKind.WRITE
                effects_by_path[path] = Effect(path=path, kind=kind)
        for path in dig_before:
            if path not in dig_after:
                effects_by_path[path] = Effect(path=path, kind=EffectKind.DELETE)
        effects = trace_effects + [
            effects_by_path[path] for path in sorted(effects_by_path)
        ]
        # A transient write still belongs in the ledger, but only the net
        # upperdir difference needs a distinct pre-step filesystem snapshot.
        self._pending_snapshot_changes = sorted(effects_by_path)
        # Keep cached summary lazily empty; refresh only on explicit commit/status.
        after = dict(self._cached_summary)
        idx = self._step_count
        self._step_count += 1
        return StepResult(step_index=idx, returncode=cp.returncode, stdout=cp.stdout, stderr=cp.stderr, summary_before=before, summary_after=after, duration_s=duration, effects=effects, tracer=tracer)

    def step_effects(self, result: StepResult) -> List[Effect]:
        return list(result.effects)

    def _include_patterns(self, paths: Sequence[str]) -> List[str]:
        """Build exact suffix regexes for try's upperdir `find` output."""
        patterns = set()
        for raw_path in paths:
            if "\n" in raw_path or "\r" in raw_path:
                raise ValueError("commit paths cannot contain newlines")
            path = Path(raw_path)
            if not path.is_absolute():
                raise ValueError(f"commit path must be absolute: {raw_path}")
            if path == path.parent:
                raise ValueError("refusing to selectively commit the filesystem root")
            # Include exact parents so a newly-created directory can be
            # materialized without accidentally including sibling changes.
            current = path
            while current != current.parent:
                patterns.add(re.escape(str(current)) + "$")
                if current == self.workspace:
                    break
                current = current.parent
        return sorted(patterns, key=lambda pattern: (pattern.count("/"), pattern))

    def _capture_commit_metadata(
        self, paths: Optional[Sequence[str]], *, upper_modes=None
    ) -> Dict[str, tuple[int, int, int, str]]:
        """Capture mode/times before try consumes selected upperdir entries."""
        assert self.sandbox_dir is not None
        wanted = set(paths) if paths is not None else None
        upper = self.sandbox_dir / "upperdir"
        metadata: Dict[str, tuple[int, int, int, str]] = {}
        if not upper.exists():
            return metadata
        upper_prefix_length = len(os.fspath(upper)) + 1
        workspace = os.fspath(self.workspace)
        workspace_prefix = workspace.rstrip("/") + "/"
        def capture(entry, entry_stat):
            logical_text = "/" + entry[upper_prefix_length:]
            if logical_text != workspace and not logical_text.startswith(workspace_prefix):
                return
            if wanted is not None and logical_text not in wanted:
                return

            mode = entry_stat.st_mode
            if stat.S_ISREG(mode):
                kind = "file"
            elif stat.S_ISDIR(mode):
                kind = "directory"
            elif stat.S_ISLNK(mode):
                kind = "symlink"
            else:
                return
            metadata[logical_text] = (
                stat.S_IMODE(mode),
                entry_stat.st_atime_ns,
                entry_stat.st_mtime_ns,
                kind,
            )
        if upper_modes is not None:
            # Capture the original modes while granting commit access in the
            # same walk. Restrictive files must be recorded before chmod.
            _grant_upper_commit_access(upper, upper_modes, capture)
        else:
            for entry, entry_stat in _iter_upper_entries(upper, with_stat=True, raw_paths=True):
                capture(entry, entry_stat)
        return metadata

    @staticmethod
    def _restore_committed_metadata(
        metadata: Dict[str, tuple[int, int, int, str]]
    ) -> None:
        # Apply child metadata before making a parent directory non-searchable.
        ordered = sorted(
            metadata.items(),
            key=lambda item: item[0].count("/"),
            reverse=True,
        )
        for path_text, (mode, atime_ns, mtime_ns, kind) in ordered:
            try:
                current = os.lstat(path_text)
                current_mode = current.st_mode
            except FileNotFoundError:
                continue
            if kind == "symlink":
                if stat.S_ISLNK(current_mode):
                    os.utime(
                        path_text,
                        ns=(atime_ns, mtime_ns),
                        follow_symlinks=False,
                    )
                continue
            if kind == "file" and stat.S_ISREG(current_mode):
                if (current.st_atime_ns, current.st_mtime_ns) != (atime_ns, mtime_ns):
                    os.utime(path_text, ns=(atime_ns, mtime_ns))
                if stat.S_IMODE(current_mode) != mode:
                    os.chmod(path_text, mode)
            elif kind == "directory" and stat.S_ISDIR(current_mode):
                if stat.S_IMODE(current_mode) != mode:
                    os.chmod(path_text, mode)

    def _materialize_hardlink_groups(
        self, groups: Sequence[HardlinkGroup]
    ) -> None:
        """Publish regular-file updates without splitting host aliases.

        ``try-commit`` intentionally materializes one upperdir pathname at a
        time.  For an existing hard-link group that would unlink the selected
        name and rename a fresh copy over it, leaving untouched aliases on the
        old inode.  We instead copy the selected upper entry into the existing
        host inode in place; unlinking the upper entry then makes the merged
        overlay fall back to the updated lower inode.
        """

        assert self.sandbox_dir is not None
        upper = self.sandbox_dir / "upperdir"
        for group in groups:
            host_paths = [Path(path) for path in group.paths]
            source: Optional[Path] = None
            for host_path in host_paths:
                # try stores absolute logical paths below upperdir (for
                # example upperdir/tmp/.../workspace/file), not paths relative
                # to the workspace mount point.
                logical = host_path.relative_to(Path("/"))
                candidate = upper.joinpath(*logical.parts)
                if os.path.lexists(str(candidate)):
                    source = candidate
                    break
            if source is None:
                # A complete group can be selected by a delete effect.  The
                # overlay records that as a native whiteout at one alias.
                raise RuntimeError(
                    "hard-link group has no upperdir effect: "
                    + ", ".join(group.paths)
                )

            source_stat = source.lstat()
            source_logical = Path("/") / source.relative_to(upper)
            target = Path(str(source_logical))
            if str(target) not in group.paths:
                raise RuntimeError(
                    "upperdir hard-link effect is outside its catalog group: "
                    + str(source_logical)
                )
            target_stat = target.lstat() if os.path.lexists(str(target)) else None
            if target_stat is None:
                # A newly-created alias may be the first upper pathname seen,
                # while another group member already exists in the host lower.
                # Use that existing inode as the canonical publication target.
                for candidate in (Path(path) for path in group.paths):
                    if os.path.lexists(str(candidate)):
                        candidate_stat = candidate.lstat()
                        if stat.S_ISREG(candidate_stat.st_mode):
                            target, target_stat = candidate, candidate_stat
                            break
            if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
                raise RuntimeError(
                    "hard-link target was replaced while committing: " + str(target)
                )

            if stat.S_ISREG(source_stat.st_mode):
                try:
                    source_xattrs = os.listxattr(
                        str(source), follow_symlinks=False
                    )
                except OSError:
                    source_xattrs = []
                # Indexed copy-up keeps an origin/index relation and reports
                # the extra link in the upper inode.  A replacement such as
                # ``rename(new, first)`` has no lower origin and must split
                # only the selected name instead of updating every alias.
                copyup = source_stat.st_nlink > 1 or any(
                    name in {"trusted.overlay.origin", "trusted.overlay.nlink"}
                    for name in source_xattrs
                )
                source_mode = stat.S_IMODE(source_stat.st_mode)
                source_readable = source_mode | stat.S_IRUSR
                source_changed = source_readable != source_mode
                if source_changed:
                    source.chmod(source_readable)
                target_mode = (
                    stat.S_IMODE(target_stat.st_mode)
                    if target_stat is not None
                    else source_mode
                )
                target_writable = target_mode | stat.S_IWUSR
                target_changed = target_stat is not None and target_writable != target_mode
                if target_changed:
                    target.chmod(target_writable)
                try:
                    if copyup:
                        if target_stat is None:
                            # A new link group has no host inode yet.  Stage
                            # one entry, then use link(2) for its siblings.
                            fd, temporary_name = tempfile.mkstemp(
                                prefix=".agenttx-new-object-", dir=str(target.parent)
                            )
                            temporary = Path(temporary_name)
                            os.close(fd)
                            try:
                                with source.open("rb") as source_handle, temporary.open("wb") as temporary_handle:
                                    if not _try_reflink(source_handle.fileno(), temporary_handle.fileno()):
                                        shutil.copyfileobj(source_handle, temporary_handle)
                                    temporary_handle.flush()
                                    os.fsync(temporary_handle.fileno())
                                temporary.chmod(source_mode)
                                shutil.copystat(source, temporary, follow_symlinks=False)
                                os.replace(str(temporary), str(target))
                            finally:
                                temporary.unlink(missing_ok=True)
                        else:
                            with source.open("rb") as source_handle, target.open("wb") as target_handle:
                                if not _try_reflink(source_handle.fileno(), target_handle.fileno()):
                                    shutil.copyfileobj(source_handle, target_handle)
                                target_handle.flush()
                                os.fsync(target_handle.fileno())
                            shutil.copystat(source, target, follow_symlinks=False)
                        # Install any newly-created names as hard links to the
                        # canonical host inode.  Existing names already share
                        # that inode and need no replacement.
                        for alias in host_paths:
                            if alias == target or os.path.lexists(str(alias)):
                                continue
                            alias.parent.mkdir(parents=True, exist_ok=True)
                            os.link(target, alias, follow_symlinks=False)
                    else:
                        # Intentional replacement: stage a fresh inode in the
                        # host directory, then replace only this directory
                        # entry.  The other aliases retain the old inode.
                        fd, temporary_name = tempfile.mkstemp(
                            prefix=".agenttx-replace-", dir=str(target.parent)
                        )
                        temporary = Path(temporary_name)
                        os.close(fd)
                        try:
                            with source.open("rb") as source_handle, temporary.open("wb") as temporary_handle:
                                if not _try_reflink(source_handle.fileno(), temporary_handle.fileno()):
                                    shutil.copyfileobj(source_handle, temporary_handle)
                                temporary_handle.flush()
                                os.fsync(temporary_handle.fileno())
                            temporary.chmod(source_mode)
                            shutil.copystat(source, temporary, follow_symlinks=False)
                            os.replace(str(temporary), str(target))
                        finally:
                            temporary.unlink(missing_ok=True)
                finally:
                    if source_changed:
                        source.chmod(source_mode)
                    if target_changed and copyup and os.path.lexists(str(target)):
                        target.chmod(target_mode)
                _remove_overlay_tree(source)
                continue

            if stat.S_ISCHR(source_stat.st_mode) and source_stat.st_rdev == os.makedev(0, 0):
                # Deleting one name from a hard-link group must not delete the
                # inode through its aliases; unlink just the selected name.
                selected = next(
                    (path for path in host_paths if path.name == source.name),
                    target,
                )
                selected.unlink(missing_ok=True)
                _remove_overlay_tree(source)
                continue

            raise RuntimeError(
                "unsupported hard-link materialization effect: " + str(source)
            )

    def _discover_upper_hardlink_groups(
        self, paths: Optional[Sequence[str]]
    ) -> List[HardlinkGroup]:
        """Return selected groups whose aliases are both present in upperdir."""

        if paths is None or self.sandbox_dir is None:
            return []
        selected = set(paths)
        upper = self.sandbox_dir / "upperdir"
        if not upper.exists():
            return []
        grouped: Dict[tuple[int, int], List[str]] = {}
        for entry in _iter_upper_entries(upper):
            try:
                entry_stat = entry.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(entry_stat.st_mode):
                continue
            logical = str(Path("/") / entry.relative_to(upper))
            grouped.setdefault((entry_stat.st_dev, entry_stat.st_ino), []).append(
                logical
            )
        groups: List[HardlinkGroup] = []
        for (device, inode), aliases in grouped.items():
            aliases = sorted(set(aliases))
            if len(aliases) < 2 or not selected.intersection(aliases):
                continue
            groups.append(HardlinkGroup(device, inode, tuple(aliases)))
        return groups

    def _validate_upper_hardlink_scope(
        self,
        paths: Optional[Sequence[str]],
        known_groups: Sequence[HardlinkGroup],
    ) -> None:
        """Reject speculative link graphs that P0 cannot publish safely.

        A ``link(2)`` created only inside the overlay may produce two upperdir
        names sharing an inode even though the host baseline had no group.  A
        path-wise ``try-commit`` would split that inode.  Until the full
        object-id ledger lands, fail closed whenever a selected upper group is
        not one of the complete host groups handled above.
        """

        if paths is None or self.sandbox_dir is None:
            return
        selected = set(paths)
        allowed = {frozenset(group.paths) for group in known_groups}
        upper = self.sandbox_dir / "upperdir"
        if not upper.exists():
            return
        groups: Dict[tuple[int, int], List[str]] = {}
        for entry in _iter_upper_entries(upper):
            try:
                entry_stat = entry.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(entry_stat.st_mode):
                continue
            logical = str(Path("/") / entry.relative_to(upper))
            groups.setdefault((entry_stat.st_dev, entry_stat.st_ino), []).append(
                logical
            )
        for aliases in groups.values():
            alias_set = frozenset(aliases)
            # OverlayFS index metadata can report nlink=2 for one upper
            # pathname even though its sibling remains in the lower layer.
            # Only two or more distinct upper names prove an overlay-created
            # hard-link group.
            if len(aliases) > 1 and selected.intersection(aliases) and alias_set not in allowed:
                raise RuntimeError(
                    "selected commit contains an overlay-created hard-link "
                    "group that lacks an object identity: "
                    + ", ".join(sorted(aliases))
                )

    @staticmethod
    def _strip_overlay_origins(root: Path) -> None:
        """Remove volatile OverlayFS origin xattrs from a copied upper tree."""

        if not root.exists():
            return
        for current, directories, filenames in os.walk(root, followlinks=False):
            for name in [*directories, *filenames]:
                path = Path(current) / name
                try:
                    xattrs = os.listxattr(str(path), follow_symlinks=False)
                except OSError:
                    continue
                for xattr in xattrs:
                    if xattr in {"trusted.overlay.origin", "trusted.overlay.nlink"}:
                        try:
                            os.removexattr(str(path), xattr, follow_symlinks=False)
                        except OSError:
                            # An unprivileged backing filesystem may reject
                            # trusted xattrs; the copy remains usable and the
                            # caller can still fail closed on a later probe.
                            pass

    def rebase_upper_generation(self) -> None:
        """Recreate the retained upper as a pure logical generation.

        Partial commit changes the host lower tree while a speculative suffix
        may remain.  Re-copying the unmounted upper through AgentTX's inode
        memo discards OverlayFS workdir/index coupling and gives the next
        mount a fresh generation without changing logical effects.
        """

        self._stop_worker()
        assert self.sandbox_dir is not None and self.layers is not None
        upper = self.sandbox_dir / "upperdir"
        temporary = Path(
            tempfile.mkdtemp(prefix=".agenttx-rebase-", dir=str(self.sandbox_dir))
        )
        saved = temporary / "upper"
        try:
            if upper.exists():
                self.layers.copy_tree(upper, saved)
                self._strip_overlay_origins(saved)
                _remove_overlay_tree(upper)
            upper.mkdir(parents=True, exist_ok=True)
            if saved.exists():
                self.layers.copy_tree(saved, upper)
            self._repair_worker_sandbox()
            self._cached_summary = {}
            self._cached_digests = self.upperdir_digests()
            self._pending_snapshot_changes = None
        finally:
            _remove_overlay_tree(temporary)

    def commit_from_snapshot(
        self,
        before_step_id: int,
        paths: Sequence[str],
        hardlink_groups: Sequence[HardlinkGroup] = (),
    ) -> subprocess.CompletedProcess:
        """Commit selected paths from a historical frontier snapshot.

        The current speculative upperdir is copied aside, the snapshot taken
        before the first later step is mounted as the temporary upperdir, and
        the current upperdir is restored after ``try commit`` consumes the
        historical entries. The caller's WAL protects both images if the
        process is interrupted in the middle of this reconstruction.
        """
        self._stop_worker()
        assert self.sandbox_dir is not None and self.layers is not None
        snapshot = self.layers.resolve_before(before_step_id)
        upper = self.sandbox_dir / "upperdir"
        temporary = Path(
            tempfile.mkdtemp(prefix=".agenttx-historical-", dir=str(self.sandbox_dir))
        )
        saved = temporary / "current"
        saved_current = False
        try:
            self.layers.copy_tree(upper, saved)
            saved_current = True
            self.layers.copy_tree(snapshot, upper)
            return self.commit(paths=paths, hardlink_groups=hardlink_groups)
        finally:
            if saved_current:
                self.layers.copy_tree(saved, upper)
                self._repair_worker_sandbox()
                self._cached_summary = {}
                self._cached_digests = self.upperdir_digests()
                self._pending_snapshot_changes = None
            _remove_overlay_tree(temporary)

    def commit(
        self,
        paths: Optional[Sequence[str]] = None,
        hardlink_groups: Sequence[HardlinkGroup] = (),
    ) -> subprocess.CompletedProcess:
        """Commit all effects, or only exact ledger-selected paths, to the host."""
        self._stop_worker()
        assert self.sandbox_dir is not None
        if paths is not None and not paths:
            if not hardlink_groups:
                return subprocess.CompletedProcess([], 0, "", "")
        upper_groups = self._discover_upper_hardlink_groups(paths)
        groups_by_key = {
            frozenset(group.paths): group
            for group in [*hardlink_groups, *upper_groups]
        }
        materialized_groups = list(groups_by_key.values())
        hardlink_paths = {
            path for group in materialized_groups for path in group.paths
        }
        self._validate_upper_hardlink_scope(paths, materialized_groups)
        ordinary_paths = (
            [path for path in paths if path not in hardlink_paths]
            if paths is not None
            else paths
        )
        cmd = [str(self.try_bin)]
        if ordinary_paths is not None:
            for pattern in self._include_patterns(ordinary_paths):
                cmd.extend(["-I", pattern])
        cmd.extend(["commit", str(self.sandbox_dir)])
        upper_modes: Dict[Path, int] = {}
        try:
            metadata = self._capture_commit_metadata(ordinary_paths, upper_modes=upper_modes)
        except BaseException:
            _restore_upper_modes(upper_modes)
            raise
        if ordinary_paths is None or ordinary_paths:
            try:
                self._clear_unmounted_temproot()
                cp = self._run_storage_commit(ordinary_paths)
            finally:
                _restore_upper_modes(upper_modes)
        else:
            _restore_upper_modes(upper_modes)
            cp = subprocess.CompletedProcess(cmd, 0, "", "")
        commit_output = (cp.stdout or "") + "\n" + (cp.stderr or "")
        if cp.returncode == 0 and "couldn't commit" in commit_output:
            cp = subprocess.CompletedProcess(
                cp.args,
                1,
                cp.stdout,
                cp.stderr,
            )
        if cp.returncode == 0 and materialized_groups:
            self._materialize_hardlink_groups(materialized_groups)
        if cp.returncode == 0:
            self._restore_committed_metadata(metadata)
            self._cached_summary = {}
            self._cached_digests = self.upperdir_digests()
            self._pending_snapshot_changes = None
        return cp

    def _run_storage_commit(self, paths: Optional[Sequence[str]]) -> subprocess.CompletedProcess:
        """Publish an already stopped upper without starting another sandbox.

        The bundled try command uses this same native helper when installed,
        but its interactive commit entry point first runs a dummy command in
        a new mount namespace. Storage publication needs only the helper.
        Custom try executables and installations without it keep their path.
        """
        root = Path(__file__).resolve().parents[2]
        bundled = {root/'scripts/try-wrapper.sh', root/'third_party/try/try',
                   root/'third_party/try/scripts/try'}
        helper = shutil.which('try-commit')
        use_native = helper is not None and self.try_bin.resolve() in {
            candidate.resolve() for candidate in bundled if candidate.is_file()}
        if use_native:
            with tempfile.TemporaryDirectory(prefix='.storage-commit-',dir=self.sandbox_dir) as directory:
                filters = Path(directory)
                exclude, include = filters/'exclude', filters/'include'
                exclude.write_text('/run/mount\n/run/try_trace.log\n')
                patterns = self._include_patterns(paths) if paths is not None else []
                include.write_text(''.join(pattern+'\n' for pattern in patterns))
                return subprocess.run(
                    [helper,'-E',str(exclude),'-I',str(include),str(self.sandbox_dir)],
                    cwd=str(self.workspace),text=True,stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,check=False)
        command = [str(self.try_bin)]
        if paths is not None:
            for pattern in self._include_patterns(paths):
                command.extend(['-I',pattern])
        command.extend(['commit',str(self.sandbox_dir)])
        return subprocess.run(command,cwd=str(self.workspace),text=True,input='y\n',
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)

    def _clear_unmounted_temproot(self) -> None:
        """Discard only inactive mount views, preserving versioned upper state."""
        assert self.sandbox_dir is not None
        root = self.sandbox_dir / "temproot"
        if root.is_symlink():
            raise RuntimeError("refusing symlink sandbox temproot")
        if not root.exists():
            return
        prefix = str(root.absolute()).rstrip("/")
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            mountpoint = line.split()[4]
            mountpoint = re.sub(
                r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), mountpoint
            )
            if mountpoint == prefix or mountpoint.startswith(prefix + "/"):
                raise RuntimeError("refusing cleanup of mounted sandbox temproot")
        _remove_overlay_tree(root)
        root.mkdir()

    def reset(self) -> None:
        """Hard reset overlay (legacy). Prefer rollback_steps for surgical restore."""
        self._stop_worker()
        if self._upper_topology is not None:
            self._upper_topology.close()
        assert self.sandbox_dir is not None
        subprocess.run(["chmod", "-R", "u+rwX", str(self.sandbox_dir)], check=False)
        for child in list(self.sandbox_dir.iterdir()):
            if child.name in ("agenttx.json", "layers"):
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                try:
                    child.unlink()
                except FileNotFoundError:
                    pass
        self._cached_summary = {}
        self._cached_digests = {}
        self._pending_snapshot_changes = None

    def rollback_causal(
        self, step_ids: List[int], paths: Sequence[str]
    ) -> None:
        """Restore only causal write/delete paths and retain independent steps."""
        self._stop_worker()
        assert self.sandbox_dir is not None and self.layers is not None
        if not step_ids:
            return
        self.layers.restore_paths(min(step_ids), self.sandbox_dir / "upperdir", list(paths))
        self.layers.drop_from(step_ids)
        self._repair_worker_sandbox()
        self._cached_summary = {}
        self._cached_digests = self.upperdir_digests()
        self._pending_snapshot_changes = None

    def rollback_causal_groups(
        self,
        step_ids: List[int],
        path_groups: Sequence[tuple[int, Sequence[str]]],
    ) -> None:
        """Restore path groups from their respective pre-step snapshots."""
        self._stop_worker()
        assert self.sandbox_dir is not None and self.layers is not None
        if not step_ids:
            return
        upper = self.sandbox_dir / "upperdir"
        # Paths restored from the same version may be hard-link aliases even
        # when their directory trees do not overlap. Copy them together so
        # LayerStore uses one inode memo instead of splitting the object.
        version_paths: Dict[int, List[str]] = {}
        for before_step_id, paths in path_groups:
            version_paths.setdefault(before_step_id, []).extend(paths)
        for before_step_id, paths in sorted(version_paths.items()):
            self.layers.restore_paths(before_step_id, upper, paths)
        self.layers.drop_from(step_ids)
        self._repair_worker_sandbox()
        self._cached_summary = {}
        self._cached_digests = self.upperdir_digests()
        self._pending_snapshot_changes = None

    def rollback_steps(self, step_ids: List[int]) -> None:
        """Restore upperdir to snapshot taken before min(step_ids)."""
        self._stop_worker()
        assert self.sandbox_dir is not None and self.layers is not None
        if not step_ids:
            return
        first = min(step_ids)
        upper = self.sandbox_dir / "upperdir"
        self.layers.restore_before(first, upper)
        self.layers.drop_from(step_ids)
        # OverlayFS's workdir/index stores handles to the previous upper inode
        # generation. A restored upper must not reuse those handles on remount.
        self._repair_worker_sandbox()
        self._cached_summary = {}
        self._cached_digests = self.upperdir_digests()
        self._pending_snapshot_changes = None

    def close(self, destroy: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_worker()
        if self._upper_topology is not None:
            self._upper_topology.close()
        if not destroy and self.layers is not None:
            # Blob reachability is unchanged during normal execution; defer
            # this directory scan until the session is explicitly retained.
            self.layers.gc_blobs()
        if self._cmd_script is not None:
            shutil.rmtree(self._cmd_script.parent, ignore_errors=True)
            self._cmd_script = None
        if destroy and self._owns_sandbox and self.sandbox_dir is not None:
            subprocess.run(["chmod", "-R", "u+rwX", str(self.sandbox_dir)], check=False)
            shutil.rmtree(self.sandbox_dir, ignore_errors=True)
            self.sandbox_dir = None

    def __enter__(self) -> "SharedSemisolate":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
