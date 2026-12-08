import xml.etree.ElementTree as ElementTree

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QTabWidget, QPushButton, QGridLayout, QMenu
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor, QTextCharFormat

from dictionary_app.format.format_entry import format_entry
from dictionary_app.widgets.dict_text_browser import install_no_blue_focus_style
from dictionary_app.theme.styles import ENTRY_STYLESHEET
from dictionary_app.theme.layout_constants import (
    LAYOUT_MARGINS, LAYOUT_SPACING, BUTTON_SIZE, ICON_TEXT_MARGIN
)
from markup_app.theme.layout_constants import (
    EDITOR_TOOLBAR_MARGINS, EDITOR_TOOLBAR_SPACING, EDITOR_TOOLBAR_GAP
)
from markup_app.theme.styles import ENTRY_CHECKED_TOGGLE_STYLE, TAG_BUTTON_STYLE
from markup_app.utils.constants import (
    COMBINING_ACCENTS, DOTTED_CIRCLE, FLOPPY_MARKER
)
from markup_app.localization import strings
from markup_app.panels.tag_button import TagButton, UniformTabBar
from markup_app.panels.xml_text_edit import XmlTextEdit, strip_link_markers
from markup_app.services.find_digraph_spans import find_digraph_spans
from dictionary_app.utils.normalize_headword import resolve_headword
from dictionary_app.utils.justify_document import justify_document
from dictionary_app.utils.measure_scrollbars import overlay_right_inset
from dictionary_app.utils.constants import CHECK_BLANK, EXPANDED_TRIANGLE_GLYPH


TAG_BUTTON_GROUPS = [
    ['d', 'hw', 'sep', 'n', 'g', 'sense', 't', 'ex', 'st', 'src', 'see', 'lang'],
    ['br'],
    ['p', 'i', 'b'],
]

TAG_DROPDOWN_TAGS = ['omit', 'entry']

SELF_CLOSING_TAGS = ('br', 'sep')

_AUTHOR_TAB_INDEX = 1


def _pin_text_to_icon_strip(edit):
    document = edit.document()
    frame_format = document.rootFrame().frameFormat()
    if frame_format.rightMargin() == ICON_TEXT_MARGIN:
        return
    frame_format.setRightMargin(ICON_TEXT_MARGIN)
    document.rootFrame().setFrameFormat(frame_format)


