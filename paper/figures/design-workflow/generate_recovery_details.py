#!/usr/bin/env python3
"""Additional editable design figures using the existing diagram style."""
from __future__ import annotations

import json
import sys

sys.dont_write_bytecode = True

import generate_diagrams as g


def dependency_closure():
    s = g.overview_canvas('dependency-closure-visual', 9.27)
    v = g.DetailStyle(s)
    v.NODE_PT = 20
    panel_fill = 'D9D9D9'
    title_pt = 19
    panel_title_pt = 23
    output_title_pt = 21

    def cell(x, y, width, height, label, *, color='black', label_offset=0):
        s.rect(x, y, width, height, color, 'white', lw=.75)
        center = y + height / 2 + label_offset
        v.label(x + .04, center, width - .08, label, color=color)

    def component(x, y, title, number):
        s.circle(x, y, .135, 'red', panel_fill, lw=.85)
        v.label(x - .105, y, .21, number, color='red')
        v.label(x + .23, y, 3.70, title, size=title_pt, bold=True, align='left')

    s.rect(.28, .15, 8.04, .38, 'black', 'white', lw=.75)
    v.label(.32, .34, 7.96, 'Tool calls', size=panel_title_pt)
    v.label(.28, .82, 2.03, 'Execution', size=title_pt, bold=True, align='left')
    s.line(2.22, .82, 2.46, .82, 'black', dash=True, lw=.80, arrow=False)
    s.line(4.52, .82, 8.32, .82, 'black', dash=True, lw=.80, arrow=False)
    v.label(2.77, .82, 1.65, 'Tool-call arguments', note=True, align='left')
    s.rect(.28, 1.12, 8.04, 2.18, 'black', panel_fill, lw=.90)
    v.arrow([(2.59, .53), (2.59, 1.12)], role='call_arguments')
    component(.61, 1.42, 'State tracer', '1')
    for y, label in ((1.76, 'File events'), (2.22, 'Results / arguments')):
        cell(.50, y, 2.70, .37, label)
        center = y + .185
        s.line(3.20, center, 3.45, center, 'black', lw=v.FLOW_PT, arrow=False)
    s.line(3.45, 1.945, 3.45, 2.405, 'black', lw=v.FLOW_PT, arrow=False)
    cell(.50, 2.70, 2.70, .37, 'Save file versions')

    s.rect(4.19, 1.27, 3.93, 1.89, 'black', panel_fill, lw=.65)
    v.label(4.37, 1.54, 3.54, 'Dependency graph', size=panel_title_pt, align='left')
    v.arrow([(3.45, 2.175), (4.19, 2.175)], role='record_edges')
    v.label(3.50, 2.01, .65, 'Edges', note=True)
    call_width, call_height = .47, .32
    nodes = {'E3': (4.38, 2.02), 'E4': (5.42, 2.02), 'E6': (6.47, 2.02),
             'E7': (5.42, 2.48), 'E8': (6.47, 2.48), 'E5': (7.48, 2.02)}
    for call, (x, y) in nodes.items():
        cell(x, y, call_width, call_height, call, label_offset=.02)
    file_edges = g.EXAMPLE['filesystem_edges']
    for parent, child in file_edges:
        x, y = nodes[parent]
        target_x, target_y = nodes[child]
        if (parent, child) == ('E3', 'E6'):
            v.arrow([(x + call_width / 2, y), (x + call_width / 2, 1.83),
                     (target_x + call_width / 2, 1.83), (target_x + call_width / 2, target_y)],
                    dash=True, role='file')
        else:
            v.arrow([(x + call_width, y + call_height / 2),
                     (target_x, target_y + call_height / 2)], dash=True, role='file')
    v.arrow([(4.615, 2.34), (4.615, 2.64), (5.42, 2.64)], color='red', role='result')
    for x, label, color, dashed in ((4.47, 'File edge', 'black', True),
                                     (6.22, 'Context edge', 'red', False)):
        v.arrow([(x, 2.99), (x + .35, 2.99)], color=color, dash=dashed, role='legend')
        v.label(x + .46, 2.99, 1.34, label, note=True, align='left')

    v.label(.28, 3.56, 2.03, 'Rollback', size=title_pt, bold=True, align='left')
    s.line(2.12, 3.56, 3.88, 3.56, 'black', dash=True, lw=.80, arrow=False)
    s.line(4.18, 3.56, 8.32, 3.56, 'black', dash=True, lw=.80, arrow=False)

    s.rect(.50, 3.99, 3.25, 1.19, 'black', 'white', lw=.75)
    v.label(.55, 4.22, 3.15, 'User-space checkpoints', size=panel_title_pt)
    current_versions = g.EXAMPLE['merged_before'][:2]
    restored_versions = g.EXAMPLE['merged_after'][:2]
    checkpoints = (('C0', g.EXAMPLE['lower'][:2]), ('C1', current_versions))
    for index, (name, versions) in enumerate(checkpoints):
        row_y = 4.44 + index * .36
        v.label(.72, row_y + .17, .57, name)
        for x, version in zip((1.60, 2.63), versions):
            cell(x, row_y, .72, .30, version, label_offset=.02)
    v.arrow([(.50, 2.885), (.14, 2.885), (.14, 4.22), (.50, 4.22)],
            role='record_checkpoints')
    v.label(.25, 3.83, 1.62, 'Object versions', note=True, align='left')

    v.label(4.39, 4.20, 3.73, 'User request', size=panel_title_pt)
    cell(4.39, 4.49, 1.71, .35, 'File f')
    v.label(6.16, 4.665, .33, 'or', color='gray')
    cell(6.55, 4.49, 1.57, .35, 'Dir. d')

    s.rect(.28, 5.27, 8.04, 3.87, 'black', panel_fill, lw=.90)
    file_roots = ', '.join(g.EXAMPLE['file_roots'])
    seed_top = 5.83
    seed_bottom = seed_top + .37
    seed_join = 6.59
    cell(4.39, seed_top, 1.71, .37, file_roots, color='red')
    cell(6.55, seed_top, 1.57, .37, 'E7', color='red')
    for center in (5.245, 7.335):
        v.arrow([(center, 4.84), (center, seed_top)], color='red', role='request')
    v.label(4.14, 5.47, 1.04, 'File scope', note=True, color='red')
    v.label(7.44, 5.47, .83, 'Dir.', note=True, color='red')

    search_top = 5.56
    search_bottom = search_top + 1.27
    s.rect(.51, search_top, 3.43, 1.27, 'black', 'white', lw=.75)
    v.label(.57, search_top + .23, 3.31, 'Forward search', size=panel_title_pt)
    search_rows = ((file_roots, '+E6, E7', '+E8'), ('E7', '+E8'))
    columns = ((.66, .90), (1.79, 1.08), (3.11, .68))
    for row_y, hops in zip((search_top + .47, search_top + .87), search_rows):
        row_columns = columns[:len(hops)]
        for (x, width), label in zip(row_columns, hops):
            cell(x, row_y, width, .30, label, color='red', label_offset=.02)
        for (x, width), (next_x, _) in zip(row_columns, row_columns[1:]):
            center = row_y + .15
            v.arrow([(x + width, center), (next_x, center)], color='red', role='search_hop')
    v.arrow([(4.615, 3.16), (4.615, 3.43), (4.07, 3.43),
             (4.07, 5.41), (2.225, 5.41), (2.225, search_top)], role='graph')
    v.label(4.17, 3.83, 1.69, 'Recorded graph', note=True, align='left')
    v.arrow([(7.335, seed_bottom), (7.335, seed_join), (4.30, seed_join),
             (4.30, 5.91), (3.94, 5.91)], color='red', role='search')
    s.line(5.245, seed_bottom, 5.245, seed_join, 'red', lw=v.FLOW_PT, arrow=False)
    v.label(5.74, 6.41, 1.16, 'Seeds', note=True, color='red')
    component(4.41, 6.98, 'State selector', '2')

    s.line(.49, 7.29, 1.71, 7.29, 'gray', lw=.58, arrow=False)
    s.line(1.96, 7.29, 8.11, 7.29, 'gray', lw=.58, arrow=False)
    rollback_split = (2.08, 7.49)
    s.curve((1.83, search_bottom), (1.83, 7.13), (1.86, 7.49), rollback_split,
            color='red', lw=v.FLOW_PT, arrow=False)
    v.label(2.00, 7.12, 1.71, 'Rollback set S', note=True, color='red', align='left')

    synchronizer_top = 7.76
    example_y = synchronizer_top + .44
    example_center = example_y + .17
    s.rect(.50, synchronizer_top, 3.55, .90, 'black', 'white', lw=.75)
    v.label(.56, synchronizer_top + .22, 3.43, 'Filesystem', size=output_title_pt)
    for x, versions, file_color in ((.66, current_versions, 'black'),
                                    (2.56, restored_versions, 'red')):
        for index, version in enumerate(versions):
            cell(x + index * .56, example_y, .48, .34, version,
                 color=file_color if index == 0 else 'black',
                 label_offset=.02)
    v.arrow([(1.76, example_center), (2.49, example_center)],
            color='red', role='restore_versions')

    s.rect(4.55, synchronizer_top, 3.55, .90, 'black', 'white', lw=.75)
    v.label(4.61, synchronizer_top + .22, 3.43, 'Agent context', size=output_title_pt)
    context_before = ('E5/r5', 'E6/r6')
    context_after = ('E5/r5',)
    cell(4.68, example_y, .83, .34, context_before[0], label_offset=.02)
    cell(5.59, example_y, .83, .34, context_before[1], color='red', label_offset=.02)
    v.arrow([(6.51, example_center), (6.94, example_center)],
            color='red', role='filter_context')
    cell(6.94, example_y, 1.02, .34, context_after[0], label_offset=.02)

    for center in (2.275, 6.325):
        v.arrow([rollback_split, (center, rollback_split[1]), (center, synchronizer_top)],
                color='red', role='apply')
    v.arrow([(.50, 4.95), (.14, 4.95), (.14, example_center), (.50, example_center)],
            role='read_checkpoints')
    v.label(.33, 7.54, 1.58, 'Saved versions', note=True, align='left')
    component(2.56, 8.91, 'State synchronizer', '3')

    layout_report = v.report()
    layout_report['typography']['heading_pt'] = title_pt
    layout_report['typography']['panel_title_pt'] = panel_title_pt
    notes = '''The State tracer adds a node for each tool call. It
records file dependencies from accesses and mutations and result dependencies
from values reused as arguments. The graph includes the independent E5.
The tracer saves changed object versions and manages checkpoints in user
space. The checkpoint table shows f and g before E3 (C0) and after E5
(C1).

The State selector starts at E3 and E4 for file f with checkpoint C0,
or at E7 for directory d, where E7 created p. It follows file and result edges
forward. Each plus sign marks newly reached tool calls. The file request adds
E6 and E7, then E8. The directory request adds E8. The State synchronizer
uses the resulting set S to
restore the filesystem and synchronize agent context. For the file
request, restoration takes f0 from C0 and keeps the current g1. The
context excerpt shows two call/result pairs from the same turn.
Rollback keeps E5/r5 and removes E6/r6.
'''
    return g.finish(s, 'Lancet-Dependency-Closure.pptx',
                    'Lancet-Dependency-Closure.pdf', notes, dict(
                        title='Overview of LANCET',
                        style_reference='GOGETAFS components figure supplied by the user',
                        components=['State tracer', 'State selector', 'State synchronizer'],
                        filesystem_history='User-space checkpoints',
                        checkpoint_examples=dict(checkpoints),
                        filesystem_example=dict(current=current_versions,
                                                restored=restored_versions),
                        context_example=dict(current=context_before,
                                             restored=context_after),
                        overview_steps=[1, 2, 3],
                        dependency_sources=['file events', 'results and arguments'],
                        filesystem_edges=file_edges,
                        message_edges=g.EXAMPLE['message_edges'],
                        file_roots=g.EXAMPLE['file_roots'],
                        directory_roots=['E7'],
                        forward_search_rows=search_rows,
                        recovery_outputs=dict(file=g.EXAMPLE['selected_steps'],
                                              directory=['E7', 'E8']),
                        synchronized_outputs=['filesystem', 'agent context'],
                        **layout_report))


