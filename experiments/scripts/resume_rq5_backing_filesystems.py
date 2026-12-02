#!/usr/bin/env python3
"""Resume an interrupted backing-filesystem campaign from its recorded plan."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import bench_rq5_backing_filesystems as bench
import bench_rq5_checkpoint_lifetime as common


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('storage', 'perf', 'module', 'ext4', 'xfs', 'output', 'cgroup'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.output/'manifest.json').read_text())
    assert not (args.output/'complete.json').exists()
    assert all(common.sha(Path(path)) == digest for path, digest in manifest['sources'].items())
    items = manifest['plan']
    paths = sorted((args.output/'sessions').glob('*.json'))
    for index, path in enumerate(paths):
        assert path.name == f'{index:06}.json'
        row = json.loads(path.read_text())
        assert row['status'] == 'passed'
        assert all(row[key] == value for key, value in items[index].items())
    assert args.ext4.is_dir() and args.xfs.is_dir() and args.cgroup.is_dir()
    print(f'Resuming at {len(paths)}/{len(items)}', flush=True)
    storage = common.load_storage(args.storage)
    for item in items[len(paths):]:
        common.atomic(args.output/'progress.json', dict(state='running', completed=item['serial'],
            total=len(items), current=item))
        if item['kind'] == 'resources':
            group = args.cgroup/f's{item["serial"]:06}'
            group.mkdir()
            command = [sys.executable, str(Path(bench.__file__).resolve())]
            for name in ('storage', 'perf', 'module', 'ext4', 'xfs', 'output'):
                command += ['--'+name, str(getattr(args, name))]
            command += ['--cgroup', str(group), '--one', json.dumps(item)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=180)
            group.rmdir()
            record = json.loads((args.output/'sessions'/f'{item["serial"]:06}.json').read_text())
            if result.returncode:
                print(result.stdout+result.stderr, flush=True)
        else:
            record = bench.one(args, item, storage)
        if record['status'] != 'passed':
            common.atomic(args.output/'progress.json', dict(state='failed', completed=item['serial']+1,
                total=len(items), current=item, error=record.get('error')))
            raise RuntimeError(record.get('error', record.get('cleanup_error')))
        if (item['serial']+1) % 20 == 0:
            print(json.dumps(dict(completed=item['serial']+1, total=len(items))), flush=True)
    assert all(common.sha(Path(path)) == digest for path, digest in manifest['sources'].items())
    args.ext4.rmdir()
    args.xfs.rmdir()
    args.cgroup.rmdir()
    common.atomic(args.output/'complete.json', dict(passed=len(items), failed=0,
        measured=sum(item['phase']=='measure' for item in items), model_calls=0,
        all_source_hashes_unchanged=True))
    common.atomic(args.output/'progress.json', dict(state='complete', completed=len(items), total=len(items)))


if __name__ == '__main__':
    main()