class EditorPane(QWidget):
    content_changed = Signal()
    link_marks_stale = Signal()
    selection_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_modified = False
        self._baseline = ''
        self._overlay_layout = None

        layout = QVBoxLayout()
        layout.setContentsMargins(*LAYOUT_MARGINS)
        layout.setSpacing(LAYOUT_SPACING)

        self._tabs = QTabWidget()
        self._tabs.setTabPosition(QTabWidget.South)
        uniform_bar = UniformTabBar()
        uniform_bar.setExpanding(False)
        self._tabs.setTabBar(uniform_bar)
        self._tabs.currentChanged.connect(self._on_tab_changed)

        self._text_edit = XmlTextEdit()
        self._text_edit.setReadOnly(False)
        self._text_edit.textChanged.connect(self._on_text_changed)
        self._text_edit.link_marks_stale.connect(self.link_marks_stale)
        self._text_edit.selectionChanged.connect(self.selection_changed)

        self._author_edit = QTextEdit()
        self._author_edit.setReadOnly(True)
        self._author_edit.document().setDefaultStyleSheet(ENTRY_STYLESHEET)
        install_no_blue_focus_style(self._author_edit)

        self._tabs.addTab(self._text_edit, strings.tabs.xml.title)
        self._tabs.addTab(self._author_edit, strings.tabs.ui.title)

        self.checked_toggle = QPushButton(CHECK_BLANK)
        self.checked_toggle.setFixedSize(BUTTON_SIZE)
        self.checked_toggle.setCheckable(True)
        self.checked_toggle.setCursor(Qt.PointingHandCursor)
        self.checked_toggle.setStyleSheet(ENTRY_CHECKED_TOGGLE_STYLE)
        self.checked_toggle.hide()

        self.save_button = QPushButton(FLOPPY_MARKER)
        self.save_button.setFixedSize(BUTTON_SIZE)
        self.save_button.setCursor(Qt.PointingHandCursor)
        self.save_button.setStyleSheet(ENTRY_CHECKED_TOGGLE_STYLE)
        self.save_button.hide()

        self._text_edit.setViewportMargins(0, 0, BUTTON_SIZE.width(), 0)
        self._author_edit.setViewportMargins(0, 0, BUTTON_SIZE.width(), 0)

        overlay = QWidget()
        overlay_layout = QVBoxLayout()
        overlay_layout.setContentsMargins(0, 0, 0, 0)
        overlay_layout.setSpacing(0)
        overlay_layout.addWidget(self.checked_toggle)
        overlay_layout.addWidget(self.save_button)
        overlay.setLayout(overlay_layout)

        entry_wrapper = QWidget()
        wrapper_layout = QGridLayout()
        wrapper_layout.setContentsMargins(0, 0, 0, 0)
        wrapper_layout.setSpacing(0)
        wrapper_layout.addWidget(self._tabs, 0, 0, 1, 2)
        wrapper_layout.setColumnStretch(0, 1)
        wrapper_layout.setColumnStretch(1, 0)
        wrapper_layout.setColumnMinimumWidth(1, 0)
        wrapper_layout.addWidget(
            overlay, 0, 0, alignment=Qt.AlignTop | Qt.AlignRight
        )
        entry_wrapper.setLayout(wrapper_layout)

        layout.addWidget(entry_wrapper)
        self.setLayout(layout)

        self._overlay_layout = wrapper_layout
        self._entry_wrapper = entry_wrapper
        self._text_edit.verticalScrollBar().rangeChanged.connect(self._update_overlay_inset)
        self._author_edit.verticalScrollBar().rangeChanged.connect(self._update_overlay_inset)

    def set_entry(self, xml_text):
        self._is_modified = False
        self._text_edit.blockSignals(True)
        self._text_edit.setCurrentCharFormat(QTextCharFormat())
        self._text_edit.setPlainText(xml_text)
        self._text_edit.blockSignals(False)
        _pin_text_to_icon_strip(self._text_edit)
        self._baseline = self.get_xml()
        self._text_edit.reset_state()
        self._text_edit.setExtraSelections([])
        self._refresh_digraph_spans()
        if self._tabs.currentIndex() == _AUTHOR_TAB_INDEX:
            self._render_author()

    def mark_sub_hw(self, headword, occurrence_index=0, keep_acc=0, separate_occurrences=False):
        if not headword:
            return
        norm = resolve_headword(headword.strip(), keep_acc)
        self._text_edit.mark_sub_hw(norm, occurrence_index, separate_occurrences)

    def mark_main_non_d(self, headword, occurrence_index=0, keep_acc=0, separate_occurrences=False):
        if not headword:
            return
        norm = resolve_headword(headword.strip(), keep_acc)
        self._text_edit.mark_main_non_d(norm, occurrence_index, separate_occurrences)

    def highlight_broken_links(self, spans):
        self._text_edit._broken_link_spans = list(spans)
        self._text_edit._refresh_selections()

    def highlight_grammar_marks(self, g_spans, hw_spans):
        self._text_edit._grammar_g_spans = list(g_spans)
        self._text_edit._grammar_hw_spans = list(hw_spans)
        self._text_edit._refresh_selections()

    def clear_grammar_marks(self):
        if not self._text_edit._grammar_g_spans and not self._text_edit._grammar_hw_spans:
            return
        self._text_edit._grammar_g_spans = []
        self._text_edit._grammar_hw_spans = []
        self._text_edit._refresh_selections()

    def get_xml(self):
        return strip_link_markers(self._text_edit.toPlainText())

    def is_modified(self):
        return self._is_modified

    def selects_whole_entry(self):
        return self._text_edit.selects_whole_entry()

    def is_empty(self):
        return self._text_edit.is_empty()

    def mark_saved(self):
        self._is_modified = False
        self._baseline = self.get_xml()
        self._text_edit.document().clearUndoRedoStacks()
        self._text_edit._pair_delete_snapshot = None
        self._text_edit._last_deleted_open = None
        self._text_edit._last_deleted_close = None
        self._text_edit._last_deleted_forward = None

    def set_link_marks(self, offsets, tooltips=None, highlights=None,
                       reset_undo=False):
        self._text_edit.set_link_marks(offsets, tooltips, highlights, reset_undo)

    def _render_author(self):
        xml = self.get_xml()
        try:
            root = ElementTree.fromstring(xml)
            html = format_entry(xml)
            self._author_edit.blockSignals(True)
            self._author_edit.setHtml(html)
            justify_document(self._author_edit.document())
            _pin_text_to_icon_strip(self._author_edit)
            self._author_edit.blockSignals(False)
        except ElementTree.ParseError:
            self._author_edit.blockSignals(True)
            self._author_edit.setPlainText(xml)
            _pin_text_to_icon_strip(self._author_edit)
            self._author_edit.blockSignals(False)

    def _on_tab_changed(self, index):
        if index == _AUTHOR_TAB_INDEX:
            self._render_author()
        self._update_overlay_inset()

    def _update_overlay_inset(self, *args):
        if self._overlay_layout is None:
            return
        widget = self._tabs.currentWidget()
        inset = 0
        if widget is not None:
            inset = overlay_right_inset(self._entry_wrapper, widget)
        self._overlay_layout.setColumnMinimumWidth(1, inset)

    def _on_text_changed(self):
        xml = self.get_xml()
        self._is_modified = xml != self._baseline
        self._refresh_digraph_spans(xml)
        self.content_changed.emit()

    def _refresh_digraph_spans(self, xml=None):
        spans = find_digraph_spans(self.get_xml() if xml is None else xml)
        if spans == self._text_edit._digraph_spans:
            return
        self._text_edit._digraph_spans = spans
        self._text_edit._refresh_selections()

    def insert_combining_accent(self, accent):
        cursor = self._text_edit.textCursor()
        document = cursor.document()
        scroll = self._text_edit.verticalScrollBar().value()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()

        if start != end:
            selected = cursor.selectedText().rstrip(COMBINING_ACCENTS)
            if len(selected) != 1 or not selected.isalpha():
                return
            base = start
        else:
            base = start - 1
            while base >= 0 and document.characterAt(base) in COMBINING_ACCENTS:
                base -= 1
            if base < 0 or not document.characterAt(base).isalpha():
                return

        mark_end = base + 1
        while (mark_end < document.characterCount()
               and document.characterAt(mark_end) in COMBINING_ACCENTS):
            mark_end += 1

        cursor.beginEditBlock()
        try:
            cursor.setPosition(base + 1)
            cursor.setPosition(mark_end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(accent)
            self._text_edit.setTextCursor(cursor)
        finally:
            cursor.endEditBlock()
            self._text_edit.verticalScrollBar().setValue(scroll)
            self._text_edit.setFocus(Qt.MouseFocusReason)
            self._text_edit.ensureCursorVisible()

    def insert_tag(self, tag_name):
        cursor = self._text_edit.textCursor()
        scroll = self._text_edit.verticalScrollBar().value()
        cursor.beginEditBlock()
        try:
            if tag_name in SELF_CLOSING_TAGS:
                cursor.insertText(f'<{tag_name} />')
                self._text_edit.setTextCursor(cursor)
                return

            if tag_name == 'sense':
                selected = cursor.selectedText()
                if selected:
                    cursor.insertText(f'<sense n="">{selected}</sense>')
                else:
                    cursor.insertText('<sense n=""></sense>')
                    caret = cursor.position() - len('</sense>') - len('">')
                    cursor.setPosition(caret)
                    self._text_edit.setTextCursor(cursor)
                return

            if tag_name == 'lang':
                selected = cursor.selectedText()
                if selected:
                    cursor.insertText(f'<lang code="">{selected}</lang>')
                else:
                    cursor.insertText('<lang code=""></lang>')
                    caret = cursor.position() - len('</lang>') - len('">')
                    cursor.setPosition(caret)
                    self._text_edit.setTextCursor(cursor)
                return

            selected = cursor.selectedText()
            if selected:
                replacement = f'<{tag_name}>{selected}</{tag_name}>'
                cursor.insertText(replacement)
                return

            open_len = len(tag_name) + 2
            start = cursor.position()
            cursor.insertText(f'<{tag_name}></{tag_name}>')
            cursor.setPosition(start + open_len)
            self._text_edit.setTextCursor(cursor)
        finally:
            cursor.endEditBlock()
            self._text_edit.verticalScrollBar().setValue(scroll)
            self._text_edit.setFocus(Qt.MouseFocusReason)
            self._text_edit.ensureCursorVisible()


class MarkupEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout()
        layout.setContentsMargins(*LAYOUT_MARGINS)
        layout.setSpacing(LAYOUT_SPACING)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(*EDITOR_TOOLBAR_MARGINS)
        toolbar.setSpacing(EDITOR_TOOLBAR_SPACING)

        for group_idx, group in enumerate(TAG_BUTTON_GROUPS):
            if group_idx:
                toolbar.addSpacing(EDITOR_TOOLBAR_GAP)
            for tag_name in group:
                btn = TagButton(tag_name, tag_name)
                btn.clicked_with_tag.connect(self._on_tag_clicked)
                toolbar.addWidget(btn)
            if group_idx == 0 and TAG_DROPDOWN_TAGS:
                self._tag_dropdown_button = QPushButton(EXPANDED_TRIANGLE_GLYPH)
                self._tag_dropdown_button.setCursor(Qt.PointingHandCursor)
                self._tag_dropdown_button.setFocusPolicy(Qt.NoFocus)
                self._tag_dropdown_button.setFlat(True)
                self._tag_dropdown_button.setStyleSheet(TAG_BUTTON_STYLE)
                self._tag_dropdown_button.clicked.connect(self._show_tag_dropdown)
                toolbar.addWidget(self._tag_dropdown_button)

        toolbar.addSpacing(EDITOR_TOOLBAR_GAP)
        for accent in COMBINING_ACCENTS:
            btn = TagButton(f'{DOTTED_CIRCLE}{accent}', accent)
            btn.clicked_with_tag.connect(self._on_tag_clicked)
            toolbar.addWidget(btn)

        toolbar.addStretch()

        layout.addLayout(toolbar)
        self.pane = EditorPane()
        self.checked_toggle = self.pane.checked_toggle
        self.save_button = self.pane.save_button

        layout.addWidget(self.pane)

        self.setLayout(layout)

    def _on_tag_clicked(self, tag_name):
        if tag_name in COMBINING_ACCENTS:
            self.pane.insert_combining_accent(tag_name)
        else:
            self.pane.insert_tag(tag_name)

    def _show_tag_dropdown(self):
        menu = QMenu(self)
        for tag_name in TAG_DROPDOWN_TAGS:
            action = menu.addAction(tag_name)
            action.triggered.connect(
                lambda checked=False, name=tag_name: self.pane.insert_tag(name)
            )
        menu.exec(self._tag_dropdown_button.mapToGlobal(
            self._tag_dropdown_button.rect().bottomLeft()
        ))
