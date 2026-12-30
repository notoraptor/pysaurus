"""
Tests for MainWindow.

Tests page navigation, menu state, session logging,
process page management, and state change handling.
"""

from typing import ClassVar

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from pysaurus.core import language
from pysaurus.core.duration import Duration
from pysaurus.core.file_size import FileSize
from pysaurus.core.language import say
from pysaurus.core.notifications import End
from pysaurus.database.database_settings import DatabaseSettings
from pysaurus.database.saved_search import SavedSearch
from pysaurus.interface.kyuti import main_window as mw_module
from pysaurus.interface.kyuti.dialogs.keyboard_shortcuts_dialog import (
    KeyboardShortcutsDialog,
)
from pysaurus.interface.kyuti.main_window import MainWindow, SessionLogDialog
from pysaurus.video.video_search_context import VideoSearchContext


def _empty_video_search_context():
    """Return a minimal VideoSearchContext for mocking."""
    return VideoSearchContext(
        sources=None,
        grouping=None,
        classifier=None,
        group_id=0,
        search=None,
        sorting=None,
        selector=None,
        page_size=20,
        page_number=0,
        with_moves=False,
        result=[],
        nb_pages=1,
        view_count=0,
        selection_count=0,
        selection_duration=Duration(0),
        selection_file_size=FileSize(0),
        classifier_stats=[],
        source_count=0,
    )


class QMockAppContext(QObject):
    """Mock AppContext with Qt signals for MainWindow tests."""

    _notification_from_thread = Signal(object)
    _exception_from_thread = Signal(object)
    notification_received = Signal(object)
    database_ready = Signal()
    profiling_started = Signal(str)
    profiling_ended = Signal(str, str)
    operation_done = Signal()
    operation_cancelled = Signal()
    operation_ended = Signal(str)
    job_started = Signal(str, int, str)
    job_progress = Signal(str, str, int, int, str)
    state_changed = Signal()

    def __init__(self):
        super().__init__()
        self._has_database = False
        self._database_name = ""
        self._database_folder = ""
        self._database_folders: list[str] = []
        self._database_names = ["test_db", "other_db"]
        self._notification_handler = None
        self.moved: list[tuple[int, str]] = []

    def has_database(self) -> bool:
        return self._has_database

    def get_database_name(self) -> str:
        return self._database_name

    def get_database_folder_path(self) -> str:
        return self._database_folder

    def get_database_folders(self) -> list[str]:
        return self._database_folders

    def get_database_names(self) -> list[str]:
        return self._database_names

    def get_available_languages(self) -> list[str]:
        return ["en", "fr"]

    def get_current_language(self) -> str:
        return "en"

    def get_language_display_name(self, code: str) -> str:
        return {"en": "English", "fr": "français"}.get(code, code)

    def set_language(self, code: str) -> None:
        pass

    _source_expression: str | None = None
    _saved_searches: ClassVar[list[SavedSearch]] = []

    def get_source_expression(self) -> str | None:
        return self._source_expression

    def set_source_expression(self, expression: str | None) -> None:
        self._source_expression = expression

    def get_saved_searches(self) -> list[SavedSearch]:
        return list(self._saved_searches)

    def get_prop_types(self, **kwargs) -> list:
        return []

    _settings = DatabaseSettings()

    def get_database_settings(self) -> DatabaseSettings:
        return self._settings

    def set_database_settings(self, settings: DatabaseSettings) -> None:
        self._settings = settings

    def get_videos(self, page_size, page_number, selector=None):
        if not self._has_database:
            return None
        return _empty_video_search_context()

    def get_view_generation(self) -> int:
        return 0

    def close_database(self) -> None:
        self._has_database = False
        self._database_name = ""

    def close_app(self) -> None:
        pass

    def rename_database(self, new_name: str) -> None:
        self._database_name = new_name

    def set_database_folders(self, folders) -> None:
        self._database_folders = list(folders)

    def set_notification_handler(self, handler):
        self._notification_handler = handler

    def clear_notification_handler(self):
        self._notification_handler = None

    def delete_database_by_name(self, name: str) -> None:
        if name in self._database_names:
            self._database_names.remove(name)

    def open_database(self, name, update=True) -> None:
        self._has_database = True
        self._database_name = name

    def update_database(self) -> None:
        pass

    def find_similar_videos(self) -> None:
        pass

    def find_similar_videos_reencoded(self) -> None:
        pass

    def move_video_file(self, video_id: int, directory: str) -> None:
        self.moved.append((video_id, directory))

    def playlist(self) -> str:
        return ""

    # Simulate opening a database for tests
    def _simulate_open(self, name="test_db"):
        self._has_database = True
        self._database_name = name
        self._database_folder = f"/databases/{name}"
        self._database_folders = ["/videos"]


