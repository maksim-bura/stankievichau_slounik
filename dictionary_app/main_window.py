from urllib.parse import unquote

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QListView, QSplitter, QApplication
)
from PySide6.QtCore import Qt, QTimer
from dictionary_app.format.link_handler import LinkHandler
from dictionary_app.utils.normalize_headword import resolve_headword, result_headword
from dictionary_app.utils.remove_accents import remove_accents
from dictionary_app.utils.sort_keys import entry_id_sort_key, headword_sequence_sort_key
from dictionary_app.utils.compile_search_regex import compile_search_regex
import dictionary_app.format.format_entry as formatter
from dictionary_app.format.highlight_formatter import PARAGRAPH_BREAK_KEY
from dictionary_app.localization import strings
from dictionary_app.widgets import (
    SourcesButton, SettingsButton, SearchBox, InsertLetterGButton,
    INSERT_LETTER_G, OPTION_SEARCH_IN_HEADWORDS, OPTION_SEARCH_IN_TRANSLATIONS,
    OPTION_SEARCH_IN_EXAMPLES,
)
from dictionary_app.utils.install_global_copy import install_global_copy
from dictionary_app.panels import SearchResultsList, EntryViewer, SourcesPanel, SourcesToggle, same_senses
from dictionary_app.theme.layout_constants import (
    RESULTS_MIN_WIDTH, ENTRY_MIN_WIDTH, SOURCES_MIN_WIDTH, WINDOW_DEFAULT_WIDTH,
    WINDOW_DEFAULT_HEIGHT, SPLITTER_ENTRY_INITIAL, SPLITTER_SOURCES_INITIAL, LAYOUT_MARGINS,
    LAYOUT_SPACING, TOP_LAYOUT_SPACING
)
from dictionary_app.theme.styles import GLOBAL_STYLE, RESULTS_LIST_STYLE
from dictionary_app.utils.constants import SCHEME_PREVIEW, SENSE_ANCHOR_PREFIX


_PREVIEW_SENTINEL = '__preview__'


