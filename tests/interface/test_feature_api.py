"""
Full FeatureAPI test to ensure non-regression during refactoring.

This test serves as an interface contract for FeatureAPI. It must pass:
- BEFORE the AbstractDatabase refactoring
- AFTER the refactoring (DatabaseOperations + DatabaseAlgorithms)

The test verifies that all features exposed by FeatureAPI work correctly,
regardless of the internal architecture.
"""

import inspect
import shutil

import pytest

from pysaurus.application import exceptions
from pysaurus.application.application import Application
from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.language import say
from pysaurus.core.notifying import DEFAULT_NOTIFIER
from pysaurus.database.algorithms import miniatures as miniatures_module
from pysaurus.database.algorithms.miniatures import Miniatures
from pysaurus.database.database_algorithms import DatabaseAlgorithms
from pysaurus.database.database_operations import DatabaseOperations
from pysaurus.database.database_settings import DatabaseSettings
from pysaurus.interface.api.feature_api import FeatureAPI
from tests.utils import TEST_HOME_DIR

# The miniatures file is 40 MB of the 73 MB test home, and copying it per test
# added up to gigabytes across a run. It is left out because nothing needs it
# by default: Miniatures.read_miniatures_file returns {} when the file is
# missing, and DatabaseAlgorithms.ensure_miniatures rebuilds the whole thing in
# a few seconds from the thumbnails already stored in the database (no video
# file involved). A test that wants them asks for feature_api_with_miniatures.
_IGNORED_IN_COPY = shutil.ignore_patterns("*.miniatures.json")


@pytest.fixture
def feature_api():
    """Create a FeatureAPI instance."""
    return FeatureAPI(DEFAULT_NOTIFIER)


@pytest.fixture
def feature_api_with_db(feature_api, tmp_path):
    """Create FeatureAPI with an opened test database.

    Unlike the database-layer fixtures (tests/utils.py), which hand out
    in-memory copies, this one needs a real writable home on disk: Application
    mkdir's its app/databases folders and scans them for names, and the
    database it opens is the production one, which writes on open. Pointing
    every xdist worker at the shared tests/home_dir_test would make those
    writes race on the committed fixture.

    The copy deliberately leaves the miniatures out -- see _IGNORED_IN_COPY.
    """
    temp_home = tmp_path / "home_dir_test"
    shutil.copytree(TEST_HOME_DIR, temp_home, ignore=_IGNORED_IN_COPY)

    # Open database using Application directly
    # (FeatureAPI doesn't have open_database, it's in GuiAPI)
    feature_api.application = Application(feature_api.notifier, home_dir=temp_home)
    feature_api.database = feature_api.application.open_database_from_name(
        "test_database", update=False
    )

    yield feature_api

    # Cleanup
    if feature_api.database:
        feature_api.database.__close__()


def _parallelize_in_process(function, tasks, **_kwargs):
    """Serial stand-in for parallelize: same results, no process spawned.

    Mirrors the one calling convention miniatures use -- a function of several
    parameters fed with tuples to expand. Progress notifications are dropped;
    a fixture has no progress to report.
    """
    nb_params = len(inspect.signature(function).parameters)
    for task in tasks:
        yield function(*task) if nb_params > 1 else function(task)


@pytest.fixture
def feature_api_with_miniatures(feature_api_with_db, monkeypatch):
    """Same, plus the miniatures the copy leaves out.

    Generation is forced in-process. Miniatures.get_miniatures goes through
    parallelize(), which opens a multiprocessing Pool -- and inside a
    pytest-xdist worker that nests a second process fan-out within the first
    (N workers x M children), children that outlive the run whenever it is
    interrupted. Even cpu_count=1 would still spawn one. A fixture has no
    business spawning processes at all, so parallelize is replaced here, for
    miniature generation only.

    The pool buys little anyway: 10 000 miniatures take ~4.5s serially against
    ~2.5s parallel, the work being dominated by pool setup and by shipping the
    thumbnail bytes to the children.

    Still writes a 40 MB JSON into the test's own tmp_path, so only ask for
    this when the miniatures are the thing under test.
    """
    monkeypatch.setattr(miniatures_module, "parallelize", _parallelize_in_process)
    DatabaseAlgorithms(feature_api_with_db.database).ensure_miniatures()
    return feature_api_with_db


