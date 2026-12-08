from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
    QGridLayout
)
from PySide6.QtCore import Qt
from dictionary_app.localization import strings
from dictionary_app.theme.layout_constants import (
    BAR_HEIGHT, NAV_BUTTON_WIDTH, BUTTON_SIZE, BAR_CONTENTS_MARGINS, BAR_SPACING,
    NAV_SPACER_MIN_WIDTH, NAV_SPACER_MAX_WIDTH, NAV_RAIL_WIDTH, ICON_TEXT_MARGIN,
    LAYOUT_MARGINS, LAYOUT_SPACING
)
from dictionary_app.utils.measure_scrollbars import overlay_right_inset
from dictionary_app.utils.scroll_state import ScrollState
from dictionary_app.widgets import IconButton, DictTextBrowser
from dictionary_app.widgets.emoji_label import set_emoji_prefixed_text
from dictionary_app.theme.styles import FLAT_BUTTON_STYLE
from dictionary_app.utils.constants import CROSS_MARKER, BACK_ARROW, FORWARD_ARROW


def same_senses(a, b):
    return list(a or ()) == list(b or ())


def _nav_button(glyph, label):
    button = QPushButton()
    button.setCursor(Qt.PointingHandCursor)
    button.setFlat(True)
    button.setStyleSheet(FLAT_BUTTON_STYLE)
    button.setFixedWidth(NAV_BUTTON_WIDTH)
    text = QLabel()
    set_emoji_prefixed_text(text, glyph, label)
    text.setAlignment(Qt.AlignCenter)
    text.setAttribute(Qt.WA_TransparentForMouseEvents)
    layout = QVBoxLayout(button)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(text)
    return button


class NavigationBar(QWidget):
    def __init__(self, parent, open_callback):
        super().__init__(parent)
        self.open_callback = open_callback
        self.navigation_stack = []
        self.current_index = -1

        self.setVisible(False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(BAR_HEIGHT)

        layout = QHBoxLayout()
        layout.setContentsMargins(*BAR_CONTENTS_MARGINS)
        layout.setSpacing(BAR_SPACING)

        self.back_button = _nav_button(BACK_ARROW, strings.nav.back)
        self.back_button.clicked.connect(self.on_back)

        self.back_spacer = QWidget()
        self.back_spacer.setFixedWidth(NAV_BUTTON_WIDTH)
        self.back_spacer.setVisible(False)

        self.button_spacer = QWidget()
        self.button_spacer.setMinimumWidth(NAV_SPACER_MIN_WIDTH)
        self.button_spacer.setMaximumWidth(NAV_SPACER_MAX_WIDTH)
        self.button_spacer.setSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.Fixed)

        self.forward_button = _nav_button(FORWARD_ARROW, strings.nav.forward)
        self.forward_button.clicked.connect(self.on_forward)

        self.close_button = IconButton(CROSS_MARKER, flat=True)
        self.close_button.setFixedSize(BUTTON_SIZE)
        self.close_button.clicked.connect(self.hide)

        layout.addWidget(self.back_button)
        layout.addWidget(self.back_spacer)
        layout.addWidget(self.button_spacer)
        layout.addWidget(self.forward_button)
        layout.addStretch()
        layout.addWidget(self.close_button)

        self.setLayout(layout)

    def update_buttons(self):
        back_visible = self.current_index > 0
        self.back_button.setVisible(back_visible)
        self.back_spacer.setVisible(not back_visible)
        self.forward_button.setVisible(self.current_index < len(self.navigation_stack) - 1)

    def on_back(self):
        if self.current_index > 0:
            self.current_index -= 1
            entry = self.navigation_stack[self.current_index]
            self.open_callback(entry['headword'], entry['sense_parts'],
                               entry.get('entry_row_id'), entry.get('target'))
            self.update_buttons()

    def on_forward(self):
        if self.current_index < len(self.navigation_stack) - 1:
            self.current_index += 1
            entry = self.navigation_stack[self.current_index]
            self.open_callback(entry['headword'], entry['sense_parts'],
                               entry.get('entry_row_id'), entry.get('target'))
            self.update_buttons()

    def push(self, headword, sense_parts, old_headword, entry_row_id=None, old_row_id=None,
             target=None, old_target=None, old_senses=None):
        if headword == old_headword and entry_row_id == old_row_id \
                and target == old_target and same_senses(sense_parts, old_senses):
            return

        stack = self.navigation_stack[:self.current_index + 1]

        tip = stack[-1] if stack else None
        if tip is None or tip['headword'] != old_headword \
                or tip.get('entry_row_id') != old_row_id \
                or not same_senses(tip.get('sense_parts'), old_senses):
            stack = [] if old_headword is None else stack + [{
                'headword': old_headword, 'sense_parts': old_senses, 'entry_row_id': old_row_id,
                'target': old_target,
            }]

        stack.append({'headword': headword, 'sense_parts': sense_parts,
                      'entry_row_id': entry_row_id, 'target': target})
        self.navigation_stack = stack
        self.current_index = len(stack) - 1
        self.setVisible(len(self.navigation_stack) > 1)
        self.update_buttons()

    def clear(self):
        self.navigation_stack = []
        self.current_index = -1
        self.setVisible(False)
        self.update_buttons()