def rollback_selector():
    s = g.overview_canvas('rollback-selector-visual', 4.64)
    v = g.DetailStyle(s)
    v.NODE_PT = 20
    panel_fill = 'D9D9D9'
    node_width, node_height = .60, .34
    file_edges = g.EXAMPLE['filesystem_edges']
    result_edges = g.EXAMPLE['message_edges']
    cases = (
        (.28, 'File rollback', 'File f', g.EXAMPLE['file_roots'],
         g.EXAMPLE['selected_steps'], g.SELECTED_LABEL.removeprefix('S = ')),
        (4.40, 'Directory rollback', 'Dir. d', ['E7'], ['E7', 'E8'], '{E7, E8}'),
    )

    def cell(x, y, width, height, label, *, color='black'):
        s.rect(x, y, width, height, color, 'white', lw=.75)
        v.label(x + .04, y + height / 2, width - .08, label, color=color)

    s.rect(.28, .12, 8.04, 4.40, 'black', panel_fill, lw=.90)
    s.circle(.61, .42, .135, 'red', panel_fill, lw=.85)
    v.label(.505, .42, .21, '2', color='red')
    v.label(.84, .42, 3.70, 'State selector', size=19, bold=True, align='left')
    s.line(4.30, .66, 4.30, 4.37, 'gray', lw=.58, arrow=False)

    for left, title, request, seeds, selected, output in cases:
        v.label(left + .17, .84, 3.58, title, size=23)
        v.label(left + .17, 1.16, 1.48, 'User request', note=True)
        v.label(left + 2.35, 1.16, 1.40, 'Seeds', note=True, color='red')
        cell(left + .17, 1.34, 1.48, .38, request)
        cell(left + 2.35, 1.34, 1.40, .38, ', '.join(seeds), color='red')
        v.arrow([(left + 1.65, 1.53), (left + 2.35, 1.53)],
                color='red', role='select_seeds')
        v.arrow([(left + 3.05, 1.72), (left + 3.05, 2.09)],
                color='red', role='seed_search')

        s.rect(left + .17, 2.09, 3.58, 1.56, 'black', 'white', lw=.75)
        v.label(left + .23, 2.30, 3.46, 'Forward search', size=23)
        nodes = {
            'E3': (left + .36, 2.70), 'E4': (left + 1.19, 2.70),
            'E6': (left + 2.02, 2.70), 'E5': (left + 2.85, 2.70),
            'E7': (left + 1.19, 3.18), 'E8': (left + 2.02, 3.18),
        }

        for source, target in file_edges + result_edges:
            start_x, start_y = nodes[source]
            end_x, end_y = nodes[target]
            is_file = [source, target] in file_edges
            color = 'black' if is_file else 'red'
            if source not in selected:
                color = 'light'
            if start_y != end_y:
                points = [(start_x + node_width / 2, start_y + node_height),
                          (start_x + node_width / 2, end_y + node_height / 2),
                          (end_x, end_y + node_height / 2)]
            elif (source, target) == ('E3', 'E6'):
                points = [(start_x + node_width / 2, start_y),
                          (start_x + node_width / 2, 2.53),
                          (end_x + node_width / 2, 2.53),
                          (end_x + node_width / 2, end_y)]
            else:
                points = [(start_x + node_width, start_y + node_height / 2),
                          (end_x, end_y + node_height / 2)]
            v.arrow(points, color=color, dash=is_file,
                    role='file' if is_file else 'result')

        for call, (x, y) in nodes.items():
            label = f'+{call}' if call in selected and call not in seeds else call
            cell(x, y, node_width, node_height, label,
                 color='red' if call in selected else 'black')

        v.arrow([(left + 2.705, 3.65), (left + 2.705, 4.02)],
                color='red', role='emit_rollback_set')
        v.label(left + .08, 4.20, 1.54, 'Rollback set S',
                note=True, color='red', align='left')
        cell(left + 1.66, 4.02, 2.09, .36, output, color='red')

    report = v.report()
    report.update(title='State Selector', file_roots=g.EXAMPLE['file_roots'],
                  directory_roots=['E7'], file_rollback=g.EXAMPLE['selected_steps'],
                  directory_rollback=['E7', 'E8'], paper_include_width_fraction=.9,
                  primary_font_at_actual_paper_width_pt=round(v.NODE_PT * .9 * 3.35 / g.WIDTH, 2))
    return g.finish(s, 'Lancet-Rollback-Selector.pptx', 'Lancet-Rollback-Selector.pdf',
                    'A file request for f since C0 selects E3 and E4 as seeds. '
                    'A request for directory d starts at E7, which created p in d. Forward search marks each '
                    'additional tool call reached by a file or result edge. '
                    'The marked tool calls form the rollback set S.', report)