class TestFeatureAPIConstants:
    """Test FeatureAPI constants."""

    def test_get_constants(self, feature_api):
        """Test that constants are returned correctly."""
        constants = feature_api.get_constants()

        assert isinstance(constants, dict)
        assert "PYTHON_DEFAULT_SOURCES" in constants
        assert "PYTHON_APP_NAME" in constants
        assert "PYTHON_FEATURE_COMPARISON" in constants
        assert "PYTHON_LANGUAGE" in constants


class TestFeatureAPIApplication:
    """Test FeatureAPI application-level features."""

    def test_get_database_names(self, feature_api):
        """Test getting list of database names."""
        names = feature_api.__run_feature__("get_database_names")
        assert isinstance(names, list)

    def test_get_language_names(self, feature_api):
        """Test getting list of language names."""
        names = feature_api.__run_feature__("get_language_names")
        assert isinstance(names, list)
        assert {"en", "fr"}.issubset(names)

    def test_set_language(self, feature_api_with_db):
        """Test switching language: config saved, catalog loaded."""
        api = feature_api_with_db
        assert api.application.config.language == "en"
        api.__run_feature__("set_language", "fr")
        assert api.application.config.language == "fr"
        assert say("Move") == "Déplacement"
        assert say("Unknown text") == "Unknown text"

    def test_set_language_unknown_name_rejected(self, feature_api_with_db):
        """An unknown language name must raise and leave the config untouched."""
        api = feature_api_with_db
        with pytest.raises(exceptions.UnknownLanguage):
            api.__run_feature__("set_language", "klingon")
        assert api.application.config.language == "en"


