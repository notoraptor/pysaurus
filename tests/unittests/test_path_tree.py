"""PathTree: does a path fall inside one of the source folders?

refresh_discarded() derives the ``discarded`` flag of every video from this
answer, and every view query filters ``discarded = 0``: a wrong answer here
empties the whole interface. Root folders are the sharp edge -- a drive root
("D:\\") or a share root ("\\\\server\\share\\") ends with the separator, which
naive splitting turns into empty pieces, and the termination flag used to land
on an empty-named node no real path reaches. Every file under a root source
was then reported as outside the folders, discarding the entire collection.
"""

import os

import pytest

from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.path_tree import PathTree

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows path shapes")
posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX path shapes")

SEP = os.sep


def tree_of(*folders) -> PathTree:
    return PathTree([AbsolutePath(folder) for folder in folders])


def in_folders(tree: PathTree, path: str) -> bool:
    result = tree.in_folders(AbsolutePath(path))
    assert isinstance(result, bool), "in_folders must return a real bool"
    return result


class TestSubfolderSource:
    """The everyday case: a source folder below the root."""

    def test_file_deep_under_the_source_matches(self):
        tree = tree_of(f"D:{SEP}videos")
        assert in_folders(tree, f"D:{SEP}videos{SEP}a{SEP}b{SEP}film.mp4")

    def test_file_directly_in_the_source_matches(self):
        tree = tree_of(f"D:{SEP}videos")
        assert in_folders(tree, f"D:{SEP}videos{SEP}film.mp4")

    def test_the_source_folder_itself_matches(self):
        tree = tree_of(f"D:{SEP}videos")
        assert in_folders(tree, f"D:{SEP}videos")

    def test_sibling_folder_does_not_match(self):
        tree = tree_of(f"D:{SEP}videos")
        assert not in_folders(tree, f"D:{SEP}autre{SEP}film.mp4")

    def test_parent_folder_does_not_match(self):
        tree = tree_of(f"D:{SEP}videos{SEP}films")
        assert not in_folders(tree, f"D:{SEP}videos{SEP}film.mp4")

    def test_prefix_trap_does_not_match(self):
        """'videos2' shares the 'videos' prefix but is not inside it."""
        tree = tree_of(f"D:{SEP}videos")
        assert not in_folders(tree, f"D:{SEP}videos2{SEP}film.mp4")

    def test_other_tree_does_not_match(self):
        tree = tree_of(f"D:{SEP}videos")
        assert not in_folders(tree, f"E:{SEP}videos{SEP}film.mp4")


class TestSeveralSources:
    def test_each_source_matches_its_own_subtree(self):
        tree = tree_of(f"D:{SEP}a", f"D:{SEP}b{SEP}c", f"E:{SEP}d")
        assert in_folders(tree, f"D:{SEP}a{SEP}film.mp4")
        assert in_folders(tree, f"D:{SEP}b{SEP}c{SEP}film.mp4")
        assert in_folders(tree, f"E:{SEP}d{SEP}film.mp4")
        assert not in_folders(tree, f"D:{SEP}b{SEP}film.mp4")
        assert not in_folders(tree, f"E:{SEP}autre{SEP}film.mp4")


class TestFileSource:
    """A source may be a plain file path: only that file is inside."""

    def test_the_file_itself_matches(self):
        tree = tree_of(f"D:{SEP}videos{SEP}film.mp4")
        assert in_folders(tree, f"D:{SEP}videos{SEP}film.mp4")

    def test_neighbouring_file_does_not_match(self):
        tree = tree_of(f"D:{SEP}videos{SEP}film.mp4")
        assert not in_folders(tree, f"D:{SEP}videos{SEP}autre.mp4")


class TestEmptyTree:
    def test_nothing_matches_without_source(self):
        tree = tree_of()
        assert not in_folders(tree, f"D:{SEP}videos{SEP}film.mp4")


@windows_only
class TestDriveRootSource:
    """Regression: a drive root source used to discard its whole subtree.

    "D:\\" splits into ["D:", ""] and the termination flag landed on the
    empty-named child, so in_folders() stopped at the non-terminal "D:" node
    and returned False for every file on the drive.
    """

    def test_file_deep_under_the_root_matches(self):
        tree = tree_of("D:\\")
        assert in_folders(tree, "D:\\Bjx mum\\20171108_105820.mp4")

    def test_file_directly_at_the_root_matches(self):
        tree = tree_of("D:\\")
        assert in_folders(tree, "D:\\film.mp4")

    def test_the_root_itself_matches(self):
        tree = tree_of("D:\\")
        assert in_folders(tree, "D:\\")

    def test_other_drive_does_not_match(self):
        tree = tree_of("D:\\")
        assert not in_folders(tree, "C:\\videos\\film.mp4")

    def test_root_spelled_without_backslash_behaves_the_same(self):
        """abspath("D:") resolves to "D:\\": both spellings must agree."""
        assert AbsolutePath("D:").standard_path == AbsolutePath("D:\\").standard_path
        tree = tree_of("D:")
        assert in_folders(tree, "D:\\videos\\film.mp4")

    def test_lowercase_drive_spelling_converges(self):
        """normalize_mount_point uppercases the drive letter of every path."""
        tree = tree_of("d:\\")
        assert in_folders(tree, "D:\\videos\\film.mp4")
        assert in_folders(tree, "d:\\videos\\film.mp4")

    def test_root_and_subfolder_sources_coexist(self):
        tree = tree_of("D:\\", "E:\\videos")
        assert in_folders(tree, "D:\\nimporte\\quoi.mp4")
        assert in_folders(tree, "E:\\videos\\film.mp4")
        assert not in_folders(tree, "E:\\autre\\film.mp4")


@windows_only
class TestUncRootSource:
    """A share root also ends with the separator: same regression shape."""

    def test_file_under_the_share_root_matches(self):
        tree = tree_of("\\\\server\\share\\")
        assert in_folders(tree, "\\\\server\\share\\dir\\film.mp4")

    def test_file_directly_at_the_share_root_matches(self):
        tree = tree_of("\\\\server\\share\\")
        assert in_folders(tree, "\\\\server\\share\\film.mp4")

    def test_other_share_does_not_match(self):
        tree = tree_of("\\\\server\\share\\")
        assert not in_folders(tree, "\\\\server\\autre\\film.mp4")

    def test_other_server_does_not_match(self):
        tree = tree_of("\\\\server\\share\\")
        assert not in_folders(tree, "\\\\autre\\share\\film.mp4")

    def test_share_subfolder_source_still_works(self):
        tree = tree_of("\\\\server\\share\\videos")
        assert in_folders(tree, "\\\\server\\share\\videos\\film.mp4")
        assert not in_folders(tree, "\\\\server\\share\\autre\\film.mp4")


@posix_only
class TestPosixRootSource:
    """On POSIX every absolute path starts with the separator, which splits
    into empty pieces: the root source must match its whole subtree."""

    def test_any_absolute_path_matches_the_root_source(self):
        tree = tree_of("/")
        assert in_folders(tree, "/videos/film.mp4")
        assert in_folders(tree, "/film.mp4")

    def test_subfolder_source_still_discriminates(self):
        tree = tree_of("/videos")
        assert in_folders(tree, "/videos/film.mp4")
        assert not in_folders(tree, "/autre/film.mp4")
        assert not in_folders(tree, "/videos2/film.mp4")
