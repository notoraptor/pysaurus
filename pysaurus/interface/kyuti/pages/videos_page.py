"""
Videos page for browsing and managing videos.
"""

from html import escape

from PySide6.QtCore import QEvent, QMimeData, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QCursor, QDrag, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from pysaurus.core.classes import Selector
from pysaurus.core.constants import PYTHON_DEFAULT_SOURCES, VIDEO_DEFAULT_SORTING
from pysaurus.core.language import say
from pysaurus.database.database_settings import (
    can_accumulate_titles,
    can_hold_generalized_titles,
)
from pysaurus.dbview.field_stat import FieldStat
from pysaurus.interface.common.common import FIELD_MAP, Uniconst, format_group_value
from pysaurus.interface.kyuti.app_context import AppContext
from pysaurus.interface.kyuti.dialogs.batch_edit_property_dialog import (
    BatchEditPropertyDialog,
)
from pysaurus.interface.kyuti.dialogs.batch_redundant_values_dialog import (
    BatchRedundantValuesDialog,
)
from pysaurus.interface.kyuti.dialogs.goto_duration_dialog import GoToDurationDialog
from pysaurus.interface.kyuti.dialogs.goto_page_dialog import GoToPageDialog
from pysaurus.interface.kyuti.dialogs.grouping_dialog import GroupingDialog
from pysaurus.interface.kyuti.dialogs.redundant_values_dialog import (
    RedundantValuesDialog,
)
from pysaurus.interface.kyuti.dialogs.replace_video_dialog import ReplaceVideoDialog
from pysaurus.interface.kyuti.dialogs.sorting_dialog import SortingDialog
from pysaurus.interface.kyuti.dialogs.sources_dialog import SourcesDialog
from pysaurus.interface.kyuti.dialogs.video_confirm_dialog import VideoConfirmDialog
from pysaurus.interface.kyuti.dialogs.video_properties_dialog import (
    VideoPropertiesDialog,
)
from pysaurus.interface.kyuti.widgets.left_click_menu import LeftClickMenu
from pysaurus.interface.kyuti.widgets.video_list_item import VideoListItem
from pysaurus.properties.properties import PropType
from pysaurus.video.video_constants import SIMILARITY_FIELDS
from pysaurus.video.video_pattern import VideoPattern
from pysaurus.video.video_search_context import VideoSearchContext
from pysaurus.video.video_sorting import VideoSorting