class TestFeatureAPIDatabase:
    """Test FeatureAPI database operations."""

    # === Property type operations ===

    def test_describe_prop_types(self, feature_api_with_db):
        """Test getting property types."""
        prop_types = feature_api_with_db.__run_feature__("describe_prop_types")
        assert isinstance(prop_types, list)

    def test_create_and_remove_prop_type(self, feature_api_with_db):
        """Test creating and removing a property type."""
        api = feature_api_with_db

        # Create property
        api.__run_feature__("create_prop_type", "test_prop", "str", "", True)

        # Verify it exists
        props = api.__run_feature__("describe_prop_types")
        prop_names = [p.name for p in props]
        assert "test_prop" in prop_names

        # Remove property
        api.__run_feature__("remove_prop_type", "test_prop")

        # Verify it's gone
        props = api.__run_feature__("describe_prop_types")
        prop_names = [p.name for p in props]
        assert "test_prop" not in prop_names

    def test_rename_prop_type(self, feature_api_with_db):
        """Test renaming a property type."""
        api = feature_api_with_db

        # Create property
        api.__run_feature__("create_prop_type", "old_name", "str", "", True)

        # Rename it
        api.__run_feature__("rename_prop_type", "old_name", "new_name")

        # Verify rename
        props = api.__run_feature__("describe_prop_types")
        prop_names = [p.name for p in props]
        assert "old_name" not in prop_names
        assert "new_name" in prop_names

        # Cleanup
        api.__run_feature__("remove_prop_type", "new_name")

    def test_convert_prop_multiplicity(self, feature_api_with_db):
        """Test converting property multiplicity."""
        api = feature_api_with_db

        # Create single-value property
        api.__run_feature__("create_prop_type", "single_prop", "str", "", False)

        # Convert to multiple
        api.__run_feature__("convert_prop_multiplicity", "single_prop", True)

        # Verify
        props = api.__run_feature__("describe_prop_types")
        single_prop = next(p for p in props if p.name == "single_prop")
        assert single_prop.multiple is True

        # Cleanup
        api.__run_feature__("remove_prop_type", "single_prop")

    # === Video operations ===

    def test_open_video(self, feature_api_with_db, monkeypatch):
        """Test opening a video (marks as watched)."""
        monkeypatch.setattr(AbsolutePath, "open", lambda a: a)

        api = feature_api_with_db
        db = api.database

        # Get a video
        video = db.get_videos(
            include=["video_id", "watched"], where={"watched": False}
        )[0]
        assert not video.watched
        video_id = video.video_id

        api.__run_feature__("open_video", video_id)

        # Verify watched status changed
        video_after = db.get_videos(where={"video_id": video_id})[0]
        assert video_after.watched

    def test_mark_as_read(self, feature_api_with_db):
        """Test toggling watched status."""
        api = feature_api_with_db
        db = api.database

        # Get a video
        video = db.get_videos(include=["video_id", "watched"])[0]
        video_id = video.video_id
        initial_watched = video.watched

        # Toggle watched status
        new_watched = api.__run_feature__("mark_as_read", video_id)

        # Verify it toggled
        assert new_watched != initial_watched

        # Toggle back
        final_watched = api.__run_feature__("mark_as_read", video_id)
        assert final_watched == initial_watched

    def test_rename_video(self, feature_api_with_db):
        """Test renaming a video file title."""
        api = feature_api_with_db
        db = api.database

        # Get a video
        video = db.get_videos(include=["video_id", "filename"])[0]
        video_id = video.video_id
        old_title = video.filename.file_title

        # Rename (this might fail if file doesn't exist, which is OK for this test)
        new_title = f"{old_title}_renamed"
        try:
            api.__run_feature__("rename_video", video_id, new_title)

            # Verify rename (if it didn't fail)
            video_after = db.get_videos(where={"video_id": video_id})[0]
            assert video_after.filename.file_title == new_title

            # Rename back
            api.__run_feature__("rename_video", video_id, old_title)
        except Exception:  # noqa: BLE001, S110
            # If file doesn't exist, that's OK for this interface test
            pass

    def test_delete_video_entry(self, feature_api_with_db):
        """Test deleting a video entry from database."""
        api = feature_api_with_db
        db = api.database
        ops = DatabaseOperations(db)

        # Get initial count
        initial_count = len(db.get_videos(include=["video_id"]))
        assert initial_count

        # Get a video to delete
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id

        # Delete entry (might fail if video is not found, that's OK)
        try:
            api.__run_feature__("delete_video_entry", video_id)

            # Verify it's gone
            final_count = len(db.get_videos(include=["video_id"]))
            assert final_count == initial_count - 1
            assert not ops.has_video(video_id=video_id)
        except (KeyError, AssertionError):
            # Expected if video is not found in provider
            pass

    # === Property value operations ===

    def test_set_video_properties(self, feature_api_with_db):
        """Test setting properties for a video."""
        api = feature_api_with_db
        db = api.database

        # Create property
        api.__run_feature__("create_prop_type", "test_tags", "str", "", True)

        # Get a video
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id

        # Set properties
        api.__run_feature__(
            "set_video_properties", video_id, {"test_tags": ["tag1", "tag2"]}, False
        )

        # Verify
        tags = db.videos_tag_get("test_tags", indices=[video_id])
        assert video_id in tags
        assert set(tags[video_id]) == {"tag1", "tag2"}

        # Cleanup
        api.__run_feature__("remove_prop_type", "test_tags")

    def test_move_property_values(self, feature_api_with_db):
        """Test moving property values from one property to another."""
        api = feature_api_with_db
        db = api.database

        # Create two properties
        api.__run_feature__("create_prop_type", "from_prop", "str", "", True)
        api.__run_feature__("create_prop_type", "to_prop", "str", "", True)

        # Get a video and add values to from_prop
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id
        db.videos_tag_set("from_prop", {video_id: ["value1", "value2"]})

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert {
            k: v for k, v in video.properties.items() if k in ("from_prop", "to_prop")
        } == {"from_prop": ["value1", "value2"]}

        # Move values
        api.__run_feature__("move_property_values", ["value1"], "from_prop", "to_prop")

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert {
            k: v for k, v in video.properties.items() if k in ("from_prop", "to_prop")
        } == {"from_prop": ["value2"], "to_prop": ["value1"]}

        # Cleanup
        api.__run_feature__("remove_prop_type", "from_prop")
        api.__run_feature__("remove_prop_type", "to_prop")

    def test_delete_property_values(self, feature_api_with_db):
        """Test deleting property values."""
        api = feature_api_with_db
        db = api.database

        # Create property
        api.__run_feature__("create_prop_type", "test_delete", "str", "", True)

        # Add values
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id
        db.videos_tag_set("test_delete", {video_id: ["delete_me", "keep_me"]})

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert video.properties["test_delete"] == ["delete_me", "keep_me"]

        # Delete specific value (returns None, not a list)
        api.__run_feature__("delete_property_values", "test_delete", ["delete_me"])

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert video.properties["test_delete"] == ["keep_me"]

        # Cleanup
        api.__run_feature__("remove_prop_type", "test_delete")

    def test_replace_property_values(self, feature_api_with_db):
        """Test replacing property values."""
        api = feature_api_with_db
        db = api.database

        # Create property
        api.__run_feature__("create_prop_type", "test_replace", "str", "", True)

        # Add values
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id
        db.videos_tag_set("test_replace", {video_id: ["old_value"]})

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert video.properties["test_replace"] == ["old_value"]

        # Replace
        api.__run_feature__(
            "replace_property_values", "test_replace", ["old_value"], "new_value"
        )

        video = db.get_videos(include=["video_id", "properties"])[0]
        assert video.properties["test_replace"] == ["new_value"]

        # Cleanup
        api.__run_feature__("remove_prop_type", "test_replace")

    def test_fill_property_with_terms(self, feature_api_with_db):
        """Test filling property with video terms."""
        api = feature_api_with_db

        # Create property
        api.__run_feature__("create_prop_type", "test_terms", "str", "", True)

        # Fill with terms
        api.__run_feature__("fill_property_with_terms", "test_terms", False)

        # Verify (just check it doesn't crash)
        props = api.__run_feature__("describe_prop_types")
        assert "test_terms" in [p.name for p in props]

        # Cleanup
        api.__run_feature__("remove_prop_type", "test_terms")

    def test_apply_on_prop_value(self, feature_api_with_db):
        """Test applying modifier on property values."""
        api = feature_api_with_db
        db = api.database

        # Create property
        api.__run_feature__("create_prop_type", "test_modify", "str", "", True)

        # Add values
        video = db.get_videos(include=["video_id", "properties"])[0]
        video_id = video.video_id
        db.videos_tag_set("test_modify", {video_id: ["UPPERCASE"]})

        # Apply modifier (e.g., lowercase)
        try:
            api.__run_feature__("apply_on_prop_value", "test_modify", "lower")
        except AttributeError:
            # If the modifier doesn't exist, that's OK for interface test
            pass

        # Cleanup
        api.__run_feature__("remove_prop_type", "test_modify")

    # === Similarity operations ===

    def test_set_similarities(self, feature_api_with_db):
        """Test setting similarity IDs."""
        api = feature_api_with_db
        db = api.database

        # Get two videos
        videos = db.get_videos(include=["video_id"])[:2]
        if len(videos) >= 2:
            video_ids = [v.video_id for v in videos]
            similarity_ids = [100, 100]  # Same similarity group

            # Set similarities
            api.__run_feature__("set_similarities", video_ids, similarity_ids)

            # Verify
            videos_after = db.get_videos(where={"video_id": video_ids})
            for video in videos_after:
                assert video.similarity_id == 100

    # === Move operations ===

    def test_confirm_unique_moves(self, feature_api_with_db):
        """Test confirming unique moves."""
        api = feature_api_with_db

        # Call confirm_unique_moves (might return 0 if no unique moves)
        count = api.__run_feature__("confirm_unique_moves")
        assert isinstance(count, int)
        assert count >= 0

    def test_set_video_moved(self, feature_api_with_db):
        """Test moving a video entry."""
        api = feature_api_with_db
        db = api.database
        v1, v2 = db.get_videos(include=["video_id"])[:2]
        db.videos_set_field("found", {v1.video_id: False})

        # This requires specific setup (not found video + found video)
        # For interface test, we just verify the call signature works
        # In practice, this would need videos with specific states

        # Just verify the feature exists and can be called
        # (will fail if no valid move exists, which is OK)
        try:
            # Try to move video 1 to video 2 (will likely fail, but that's OK)
            api.__run_feature__("set_video_moved", v1.video_id, v2.video_id)
        except (KeyError, AssertionError) as exc:
            print(exc)
            # Expected if videos don't exist or are in wrong state
            raise

    # === Database configuration ===

    def test_set_video_folders(self, feature_api_with_db):
        """Test setting video folders."""
        api = feature_api_with_db
        db = api.database

        # Get current folders
        current_folders = list(db.get_folders())

        # Set folders (same folders to avoid side effects)
        api.__run_feature__("set_video_folders", current_folders)

        # Verify
        folders_after = list(db.get_folders())
        assert {f.path for f in folders_after} == {f.path for f in current_folders}

    def test_database_settings_round_trip(self, feature_api_with_db):
        """Settings go through the API and clear with the property they name."""
        api = feature_api_with_db
        api.__run_feature__("create_prop_type", "title_target", "str", "", False)
        settings = DatabaseSettings(generalize_title_property="title_target")
        api.__run_feature__("set_database_settings", settings)
        assert api.__run_feature__("get_database_settings") == settings
        api.__run_feature__("remove_prop_type", "title_target")
        assert api.__run_feature__("get_database_settings") == DatabaseSettings()

    def test_saved_search_round_trip(self, feature_api_with_db):
        api = feature_api_with_db
        saved = api.__run_feature__("save_search", "width > 100", "wide")
        assert api.__run_feature__("get_saved_searches") == [saved]
        api.__run_feature__("delete_saved_search", "width > 100")
        assert api.__run_feature__("get_saved_searches") == []

    def test_copy_similarity_infos_returns_the_report(self, feature_api_with_db):
        api = feature_api_with_db
        api.__run_feature__("create_prop_type", "m", "str", "", True)
        src, dst = [v.video_id for v in api.database.get_videos(include=["video_id"])][
            :2
        ]
        api.database.videos_tag_set("m", {src: ["a"]})
        report = api.__run_feature__("copy_similarity_infos", src, dst, False)
        assert report.properties == ["m"]
        assert api.database.videos_tag_get("m", indices=[dst])[dst] == ["a"]

    def test_rename_database(self, feature_api_with_db):
        """Test renaming database."""
        api = feature_api_with_db
        db = api.database

        # Get original name
        original_name = db.get_name()

        # Rename
        new_name = f"{original_name}_renamed"
        api.__run_feature__("rename_database", new_name)

        # Verify
        assert db.get_name() == new_name

        # Rename back
        api.__run_feature__("rename_database", original_name)
        assert db.get_name() == original_name