class EntryViewer:
    def __init__(self, main_window, open_entry_callback):
        self.container = QWidget()
        layout = QGridLayout()
        layout.setContentsMargins(*LAYOUT_MARGINS)
        layout.setSpacing(LAYOUT_SPACING)

        self.navigation_bar = NavigationBar(main_window, open_entry_callback)
        layout.addWidget(self.navigation_bar, 0, 0, 1, 2)

        self.viewer = DictTextBrowser()
        self.viewer.setViewportMargins(0, 0, NAV_RAIL_WIDTH, 0)
        self.viewer.setReadOnly(True)
        self.viewer.setOpenExternalLinks(False)
        self.viewer.setFocusPolicy(Qt.ClickFocus)
        self.viewer.anchorClicked.connect(main_window.on_link_clicked)

        layout.addWidget(self.viewer, 1, 0, 1, 2)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 0)
        layout.setColumnMinimumWidth(1, 0)

        self.rail = QWidget()
        self.rail.setFixedWidth(NAV_RAIL_WIDTH)
        layout.addWidget(self.rail, 1, 0, alignment=Qt.AlignTop | Qt.AlignRight)

        self.container.setLayout(layout)
        self._overlay_layout = layout
        self.viewer.verticalScrollBar().rangeChanged.connect(
            self._update_rail_inset)

        self.scroll_manager = ScrollState(
            self.viewer, right_margin=ICON_TEXT_MARGIN)
        self.stored_html = None
        self._shown_html = None

    def _update_rail_inset(self, *args):
        inset = overlay_right_inset(self.container, self.viewer)
        self._overlay_layout.setColumnMinimumWidth(1, inset)

    def get_widget(self):
        return self.container

    def get_viewer(self):
        return self.viewer

    def display_html(self, html):
        self._show_html(html)

    def display_entry(self, result, formatter):
        self.scroll_manager.cache_scroll()
        self._show_html(formatter.format_entry(result[2]))
        self.scroll_manager.last_anchor = None

    def _show_html(self, html):
        self.stored_html = html
        if html == self._shown_html and not self.viewer.textCursor().hasSelection():
            return
        self._shown_html = html
        self.viewer.setHtml(html, right_margin=ICON_TEXT_MARGIN)

    def refresh(self):
        if self.stored_html:
            self.scroll_manager.restore_content(self.stored_html)
            self._shown_html = self.stored_html

    def clear(self):
        self.viewer.clear()
        self._shown_html = None
        self.scroll_manager.clear_cache()
