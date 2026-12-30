"""Videos page — video cards + filters sidebar.

Covers display + pagination, the filters sidebar (Sources, Search, Sorting,
Grouping, Groups panel, classifier), multi-selection, and per-video / batch
actions.
"""

from __future__ import annotations

import pyperclip
import videre
from videre.widgets.widget import Widget

from pysaurus.core.classes import Selector
from pysaurus.core.constants import VIDEO_DEFAULT_PAGE_NUMBER, VIDEO_DEFAULT_SORTING
from pysaurus.interface.common.common import FIELD_MAP, format_group_value
from pysaurus.interface.videroid import theme
from pysaurus.interface.videroid.dialogs.batch_edit_property_dialog import (
    BatchEditPropertyDialog,
)
from pysaurus.interface.videroid.dialogs.grouping_dialog import GroupingDialog
from pysaurus.interface.videroid.dialogs.sorting_dialog import SortingDialog
from pysaurus.interface.videroid.dialogs.sources_dialog import SourcesDialog
from pysaurus.interface.videroid.dialogs.video_properties_dialog import (
    VideoPropertiesDialog,
)
from pysaurus.interface.videroid.pages.base_page import Page
from pysaurus.interface.videroid.widgets.video_card import VideoCard, _thumbnail
from pysaurus.video.video_constants import SIMILARITY_FIELDS
from pysaurus.video.video_sorting import VideoSorting