@pytest.fixture
def main_window(qtbot, monkeypatch):
    """Create a MainWindow with mocked AppContext."""
    monkeypatch.setattr(mw_module, "AppContext", QMockAppContext)

    window = MainWindow()
    # Disable closeEvent to prevent QMessageBox blocking during teardown
    window.closeEvent = lambda event: event.accept()
    qtbot.addWidget(window)
    return window


# =============================================================================
# Page navigation
# =============================================================================


class TestPageNavigation:
    """Tests for page navigation methods."""

    def test_initial_page_is_databases(self, main_window):
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES

    def test_show_databases_page(self, main_window):
        main_window.show_databases_page()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES
        assert "Databases" in main_window.windowTitle()

    def test_show_videos_page_without_database_goes_to_databases(self, main_window):
        main_window.show_videos_page()
        # No database open => falls back to databases page
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES

    def test_show_videos_page_with_database(self, main_window):
        main_window.ctx._simulate_open("my_db")
        main_window.show_videos_page()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS
        assert "my_db" in main_window.windowTitle()

    def test_show_properties_page_without_database_goes_to_databases(self, main_window):
        main_window.show_properties_page()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES

    def test_show_properties_page_with_database(self, main_window):
        main_window.ctx._simulate_open("my_db")
        main_window.show_properties_page()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_PROPERTIES
        assert "Properties" in main_window.windowTitle()
        assert "my_db" in main_window.windowTitle()

    def test_page_radio_switches_to_videos(self, main_window):
        main_window.ctx._simulate_open()
        main_window._on_page_radio_clicked(MainWindow.PAGE_VIDEOS)
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS

    def test_page_radio_switches_to_properties(self, main_window):
        main_window.ctx._simulate_open()
        main_window._on_page_radio_clicked(MainWindow.PAGE_PROPERTIES)
        assert main_window.stack.currentIndex() == MainWindow.PAGE_PROPERTIES


# =============================================================================
# Menu state
# =============================================================================


