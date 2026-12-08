import html
import re

from dictionary_app.utils.normalize_headword import has_keep_acc, resolve_headword

from markup_app.localization import strings
from markup_app.services.broken_link_analyzer import OUTCOME_RESOLVED
from markup_app.services.link_text import (
    attr_matches, canonical_markup_text, normalize_headword,
    split_attr_sense_tail, split_sense_tail
)
from markup_app.utils.xml_patterns import ATTR_ID_RE, HW_ATTRS_TEXT_RE


def format_link_tooltip(deps, title):
    lines = [html.escape(title)]
    grouped = {}
    for dep in deps:
        label = ', '.join(dep['hws'])
        grouped.setdefault(label, []).append(html.escape(dep['raw']))
    for label, raws in grouped.items():
        lines.append(
            f'&bull; <b>{html.escape(label)}</b>: {", ".join(raws)}'
        )
    return '<br>'.join(lines)


def build_link_marks(broken_links, text, entry_id):
    cur_link = None
    entry_tag = re.search(r'<entry\b([^>]*)>', text)
    if entry_tag:
        id_match = ATTR_ID_RE.search(entry_tag.group(1))
        if id_match:
            cur_link = id_match.group(1)
    cur_hws = []
    cur_hw_ids = set()
    cur_hw_norms = set()
    for hw_match in HW_ATTRS_TEXT_RE.finditer(text):
        raw_hw = canonical_markup_text(hw_match.group(2)).strip()
        if not raw_hw:
            continue
        cur_hws.append(raw_hw)
        cur_hw_norms.add(normalize_headword(raw_hw))
        cur_hw_norms.add(resolve_headword(
            raw_hw, has_keep_acc(hw_match.group(1))))
        hw_id_match = ATTR_ID_RE.search(hw_match.group(1))
        if hw_id_match:
            cur_hw_ids.add(hw_id_match.group(1))

    def still_targets(occ):
        ea = split_attr_sense_tail(occ['entry_attr'])[0]
        ha = split_attr_sense_tail(occ['hw_attr'])[0]
        if ea:
            if not ((cur_link and attr_matches(ea, cur_link))
                    or any(attr_matches(ea, h) for h in cur_hws)):
                return False
            if ha and not (ha in cur_hw_ids
                           or any(attr_matches(ha, h) for h in cur_hws)):
                return False
            return True
        if ha:
            return ha in cur_hw_ids or any(
                attr_matches(ha, h) for h in cur_hws)
        word = split_sense_tail(occ['word'])[0]
        return normalize_headword(word) in cur_hw_norms

    target_norms = set()
    target_ids = set()
    entry_targeted = False
    deps = []
    for occ in broken_links.see_occurrences():
        if occ['outcome'] != OUTCOME_RESOLVED:
            continue
        row = occ['row']
        if row is None or row[0] != entry_id:
            continue
        if not still_targets(occ):
            continue
        entry_targeted = True
        norm = resolve_headword(row[1], row[4] if len(row) > 4 else 0)
        hw_id_value = row[3] if len(row) > 3 and row[3] else None
        target_norms.add(norm)
        if hw_id_value:
            target_ids.add(hw_id_value)
        deps.append({
            'norm': norm,
            'id': hw_id_value,
            'hws': broken_links.owning_hw_texts(occ['block'], occ['start']),
            'raw': occ['block'][occ['start']:occ['end']],
        })
    g_elements = []
    for match in re.finditer(r'<g\b([^>]*)>', text):
        attr = re.search(r'\bhw\s*=\s*"([^"]*)"', match.group(1))
        if attr and attr.group(1):
            close = text.find('</g>', match.end())
            g_end = close + len('</g>') if close != -1 else match.end()
            g_elements.append({
                'attr': attr.group(1),
                'span': (match.start(), g_end),
            })
            target_ids.add(attr.group(1))
    g_attrs = [g['attr'] for g in g_elements]
    hw_offsets = []
    tooltips = {}
    highlights = {}
    for match in HW_ATTRS_TEXT_RE.finditer(text):
        hw_id = ATTR_ID_RE.search(match.group(1))
        hw_text = canonical_markup_text(match.group(2)).strip()
        inner = resolve_headword(hw_text, has_keep_acc(match.group(1)))
        if (inner in target_norms
                or any(attr_matches(attr, hw_text) for attr in g_attrs)
                or (hw_id and hw_id.group(1) in target_ids)):
            hw_offsets.append(match.start())
            hw_deps = [
                dep for dep in deps
                if dep['norm'] == inner
                or (d_id := dep['id']) and hw_id and d_id == hw_id.group(1)
            ]
            if hw_deps:
                tooltips[match.start()] = format_link_tooltip(
                    hw_deps, strings.editor.link_dependencies.headword.tooltip
                )
            g_spans = [
                g['span'] for g in g_elements
                if attr_matches(g['attr'], hw_text)
                or (hw_id and g['attr'] == hw_id.group(1))
            ]
            if g_spans:
                highlights[match.start()] = g_spans
    if not entry_targeted and not hw_offsets:
        return [], {}, {}
    offsets = list(hw_offsets)
    entry_tooltip = format_link_tooltip(
        deps, strings.editor.link_dependencies.entry.tooltip
    ) if deps else None
    for match in re.finditer(r'<entry\b[^>]*>', text):
        offsets.append(match.start())
        if entry_tooltip is not None:
            tooltips[match.start()] = entry_tooltip
    return offsets, tooltips, highlights