class VideosPage(Page):
    title = "Videos"

    def __init__(self, app):
        super().__init__(app)
        # Default 20, matching kyuti (the core VIDEO_DEFAULT_PAGE_SIZE is the max, 100).
        self._page_size = 20
        self._page_number = VIDEO_DEFAULT_PAGE_NUMBER
        # Options-menu flag, driven by the app shell like page_size. Public to
        # match kyuti (videos_page.confirm_not_found_deletion). When disabled,
        # deleting a "not found" entry (file gone from disk) skips confirmation.
        self.confirm_not_found_deletion = True
        self._context = None
        # Selection (phase 5b): persists across reloads/pages until cleared.
        self._selector = Selector(False, set())
        self._known_view_generation = 0  # Last ViewContext.generation seen
        self._view_count = 0
        self._show_only_selected = False
        self._selection_label = videre.Text("no selection", italic=True)
        self._selection_menu = None
        # Content widgets.
        self._status = videre.Text("")
        self._cards = videre.Column([], space=0)
        self._page_label = videre.Text("")
        # Sidebar widgets.
        self._sources_display = videre.Text("All readable")
        self._search_input = videre.TextInput()
        self._search_status = videre.Text("(no search)", italic=True)
        self._sorting_display = videre.Text("")
        self._grouping_display = videre.Text("No grouping")
        # Holds the "Confirm all unique moves" button while grouped by move_id.
        self._confirm_moves_holder = videre.Container()
        self._groups_column = videre.Column([], space=2)
        self._group_nav_label = videre.Text("")
        self._add_classifier_holder = videre.Container()
        self._classifier_column = videre.Column([], space=2)
        # Section + sidebar containers (built once in build()).
        self._sidebar_column = videre.Column([], space=8)
        self._sec_sources = None
        self._sec_search = None
        self._sec_sorting = None
        self._sec_grouping = None
        self._sec_groups = None
        self._sec_classifier = None
        self._sec_selection = None

    # --- build --------------------------------------------------------------

    def build(self) -> Widget:
        self._sec_sources = self._sources_section()
        self._sec_search = self._search_section()
        self._sec_sorting = self._sorting_section()
        self._sec_grouping = self._grouping_section()
        self._sec_groups = self._groups_section()
        self._sec_classifier = self._classifier_section()
        self._sec_selection = self._selection_section()
        sidebar = videre.Container(
            videre.ScrollView(self._sidebar_column, wrap_horizontal=True),
            width=240,
            border=videre.Border.all(1, videre.Colors.lightgray),
            padding=videre.Padding.all(6),
        )
        self._btn_first = videre.Button("<<", on_click=self._first)
        self._btn_prev = videre.Button("<", on_click=self._prev)
        self._btn_next = videre.Button(">", on_click=self._next)
        self._btn_last = videre.Button(">>", on_click=self._last)
        pagination = videre.Row(
            [
                self._btn_first,
                self._btn_prev,
                self._page_label,
                self._btn_next,
                self._btn_last,
            ],
            space=5,
            vertical_alignment=videre.Alignment.CENTER,
        )
        content = videre.Column(
            [
                videre.Container(self._status, padding=videre.Padding.all(4)),
                videre.ScrollView(self._cards, wrap_horizontal=True, weight=1),
                videre.Container(
                    pagination,
                    horizontal_alignment=videre.Alignment.CENTER,
                    padding=videre.Padding.all(4),
                ),
            ],
            weight=1,
        )
        widget = videre.Row([sidebar, content], space=6)
        self._reload()
        return widget

    def _section(self, title: str, header_buttons, body) -> videre.Container:
        return videre.Container(
            videre.Column(
                [
                    videre.Row(
                        [videre.Text(title, strong=True, weight=1), *header_buttons],
                        space=2,
                        vertical_alignment=videre.Alignment.CENTER,
                    ),
                    body,
                ],
                space=4,
            ),
            border=videre.Border.all(1, videre.Colors.lightgray),
            padding=videre.Padding.all(6),
        )

    @staticmethod
    def _centered(widget: Widget) -> Widget:
        """Center a section's info text (kyuti centers sources/grouping/sorting info)."""
        return videre.Container(widget, horizontal_alignment=videre.Alignment.CENTER)

    @staticmethod
    def _with_section_backgrounds(
        sections: list[videre.Container | None],
    ) -> list[videre.Container]:
        """Alternate the section backgrounds (kyuti color_light/lighter zebra).

        Applied at populate time, by visual position, so the stripes stay
        consistent as sections appear/disappear (Groups/Classifier). Sections
        are only ever passed here after `build()` has populated them all.
        """
        result: list[videre.Container] = []
        for index, section in enumerate(sections):
            assert section is not None
            section.background_color = (
                theme.SECTION_BG_A if index % 2 == 0 else theme.SECTION_BG_B
            )
            result.append(section)
        return result

    def _sources_section(self) -> videre.Container:
        return self._section(
            "Sources",
            [
                videre.Button("⚙", on_click=self._open_sources),
                videre.Button("✕", on_click=self._clear_sources),
            ],
            self._centered(self._sources_display),
        )

    def _search_section(self) -> videre.Container:
        return self._section(
            "Search",
            [videre.Button("✕", on_click=self._clear_search)],
            videre.Column(
                [
                    self._search_input,
                    videre.Row(
                        [
                            videre.Button("AND", data="and", on_click=self._on_mode),
                            videre.Button("OR", data="or", on_click=self._on_mode),
                            videre.Button(
                                "Exact", data="exact", on_click=self._on_mode
                            ),
                            videre.Button("ID", data="id", on_click=self._on_mode),
                        ],
                        space=2,
                    ),
                    self._search_status,
                ],
                space=4,
            ),
        )

    def _sorting_section(self) -> videre.Container:
        return self._section(
            "Sorting",
            [
                videre.Button("⚙", on_click=self._open_sorting),
                videre.Button("✕", on_click=self._clear_sorting),
            ],
            self._centered(self._sorting_display),
        )

    def _grouping_section(self) -> videre.Container:
        return self._section(
            "Grouping",
            [
                videre.Button("⚙", on_click=self._open_grouping),
                videre.Button("✕", on_click=self._clear_grouping),
            ],
            videre.Column(
                [self._centered(self._grouping_display), self._confirm_moves_holder],
                space=4,
            ),
        )

    def _groups_section(self) -> videre.Container:
        self._btn_group_first = videre.Button("|<", on_click=self._group_first)
        self._btn_group_prev = videre.Button("<", on_click=self._group_prev)
        self._btn_group_next = videre.Button(">", on_click=self._group_next)
        self._btn_group_last = videre.Button(">|", on_click=self._group_last)
        nav = videre.Row(
            [
                self._btn_group_first,
                self._btn_group_prev,
                self._group_nav_label,
                self._btn_group_next,
                self._btn_group_last,
            ],
            space=2,
            vertical_alignment=videre.Alignment.CENTER,
        )
        body = videre.Column(
            [
                nav,
                videre.Container(
                    videre.ScrollView(self._groups_column, wrap_horizontal=True),
                    height=220,
                    border=videre.Border.all(1, videre.Colors.lightgray),
                    padding=videre.Padding.all(4),
                ),
                self._add_classifier_holder,
            ],
            space=4,
        )
        return self._section("Groups", [], body)

    def _classifier_section(self) -> videre.Container:
        body = videre.Column(
            [
                self._classifier_column,
                videre.Row(
                    [
                        videre.Button("Reverse", on_click=self._classifier_reverse),
                        videre.Button("Concat…", on_click=self._classifier_concatenate),
                    ],
                    space=4,
                ),
            ],
            space=4,
        )
        return self._section("Classifier path", [], body)

    def _selection_section(self) -> videre.Container:
        self._selection_menu = videre.ContextButton("⚙", actions=[], square=True)
        self._btn_clear_selection = videre.Button("✕", on_click=self._clear_selection)
        return self._section(
            "Selection",
            [self._selection_menu, self._btn_clear_selection],
            videre.Column(
                [
                    self._selection_label,
                    videre.Row(
                        [
                            videre.Button("Page", on_click=self._select_page),
                            videre.Button("All", on_click=self._select_all_in_view),
                        ],
                        space=4,
                    ),
                ],
                space=4,
            ),
        )

    def on_show(self) -> None:
        self._page_number = VIDEO_DEFAULT_PAGE_NUMBER
        self._reload()

    # --- public API (driven by the app shell) -------------------------------

    @property
    def page_size(self) -> int:
        return self._page_size

    @page_size.setter
    def page_size(self, size: int) -> None:
        # The setter owns the "resize => reset to page 0 + reload" rule, so the
        # app shell doesn't have to know it.
        self._page_size = size
        self._reset_and_reload()

    def refresh(self) -> None:
        """Reload the current view (used by the View > Refresh menu)."""
        self._reload()

    # --- data ---------------------------------------------------------------

    def _reload(self) -> None:
        # A filter change (sources/search/grouping/group/classifier) since the
        # last reload invalidates any active selection - it may no longer
        # refer to the same videos. Sorting alone does not bump the generation.
        # Deselect directly (not via _clear_selection, which itself reloads -
        # we are already reloading, and that would recurse).
        if (
            self.context.has_database()
            and self.context.get_view_generation() != self._known_view_generation
        ):
            self._reset_selection_state()
        selector = self._selector if self._show_only_selected else None
        self._context = self.context.get_videos(
            self._page_size, self._page_number, selector
        )
        ctx = self._context
        if ctx is None:
            self._cards.controls = [videre.Text("No database open.", italic=True)]
            self._status.text = ""
            self._page_label.text = ""
            self._set_pagination(0, 0)
            self._sidebar_column.controls = self._with_section_backgrounds(
                [
                    self._sec_sources,
                    self._sec_search,
                    self._sec_sorting,
                    self._sec_grouping,
                ]
            )
            return
        # Same view parameters, but data writes can still remove videos from
        # the view (e.g. dropping the property value the view is grouped on),
        # leaving stale ids in the selection: stale includes would target
        # invisible videos, stale excludes would distort the count.
        if self._selector.has_marks():
            self._selector.restrict_to(set(self.context.get_all_view_ids()))
        self._cards.controls = [
            VideoCard(video, index, self, self._selector.contains(video.video_id))
            for index, video in enumerate(ctx.result)
        ] or [videre.Text("(no video on this page)", italic=True)]
        self._view_count = ctx.selection_count
        self._update_selection_counter()
        self._refresh_selection_menu()
        self._status.text = (
            f"{ctx.selection_count} videos | "
            f"{ctx.selection_file_size} | {ctx.selection_duration}"
        )
        self._page_label.text = f"Page {ctx.page_number + 1} / {ctx.nb_pages or 1}"
        self._set_pagination(ctx.page_number, ctx.nb_pages or 1)
        self._update_sources(ctx)
        self._update_search(ctx)
        self._update_sorting(ctx)
        self._update_grouping(ctx)

        sections = [
            self._sec_sources,
            self._sec_search,
            self._sec_sorting,
            self._sec_grouping,
            self._sec_selection,
        ]
        if ctx.grouping is not None and ctx.grouping.field is not None:
            self._populate_groups(ctx)
            sections.append(self._sec_groups)
        if ctx.classifier:
            self._populate_classifier(ctx)
            sections.append(self._sec_classifier)
        self._sidebar_column.controls = self._with_section_backgrounds(sections)

        # Record the generation as of this reload (after any internal mutation
        # above, e.g. auto-selecting the first group) so the next reload only
        # resets the selection on a genuinely new filter change.
        self._known_view_generation = self.context.get_view_generation()

    def _update_search(self, ctx) -> None:
        search = ctx.search
        if search is not None and getattr(search, "text", ""):
            self._search_status.text = f"'{search.text}' ({search.cond})"
        else:
            self._search_status.text = "(no search)"

    def _update_sources(self, ctx) -> None:
        expr = self.context.get_source_expression()
        if expr:
            self._sources_display.text = f"expr: {expr}"
        elif list(ctx.sources) == [["readable"]]:
            self._sources_display.text = "All readable"
        else:
            self._sources_display.text = (
                " ; ".join("/".join(path) for path in ctx.sources) or "(none)"
            )

    def _update_sorting(self, ctx) -> None:
        parts = []
        for field, reverse in VideoSorting(ctx.sorting):
            info = FIELD_MAP.fields.get(field)
            parts.append(f"{info.title if info else field} {'▼' if reverse else '▲'}")
        self._sorting_display.text = ", ".join(parts) or "Default"

    def _update_grouping(self, ctx) -> None:
        # Own formatter, autonomous on purpose: a different display style from
        # pysaurus' pretty_grouping (which is also barely used elsewhere). Its
        # old crash on property fields has since been fixed in common.py.
        grouping = ctx.grouping
        # "Confirm all unique moves" only makes sense while grouped by move_id
        # (kyuti shows/hides the same button; green there = videre gap G19).
        grouped_by_moves = (
            grouping is not None
            and not grouping.is_property
            and grouping.field == "move_id"
        )
        self._confirm_moves_holder.control = (
            videre.Button(
                "Confirm all unique moves", on_click=self._confirm_unique_moves
            )
            if grouped_by_moves
            else None
        )
        if grouping is None or grouping.field is None:
            self._grouping_display.text = "No grouping"
            return
        if grouping.is_property:
            title = grouping.field
        else:
            info = FIELD_MAP.fields.get(grouping.field)
            title = info.title if info else grouping.field
        label = f"{title} {'▼' if grouping.reverse else '▲'}"
        if grouping.is_property:
            label = f"property: {label}"
        if grouping.sorting == "count":
            label = f"# {label}"
        elif grouping.sorting == "length":
            label = f"|| {label} ||"
        if grouping.allow_singletons:
            label = f"many {label}"
        self._grouping_display.text = label

    def _populate_groups(self, ctx) -> None:
        field = ctx.grouping.field
        stats = ctx.classifier_stats or []
        items = []
        for index, stat in enumerate(stats):
            label = f"{format_group_value(field, stat.value)} ({stat.count})"
            selected = index == (ctx.group_id or 0)
            items.append(
                videre.Div(
                    videre.Text(label, strong=selected, wrap=videre.TextWrap.WORD),
                    style={
                        "default": {
                            "background_color": theme.SELECTED_BG if selected else None
                        }
                    },
                    data=index,
                    on_click=self._on_group_click,
                )
            )
        self._groups_column.controls = items or [videre.Text("(no group)", italic=True)]
        current = (ctx.group_id or 0) + 1 if stats else 0
        self._group_nav_label.text = f"{current} / {len(stats)}"
        # Grey out group nav at the bounds (kyuti disables |< < / > >| there).
        gid = ctx.group_id or 0
        at_first = gid <= 0
        at_last = gid >= len(stats) - 1
        self._btn_group_first.disabled = at_first
        self._btn_group_prev.disabled = at_first
        self._btn_group_next.disabled = at_last
        self._btn_group_last.disabled = at_last

        is_multiple = False
        if ctx.grouping.is_property:
            is_multiple = (
                len(self.context.get_prop_types(name=field, multiple=True)) > 0
            )
        self._add_classifier_holder.control = (
            videre.Button("✙ Add to classifier", on_click=self._on_add_classifier)
            if is_multiple
            else None
        )

    def _populate_classifier(self, ctx) -> None:
        path = list(ctx.classifier)
        badges = []
        for index, value in enumerate(path):
            row = [videre.Text(str(value))]
            if index == len(path) - 1:
                row.append(videre.Button("✕", on_click=self._classifier_unstack))
            badges.append(
                videre.Container(
                    videre.Row(
                        row, space=2, vertical_alignment=videre.Alignment.CENTER
                    ),
                    background_color=theme.BADGE_BG,
                    padding=videre.Padding.axis(vertical=2, horizontal=6),
                )
            )
        self._classifier_column.controls = badges

    # --- search -------------------------------------------------------------

    def _on_mode(self, widget) -> None:
        # Clicking a mode with an empty field is a no-op (kyuti: `if query:`);
        # the ✕ button is the way to clear a search.
        value = self._search_input.value.strip()
        if not value:
            return
        self.context.set_search(value, widget.data)
        self._reset_and_reload()

    def _clear_search(self, widget) -> None:
        self._search_input.value = ""
        self.context.set_search("", "and")
        self._reset_and_reload()

    # --- sorting ------------------------------------------------------------

    def _open_sorting(self, widget) -> None:
        sorting = list(self._context.sorting) if self._context else []
        dialog = SortingDialog(sorting)
        self.app.window.set_fancybox(
            dialog,
            title="Set Sorting",
            buttons=[
                videre.FancyCloseButton(
                    "Apply", data=dialog, on_click=self._apply_sorting
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _apply_sorting(self, widget) -> None:
        self.context.set_sorting(widget.data.get_result())
        self._reset_and_reload()

    def _clear_sorting(self, widget) -> None:
        self.context.set_sorting(list(VIDEO_DEFAULT_SORTING))
        self._reset_and_reload()

    # --- sources ------------------------------------------------------------

    def _open_sources(self, widget) -> None:
        current = list(self._context.sources) if self._context else []
        dialog = SourcesDialog(current, self.context.get_source_expression())
        self.app.window.set_fancybox(
            dialog,
            title="Select Sources",
            buttons=[
                videre.FancyCloseButton(
                    "Apply", data=dialog, on_click=self._apply_sources
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _apply_sources(self, widget) -> None:
        dialog = widget.data
        if dialog.is_advanced():
            self.context.set_source_expression(dialog.get_expression())
        else:
            self.context.set_sources(dialog.get_sources())
        self._reset_and_reload()

    def _clear_sources(self, widget) -> None:
        self.context.set_sources([])
        self._reset_and_reload()

    # --- grouping -----------------------------------------------------------

    def _open_grouping(self, widget) -> None:
        property_names = [prop.name for prop in self.context.get_prop_types()]
        current = self._context.grouping if self._context else None
        dialog = GroupingDialog(property_names, current)
        self.app.window.set_fancybox(
            dialog,
            title="Set Grouping",
            buttons=[
                videre.FancyCloseButton(
                    "Apply", data=dialog, on_click=self._apply_grouping
                ),
                videre.FancyCloseButton("Clear", on_click=self._clear_grouping),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _apply_grouping(self, widget) -> None:
        result = widget.data.get_result()
        self.context.set_groups(
            result["field"],
            result["is_property"],
            result["sorting"],
            result["reverse"],
            result["allow_singletons"],
        )
        self._reset_and_reload()

    def _clear_grouping(self, widget) -> None:
        self.context.clear_groups()
        self._reset_and_reload()

    # --- groups & classifier ------------------------------------------------

    def _on_group_click(self, widget) -> None:
        self._select_group(widget.data)

    def _select_group(self, index: int) -> None:
        stats = self._context.classifier_stats if self._context else []
        if stats and 0 <= index < len(stats):
            self.context.set_group(index)
            self._reset_and_reload()

    def _group_first(self, widget) -> None:
        self._select_group(0)

    def _group_prev(self, widget) -> None:
        self._select_group((self._context.group_id or 0) - 1 if self._context else 0)

    def _group_next(self, widget) -> None:
        self._select_group((self._context.group_id or 0) + 1 if self._context else 0)

    def _group_last(self, widget) -> None:
        stats = self._context.classifier_stats if self._context else []
        self._select_group(len(stats) - 1)

    def _on_add_classifier(self, widget) -> None:
        if self._context:
            self.context.classifier_select_group(self._context.group_id or 0)
            self._reset_and_reload()

    def _classifier_unstack(self, widget) -> None:
        self.context.classifier_back()
        self._reset_and_reload()

    def _classifier_reverse(self, widget) -> None:
        self.context.classifier_reverse()
        self._reload()  # keep the current page (kyuti doesn't reset it)

    def _classifier_concatenate(self, widget) -> None:
        # Concatenate the classifier path into a single string property
        # (kyuti _on_classifier_concatenate): pick the target, then merge.
        if not self._context or not self._context.classifier:
            return
        string_props = [p for p in self.context.get_prop_types() if p.type == "str"]
        if not string_props:
            self.app.window.alert(
                "No string property available. Create one first to "
                "concatenate the path into.",
                "Concatenate path",
            )
            return
        dropdown = videre.Dropdown([p.name for p in string_props])
        self.app.window.set_fancybox(
            videre.Column(
                [videre.Text("Concatenate the classifier path into:"), dropdown],
                space=8,
            ),
            title="Concatenate path",
            buttons=[
                videre.FancyCloseButton(
                    "Concat", on_click=lambda w: self._do_concatenate(dropdown.selected)
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _do_concatenate(self, to_property) -> None:
        self.context.classifier_concatenate_path(to_property)
        self._reset_and_reload()

    def _confirm_unique_moves(self, widget) -> None:
        self.app.window.confirm(
            "This will automatically confirm all video moves that have only "
            "one possible destination. The metadata from missing videos will "
            "be transferred to the found files, and the missing entries will "
            "be deleted. Continue?",
            "Confirm All Unique Moves",
            on_confirm=self._do_confirm_unique_moves,
        )

    def _do_confirm_unique_moves(self) -> None:
        count = self.context.confirm_unique_moves()
        self._clear_selection()
        self.set_status(f"Confirmed {count} video move(s)")

    # --- selection (phase 5b) -----------------------------------------------

    def _update_selection_counter(self) -> None:
        count = self._selector.size_from(self._view_count)
        label = self._selection_label
        label.color = "#0078d4"  # kyuti accent blue
        self._btn_clear_selection.disabled = count == 0  # nothing to clear
        if count:
            label.text = f"{count} selected"
            label.strong, label.italic = True, False  # selected -> bold
        else:
            label.text = "no selection"
            label.strong, label.italic = False, True  # none -> italic

    def _purge_video_from_selection(self, video_id) -> None:
        """Drop a deleted video's ID from the selector (avoids a stale ghost entry)."""
        self._selector.exclude(video_id)
        self._update_selection_counter()

    def _on_card_check(self, checkbox) -> None:
        video_id = checkbox.data
        if checkbox.checked:
            self._selector.include(video_id)
        else:
            self._selector.exclude(video_id)
        self._update_selection_counter()

    def _select_page(self, widget) -> None:
        if self._context:
            for video in self._context.result:
                self._selector.include(video.video_id)
            self._reload()

    def _select_all_in_view(self, widget) -> None:
        self._selector.select_all()
        self._reload()

    def _reset_selection_state(self) -> None:
        """Deselect everything and turn off 'show only selected' (no reload -
        for use from within _reload() itself, which would otherwise recurse)."""
        self._selector.deselect_all()
        self._show_only_selected = False

    def _clear_selection(self, widget=None) -> None:
        was_show_only = self._show_only_selected
        self._reset_selection_state()
        if was_show_only:
            self._reset_and_reload()
        else:
            self._reload()

    def _selected_ids(self) -> set:
        """Selected video ids across the whole view. In 'All' (exclude) mode we
        enumerate every page of the view, not just the current one."""
        selection = self._selector.to_dict()
        if not selection["all"]:
            return set(selection["include"])
        return {
            vid
            for vid in self.context.get_all_view_ids()
            if self._selector.contains(vid)
        }

    def _refresh_selection_menu(self) -> None:
        if self._selection_menu is None:
            return
        check = "☑" if self._show_only_selected else "☐"

        def edit_handler(prop):
            def handler():
                self._edit_property_for_selection(prop)

            return handler

        actions = [
            (f"{check} Show only selected", self._toggle_show_only_selected),
            ("Toggle watched on selection", self._selection_toggle_watched),
            ("Delete selection from database", self._delete_selected),
        ]
        for prop in self.context.get_prop_types():
            actions.append((f"Edit property: {prop.name}", edit_handler(prop)))
        self._selection_menu.actions = actions

    def _toggle_show_only_selected(self) -> None:
        if (
            not self._show_only_selected
            and self._selector.size_from(self._view_count) == 0
        ):
            return
        self._show_only_selected = not self._show_only_selected
        self._reset_and_reload()

    def _selection_toggle_watched(self) -> None:
        ids = self._selected_ids()
        if ids:
            self.context.toggle_watched_many(ids)
            self._reload()

    def _delete_selected(self) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        self.app.window.confirm(
            f"Delete {len(ids)} video(s) from the database? "
            "(Files are NOT deleted from disk)",
            "Delete selection",
            on_confirm=lambda: self._do_delete_selected(ids),
        )

    def _do_delete_selected(self, ids) -> None:
        self.context.delete_video_entries(ids)
        self._clear_selection()
        self.set_status(f"{len(ids)} video(s) removed from database")

    def _edit_property_for_selection(self, prop) -> None:
        selector_dict = self._selector.to_dict()
        count = self._selector.size_from(self._view_count)
        values_and_counts = (
            self.context.call_on_view(selector_dict, "count_property_values", prop.name)
            or []
        )
        dialog = BatchEditPropertyDialog(prop, count, values_and_counts)
        prop_name = prop.name
        self.app.window.set_fancybox(
            dialog,
            title=f"Edit property: {prop_name}",
            buttons=[
                videre.FancyCloseButton(
                    "Apply",
                    on_click=lambda w: self._apply_batch_edit(
                        prop_name, selector_dict, dialog
                    ),
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _apply_batch_edit(self, prop_name, selector_dict, dialog) -> None:
        to_add, to_remove = dialog.get_changes()
        if to_add or to_remove:
            self.context.call_on_view(
                selector_dict, "edit_property_for_videos", prop_name, to_add, to_remove
            )
            self._reload()

    # --- video actions (phase 5a) -------------------------------------------

    def video_toggle_watched(self, video) -> None:
        self.context.toggle_watched(video.video_id)
        self._reload()

    def video_open(self, video) -> None:
        self.context.open_video(video.video_id)
        # Opening marks the video "watched"; videroid has no state_changed signal,
        # so reload to surface the Watched indicator (kyuti auto-refreshes here).
        self._reload()

    def video_open_vlc(self, video) -> None:
        self.context.open_from_server(video.video_id)

    def video_open_folder(self, video) -> None:
        self.context.open_containing_folder(video.video_id)

    def video_dismiss_similarity(self, video, field) -> None:
        # Mark as "no match" (reversible via Reset). The reload updates the card.
        self.context.dismiss_similarity(video.video_id, field)
        self._reload()

    def video_reset_similarity(self, video, field) -> None:
        self.context.reset_similarity(video.video_id, field)
        self._reload()

    def grouped_by_similarity(self) -> bool:
        """True while the view is grouped by a similarity field with several
        videos on the page — kyuti's condition for the Generalize-title items."""
        ctx = self._context
        if ctx is None or ctx.grouping is None or ctx.grouping.is_property:
            return False
        return ctx.grouping.field in SIMILARITY_FIELDS and len(ctx.result) > 1

    def video_generalize_title(self, video, title_field) -> None:
        # Copy this video's title into a property for every OTHER video of the
        # group (kyuti _generalize_title_to_property).
        ctx = self._context
        if ctx is None:
            return
        title_value = str(getattr(video, title_field, "") or "")
        if not title_value:
            self.app.window.alert("Title is empty.", "Generalize Title")
            return
        str_props = [
            p.name
            for p in self.context.get_prop_types()
            if p.type == "str" and not p.enumeration
        ]
        if not str_props:
            self.app.window.alert(
                "No string (non-enum) property available.", "Generalize Title"
            )
            return
        other_ids = [v.video_id for v in ctx.result if v.video_id != video.video_id]
        dropdown = videre.Dropdown(str_props)
        self.app.window.set_fancybox(
            videre.Column(
                [
                    videre.Text(
                        f"Copy '{title_value}' into property for "
                        f"{len(other_ids)} other video(s):",
                        wrap=videre.TextWrap.WORD,
                    ),
                    dropdown,
                ],
                space=8,
            ),
            title="Generalize Title",
            buttons=[
                videre.FancyCloseButton(
                    "OK",
                    on_click=lambda w: self._do_generalize(
                        other_ids, dropdown.selected, title_value
                    ),
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _do_generalize(self, other_ids, prop_name, title_value) -> None:
        self.context.add_property_value_for_videos(other_ids, prop_name, [title_value])
        self._reload()
        self.set_status(
            f'Property "{prop_name}" set to "{title_value}" '
            f"for {len(other_ids)} video(s)"
        )

    def video_properties(self, video) -> None:
        # Per-video properties dialog (kyuti VideoPropertiesDialog): edit every
        # custom property of this video + read-only metadata. OK applies the
        # diff; Cancel just closes (the global reset).
        dialog = VideoPropertiesDialog(video, self.context.get_prop_types())
        self.app.window.set_fancybox(
            dialog,
            title=f"Properties - {video.title}",
            buttons=[
                videre.FancyCloseButton(
                    "OK", on_click=lambda w: self._apply_video_properties(video, dialog)
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _apply_video_properties(self, video, dialog) -> None:
        changes = dialog.get_changes()
        if changes:
            self.context.set_video_properties(video.video_id, changes)
            self._reload()

    def video_confirm_move(self, video, dst_video_id, dst_filename) -> None:
        # Transfer the missing video's metadata onto the found destination file
        # and delete the missing entry (kyuti _confirm_move).
        self.app.window.confirm(
            f"Transfer metadata from missing video to:\n\n{dst_filename}\n\n"
            "The missing video entry will be deleted.",
            "Confirm Move",
            on_confirm=lambda: self._do_confirm_move(video.video_id, dst_video_id),
        )

    def _do_confirm_move(self, src_video_id, dst_video_id) -> None:
        self.context.confirm_move(src_video_id, dst_video_id)
        self._purge_video_from_selection(src_video_id)
        self._reload()
        self.set_status("Video move confirmed")

    def video_filter_property(self, name, value) -> None:
        # Card property-chip click: focus the view on that (property, value),
        # like kyuti's property_value_clicked -> focus_prop_val.
        self.context.focus_prop_val(name, value)
        self._reset_and_reload()

    def video_copy(self, video, field: str) -> None:
        pyperclip.copy(str(getattr(video, field)))

    def video_rename(self, video) -> None:
        entry = videre.TextInput(str(video.file_title))
        self.app.window.set_fancybox(
            videre.Column(
                [videre.Text(str(video.filename), wrap=videre.TextWrap.CHAR), entry],
                space=8,
            ),
            title="Rename video",
            buttons=[
                videre.FancyCloseButton(
                    "Rename", on_click=lambda w: self._do_rename(video, entry)
                ),
                videre.FancyCloseButton("Cancel"),
            ],
        )

    def _do_rename(self, video, entry) -> None:
        self.context.rename_video(video.video_id, entry.value)
        self._reload()

    def video_move(self, video) -> None:
        # Pick a destination folder, confirm, then move the file as a background
        # process (kyuti routes Move-to through the process page too — it
        # physically moves the file). The dir must be inside a DB folder.
        directory = videre.Dialog.select_directory()
        if not directory:
            return
        self.app.window.confirm(
            f"Move '{video.title}' to:\n{directory}?",
            "Move video",
            on_confirm=lambda: self.app.run_process(
                f"Moving '{video.title}'",
                lambda: self.context.move_video_file(video.video_id, directory),
                lambda end: self.app.show_page("videos"),
            ),
        )

    def video_delete_entry(self, video) -> None:
        # Mirror kyuti: a "not found" entry (file gone from disk) is removed
        # without confirmation when the option is disabled.
        removed = f"'{video.title}' removed from database"
        if not video.found and not self.confirm_not_found_deletion:
            self._run_video_action(self.context.delete_video_entry, video, removed)
            return
        self._confirm_video(
            f"Delete '{video.filename}' from database?",
            "Delete from database",
            self.context.delete_video_entry,
            video,
            removed,
        )

    def video_trash(self, video) -> None:
        self._confirm_video(
            f"Move '{video.filename}' to trash?",
            "Move to Trash",
            self.context.trash_video,
            video,
            f"'{video.title}' moved to trash",
        )

    def video_delete_file(self, video) -> None:
        self._confirm_video(
            f"Permanently delete '{video.filename}'?",
            "Delete permanently",
            self.context.delete_video_file,
            video,
            f"'{video.title}' permanently deleted",
        )

    def _confirm_video(
        self, message, title, action, video, success_message=None
    ) -> None:
        # Show the video's thumbnail above the message (kyuti's video_confirm
        # dialog uses a fixed 160x90 preview).
        content = videre.Column(
            [
                _thumbnail(video, (160, 90)),
                videre.Text(message, wrap=videre.TextWrap.WORD),
            ],
            space=8,
            horizontal_alignment=videre.Alignment.CENTER,
        )
        self.app.window.confirm(
            content,
            title,
            on_confirm=lambda: self._run_video_action(action, video, success_message),
        )

    def _run_video_action(self, action, video, success_message=None) -> None:
        action(video.video_id)
        self._purge_video_from_selection(video.video_id)
        self._reload()
        if success_message:
            self.set_status(success_message)

    # --- pagination ---------------------------------------------------------

    def _nb_pages(self) -> int:
        return (self._context.nb_pages or 1) if self._context else 1

    def _set_pagination(self, page_number: int, nb_pages: int) -> None:
        # Grey out first/prev at the start, next/last at the end (kyuti disables
        # them at the bounds). With nb_pages == 0 (no db) all four are disabled.
        at_first = page_number <= 0
        at_last = page_number >= nb_pages - 1
        self._btn_first.disabled = at_first
        self._btn_prev.disabled = at_first
        self._btn_next.disabled = at_last
        self._btn_last.disabled = at_last

    def _reset_and_reload(self) -> None:
        self._page_number = VIDEO_DEFAULT_PAGE_NUMBER
        self._reload()

    def _goto(self, page: int) -> None:
        page = max(0, min(page, self._nb_pages() - 1))
        if page != self._page_number:
            self._page_number = page
            self._reload()

    def _first(self, widget) -> None:
        self._goto(0)

    def _prev(self, widget) -> None:
        self._goto(self._page_number - 1)

    def _next(self, widget) -> None:
        self._goto(self._page_number + 1)

    def _last(self, widget) -> None:
        self._goto(self._nb_pages() - 1)
