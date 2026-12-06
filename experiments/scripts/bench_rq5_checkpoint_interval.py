"""Measure serial checkpoint stalls on two already-mounted private test volumes."""
import argparse
import json
import multiprocessing
from pathlib import Path
import random
import resource
import subprocess
import tempfile
from time import perf_counter_ns as now

from bench_rq5_checkpoint_lifetime import load_storage


INTERVALS = (0, 1, 2, 5, 10, 25, 50)
COMMANDS = 100


def switches():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return usage.ru_nvcsw + usage.ru_nivcsw


def workload(view, interval, pipe):
    pauses = []
    path = view / "seed"
    initial_switches = switches()
    for index in range(COMMANDS):
        if interval and index % interval == 0:
            start = now()
            pipe.send(index)
            if pipe.recv() != index:
                raise RuntimeError("checkpoint acknowledgement mismatch")
            pauses.append(now() - start)
        payload = bytes([index // 2 + 1]) * 4096
        if index % 2 == 0:
            path.write_bytes(payload)
        elif path.read_bytes() != payload:
            raise RuntimeError("read did not observe the preceding write")
    pipe.send((pauses, switches() - initial_switches))


def run(storage, volume, interval):
    with tempfile.TemporaryDirectory(dir=volume) as directory:
        root = Path(directory)
        workspace = root / "data"
        workspace.mkdir()
        (workspace / "seed").write_bytes(bytes(4096))
        clock_start = now()
        session = storage.SnapshotSession(workspace, root / "state", metadata_copy=True)
        # Spawn a fresh interpreter so the worker inherits no mount handles.
        ctx = multiprocessing.get_context("spawn")
        server, client = ctx.Pipe()
        proc = ctx.Process(target=workload, args=(session.view, interval, client))
        checkpoint_times = []
        try:
            proc.start()
            client.close()
            boundaries = range(0, COMMANDS, interval) if interval else ()
            for index in boundaries:
                assert server.recv() == index
                begin = now()
                session.snapshot()
                checkpoint_times.append(now() - begin)
                server.send(index)
            pauses, worker_switches = server.recv()
            proc.join()
            assert proc.exitcode == 0 and len(pauses) == len(checkpoint_times)
            session.commit()
        finally:
            if proc.is_alive():
                proc.terminate()
                proc.join()
            server.close()
            session.close(destroy=True)
        elapsed = now() - clock_start
        assert (workspace / "seed").read_bytes() == bytes([COMMANDS // 2]) * 4096
        return dict(workflow_ns=elapsed, pause_ns=pauses, checkpoint_ns=checkpoint_times,
                    worker_switches=worker_switches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("storage", "ext4", "xfs", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    storage = load_storage(args.storage)
    volumes = {"ext4": args.ext4, "xfs": args.xfs}
    for fs, path in volumes.items():
        assert subprocess.check_output(["findmnt", "-T", str(path), "-no", "FSTYPE"], text=True).strip() == fs
    rng = random.Random(20261203)
    with args.output.open("x") as output:
        for rep in range(-1, 20):
            batch = [(fs, n) for fs in volumes for n in INTERVALS]
            rng.shuffle(batch)
            for fs, n in batch:
                row = run(storage, volumes[fs], n)
                print(json.dumps(dict(fs=fs, interval=n, rep=rep, **row)), file=output, flush=True)


if __name__ == "__main__":
    main()