class MainWindow(QMainWindow):
    def __init__(self, search_engine):
        super().__init__()

        self.search_engine = search_engine
        self.current_display_xml = None
        self.current_display_headword = None
        self.current_display_row_id = None
        self.current_display_senses = None
        self.current_display_target = None
        self.sources_panel = SourcesPanel(self)
        self.sources_visible = False
        self.sources_toggle = SourcesToggle(self)

        self.setWindowTitle(strings.window.title)
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)

        self.results_visible = True
        self._search_pattern = None
        self._search_normalize = False
        self._search_in_headwords = False
        self._highlight_entry = False
        self._highlighted_entry_id = None
        self._initial_shown = False
        self._last_preview_html = None

        self.entry_viewer = EntryViewer(self, self.open_entry_by_headword_nav)
        self.entry_scroll_manager = self.entry_viewer.scroll_manager

        self.setup_ui()
        install_global_copy(self)

        self.results_list = SearchResultsList(
            search_engine,
            self.results_view, self.entry_viewer,
            self.entry_viewer.navigation_bar
        )

        self.search_box.navigate_up.connect(
            lambda: self.results_list.navigate(-1))
        self.search_box.navigate_down.connect(
            lambda: self.results_list.navigate(1))
        self.search_box.activate.connect(
            lambda: self._on_keyboard_activate())

        self.entry_viewer.navigation_bar.close_button.clicked.connect(
            self._dismiss_highlight)

        self.load_styles()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_shown:
            self._initial_shown = True
            QTimer.singleShot(0, self._initial_load)

    def _initial_load(self):
        if self.search_box.text():
            return
        self.show_all_entries()

    def open_entry_by_headword_nav(self, headword, sense_parts, entry_row_id=None, target=None):
        self.open_entry_by_headword(headword, sense_parts, from_navigation=True,
                                    entry_row_id=entry_row_id, target_subheadword=target)

    def _find_result_by_headword(self, headword, headword_exact):
        result = self.results_list.find_by_headword(headword)
        if not result:
            result = self.results_list.find_by_identity(
                resolve_headword(headword, 1 if headword_exact else 0))
        if not result:
            entry_data = self.search_engine.get_entry_by_headword(
                headword, exact_headword=headword_exact)
            if entry_data[0]:
                result = entry_data
        return result

    def _clear_current_display(self):
        self.current_display_xml = None
        self.current_display_headword = None
        self.current_display_row_id = None
        self.current_display_senses = None
        self.current_display_target = None

    def open_entry_by_headword(self, headword, sense_parts=None, target_hw=None, from_navigation=False, from_word_link=False, from_attr=False, entry_row_id=None, target_subheadword=None):
        if headword == _PREVIEW_SENTINEL:
            self._restore_preview()
            return

        target_headword = remove_accents(headword)
        headword_exact = from_attr and target_headword != headword
        result_to_display = None
        resolved_id_headword = None
        target_anchor = None
        old_headword = self.current_display_headword
        old_row_id = self.current_display_row_id
        old_senses = self.current_display_senses
        old_target = self.current_display_target

        if entry_row_id is not None:
            entry_data = self.search_engine.get_entry_by_id(entry_row_id)
            if entry_data[0]:
                result_to_display = entry_data

        if target_hw and result_to_display is None:
            entry_data = self.search_engine.get_entry_by_link(headword)
            if entry_data[0]:
                result_to_display = entry_data
            else:
                result_to_display = self._find_result_by_headword(headword, headword_exact)
            if result_to_display:
                scoped_text, scoped_anchor = self.search_engine.get_entry_sub_headword(
                    result_to_display[0], target_hw)
                if scoped_text:
                    resolved_id_headword = scoped_text
                    target_anchor = scoped_anchor
                else:
                    scoped_entry = self.search_engine.materialize_result(result_to_display) or result_to_display
                    main_hw = self.search_engine.get_main_headword(
                        scoped_entry[0], scoped_entry[2])
                    if main_hw and (main_hw == target_hw
                                    or remove_accents(main_hw) == remove_accents(target_hw)):
                        result_to_display = scoped_entry
                        resolved_id_headword = remove_accents(main_hw)
                    else:
                        result_to_display = None
        elif result_to_display is None:
            result_to_display = self._find_result_by_headword(headword, headword_exact)
            if not result_to_display and from_word_link:
                entry_data = self.search_engine.get_entry_by_xml_id(headword)
                if entry_data[0]:
                    result_to_display = entry_data
                    resolved_id_headword = result_headword(entry_data)

        if result_to_display:
            result_to_display = self.search_engine.materialize_result(result_to_display) or result_to_display
            main_headword = remove_accents(self.search_engine.get_main_headword(result_to_display[0], result_to_display[2]))
            main_headword_display = self.search_engine.get_main_headword_display(result_to_display[0], result_to_display[2])
            duplicate_main = self.search_engine.get_duplicate_main_headword(
                result_to_display[0], result_to_display[2])
            headword_display = result_headword(result_to_display)
            compare_to = target_headword
            highlight_word = resolved_id_headword or compare_to

            if from_navigation and target_subheadword is not None:
                formatter.set_target_subheadword(target_subheadword)
                applied_target = target_subheadword
                if target_anchor is None:
                    _, target_anchor = self.search_engine.get_entry_sub_headword(
                        result_to_display[0], target_subheadword)
            elif sense_parts:
                sense_headword = resolved_id_headword or compare_to or headword
                formatter.set_target_senses(sense_parts, sense_headword)
                applied_target = None
            elif not from_navigation and highlight_word and (
                    highlight_word != main_headword
                    or duplicate_main is not None
                    and remove_accents(highlight_word) == remove_accents(duplicate_main)):
                target_word = duplicate_main if (
                    duplicate_main is not None
                    and remove_accents(highlight_word) == remove_accents(duplicate_main)
                ) else highlight_word
                formatter.set_target_subheadword(target_word)
                applied_target = target_word
            else:
                formatter.clear_target()
                applied_target = None

            self.display_entry(result_to_display)
            self.current_display_senses = list(sense_parts) if sense_parts else None
            self.current_display_target = applied_target

            entry_changed = result_to_display[0] != old_row_id \
                or headword_display != old_headword
            target_changed = applied_target != old_target
            senses_changed = not same_senses(sense_parts, old_senses)
            if not from_navigation and (entry_changed or target_changed or senses_changed):
                if old_headword is None and self._last_preview_html:
                    old_headword = _PREVIEW_SENTINEL
                self.entry_viewer.navigation_bar.push(headword_display, sense_parts, old_headword,
                                                      result_to_display[0], old_row_id,
                                                      applied_target, old_target, old_senses)

            if sense_parts:
                anchor_id = f"{SENSE_ANCHOR_PREFIX}{sense_parts[0]}" if sense_parts else None
                if anchor_id:
                    self.entry_scroll_manager.scroll_to_anchor(anchor_id)
            elif target_anchor:
                self.entry_scroll_manager.scroll_to_anchor(target_anchor)
            elif highlight_word == main_headword:
                self.entry_scroll_manager.scroll_to_anchor(main_headword_display)
            else:
                self.entry_scroll_manager.scroll_to_anchor(compare_to)
        else:
            if not from_navigation and (headword != old_headword
                                        or not same_senses(sense_parts, old_senses)):
                if old_headword is None and self._last_preview_html:
                    old_headword = _PREVIEW_SENTINEL
                self.entry_viewer.navigation_bar.push(headword, sense_parts, old_headword,
                                                      None, old_row_id, None, old_target,
                                                      old_senses)
            self._clear_current_display()
            self.entry_viewer.display_html('<body></body>')

    def on_link_clicked(self, url):
        url_string = url.toString()
        preview_prefix = SCHEME_PREVIEW + ':'
        if url_string.startswith(preview_prefix):
            rest = url_string[len(preview_prefix):]
            if '%' in rest:
                rest = unquote(rest)
            parts = rest.split('|', 1)
            anchor = parts[1] if len(parts) > 1 else None
            if parts[0].isdigit():
                entry_id = int(parts[0])
                result = self.results_list.find_by_id(entry_id)
                if not result:
                    result = self.search_engine.get_entry_by_id(entry_id)
                if result:
                    result = self.search_engine.materialize_result(result) or result
                    self._highlight_entry = True
                    self._last_preview_html = self.entry_viewer.stored_html
                    self.entry_viewer.navigation_bar.push(result_headword(result), None, _PREVIEW_SENTINEL, result[0])
                    if anchor:
                        main_headword = self.search_engine.get_main_headword_display(result[0], result[2])
                        duplicate_main = self.search_engine.get_duplicate_main_headword(
                            result[0], result[2])
                        if anchor != main_headword:
                            formatter.set_target_subheadword(anchor)
                        elif duplicate_main is not None and remove_accents(anchor) == remove_accents(duplicate_main):
                            formatter.set_target_subheadword(duplicate_main)
                        else:
                            formatter.clear_target()
                    else:
                        formatter.clear_target()
                    self.display_entry(result)
                    if anchor:
                        self.entry_scroll_manager.scroll_to_anchor(anchor)
            return
        link_type, target, sense_parts, target_hw = LinkHandler.process_url(url_string)

        if link_type == 'word' and target:
            self.open_entry_by_headword(target, sense_parts, target_hw,
                                        from_navigation=False, from_word_link=True)
        elif link_type == 'word-attr' and target:
            self.open_entry_by_headword(target, sense_parts, target_hw,
                                        from_navigation=False, from_word_link=True, from_attr=True)
        elif link_type == 'source' and target:
            self.open_source(target)

    def open_source(self, source_abbreviation):
        formatter.clear_target()
        self.entry_scroll_manager.cache_scroll()
        was_visible = self.sources_visible
        if not was_visible:
            results_width = RESULTS_MIN_WIDTH if self.results_visible else 0
            self.sources_toggle.reveal(
                self.sources_panel, self.sources_button, results_width,
                self.bottom_splitter, ENTRY_MIN_WIDTH, SOURCES_MIN_WIDTH)
            self.sources_visible = True
            self._update_min_width()
        self.sources_panel.scroll_to_source(source_abbreviation, was_visible=was_visible)
        if not was_visible:
            self.entry_viewer.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.sources_panel.handle_resize()
            self.entry_scroll_manager.handle_resize()

    def setup_ui(self):
        central_widget = QWidget()
        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(*LAYOUT_MARGINS)
        main_layout.setSpacing(LAYOUT_SPACING)

        top_layout = QHBoxLayout()
        top_layout.setSpacing(TOP_LAYOUT_SPACING)

        self.sources_button = SourcesButton()
        self.sources_button.clicked.connect(self.toggle_sources)

        self.settings_button = SettingsButton(sources_button=self.sources_button)
        self.settings_button.search_mode_changed.connect(self._on_search_mode_changed)
        self.settings_button.sort_order_changed.connect(self._on_sort_order_changed)

        self.search_box = SearchBox(strings.search_boxes.entries.placeholder)
        self.search_box.textChanged.connect(self.on_search)

        self.insert_letter_g_button = InsertLetterGButton()
        self.insert_letter_g_button.clicked.connect(self._insert_letter_g)

        top_layout.addWidget(self.search_box, 1)
        top_layout.addWidget(self.insert_letter_g_button)
        top_layout.addWidget(self.sources_button)
        top_layout.addWidget(self.settings_button)

        self.results_view = QListView()
        self.results_view.setFocusPolicy(Qt.NoFocus)
        self.results_view.setStyleSheet(RESULTS_LIST_STYLE)
        self.results_view.clicked.connect(self.on_result_clicked)
        self.results_view.setMinimumWidth(RESULTS_MIN_WIDTH)

        self.bottom_splitter = QSplitter(Qt.Horizontal)
        entry_widget = self.entry_viewer.get_widget()
        entry_widget.setMinimumWidth(ENTRY_MIN_WIDTH)
        self.bottom_splitter.addWidget(entry_widget)
        sources_viewer = self.sources_panel.get_widget()
        sources_viewer.setMinimumWidth(SOURCES_MIN_WIDTH)
        self.bottom_splitter.addWidget(sources_viewer)
        self.bottom_splitter.setCollapsible(0, False)
        self.bottom_splitter.setCollapsible(1, False)
        self.bottom_splitter.setSizes([SPLITTER_ENTRY_INITIAL, SPLITTER_SOURCES_INITIAL])

        bottom_layout = QHBoxLayout()
        bottom_layout.setSpacing(LAYOUT_SPACING)
        bottom_layout.setContentsMargins(*LAYOUT_MARGINS)
        bottom_layout.addWidget(self.results_view)
        bottom_layout.addWidget(self.bottom_splitter)
        bottom_layout.setStretch(0, 0)
        bottom_layout.setStretch(1, 1)

        main_layout.addLayout(top_layout)
        main_layout.addLayout(bottom_layout)
        central_widget.setLayout(main_layout)
        self.setCentralWidget(central_widget)

        self._update_min_width()

    def load_styles(self):
        QApplication.instance().setStyleSheet(GLOBAL_STYLE)

    def toggle_sources(self):
        results_width = RESULTS_MIN_WIDTH if self.results_visible else 0
        self.sources_visible = self.sources_toggle.toggle(
            self.sources_visible, self.sources_panel, self.sources_button,
            results_width, self.bottom_splitter,
            ENTRY_MIN_WIDTH, SOURCES_MIN_WIDTH
        )
        self._update_min_width()

    def _set_results_visible(self, visible):
        if visible == self.results_visible:
            return
        self.results_visible = visible
        if visible:
            self.results_view.show()
            needed = RESULTS_MIN_WIDTH + ENTRY_MIN_WIDTH
            if self.sources_visible:
                needed += SOURCES_MIN_WIDTH
            if self.width() < needed:
                self.resize(needed, self.height())
        else:
            self.results_view.hide()
        self._update_min_width()

    def _update_min_width(self):
        min_w = ENTRY_MIN_WIDTH
        if self.results_visible:
            min_w += RESULTS_MIN_WIDTH
        if self.sources_visible:
            min_w += SOURCES_MIN_WIDTH
        self.setMinimumWidth(min_w)

    def show_all_entries(self):
        self._set_results_visible(True)
        options = self.settings_button.get_option_states()
        results = self.search_engine.search(
            "", sort_order=self.settings_button.get_sort_order(), **options)
        self.results_list.display_results(results)

    @staticmethod
    def _is_exclusive(options):
        return (options[OPTION_SEARCH_IN_TRANSLATIONS]
                + options[OPTION_SEARCH_IN_EXAMPLES] == 1
                and not options[OPTION_SEARCH_IN_HEADWORDS])

    @staticmethod
    def _is_combined(options):
        return (options[OPTION_SEARCH_IN_HEADWORDS]
                and options[OPTION_SEARCH_IN_EXAMPLES]
                and not options[OPTION_SEARCH_IN_TRANSLATIONS])

    def on_search(self, text):
        self.entry_viewer.navigation_bar.clear()
        self._highlighted_entry_id = None
        options = self.settings_button.get_option_states()

        if text.strip():
            self._search_pattern = compile_search_regex(text, text.endswith(' '))
            self._search_normalize = (
                options[OPTION_SEARCH_IN_TRANSLATIONS]
                and not options[OPTION_SEARCH_IN_EXAMPLES])
            self._search_in_headwords = options[OPTION_SEARCH_IN_HEADWORDS]
        else:
            self._search_pattern = None

        is_exclusive = self._is_exclusive(options)
        is_combined = self._is_combined(options)
        sort_order = self.settings_button.get_sort_order()

        if is_combined and text.strip():
            self._set_results_visible(True)
            hw_results = self.search_engine.search(
                text, search_in_headwords=True, search_in_translations=False,
                search_in_examples=False, sort_order=sort_order)
            self.results_list.display_results(hw_results)
            ex_results = self.search_engine.search(
                text, search_in_headwords=False, search_in_translations=False,
                search_in_examples=True, sort_order=sort_order)
            self._show_previews(ex_results, translations_mode=False)
        elif is_exclusive and text.strip():
            self._set_results_visible(False)
            results = self.search_engine.search(text, sort_order=sort_order, **options)
            self.results_list.display_results(results)
            self._show_previews(
                results, translations_mode=options[OPTION_SEARCH_IN_TRANSLATIONS])
        else:
            results = self.search_engine.search(text, sort_order=sort_order, **options)
            self.results_list.display_results(results)
            if is_exclusive:
                self._set_results_visible(False)
            else:
                self._set_results_visible(True)
                self._clear_current_display()
                self.entry_viewer.clear()

    def _insert_letter_g(self):
        focus_widget = QApplication.focusWidget()
        if isinstance(focus_widget, SearchBox):
            focus_widget.insert(INSERT_LETTER_G)
            return
        self.search_box.setFocus()
        self.search_box.insert(INSERT_LETTER_G)

    def _on_search_mode_changed(self):
        text = self.search_box.text()
        if text.strip():
            self.on_search(text)
        else:
            options = self.settings_button.get_option_states()
            self._set_results_visible(not self._is_exclusive(options))

    def _on_sort_order_changed(self):
        text = self.search_box.text()
        if text.strip():
            self.on_search(text)
        else:
            self.show_all_entries()

    def _on_keyboard_activate(self):
        index = self.results_list.current_item()
        if index.isValid():
            self.on_result_clicked(index)

    def on_result_clicked(self, index):
        options = self.settings_button.get_option_states()
        is_combined = self._is_combined(options)
        self._highlight_entry = False
        old_target = self.current_display_target
        old_senses = self.current_display_senses
        applied_target = self.results_list.on_clicked(
            index, formatter,
            lambda r: self.display_entry(r),
            self.entry_scroll_manager.scroll_to_anchor
        )
        self.current_display_target = applied_target
        if is_combined and self._last_preview_html:
            if self.current_display_row_id is not None:
                self.entry_viewer.navigation_bar.push(
                    self.current_display_headword, None, _PREVIEW_SENTINEL,
                    self.current_display_row_id, None,
                    applied_target, old_target, old_senses)
        self.current_display_senses = None

    def _show_previews(self, results, translations_mode=False):
        self.current_display_headword = None
        self.current_display_row_id = None
        self.current_display_senses = None
        self.current_display_target = None
        groups = {}
        for result in results:
            if result[5]:
                for p in result[5]:
                    key = (result[0], p['headword'])
                    if key not in groups:
                        groups[key] = {'headword': p['headword'], 'sort_headword': p.get('sort_headword') or p['headword'], 'sort_id': result[3], 'sort_hw_id': p.get('sort_hw_id'), 'htmls': [], 'breaks': []}
                    if p['preview_html'] not in groups[key]['htmls']:
                        groups[key]['htmls'].append(p['preview_html'])
                        groups[key]['breaks'].append(p.get(PARAGRAPH_BREAK_KEY, False))
        if not groups:
            return
        html_parts = ['<body>']
        first_group = True
        sort_order = self.settings_button.get_sort_order()
        for key, g in sorted(groups.items(), key=lambda kv: (headword_sequence_sort_key(kv[1]['sort_headword'], sort_order), entry_id_sort_key(kv[1]['sort_id']) or entry_id_sort_key(kv[1]['sort_hw_id']))):
            if not first_group:
                html_parts.append('<br><br>')
            first_group = False
            headword_display = g["headword"].replace("|", ", ")
            anchor_id = g["headword"].split("|")[0]
            html_parts.append(f'<b><a href="{SCHEME_PREVIEW}:{key[0]}|{anchor_id}">{headword_display}</a></b><br>')
            joined = ''
            for j, h in enumerate(g['htmls']):
                if j > 0:
                    if translations_mode and g['breaks'][j]:
                        joined += '<br>'
                    else:
                        joined += ' '
                joined += h
            html_parts.append(joined)
        html_parts.append('</body>')
        self.entry_viewer.display_html(''.join(html_parts))
        self._last_preview_html = self.entry_viewer.stored_html

    def _dismiss_highlight(self):
        if self.current_display_xml and self._search_pattern:
            html = formatter.format_entry(self.current_display_xml)
            self.entry_viewer.display_html(html)
        self._search_pattern = None
        self._highlighted_entry_id = None

    def display_entry(self, result):
        if result[2] is None:
            result = self.search_engine.materialize_result(result) or result
        self.current_display_xml = result[2]
        self.current_display_headword = result_headword(result)
        self.current_display_row_id = result[0]
        self.entry_viewer.display_entry(result, formatter)
        should_highlight = self._highlight_entry or (self._search_pattern and self._highlighted_entry_id == result[0])
        if should_highlight and self._search_pattern:
            html = self.entry_viewer.stored_html
            if html:
                exclude = {'hw'}
                if self._search_normalize:
                    exclude.add('ex')
                if self._search_in_headwords:
                    exclude.add('t')
                highlighted = self.search_engine.apply_highlight(html, self._search_pattern, normalize=self._search_normalize, exclude_classes=exclude or None)
                self.entry_viewer.display_html(highlighted)
                self._highlighted_entry_id = result[0]
        self._highlight_entry = False

    def _restore_preview(self):
        if self._last_preview_html:
            self._clear_current_display()
            self.entry_viewer.display_html(self._last_preview_html)
            self.entry_viewer.navigation_bar.clear()
