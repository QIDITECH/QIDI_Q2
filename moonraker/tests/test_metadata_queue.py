"""Run from moonraker with python -m unittest discover -s tests."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from moonraker.components.file_manager.file_manager import (
    BaseFileSystemObserver, FileManager, MetadataStorage,
)


class MetadataQueueTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        config, db = Mock(), Mock()
        db.wrap_namespace.return_value.as_dict.return_value = {}
        self.store = MetadataStorage(config, db)
        self.store.mddb = {}
        loop = self.store.server.get_event_loop()
        loop.register_callback.side_effect = lambda fn: asyncio.create_task(fn())
        self.calls = []
        self.sources = []

        async def extract(name, ufp, archive):
            self.calls.append(name)
            self.sources.append((ufp, archive))

        self.store._run_extract_metadata = extract
        self.observer = BaseFileSystemObserver.__new__(BaseFileSystemObserver)
        self.observer.gcode_metadata = self.store
        self.observer.file_manager = Mock()

    def scan(self, name, size=100, modified=1):
        fm = self.observer.file_manager
        fm.get_relative_path.return_value = name
        fm.get_path_info.return_value = dict(size=size, modified=modified)
        return self.observer.parse_gcode_metadata("/gcodes/" + name)

    async def upload(self, name):
        path = "/gcodes/" + name
        fm = Mock()
        fm.gcode_metadata = self.store
        info = dict(size=100, modified=1)
        if name.endswith(".3mf"):
            info["_3mf_path"] = path
        fm._process_uploaded_file = AsyncMock(return_value=info)
        fm._sched_changed_event.return_value = {}
        await FileManager._finish_gcode_upload(
            fm, dict(filename=name, dest_path=path, start_print=False, is_link=False)
        )

    async def test_scan_reuses_only_complete_unchanged_entries(self):
        for name in ("same.3mf", "size.3mf", "time.3mf", "failed.3mf"):
            self.store.metadata[name] = dict(size=100, modified=1, uuid="id")
        del self.store.metadata["failed.3mf"]["uuid"]
        self.assertTrue(self.scan("same.3mf").is_set())
        self.scan("size.3mf", size=101)
        self.scan("time.3mf", modified=2)
        self.scan("failed.3mf")
        await self.scan("new.3mf").wait()
        self.assertEqual(self.calls, ["size.3mf", "time.3mf", "failed.3mf", "new.3mf"])

    async def test_upload_precedes_backlog_even_with_matching_stat(self):
        self.store.metadata["new.3mf"] = dict(size=100, modified=1, uuid="id")
        self.scan("old.3mf")
        last = self.scan("other.gcode")
        await self.upload("new.3mf")
        await last.wait()
        self.assertEqual(self.calls, ["new.3mf", "old.3mf", "other.gcode"])
        self.assertEqual(self.sources[0], (None, "/gcodes/new.3mf"))
        self.assertEqual(self.sources[1], (None, "/gcodes/old.3mf"))

    async def test_queued_replacement_releases_both_waiters(self):
        first = self.scan("first.gcode")
        pending = self.scan("replace.3mf")
        await self.upload("replace.3mf")
        await first.wait()
        self.assertTrue(pending.is_set())
        self.assertEqual(self.calls, ["replace.3mf", "first.gcode"])

    async def test_replace_during_extraction(self):
        started, release = asyncio.Event(), asyncio.Event()
        extract = self.store._run_extract_metadata

        async def hold(*args):
            await extract(*args)
            started.set()
            await release.wait()

        self.store._run_extract_metadata = hold
        old = self.scan("active.3mf")
        last = self.scan("last.3mf")
        await started.wait()
        task = asyncio.create_task(self.upload("active.3mf"))
        await asyncio.sleep(0)
        release.set()
        await task
        await last.wait()
        self.assertTrue(old.is_set())
        self.assertEqual(self.calls, ["active.3mf", "active.3mf", "last.3mf"])
        self.assertFalse(self.store.is_processing())

    async def test_cache_hit_while_waiting_removes_request(self):
        event = self.scan("old.gcode")
        self.store.metadata["old.gcode"] = dict(size=100, modified=1)
        # Fail promptly if the worker revisits a completed request.
        valid = self.store._has_valid_data
        self.store._has_valid_data = Mock(
            side_effect=lambda *args: not event.is_set() and valid(*args)
        )
        await event.wait()
        self.assertFalse(self.store.is_processing())
        self.assertEqual(self.calls, [])

    async def test_failed_archive_can_be_retried(self):
        extract = self.store._run_extract_metadata
        failed = AsyncMock(side_effect=ValueError("invalid archive"))
        self.store._run_extract_metadata = failed
        with self.assertLogs(level="ERROR"):
            await self.scan("bad.3mf").wait()
        self.assertEqual(failed.await_count, 3)
        self.store._run_extract_metadata = extract
        await self.scan("bad.3mf").wait()
        self.assertEqual(self.calls, ["bad.3mf"])

    async def test_ufp_is_always_processed(self):
        self.store.metadata["old.gcode"] = dict(size=100, modified=1)
        await self.scan("old.ufp").wait()
        self.assertEqual(self.calls, ["old.gcode"])
        self.assertEqual(self.sources, [("/gcodes/old.ufp", None)])

    async def test_start_waits_for_uploaded_archive(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(*args):
            started.set()
            await release.wait()

        self.store._run_extract_metadata = hold
        fm = Mock()
        fm.gcode_metadata = self.store
        fm.queue_gcodes = False
        path = "/gcodes/job.3mf"
        fm._process_uploaded_file = AsyncMock(return_value={"_3mf_path": path})
        fm._sched_changed_event.return_value = {}
        api = fm.server.lookup_component.return_value
        api.start_print = AsyncMock()
        task = asyncio.create_task(FileManager._finish_gcode_upload(
            fm, dict(filename="job.3mf", dest_path=path, start_print=True,
                     is_link=False, plateindex="3")
        ))
        await asyncio.wait_for(started.wait(), 1)
        api.start_print.assert_not_awaited()
        release.set()
        await asyncio.wait_for(task, 1)
        api.start_print.assert_awaited_once_with("job.3mf", user=None, plateindex="3")
