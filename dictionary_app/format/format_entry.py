import re
import xml.etree.ElementTree as ElementTree
from collections import OrderedDict
from .link_handler import LinkHandler
from .source_mapper import source_mapper
from dictionary_app.utils.remove_accents import remove_accents
from dictionary_app.utils.normalize_headword import strip_quotes
from dictionary_app.utils.extract_content_text import canonical_text, d_hw_variants
from dictionary_app.utils.constants import (
    ARROW_MARKER, ENTRY_BULLET, SENSE_ANCHOR_PREFIX,
)
from dictionary_app.utils.xml_schema import ATTR_ID, ATTR_HW, ATTR_ENTRY, ATTR_N, ATTR_KEEP_ACC, ATTR_EXCL

_ITALIC_TEXT_TAGS = {'g', 'ex', 'i', 'st', 'see'}

_PLAIN_PAREN_TAGS = _ITALIC_TEXT_TAGS | {'hw', 'lang', 'omit'}

_PAREN_WRAP_RE = re.compile(r'[()]')

_BOLD_BRACKET_TAGS = {'hw', 'src', 'st'}

_EXCLUDED_CHAR = '\x00'

_SUBENTRY_INDENT = (
    f'<span class="subentry-indent">{ENTRY_BULLET}</span>'
)

_TAG_CLASSES = {
    'hw': 'hw',
    'g': 'g',
    'ex': 'ex',
    'i': 'i',
    'b': 'b',
    'n': 'n',
    'abbr': 'abbr',
    'see': 'see',
    'p': 'p',
    't': 't',
}


def _get_class_for_tag(tag):
    return _TAG_CLASSES.get(tag, '')


def _text_char_html_positions(inner_html):
    positions = []
    in_tag = False
    for index, char in enumerate(inner_html):
        if in_tag:
            if char == '>':
                in_tag = False
        elif char == '<':
            in_tag = True
        else:
            positions.append(index)
    return positions


def _mask_excluded_text(element):
    parts = []
    if element.text:
        parts.append(_EXCLUDED_CHAR * len(element.text))
    for child in element:
        parts.append(_mask_excluded_text(child))
        if child.tail:
            parts.append(_EXCLUDED_CHAR * len(child.tail))
    return ''.join(parts)


def _source_match_text(element):
    parts = []
    if element.text:
        parts.append(element.text)
    for child in element:
        if child.get(ATTR_EXCL) is not None:
            parts.append(_mask_excluded_text(child))
        elif child.tag in ('src', 'st'):
            parts.append(_mask_excluded_text(child))
        else:
            parts.append(_source_match_text(child))
        if child.tail:
            parts.append(child.tail)
    return ''.join(parts)


def _link_abbreviations(inner_html, source_text, abbreviations, tag):
    if not abbreviations:
        return inner_html
    char_positions = _text_char_html_positions(inner_html)
    if not char_positions:
        return inner_html
    matches = []
    search_from = 0
    for abbr, variant in abbreviations:
        start = source_text.find(variant, search_from)
        if start == -1:
            continue
        end = min(start + len(variant), len(char_positions))
        if start >= end:
            continue
        matches.append((start, end, abbr))
        search_from = start + len(variant)
    if not matches:
        return inner_html
    result_parts = []
    html_cursor = 0
    for start, end, abbr in matches:
        html_start = char_positions[start]
        html_end = char_positions[end - 1] + 1
        if html_start < html_cursor:
            continue
        result_parts.append(inner_html[html_cursor:html_start])
        result_parts.append(LinkHandler.create_link(
            tag, abbr, inner_html[html_start:html_end]
        ))
        html_cursor = html_end
    result_parts.append(inner_html[html_cursor:])
    return ''.join(result_parts)


def _find_bracket_bold(element):
    children = list(element)
    runs = []
    if element.text:
        runs.append((-1, element.text))
    for idx, child in enumerate(children):
        if child.tail:
            runs.append((idx, child.tail))

    text_positions = []
    tail_positions = {}
    i = 0
    while i < len(runs):
        open_child, open_text = runs[i]
        open_pos = open_text.find('[')
        if open_pos == -1:
            i += 1
            continue

        j = i
        close_run = -1
        close_pos = -1
        while j < len(runs):
            close_child, close_text = runs[j]
            base = open_pos + 1 if j == i else 0
            pos = close_text.find(']', base)
            if pos != -1:
                close_run = j
                close_pos = pos
                break
            j += 1
        if close_run == -1:
            i += 1
            continue

        start_child = 0 if open_child == -1 else open_child + 1
        end_child = runs[close_run][0]
        if end_child < start_child:
            i = close_run + 1
            continue

        inner_tags = [c.tag for c in children[start_child:end_child + 1]]
        if (inner_tags and 'hw' in inner_tags
                and all(tag in _BOLD_BRACKET_TAGS for tag in inner_tags)):
            if open_child == -1:
                text_positions.append(open_pos)
            else:
                tail_positions.setdefault(open_child, []).append(open_pos)
            if runs[close_run][0] == -1:
                text_positions.append(close_pos)
            else:
                tail_positions.setdefault(runs[close_run][0], []).append(close_pos)
        i = close_run + 1

    return text_positions, tail_positions


