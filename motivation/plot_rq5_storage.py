#!/usr/bin/env python3
"""Plot partial-update costs separately from checkpoint and resource costs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
from xml.etree import ElementTree

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.path import Path as PlotPath
from matplotlib.patches import Patch
from matplotlib.legend_handler import HandlerTuple
from fontTools.pens.recordingPen import RecordingPen
from fontTools.svgLib.path import parse_path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from motivation.plot_motivation_four import CM, configure_style, compact_top_legend

SOURCES = {
    'storage': ROOT/'review/rq5-checkpoint-depth-20261127/summary.json',
    'partial': ROOT/'review/rq5-partial-overwrite-20261117/summary.json',
    'branchfs': ROOT/'review/rq5-branchfs-20261117/summary.json',
    'branchfs_high': ROOT/'review/rq5-checkpoint-depth-20261127/branchfs/summary.json',
    'try': ROOT/'review/rq5-try-20261117/summary.json',
}
OUTPUT = ROOT/'paper/figures/rq5-storage'
RQ5_PALETTE = {'white': '#ffffff', 'gray': '#999999', 'black': '#252525',
               'lancet': '#b40000'}
CONTROL_PATTERNS = {'white': '//', 'gray': '//', 'black': '//'}
VARIANTS = {'native': ('Native FS', 'white', CONTROL_PATTERNS['white']),
            'overlay-sync': ('OverlayFS', 'gray', ''),
            'deltafs': ('DeltaBox', 'gray', CONTROL_PATTERNS['gray']),
            'branchfs': ('BranchFS', 'black', ''),
            'try': ('try', 'black', CONTROL_PATTERNS['black']),
            'agenttx-overlay': ('Lancet', 'lancet', '')}
LAYERED = ('overlay-sync', 'branchfs', 'try', 'deltafs', 'agenttx-overlay')
PARTIAL_VARIANTS = ('native', 'overlay-sync', 'branchfs',
                    'try', 'deltafs', 'agenttx-overlay')
LEGEND_STYLE = dict(fontsize=7.7, handlelength=1.65, handleheight=1.0,
                    handletextpad=.45, columnspacing=1.0, labelspacing=.8,
                    borderaxespad=0, handler_map={tuple: HandlerTuple(ndivide=1, pad=0)})


def legend_handle(color, hatch):
    fill = Patch(facecolor=RQ5_PALETTE[color], hatch=hatch,
                 edgecolor='#f0f0f0' if color == 'black' else '#3f3f3f', linewidth=0)
    border = Patch(facecolor='none', edgecolor='#3f3f3f', linewidth=.35)
    return fill, border


def save_style_options():
    fig = plt.figure(figsize=(17.8*CM, 2.6*CM))
    handles, labels = [], []
    for color, pattern in CONTROL_PATTERNS.items():
        for name, hatch in (('solid', ''), ('patterned', pattern)):
            handles.append(legend_handle(color, hatch))
            labels.append(f'{color.capitalize()} / {name}')
    fig.legend(handles, labels, loc='center', ncol=3, **LEGEND_STYLE)
    for suffix in ('pdf', 'png'):
        fig.savefig(OUTPUT/f'style-options.{suffix}', dpi=300,
                    bbox_inches='tight', pad_inches=.08)
    plt.close(fig)


def load_missing_marker():
    # Use the downloaded icon as a vector to avoid dark raster edges in PDF.
    node = ElementTree.parse(OUTPUT/'close-thick.svg').getroot().find(
        '{http://www.w3.org/2000/svg}path')
    pen = RecordingPen()
    parse_path(node.attrib['d'], pen)
    vertices, codes = [], []
    for operation, points in pen.value:
        if operation == 'closePath':
            vertices.append(vertices[0])
            codes.append(PlotPath.CLOSEPOLY)
        else:
            vertices.extend((x, -y) for x, y in points)
            codes.append({'moveTo': PlotPath.MOVETO, 'lineTo': PlotPath.LINETO}[operation])
    vertices = np.asarray(vertices)
    vertices -= (vertices.min(axis=0)+vertices.max(axis=0))/2
    return PlotPath(vertices, codes), node.attrib['fill']


def main(only=None):
    configure_style()
    plt.rcParams['hatch.linewidth'] = .5
    summaries = {key: json.loads(path.read_text()) for key, path in SOURCES.items()}
    storage_cases = tuple(str(depth) for depth in summaries['storage']['protocol']['depths'])
    storage_protocol = summaries['storage']['protocol']
    expected_storage_runs = 2*(4*4*storage_protocol['commit_repeats']
        + 3*len(storage_cases)*(storage_protocol['checkpoint_repeats']
        + 2*storage_protocol['resource_pairs']))
    assert summaries['storage']['counts']['measured'] == expected_storage_runs
    assert summaries['partial']['counts']['measured'] == 2700
    assert summaries['branchfs']['counts']['measured'] == 280
    assert summaries['branchfs_high']['counts']['measured'] == 160
    assert summaries['try']['counts']['measured'] == 280
    assert len({s['kernel'] for s in summaries.values()}) == 1
    assert all(s['counts']['failed'] == 0 for s in summaries.values())
    # Preserve font sizes while reducing the tightly cropped export to 70% height.
    partial_fig, partial_axes = plt.subplots(1, 2, figsize=(8.5*CM, 3.09*CM))
    storage_fig, storage_axes = plt.subplots(2, 4, figsize=(17.8*CM, 7.2*CM))
    axes = [*partial_axes, *storage_axes.flat]
    evidence = {fs: {} for fs in ('ext4', 'xfs-reflink')}
    missing_annotations = []
    # Pictogrammers Material Design Icons, close-thick (license beside the asset).
    missing_marker, missing_color = load_missing_marker()
    panels = [
            ('partial', 'io', 'edit_write_kib', 1, 'KiB', 'Write I/O (KiB/edit)', 'Write I/O',
             ['1 MiB'], ('1024',), PARTIAL_VARIANTS, ('ext4', 'xfs-reflink')),
            ('partial', 'io', 'edit_synced_ms', 1, 'ms', 'Time (ms/edit)', 'Edit latency',
             ['1 MiB'], ('1024',), PARTIAL_VARIANTS, ('ext4', 'xfs-reflink')),
    ]
    storage_metrics = (
        ('latency', 'snapshot_ms', 1, 'ms', 'ms / checkpoint', 'Checkpoint latency'),
        ('latency', 'lifecycle_ms', 1, 'ms', 'Time (ms)', 'Workflow time'),
        ('resources', 'storage_kib', 1024, 'MiB', 'Extra storage (MiB)', 'Storage overhead'),
        ('resources', 'memory_kib', 1024, 'MiB', 'Extra memory (MiB)', 'Memory overhead'),
    )
    panels.extend(('storage', section, metric, divisor, unit, ylabel, title,
                   storage_cases, storage_cases, LAYERED, (filesystem,))
                  for filesystem in ('ext4', 'xfs')
                  for section, metric, divisor, unit, ylabel, title in storage_metrics)
    for index, (ax, panel) in enumerate(zip(axes, panels)):
        campaign, section, metric, divisor, unit, ylabel, title, ticks, cases, variants, filesystems = panel
        letter = chr(ord('a')+index)
        display_letter = chr(ord('a')+(index if index < 2 else index-2))
        width = (.96 if campaign == 'storage' else 1.08)/len(variants)
        gap = .65 if campaign == 'storage' else .28
        spacing = 1.22 if campaign == 'storage' else 1.0
        lower, upper = 0., 0.
        positions = []
        for block, filesystem in enumerate(filesystems):
            data = (summaries[campaign]['io'][filesystem] if campaign == 'partial'
                    else summaries[campaign]['filesystems'][filesystem][section])
            data = {**data, **(summaries['branchfs']['io'][filesystem] if campaign == 'partial'
                             else summaries['branchfs']['filesystems'][filesystem][section])}
            data = {**data, **(summaries['try']['io'][filesystem] if campaign == 'partial'
                             else summaries['try']['filesystems'][filesystem][section])}
            if campaign == 'storage':
                data['branchfs'] = {**data['branchfs'],
                    **summaries['branchfs_high']['filesystems'][filesystem][section]['branchfs']}
                assert all(case in data[variant] for variant in LAYERED if variant != 'try'
                           for case in cases)
            key = 'xfs-reflink' if filesystem == 'xfs' else filesystem
            x = np.arange(len(cases))*spacing+block*(len(cases)*spacing+gap)
            positions.extend(x)
            evidence[key][letter] = dict(campaign=campaign, source_filesystem=filesystem,
                                        metric=metric, unit=unit, groups={},
                                        variant_sources={v: v if v in ('branchfs', 'try') else campaign
                                                         for v in variants})
            for offset, variant in enumerate(variants):
                name, color, hatch = VARIANTS[variant]
                available = [case for case in cases if case in data[variant]]
                groups = [data[variant][case][metric] for case in available]
                expected = 10 if section == 'resources' else 20
                assert all(g['n'] == len(g['samples']) == expected for g in groups)
                assert all(np.isclose(np.mean(g['samples']), g['mean']) for g in groups)
                means = np.array([g['mean'] for g in groups])/divisor
                lows = np.array([g['ci95'][0] for g in groups])/divisor
                highs = np.array([g['ci95'][1] for g in groups])/divisor
                available_x = np.array([x[cases.index(case)] for case in available])
                ax.bar(available_x+(offset-(len(variants)-1)/2)*width, means, width=width*.96,
                    color=RQ5_PALETTE[color], hatch=hatch,
                    edgecolor='#f0f0f0' if color == 'black' else '#3f3f3f',
                    linewidth=.3, zorder=3)
                evidence[key][letter]['groups'][variant] = {
                    case:dict(mean=float(mean), ci95=[float(low), float(high)], n=g['n'],
                              source=('branchfs_high' if campaign == 'storage'
                                      and variant == 'branchfs' and case in ('50', '100')
                                      else variant if variant in ('branchfs', 'try') else campaign))
                    for case, mean, low, high, g in zip(available, means, lows, highs, groups)}
                lower, upper = min(lower, min(means)), max(upper, max(means))
            assert 'deltafs' in evidence[key][letter]['groups']
        ax.set_xticks(positions, ['Ext4', 'XFS'] if campaign == 'partial'
                      else ticks*len(filesystems))
        edge_padding = .68 if campaign == 'storage' else .58
        ax.set_xlim(-edge_padding, positions[-1]+edge_padding)
        ax.set_ylabel(ylabel, fontsize=7, labelpad=3)
        ax.set_xlabel(('Backing filesystem\n' + f'({display_letter}) {title}')
                      if campaign == 'partial' else f'({display_letter}) Checkpoint count',
                      fontsize=7, labelpad=5)
        if campaign == 'storage' and index < 6:
            ax.set_title(title, fontsize=7, pad=4)
        ax.tick_params(direction='in', labelsize=6.5, length=2, pad=2)
        ax.tick_params(axis='x', length=0, pad=3)
        ax.grid(axis='y', color='#e5e5e5', linewidth=.35, zorder=0)
        ax.set_axisbelow(True)
        ax.yaxis.set_major_locator(plt.MaxNLocator(4))
        ax.set_ylim(lower*1.25, upper*1.15)
        if metric == 'edit_write_kib':
            ax.set_yscale('log', base=2)
            ax.set_ylim(2, 1600)
            ax.set_yticks([4, 16, 64, 256, 1024], ['4', '16', '64', '256', '1024'])
        if metric in ('snapshot_ms', 'lifecycle_ms'):
            positive = [point['mean'] for filesystem in evidence.values() if letter in filesystem
                        for group in filesystem[letter]['groups'].values()
                        for point in group.values() if point['mean'] > 0]
            ax.set_yscale('log')
            ax.set_ylim(min(positive)/10, upper*2)
            ax.yaxis.set_major_locator(matplotlib.ticker.LogLocator(base=10, numticks=12))
            ax.yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
        if lower < 0:
            ax.axhline(0, color='#737373', linewidth=.35)
        if campaign == 'storage':
            missing = [case for case in cases if case not in data['try']]
            try_offset = variants.index('try')-(len(variants)-1)/2
            missing_x = [x[cases.index(case)]+try_offset*width for case in missing]
            ax.scatter(missing_x, [.19]*len(missing_x), marker=missing_marker,
                       s=3.6**2, color=missing_color, edgecolors='none',
                       transform=ax.get_xaxis_transform(), zorder=5)
            missing_annotations.extend(dict(filesystem=filesystem, figure=display_letter,
                                            variant='try', checkpoint_count=case,
                                            marker='dark red vector close-thick icon',
                                            reason='no complete measurement')
                                       for case in missing)
    storage_fig.text(.018, .704, 'Ext4', rotation=90, va='center', fontsize=8, fontweight='bold')
    storage_fig.text(.018, .296, 'XFS', rotation=90, va='center', fontsize=8, fontweight='bold')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    outputs = []
    figures = (
        (partial_fig, 'FIG-RQ5-Partial-Updates', PARTIAL_VARIANTS,
         dict(left=.14, right=.99, bottom=.34, top=.87, wspace=.55),
         dict(fontsize=5.8, handlelength=1.1, columnspacing=.65)),
        (storage_fig, 'FIG-RQ5-Storage', LAYERED,
         dict(left=.09, right=.995, bottom=.15, top=.85, wspace=.28, hspace=.40),
         dict(fontsize=7, handlelength=1.5, columnspacing=1.2)),
    )
    for fig, stem, variants, layout, legend_style in figures:
        if only is not None and stem != only:
            plt.close(fig)
            continue
        fig.legend([legend_handle(VARIANTS[v][1], VARIANTS[v][2]) for v in variants],
            [VARIANTS[v][0] for v in variants], loc='upper center',
            bbox_to_anchor=(.52, .995), ncol=len(variants),
            **{**LEGEND_STYLE, **legend_style})
        fig.subplots_adjust(**layout)
        compact_top_legend(fig)
        for suffix in ('pdf', 'png'):
            path = OUTPUT/f'{stem}.{suffix}'
            fig.savefig(path, dpi=300, bbox_inches='tight', pad_inches=.025)
            shutil.copy2(path, ROOT/'paper/img'/path.name)
            outputs.append(str(path.relative_to(ROOT)))
        plt.close(fig)
    audit = dict(sources={key: dict(path=str(path.relative_to(ROOT)),
                     sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for key, path in SOURCES.items()},
                 by_filesystem=evidence, palette=RQ5_PALETTE, variants=VARIANTS,
                 annotations=missing_annotations, uncertainty_displayed=False,
                 layout='two figures: 1 by 2 partial-update costs; 2 by 4 checkpoint and resource costs',
                 figures={
                     'FIG-RQ5-Partial-Updates': {'a': 'a', 'b': 'b'},
                     'FIG-RQ5-Storage': {chr(ord('a')+i): chr(ord('c')+i) for i in range(8)},
                 },
                 outputs=outputs,
                 filesystem_order=['ext4', 'xfs-reflink'], panel_count=10,
                 logarithmic_panels=['a', 'c', 'd', 'g', 'h'],
                 counts={key: summary['counts'] for key, summary in summaries.items()},
                 protocol={key: summary['protocol'] for key, summary in summaries.items()})
    if only is None:
        (OUTPUT/'figure-data.json').write_text(json.dumps(audit, indent=2)+'\n')
        save_style_options()
    print('Generated '+(only or 'separate partial-update and checkpoint/resource figures')+'.')


if __name__ == '__main__':
    main()
