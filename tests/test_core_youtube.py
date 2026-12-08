"""Unit tests for vaani.core.youtube and playlist playback orchestration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from vaani.core import audio_backend as audio_mod  # noqa: E402
from vaani.core import home_assistant as ha_mod  # noqa: E402
from vaani.core import youtube as yt_mod  # noqa: E402


class _FakeTextProc:
    def __init__(
        self,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        polls_before_exit: int = 0,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self._polls_left = polls_before_exit
        self._done = False
        self.terminated = False

    def poll(self) -> int | None:
        if self._done or self.terminated:
            return self.returncode
        if self._polls_left > 0:
            self._polls_left -= 1
            return None
        self._done = True
        return self.returncode

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if not self._done and self._polls_left > 0:
            self._polls_left -= 1
            raise subprocess.TimeoutExpired(cmd="yt-dlp", timeout=timeout or 0.25)
        self._done = True
        return self._stdout, self._stderr

    def terminate(self) -> None:
        self.terminated = True
        self._done = True

    def wait(self, timeout: float | None = None) -> int:
        self._done = True
        return self.returncode

    def kill(self) -> None:
        self.terminated = True
        self._done = True


class TestYouTubeHelpers(unittest.TestCase):
    def test_is_url(self) -> None:
        self.assertTrue(yt_mod.is_url("https://www.youtube.com/watch?v=5fkGxjPul5I"))
        self.assertTrue(yt_mod.is_url("http://youtu.be/5fkGxjPul5I"))
        self.assertFalse(yt_mod.is_url("/home/user/Music/song.mp3"))
        self.assertFalse(yt_mod.is_url("Raghuvamsa Sudha [5fkGxjPul5I].mp3"))

    def test_extract_youtube_video_id(self) -> None:
        self.assertEqual(
            yt_mod.extract_youtube_video_id("https://www.youtube.com/watch?v=5fkGxjPul5I&list=RD123"),
            "5fkGxjPul5I",
        )
        self.assertEqual(
            yt_mod.extract_youtube_video_id("https://youtu.be/5fkGxjPul5I?t=12"),
            "5fkGxjPul5I",
        )
        self.assertEqual(
            yt_mod.extract_youtube_video_id("https://music.youtube.com/watch?v=abcDEF12345"),
            "abcDEF12345",
        )
        self.assertEqual(
            yt_mod.extract_youtube_video_id("https://www.youtube.com/shorts/xyz98765432"),
            "xyz98765432",
        )
        self.assertEqual(
            yt_mod.extract_youtube_video_id("https://www.youtube.com/live/liveID12345"),
            "liveID12345",
        )
        self.assertIsNone(
            yt_mod.extract_youtube_video_id("https://www.youtube.com/playlist?list=PL123456")
        )
        self.assertIsNone(yt_mod.extract_youtube_video_id("https://example.com/audio.mp3"))

    def test_find_cached_mp3_in_uploader_subfolder_with_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            uploader_dir = cache_dir / "Carnatic Violin Classics"
            uploader_dir.mkdir(parents=True)
            mp3 = uploader_dir / "Raghuvamsa Sudha-రఘువంశ సుధాంబుధి [5fkGxjPul5I].mp3"
            mp3.write_bytes(b"fake-mp3")

            found = yt_mod.find_cached_mp3(cache_dir, "5fkGxjPul5I")
            self.assertEqual(found, mp3)
            self.assertIsNone(yt_mod.find_cached_mp3(cache_dir, "nonexistent1"))

    def test_prune_cache_removes_oldest_and_empty_uploader_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            u1 = cache_dir / "UploaderA"
            u2 = cache_dir / "UploaderB"
            u1.mkdir()
            u2.mkdir()
            old_file = u1 / "Track 1 [id111111111].mp3"
            new_file = u2 / "Track 2 [id222222222].mp3"
            old_file.write_bytes(b"a")
            new_file.write_bytes(b"b")
            os.utime(old_file, (1000, 1000))
            os.utime(new_file, (2000, 2000))

            self.assertEqual(yt_mod.prune_cache(cache_dir, None), 0)
            self.assertTrue(old_file.exists())

            self.assertEqual(yt_mod.prune_cache(cache_dir, 1), 1)
            self.assertFalse(old_file.exists())
            self.assertFalse(u1.exists())
            self.assertTrue(new_file.exists())


class TestYouTubeExtraction(unittest.TestCase):
    def test_resolve_url_entries_instant_cache_hit_skips_yt_dlp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            uploader_dir = cache_dir / "TN Krishnan"
            uploader_dir.mkdir()
            mp3 = uploader_dir / "Raghuvamsa Sudha [5fkGxjPul5I].mp3"
            mp3.write_bytes(b"mp3")

            entries = yt_mod.resolve_url_entries(
                "https://www.youtube.com/watch?v=5fkGxjPul5I",
                cache_dir,
                allow_playlist=False,
                fetch_metadata_on_cache_hit=False,
                popen_fn=mock.MagicMock(side_effect=AssertionError("Should not run yt-dlp")),
            )

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].cached_path, mp3)
        self.assertEqual(entries[0].uploader, "TN Krishnan")

    def test_resolve_playlist_entries_flat_playlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            u_dir = cache_dir / "ScienceChannel"
            u_dir.mkdir()
            cached_mp3 = u_dir / "Track One [vid11111111].mp3"
            cached_mp3.write_bytes(b"cached")

            playlist_json = json.dumps(
                {
                    "_type": "playlist",
                    "entries": [
                        {
                            "id": "vid11111111",
                            "title": "Track One",
                            "uploader": "ScienceChannel",
                            "duration": 300,
                            "url": "vid11111111",
                        },
                        {
                            "id": "vid22222222",
                            "title": "Track Two",
                            "channel": "MusicChannel",
                            "duration": 900,
                            "webpage_url": "https://www.youtube.com/watch?v=vid22222222",
                        },
                    ],
                }
            )
            seen_cmds: list[list[str]] = []

            def fake_popen(cmd, **kwargs):
                seen_cmds.append(cmd)
                return _FakeTextProc(stdout=playlist_json)

            entries = yt_mod.resolve_url_entries(
                "https://www.youtube.com/playlist?list=PL999",
                cache_dir,
                allow_playlist=True,
                popen_fn=fake_popen,
                which_fn=lambda _: "/usr/local/bin/yt-dlp",
            )

        self.assertIn("--flat-playlist", seen_cmds[0])
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].url, "https://www.youtube.com/watch?v=vid11111111")
        self.assertEqual(entries[0].cached_path, cached_mp3)
        self.assertIsNone(entries[1].cached_path)
        self.assertEqual(entries[1].uploader, "MusicChannel")

    def test_fetch_or_get_cached_mp3_downloads_into_uploader_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            out_file = cache_dir / "TN Krishnan" / "Raghuvamsa Sudha [5fkGxjPul5I].mp3"
            seen_cmds: list[list[str]] = []

            def fake_popen(cmd, **kwargs):
                seen_cmds.append(cmd)
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(b"downloaded-mp3")
                return _FakeTextProc(stdout=f"{out_file}\n")

            entry = yt_mod.MediaEntry(
                url="https://www.youtube.com/watch?v=5fkGxjPul5I",
                video_id="5fkGxjPul5I",
                title="Raghuvamsa Sudha",
            )
            track = yt_mod.fetch_or_get_cached_mp3(
                entry,
                cache_dir,
                audio_quality="0",
                popen_fn=fake_popen,
                which_fn=lambda _: "/usr/local/bin/yt-dlp",
            )

            self.assertIsNotNone(track)
            assert track is not None
            self.assertFalse(track.from_cache)
            self.assertEqual(track.path, out_file.resolve())
            self.assertEqual(track.uploader, "TN Krishnan")
            self.assertIn("--no-playlist", seen_cmds[0])
            self.assertIn("--audio-format", seen_cmds[0])
            self.assertIn("mp3", seen_cmds[0])
            self.assertIn("--embed-thumbnail", seen_cmds[0])
            self.assertIn("--convert-thumbnails", seen_cmds[0])
            self.assertIn("jpg", seen_cmds[0])
            self.assertIn("--embed-metadata", seen_cmds[0])
            o_idx = seen_cmds[0].index("-o")
            self.assertIn("%(uploader,channel|Unknown)s", seen_cmds[0][o_idx + 1])

    def test_fetch_cancelled_mid_download_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            ticks = {"n": 0}

            def stop_soon() -> bool:
                ticks["n"] += 1
                return ticks["n"] >= 2

            proc = _FakeTextProc(polls_before_exit=20)
            entry = yt_mod.MediaEntry(
                url="https://www.youtube.com/watch?v=5fkGxjPul5I",
                video_id="5fkGxjPul5I",
                title="Long Video",
            )
            res = yt_mod.fetch_or_get_cached_mp3(
                entry,
                cache_dir,
                popen_fn=lambda *a, **kw: proc,
                sleep_fn=lambda _s: None,
                which_fn=lambda _: "/usr/local/bin/yt-dlp",
                stop_event_fn=stop_soon,
            )

        self.assertIsNone(res)
        self.assertTrue(proc.terminated)

    def test_run_cancellable_drains_large_stdout_without_deadlock(self) -> None:
        rc, stdout, stderr, stopped = yt_mod._run_cancellable(
            [sys.executable, "-c", "import sys; sys.stdout.write('A' * 300000)"],
            timeout=10.0,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(stopped)
        self.assertEqual(len(stdout), 300000)
        self.assertEqual(stderr, "")


class TestYouTubePlaybackIntegration(unittest.TestCase):
    def test_playlist_sequential_playback_keeps_bt_open_until_last_track(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cache_dir = tmp / "yt_cache"
            cfg["audio"]["youtube"]["cache_dir"] = str(cache_dir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

            t1_path = cache_dir / "UploaderOne" / "First [id111111111].mp3"
            t2_path = cache_dir / "UploaderTwo" / "Second [id222222222].mp3"
            t1_path.parent.mkdir(parents=True)
            t1_path.write_bytes(b"cached-1")

            entries = [
                yt_mod.MediaEntry(
                    url="https://www.youtube.com/watch?v=id111111111",
                    video_id="id111111111",
                    title="First",
                    uploader="UploaderOne",
                    cached_path=t1_path,
                ),
                yt_mod.MediaEntry(
                    url="https://www.youtube.com/watch?v=id222222222",
                    video_id="id222222222",
                    title="Second",
                    uploader="UploaderTwo",
                    cached_path=None,
                ),
            ]

            play_calls: list[tuple[str, bool | None]] = []

            class _StubBTBackend(audio_mod.AudioBackend):
                name = "bluetooth"
                device_name = "Echo Dot-Test"
                mac = "00:11:22:33:44:55"
                auto_connect = True
                disconnect_after = True
                restore_default_sink = True

                def play(self, source, *, disconnect_after=None, **kwargs):
                    play_calls.append((source, disconnect_after))
                    return audio_mod.AudioPlaybackResult(
                        backend="bluetooth",
                        source=source,
                        duration_seconds=120.0,
                        device="Echo Dot-Test (00:11:22:33:44:55)",
                        sink="bluez_output.00_11_22_33_44_55.1",
                        connected_by_us=len(play_calls) == 1,
                        disconnected_after=bool(disconnect_after),
                    )

            def fake_fetch(entry, cdir, **kwargs):
                if entry.cached_path:
                    return yt_mod.ResolvedAudioTrack(
                        path=entry.cached_path,
                        title=entry.title,
                        uploader=entry.uploader,
                        video_id=entry.video_id,
                        from_cache=True,
                        source_url=entry.url,
                    )
                t2_path.parent.mkdir(parents=True, exist_ok=True)
                t2_path.write_bytes(b"downloaded-2")
                return yt_mod.ResolvedAudioTrack(
                    path=t2_path,
                    title=entry.title,
                    uploader=entry.uploader,
                    video_id=entry.video_id,
                    from_cache=False,
                    source_url=entry.url,
                )

            with (
                mock.patch.object(audio_mod, "create_audio_backend", return_value=_StubBTBackend()),
                mock.patch.object(yt_mod, "resolve_url_entries", return_value=entries),
                mock.patch.object(yt_mod, "fetch_or_get_cached_mp3", side_effect=fake_fetch),
            ):
                res = ha_mod.play_audio_file(
                    cfg_path,
                    "https://www.youtube.com/playlist?list=PLTEST",
                    allow_playlist=True,
                    keep_cache=False,
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(
                play_calls,
                [
                    (str(t1_path), False),
                    (str(t2_path), True),
                ],
            )
            self.assertEqual(len(res["played_tracks"]), 2)
            self.assertTrue(t1_path.exists())
            self.assertFalse(t2_path.exists())

    def test_list_cached_tracks_filter_and_non_repeating_random(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            (cache_dir / "Anand Audio").mkdir()
            (cache_dir / "TN Krishnan").mkdir()
            f1 = cache_dir / "Anand Audio" / "Karabuu Telugu Song [niW4eQ6aASI].mp3"
            f2 = cache_dir / "TN Krishnan" / "Raghuvamsa Sudha [5fkGxjPul5I].mp3"
            f3 = cache_dir / "TN Krishnan" / "Vatapi Ganapatim [abc12345678].mp3"
            f1.write_bytes(b"1" * 1024)
            f2.write_bytes(b"2" * 2048)
            f3.write_bytes(b"3" * 3072)

            all_tracks = yt_mod.list_cached_tracks(cache_dir)
            self.assertEqual(len(all_tracks), 3)
            self.assertEqual([t.uploader for t in all_tracks], ["Anand Audio", "TN Krishnan", "TN Krishnan"])
            self.assertEqual(all_tracks[0].title, "Karabuu Telugu Song")
            self.assertEqual(all_tracks[0].video_id, "niW4eQ6aASI")

            filtered_u = yt_mod.list_cached_tracks(cache_dir, uploader="krishnan")
            self.assertEqual(len(filtered_u), 2)

            filtered_q = yt_mod.list_cached_tracks(cache_dir, query="karabuu")
            self.assertEqual(len(filtered_q), 1)
            self.assertEqual(filtered_q[0].path, f1.resolve())

            two = [all_tracks[0], all_tracks[1]]
            picked = yt_mod.pick_random_cached_track(two, last_path=str(two[0].path))
            self.assertEqual(picked.path, two[1].path)

            with self.assertRaises(RuntimeError):
                yt_mod.pick_random_cached_track([])


if __name__ == "__main__":
    unittest.main()