class TestMenuState:
    """Tests for menu enable/disable based on application state."""

    def test_database_actions_disabled_without_database(self, main_window):
        main_window._update_menu_state()
        assert main_window.database_menu.isEnabled()
        assert not main_window._action_rename_db.isEnabled()
        assert not main_window._action_close_db.isEnabled()
        assert not main_window._action_session_log.isEnabled()

    def test_options_menu_reachable_without_database(self, main_window):
        # The Language submenu is app-global, so Options stays enabled even with
        # no database open; only its database-specific children are disabled.
        main_window._update_menu_state()
        assert main_window.options_menu.isEnabled()
        assert main_window.language_menu.isEnabled()
        assert not main_window._action_confirm_not_found.isEnabled()
        assert not main_window.page_size_menu.isEnabled()

    def test_options_menu_disabled_during_process(self, main_window):
        # Language must NOT be switchable while a ProcessPage is up (it has no
        # retranslateUi), so the whole Options menu is disabled during a process.
        main_window._process_page = object()  # simulate an in-flight process
        try:
            main_window._update_menu_state()
            assert not main_window.options_menu.isEnabled()
        finally:
            main_window._process_page = None

    def test_database_actions_enabled_with_database(self, main_window):
        main_window.ctx._simulate_open()
        main_window._update_menu_state()
        assert main_window._action_rename_db.isEnabled()
        assert main_window._action_close_db.isEnabled()
        assert main_window._action_session_log.isEnabled()

    def test_view_menu_disabled_without_database(self, main_window):
        main_window._update_menu_state()
        assert not main_window.view_menu.isEnabled()

    def test_view_menu_enabled_on_videos_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()
        assert main_window.view_menu.isEnabled()

    def test_view_menu_disabled_on_properties_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_properties_page()
        assert not main_window.view_menu.isEnabled()

    def test_page_selector_hidden_without_database(self, main_window):
        main_window._update_menu_state()
        assert not main_window._page_selector.isVisible()

    def test_page_selector_visible_with_database(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()
        # isVisible() depends on parent visibility (window not shown in offscreen),
        # so check the explicit visibility flag instead.
        assert not main_window._page_selector.isHidden()

    def test_radio_synced_on_videos_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()
        assert main_window._radio_videos.isChecked()

    def test_radio_synced_on_properties_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_properties_page()
        assert main_window._radio_properties.isChecked()


# =============================================================================
# Session logging
# =============================================================================


class TestSessionLogging:
    """Tests for session logging."""

    def test_session_log_starts_with_header(self, main_window):
        assert len(main_window._session_log) >= 3
        assert "Session started" in main_window._session_log[1]

    def test_log_message_appends_entry(self, main_window):
        count_before = len(main_window._session_log)
        main_window._log_message("test message")
        assert len(main_window._session_log) == count_before + 1
        assert "test message" in main_window._session_log[-1]

    def test_log_message_has_timestamp(self, main_window):
        main_window._log_message("timestamped")
        entry = main_window._session_log[-1]
        # Format: [YYYY-MM-DD HH:MM:SS] message
        assert entry.startswith("[")
        assert "]" in entry

    def test_session_log_dialog_creation(self, qtbot, main_window):
        dialog = SessionLogDialog(main_window._session_log, main_window)
        qtbot.addWidget(dialog)
        assert "Session Log" in dialog.windowTitle()
        assert dialog.text_edit.toPlainText() != ""


# =============================================================================
# State change handling
# =============================================================================


class TestStateChangeHandling:
    """Tests for _on_state_changed refreshing the active page."""

    def test_state_changed_on_databases_page(self, main_window):
        """State change on databases page should not crash."""
        main_window.show_databases_page()
        main_window._on_state_changed()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES

    def test_state_changed_on_videos_page(self, main_window):
        """State change on videos page should refresh it."""
        main_window.ctx._simulate_open()
        main_window.show_videos_page()
        main_window._on_state_changed()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS

    def test_state_changed_on_properties_page(self, main_window):
        """State change on properties page should refresh it."""
        main_window.ctx._simulate_open()
        main_window.show_properties_page()
        main_window._on_state_changed()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_PROPERTIES


# =============================================================================
# Process page management
# =============================================================================


class TestProcessPage:
    """Tests for process page lifecycle."""

    def test_run_process_creates_process_page(self, main_window):
        main_window._run_process(
            title="Test Operation", operation=lambda: None, on_end=lambda end: None
        )
        assert main_window._process_page is not None
        assert "Test Operation" in main_window.windowTitle()

    def test_run_process_guard_prevents_concurrent(self, main_window):
        main_window._run_process(
            title="First", operation=lambda: None, on_end=lambda end: None
        )
        first_page = main_window._process_page

        main_window._run_process(
            title="Second", operation=lambda: None, on_end=lambda end: None
        )
        # Guard should prevent second process
        assert main_window._process_page is first_page

    def test_cleanup_process_page(self, main_window):
        main_window._run_process(
            title="Test", operation=lambda: None, on_end=lambda end: None
        )
        assert main_window._process_page is not None

        main_window._cleanup_process_page()
        assert main_window._process_page is None

    def test_cleanup_when_no_process_page(self, main_window):
        """Cleanup when no process page should not crash."""
        main_window._cleanup_process_page()
        assert main_window._process_page is None


class TestProcessDialog:
    """Tests for the modal process lifecycle (_run_process_modal)."""

    def test_run_process_modal_creates_dialog_over_current_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()

        main_window._run_process_modal(
            title="Moving Video", operation=lambda: None, on_end=lambda end: None
        )

        dialog = main_window._process_dialog
        assert dialog is not None
        assert dialog.isModal()
        assert main_window._process_page is dialog.page
        # The page below stays displayed, and the process page is not stacked
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS
        assert main_window.stack.indexOf(dialog.page) == -1

    def test_run_process_modal_routes_notifications(self, main_window):
        main_window._run_process_modal(
            title="Moving Video", operation=lambda: None, on_end=lambda end: None
        )
        assert main_window.ctx._notification_handler is main_window._process_page

    def test_run_process_modal_guard_prevents_concurrent(self, main_window):
        main_window._run_process_modal(
            title="First", operation=lambda: None, on_end=lambda end: None
        )
        first_dialog = main_window._process_dialog

        main_window._run_process_modal(
            title="Second", operation=lambda: None, on_end=lambda end: None
        )
        assert main_window._process_dialog is first_dialog

    def test_continue_ends_process_and_refreshes_page(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()
        main_window._run_process_modal(
            title="Moving Video",
            operation=lambda: None,
            on_end=main_window._on_videos_operation_end,
        )
        dialog = main_window._process_dialog

        dialog.page.on_notification(End("Done"))
        dialog.page.btn_continue.click()

        assert main_window._process_dialog is None
        assert main_window._process_page is None
        assert main_window.ctx._notification_handler is None
        assert not dialog.isVisible()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS

    def test_close_ignored_while_running(self, main_window):
        ended = []
        main_window._run_process_modal(
            title="Moving Video",
            operation=lambda: None,
            on_end=lambda end: ended.append(end),
        )
        dialog = main_window._process_dialog

        dialog.close()
        assert main_window._process_dialog is dialog
        assert dialog.isVisible()

        # Escape key must not close it either
        dialog.reject()
        assert main_window._process_dialog is dialog
        assert ended == []

    def test_failed_operation_start_closes_dialog(self, main_window):
        def boom():
            raise RuntimeError("cannot start")

        with pytest.raises(RuntimeError):
            main_window._run_process_modal(
                title="Moving Video", operation=boom, on_end=lambda end: None
            )

        assert main_window._process_dialog is None
        assert main_window._process_page is None
        assert main_window.ctx._notification_handler is None

    def test_close_after_end_acts_as_continue(self, main_window):
        ended = []
        main_window._run_process_modal(
            title="Moving Video",
            operation=lambda: None,
            on_end=lambda end: ended.append(end),
        )
        dialog = main_window._process_dialog

        dialog.page.on_notification(End("Done"))
        dialog.close()

        assert len(ended) == 1
        main_window._cleanup_process_page()

    def test_move_video_uses_modal_process(self, main_window):
        main_window.ctx._simulate_open()
        main_window.show_videos_page()

        main_window._on_move_video(1, "/some/folder")

        assert main_window._process_dialog is not None
        assert main_window.ctx.moved == [(1, "/some/folder")]
        assert main_window.stack.currentIndex() == MainWindow.PAGE_VIDEOS


# =============================================================================
# Status bar
# =============================================================================


class TestStatusBar:
    """Tests for status bar behavior."""

    def test_initial_status_message(self, main_window):
        assert main_window.status_bar.currentMessage() == "Ready"

    def test_status_message_from_page(self, main_window):
        main_window._on_status_message("Videos loaded: 42")
        assert "Videos loaded: 42" in main_window.status_bar.currentMessage()

    def test_status_message_logged(self, main_window):
        count_before = len(main_window._session_log)
        main_window._on_status_message("logged message")
        assert len(main_window._session_log) == count_before + 1

    def test_click_on_status_bar_clears_message(self, main_window):
        main_window.status_bar.showMessage("temporary")
        # Simulate mouse click via eventFilter
        event = QEvent(QEvent.Type.MouseButtonPress)
        result = main_window.eventFilter(main_window.status_bar, event)
        assert result is True
        assert main_window.status_bar.currentMessage() == ""

    def test_event_filter_ignores_other_objects(self, main_window):
        event = QEvent(QEvent.Type.MouseButtonPress)
        result = main_window.eventFilter(QObject(), event)
        assert result is False


# =============================================================================
# Options menu actions
# =============================================================================


class TestOptionsMenu:
    """Tests for options menu actions."""

    def test_confirm_not_found_setting(self, main_window):
        assert main_window.videos_page.confirm_not_found_deletion is True
        main_window._on_confirm_not_found_changed(False)
        assert main_window.videos_page.confirm_not_found_deletion is False
        main_window._on_confirm_not_found_changed(True)
        assert main_window.videos_page.confirm_not_found_deletion is True

    def test_toggle_show_only_selected(self, main_window):
        main_window.videos_page._toggle_show_only_selected(True)
        assert main_window.videos_page._show_only_selected
        main_window.videos_page._toggle_show_only_selected(False)
        assert not main_window.videos_page._show_only_selected

    def test_language_menu(self, main_window):
        actions = main_window.language_menu.actions()
        by_code = {a.data(): a for a in actions}
        assert set(by_code) == {"en", "fr"}
        assert by_code["en"].text() == "English"
        assert by_code["fr"].text() == "français"
        # Exclusive group, current language (en) checked.
        assert main_window._language_group.isExclusive()
        assert [a.data() for a in actions if a.isChecked()] == ["en"]

    def test_language_action_switches(self, main_window):
        # _on_language_action no longer shows a "restart" dialog: the switch is
        # applied live, so it simply forwards the code to the context.
        switched = []
        main_window.ctx.set_language = lambda code: switched.append(code)
        action = next(
            a for a in main_window.language_menu.actions() if a.data() == "fr"
        )
        main_window._on_language_action(action)
        assert switched == ["fr"]

    def test_retranslate_on_language_change(self, main_window):
        """Static chrome of MainWindow AND every page retranslates live when a
        LanguageChange is delivered (as installTranslator does at runtime),
        without rebuilding anything — so no UI state is lost."""
        w = main_window
        receivers = [
            w,
            w.databases_page,
            w.videos_page,
            w.properties_page,
            w.files_page,
        ]

        def switch(code):
            language.set_language(code)
            for widget in receivers:
                QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))

        # (accessor, English key): after a switch the widget text must equal
        # say(key) in the current language, i.e. retranslateUi() has run.
        probes = [
            (lambda: w.database_menu.title(), "&Database"),
            (lambda: w.help_menu.title(), "&Help"),
            (lambda: w._radio_videos.text(), "Videos"),
            (lambda: w.databases_page._title_label.text(), "Existing Databases"),
            (lambda: w.videos_page._grouping_label.text(), "Grouping"),
            (lambda: w.videos_page._selection_header_label.text(), "Selection"),
            (
                lambda: w.properties_page._new_property_group.title(),
                "Create New Property",
            ),
            (lambda: w.files_page._scan_btn.text(), "Scan folders"),
            (
                lambda: w.files_page._files_model.headerData(
                    0, Qt.Orientation.Horizontal
                ),
                "Path",
            ),
        ]

        for code in ("en", "fr", "en"):
            switch(code)
            for accessor, key in probes:
                assert accessor() == say(key), f"[{code}] {key!r}: {accessor()!r}"

        # Guard against vacuously-true asserts: FR must differ from EN broadly.
        switch("en")
        en_vals = [accessor() for accessor, _ in probes]
        switch("fr")
        fr_vals = [accessor() for accessor, _ in probes]
        assert sum(e != f for e, f in zip(en_vals, fr_vals)) >= 5


