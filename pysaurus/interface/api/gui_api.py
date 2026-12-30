import functools
import logging
import subprocess
import threading
from abc import abstractmethod
from collections.abc import Sequence
from types import FunctionType

import filedial
import pyperclip

from pysaurus.application import exceptions
from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.classes import Runnable
from pysaurus.core.file_copier import FileCopier
from pysaurus.core.functions import launch_thread
from pysaurus.core.informer import Information
from pysaurus.core.language import say
from pysaurus.core.notifications import (
    Cancelled,
    DatabaseReady,
    Done,
    End,
    Notification,
)
from pysaurus.core.path_tree import PathTree
from pysaurus.core.profiling import Profiler
from pysaurus.database.algorithms.folder_scan import FolderScanResult
from pysaurus.database.db_video_server import ServerLauncher
from pysaurus.database.features.db_similar_reencoded import DbSimilarReencoded
from pysaurus.database.features.db_similar_videos import DbSimilarVideos
from pysaurus.interface.api.api_utils.proxy_feature import FromPyperclip, FromTk
from pysaurus.interface.api.api_utils.vlc_path import PYTHON_HAS_RUNTIME_VLC, VLC_PATH
from pysaurus.interface.api.feature_api import FeatureAPI

logger = logging.getLogger(__name__)

process = Runnable("_launch")