def _bold_brackets(text, positions):
    if not positions:
        return text
    parts = []
    last = 0
    for pos in sorted(positions):
        parts.append(text[last:pos])
        parts.append(f'<b>{text[pos]}</b>')
        last = pos + 1
    parts.append(text[last:])
    return ''.join(parts)


def plain_parens(text):
    if not text or ('(' not in text and ')' not in text):
        return text
    parts = []
    pos = 0
    for m in re.finditer(r'<[^>]+>', text):
        parts.append(_PAREN_WRAP_RE.sub(lambda x: f'<span class="p">{x.group(0)}</span>', text[pos:m.start()]))
        parts.append(m.group(0))
        pos = m.end()
    parts.append(_PAREN_WRAP_RE.sub(lambda x: f'<span class="p">{x.group(0)}</span>', text[pos:]))
    return ''.join(parts)


class FormatContext:
    def __init__(self, subheadword=None, senses=None, headword=None):
        self.subheadword = subheadword
        self.senses = senses
        self.headword = headword


_format_context = None


def set_target_subheadword(headword):
    global _format_context
    _format_context = FormatContext(subheadword=headword)


def set_target_senses(sense_parts, headword=None):
    global _format_context
    _format_context = FormatContext(senses=sense_parts, headword=remove_accents(headword) if headword else None)


def clear_target():
    global _format_context
    _format_context = None


_FORMAT_CACHE_MAX_SIZE = 512

_format_cache = OrderedDict()


def format_entry(xml_string, is_sources=False):
    global _format_context
    if not is_sources and _format_context is None:
        cached = _format_cache.get(xml_string)
        if cached is not None:
            _format_cache.move_to_end(xml_string)
            return cached

    root = ElementTree.fromstring(xml_string)
    context = _format_context or FormatContext()
    main_variants = None
    if not is_sources:
        main_variants = _d_variants(root)
        for text in d_hw_variants(root, exclude_n=True):
            normalized = remove_accents(text)
            if normalized and normalized not in main_variants:
                main_variants.append(normalized)
    content = process_element(root, context, is_sources, main_variants)

    html = f"<body>{content}</body>"

    if not is_sources and _format_context is None:
        _format_cache[xml_string] = html
        while len(_format_cache) > _FORMAT_CACHE_MAX_SIZE:
            _format_cache.popitem(last=False)
    if not is_sources:
        clear_target()
    return html


def _sense_matches_headword(target_headword, variants=None):
    if not target_headword:
        return True
    if variants:
        return target_headword in variants
    return True


def _d_variants(element):
    return [remove_accents(text) for text in d_hw_variants(element)]


def _follows_line_break(children, index):
    if index == 0:
        return False
    previous = children[index - 1]
    if previous.tag != 'br':
        return False
    return not (previous.tail or '').strip()


