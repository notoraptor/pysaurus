import os
from typing import Self

from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.classes import StringPrinter


def _pieces(path: AbsolutePath) -> list[str]:
    """Split a path into its non-empty pieces.

    A root folder ends with the separator ("D:\\", "\\\\server\\share\\", "/"),
    so a naive split yields empty pieces. Keeping them puts the termination
    flag on an empty-named node that no real path ever reaches: every file
    under a root source was then reported as outside the folders, which
    discarded the whole collection on update. Dropping the empty pieces --
    symmetrically in add() and in_folders() -- makes a root source match its
    whole subtree.
    """
    return [piece for piece in path.standard_path.split(os.sep) if piece]


class PathTreeNode:
    __slots__ = "children", "name", "termination"

    def __init__(self, name: str):
        self.name = name
        self.children: dict[str, Self] = {}
        self.termination = False


class PathTree(PathTreeNode):
    __slots__ = ()

    def __init__(self, folders=()):
        super().__init__("")
        for folder in folders:
            self.add(folder)

    def add(self, path: AbsolutePath):
        current: PathTreeNode = self
        for piece in _pieces(path):
            if piece in current.children:
                node = current.children[piece]
            else:
                node = PathTreeNode(piece)
                current.children[node.name] = node
            current = node
        current.termination = True

    def in_folders(self, path: AbsolutePath) -> bool:
        current = self
        for piece in _pieces(path):
            if piece in current.children:
                current = current.children[piece]
            else:
                break
        # The walk stops at the deepest matching node: the path is inside the
        # folders iff that node is a folder boundary. The root itself can be a
        # boundary (a "/" source on POSIX splits into no piece), so the node
        # name must not be checked here.
        return current.termination

    def __debug(self, output: StringPrinter, children, indent=""):
        for name in sorted(children):
            output.write(indent + name)
            self.__debug(output, children[name].children, indent + "\t")

    def __str__(self):
        printer = StringPrinter()
        self.__debug(printer, self.children)
        return str(printer)