class GuiAPI(FeatureAPI):
    __slots__ = (
        "_closed",
        "_last_scan_result",
        "copy_work",
        "launched_thread",
        "server",
    )

    def __init__(self):
        """
        *** Reminder ***
        When using multiprocessing, make sure to not share anything,
        especially objects linked to database, because
        database may contain data that can't be pickled.
        E.g. Do not share database provider.
        """
        super().__init__(notifier=Information.notifier())
        self.launched_thread: threading.Thread | None = None
        self.copy_work: FileCopier | None = None
        self.server = ServerLauncher(lambda: self.database)
        self._closed = False
        self._last_scan_result = None

        Information.handle_with(self._notification_callback)

        self.server.start()
        # TODO Check runtime VLC for other operating systems ?
        self._constants.update(
            {
                "PYTHON_HAS_RUNTIME_VLC": PYTHON_HAS_RUNTIME_VLC,
                "PYTHON_SERVER_HOSTNAME": self.server.server_thread.hostname,
                "PYTHON_SERVER_PORT": self.server.server_thread.port,
            }
        )
        self._proxies.update(
            {
                "clipboard": FromPyperclip(pyperclip.copy),
                "select_directory": FromTk(filedial.select_directory, True),
                "select_file": FromTk(filedial.select_file_to_open, True),
            }
        )

    def open_from_server(self, video_id) -> str:
        assert self.database is not None
        hostname = self.server.server_thread.hostname
        port = self.server.server_thread.port
        url = f"http://{hostname}:{port}/video/{video_id}"
        logger.debug(f"Running {VLC_PATH} {url}")
        self._run_thread(subprocess.run, [VLC_PATH, url])
        self.database.ops.mark_as_watched(video_id)
        return url

    def cancel_copy(self) -> None:
        # TODO Rethink Move/Copy feature
        assert self.database is not None
        if self.copy_work is not None and not self.copy_work.terminated:
            self.copy_work.cancel = True
        else:
            self.database.notifier.notify(Cancelled())

    def close_database(self) -> None:
        self.database = None
        self._last_scan_result = None
        self.view.reset()

    def delete_database(self) -> None:
        assert self.database is not None
        assert self.application.delete_database_from_name(self.database.get_name())
        self.database = None
        self._last_scan_result = None

    def close_app(self) -> None:
        logger.debug("Closing app ...")
        # Close threads.
        if self.launched_thread:
            self.launched_thread.join()
            self.launched_thread = None
        # Close manager.
        self.notifier = None
        # Close server.
        self.server.stop()
        # Close databases.
        self.__close__()
        # App closed.
        logger.debug("App closed.")

    def __close__(self):
        """Close GUI API."""
        if self._closed:
            print("[gui api] already closed.")
            return
        self.application.__close__()
        self._closed = True
        print("[gui api] closed.")

    def _run_thread(self, function, *args, **kwargs) -> threading.Thread:
        return launch_thread(function, *args, **kwargs)

    def _launch(
        self,
        fn: FunctionType,
        args: Sequence | None = None,
        kwargs: dict | None = None,
        finish: bool = True,
    ) -> None:
        logger.debug(f"Running {fn.__name__}")
        args = args or ()
        kwargs = kwargs or {}
        assert self.launched_thread is None

        if finish:

            @functools.wraps(fn)
            def run(*a, **k):
                try:
                    fn(*a, **k)
                finally:
                    self._finish_loading(f"Finished running: {fn.__name__}")

        else:
            run = fn

        # Then launch function.
        self.launched_thread = self._run_thread(run, *args, **kwargs)

    def _finish_loading(self, log_message) -> None:
        assert self.notifier is not None
        self.notifier.notify(DatabaseReady())
        self.launched_thread = None
        logger.debug(log_message)

    def _notification_callback(self, notification: Notification):
        if self.database:
            Information.log(str(self.database.get_log_path()), notification)
        self._notify(notification)

    @abstractmethod
    def _notify(self, notification: Notification) -> None:
        raise NotImplementedError()

    @process()
    def create_database(self, name: str, folders: Sequence[str], update: bool) -> None:
        self.database = self.application.new_database(name, folders, update)
        self._last_scan_result = None
        self.view.reset()

    @process()
    def open_database(self, name: str, update: bool) -> None:
        self.database = self.application.open_database_from_name(name, update)
        self._last_scan_result = None
        self.view.reset()

    @process()
    def scan_folders(self) -> None:
        assert self.database is not None
        self._last_scan_result = self.database.algos.scan_folders()

    def get_last_scan_result(self) -> FolderScanResult | None:
        return self._last_scan_result

    @process()
    def update_database(self) -> None:
        assert self.database is not None
        self.database.algos.refresh()

    @process()
    def find_similar_videos(self) -> None:
        DbSimilarVideos.find_similar_videos(self.database)
        self.view.set_grouping(
            field="similarity_id",
            is_property=False,
            sorting="field",
            reverse=False,
            allow_singletons=False,
        )

    @process()
    def find_similar_videos_reencoded(self) -> None:
        DbSimilarReencoded.find_similar_reencoded(self.database)
        self.view.set_grouping(
            field="similarity_id_reencoded",
            is_property=False,
            sorting="field",
            reverse=False,
            allow_singletons=False,
        )

    @process(finish=False)
    def move_video_file(self, video_id: int, directory: AbsolutePath | str) -> None:
        assert self.database is not None
        assert self.notifier is not None
        try:
            filename: AbsolutePath = self.database.ops.get_video_filename(video_id)
            directory = AbsolutePath.ensure(directory).assert_dir()
            if not PathTree(self.database.get_folders()).in_folders(directory):
                raise exceptions.ForbiddenVideoFolder(
                    directory, list(self.database.get_folders())
                )
            dst = AbsolutePath.compose(
                directory, filename.file_title, filename.extension
            )
            self.copy_work = FileCopier(
                filename, dst, notifier=self.notifier, notify_end=False
            )
            with Profiler(say("Move"), notifier=self.notifier):
                done = self.copy_work.move()
            self.copy_work = None
            if done:
                old_path = self.database.video_entry_set_filename(video_id, dst)
                if old_path:
                    old_path.delete()
                self.notifier.notify(Done())
            else:
                self.notifier.notify(Cancelled())
        except Exception as exc:
            logger.exception("Error when moving")
            self.notifier.notify(
                End(
                    say("Error {name}: {message}", name=type(exc).__name__, message=exc)
                )
            )
        finally:
            self.launched_thread = None