def context_alignment():
    s = g.canvas('context-alignment-visual', 5.72)
    s.rect(.10, .10, 8.40, .62, 'black', 'white', lw=.85)
    g.heading(s, .28, .23, 3.20, 'Shared invalidation')
    g.text(s, 3.82, .23, 4.28, g.SELECTED_LABEL, 21, 'red',
           bold=True)
    g.line(s, (4.30, .77), (4.30, .82), kind='flow', arrow=False)
    g.curve(s, (4.30,.82), (3.30,.82), (1.60,.82), (1.60,.98), kind='flow')
    g.curve(s, (4.30,.82), (4.95,.82), (6.00,.82), (6.00,.98), kind='flow')

    g.panel(s, .10, 1.04, 3.00, 2.60, 'Filesystem', 1,
            primary=True)
    g.text(s, .32, 1.78, 2.56, 'Restore f, h, p', 19)
    for x, value in zip((.35, 1.30, 2.25), ('f0', 'h0', '∅')):
        g.box(s, x, 2.17, .62, .35, value, state='restored', size=20)
    g.text(s, .33, 2.74, .73, 'Keep', 19, align='left')
    g.box(s, 1.64, 2.71, .80, .35, 'g1', state='retained', size=20)
    g.text(s, .32, 3.20, 2.56, 'Recheck', 19)

    g.panel(s, 3.50, 1.04, 5.00, 2.60, 'Agent context', 2,
            primary=True)
    turns = g.EXAMPLE['turns']
    for i, turn in enumerate(turns):
        y = 1.87 + .54 * i
        g.text(s, 3.72, y+.025, .75, f'Turn {i+1}', 18,
               align='left')
        for j, name in enumerate(turn):
            g.box(s, 4.52 + .94*j, y, .85, .37, f'{name}/r{name[1:]}',
                  state='selected' if name in g.EXAMPLE['selected_steps']
                  else 'retained', size=18.5)

    g.line(s, (1.60, 3.70), (1.60, 4.00), kind='flow')
    g.line(s, (6.00, 3.70), (6.00, 4.00), kind='flow')
    g.panel(s, .10, 4.06, 8.40, 1.10, 'Next model request', 3,
            primary=True)
    for x, w, value, state in [(.32, 1.85, 'System + task', 'normal'),
                                (2.38, 2.45, 'E1/r1, E2/r2', 'retained'),
                                (5.07, 1.48, 'E5/r5', 'retained'),
                                (6.80, 1.40, 'Notice', 'normal')]:
        g.box(s, x, 4.72, w, .34, value, state=state, size=19)
    g.legend(s, 5.34, restored=True)
    notes = '''The trajectory's turns are (E1,E2,E3), (E4), (E5,E6,E7,E8).
E3 writes f1 and returns a filename. E4 overwrites f with f2. Independent E5
writes g1. E6 reads f2 and deletes h. E7 reuses E3's filename to create p1;
E8 reads p1. S={E3,E4,E6,E7,E8} drives filesystem and context rollback.
The restored filesystem contains f0,g1,h0,absent(p). Projection retains
E1/E2 in the first mixed turn and E5 in the third, omitting the second turn.
Each displayed history cell pairs a tool call with its result. The next request
includes system/task, E1/r1,E2/r2,E5/r5 and a rollback notice. The original
audit history remains available. This asset remains outside the main paper;
the overview shows the same mixed-turn projection.
'''
    return g.finish(s, 'Lancet-Context-Alignment.pptx',
                    'Lancet-Context-Alignment.pdf', notes, dict(
                        title='Filesystem and agent-context alignment',
                        selected_steps=g.EXAMPLE['selected_steps'],
                        retained_steps=g.EXAMPLE['retained_steps'],
                        illustrative_turns=[list(turn) for turn in turns],
                        restored_objects=['f', 'h', 'p'],
                        retained_objects=['g'],
                        next_request=['system/task', 'E1/r1', 'E2/r2',
                                      'E5/r5', 'rollback notice'],
                        audit_history_preserved=True))


if __name__ == '__main__':
    reports = [dependency_closure(), rollback_selector(), context_alignment()]
    print(json.dumps([dict(title=r['title'], native_shapes=r['native_shapes'],
                           text_fit_issues=r['text_fit_issues'],
                           bounds_issues=r['bounds_issues']) for r in reports],
                     indent=2))