class VideosPage(QWidget):
    """
    Main page for browsing videos.

    Layout:
    - Toolbar at top
    - Splitter with sidebar (filters) and content (video grid/list)
    - Pagination at bottom
    """

    # Signals for long operations that require a ProcessPage
    update_database_requested = Signal()
    find_similar_requested = Signal()
    find_similar_reencoded_requested = Signal()
    move_video_requested = Signal(int, str)  # video_id, directory
    status_message_requested = Signal(str, int)  # message, timeout

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.page_size = 20
        self.page_number = 0
        self._video_list_items: list[VideoListItem] = []
        self._videos: list[VideoPattern] = []  # Current videos for list view
        self._selected_video_id: int | None = None
        self._group_stats: list[FieldStat] = []
        self._current_group_index: int = -1
        self._selected_video_ids: set[int] = set()  # For multiple selection
        self._diff_fields: set[str] = set()  # Fields that differ in similarity group
        self._file_title_diffs: dict[int, list[tuple[int, int]]] = {}  # Character diffs
        self._grouped_by_moves: bool = False  # True when grouped by move_id
        self._grouped_by_similarity: bool = (
            False  # True when grouped by similarity field
        )
        self._similarity_field: str | None = None  # Current similarity field name
        self._total_pages: int = 1  # Total number of pages (for go to page dialog)
        self.confirm_not_found_deletion: bool = (
            True  # Confirm before deleting "not found" entries
        )
        self._classifier_path: list[str] = []  # Current classifier path
        self._is_classifying: bool = (
            False  # True when classifier is active (multiple property)
        )
        self._selector: Selector = Selector(False, set())  # Selection state
        self._known_view_generation: int = 0  # Last ViewContext.generation seen
        self._show_only_selected: bool = (
            False  # Toggle for showing only selected videos
        )
        self._view_count: int = 0  # Total videos in current view (for selector size)
        self._search_mode: str = "and"  # Current search mode
        self._active_search_text: str = ""  # Text of the currently active search
        self._drag_origin = None  # Left-press position, until a drag starts
        self._actions: list[QAction] = []
        self._actions_enabled = True
        self._setup_actions()
        self._setup_ui()

    def _setup_ui(self):
        """Set up the UI components."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Main content with splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        # Sidebar (filters)
        sidebar = self._create_sidebar()
        splitter.addWidget(sidebar)

        # Content area
        content = self._create_content_area()
        splitter.addWidget(content)

        # Set splitter proportions (compact sidebar)
        splitter.setSizes([150, 850])

        # Bottom bar with stats and pagination
        bottom_bar = self._create_bottom_bar()
        layout.addWidget(bottom_bar)

    def _setup_actions(self):
        """One QAction per keyboard shortcut: the key, the menu entry (for the
        main window) and the shortcuts dialog all come from the same object."""
        make = self._make_action
        # Filters
        self.action_sources = make("Ctrl+T", self._on_edit_sources)
        self.action_edit_expression = make("Ctrl+E", self._on_edit_source_expression)
        self.action_reset_sources = make("Ctrl+Shift+T", self._clear_sources)
        self.action_grouping = make("Ctrl+G", self._on_set_grouping)
        self.action_reset_grouping = make("Ctrl+Shift+G", self._clear_grouping)
        self.action_sorting = make("Ctrl+Shift+S", self._on_set_sorting)
        self.action_focus_search = make("Ctrl+F", self._focus_search)
        self.action_reset_search = make("Ctrl+Shift+F", self._clear_search)
        # Navigation
        self.action_first_page = make(Qt.Key.Key_Home, self._go_first)
        self.action_prev_page = make(Qt.Key.Key_Left, self._go_prev)
        self.action_next_page = make(Qt.Key.Key_Right, self._go_next)
        self.action_last_page = make(Qt.Key.Key_End, self._go_last)
        self.action_prev_group = make(Qt.Key.Key_Up, self._go_prev_group)
        self.action_next_group = make(Qt.Key.Key_Down, self._go_next_group)
        self.action_go_to_duration = make("Ctrl+J", self._on_go_to_duration)
        self.action_properties_page = make("Ctrl+P", self._go_to_properties)
        # Selection
        self.action_select_page = make("Ctrl+A", self._select_all)
        self.action_select_view = make("Ctrl+Shift+A", self._select_all_in_view)
        self.action_clear_selection = make(Qt.Key.Key_Escape, self._clear_selection)
        self.action_show_only_selected = make(
            "Ctrl+Shift+D", self._toggle_show_only_selected, checkable=True
        )
        # Videos
        self.action_open_selected = make(Qt.Key.Key_Return, self._open_selected)
        self.action_delete_selected = make(Qt.Key.Key_Delete, self._delete_selected)
        self.action_random_video = make("Ctrl+O", self._on_random_video)
        self.action_playlist = make("Ctrl+L", self._on_playlist)
        self._retranslate_actions()

    def _make_action(self, key, slot, checkable: bool = False) -> QAction:
        action = QAction(self)
        action.setShortcut(QKeySequence(key))
        action.setCheckable(checkable)
        action.triggered.connect(slot)
        self.addAction(action)
        self._actions.append(action)
        return action

    def _retranslate_actions(self):
        self.action_sources.setText(say("Edit &Sources..."))
        self.action_edit_expression.setText(say("Edit Source E&xpression..."))
        self.action_reset_sources.setText(say("Reset Sources"))
        self.action_grouping.setText(say("Set &Grouping..."))
        self.action_reset_grouping.setText(say("Remove Grouping"))
        self.action_sorting.setText(say("Set So&rting..."))
        self.action_focus_search.setText(say("Search"))
        self.action_reset_search.setText(say("Clear Search"))
        self.action_first_page.setText(say("First Page"))
        self.action_prev_page.setText(say("Previous Page"))
        self.action_next_page.setText(say("Next Page"))
        self.action_last_page.setText(say("Last Page"))
        self.action_prev_group.setText(say("Previous Group"))
        self.action_next_group.setText(say("Next Group"))
        self.action_go_to_duration.setText(say("Go to &Duration..."))
        self.action_properties_page.setText(say("Manage &Properties"))
        self.action_select_page.setText(say("Select All on Page"))
        self.action_select_view.setText(say("Select All in View"))
        self.action_clear_selection.setText(say("Clear Selection"))
        self.action_show_only_selected.setText(say("Show Only Selected"))
        self.action_open_selected.setText(say("Open Video"))
        self.action_delete_selected.setText(say("Delete Selected from Database"))
        self.action_random_video.setText(say("&Random Video"))
        self.action_playlist.setText(say("&Generate Playlist"))

    def shortcut_groups(self) -> list[tuple[str, list[QAction]]]:
        """The page's shortcuts in display order, for the shortcuts dialog."""
        return [
            (
                say("Filters"),
                [
                    self.action_sources,
                    self.action_edit_expression,
                    self.action_reset_sources,
                    self.action_grouping,
                    self.action_reset_grouping,
                    self.action_sorting,
                    self.action_focus_search,
                    self.action_reset_search,
                ],
            ),
            (
                say("Navigation"),
                [
                    self.action_first_page,
                    self.action_prev_page,
                    self.action_next_page,
                    self.action_last_page,
                    self.action_prev_group,
                    self.action_next_group,
                    self.action_go_to_duration,
                    self.action_properties_page,
                ],
            ),
            (
                say("Selection"),
                [
                    self.action_select_page,
                    self.action_select_view,
                    self.action_clear_selection,
                    self.action_show_only_selected,
                ],
            ),
            (
                say("Videos"),
                [
                    self.action_open_selected,
                    self.action_delete_selected,
                    self.action_random_video,
                    self.action_playlist,
                ],
            ),
        ]

    def set_actions_enabled(self, enabled: bool) -> None:
        """Gate every action, menu entries and keys alike. An action placed in
        a menu-bar menu answers its key whatever page is shown, so the page
        cannot rely on being hidden."""
        self._actions_enabled = enabled
        for action in self._actions:
            action.setEnabled(enabled)
        self._sync_show_only_selected_action()

    def _sync_show_only_selected_action(self) -> None:
        """Checked while active; usable only with a selection to show."""
        has_selection = self._selector.size_from(self._view_count) > 0
        action = self.action_show_only_selected
        action.setEnabled(
            self._actions_enabled and (has_selection or self._show_only_selected)
        )
        action.setChecked(self._show_only_selected)

    @staticmethod
    def _with_shortcut(text: str, action: QAction) -> str:
        """A tooltip that names the key of the action it duplicates."""
        key = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        return f"{text} ({key})"

    def _focus_search(self):
        """Focus the search input."""
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _select_all(self):
        """Select all videos on the current page."""
        for v in self._videos:
            self._selector.include(v.video_id)
        self._selected_video_ids = {v.video_id for v in self._videos}
        self._update_selection_display()

    def _select_all_in_view(self):
        """Select all videos in the current filtered view (not just current page)."""
        self._selector.select_all()
        # Update local set for current page display
        self._selected_video_ids = {v.video_id for v in self._videos}
        self._update_selection_display()

    def _toggle_show_only_selected(self, checked: bool | None = None):
        """Toggle between showing all videos and showing only selected."""
        if checked is None:
            checked = not self._show_only_selected
        self._show_only_selected = checked
        self.page_number = 0
        self.refresh()

    def _on_selection_menu(self):
        """Show context menu with selection actions."""
        count = self._selector.size_from(self._view_count)
        has_selection = count > 0

        menu = LeftClickMenu(self)
        menu.addAction(self.action_show_only_selected)
        menu.addSeparator()
        watched_submenu = menu.addMenu(say("Set Watched"))
        watched_submenu.setEnabled(has_selection)
        watched_submenu.addAction(say("Toggle"), self._on_toggle_watched_selection)
        watched_submenu.addAction(
            say("Mark as Watched"), lambda: self._set_watched_selection(True)
        )
        watched_submenu.addAction(
            say("Mark as Unwatched"), lambda: self._set_watched_selection(False)
        )

        # Edit Properties as a submenu listing each property
        edit_submenu = menu.addMenu(say("Edit Properties"))
        edit_submenu.setEnabled(has_selection)
        if has_selection and self.ctx.has_database():
            prop_types = self.ctx.get_prop_types()
            if prop_types:
                for prop_type in prop_types:
                    action = edit_submenu.addAction(prop_type.name)
                    action.setData(prop_type)
                edit_submenu.triggered.connect(
                    lambda a: self._edit_property_for_selection(a.data())
                )
            else:
                no_props = edit_submenu.addAction(say("(no properties defined)"))
                no_props.setEnabled(False)

        action_clean = menu.addAction(say("Remove redundant values..."))
        action_clean.setEnabled(has_selection)
        action_clean.triggered.connect(self._remove_redundant_values_from_selection)

        menu.exec(
            self.btn_selection_settings.mapToGlobal(
                self.btn_selection_settings.rect().bottomLeft()
            )
        )

    def _clear_selection(self):
        """Clear video selection."""
        self._selector.deselect_all()
        self._selected_video_ids.clear()
        self._selected_video_id = None
        # Reset show only selected if active
        if self._show_only_selected:
            self._show_only_selected = False
        self._update_selection_display()

    def _purge_video_from_selection(self, video_id: int):
        """Drop a deleted video's ID from the selector (avoids a stale ghost entry)."""
        self._selector.exclude(video_id)
        self._update_selection_display()

    def _update_selection_display(self):
        """Update the visual display of selected videos."""
        # Update selection from selector for current page
        self._selected_video_ids = {
            v.video_id for v in self._videos if self._selector.contains(v.video_id)
        }

        for item in self._video_list_items:
            item.selected = self._selector.contains(item.video.video_id)

        # Update selection indicator and batch action buttons
        # Use selector size for total selection count
        count = self._selector.size_from(self._view_count)
        has_selection = count > 0
        if has_selection:
            self.selection_label.setText(say("{count} selected", count=count))
            self.selection_label.setStyleSheet(
                "color: #0078d4; font-weight: bold; background: transparent;"
            )
        else:
            self.selection_label.setText(say("no selection"))
            self.selection_label.setStyleSheet(
                "color: #0078d4; font-style: italic; background: transparent;"
            )
        self.btn_selection_clear.setEnabled(has_selection)
        self.drag_hint_label.setVisible(has_selection)
        self._sync_show_only_selected_action()

    def _open_selected(self):
        """Open the selected video(s)."""
        # Don't open video if focus is on search input (let Enter trigger search instead)
        if self.search_input.hasFocus():
            self._on_search()
            return
        video_id = self._selected_video_id
        if not video_id and self._selected_video_ids:
            video_id = next(iter(self._selected_video_ids))
        if video_id and self.ctx.has_database():
            self._open_video(video_id)

    def _delete_selected(self):
        """Delete every selected video (all pages) from the database.

        Only checked videos count: a merely clicked one is not a selection.
        """
        count = self._selector.size_from(self._view_count)
        if not count or not self.ctx.has_database():
            return

        reply = QMessageBox.question(
            self,
            say("Delete Videos"),
            say(
                "Delete {count} video(s) from the database?\n\n"
                "(Files will NOT be deleted from disk)",
                count=count,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        video_ids = [
            video_id
            for video_id in self.ctx.get_all_view_ids()
            if self._selector.contains(video_id)
        ]
        self.ctx.delete_video_entries(video_ids)
        self.status_message_requested.emit(
            say("{count} video(s) removed from database", count=len(video_ids)), 5000
        )
        self._clear_selection()

    def _on_playlist(self):
        """Generate and open a playlist of the current view."""
        if not self.ctx.has_database():
            return

        try:
            # Call the playlist method from the API
            filename = self.ctx.playlist()

            # Emit signal for status message
            self.status_message_requested.emit(
                say("Playlist opened: {filename}", filename=filename), 5000
            )

        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(
                self,
                say("Error Creating Playlist"),
                say("Failed to create playlist: {error}", error=e),
            )

    def _create_filter_section(self, color: str) -> QFrame:
        """Create a filter section frame with alternating background color."""
        section = QFrame()
        section.setStyleSheet(
            f"QFrame {{ background-color: {color}; border-radius: 3px; }}"
        )
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(4, 4, 4, 8)  # Extra padding at bottom
        section_layout.setSpacing(2)
        return section, section_layout

    def _create_sidebar(self) -> QWidget:
        """Create the sidebar with filters."""
        # Alternating colors for sections
        color_light = "#f0f0f0"
        color_lighter = "#ffffff"

        sidebar = QFrame()
        sidebar.setFrameStyle(QFrame.Shape.StyledPanel)
        sidebar.setMaximumWidth(200)
        # Compact button style for sidebar (font size set via QFont below)
        sidebar.setStyleSheet("""
            QPushButton {
                padding: 2px 6px;
            }
            QPushButton#selectBtn {
                background-color: #4fc3f7;
                color: #0a1929;
                font-weight: bold;
                padding: 2px 4px;
            }
            QPushButton#selectBtn:hover {
                background-color: #81d4fa;
            }
            QPushButton#clearBtn {
                background-color: #cc3333;
                color: white;
                font-weight: bold;
                padding: 2px 4px;
            }
            QPushButton#clearBtn:hover {
                background-color: #dd4444;
            }
            QPushButton#clearBtn:disabled {
                background-color: #cccccc;
                color: #888888;
            }
            QPushButton#settingsBtn {
                background-color: #1976d2;
                color: white;
                font-weight: bold;
                padding: 2px 4px;
            }
            QPushButton#settingsBtn:hover {
                background-color: #1565c0;
            }
            QPushButton#classifierBtn {
                background-color: #4CAF50;
                color: white;
                font-weight: bold;
                padding: 2px 4px;
            }
            QPushButton#classifierBtn:hover {
                background-color: #45a049;
            }
        """)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)

        # Sources section
        sources_section, sources_layout = self._create_filter_section(color_light)
        sources_header = QHBoxLayout()
        sources_header.setSpacing(2)
        self._sources_label = QLabel(say("Sources"))
        self._sources_label.setStyleSheet("font-weight: bold; background: transparent;")
        sources_header.addWidget(self._sources_label)
        sources_header.addStretch()
        self.btn_sources = QPushButton("⚙")
        self.btn_sources.setObjectName("settingsBtn")
        self.btn_sources.setToolTip(
            self._with_shortcut(say("Edit video sources"), self.action_sources)
        )
        self.btn_sources.setFixedWidth(28)
        self.btn_sources.clicked.connect(self._on_edit_sources)
        sources_header.addWidget(self.btn_sources)
        self.btn_sources_clear = QPushButton("✕")
        self.btn_sources_clear.setObjectName("clearBtn")
        self.btn_sources_clear.setToolTip(
            self._with_shortcut(
                say("Reset to default sources"), self.action_reset_sources
            )
        )
        self.btn_sources_clear.setFixedWidth(28)
        self.btn_sources_clear.clicked.connect(self._clear_sources)
        sources_header.addWidget(self.btn_sources_clear)
        sources_layout.addLayout(sources_header)

        self.sources_info = QLabel(say("All readable"))
        self.sources_info.setObjectName("sources_info")
        # Scoped by id: a bare rule would also style the tooltip.
        self.sources_info.setStyleSheet(
            "#sources_info { color: #555; background: transparent; }"
        )
        self.sources_info.setWordWrap(True)
        self.sources_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sources_layout.addWidget(self.sources_info)
        layout.addWidget(sources_section)

        # Grouping section
        grouping_section, grouping_layout = self._create_filter_section(color_lighter)
        grouping_header = QHBoxLayout()
        grouping_header.setSpacing(2)
        self._grouping_label = QLabel(say("Grouping"))
        self._grouping_label.setStyleSheet(
            "font-weight: bold; background: transparent;"
        )
        grouping_header.addWidget(self._grouping_label)
        grouping_header.addStretch()
        self.btn_grouping = QPushButton("⚙")
        self.btn_grouping.setObjectName("settingsBtn")
        self.btn_grouping.setToolTip(
            self._with_shortcut(say("Configure video grouping"), self.action_grouping)
        )
        self.btn_grouping.setFixedWidth(28)
        self.btn_grouping.clicked.connect(self._on_set_grouping)
        grouping_header.addWidget(self.btn_grouping)
        self.btn_grouping_clear = QPushButton("✕")
        self.btn_grouping_clear.setObjectName("clearBtn")
        self.btn_grouping_clear.setToolTip(
            self._with_shortcut(say("Remove grouping"), self.action_reset_grouping)
        )
        self.btn_grouping_clear.setFixedWidth(28)
        self.btn_grouping_clear.clicked.connect(self._clear_grouping)
        grouping_header.addWidget(self.btn_grouping_clear)
        grouping_layout.addLayout(grouping_header)

        self.grouping_info = QLabel(say("No grouping"))
        self.grouping_info.setStyleSheet("color: #555; background: transparent;")
        self.grouping_info.setWordWrap(True)
        self.grouping_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grouping_layout.addWidget(self.grouping_info)

        # Button for confirming all unique moves (only visible when grouped by move_id)
        self.btn_confirm_unique_moves = QPushButton(say("Confirm all unique moves"))
        self.btn_confirm_unique_moves.setToolTip(
            say("Automatically confirm all moves with a single destination")
        )
        self.btn_confirm_unique_moves.setStyleSheet(
            "QPushButton { background-color: #4CAF50; color: white; font-weight: bold; }"
            "QPushButton:hover { background-color: #45a049; }"
        )
        self.btn_confirm_unique_moves.clicked.connect(self._on_confirm_unique_moves)
        self.btn_confirm_unique_moves.setVisible(False)
        grouping_layout.addWidget(self.btn_confirm_unique_moves)

        layout.addWidget(grouping_section)

        # Classifier Path section (hidden by default, shown when path is active)
        self.classifier_section, classifier_layout = self._create_filter_section(
            color_light
        )
        self._classifier_label = QLabel(say("Classifier Path"))
        self._classifier_label.setStyleSheet(
            "font-weight: bold; background: transparent;"
        )
        self._classifier_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        classifier_layout.addWidget(self._classifier_label)

        # Path display area (vertical list of path values)
        self.classifier_path_widget = QWidget()
        self.classifier_path_widget.setStyleSheet("background: transparent;")
        self.classifier_path_layout = QVBoxLayout(self.classifier_path_widget)
        self.classifier_path_layout.setContentsMargins(0, 0, 0, 0)
        self.classifier_path_layout.setSpacing(2)
        classifier_layout.addWidget(self.classifier_path_widget)

        # Classifier action buttons
        classifier_btn_layout = QHBoxLayout()
        classifier_btn_layout.setSpacing(2)

        self.btn_classifier_reverse = QPushButton(say("Reverse"))
        self.btn_classifier_reverse.setToolTip(say("Reverse the order of path values"))
        self.btn_classifier_reverse.clicked.connect(self._on_classifier_reverse)
        classifier_btn_layout.addWidget(self.btn_classifier_reverse)

        self.btn_classifier_concat = QPushButton(say("Concat..."))
        self.btn_classifier_concat.setToolTip(
            say("Concatenate path values into a string property")
        )
        self.btn_classifier_concat.clicked.connect(self._on_classifier_concatenate)
        classifier_btn_layout.addWidget(self.btn_classifier_concat)

        classifier_layout.addLayout(classifier_btn_layout)

        self.classifier_section.setVisible(False)
        layout.addWidget(self.classifier_section)

        # Search section
        search_section, search_layout = self._create_filter_section(color_light)
        search_header = QHBoxLayout()
        search_header.setSpacing(2)
        self._search_label = QLabel(say("Search"))
        self._search_label.setStyleSheet("font-weight: bold; background: transparent;")
        search_header.addWidget(self._search_label)
        search_header.addStretch()
        self.btn_search_clear = QPushButton("✕")
        self.btn_search_clear.setObjectName("clearBtn")
        self.btn_search_clear.setToolTip(
            self._with_shortcut(say("Clear search"), self.action_reset_search)
        )
        self.btn_search_clear.setFixedWidth(28)
        self.btn_search_clear.clicked.connect(self._clear_search)
        search_header.addWidget(self.btn_search_clear)
        search_layout.addLayout(search_header)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            self._with_shortcut(say("Search..."), self.action_focus_search)
        )
        self.search_input.setToolTip(
            self._with_shortcut(say("Search videos"), self.action_focus_search)
        )
        self.search_input.returnPressed.connect(self._on_search)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        search_layout.addWidget(self.search_input)

        # First row: AND, OR buttons
        search_btn_layout1 = QHBoxLayout()
        search_btn_layout1.setSpacing(2)
        self.btn_search_and = QPushButton(say("AND"))
        self.btn_search_and.setToolTip(say("Search for all terms"))
        self.btn_search_and.clicked.connect(self._on_search_and)
        search_btn_layout1.addWidget(self.btn_search_and)

        self.btn_search_or = QPushButton(say("OR"))
        self.btn_search_or.setToolTip(say("Search for any term"))
        self.btn_search_or.clicked.connect(self._on_search_or)
        search_btn_layout1.addWidget(self.btn_search_or)
        search_layout.addLayout(search_btn_layout1)

        # Second row: Exact, ID, Clear buttons
        search_btn_layout2 = QHBoxLayout()
        search_btn_layout2.setSpacing(2)
        self.btn_search_exact = QPushButton(say("Exact"))
        self.btn_search_exact.setToolTip(say("Search for exact sentence"))
        self.btn_search_exact.clicked.connect(self._on_search_exact)
        search_btn_layout2.addWidget(self.btn_search_exact)

        self.btn_search_id = QPushButton(say("ID"))
        self.btn_search_id.setToolTip(say("Search by video ID"))
        self.btn_search_id.clicked.connect(self._on_search_id)
        search_btn_layout2.addWidget(self.btn_search_id)
        search_layout.addLayout(search_btn_layout2)
        layout.addWidget(search_section)

        # Sorting section
        sorting_section, sorting_layout = self._create_filter_section(color_lighter)
        sorting_header = QHBoxLayout()
        sorting_header.setSpacing(2)
        self._sorting_label = QLabel(say("Sorting"))
        self._sorting_label.setStyleSheet("font-weight: bold; background: transparent;")
        sorting_header.addWidget(self._sorting_label)
        sorting_header.addStretch()
        self.btn_sorting = QPushButton("⚙")
        self.btn_sorting.setObjectName("settingsBtn")
        self.btn_sorting.setToolTip(
            self._with_shortcut(say("Configure video sorting"), self.action_sorting)
        )
        self.btn_sorting.setFixedWidth(28)
        self.btn_sorting.clicked.connect(self._on_set_sorting)
        sorting_header.addWidget(self.btn_sorting)
        self.btn_sorting_clear = QPushButton("✕")
        self.btn_sorting_clear.setObjectName("clearBtn")
        self.btn_sorting_clear.setToolTip(say("Reset to default sorting"))
        self.btn_sorting_clear.setFixedWidth(28)
        self.btn_sorting_clear.clicked.connect(self._clear_sorting)
        sorting_header.addWidget(self.btn_sorting_clear)
        sorting_layout.addLayout(sorting_header)

        self.sorting_info = QLabel(say("Date") + " ▼")
        self.sorting_info.setStyleSheet("color: #555; background: transparent;")
        self.sorting_info.setWordWrap(True)
        self.sorting_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sorting_layout.addWidget(self.sorting_info)
        layout.addWidget(sorting_section)

        # Selection section
        selection_section, selection_layout = self._create_filter_section(color_light)
        selection_header = QHBoxLayout()
        selection_header.setSpacing(2)
        self._selection_header_label = QLabel(say("Selection"))
        self._selection_header_label.setStyleSheet(
            "font-weight: bold; background: transparent;"
        )
        selection_header.addWidget(self._selection_header_label)
        selection_header.addStretch()
        # Select-page / select-all live here in the header, before the settings gear.
        self.btn_select_page = QPushButton("𝄛")
        self.btn_select_page.setObjectName("selectBtn")
        self.btn_select_page.setToolTip(
            self._with_shortcut(
                say("Select all videos on current page"), self.action_select_page
            )
        )
        self.btn_select_page.clicked.connect(self._select_all)
        selection_header.addWidget(self.btn_select_page)
        self.btn_select_all = QPushButton("∀")
        self.btn_select_all.setObjectName("selectBtn")
        self.btn_select_all.setToolTip(
            self._with_shortcut(
                say("Select all videos in current view"), self.action_select_view
            )
        )
        self.btn_select_all.clicked.connect(self._select_all_in_view)
        selection_header.addWidget(self.btn_select_all)
        self.btn_selection_settings = QPushButton("⚙")
        self.btn_selection_settings.setObjectName("settingsBtn")
        self.btn_selection_settings.setToolTip(say("Selection actions"))
        self.btn_selection_settings.setFixedWidth(28)
        self.btn_selection_settings.clicked.connect(self._on_selection_menu)
        selection_header.addWidget(self.btn_selection_settings)
        self.btn_selection_clear = QPushButton("✕")
        self.btn_selection_clear.setObjectName("clearBtn")
        self.btn_selection_clear.setToolTip(
            self._with_shortcut(say("Clear selection"), self.action_clear_selection)
        )
        self.btn_selection_clear.setFixedWidth(28)
        self.btn_selection_clear.setEnabled(False)
        self.btn_selection_clear.clicked.connect(self._clear_selection)
        selection_header.addWidget(self.btn_selection_clear)
        selection_layout.addLayout(selection_header)

        # Selection info label (its own line, under the header buttons).
        selection_row = QHBoxLayout()
        selection_row.setSpacing(2)
        self.selection_label = QLabel(say("no selection"))
        self.selection_label.setStyleSheet(
            "color: #0078d4; font-style: italic; background: transparent;"
        )
        selection_row.addWidget(self.selection_label, 1)
        selection_layout.addLayout(selection_row)

        # The drag gesture has no affordance of its own: this hint is the only
        # thing telling the user a selection can leave the app. Shown only
        # while a selection is active, the moment the batch use case applies.
        self.drag_hint_label = QLabel(say("Drag it into another program"))
        self.drag_hint_label.setWordWrap(True)
        self.drag_hint_label.setStyleSheet(
            "color: #555; font-style: italic; font-size: 11px; background: transparent;"
        )
        self.drag_hint_label.hide()
        selection_layout.addWidget(self.drag_hint_label)
        layout.addWidget(selection_section)

        # Groups panel (visible only when grouping is active)
        self.groups_panel = QWidget()
        groups_panel_layout = QVBoxLayout(self.groups_panel)
        groups_panel_layout.setContentsMargins(4, 4, 4, 0)
        groups_panel_layout.setSpacing(2)

        # Title with classifier button
        groups_header = QHBoxLayout()
        groups_header.setSpacing(2)
        self._groups_title = QLabel(say("Groups"))
        self._groups_title.setStyleSheet("font-weight: bold; background: transparent;")
        groups_header.addWidget(self._groups_title)
        groups_header.addStretch()

        self.btn_add_to_classifier = QPushButton("✙")
        self.btn_add_to_classifier.setObjectName("classifierBtn")
        self.btn_add_to_classifier.setFixedWidth(28)
        self.btn_add_to_classifier.setToolTip(
            say("Add current group to classifier path")
        )
        self.btn_add_to_classifier.clicked.connect(self._on_classifier_add_group)
        self.btn_add_to_classifier.setVisible(False)
        groups_header.addWidget(self.btn_add_to_classifier)

        groups_panel_layout.addLayout(groups_header)

        # Navigation: << < X/Y > >>
        nav_btn_style = (
            "QPushButton { font-weight: bold; }"
            "QPushButton:hover { background-color: #1976d2; color: white; }"
        )
        groups_nav = QHBoxLayout()
        groups_nav.setContentsMargins(0, 0, 0, 0)
        groups_nav.setSpacing(2)

        self.btn_first_group = QPushButton("<<")
        self.btn_first_group.setFixedWidth(28)
        self.btn_first_group.setToolTip(say("First group"))
        self.btn_first_group.setStyleSheet(nav_btn_style)
        self.btn_first_group.clicked.connect(self._go_first_group)
        groups_nav.addWidget(self.btn_first_group)

        self.btn_prev_group = QPushButton("<")
        self.btn_prev_group.setFixedWidth(28)
        self.btn_prev_group.setToolTip(
            self._with_shortcut(say("Previous group"), self.action_prev_group)
        )
        self.btn_prev_group.setStyleSheet(nav_btn_style)
        self.btn_prev_group.clicked.connect(self._go_prev_group)
        groups_nav.addWidget(self.btn_prev_group)

        self.group_count_label = QLabel("0/0")
        self.group_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        groups_nav.addWidget(self.group_count_label, 1)

        self.btn_next_group = QPushButton(">")
        self.btn_next_group.setFixedWidth(28)
        self.btn_next_group.setToolTip(
            self._with_shortcut(say("Next group"), self.action_next_group)
        )
        self.btn_next_group.setStyleSheet(nav_btn_style)
        self.btn_next_group.clicked.connect(self._go_next_group)
        groups_nav.addWidget(self.btn_next_group)

        self.btn_last_group = QPushButton(">>")
        self.btn_last_group.setFixedWidth(28)
        self.btn_last_group.setToolTip(say("Last group"))
        self.btn_last_group.setStyleSheet(nav_btn_style)
        self.btn_last_group.clicked.connect(self._go_last_group)
        groups_nav.addWidget(self.btn_last_group)

        groups_panel_layout.addLayout(groups_nav)

        self.groups_list = QListWidget()
        self.groups_list.setAlternatingRowColors(True)
        self.groups_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.groups_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.groups_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.groups_list.setStyleSheet("QListWidget::item:selected { color: white; }")
        self.groups_list.currentRowChanged.connect(self._on_group_list_selected)
        groups_panel_layout.addWidget(self.groups_list)

        self.groups_panel.setVisible(False)
        layout.addWidget(self.groups_panel, 1)

        self._sidebar_stretch = layout.addStretch()
        self._sidebar_layout = layout

        # Apply reduced font size to all buttons in sidebar
        for btn in sidebar.findChildren(QPushButton):
            font = btn.font()
            font.setPointSizeF(font.pointSizeF() * 0.8)
            btn.setFont(font)

        # Let a click anywhere in the sidebar - including labels and section
        # backgrounds, which don't accept focus by default - take focus away
        # from whatever currently has it (e.g. search_input), instead of
        # being a no-op because the clicked widget never takes focus itself.
        # Buttons/list widgets already have their own (non-NoFocus) policy
        # and are left untouched.
        sidebar.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        for widget in sidebar.findChildren(QWidget):
            if widget.focusPolicy() == Qt.FocusPolicy.NoFocus:
                widget.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        return sidebar

    def _create_content_area(self) -> QWidget:
        """Create the main content area for videos."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # QListWidget hosts VideoListItem widgets via setItemWidget(). It
        # manages its own scroll natively; mutations via setItemWidget /
        # takeItem preserve the scroll position (no clear+rebuild during
        # state_changed).
        self.list_widget = QListWidget()
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_widget.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Don't auto-scroll to make the clicked/current item fully visible —
        # that's jarring when right-clicking a partially-visible item.
        self.list_widget.setAutoScroll(False)
        self.list_widget.setSpacing(2)
        self.list_widget.setContentsMargins(3, 0, 3, 3)
        # Transparent stylesheet so VideoListItem widgets paint their own background
        self.list_widget.setStyleSheet(
            "QListWidget { background: transparent; border: none; }"
            "QListWidget::item { background: transparent; }"
        )
        # Without this, Qt sets singleStep based on item height, so the wheel
        # jumps a full item per notch (one viewport-worth for tall items).
        self.list_widget.verticalScrollBar().setSingleStep(20)
        # VideoListItem widgets ignore mouse presses, so they reach the
        # viewport: that is where the file drag is detected (see eventFilter).
        self.list_widget.viewport().installEventFilter(self)
        layout.addWidget(self.list_widget)

        # Stats bar (at bottom)
        self.stats_label = QLabel(
            say(
                "{count} videos | {size} | {duration}",
                count=0,
                size="0 B",
                duration="0:00:00",
            )
        )
        self.stats_label.setStyleSheet("font-size: 12px; padding: 5px;")
        layout.addWidget(self.stats_label)

        return content

    def _create_bottom_bar(self) -> QWidget:
        """Create the bottom bar with pagination."""
        bar = QFrame()
        bar.setFrameStyle(QFrame.Shape.StyledPanel)
        bar.setMaximumHeight(36)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(5, 2, 5, 2)
        layout.setSpacing(5)

        layout.addStretch()

        # Pagination controls
        self.btn_first = QPushButton("<<")
        self.btn_first.setFixedSize(32, 24)
        self.btn_first.setToolTip(
            self._with_shortcut(say("First page"), self.action_first_page)
        )
        self.btn_first.clicked.connect(self._go_first)
        layout.addWidget(self.btn_first)

        self.btn_prev = QPushButton("<")
        self.btn_prev.setFixedSize(32, 24)
        self.btn_prev.setToolTip(
            self._with_shortcut(say("Previous page"), self.action_prev_page)
        )
        self.btn_prev.clicked.connect(self._go_prev)
        layout.addWidget(self.btn_prev)

        # Page indicator button (clickable to go to a specific page)
        self.page_button = QPushButton(
            say("Page {current}/{total}", current=1, total=1)
        )
        self.page_button.setMinimumWidth(80)
        self.page_button.setToolTip(say("Click to go to a specific page"))
        self.page_button.setFlat(True)
        self.page_button.setStyleSheet(
            "QPushButton { text-decoration: underline; color: #0078d4; }"
            "QPushButton:hover { color: #005a9e; }"
        )
        self.page_button.clicked.connect(self._on_go_to_page)
        layout.addWidget(self.page_button)

        self.btn_next = QPushButton(">")
        self.btn_next.setFixedSize(32, 24)
        self.btn_next.setToolTip(
            self._with_shortcut(say("Next page"), self.action_next_page)
        )
        self.btn_next.clicked.connect(self._go_next)
        layout.addWidget(self.btn_next)

        self.btn_last = QPushButton(">>")
        self.btn_last.setFixedSize(32, 24)
        self.btn_last.setToolTip(
            self._with_shortcut(say("Last page"), self.action_last_page)
        )
        self.btn_last.clicked.connect(self._go_last)
        layout.addWidget(self.btn_last)

        layout.addStretch()
        return bar

    def retranslateUi(self):
        """Re-apply the text of every *static* piece of chrome in the current
        language. Triggered by QEvent.LanguageChange (see changeEvent).

        The construction keeps its say() calls (the text stays readable at the
        call site), so this only *repeats* them for the persistent sidebar
        section headers, the fixed filter/pagination buttons and their
        tooltips; it is deliberately NOT called at startup. Dynamic content
        (video list, selection count, sources/grouping/sorting info, page
        indicator, stats, groups list) is retranslated on its own by refresh()
        via the state_changed signal.
        """
        self._retranslate_actions()
        # Sources section
        self._sources_label.setText(say("Sources"))
        self.btn_sources.setToolTip(
            self._with_shortcut(say("Edit video sources"), self.action_sources)
        )
        self.btn_sources_clear.setToolTip(
            self._with_shortcut(
                say("Reset to default sources"), self.action_reset_sources
            )
        )
        # Grouping section
        self._grouping_label.setText(say("Grouping"))
        self.btn_grouping.setToolTip(
            self._with_shortcut(say("Configure video grouping"), self.action_grouping)
        )
        self.btn_grouping_clear.setToolTip(
            self._with_shortcut(say("Remove grouping"), self.action_reset_grouping)
        )
        self.btn_confirm_unique_moves.setText(say("Confirm all unique moves"))
        self.btn_confirm_unique_moves.setToolTip(
            say("Automatically confirm all moves with a single destination")
        )
        # Classifier Path section
        self._classifier_label.setText(say("Classifier Path"))
        self.btn_classifier_reverse.setText(say("Reverse"))
        self.btn_classifier_reverse.setToolTip(say("Reverse the order of path values"))
        self.btn_classifier_concat.setText(say("Concat..."))
        self.btn_classifier_concat.setToolTip(
            say("Concatenate path values into a string property")
        )
        # Search section
        self._search_label.setText(say("Search"))
        self.btn_search_clear.setToolTip(
            self._with_shortcut(say("Clear search"), self.action_reset_search)
        )
        self.search_input.setPlaceholderText(
            self._with_shortcut(say("Search..."), self.action_focus_search)
        )
        self.search_input.setToolTip(
            self._with_shortcut(say("Search videos"), self.action_focus_search)
        )
        self.btn_search_and.setText(say("AND"))
        self.btn_search_and.setToolTip(say("Search for all terms"))
        self.btn_search_or.setText(say("OR"))
        self.btn_search_or.setToolTip(say("Search for any term"))
        self.btn_search_exact.setText(say("Exact"))
        self.btn_search_exact.setToolTip(say("Search for exact sentence"))
        self.btn_search_id.setText(say("ID"))
        self.btn_search_id.setToolTip(say("Search by video ID"))
        # Sorting section
        self._sorting_label.setText(say("Sorting"))
        self.btn_sorting.setToolTip(
            self._with_shortcut(say("Configure video sorting"), self.action_sorting)
        )
        self.btn_sorting_clear.setToolTip(say("Reset to default sorting"))
        # Selection section
        self._selection_header_label.setText(say("Selection"))
        self.btn_selection_settings.setToolTip(say("Selection actions"))
        self.btn_selection_clear.setToolTip(
            self._with_shortcut(say("Clear selection"), self.action_clear_selection)
        )
        self.drag_hint_label.setText(say("Drag it into another program"))
        self.btn_select_page.setToolTip(
            self._with_shortcut(
                say("Select all videos on current page"), self.action_select_page
            )
        )
        self.btn_select_all.setToolTip(
            self._with_shortcut(
                say("Select all videos in current view"), self.action_select_view
            )
        )
        # Groups panel
        self._groups_title.setText(say("Groups"))
        self.btn_add_to_classifier.setToolTip(
            say("Add current group to classifier path")
        )
        self.btn_first_group.setToolTip(say("First group"))
        self.btn_prev_group.setToolTip(
            self._with_shortcut(say("Previous group"), self.action_prev_group)
        )
        self.btn_next_group.setToolTip(
            self._with_shortcut(say("Next group"), self.action_next_group)
        )
        self.btn_last_group.setToolTip(say("Last group"))
        # Pagination bar
        self.btn_first.setToolTip(
            self._with_shortcut(say("First page"), self.action_first_page)
        )
        self.btn_prev.setToolTip(
            self._with_shortcut(say("Previous page"), self.action_prev_page)
        )
        self.page_button.setToolTip(say("Click to go to a specific page"))
        self.btn_next.setToolTip(
            self._with_shortcut(say("Next page"), self.action_next_page)
        )
        self.btn_last.setToolTip(
            self._with_shortcut(say("Last page"), self.action_last_page)
        )

    def changeEvent(self, event):
        """Qt posts LanguageChange to every widget when a QTranslator is
        installed or removed. That is our cue to re-pull the static chrome."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslateUi()
        super().changeEvent(event)

    def refresh(self):
        """Refresh the video list."""
        if not self.ctx.has_database():
            return

        # A filter change (sources/search/grouping/group/classifier) since the
        # last refresh invalidates any active selection - it may no longer
        # refer to the same videos. Sorting alone does not bump the generation.
        if self.ctx.get_view_generation() != self._known_view_generation:
            self._clear_selection()

        # Pass selector to backend if showing only selected
        selector = self._selector if self._show_only_selected else None

        # Get videos from provider
        context: VideoSearchContext = self.ctx.get_videos(
            self.page_size, self.page_number, selector
        )

        # Store view count for selector size calculation
        self._view_count = context.view_count

        # Update stats
        self.stats_label.setText(
            say(
                "{count} videos | {size} | {duration}",
                count=context.view_count,
                size=context.selection_file_size,
                duration=context.selection_duration,
            )
        )

        # Sync page_number from clamped result (safety net)
        self.page_number = context.page_number

        # Update pagination
        nb_pages = max(1, context.nb_pages)
        self._total_pages = nb_pages
        self.page_button.setText(
            say("Page {current}/{total}", current=self.page_number + 1, total=nb_pages)
        )

        # Update pagination button states
        self.btn_first.setEnabled(self.page_number > 0)
        self.btn_prev.setEnabled(self.page_number > 0)
        self.btn_next.setEnabled(self.page_number < nb_pages - 1)
        self.btn_last.setEnabled(self.page_number < nb_pages - 1)

        # Selection buttons: "Page" only differs from "All" across several pages,
        # so hide it on a single page; hide both when the view is empty.
        self.btn_select_page.setVisible(nb_pages > 1)
        self.btn_select_all.setVisible(self._view_count > 0)

        # Update sources display
        self._update_sources_display(context.sources)

        # Update sorting display
        self._update_sorting_display(context.sorting)

        # Update search display
        self._update_search_display(context.search)

        # Update grouping info and group navigation
        if context.grouping:
            self._update_grouping_display(context)
            self._update_group_bar(context)

            # If grouping is active but no group is selected, select the first one
            if context.group_id is None and context.classifier_stats:
                self.ctx.set_group(0)
                # Re-fetch videos with the selected group
                context = self.ctx.get_videos(self.page_size, self.page_number)
                self._current_group_index = 0

            # Extract differing fields from common_fields (for similarity groups)
            self._diff_fields = {
                field
                for field, is_common in context.common_fields.items()
                if not is_common
            }
            # Extract file title character-level diffs
            self._file_title_diffs = context.file_title_diffs or {}

            # Update classifier path display
            self._update_classifier_path(context)
        else:
            self._diff_fields = set()
            self._file_title_diffs = {}
            self.grouping_info.setText(say("No grouping"))
            self.btn_grouping_clear.setEnabled(False)
            self._hide_groups_panel()
            self._group_stats = []
            self._current_group_index = -1
            self._grouped_by_moves = False
            self._grouped_by_similarity = False
            self._similarity_field = None
            self.btn_confirm_unique_moves.setVisible(False)
            # Hide classifier when no grouping
            self._classifier_path = []
            self._is_classifying = False
            self.classifier_section.setVisible(False)

        # Same view parameters, but data writes can still remove videos from
        # the view (e.g. dropping the property value the view is grouped on),
        # leaving stale ids in the selection: stale includes would target
        # invisible videos, stale excludes would distort the count.
        if self._selector.has_marks():
            self._selector.restrict_to(set(self.ctx.get_all_view_ids()))

        # Display videos
        self._display_videos(context.result)
        self._update_selection_display()

        # Record the generation as of this refresh (after any internal
        # mutation above, e.g. auto-selecting the first group) so the next
        # refresh only clears the selection on a genuinely new filter change.
        self._known_view_generation = self.ctx.get_view_generation()

    def _update_group_bar(self, context: VideoSearchContext):
        """Update the groups panel in the sidebar."""
        self._group_stats = context.classifier_stats or []

        if not self._group_stats:
            self._hide_groups_panel()
            self._current_group_index = -1
            return

        # Show groups panel
        self._show_groups_panel()

        # Get current group index (group_id is the index)
        if context.group_id is not None and 0 <= context.group_id < len(
            self._group_stats
        ):
            self._current_group_index = context.group_id
        else:
            self._current_group_index = 0 if self._group_stats else -1

        # Populate groups list (block signals during update)
        self.groups_list.blockSignals(True)
        self.groups_list.clear()
        group_field = context.grouping.field if context.grouping else ""
        for stat in self._group_stats:
            value_str = format_group_value(group_field, stat.value)
            self.groups_list.addItem(f"{value_str} ({stat.count})")
        if self._current_group_index >= 0:
            self.groups_list.setCurrentRow(self._current_group_index)
        self.groups_list.blockSignals(False)

        # Update count label in sidebar panel header
        total_groups = len(self._group_stats)
        current_num = (
            self._current_group_index + 1 if self._current_group_index >= 0 else 0
        )
        self.group_count_label.setText(f"{current_num}/{total_groups}")

        # Update navigation button states
        self.btn_first_group.setEnabled(self._current_group_index > 0)
        self.btn_prev_group.setEnabled(self._current_group_index > 0)
        self.btn_next_group.setEnabled(
            self._current_group_index >= 0
            and self._current_group_index < total_groups - 1
        )
        self.btn_last_group.setEnabled(
            self._current_group_index >= 0
            and self._current_group_index < total_groups - 1
        )

    def _show_groups_panel(self):
        """Show the groups panel and remove the sidebar stretch."""
        if not self.groups_panel.isVisible():
            self._sidebar_layout.removeItem(
                self._sidebar_layout.itemAt(self._sidebar_layout.count() - 1)
            )
            self.groups_panel.setVisible(True)

    def _hide_groups_panel(self):
        """Hide the groups panel and restore the sidebar stretch."""
        if self.groups_panel.isVisible():
            self.groups_panel.setVisible(False)
            self._sidebar_layout.addStretch()

    def _update_classifier_path(self, context: VideoSearchContext):
        """Update the classifier path display."""
        # Get classifier path from context
        self._classifier_path = list(context.classifier) if context.classifier else []

        # Check if grouping is on a multiple property (classifier is only for multiple props)
        is_multiple_property = False
        if (
            context.grouping
            and context.grouping.is_property
            and self.ctx.has_database()
        ):
            prop_types = self.ctx.get_prop_types(
                name=context.grouping.field, multiple=True
            )
            is_multiple_property = len(prop_types) > 0

        self._is_classifying = is_multiple_property

        # Show/hide classifier section based on path and property type
        has_path = len(self._classifier_path) > 0
        self.classifier_section.setVisible(has_path)

        # Show/hide the add-to-classifier button in group bar
        self.btn_add_to_classifier.setVisible(is_multiple_property)

        if not has_path:
            return

        # Clear existing path items
        while self.classifier_path_layout.count() > 0:
            item = self.classifier_path_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Add path items
        for i, value in enumerate(self._classifier_path):
            item_widget = QWidget()
            item_widget.setStyleSheet("background: transparent;")
            item_layout = QHBoxLayout(item_widget)
            item_layout.setContentsMargins(2, 1, 2, 1)
            item_layout.setSpacing(2)

            # Value label
            value_label = QLabel(str(value))
            value_label.setStyleSheet(
                "background: #e0e0e0; padding: 2px 4px; border-radius: 3px;"
            )
            item_layout.addWidget(value_label, 1)

            # Unstack button (only on last item)
            if i == len(self._classifier_path) - 1:
                unstack_btn = QPushButton("✕")
                unstack_btn.setFixedSize(20, 20)
                unstack_btn.setToolTip(say("Remove from path (unstack)"))
                unstack_btn.setStyleSheet(
                    "QPushButton { background-color: #cc3333; color: white; "
                    "font-weight: bold; border-radius: 3px; }"
                    "QPushButton:hover { background-color: #dd4444; }"
                )
                unstack_btn.clicked.connect(self._on_classifier_unstack)
                item_layout.addWidget(unstack_btn)

            self.classifier_path_layout.addWidget(item_widget)

    def _update_sources_display(self, sources: list[list[str]] | None):
        """Update the sources info label."""
        # Check if a source expression is active
        source_expression = self.ctx.get_source_expression()
        if source_expression:
            self.btn_sources_clear.setEnabled(True)
            text = source_expression
            if len(text) > 50:
                text = text[:47] + "..."
            self.sources_info.setText(text)
            self.sources_info.setToolTip(source_expression)
            return

        # Enable/disable clear button based on whether sources differ from default
        is_default = sources is None or sources == PYTHON_DEFAULT_SOURCES
        self.btn_sources_clear.setEnabled(not is_default)

        if not sources:
            self.sources_info.setText(say("All sources"))
            self.sources_info.setToolTip("")
            return

        # Format sources for display
        formatted = []
        for path in sources:
            if len(path) == 1:
                # Single level: "readable" or "unreadable"
                formatted.append(path[0].capitalize())
            elif len(path) == 2:
                # Two levels: "readable.found" -> "Found"
                formatted.append(path[1].replace("_", " ").capitalize())
            else:
                # Full path: "readable.found.with_thumbnails" -> "With thumbnails"
                formatted.append(path[-1].replace("_", " ").capitalize())

        # Join with commas, truncate if too long
        full_text = ", ".join(formatted)
        text = full_text
        if len(text) > 50:
            text = text[:47] + "..."
        self.sources_info.setText(text)
        self.sources_info.setToolTip(full_text if full_text != text else "")

    def _update_sorting_display(self, sorting: list[str] | None):
        """Update the sorting info label."""
        # Enable/disable clear button based on whether sorting differs from default
        is_default = sorting is None or list(sorting) == VIDEO_DEFAULT_SORTING
        self.btn_sorting_clear.setEnabled(not is_default)

        if not sorting:
            self.sorting_info.setText(say("Default"))
            return

        lines = []
        for field_name, reverse in VideoSorting(sorting):
            arrow = Uniconst.ARROW_DOWN if reverse else Uniconst.ARROW_UP
            # Get field title
            if field_name in FIELD_MAP.fields:
                title = FIELD_MAP.fields[field_name].title
            else:
                title = field_name.replace("_", " ").title()

            lines.append(f"<b>{title}</b> {arrow}")

        self.sorting_info.setText("<br>".join(lines))

    def _update_search_display(self, search):
        """Update the search mode indicator."""
        if not search or not search.text:
            self._active_search_text = ""
            self.btn_search_clear.setEnabled(False)
            if self.search_input.text():
                self.search_input.clear()
            self._highlight_search_mode(None)
            self._update_search_input_color()
            return

        self._search_mode = search.cond
        self._active_search_text = search.text

        # Update search input if it doesn't match
        if self.search_input.text() != search.text:
            self.search_input.setText(search.text)

        self.btn_search_clear.setEnabled(True)
        self._highlight_search_mode(search.cond)
        self._update_search_input_color()

    def _on_search_text_changed(self):
        """Update search input color when text changes."""
        self._update_search_input_color()

    def _update_search_input_color(self):
        """Color search input blue when text matches the active search."""
        if (
            self._active_search_text
            and self.search_input.text().strip() == self._active_search_text
        ):
            self.search_input.setStyleSheet("QLineEdit { color: #0055cc; }")
        else:
            self.search_input.setStyleSheet("")

    def _highlight_search_mode(self, cond):
        """Bold the active search mode button, unbold the others."""
        buttons = {
            "and": self.btn_search_and,
            "or": self.btn_search_or,
            "exact": self.btn_search_exact,
            "id": self.btn_search_id,
        }
        for mode, btn in buttons.items():
            font = btn.font()
            font.setBold(mode == cond)
            btn.setFont(font)

    def _update_grouping_display(self, context: VideoSearchContext):
        """Update the grouping info label with detailed information."""
        grouping = context.grouping
        if not grouping or not grouping.field:
            self.grouping_info.setText(say("No grouping"))
            self.btn_grouping_clear.setEnabled(False)
            return

        # Line 1: compact title — "field" (#) ▼
        field_name = grouping.field.replace("_", " ").title()
        if grouping.is_property:
            title = f'"{field_name}"'
        else:
            title = field_name
        if grouping.sorting == "count":
            title += " (#)"
        elif grouping.sorting == "length":
            title = f"|| {title} ||"
        title += " \u25bc" if grouping.reverse else " \u25b2"

        # Line 2: group count + singletons
        nb_groups = len(context.classifier_stats) if context.classifier_stats else 0
        count_line = say("{count} groups", count=nb_groups)
        if not grouping.allow_singletons:
            count_line += " (# > 1)"

        self.grouping_info.setText(f"{title}\n{count_line}")
        self.btn_grouping_clear.setEnabled(True)

        # Update grouped_by_moves flag and show/hide the confirm button
        self._grouped_by_moves = grouping.field == "move_id"
        self._grouped_by_similarity = grouping.field in SIMILARITY_FIELDS
        self._similarity_field = grouping.field if self._grouped_by_similarity else None
        self.btn_confirm_unique_moves.setVisible(self._grouped_by_moves)

    def _display_videos(self, videos: list[VideoPattern]):
        """Display the videos in the content area."""
        self._videos = videos
        self._display_list_view(videos)

    def _reset_scroll_to_top(self):
        """Reset the scroll position to the top."""
        self.list_widget.verticalScrollBar().setValue(0)

    def _display_list_view(self, videos: list[VideoPattern]):
        """Display videos in list view with VideoListItem widgets.

        Updates the QListWidget slot-by-slot: existing slots get a new widget
        (via setItemWidget which auto-destroys the previous one), missing
        slots are appended, extra slots are taken away. The QListWidget never
        goes through an empty state, so its scroll position is preserved
        natively across refreshes — including when the window is in
        background.
        """
        diff_fields = self._diff_fields if self._diff_fields else None

        n_old = self.list_widget.count()
        n_new = len(videos)

        # Replace existing slots: new widget on existing QListWidgetItem
        for i in range(min(n_old, n_new)):
            new_widget = self._make_video_list_item(videos[i], diff_fields)
            list_item = self.list_widget.item(i)
            self.list_widget.setItemWidget(list_item, new_widget)
            self._set_size_hint(list_item, new_widget)
            self._video_list_items[i] = new_widget

        # Append new slots if the page grew
        for i in range(n_old, n_new):
            new_widget = self._make_video_list_item(videos[i], diff_fields)
            list_item = QListWidgetItem()
            self.list_widget.addItem(list_item)
            self.list_widget.setItemWidget(list_item, new_widget)
            self._set_size_hint(list_item, new_widget)
            self._video_list_items.append(new_widget)

        # Drop extra slots if the page shrank
        while self.list_widget.count() > n_new:
            self.list_widget.takeItem(n_new)
        del self._video_list_items[n_new:]

    def _set_size_hint(self, list_item: QListWidgetItem, widget: QWidget):
        """Set the QListWidgetItem size hint based on the widget's height for
        the actual viewport width.

        VideoListItem contains WrappingLabels whose sizeHint is plafonned at
        400px wide. Used as-is in a wider viewport, that yields too tall a
        cell (text wrapped on more lines than necessary). Computing
        heightForWidth at the real viewport width gives the right cell size.
        """
        viewport_width = self.list_widget.viewport().width()
        sb = self.list_widget.verticalScrollBar()
        if sb.isVisible():
            viewport_width -= sb.width()
        if viewport_width > 50:
            h = widget.heightForWidth(viewport_width)
            if h > 0:
                list_item.setSizeHint(QSize(viewport_width, h))
                return
        list_item.setSizeHint(widget.sizeHint())

    def resizeEvent(self, event):
        """Recompute list item size hints when the page is resized.

        Without this, the cells keep the height computed for the viewport
        width at refresh time, even after the user resizes the window.
        """
        super().resizeEvent(event)
        for i in range(self.list_widget.count()):
            list_item = self.list_widget.item(i)
            widget = self.list_widget.itemWidget(list_item)
            if widget is not None:
                self._set_size_hint(list_item, widget)

    def eventFilter(self, obj, event):
        """Turn a left-drag on the video list into a file drag.

        Lets a selection be dropped straight into an external program
        (HandBrake, VLC...) instead of being opened one file at a time.
        """
        if obj is self.list_widget.viewport():
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_origin = event.position().toPoint()
            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_origin = None
            elif (
                event.type() == QEvent.Type.MouseMove
                and self._drag_origin is not None
                and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self._drag_origin).manhattanLength()
                >= QApplication.startDragDistance()
            ):
                origin, self._drag_origin = self._drag_origin, None
                self._start_file_drag(origin)
                return True
        return super().eventFilter(obj, event)

    def _start_file_drag(self, pos):
        """Run the drag for the video under `pos` (viewport coordinates)."""
        item = self.list_widget.itemAt(pos)
        widget = self.list_widget.itemWidget(item) if item is not None else None
        if widget is None:
            return
        mime_data = self._build_drag_mime_data(widget.video.video_id)
        if mime_data is None:
            return
        drag = QDrag(self)
        drag.setMimeData(mime_data)
        drag.exec(Qt.DropAction.CopyAction)

    def _build_drag_mime_data(self, video_id: int) -> QMimeData | None:
        """Build the dragged file list, or None if there is nothing to drag.

        Dragging a selected video carries the whole selection, resolved
        against the current view like every other batch action; dragging an
        unselected one carries just it. Paths go out without the long-path
        prefix, which drop targets do not understand.
        """
        if not self.ctx.has_database():
            return None
        if self._selector.contains(video_id):
            filenames = (
                self.ctx.query_on_view(self._selector.to_dict(), "get_video_filenames")
                or []
            )
        else:
            video = self._get_video_by_id(video_id)
            filenames = [video.filename] if video else []
        if not filenames:
            return None
        mime_data = QMimeData()
        mime_data.setUrls(
            [QUrl.fromLocalFile(filename.standard_path) for filename in filenames]
        )
        return mime_data

    def _make_video_list_item(
        self, video: VideoPattern, diff_fields: set[str] | None
    ) -> VideoListItem:
        """Build a VideoListItem with all its signals wired and selection set."""
        title_diffs = self._file_title_diffs.get(video.video_id)
        item = VideoListItem(
            video, diff_fields=diff_fields, file_title_diffs=title_diffs
        )
        item.clicked.connect(self._on_video_clicked)
        item.double_clicked.connect(self._on_video_double_clicked)
        item.open_requested.connect(self._open_video)
        item.context_menu_requested.connect(self._on_video_context_menu)
        item.selection_changed.connect(self._on_video_selection_changed)
        item.property_value_clicked.connect(self._on_property_value_clicked)
        item.selected = self._selector.contains(video.video_id)
        return item

    def _on_video_clicked(self, video_id: int):
        """Handle video card click - track focused video but don't change selection."""
        self._selected_video_id = video_id

    def _on_video_selection_changed(self, video_id: int, selected: bool):
        """Handle checkbox selection change from video card/item."""
        if selected:
            self._selector.include(video_id)
        else:
            self._selector.exclude(video_id)

        self._selected_video_id = video_id
        self._update_selection_display()

    def _on_property_value_clicked(self, prop_name: str, value):
        """Handle property value click - focus on this property value."""
        self.page_number = 0
        self.ctx.focus_prop_val(prop_name, value)

    def _on_video_double_clicked(self, video_id: int):
        """Handle video card double-click (open video)."""
        self._open_video(video_id)

    def _on_video_context_menu(self, video_id: int, pos):
        """Show context menu for a video."""
        menu = LeftClickMenu(self)

        menu.addAction(say("Toggle Watched"), lambda: self._toggle_watched(video_id))
        menu.addSeparator()
        menu.addAction(say("Open"), lambda: self._open_video(video_id))
        menu.addAction(say("Open in VLC"), lambda: self._open_in_vlc(video_id))
        menu.addAction(say("Open Folder"), lambda: self._open_folder(video_id))
        menu.addSeparator()

        # Copy submenu
        copy_menu = menu.addMenu(say("Copy"))
        copy_menu.addAction(say("Copy Title"), lambda: self._copy_title(video_id))
        copy_menu.addAction(
            say("Copy File Title"), lambda: self._copy_file_title(video_id)
        )
        copy_menu.addAction(
            say("Copy File Path"), lambda: self._copy_file_path(video_id)
        )
        copy_menu.addAction(say("Copy Video ID"), lambda: self._copy_video_id(video_id))

        menu.addSeparator()
        menu.addAction(say("Rename..."), lambda: self._rename_video(video_id))
        menu.addAction(say("Move to..."), lambda: self._move_video(video_id))
        menu.addSeparator()

        # Similarity actions, grouped per field into a submenu
        video = self._get_video_by_id(video_id)
        has_sim_actions = False
        if video:
            for sim_field, sim_label in (
                ("similarity_id", say("Similarity")),
                ("similarity_id_reencoded", say("Similarity (re-encoded)")),
            ):
                sim_val = getattr(video, sim_field, None)
                if sim_val is not None:
                    has_sim_actions = True
                    sim_menu = menu.addMenu(sim_label)
                    if sim_val >= 0:
                        sim_menu.addAction(
                            say("Dismiss"),
                            lambda f=sim_field: self._dismiss_similarity(
                                video_id, field=f
                            ),
                        )
                    sim_menu.addAction(
                        say("Reset"),
                        lambda f=sim_field: self._reset_similarity(video_id, field=f),
                    )
            # Generalize actions (only when grouped by a similarity field)
            if self._grouped_by_similarity and len(self._videos) > 1:
                menu.addSeparator()
                self._add_generalize_title_menu(menu, video)
                self._add_generalize_property_menu(menu, video)
                partners = self._group_partners(video_id)
                self._add_partners_menu(
                    menu,
                    say("Copy similarity infos to"),
                    partners,
                    lambda d, t: self._copy_similarity_infos(video_id, d, t),
                )
                self._add_partners_menu(
                    menu,
                    say("Replace with"),
                    partners,
                    lambda d, t: self._replace_video(video_id, d, t),
                )
            if has_sim_actions:
                menu.addSeparator()

        # Move confirmation actions (only when video has moves)
        if video and video.moves:
            move_menu = menu.addMenu(say("Confirm move to"))
            for move in video.moves:
                dst_id = move["video_id"]
                filename = move["filename"]
                # Use a default argument to capture the current dst_id value
                move_menu.addAction(
                    filename, lambda did=dst_id: self._confirm_move(video_id, did)
                )
            menu.addSeparator()

        menu.addAction(say("Properties..."), lambda: self._show_properties(video_id))
        if video and any(
            prop.type == "str" and video.properties.get(prop.name)
            for prop in self.ctx.get_prop_types()
        ):
            menu.addAction(
                say("Remove redundant values..."),
                lambda: self._remove_redundant_values(video_id),
            )
        menu.addSeparator()
        menu.addAction(
            say("Delete from database"), lambda: self._delete_video(video_id)
        )
        menu.addAction(
            say("Move to Trash"), lambda: self._trash_video(video_id), danger=True
        )
        menu.addAction(
            say("Delete permanently"),
            lambda: self._delete_video_file(video_id),
            danger=True,
            bold=True,
        )

        menu.exec(pos)

    def _open_video(self, video_id: int):
        """
        Open a video with default player.

        NB: Old code would protect this call with:
            self.window().setEnabled(False)
            try:
                self.ctx.open_video(video_id)
            finally:
                self.window().setEnabled(True)

        However, open_video() does 2 things:
        - open video (OS operation)
        - notify GUI about state changed

        It should not be a real problem if interface is still active
        while these operations occur, since the outcome should be
        to update just "watched" indicator in video display. Action
        indicators or inputs are normally not impacted.

        So, we don't really need to protect this call in a
        window disabled/enabled block.
        """
        self.ctx.open_video(video_id)

    def _open_in_vlc(self, video_id: int):
        """
        Open a video in VLC via server.

        NB: See _open_video about why we don't protect
        this call in a window disabled/enabled block.
        """
        self.ctx.open_from_server(video_id)

    def _open_folder(self, video_id: int):
        """
        Open the folder containing a video.

        NB: See _open_video about why we don't protect
        this call in a window disabled/enabled block.
        """
        self.ctx.open_containing_folder(video_id)

    def _get_video_by_id(self, video_id: int):
        """Get video object by ID from current page."""
        for video in self._videos:
            if video.video_id == video_id:
                return video
        return None

    def _copy_to_clipboard(self, text: str):
        """Copy text to system clipboard."""
        clipboard = QApplication.clipboard()
        clipboard.setText(text)

    def _copy_title(self, video_id: int):
        """Copy video title to clipboard."""
        video = self._get_video_by_id(video_id)
        if video:
            self._copy_to_clipboard(str(video.title))

    def _copy_file_title(self, video_id: int):
        """Copy video file title to clipboard."""
        video = self._get_video_by_id(video_id)
        if video:
            self._copy_to_clipboard(str(video.file_title))

    def _copy_file_path(self, video_id: int):
        """Copy video file path to clipboard."""
        video = self._get_video_by_id(video_id)
        if video:
            self._copy_to_clipboard(str(video.filename))

    def _copy_video_id(self, video_id: int):
        """Copy video ID to clipboard."""
        self._copy_to_clipboard(str(video_id))

    def _rename_video(self, video_id: int):
        """Rename video (change file title)."""
        video = self._get_video_by_id(video_id)
        if not video or not self.ctx.has_database():
            return

        current_title = str(video.file_title)
        new_title, ok = QInputDialog.getText(
            self,
            say("Rename Video"),
            say("New file title:"),
            QLineEdit.EchoMode.Normal,
            current_title,
        )

        if ok and new_title and new_title != current_title:
            try:
                self.ctx.rename_video(video_id, new_title)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, say("Rename Failed"), str(e))

    def _dismiss_similarity(self, video_id: int, field: str = "similarity_id"):
        """Dismiss similarity for a video (mark as no match)."""
        reply = QMessageBox.question(
            self,
            say("Dismiss Similarity"),
            say(
                "Mark this video as having no similar matches?\n\n"
                "The video will be excluded from future similarity searches."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.ctx.dismiss_similarity(video_id, field=field)

    def _reset_similarity(self, video_id: int, field: str = "similarity_id"):
        """Reset similarity for a video (mark as not compared)."""
        reply = QMessageBox.question(
            self,
            say("Reset Similarity"),
            say(
                "Reset similarity status for this video?\n\n"
                "The video will be re-evaluated in the next similarity search."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.ctx.reset_similarity(video_id, field=field)

    def _add_generalize_title_menu(self, menu, video):
        """Add the 'Generalize title' submenu.

        With a default property in the database settings, each title goes
        straight into it and a nested "Choose property..." keeps the dialog
        around. Without one, each title opens the dialog.
        """
        video_id = video.video_id
        titles = [("file_title", say("File title"))]
        if video.meta_title:
            titles.append(("meta_title", say("Meta title")))
        default = self.ctx.get_database_settings().generalize_title_property
        title_menu = menu.addMenu(say("Generalize title"))
        for field, label in titles:
            if default:
                title_menu.addAction(
                    say("{title} → {property}", title=label, property=default),
                    lambda f=field: self._generalize_title_to_property(
                        video_id, f, default
                    ),
                )
            else:
                title_menu.addAction(
                    label,
                    lambda f=field: self._generalize_title_to_property(video_id, f),
                )
        if default:
            title_menu.addSeparator()
            choose_menu = title_menu.addMenu(say("Choose property..."))
            for field, label in titles:
                choose_menu.addAction(
                    label,
                    lambda f=field: self._generalize_title_to_property(video_id, f),
                )

    def _generalize_title_to_property(
        self, video_id: int, title_field: str, prop_name: str | None = None
    ):
        """Copy a video's title into a property for all other videos in the group.

        Without `prop_name`, ask which property to use.
        """
        video = self._get_video_by_id(video_id)
        if not video:
            return

        title_value = str(getattr(video, title_field, "") or "")
        if not title_value:
            QMessageBox.information(
                self, say("Generalize Title"), say("Title is empty.")
            )
            return

        if prop_name is None:
            prop_name = self._ask_generalize_title_target(title_value)
            if prop_name is None:
                return

        # Copy the title into the property for the WHOLE similarity group (all
        # pages), not just the current page: resolve "everything in the view
        # except this video" with a selector, applied backend-side - the same
        # mechanism as "select all in view".
        count = self.ctx.apply_on_view(
            Selector(True, {video_id}).to_dict(),
            "generalize_properties_for_videos",
            {prop_name: [title_value]},
        )
        self.status_message_requested.emit(
            say(
                'Property "{name}" set to "{value}" for {count} video(s)',
                name=prop_name,
                value=title_value,
                count=count or 0,
            ),
            5000,
        )

    def _ask_generalize_title_target(self, title_value: str) -> str | None:
        """Dialog picking the property a title goes into; None when cancelled."""
        str_props = [
            p.name for p in self.ctx.get_prop_types() if can_hold_generalized_titles(p)
        ]
        if not str_props:
            QMessageBox.information(
                self,
                say("Generalize Title"),
                say("No string (non-enum) property available."),
            )
            return None

        # nb_others counts the whole similarity group (view_count, computed
        # without the selector), not just the current page.
        nb_others = max(0, self._view_count - 1)
        dialog = QDialog(self)
        dialog.setWindowTitle(say("Generalize Title"))
        layout = QVBoxLayout(dialog)

        label = QLabel(
            say(
                "Copy <b>{title}</b> into property for {count} other video(s):",
                title=escape(title_value),
                count=nb_others,
            )
        )
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(label)

        combo = QComboBox()
        combo.addItems(str_props)
        layout.addWidget(combo)

        buttons = QHBoxLayout()
        btn_ok = QPushButton(say("OK"))
        btn_cancel = QPushButton(say("Cancel"))
        btn_ok.clicked.connect(dialog.accept)
        btn_cancel.clicked.connect(dialog.reject)
        buttons.addStretch()
        buttons.addWidget(btn_ok)
        buttons.addWidget(btn_cancel)
        layout.addLayout(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return combo.currentText()

    def _add_generalize_property_menu(self, menu, video):
        """Add a 'Generalize property' submenu listing the video's set properties.

        Each entry copies the video's values for one property to the rest of the
        similarity group; when the video has several set properties, a first
        entry copies them all at once.
        """
        props_with_values = [
            (p, video.properties.get(p.name)) for p in self.ctx.get_prop_types()
        ]
        props_with_values = [(p, vals) for p, vals in props_with_values if vals]
        if not props_with_values:
            return
        video_id = video.video_id
        gen_menu = menu.addMenu(say("Generalize property"))
        if len(props_with_values) > 1:
            gen_menu.addAction(
                say("All properties"),
                lambda: self._generalize_all_properties_to_group(video_id),
            )
            gen_menu.addSeparator()
        for prop, vals in props_with_values:
            preview = ", ".join(str(v) for v in vals)
            if len(preview) > 50:
                preview = preview[:49] + "…"
            gen_menu.addAction(
                f"{prop.name}: {preview}",
                lambda n=prop.name: self._generalize_property_to_group(video_id, n),
            )

    def _generalize_property_to_group(self, video_id: int, prop_name: str):
        """Copy one property's values from a video to the rest of the group."""
        video = self._get_video_by_id(video_id)
        if not video:
            return
        values = video.properties.get(prop_name)
        if not values:
            return
        prop_type = next(
            (p for p in self.ctx.get_prop_types() if p.name == prop_name), None
        )
        if prop_type is None:
            return
        if not prop_type.multiple and not self._confirm_generalize_overwrite(
            [prop_name]
        ):
            return
        self._run_generalize(video_id, {prop_name: values})

    def _generalize_all_properties_to_group(self, video_id: int):
        """Copy all of a video's set properties to the rest of the group."""
        video = self._get_video_by_id(video_id)
        if not video:
            return
        prop_types = self.ctx.get_prop_types()
        values_by_prop = {
            p.name: video.properties.get(p.name)
            for p in prop_types
            if video.properties.get(p.name)
        }
        if not values_by_prop:
            return
        unique = [
            p.name for p in prop_types if not p.multiple and p.name in values_by_prop
        ]
        if unique and not self._confirm_generalize_overwrite(unique):
            return
        self._run_generalize(video_id, values_by_prop)

    def _run_generalize(self, video_id: int, values_by_prop: dict):
        """Generalize the given property values to every other video in the group.

        The selector "all in view except this video" is resolved backend-side
        against the current similarity group (all pages), so the result never
        depends on pagination.
        """
        count = self.ctx.apply_on_view(
            Selector(True, {video_id}).to_dict(),
            "generalize_properties_for_videos",
            values_by_prop,
        )
        self.status_message_requested.emit(
            say(
                "Generalized {props} to {count} video(s)",
                props=", ".join(sorted(values_by_prop)),
                count=count or 0,
            ),
            5000,
        )

    def _confirm_generalize_overwrite(self, prop_names: list[str]) -> bool:
        """Confirm overwriting single-valued properties on the other group videos."""
        reply = QMessageBox.question(
            self,
            say("Generalize property"),
            say(
                "Generalizing will overwrite existing values on the other videos "
                "in this group for:\n\n{props}\n\nContinue?",
                props=", ".join(prop_names),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _group_partners(self, video_id: int):
        """The other videos of the group as (id, filename), across every page.

        Both calls walk the same view in the same order: ids and names line up.
        """
        others = [i for i in self.ctx.get_all_view_ids() if i != video_id]
        if not others:
            return []
        filenames = self.ctx.query_on_view(
            Selector(False, set(others)).to_dict(), "get_video_filenames"
        )
        return list(zip(others, filenames or ()))

    @staticmethod
    def _add_partners_menu(menu, label: str, partners, handler) -> None:
        """A submenu with one entry per partner, calling handler(id, file title)."""
        if not partners:
            return
        submenu = menu.addMenu(label)
        for dst_id, filename in partners:
            submenu.addAction(
                str(filename), lambda d=dst_id, t=filename.file_title: handler(d, t)
            )

    def _title_copy_problem(self) -> str | None:
        """Why titles cannot be copied right now, or None when they can."""
        name = self.ctx.get_database_settings().generalize_title_property
        prop_type = next((p for p in self.ctx.get_prop_types() if p.name == name), None)
        if prop_type is None:
            return say(
                "No property is configured for generalized titles, "
                "so the titles cannot be copied."
            )
        if not can_accumulate_titles(prop_type):
            return say(
                'Property "{name}" holds a single value, '
                "so the titles cannot be stacked into it.",
                name=name,
            )
        return None

    def _copy_similarity_infos(
        self, src_video_id: int, dst_video_id: int, dst_title: str
    ):
        """Copy a video's similarity infos onto another video of its group.

        Titles need the generalize-title property to be multiple; otherwise
        offer to copy everything else.
        """
        problem = self._title_copy_problem()
        if problem is not None:
            reply = QMessageBox.question(
                self,
                say("Copy similarity infos"),
                say("{problem}\n\nCopy the rest anyway?", problem=problem),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        report = self.ctx.copy_similarity_infos(
            src_video_id, dst_video_id, with_titles=problem is None
        )
        if report is not None:
            self.status_message_requested.emit(
                say(
                    "Copied to {title}: {summary}",
                    title=dst_title,
                    summary=self._copy_summary(report),
                ),
                5000,
            )

    def _replace_video(self, src_video_id: int, dst_video_id: int, dst_title: str):
        """Copy a video's similarity infos onto a partner, then remove the video.

        The copy comes first, so a failed removal loses nothing. Unique values
        the destination kept would vanish with the original: ask before that.
        """
        src = self.ctx.get_video_by_id(src_video_id)
        if not src:
            return
        problem = self._title_copy_problem()
        mode = ReplaceVideoDialog.ask(src, dst_title, problem, self)
        if mode is None:
            return
        report = self.ctx.copy_similarity_infos(
            src_video_id, dst_video_id, with_titles=problem is None
        )
        if report is None:
            return
        summary = self._copy_summary(report)
        if report.kept:
            reply = QMessageBox.question(
                self,
                say("Replace Video"),
                say(
                    "'{target}' kept its own values for: {props}\n"
                    "The values of '{title}' will be lost with it.\n\n"
                    "Remove '{title}' anyway?",
                    target=dst_title,
                    props=", ".join(report.kept),
                    title=src.title,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self.status_message_requested.emit(
                    say(
                        "Copied to {title}: {summary}", title=dst_title, summary=summary
                    ),
                    5000,
                )
                return
        try:
            if mode == "trash":
                self.ctx.trash_video(src_video_id)
                removed = say("moved to trash")
            elif mode == "delete":
                self.ctx.delete_video_file(src_video_id)
                removed = say("permanently deleted")
            else:
                self.ctx.delete_video_entry(src_video_id)
                removed = say("removed from database")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(
                self,
                say("Error"),
                say(
                    "Infos copied, but the original could not be removed: {error}",
                    error=e,
                ),
            )
            return
        self._purge_video_from_selection(src_video_id)
        self.status_message_requested.emit(
            say(
                "'{title}' replaced with '{target}' and {removed}: {summary}",
                title=src.title,
                target=dst_title,
                removed=removed,
                summary=summary,
            ),
            5000,
        )

    @staticmethod
    def _copy_summary(report) -> str:
        """What landed on the destination, and what it kept."""
        parts = []
        if report.properties:
            parts.append(say("{count} property(ies)", count=len(report.properties)))
        if report.titles:
            parts.append(say("{count} title(s)", count=len(report.titles)))
        if report.watched:
            parts.append(say("watched"))
        if report.date_added:
            parts.append(say("date added"))
        summary = ", ".join(parts) if parts else say("nothing new")
        if report.kept:
            summary += ". " + say(
                "Kept destination values for: {props}", props=", ".join(report.kept)
            )
        return summary

    def _confirm_move(self, src_video_id: int, dst_video_id: int):
        """Confirm a video move (transfer metadata from source to destination)."""
        src_video = self._get_video_by_id(src_video_id)
        if not src_video:
            return

        # Find destination filename from moves
        dst_filename = None
        for move in src_video.moves or []:
            if move["video_id"] == dst_video_id:
                dst_filename = move["filename"]
                break

        reply = QMessageBox.question(
            self,
            say("Confirm Move"),
            say(
                "Transfer metadata from missing video to:\n\n{filename}\n\n"
                "The missing video entry will be deleted.",
                filename=dst_filename,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.ctx.confirm_move(src_video_id, dst_video_id)
            self._purge_video_from_selection(src_video_id)
            self.status_message_requested.emit(say("Video move confirmed"), 3000)

    def _on_confirm_unique_moves(self):
        """Confirm all unique video moves (videos with only one possible destination)."""
        reply = QMessageBox.question(
            self,
            say("Confirm All Unique Moves"),
            say(
                "This will automatically confirm all video moves that have only "
                "one possible destination.\n\n"
                "The metadata from missing videos will be transferred to the "
                "found files, and the missing entries will be deleted.\n\n"
                "Continue?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.btn_confirm_unique_moves.setEnabled(False)
            try:
                count = self.ctx.confirm_unique_moves()
                self._clear_selection()
                self.status_message_requested.emit(
                    say("Confirmed {count} video move(s)", count=count), 3000
                )
            finally:
                self.btn_confirm_unique_moves.setEnabled(True)

    def _toggle_watched(self, video_id: int):
        """Toggle the watched status of a video."""
        self.ctx.toggle_watched(video_id)

    def _apply_on_selection(self, operation: str, *args):
        """Run a selection operation backend-side on the whole selection (all
        pages), or return None when there is nothing to act on."""
        if not self.ctx.has_database() or not self._selector.size_from(
            self._view_count
        ):
            return None
        return self.ctx.apply_on_view(self._selector.to_dict(), operation, *args)

    def _on_toggle_watched_selection(self):
        """Toggle the watched status of every selected video."""
        count = self._apply_on_selection("toggle_watched_for_videos")
        if count is not None:
            self.status_message_requested.emit(
                say("Watched status toggled for {count} video(s)", count=count), 5000
            )

    def _set_watched_selection(self, watched: bool):
        """Mark every selected video as watched, or as unwatched."""
        count = self._apply_on_selection("set_watched_for_videos", watched)
        if count is None:
            return
        if watched:
            message = say("{count} video(s) marked as watched", count=count)
        else:
            message = say("{count} video(s) marked as unwatched", count=count)
        self.status_message_requested.emit(message, 5000)

    def _remove_redundant_values_from_selection(self):
        """Drop, from every selected video, the property values its own titles
        already carry."""
        nb_videos = self._selector.size_from(self._view_count)
        if not self.ctx.has_database() or not nb_videos:
            return
        selector_dict = self._selector.to_dict()
        in_path = self.ctx.query_on_view(
            selector_dict, "find_redundant_property_values", True
        )
        # Matching the path finds at least as much as matching the title.
        if not in_path:
            QMessageBox.information(
                self, say("Remove redundant values"), say("No redundant value found.")
            )
            return
        in_title = self.ctx.query_on_view(
            selector_dict, "find_redundant_property_values", False
        )
        removals = BatchRedundantValuesDialog.ask(
            nb_videos, in_path, in_title or {}, self
        )
        if not removals:
            return
        count = self.ctx.delete_property_values_for_videos(removals)
        self.status_message_requested.emit(
            say(
                "Removed {count} redundant value(s) from {videos} video(s)",
                count=count,
                videos=len(removals),
            ),
            5000,
        )

    def _move_video(self, video_id: int):
        """Move a video file to a different folder."""
        if not self.ctx.has_database():
            return

        video = self.ctx.get_video_by_id(video_id)
        if not video:
            return

        # Start from the video own folder, fallback to a database folder
        if video.filename:
            initial_dir = str(video.filename.get_directory())
        else:
            folders = self.ctx.get_database_folders()
            initial_dir = folders[0] if folders else ""

        # Show folder selection dialog
        directory = QFileDialog.getExistingDirectory(
            self, say("Move Video To"), initial_dir, QFileDialog.Option.ShowDirsOnly
        )

        if not directory:
            return

        reply = QMessageBox.question(
            self,
            say("Move Video"),
            say(
                "Move '{title}' to:\n{directory}?",
                title=video.title,
                directory=directory,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            # Emit signal - MainWindow will handle showing process page and running operation
            self.move_video_requested.emit(video_id, directory)

    def _show_properties(self, video_id: int):
        """Show properties dialog for a video."""
        if not self.ctx.has_database():
            return

        video = self.ctx.get_video_by_id(video_id)
        if not video:
            return

        prop_types = self.ctx.get_prop_types()
        dialog = VideoPropertiesDialog(video, prop_types, self.ctx, self)
        dialog.exec()

    def _remove_redundant_values(self, video_id: int):
        """Drop the video's property values already found in its own titles."""
        if not self.ctx.has_database():
            return

        video = self.ctx.get_video_by_id(video_id)
        if not video:
            return

        # Both modes are computed up front so switching in the dialog is instant.
        in_path = self.ctx.find_redundant_property_values(
            [video_id], use_full_path=True
        )
        in_title = self.ctx.find_redundant_property_values([video_id])
        dialog = RedundantValuesDialog(
            video,
            self.ctx.get_prop_types(),
            in_path.get(video_id, {}),
            in_title.get(video_id, {}),
            self,
        )
        if not dialog.exec():
            return
        removals = dialog.get_result()
        if not removals:
            return
        count = self.ctx.delete_property_values_for_videos({video_id: removals})
        self.status_message_requested.emit(
            say(
                "Removed {count} redundant value(s) from {props}",
                count=count,
                props=", ".join(sorted(removals)),
            ),
            5000,
        )

    def _delete_video(self, video_id: int):
        """Delete a single video from the database (with confirmation)."""
        if not self.ctx.has_database():
            return

        # Get video from current page (VideoPattern has found property)
        video = self._get_video_by_id(video_id)
        if not video:
            # Fallback to database query
            video_entry = self.ctx.get_video_by_id(video_id)
            if not video_entry:
                return
            video_title = video_entry.meta_title or video_entry.filename
            is_not_found = not video_entry.is_file
        else:
            video_title = str(video.title)
            is_not_found = video.not_found

        # Skip confirmation for "not found" entries if option is disabled
        if is_not_found and not self.confirm_not_found_deletion:
            self.ctx.delete_video_entry(video_id)
            self._purge_video_from_selection(video_id)
            self.status_message_requested.emit(
                say("'{title}' removed from database", title=video_title), 3000
            )
            return

        confirm_video = video or self.ctx.get_video_by_id(video_id)
        if confirm_video and VideoConfirmDialog.confirm(
            say("Delete Video"),
            say(
                "Delete this video from the database?\n\n"
                "(The file will NOT be deleted from disk)"
            ),
            confirm_video,
            self,
        ):
            self.ctx.delete_video_entry(video_id)
            self._purge_video_from_selection(video_id)
            self.status_message_requested.emit(
                say("'{title}' removed from database", title=video_title), 5000
            )

    def _trash_video(self, video_id: int):
        """Move a video file to system trash (with confirmation)."""
        video = self.ctx.get_video_by_id(video_id)
        if not video:
            return

        if VideoConfirmDialog.confirm(
            say("Move to Trash"),
            say(
                "Move this video to the system trash?\n\n"
                "(The file can be restored from the trash if needed)"
            ),
            video,
            self,
        ):
            try:
                self.ctx.trash_video(video_id)
                self._purge_video_from_selection(video_id)
                self.status_message_requested.emit(
                    say("'{title}' moved to trash", title=video.title), 5000
                )
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(
                    self, say("Error"), say("Failed to move to trash: {error}", error=e)
                )

    def _delete_video_file(self, video_id: int):
        """Permanently delete a video file (with confirmation)."""
        video = self.ctx.get_video_by_id(video_id)
        if not video:
            return

        if VideoConfirmDialog.confirm(
            say("Delete Permanently"),
            say(
                "PERMANENTLY delete this video?\n\n"
                "This action cannot be undone!\n"
                "The file will be deleted from disk."
            ),
            video,
            self,
        ):
            try:
                self.ctx.delete_video_file(video_id)
                self._purge_video_from_selection(video_id)
                self.status_message_requested.emit(
                    say("'{title}' permanently deleted", title=video.title), 5000
                )
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(
                    self, say("Error"), say("Failed to delete: {error}", error=e)
                )

    def _on_batch_edit(self):
        """Show menu of properties to batch edit for selected videos."""
        selection_count = self._selector.size_from(self._view_count)
        if selection_count == 0 or not self.ctx.has_database():
            return

        prop_types = self.ctx.get_prop_types()
        if not prop_types:
            QMessageBox.information(
                self,
                say("No Properties"),
                say(
                    "No custom properties defined.\n"
                    "Create properties in the Properties page first."
                ),
            )
            return

        # Show menu of properties to choose from
        menu = LeftClickMenu(self)
        for prop_type in prop_types:
            prop_name = prop_type.name
            action = menu.addAction(prop_name)
            action.setData(prop_type)

        # Show menu at cursor position
        action = menu.exec(QCursor.pos())
        if action:
            prop_type = action.data()
            self._edit_property_for_selection(prop_type)

    def _edit_property_for_selection(self, prop_type: PropType):
        """Edit a specific property for selected videos."""
        if not self.ctx.has_database():
            return

        prop_name = prop_type.name
        selection_count = self._selector.size_from(self._view_count)

        # Get current values and counts using apply_on_view
        selector_dict = self._selector.to_dict()
        values_and_counts = self.ctx.query_on_view(
            selector_dict, "count_property_values", prop_name
        )

        if values_and_counts is None:
            values_and_counts = []

        # Show the batch edit property dialog
        result = BatchEditPropertyDialog.edit_property(
            prop_name=prop_name,
            prop_type=prop_type,
            nb_videos=selection_count,
            values_and_counts=values_and_counts,
            parent=self,
        )

        if result:
            to_add, to_remove = result
            if to_add or to_remove:
                # Apply changes using apply_on_view
                self.ctx.apply_on_view(
                    selector_dict,
                    "edit_property_for_videos",
                    prop_name,
                    to_add,
                    to_remove,
                )

    def _on_page_size_changed(self, text: str):
        """Handle page size change."""
        self.page_size = int(text)
        self.page_number = 0
        self.refresh()

    def _on_edit_sources(self):
        """Handle edit sources button (simple tab)."""
        self._open_sources_dialog(start_tab=0)

    def _on_edit_source_expression(self):
        """Handle edit source expression shortcut (advanced tab)."""
        self._open_sources_dialog(start_tab=1)

    def apply_saved_search(self, expression: str):
        """Filter on a saved search, from the first page."""
        self.page_number = 0
        self.ctx.set_source_expression(expression)

    def _open_sources_dialog(self, start_tab: int = 0):
        """Open the sources dialog on the given tab."""
        current_sources = None
        current_expression = None
        state = self.ctx.get_provider_state()
        if state:
            current_sources = state.sources if hasattr(state, "sources") else None
        current_expression = self.ctx.get_source_expression()

        dialog = SourcesDialog(
            current_sources, current_expression, self, start_tab=start_tab, ctx=self.ctx
        )
        if dialog.exec():
            self.page_number = 0
            if dialog.is_advanced():
                self.ctx.set_source_expression(dialog.get_expression())
            else:
                self.ctx.set_sources(dialog.get_sources())

    def _on_set_grouping(self):
        """Handle set grouping button."""
        # Get current grouping
        current_grouping = None
        state = self.ctx.get_provider_state()
        if state and state.grouping:
            current_grouping = {
                "field": state.grouping.field,
                "is_property": state.grouping.is_property,
                "sorting": state.grouping.sorting,
                "reverse": state.grouping.reverse,
                "allow_singletons": state.grouping.allow_singletons,
            }

        # Get property types
        prop_types = self.ctx.get_prop_types()

        dialog = GroupingDialog(prop_types, current_grouping, self)
        if dialog.exec():
            grouping = dialog.get_grouping()
            self.page_number = 0
            if grouping is None:
                # Clear grouping
                self.ctx.clear_groups()
            else:
                self.ctx.set_groups(
                    field=grouping["field"],
                    is_property=grouping["is_property"],
                    sorting=grouping["sorting"],
                    reverse=grouping["reverse"],
                    allow_singletons=grouping["allow_singletons"],
                )

    def _on_search_and(self):
        self._do_search("and")

    def _on_search_or(self):
        self._do_search("or")

    def _on_search_exact(self):
        self._do_search("exact")

    def _on_search_id(self):
        self._do_search("id")

    def _on_search(self):
        """Handle search on Enter key, reusing the current search mode."""
        self._do_search(self._search_mode)

    def _do_search(self, mode: str):
        """Perform search with given mode."""
        query = self.search_input.text().strip()
        if query:
            self.page_number = 0
            self.ctx.set_search(query, mode)
            # Release focus so a subsequent Ctrl+A/Ctrl+Shift+A/Delete/...
            # reaches the page shortcut instead of being consumed by the
            # QLineEdit's own standard editing shortcuts (e.g. select-all-text).
            self.search_input.clearFocus()

    def _clear_search(self):
        """Clear the search."""
        self.search_input.clear()
        self._search_mode = "and"
        self.page_number = 0
        self.ctx.set_search("", "and")

    def _clear_sources(self):
        """Reset sources to default."""
        self.page_number = 0
        self.ctx.set_source_expression(None)
        self.ctx.set_sources(None)

    def _clear_grouping(self):
        """Remove grouping."""
        self.page_number = 0
        self.ctx.clear_groups()

    def _clear_sorting(self):
        """Reset sorting to default."""
        self.page_number = 0
        self.ctx.set_sorting(None)

    def _on_set_sorting(self):
        """Handle set sorting button."""
        # Get current sorting
        current_sorting = None
        state = self.ctx.get_provider_state()
        if state and state.sorting:
            video_sorting = state.get_video_sorting()
            current_sorting = list(video_sorting)  # list of (field, reverse) tuples

        dialog = SortingDialog(current_sorting, self)
        if dialog.exec():
            sorting_tuples = dialog.get_sorting()
            # Convert (field, reverse) tuples to "-field" or "+field" strings
            sorting_strings = [
                f"-{field}" if reverse else f"+{field}"
                for field, reverse in sorting_tuples
            ]
            self.page_number = 0
            self.ctx.set_sorting(sorting_strings)

    def _on_random_video(self):
        """Open a random video and configure search to show it."""
        # We need window disabled/enabled protection here
        # because this action will modify many displays,
        # including action inputs (e.g. grouping, searching).
        self.window().setEnabled(False)
        try:
            self.page_number = 0
            search_text = self.ctx.open_random_video()
            if search_text:
                self.search_input.setText(search_text)
        finally:
            self.window().setEnabled(True)

    def _on_update_database(self):
        """Update/rescan the database."""
        reply = QMessageBox.question(
            self,
            say("Update Database"),
            say(
                "Rescan folders and update the database?\n\n"
                "This may take a while depending on the number of videos."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.update_database_requested.emit()

    def _on_find_similar(self):
        """Find similar videos."""
        reply = QMessageBox.question(
            self,
            say("Find Similar Videos"),
            say(
                "Search for visually similar videos?\n\n"
                "This may take a while depending on the number of videos."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.find_similar_requested.emit()

    def _on_find_reencoded(self):
        """Find potentially re-encoded videos."""
        reply = QMessageBox.question(
            self,
            say("Find Re-encoded Videos"),
            say(
                "Search for potentially re-encoded videos?\n\n"
                "Compares filenames and durations to find videos\n"
                "that may be re-encodings of the same source."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.find_similar_reencoded_requested.emit()

    # =========================================================================
    # Classifier operations
    # =========================================================================

    def _on_classifier_add_group(self):
        """Add the current group to the classifier path."""
        if self._current_group_index >= 0:
            self.page_number = 0
            self.ctx.classifier_select_group(self._current_group_index)

    def _on_classifier_unstack(self):
        """Remove the last value from the classifier path."""
        if self._classifier_path:
            self.page_number = 0
            self.ctx.classifier_back()

    def _on_classifier_reverse(self):
        """Reverse the classifier path order."""
        if self._classifier_path:
            self.ctx.classifier_reverse()

    def _on_classifier_concatenate(self):
        """Show dialog to concatenate path values into a string property."""
        if not self._classifier_path or not self.ctx.has_database():
            return

        # Get string properties to concatenate into
        prop_types = self.ctx.get_prop_types()
        string_props = [p for p in prop_types if p.type == "str"]

        if not string_props:
            QMessageBox.information(
                self,
                say("No Target Property"),
                say(
                    "No single-value string properties available.\n\n"
                    "Create a string property first to concatenate the path into."
                ),
            )
            return

        # Show selection dialog
        prop_names = [p.name for p in string_props]
        name, ok = QInputDialog.getItem(
            self,
            say("Concatenate Path"),
            say("Select target property to concatenate path values into:"),
            prop_names,
            0,
            False,
        )

        if ok and name:
            self.ctx.classifier_concatenate_path(name)
            self.page_number = 0

    def _go_prev_group(self):
        """Go to the previous group."""
        if self._current_group_index > 0:
            new_index = self._current_group_index - 1
            self._select_group(new_index)

    def _go_next_group(self):
        """Go to the next group."""
        if (
            self._current_group_index >= 0
            and self._current_group_index < len(self._group_stats) - 1
        ):
            new_index = self._current_group_index + 1
            self._select_group(new_index)

    def _go_first_group(self):
        """Go to the first group."""
        if self._group_stats and self._current_group_index != 0:
            self._select_group(0)

    def _go_last_group(self):
        """Go to the last group."""
        if self._group_stats:
            last_index = len(self._group_stats) - 1
            if self._current_group_index != last_index:
                self._select_group(last_index)

    def _on_group_list_selected(self, row: int):
        """Handle group selection from sidebar list."""
        if row >= 0 and row != self._current_group_index:
            self._select_group(row)

    def _select_group(self, index: int):
        """Select a group by index."""
        if not self._group_stats or index < 0 or index >= len(self._group_stats):
            return

        self.page_number = 0
        self.ctx.set_group(index)
        self._reset_scroll_to_top()

    def _on_go_to_page(self):
        """Show dialog to go to a specific page."""
        page = GoToPageDialog.get_page_number(
            current_page=self.page_number + 1,
            total_pages=self._total_pages,
            parent=self,
        )
        if page is not None and page != self.page_number:
            self.page_number = page
            self.refresh()
            self._reset_scroll_to_top()

    def _on_go_to_duration(self):
        """Jump to the video whose length is nearest to a typed duration."""
        if not self.ctx.has_database():
            return
        sorting = VideoSorting(self.ctx.get_sorting())
        force_sorting = not sorting.fields or sorting.fields[0] != "length"
        seconds = GoToDurationDialog.get_seconds(force_sorting, parent=self)
        if seconds is None:
            return
        if force_sorting:
            self.page_number = 0
            self.ctx.set_sorting(["+length"])
        selector = self._selector if self._show_only_selected else None
        index = self.ctx.get_view_position("length", seconds, selector)
        if index is None:
            return
        self.page_number = index // self.page_size
        self.refresh()
        self._scroll_to_row(index % self.page_size)

    def _scroll_to_row(self, row: int):
        item = self.list_widget.item(row)
        if item is not None:
            self.list_widget.scrollToItem(
                item, QAbstractItemView.ScrollHint.PositionAtTop
            )

    def _go_first(self):
        """Go to first page."""
        self.page_number = 0
        self.refresh()
        self._reset_scroll_to_top()

    def _go_prev(self):
        """Go to previous page."""
        if self.page_number > 0:
            self.page_number -= 1
            self.refresh()
            self._reset_scroll_to_top()

    def _go_next(self):
        """Go to next page."""
        self.page_number += 1
        self.refresh()
        self._reset_scroll_to_top()

    def _go_last(self):
        """Go to last page."""
        if self.ctx.has_database():
            context = self.ctx.get_videos(self.page_size, 0)
            self.page_number = max(0, context.nb_pages - 1)
            self.refresh()
            self._reset_scroll_to_top()

    def _go_to_properties(self):
        """Navigate to properties page."""
        main_window = self.window()
        if hasattr(main_window, "show_properties_page"):
            main_window.show_properties_page()