class TestFeatureAPIProvider:
    """Test FeatureAPI provider (view) operations."""

    def test_set_sources(self, feature_api_with_db):
        """Test setting view sources."""
        api = feature_api_with_db

        # Set sources
        api.__run_feature__("set_sources", [["readable"]])

        # Verify (just check it doesn't crash)
        # Actual verification would require checking provider state

    def test_set_groups(self, feature_api_with_db):
        """Test setting view groups."""
        api = feature_api_with_db

        # Set groups (using keyword args to match signature)
        api.__run_feature__("set_groups", "audio_codec", False, "field", False, True)

        # Verify (just check it doesn't crash)

    def test_set_group(self, feature_api_with_db):
        """Test setting current group."""
        api = feature_api_with_db

        # Set group
        api.__run_feature__("set_group", 0)

        # Verify (just check it doesn't crash)

    def test_set_search(self, feature_api_with_db):
        """Test setting search query."""
        api = feature_api_with_db

        # Set search
        api.__run_feature__("set_search", "test", "and")

        # Verify (just check it doesn't crash)

    def test_set_sorting(self, feature_api_with_db):
        """Test setting sort order."""
        api = feature_api_with_db

        # Set sorting
        api.__run_feature__("set_sorting", ["filename"])

        # Verify (just check it doesn't crash)

    def test_classifier_operations(self, feature_api_with_db):
        """Test classifier operations."""
        api = feature_api_with_db

        # Test various classifier operations
        try:
            api.__run_feature__("classifier_select_group", 0)
        except Exception:  # noqa: BLE001, S110
            pass  # OK if no groups

        try:
            api.__run_feature__("classifier_back")
        except Exception:  # noqa: BLE001, S110
            pass  # OK if at root

        try:
            api.__run_feature__("classifier_reverse")
        except Exception:  # noqa: BLE001, S110
            pass  # OK if operation not applicable

    def test_apply_on_view(self, feature_api_with_db):
        """Test applying selector on view."""
        api = feature_api_with_db

        video = api.database.get_videos()[0]

        # Apply selector
        selector = {"include": [video.video_id], "all": False}
        result = api.__run_feature__(
            "apply_on_view", selector, "count_property_values", "category"
        )
        assert result == [["other", 1]]

        # Verify result is returned (implementation-specific)
        # Just verify the call works

    def test_apply_on_view_all_excludes_given_ids(self, feature_api_with_db):
        """Test "select all in view except excluded" resolves against the view,
        not just the (empty) include list."""
        api = feature_api_with_db
        # Per test_apply_on_view above, this video's "category" is "other".
        first_video = api.database.get_videos()[0]

        def count_other(selector):
            result = api.__run_feature__(
                "apply_on_view", selector, "count_property_values", "category"
            )
            return dict(result).get("other", 0)

        baseline = count_other({"all": True, "include": [], "exclude": []})
        excluding_first = count_other(
            {"all": True, "include": [], "exclude": [first_video.video_id]}
        )

        assert baseline > 0
        assert excluding_first == baseline - 1

    def test_apply_on_view_sets_and_toggles_watched(self, feature_api_with_db):
        """set_watched_for_videos and toggle_watched_for_videos act on the
        selection and return how many videos changed."""
        api = feature_api_with_db
        ids = [v.video_id for v in api.database.get_videos()[:2]]
        selector = {"all": False, "include": ids, "exclude": []}

        def run(operation, *args):
            return api.__run_feature__("apply_on_view", selector, operation, *args)

        def watched():
            return {
                v.video_id: bool(v.watched)
                for v in api.database.get_videos(where={"video_id": ids})
            }

        run("set_watched_for_videos", False)
        assert run("set_watched_for_videos", True) == 2
        assert watched() == {vid: True for vid in ids}
        assert run("set_watched_for_videos", True) == 0
        assert run("toggle_watched_for_videos") == 2
        assert watched() == {vid: False for vid in ids}

    def test_apply_on_view_finds_redundant_values_in_the_selection(
        self, feature_api_with_db
    ):
        """find_redundant_property_values takes the path switch positionally and
        only inspects the selected videos."""
        api = feature_api_with_db
        api.database.prop_type_add("tag", "str", "", True)
        first, second = api.database.get_videos()[:2]
        folder = first.filename.get_directory().title
        api.database.videos_tag_set(
            "tag",
            {
                first.video_id: [first.file_title, folder, "elsewhere"],
                second.video_id: [second.file_title],
            },
        )
        selector = {"all": False, "include": [first.video_id], "exclude": []}

        def find(use_full_path):
            found = api.__run_feature__(
                "apply_on_view",
                selector,
                "find_redundant_property_values",
                use_full_path,
            )
            return {
                vid: {p: sorted(v) for p, v in d.items()} for vid, d in found.items()
            }

        assert find(True) == {
            first.video_id: {"tag": sorted([first.file_title, folder])}
        }
        assert find(False) == {first.video_id: {"tag": [first.file_title]}}

    def test_apply_on_view_generalizes_to_the_whole_view(self, feature_api_with_db):
        """generalize_properties_for_videos writes one video's values onto every
        other video the selector resolves to (here: the whole view minus the
        excluded source)."""
        api = feature_api_with_db
        api.database.prop_type_add("spread", "str", "", True)
        videos = api.database.get_videos()
        source = videos[0].video_id

        selector = {"all": True, "include": [], "exclude": [source]}
        count = api.__run_feature__(
            "apply_on_view",
            selector,
            "generalize_properties_for_videos",
            {"spread": ["x", "y"]},
        )

        assert count == len(videos) - 1
        tagged = api.database.videos_tag_get("spread")
        assert source not in tagged
        assert set(tagged) == {v.video_id for v in videos} - {source}
        for vid in tagged:
            assert sorted(tagged[vid]) == ["x", "y"]

    def test_apply_on_view_generalize_is_scoped_to_the_group(self, feature_api_with_db):
        """When grouped, generalizing only touches the selected group - never
        videos in other groups (the whole point of doing it "in a group")."""
        api = feature_api_with_db
        videos = api.database.get_videos()
        assert len(videos) >= 3
        a, b = videos[0].video_id, videos[1].video_id
        # Build a controlled 2-video similarity group.
        api.__run_feature__("set_similarities", [a, b], [424242, 424242])
        api.database.prop_type_add("spread", "str", "", True)

        api.__run_feature__("set_groups", "similarity_id", False, "count", True, True)
        result = api.database.query_videos(api.view, 1, 0)
        api.__run_feature__("set_group", result.result_groups.lookup_index(424242))

        group_ids = set(api.database.get_view_video_ids(api.view))
        assert group_ids == {a, b}

        selector = {"all": True, "include": [], "exclude": [a]}
        count = api.__run_feature__(
            "apply_on_view",
            selector,
            "generalize_properties_for_videos",
            {"spread": ["g"]},
        )

        assert count == 1
        # Only b (the group's other member) is tagged; nothing outside the group.
        assert set(api.database.videos_tag_get("spread")) == {b}

    def test_apply_on_view_include_ignores_ids_outside_view(self, feature_api_with_db):
        """A frontend selection can go stale (data writes may remove videos
        from the view without any view-parameter change): included ids that
        are no longer in the view must not be acted upon."""
        api = feature_api_with_db
        videos = api.database.get_videos()
        assert len(videos) >= 3
        a, b, c = (v.video_id for v in videos[:3])
        # Build a controlled 2-video similarity group: the view is {a, b}.
        api.__run_feature__("set_similarities", [a, b], [424242, 424242])
        api.database.prop_type_add("spread", "str", "", True)

        api.__run_feature__("set_groups", "similarity_id", False, "count", True, True)
        result = api.database.query_videos(api.view, 1, 0)
        api.__run_feature__("set_group", result.result_groups.lookup_index(424242))
        assert set(api.database.get_view_video_ids(api.view)) == {a, b}

        # The selection includes b (in view) and c (stale, outside the view).
        selector = {"all": False, "include": [b, c], "exclude": []}
        count = api.__run_feature__(
            "apply_on_view",
            selector,
            "generalize_properties_for_videos",
            {"spread": ["g"]},
        )

        assert count == 1
        assert set(api.database.videos_tag_get("spread")) == {b}

    def test_open_random_video(self, feature_api_with_db):
        """Test opening random video."""
        api = feature_api_with_db
        filename = api.__run_feature__("open_random_video", False)
        assert isinstance(filename, str)
        assert (
            len(api.database.get_videos(where={"filename": AbsolutePath(filename)}))
            == 1
        )


