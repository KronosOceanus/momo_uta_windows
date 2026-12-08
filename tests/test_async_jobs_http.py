"""Loopback HTTP integration tests for async job commit and cache contracts."""
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from momo_player.core import annotation_cache as ANN
from momo_player.core import diag
from momo_player.core import fingerprint as FP
from momo_player.core import jobs as JOBS
from momo_player.core import library as LIB
from momo_player.core import library_index as LI
from momo_player.core import lrc_files as LRC
from momo_player.core.lyrics import cache as LC
from momo_player.core.lyrics.sources import netease
from momo_player.core.lyrics import http as LH
from momo_player.core.lyrics.http import ManualSearchNetworkError
from momo_player.core import waveform as WAVE
from momo_player.http import routes as HTTP
from momo_player.http.routes import TOKEN
from momo_player.http.server import make_server
from momo_player.service import jobs as SERVICE
from momo_player.service import lyrics as LYRICS


OLD_LRC = "[00:01.00]古い歌詞\n[00:02.00]静かな海\n[00:03.00]遠い空\n"
NEW_LRC = "[00:04.00]新しい歌詞\n[00:05.00]白い雲\n[00:06.00]青い空\n"
EDITED_LRC = OLD_LRC.replace("古い歌詞", "編集中の歌詞")
TRANSLATION = "[00:04.00]新翻译\n"
CANDIDATE_ID = 123
TERMINAL = ("done", "failed", "canceled")
WAIT = 5


class Pause:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def block(self):
        self.entered.set()
        if not self.release.wait(2 * WAIT):
            raise AssertionError("test did not release worker")


class TestAsyncJobsHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server = cls.enterClassContext(make_server(0))
        cls.port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01},
                                  daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, WAIT)
        cls.addClassCleanup(server.shutdown)

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        music.mkdir()
        self.audio = music / "歌手 - 曲.wav"
        self.audio.write_bytes(b"fixture audio")
        self.enterContext(patch.multiple(LIB, CACHE={}, BY_UID={}, LAST_MISSING=[],
                                        IMPORTS=root / "imports.json"))
        self.enterContext(patch.object(LIB, "music_dirs", return_value=[music]))
        self.enterContext(patch.multiple(LI, INDEX=root / "library.json", _data=None, _dirty=False))
        self.enterContext(patch.multiple(FP, INDEX=root / "fingerprint.json", _CACHE=None, _DIRTY=False))
        self.enterContext(patch.object(LC, "CACHE", root / "lyrics-cache"))
        self.enterContext(patch.object(LRC, "LYRICS", root / "lyrics"))
        self.enterContext(patch.object(ANN, "CACHE_DIR", root / "annotations"))
        self.enterContext(patch.object(WAVE, "WAVE_DIR", root / "wave"))
        self.enterContext(patch.object(diag, "LOG", root / "app.log"))
        self.enterContext(patch.object(JOBS, "_jobs", {}))
        # Build the starting entry without publishing either index.
        self.item = LIB._entry(self.audio, music.name, pending_fingerprints={})
        self.uid = self.item["uid"]
        LIB._publish([self.item])
        self.lyrics_path = LRC.store_path(self.audio, self.uid)
        self.shared_cache_path = LC.cache_path(self.item["title"], self.item["artist"])

    def api_response(self, path, data=None):
        headers = {"X-Momo-Token": TOKEN}
        body = None
        if data is not None:
            body = json.dumps(data)
            headers["Content-Type"] = "application/json"
        conn = HTTPConnection("127.0.0.1", self.port, timeout=WAIT)
        try:
            conn.request("GET" if body is None else "POST", path, body=body, headers=headers)
            with conn.getresponse() as response:
                return response.status, json.load(response)
        finally:
            conn.close()

    def api(self, path, data=None):
        status, payload = self.api_response(path, data)
        self.assertEqual(status, 200, payload)
        return payload

    def start(self, kind, **fields):
        job = self.api("/api/jobs", {"kind": kind, **fields})
        self.assertEqual(job["kind"], kind)
        return f'/api/jobs/{job["id"]}'

    def wait_terminal(self, path):
        until = time.monotonic() + WAIT
        while True:
            job = self.api(path)
            if job["state"] in TERMINAL:
                return job
            if time.monotonic() >= until:
                self.fail(f"job did not reach a terminal state: {job}")
            # Only terminal-state polling uses time; events order the races.
            time.sleep(0.01)

    @contextmanager
    def paused_job(self, pause, kind, **fields):
        path = self.start(kind, **fields)
        try:
            self.assertTrue(pause.entered.wait(WAIT), self.api(path))
            yield path
        finally:
            pause.release.set()
            self.wait_terminal(path)

    def pause_commit(self, *, after_gate=False):
        pause = Pause()
        real_gate = JOBS.begin_commit

        def gate(*args, **kwargs):
            if not after_gate:
                pause.block()
            result = real_gate(*args, **kwargs)
            if after_gate:
                pause.block()
            return result

        self.enterContext(patch.object(JOBS, "begin_commit", side_effect=gate))
        return pause

    def use_fixed_clock(self):
        self.now = time.monotonic()
        clock = SimpleNamespace(monotonic=lambda: self.now, time=time.time)
        self.enterContext(patch.object(SERVICE, "time", clock))
        self.enterContext(patch.object(JOBS, "time", clock))
        self.enterContext(patch.object(LH, "monotonic", clock.monotonic))
        self.enterContext(patch.dict(SERVICE.JOB, dict.fromkeys(
            ("pick_timeout_s", "match_timeout_s", "rebuild_timeout_s"), 10)))

    def assert_outcome(self, path, state, code=None):
        job = self.api(path)
        self.assertEqual((job["state"], job["stage"], job["error_code"]), (state, state, code), job)
        # Terminal cancellation is idempotent, including the result and error.
        self.assertEqual(self.api(path + "/cancel", {})["job"],
                         {key: value for key, value in job.items() if key != "ok"})
        return job["result"]

    def cancel_while_paused(self, path, stage, *, after_gate=False):
        started = self.api(path)
        self.assertEqual((started["state"], started["stage"]), ("running", stage), started)
        first = self.api(path + "/cancel", {})["job"]
        self.assertEqual(first["state"], "running" if after_gate else "canceling")
        self.assertEqual(first["stage"], stage if after_gate else "canceling")
        self.assertEqual(self.api(path + "/cancel", {})["job"], first)

    def stub_provider(self, pause=None):
        def get(url, deadline, cancel_event):
            if "/search/" in url:
                return json.dumps({"result": {"songs": [{
                    "id": CANDIDATE_ID, "name": self.item["title"],
                    "artists": [{"name": self.item["artist"]}], "duration": 60000,
                }]}})
            self.assertIn(f"/song/lyric?id={CANDIDATE_ID}&", url)
            self.assertIsNotNone(deadline)
            self.assertIsNotNone(cancel_event)
            if pause is not None:
                pause.block()
            return json.dumps({"lrc": {"lyric": NEW_LRC}, "tlyric": {"lyric": TRANSLATION}})

        self.enterContext(patch.object(netease, "_get_lyrics", side_effect=get))

    def prepare_pick(self, fetch_pause=None):
        self.stub_provider(fetch_pause)
        self.lyrics_path.parent.mkdir()
        self.lyrics_path.write_text(OLD_LRC, encoding="utf-8")
        loaded = self.api("/api/lrc", {"uid": self.uid})
        self.assertTrue(loaded["exists"])
        return {"uid": self.uid, "id": CANDIDATE_ID, "version": loaded["version"]}

    def assert_pick_unchanged(self):
        self.assertEqual(self.lyrics_path.read_text(encoding="utf-8"), OLD_LRC)
        self.assertFalse((LRC.LYRICS / "bak").exists())
        self.assertFalse(self.shared_cache_path.exists())
        self.assertEqual(LIB.resolve(self.uid), self.item)

    def test_song_payload_does_not_mutate_published_lyric_flags(self):
        self.prepare_pick()
        before = LIB.resolve(self.uid)
        self.assertFalse(before["has_lyric"])
        self.assertTrue(self.api(f"/api/song/{self.uid}")["lines"])
        self.assertEqual(LIB.resolve(self.uid), before)

    def prepare_match(self):
        self.stub_provider()
        self.shared_cache_path.parent.mkdir()
        self.old_cache = json.dumps({"lrc": OLD_LRC, "duration": 60}).encode()
        self.shared_cache_path.write_bytes(self.old_cache)

    def assert_match_unchanged(self):
        self.assertEqual(self.shared_cache_path.read_bytes(), self.old_cache)
        self.assertFalse(self.lyrics_path.exists())
        self.assertEqual(LIB.resolve(self.uid), self.item)
        self.assertNotIn("match_status", self.item)

    def prepare_rebuild(self):
        # Seed an obsolete record outside the scanning root, to exercise pruning as
        # well as publishing the recovered song. Only the latter is in the playlist.
        stale_audio = self.audio.parent.parent / "obsolete.wav"
        stale_audio.write_bytes(b"obsolete audio")
        self.stale_item = LIB._entry(stale_audio, "old")
        LIB._publish([self.stale_item])
        LIB.LAST_MISSING = [self.uid]
        self.enterContext(patch.object(LIB.PL, "all_uids", return_value=[self.uid]))
        LI.flush()
        FP.flush()
        self.old_indexes = LI.INDEX.read_bytes(), FP.INDEX.read_bytes()

    def assert_rebuild_unchanged(self):
        self.assertEqual((LI.INDEX.read_bytes(), FP.INDEX.read_bytes()), self.old_indexes)
        self.assertEqual(LI.paths_by_uid(), {self.stale_item["uid"]: [self.stale_item["file"]]})
        self.assertEqual(FP.paths_for_uids([self.uid]), {})
        self.assertEqual(LIB.snapshot(), [("0", self.stale_item)])
        self.assertEqual(LIB.LAST_MISSING, [self.uid])
        self.assertEqual(LI.meta(), {})

    def test_qq_rematch_and_pick_replace_document_without_old_translation(self):
        self.stub_provider()
        seed = self.api("/api/lrc", {"action": "import_lrc", "uid": self.uid, "text": OLD_LRC})
        self.assertTrue(seed["ok"], seed)
        rows = self.api("/api/lrc", {"uid": self.uid})["rows"]
        rows[0]["trans"] = "旧译文"
        saved = self.api("/api/lrc", {"action": "save_rows", "uid": self.uid,
                                      "version": seed["version"], "rows": rows})
        self.assertTrue(saved["ok"], saved)
        before = self.api('/api/lrc', {"uid": self.uid})
        self.assertEqual(before["rows"][0]["trans"], "旧译文")
        mid = "00QqRecord123"

        def qq(url, **kwargs):
            self.assertTrue(kwargs["https_only"])
            self.assertTrue(url.startswith("https://c.y.qq.com/"))
            if "/client_search_cp?" in url:
                return json.dumps({"code": 0, "data": {"song": {"list": [{
                    "songmid": mid, "songname": self.item["title"], "interval": 60,
                    "singer": [{"name": self.item["artist"]}],
                }]}}})
            self.assertIn(f"songmid={mid}&", url)
            return json.dumps({"retcode": 0, "lyric": NEW_LRC, "trans": TRANSLATION})

        with patch.object(LH, "fetch_text", side_effect=qq):
            # 正式 rematch 默认只查网易云。
            search = self.wait_terminal(self.start("rematch", uid=self.uid, duration=60))
            self.assertEqual(search["state"], "done", search)
            candidates = search["result"]["candidates"]
            self.assertEqual([(c["source"], c["id"]) for c in candidates],
                             [("netease", CANDIDATE_ID)])
            # QQ 仍保留为内部备用来源；页面不暴露入口，直接调用服务验证。
            direct = LYRICS.search_manual_candidates(
                self.item, 60, deadline=time.monotonic() + 10, cancel_event=None,
                multi_source=True)
            candidate = next(c for c in direct["candidates"] if c["source"] == "qq")
            path = self.start("pick", uid=self.uid, id=candidate["id"],
                              source=candidate["source"], version=before["version"])
            self.wait_terminal(path)
            result = self.assert_outcome(path, "done")
            self.assertEqual(result, {"ok": True, "uid": self.uid, "idx": "0", "lines": 3,
                                      "source": "qq", "source_id": mid})
        after = self.api('/api/lrc', {"uid": self.uid})
        self.assertNotEqual(after["version"], before["version"])
        lyrics = [row for row in after["rows"] if row["kind"] == "lyric"]
        self.assertEqual([row["text"] for row in lyrics], ["新しい歌詞", "白い雲", "青い空"])
        self.assertTrue(all(not row["trans"] for row in lyrics))
        self.assertFalse(self.shared_cache_path.exists())

    def test_pick_validates_source_and_provider_specific_id(self):
        for source, ident in (("mix", 123), ("netease", "00Qq"), ("qq", 123), ("qq", "x/y")):
            with self.subTest(source=source, ident=ident):
                status, result = self.api_response("/api/jobs", {"kind": "pick", "uid": self.uid,
                                                                 "source": source, "id": ident,
                                                                 "version": "none"})
                self.assertEqual(status, 400, result)

    def test_pick_cancel_before_gate_leaves_lyrics_and_backups_untouched(self):
        fields = self.prepare_pick()
        pause = self.pause_commit()
        with self.paused_job(pause, "pick", **fields) as path:
            self.cancel_while_paused(path, "validating")
        self.assertIsNone(self.assert_outcome(path, "canceled", "canceled"))
        self.assert_pick_unchanged()

    def test_pick_cancel_after_gate_returns_actual_success_and_publishes_lyrics(self):
        fields = self.prepare_pick()
        pause = self.pause_commit(after_gate=True)
        with self.paused_job(pause, "pick", **fields) as path:
            self.assert_pick_unchanged()
            self.cancel_while_paused(path, "saving", after_gate=True)
        self.assertEqual(self.assert_outcome(path, "done"),
                         {"ok": True, "uid": self.uid, "idx": "0", "lines": 3,
                          "source": "netease", "source_id": CANDIDATE_ID})
        loaded = self.api("/api/lrc", {"uid": self.uid})
        self.assertNotEqual(loaded["version"], fields["version"])
        lyrics = [row for row in loaded["rows"] if row["kind"] == "lyric"]
        self.assertEqual([row["text"] for row in lyrics], ["新しい歌詞", "白い雲", "青い空"])
        self.assertEqual(lyrics[0]["trans"], "新翻译")
        backup = LRC.store_backup(self.audio, self.uid)
        self.assertEqual(backup.read_text(encoding="utf-8"), OLD_LRC)
        self.assertFalse(self.shared_cache_path.exists())

    def test_pick_cancel_after_gate_does_not_hide_write_failure(self):
        fields = self.prepare_pick()
        pause = self.pause_commit(after_gate=True)
        with patch.object(LRC, "_atomic_write", side_effect=OSError("disk failed")) as write:
            with self.paused_job(pause, "pick", **fields) as path:
                self.cancel_while_paused(path, "saving", after_gate=True)
            write.assert_called_once()
        self.assertIsNone(self.assert_outcome(path, "failed", "pick_failed"))
        self.assertEqual(self.lyrics_path.read_text(encoding="utf-8"), OLD_LRC)

    def test_pick_rechecks_version_after_fetch_and_keeps_concurrent_edit(self):
        pause = Pause()
        fields = self.prepare_pick(fetch_pause=pause)
        with patch.object(JOBS, "begin_commit", wraps=JOBS.begin_commit) as gate:
            with self.paused_job(pause, "pick", **fields) as path:
                self.assertEqual(self.api(path)["stage"], "fetching")
                edit = self.api("/api/lrc", {"action": "import_lrc", "uid": self.uid,
                                             "version": fields["version"], "text": EDITED_LRC})
                self.assertTrue(edit["ok"], edit)
                self.assertNotEqual(edit["version"], fields["version"])
                edited = {p: p.read_bytes() for p in LRC.LYRICS.rglob("*") if p.is_file()}
            gate.assert_not_called()
        result = self.assert_outcome(path, "failed", "version_conflict")
        self.assertIs(result["conflict"], True)
        self.assertEqual(result["version"], edit["version"])
        self.assertEqual({p: p.read_bytes() for p in LRC.LYRICS.rglob("*") if p.is_file()}, edited)

    def test_pick_deadline_at_gate_leaves_lyrics_and_backups_untouched(self):
        self.use_fixed_clock()
        fields = self.prepare_pick()
        pause = self.pause_commit()
        with self.paused_job(pause, "pick", **fields) as path:
            self.now += 10  # Exactly the deadline, after successful fetch and validation.
        self.assertIsNone(self.assert_outcome(path, "failed", "timeout"))
        self.assert_pick_unchanged()

    def test_match_cancel_before_gate_preserves_shared_cache_and_library(self):
        self.prepare_match()
        pause = self.pause_commit()
        with self.paused_job(pause, "match", uid=self.uid) as path:
            self.cancel_while_paused(path, "fetching")
        self.assertIsNone(self.assert_outcome(path, "canceled", "canceled"))
        self.assert_match_unchanged()

    def test_match_cancel_after_gate_returns_actual_success_and_publishes_cache(self):
        self.prepare_match()
        pause = self.pause_commit(after_gate=True)
        with self.paused_job(pause, "match", uid=self.uid) as path:
            self.assert_match_unchanged()
            self.cancel_while_paused(path, "saving", after_gate=True)
        self.assertEqual(self.assert_outcome(path, "done"), {"uid": self.uid, "status": "ok"})
        cached = json.loads(self.shared_cache_path.read_bytes())
        self.assertEqual((cached["id"], cached["lrc"]), (CANDIDATE_ID, NEW_LRC))
        self.assertEqual(LIB.resolve(self.uid)["match_status"], "ok")
        self.assertTrue(LIB.resolve(self.uid)["has_lyric"])
        self.assertFalse(self.lyrics_path.exists())

    def test_match_deadline_at_gate_preserves_shared_cache_and_library(self):
        self.use_fixed_clock()
        self.prepare_match()
        pause = self.pause_commit()
        with self.paused_job(pause, "match", uid=self.uid) as path:
            self.now += 10
        self.assertIsNone(self.assert_outcome(path, "failed", "timeout"))
        self.assert_match_unchanged()

    def test_rebuild_cancel_before_gate_preserves_indexes_and_library(self):
        self.prepare_rebuild()
        pause = self.pause_commit()
        with self.paused_job(pause, "rebuild") as path:
            self.cancel_while_paused(path, "scanning")
        self.assertIsNone(self.assert_outcome(path, "canceled", "canceled"))
        self.assert_rebuild_unchanged()

    def test_rebuild_cancel_after_gate_returns_actual_success_and_publishes_indexes(self):
        self.prepare_rebuild()
        pause = self.pause_commit(after_gate=True)
        with self.paused_job(pause, "rebuild") as path:
            self.assert_rebuild_unchanged()
            self.cancel_while_paused(path, "committing", after_gate=True)
        self.assertEqual(self.assert_outcome(path, "done"),
                         {"ok": True, "library": 1, "missing": 0, "recovered": 1})
        self.assertEqual(LIB.LAST_MISSING, [])
        self.assertEqual(LIB.resolve(self.uid)["file"], str(self.audio))
        self.assertIsNone(LIB.resolve(self.stale_item["uid"]))
        index = json.loads(LI.INDEX.read_bytes())
        index_key = os.path.normcase(str(self.audio)) if os.name == "nt" else str(self.audio)
        self.assertEqual(list(index["records"]), [index_key])
        self.assertEqual(index["records"][index_key]["uid"], self.uid)
        self.assertEqual(index["records"][index_key]["file"], str(self.audio))
        self.assertEqual(index["meta"]["last_recovered"], 1)
        fingerprints = json.loads(FP.INDEX.read_bytes())
        self.assertEqual(fingerprints[str(self.audio)]["fp"], self.uid)
        self.assertNotIn(self.stale_item["file"], fingerprints)

    def test_rebuild_deadline_at_gate_preserves_indexes_and_library(self):
        self.use_fixed_clock()
        self.prepare_rebuild()
        pause = self.pause_commit()
        with self.paused_job(pause, "rebuild") as path:
            self.now += 10
        self.assertIsNone(self.assert_outcome(path, "failed", "timeout"))
        self.assert_rebuild_unchanged()

    def test_legacy_rematch_endpoint_keeps_sync_response_and_error_mapping(self):
        self.enterContext(patch.object(LYRICS, "search_manual_candidates", return_value={
            "stem": self.audio.stem, "candidates": [{"id": CANDIDATE_ID}], "status": "ok"
        }))
        status, result = self.api_response("/api/rematch", {"uid": self.uid, "duration": 60})
        self.assertEqual(status, 200)
        self.assertEqual(result, {"ok": True, "stem": self.audio.stem,
                                  "candidates": [{"id": CANDIDATE_ID}], "status": "ok"})
        self.assertEqual(JOBS.active("rematch"), [])

        self.enterContext(patch.object(LYRICS, "search_manual_candidates",
                                       side_effect=ManualSearchNetworkError("offline")))
        status, result = self.api_response("/api/rematch", {"uid": self.uid, "duration": 60})
        self.assertEqual(status, 200)
        self.assertEqual(result, {"ok": True, "stem": self.audio.stem,
                                  "candidates": [], "status": "network_error"})

    def test_legacy_rematch_wait_does_not_consume_general_http_slot(self):
        self.enterContext(patch.object(HTTP, "_SLOTS", threading.BoundedSemaphore(1)))
        pause = Pause()
        result = []

        def search(*args, **kwargs):
            pause.block()
            return {"stem": self.audio.stem, "candidates": [], "status": "no_match"}

        self.enterContext(patch.object(LYRICS, "search_manual_candidates", side_effect=search))
        self.enterContext(patch.object(HTTP.SVC_AUDIO, "action", return_value={"ok": True}))
        req = {"uid": self.uid}
        thread = threading.Thread(target=lambda: result.append(self.api_response("/api/rematch", req)),
                                  daemon=True)
        thread.start()
        try:
            self.assertTrue(pause.entered.wait(WAIT))
            self.assertEqual(self.api_response("/api/rematch", req)[0], 503)
            self.assertEqual(self.api_response("/api/native_audio", {"action": "events"})[0], 200)
            self.assertEqual(self.api_response("/api/jobs/active")[0], 200)
        finally:
            pause.release.set()
            thread.join(WAIT)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], 200)
        self.assertEqual(self.api_response("/api/rematch", req)[0], 200)

    def test_legacy_pick_endpoint_rejects_invalid_input_with_http_400(self):
        fields = self.prepare_pick()
        cases = (
            ({**fields, "uid": "unknown"}, "没有这首歌"),
            ({"uid": self.uid, "version": fields["version"]}, "缺少参数：id"),
            ({**fields, "id": "invalid"}, "无效的候选 id"),
            ({**fields, "id": 0}, "无效的候选 id"),
            ({**fields, "id": True}, "字段类型错误：id"),
            ({**fields, "id": False}, "字段类型错误：id"),
        )
        for request, error in cases:
            with self.subTest(request=request):
                status, result = self.api_response("/api/pick", request)
                self.assertEqual((status, result), (400, {"ok": False, "error": error}))
        self.assertEqual(JOBS.active("pick"), [])
        self.assert_pick_unchanged()

    def test_legacy_pick_endpoint_preserves_version_conflict_http_409(self):
        fields = self.prepare_pick()
        self.lyrics_path.write_text(EDITED_LRC, encoding="utf-8")
        status, result = self.api_response("/api/pick", {
            "uid": fields["uid"], "id": fields["id"], "version": fields["version"]
        })
        self.assertEqual(status, 409)
        self.assertFalse(result["ok"])
        self.assertTrue(result["conflict"])
        self.assertIn("version", result)
        self.assertEqual(self.lyrics_path.read_text(encoding="utf-8"), EDITED_LRC)
        self.assertFalse((LRC.LYRICS / "bak").exists())

    def test_legacy_playlist_match_returns_pending_at_commit_gate(self):
        self.prepare_match()
        pause = self.pause_commit(after_gate=True)
        response = {}

        def lazy_match(item, *, deadline, cancel_event, checkpoint, on_stage, begin_commit):
            on_stage("saving")
            begin_commit()
            pause.block()
            item["match_status"] = "ok"
            return "ok"

        with patch.object(LYRICS, "lazy_match", side_effect=lazy_match):
            thread = threading.Thread(target=lambda: response.setdefault(
                "value", self.api_response("/api/pl", {"action": "match", "uid": self.uid})),
                daemon=True)
            try:
                thread.start()
                self.assertTrue(pause.entered.wait(WAIT))
                thread.join(WAIT)
                self.assertFalse(thread.is_alive())
            finally:
                pause.release.set()
                thread.join(WAIT)
        status, payload = response["value"]
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload.get("pending"), payload)
        self.assertEqual(payload["stage"], "saving", payload)
        self.assertIn("lists", payload)
        self.assertEqual(payload["job_id"], JOBS.active("match")[0]["id"])
        self.assertEqual(self.wait_terminal(f'/api/jobs/{payload["job_id"]}') ["state"], "done")

    def test_legacy_pick_endpoint_returns_pending_after_commit_gate(self):
        fields = self.prepare_pick()
        pause = self.pause_commit(after_gate=True)
        response = {}

        def call_legacy_pick():
            response["value"] = self.api_response("/api/pick", {
                "uid": fields["uid"], "id": fields["id"], "version": fields["version"]
            })

        thread = threading.Thread(target=call_legacy_pick, daemon=True)
        try:
            thread.start()
            self.assertTrue(pause.entered.wait(WAIT))
            # The old synchronous endpoint returns promptly at the irreversible
            # boundary; the shared job continues and owns final publication.
            thread.join(WAIT)
            self.assertFalse(thread.is_alive())
        finally:
            pause.release.set()
            thread.join(WAIT)
        status, payload = response["value"]
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["pending"])
        self.assertEqual(payload["stage"], "saving")
        self.assertRegex(payload["job_id"], r"^[0-9a-f]{32}$")
        final = self.wait_terminal(f'/api/jobs/{payload["job_id"]}')
        self.assertEqual((final["state"], final["error_code"]), ("done", None))
        loaded = self.api("/api/lrc", {"uid": self.uid})
        self.assertNotEqual(loaded["version"], fields["version"])

    def test_waveform_get_only_reads_cache_and_job_publishes_the_hit(self):
        pause = Pause()
        self.enterContext(patch.multiple(WAVE, RATE=100, STEP=0.02))
        audio_stat = self.audio.stat()
        expected = {"duration": 0.02, "step": 0.02, "peaks": [[-0.5, 0.25]],
                    "audio_size": audio_stat.st_size, "audio_mtime": audio_stat.st_mtime_ns}
        wave_url = f"/api/wave/{self.uid}"

        def decode(request, remaining):
            self.assertEqual(request.source, "mix")
            pause.block()
            return expected

        with patch.object(WAVE, "_decode", side_effect=decode) as decoder:
            miss = self.api(wave_url)
            self.assertEqual(miss, {"ok": True, "pending": True, "source": "mix", "key": miss["key"]})
            decoder.assert_not_called()
            self.assertEqual(JOBS.active("waveform"), [])
            self.assertFalse(WAVE.cache_path(self.audio).exists())
            with self.paused_job(pause, "waveform", uid=self.uid, source="mix") as path:
                self.assertEqual(self.api(path)["stage"], "decoding")
                self.assertEqual(self.api(wave_url), miss)
                self.assertEqual(self.start("waveform", uid=self.uid, source="mix"), path)
            result = self.assert_outcome(path, "done")
            self.assertEqual(result, {"uid": self.uid, "key": miss["key"], "source": "mix"})
            key_url = f'{wave_url}?src=mix&key={result["key"]}'
            self.assertEqual(self.api(key_url), {**expected, "ok": True, "source": "mix",
                                                "key": result["key"]})
            self.audio.write_bytes(b"replacement audio is a different size")
            self.assertEqual(self.api(key_url)["error_code"], "audio_changed")
            second_miss = self.api(wave_url)
            self.assertIs(second_miss["pending"], True)
            self.assertNotEqual(second_miss["key"], result["key"])
            decoder.assert_called_once()
