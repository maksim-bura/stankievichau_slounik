import argparse
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DICTIONARY_DIR = PROJECT_ROOT / 'dictionary_app' / 'data' / 'dictionary'
RAW_DIR = PROJECT_ROOT / 'markup_app' / 'data' / 'dictionary_raw'
XML_GLOB = 'dictionary_*.xml'
RAW_GLOB = 'dictionary_*_raw.txt'
DEFAULT_EXAMPLES = 3
DEFAULT_WIDTH = 160
PRESETS = {
    'syn-space': r'</(?:hw|g|t|ex)> — <see syn=',
    'syn-tight': r'</(?:hw|g|t|ex)>—<see syn=',
    'see-syn': r'<see syn=',
    'dash-t': r'</[a-z]+> — <t>',
    'dash-t-tight': r'</[a-z]+>—<t>',
    'keep-acc': r'<hw keep-acc=',
    'hw-id': r'<hw id=',
    'entry-id': r'<entry id=',
    'hw-excl': r'<hw excl=',
    'omit': r'<omit>',
    'lang': r'<lang code=',
    'br-self': r'<br />',
    'br-pair': r'<br></br>',
    'etym': r'\[ <st>из русск\.',
    'p': r'<p>',
}


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument('--preset', action='append', default=[])
    parser.add_argument('--pattern', action='append', default=[])
    parser.add_argument('--raw', action='store_true')
    parser.add_argument('--examples', type=int, default=DEFAULT_EXAMPLES)
    parser.add_argument('--width', type=int, default=DEFAULT_WIDTH)
    parser.add_argument('--out', default='')
    return parser.parse_args()


def preset_specs(names):
    selected = []
    for name in names or ['all']:
        if name == 'all':
            selected.extend(sorted(PRESETS))
        elif name in PRESETS:
            selected.append(name)
        else:
            raise SystemExit('unknown preset: %s (expected all or %s)' % (
                name, ', '.join(sorted(PRESETS))))
    return [(name, PRESETS[name]) for name in selected]


def pattern_specs(values):
    specs = []
    for value in values:
        name, separator, expression = value.partition('=')
        if not separator or not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            name, expression = value, value
        specs.append((name.strip(), expression.strip()))
    return specs


def collect_files(include_raw):
    files = sorted(DICTIONARY_DIR.glob(XML_GLOB))
    if include_raw:
        files.extend(sorted(RAW_DIR.glob(RAW_GLOB)))
    return files


def read_text(path):
    return path.read_text(encoding='utf-8-sig')


def file_label(path):
    label = path.stem
    if label.startswith('dictionary_'):
        label = label[len('dictionary_'):]
    if label.endswith('_raw'):
        label = label[:-len('_raw')] + ':raw'
    return label


def line_of(text, position):
    return text.count('\n', 0, position) + 1


def clip(text, start, end, width):
    line_start = text.rfind('\n', 0, start) + 1
    line_end = text.find('\n', end)
    if line_end < 0:
        line_end = len(text)
    line = text[line_start:line_end].strip()
    if len(line) <= width:
        return line
    offset = start - line_start
    window = max(0, offset - width // 3)
    window = min(window, len(line) - width)
    prefix = '...' if window else ''
    suffix = '...' if window + width < len(line) else ''
    return prefix + line[window:window + width] + suffix


def scan(files, expression, examples, width):
    try:
        regex = re.compile(expression)
    except re.error as exc:
        raise SystemExit('bad pattern %s: %s' % (expression, exc))
    total = 0
    counts = []
    found = []
    failures = []
    for path in files:
        try:
            text = read_text(path)
        except (OSError, UnicodeDecodeError) as exc:
            failures.append('%s: %s' % (path.name, exc))
            continue
        matches = list(regex.finditer(text))
        if not matches:
            continue
        counts.append((file_label(path), len(matches)))
        total += len(matches)
        seen = set()
        for match in matches:
            line = line_of(text, match.start())
            if line in seen or len(found) >= examples:
                continue
            seen.add(line)
            found.append('%s:%d: %s' % (
                path.name, line, clip(text, match.start(), match.end(), width)))
    return total, counts, found, failures


def report(specs, files, examples, width):
    lines = []
    failures = []
    for name, expression in specs:
        total, counts, found, problems = scan(files, expression, examples, width)
        failures.extend(problems)
        detail = ', '.join('%s=%d' % item for item in counts)
        lines.append('%s  total=%d  %s' % (name, total, detail or '-'))
        lines.append('  regex: %s' % expression)
        for item in found:
            lines.append('  ' + item)
        if not total:
            lines.append('  (no match)')
    lines.append('scanned %d file(s)' % len(files))
    return lines, failures


def main():
    args = parse_args()
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    specs = preset_specs(args.preset) + pattern_specs(args.pattern)
    if not specs:
        specs = preset_specs([])
    files = collect_files(args.raw)
    if not files:
        print('no dictionary files under %s' % DICTIONARY_DIR)
        return 1
    lines, failures = report(specs, files, max(args.examples, 0), args.width)
    output = '\n'.join(lines)
    if args.out:
        Path(args.out).write_text(output + '\n', encoding='utf-8')
    else:
        print(output)
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