def process_element(element, context, is_sources=False, current_variants=None):
    parts = []
    children = list(element)
    text_positions, tail_positions = _find_bracket_bold(element)
    if text_positions and element.text:
        element.text = _bold_brackets(element.text, text_positions)
    for tail_idx, tail_pos_list in tail_positions.items():
        child_tail = children[tail_idx].tail
        if child_tail:
            children[tail_idx].tail = _bold_brackets(child_tail, tail_pos_list)

    if element.text:
        parts.append(plain_parens(element.text) if element.tag in _PLAIN_PAREN_TAGS else element.text)

    for index, child in enumerate(children):
        new_variants = current_variants
        if child.tag == 'd':
            d_variants = _d_variants(child)
            if d_variants:
                new_variants = d_variants

        is_target_sense = False
        if context and context.senses and child.tag == 'sense':
            sense_attribute = child.get(ATTR_N)
            if sense_attribute:
                normalized = int(sense_attribute) if sense_attribute.isdigit() else sense_attribute
                if normalized in context.senses and _sense_matches_headword(context.headword, current_variants):
                    is_target_sense = True

        is_target_headword = False
        if context and context.subheadword and child.tag == 'hw':
            child_hw_text = canonical_text(child).strip()
            if child.get(ATTR_KEEP_ACC) is not None:
                is_target_headword = child_hw_text == context.subheadword
            else:
                is_target_headword = remove_accents(child_hw_text) == remove_accents(context.subheadword)

        if child.tag == 'br':
            parts.append('<br>')
            if child.tail:
                parts.append(child.tail)
            continue

        tag_class = _get_class_for_tag(child.tag)

        if LinkHandler.is_link_tag(child.tag):
            if child.tag in ('src', 'st'):
                source_text = _source_match_text(child)
                inner_html = process_element(
                    child, context, is_sources, new_variants
                )

                if source_text.strip():
                    abbreviations = source_mapper.extract_abbreviations(
                        source_text
                    )

                    def _wrap_src(content):
                        if child.tag == 'src':
                            return f'<span class="src">{content}</span>'
                        return (
                            '<span class="st">'
                            + plain_parens(content)
                            + '</span>'
                        )

                    parts.append(_wrap_src(
                        _link_abbreviations(
                            inner_html, source_text, abbreviations, child.tag
                        )
                    ))
                else:
                    parts.append('')
            else:
                entry_attr = child.get(ATTR_ENTRY)
                hw_attr = child.get(ATTR_HW)
                display_text = ''.join(child.itertext()).strip() or child.text or ''
                canonical_display = canonical_text(child).strip() or display_text
                see_text = strip_quotes(canonical_display) or canonical_display
                if entry_attr:
                    entry_attr = strip_quotes(entry_attr)
                if hw_attr:
                    hw_attr = strip_quotes(hw_attr)
                _, see_sense_parts = LinkHandler.parse_link_text(see_text, keep_accents=True)
                sense_suffix = ''
                if see_sense_parts:
                    sense_suffix = ' ' + ' '.join(str(part) for part in see_sense_parts)
                if entry_attr:
                    target_part = hw_attr + sense_suffix if hw_attr else see_text
                    link_target = '%s|%s' % (entry_attr, target_part)
                elif hw_attr:
                    link_target = hw_attr + sense_suffix
                else:
                    link_target = see_text
                    if see_text and any(grand == 'n' for grand in child) \
                            and re.match(r'^[,\s]*\d', child.tail or ''):
                        link_target += (child.tail or '')
                if link_target:
                    if any(grand.tag == 'b' for grand in child.iter()):
                        bold_word, bold_senses = LinkHandler.parse_link_text(
                            see_text, keep_accents=True)
                        if bold_word:
                            bold_suffix = ''
                            if bold_senses:
                                bold_suffix = ' ' + ' '.join(str(part) for part in bold_senses)
                            bold_display = process_element(
                                child, context, is_sources, new_variants)
                            link_html = LinkHandler.create_word_attr_link(
                                bold_word + bold_suffix, bold_display)
                        else:
                            link_html = LinkHandler.create_link('see', link_target, display_text)
                    elif entry_attr or hw_attr:
                        link_html = LinkHandler.create_word_attr_link(link_target, display_text)
                    else:
                        link_html = LinkHandler.create_link('see', link_target, display_text)
                    parts.append(f'<span class="see">{link_html}</span>')
                else:
                    parts.append(f'<span class="see">{plain_parens(display_text)}</span>')
        else:
            inner_parts = []

            if child.tag == 'd' and _follows_line_break(children, index):
                inner_parts.append(_SUBENTRY_INDENT)

            if is_target_headword:
                inner_parts.append(f'<span class="headword-arrow">{ARROW_MARKER}</span>')

            if len(child) > 0:
                inner_parts.append(process_element(child, context, is_sources, new_variants))
            else:
                if child.text:
                    inner_parts.append(plain_parens(child.text) if child.tag in _PLAIN_PAREN_TAGS else child.text)

            inner_html = ''.join(inner_parts)

            if is_target_sense:
                sense_id = f"{SENSE_ANCHOR_PREFIX}{sense_attribute}"
                parts.append(f'<span class="sense-arrow">{ARROW_MARKER}</span>')
                parts.append(f'<span id="{sense_id}" class="{tag_class}">{inner_html}</span>' if tag_class else f'<span id="{sense_id}">{inner_html}</span>')
            elif is_sources and child.tag == 'abbr' and child.text:
                anchor_id = child.text.rstrip(':').rstrip('.')
                parts.append(f'<span id="{anchor_id}" class="{tag_class}">{inner_html}</span>' if tag_class else f'<span id="{anchor_id}">{inner_html}</span>')
            elif not is_sources and child.tag == 'hw':
                hw_text = canonical_text(child).strip() or child.text
                sep = ''
                if child.tail and child.tail.startswith((',', ':', ';', '.', '…', '?')):
                    sep = child.tail[0]
                    child.tail = child.tail[1:]
                    if sep == ',' and child.tail.startswith(','):
                        sep += ','
                        child.tail = child.tail[1:]

                if child.get(ATTR_KEEP_ACC) is not None:
                    anchor_id = child.get(ATTR_ID) or hw_text
                else:
                    anchor_id = child.get(ATTR_ID) or remove_accents(hw_text)
                parts.append(f'<span id="{anchor_id}" class="{tag_class}">{inner_html}{sep}</span>' if tag_class else f'<span id="{anchor_id}">{inner_html}{sep}</span>')
            elif tag_class:
                parts.append(f'<span class="{tag_class}">{inner_html}</span>')
            else:
                parts.append(inner_html)

        if child.tail:
            parts.append(plain_parens(child.tail) if element.tag in _PLAIN_PAREN_TAGS else child.tail)

    return ''.join(parts)