# =============================================================================
# Database menu actions
# =============================================================================


class TestDatabaseMenuActions:
    """Tests for database menu actions."""

    def test_rename_database_no_database(self, main_window):
        """Rename with no database should do nothing."""
        main_window._on_rename_database()
        # Should not crash

    def test_rename_database_success(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("old_name")
        # Renaming happens from the videos page (that is where the DB name shows
        # in the window title); the title must follow the new name.
        main_window.show_videos_page()

        monkeypatch.setattr(
            "pysaurus.interface.kyuti.main_window.RenameDialog.get_name",
            lambda **kwargs: "new_name",
        )

        main_window._on_rename_database()
        assert main_window.ctx.get_database_name() == "new_name"
        assert "new_name" in main_window.windowTitle()

    def test_rename_database_cancelled(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("old_name")

        monkeypatch.setattr(
            "pysaurus.interface.kyuti.main_window.RenameDialog.get_name",
            lambda **kwargs: None,
        )

        main_window._on_rename_database()
        assert main_window.ctx.get_database_name() == "old_name"

    def test_close_database_confirmed(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("my_db")

        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes
        )

        main_window._on_close_database()
        assert not main_window.ctx.has_database()
        assert main_window.stack.currentIndex() == MainWindow.PAGE_DATABASES

    def test_close_database_cancelled(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("my_db")

        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.No
        )

        main_window._on_close_database()
        assert main_window.ctx.has_database()

    def test_edit_folders_no_database(self, main_window):
        """Edit folders with no database should do nothing."""
        main_window._on_edit_folders()

    def test_database_settings_no_database(self, main_window):
        main_window._on_database_settings()

    def test_database_settings_saved(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("my_db")
        chosen = DatabaseSettings(generalize_title_property="identifier")
        monkeypatch.setattr(
            mw_module.DatabaseSettingsDialog, "edit_settings", lambda **kw: chosen
        )
        main_window._on_database_settings()
        assert main_window.ctx.get_database_settings() == chosen

    def test_database_settings_cancelled(self, main_window, monkeypatch):
        main_window.ctx._simulate_open("my_db")
        monkeypatch.setattr(
            mw_module.DatabaseSettingsDialog, "edit_settings", lambda **kw: None
        )
        main_window._on_database_settings()
        assert main_window.ctx.get_database_settings() == DatabaseSettings()


# =============================================================================
# Saved searches submenu
# =============================================================================


class TestSavedSearchesMenu:
    def _fill(self, main_window, searches, current=None):
        main_window.ctx._simulate_open("my_db")
        # The View menu, hence its Edit entry, only lives on the videos page.
        main_window.show_videos_page()
        main_window.ctx._saved_searches = searches
        main_window.ctx._source_expression = current
        main_window._fill_saved_searches_menu()
        return main_window.saved_searches_menu.actions()

    def test_lists_searches_and_checks_the_active_one(self, main_window):
        actions = self._fill(
            main_window,
            [SavedSearch("width > 100", "wide"), SavedSearch("height > 100")],
            current="height > 100",
        )
        assert [a.text() for a in actions[:2]] == ["wide", "height > 100"]
        assert [a.isChecked() for a in actions[:2]] == [False, True]
        assert actions[0].toolTip() == "wide: width > 100"
        assert actions[1].toolTip() == "height > 100"
        assert actions[2].isSeparator()
        assert actions[3].text() == "Edit Source E&xpression..."

    def test_without_searches_shows_a_disabled_entry(self, main_window):
        actions = self._fill(main_window, [])
        assert actions[0].text() == "(no saved search)"
        assert not actions[0].isEnabled()
        assert actions[-1].text() == "Edit Source E&xpression..."

    def test_triggering_an_entry_applies_it_from_the_first_page(self, main_window):
        actions = self._fill(main_window, [SavedSearch("width > 100", "wide")])
        main_window.videos_page.page_number = 3
        actions[0].trigger()
        assert main_window.ctx.get_source_expression() == "width > 100"
        assert main_window.videos_page.page_number == 0

    def test_edit_opens_the_sources_dialog_on_the_advanced_tab(
        self, main_window, monkeypatch
    ):
        tabs = []
        monkeypatch.setattr(
            main_window.videos_page,
            "_open_sources_dialog",
            lambda start_tab=0: tabs.append(start_tab),
        )
        actions = self._fill(main_window, [])
        actions[-1].trigger()
        assert tabs == [1]


# =============================================================================
# Close event
# =============================================================================


class TestCloseEvent:
    """Tests for window close event (uses real closeEvent, not the fixture stub)."""

    def test_close_rejected(self, main_window, monkeypatch):
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.No
        )

        event = QCloseEvent()
        MainWindow.closeEvent(main_window, event)
        assert not event.isAccepted()

    def test_close_accepted(self, main_window, monkeypatch):
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes
        )

        event = QCloseEvent()
        MainWindow.closeEvent(main_window, event)
        assert event.isAccepted()


# =============================================================================
# Keyboard shortcuts
# =============================================================================


class TestKeyboardShortcuts:
    """The videos page actions carry the shortcuts; menus and the dialog
    reuse them."""

    def test_view_menu_reuses_the_page_actions(self, main_window):
        videos = main_window.videos_page
        actions = [a for a in main_window.view_menu.actions() if not a.isSeparator()]
        assert actions[0] is videos.action_random_video
        assert actions[2] is videos.action_playlist
        assert [a.text() for a in actions] == [
            "&Random Video",
            "Go to &Duration...",
            "&Generate Playlist",
            "&Saved Searches",
        ]
        assert actions[0].text() == "&Random Video"
        assert actions[0].shortcut().toString() == "Ctrl+O"

    def test_page_actions_follow_the_page(self, main_window):
        action = main_window.videos_page.action_random_video
        assert not action.isEnabled()
        main_window.ctx._simulate_open("my_db")
        main_window.show_videos_page()
        assert action.isEnabled()
        main_window.show_properties_page()
        assert not action.isEnabled()

    def test_dialog_lists_every_page_action(self, qtbot, main_window):
        videos = main_window.videos_page
        groups = main_window._shortcut_groups()
        listed = [action for _, actions in groups for action in actions]
        page_actions = listed[: len(videos._actions)]
        assert all(a is b for a, b in zip(page_actions, videos._actions, strict=True))

        dialog = KeyboardShortcutsDialog(groups, main_window)
        qtbot.addWidget(dialog)
        tree = dialog.tree
        rows = [
            (group.child(j).text(0), group.child(j).text(1))
            for group in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
            for j in range(group.childCount())
        ]
        assert len(rows) == len(listed)
        assert ("Random Video", "Ctrl+O") in rows
        assert all(shortcut for _, shortcut in rows)

    def test_help_menu_opens_the_dialog(self, main_window, monkeypatch):
        opened = []
        monkeypatch.setattr(
            KeyboardShortcutsDialog,
            "exec",
            lambda dialog: opened.append(dialog.tree.topLevelItemCount()),
        )
        main_window._action_shortcuts.trigger()
        assert opened == [len(main_window._shortcut_groups())]

    def test_database_menu_shortcuts_are_listed_too(self, main_window):
        assert main_window._action_update_db.shortcut().toString() == "Ctrl+U"
        assert main_window._action_close_db.shortcut().toString() == "Ctrl+W"
        assert main_window._action_quit.shortcut().toString() == "Ctrl+Q"
        groups = dict(main_window._shortcut_groups())
        assert groups["Database"] == [
            main_window._action_update_db,
            main_window._action_close_db,
            main_window._action_quit,
        ]
