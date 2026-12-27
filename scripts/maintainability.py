# Copyright (c) 2026
"""Adapt jscpd and rust-code-analysis reports to pull request warnings."""

import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

ROOTS = ['server/app', 'web/src', 'kernel/src']
EXCLUDE = ['**/*.test.*', '**/*.spec.*', '**/tests/**', '**/fixtures/**', '**/generated/**']


def warn(path, line, text):
    print(f'::warning file={quote(path)},line={line}::{text.splitlines()[0]}')


def duplicates(base, tree, out):
    subprocess.run(['npx', '--yes', 'jscpd@5.4.4', '--baseline-from-ref', base, '--new-only',
                    '-m', 'weak', '-k', '70', '-l', '10', '-r', 'json', '-o', out,
                    '-i', ','.join(EXCLUDE), '-f', 'python,typescript,tsx,rust', *ROOTS],
                   cwd=tree, check=True)
    clones = json.loads((out / 'jscpd-report.json').read_text())['duplicates']
    for clone in clones:
        a, b = clone['firstFile'], clone['secondFile']
        warn(a['name'], a['start'], f"Duplicate of {b['name']}:{b['start']}")
        warn(b['name'], b['start'], f"Duplicate of {a['name']}:{a['start']}")
    return f'jscpd: {len(clones)} new duplicates'


def scores(node, scope):
    occurrences = Counter()
    for child in node['spaces']:
        name = child['name'] or '<anonymous>'
        occurrences[name] += 1
        key = (*scope, (name, occurrences[name]))
        if child['kind'] == 'function':
            total = child['metrics']['cyclomatic']['sum']
            nested = sum(item['metrics']['cyclomatic']['sum'] for item in child['spaces'])
            yield key, (int(total - nested), child['start_line'])
        yield from scores(child, key)


def metrics(tree, out, renames):
    out.mkdir()
    subprocess.run(['rust-code-analysis-cli', '-m', '-O', 'json', '-o', out,
                    *[arg for root in ROOTS for arg in ('-p', root)], '-X', *EXCLUDE],
                   cwd=tree, check=True)
    result = {}
    for report in out.rglob('*.json'):
        node = json.loads(report.read_text())
        path = node['name']
        result.update(scores(node, (renames.get(path, path),)))
    if not result:
        raise ValueError('No function metrics')
    return result


def complexity(old, new):
    def debt(data):
        return sum(max(0, score - 10) for score, _ in data.values())

    count = 0
    for key, (score, line) in new.items():
        previous = old.get(key, (0,))[0]
        if score > max(10, previous):
            count += 1
            warn(key[0], line, f'{key[-1][0]} complexity: {previous} -> {score}')
    return f'Cyclomatic regressions: {count}; debt: {debt(old)} -> {debt(new)}'


def main(tool, base, head):
    base = subprocess.check_output(['git', 'merge-base', base, head], text=True).strip()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        tree = root / 'source'
        subprocess.run(['git', 'worktree', 'add', '--detach', tree, head], check=True)
        try:
            if tool == 'jscpd':
                return duplicates(base, tree, root)
            names = subprocess.check_output(['git', 'diff', '--name-status', '-z', '--diff-filter=R',
                                             '-M', base, head], text=True).split('\0')
            new = metrics(tree, root / 'head', {})
            subprocess.run(['git', 'checkout', '--detach', base], cwd=tree, check=True)
            old = metrics(tree, root / 'base', dict(zip(names[1::3], names[2::3], strict=True)))
            return complexity(old, new)
        finally:
            subprocess.run(['git', 'worktree', 'remove', '--force', tree], check=True)


if __name__ == '__main__':
    summary = main(*sys.argv[1:])
    print(summary)
    if 'GITHUB_STEP_SUMMARY' in os.environ:
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as report:
            print(summary, file=report)