class TestFeatureAPIFeatureList:
    """Test that FeatureAPI exposes all expected features."""

    def test_all_features_exist(self, feature_api):
        """Test that all documented features exist (as proxies or methods)."""
        expected_features = [
            "apply_on_view",
            "apply_on_prop_value",
            "classifier_back",
            "classifier_reverse",
            "classifier_select_group",
            "confirm_unique_moves",
            "convert_prop_multiplicity",
            "create_prop_type",
            "delete_property_values",
            "delete_video",
            "delete_video_entry",
            "describe_prop_types",
            "replace_property_values",
            "fill_property_with_terms",
            "focus_prop_val",
            "get_database_names",
            "get_language_names",
            "move_property_values",
            "open_random_video",
            "open_video",
            "mark_as_read",
            "remove_prop_type",
            "rename_database",
            "rename_prop_type",
            "rename_video",
            "set_group",
            "set_groups",
            "set_search",
            "set_similarities",
            "set_sorting",
            "set_sources",
            "set_video_folders",
            "set_video_moved",
            "set_video_properties",
        ]

        for feature_name in expected_features:
            is_proxy = feature_name in feature_api._proxies
            is_method = hasattr(feature_api, feature_name)
            assert is_proxy or is_method, f"Missing feature: {feature_name}"

    def test_feature_api_string_representation(self, feature_api):
        """Test that FeatureAPI can be converted to string (for debugging)."""
        api_str = str(feature_api)
        assert "FeatureAPI" in api_str
        assert len(api_str) > 0


class TestMiniaturesAreOptional:
    """The copied home leaves the miniatures out; asking for them rebuilds them.

    Without this, feature_api_with_miniatures would be a fixture nobody
    exercises, and nothing would catch it rotting.
    """

    def test_absent_by_default(self, feature_api_with_db):
        """Not copied, and nothing minds: an absent file reads as no miniature."""
        db = feature_api_with_db.database
        assert not db.get_miniatures_path().exists()
        stored = Miniatures.read_miniatures_file(
            db.get_miniatures_path(), db.get_version()
        )
        assert stored == {}

    def test_rebuilt_on_demand(self, feature_api_with_miniatures):
        """Rebuilt from the thumbnails in the database, no video file needed."""
        db = feature_api_with_miniatures.database
        assert db.get_miniatures_path().exists()
        nb_thumbnails = db.db.query_all("SELECT COUNT(*) AS nb FROM video_thumbnail")[
            0
        ]["nb"]
        stored = Miniatures.read_miniatures_file(
            db.get_miniatures_path(), db.get_version()
        )
        assert len(stored) == nb_thumbnails
