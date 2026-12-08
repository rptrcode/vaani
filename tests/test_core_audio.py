"""Unit tests for vaani.core.audio_backend and play_audio_file orchestration."""

from __future__ import annotations

import io
import json
import signal as sig_mod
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


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


class _FakeProc:
    def __init__(self, returncode: int = 0, stderr: bytes = b"", polls_before_exit: int = 0) -> None:
        self.returncode = returncode
        self._polls_left = polls_before_exit
        self._done = False
        self.stdout = io.BytesIO(b"")
        self.stderr = io.BytesIO(stderr)
        self.terminated = False
        self.killed = False
        self.signals: list[int] = []

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def poll(self) -> int | None:
        if self._done or self.terminated or self.killed:
            return self.returncode
        if self._polls_left > 0:
            self._polls_left -= 1
            return None
        self._done = True
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self._done = True
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self._done = True

    def kill(self) -> None:
        self.killed = True
        self._done = True


class TestAudioBackendHelpers(unittest.TestCase):
    def test_normalize_mac(self) -> None:
        self.assertEqual(audio_mod.normalize_mac("00:11:22:33:44:55"), "00:11:22:33:44:55")
        self.assertEqual(audio_mod.normalize_mac("00-11-22-33-44-55"), "00:11:22:33:44:55")
        with self.assertRaises(RuntimeError):
            audio_mod.normalize_mac("not-a-mac")

    def test_format_duration(self) -> None:
        self.assertEqual(audio_mod.format_duration(None), "unknown")
        self.assertEqual(audio_mod.format_duration(42), "42s")
        self.assertEqual(audio_mod.format_duration(902.4), "15m 02s")
        self.assertEqual(audio_mod.format_duration(3910), "1h 05m 10s")

    def test_find_bluetooth_sink_pipewire_and_pulseaudio(self) -> None:
        pipewire_out = (
            "2598\talsa_output.pci-0000_00_1f.3.HiFi__Speaker__sink\tPipeWire\ts32le\tSUSPENDED\n"
            "2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\ts16le\tIDLE\n"
        )
        self.assertEqual(
            audio_mod.find_bluetooth_sink_in_pactl_output("00:11:22:33:44:55", pipewire_out),
            "bluez_output.00_11_22_33_44_55.1",
        )

        pulse_out = "3\tbluez_sink.00_11_22_33_44_55.a2dp_sink\tmodule-bluez5-device.c\ts16le\tRUNNING\n"
        self.assertEqual(
            audio_mod.find_bluetooth_sink_in_pactl_output("00:11:22:33:44:55", pulse_out),
            "bluez_sink.00_11_22_33_44_55.a2dp_sink",
        )

        self.assertIsNone(
            audio_mod.find_bluetooth_sink_in_pactl_output("AA:BB:CC:DD:EE:FF", pipewire_out)
        )

    def test_list_paired_bluetooth_devices(self) -> None:
        raw = (
            "Device 00:11:22:33:44:55 Echo Dot-Test\n"
            "Device 11:22:33:44:55:66 Bluetooth Speaker\n"
        )
        with mock.patch("shutil.which", return_value="/usr/bin/bluetoothctl"):
            devices = audio_mod.list_paired_bluetooth_devices(run_fn=lambda *a, **kw: _cp(stdout=raw))
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].mac, "00:11:22:33:44:55")
        self.assertEqual(devices[0].name, "Echo Dot-Test")


class TestBluetoothAudioBackend(unittest.TestCase):
    def test_full_lifecycle_connect_restore_sink_stream_and_disconnect(self) -> None:
        commands: list[list[str]] = []
        popen_cmds: list[list[str]] = []
        sleeps: list[float] = []
        state = {"connected": False, "sink_polls": 0}

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if cmd[:2] == ["ffprobe", "-v"]:
                return _cp(stdout="905.2\n")
            if cmd == ["pactl", "get-default-sink"]:
                return _cp(stdout="alsa_output.laptop_speaker\n")
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n" if state["connected"] else "Connected: no\n")
            if cmd[:2] == ["bluetoothctl", "connect"]:
                state["connected"] = True
                return _cp(stdout="Connection successful\n")
            if cmd[:2] == ["bluetoothctl", "disconnect"]:
                state["connected"] = False
                return _cp(stdout="Successful disconnected\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                state["sink_polls"] += 1
                if state["sink_polls"] == 1:
                    return _cp(stdout="2598\talsa_output.laptop_speaker\tPipeWire\n")
                return _cp(
                    stdout=(
                        "2598\talsa_output.laptop_speaker\tPipeWire\n"
                        "2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n"
                    )
                )
            return _cp()

        def fake_popen(cmd, **kwargs):
            popen_cmds.append(cmd)
            return _FakeProc(returncode=0)

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "story_15min.mp3"
            mp3.write_bytes(b"fake-mp3-data")

            backend = audio_mod.BluetoothAudioBackend(
                {
                    "mac_address": "00:11:22:33:44:55",
                    "device_name": "Echo Dot-Test",
                    "auto_connect": True,
                    "disconnect_after": True,
                    "post_connect_delay_seconds": 2.5,
                    "restore_default_sink": True,
                    "sink_volume_percent": 85,
                },
                run_fn=fake_run,
                popen_fn=fake_popen,
                sleep_fn=sleeps.append,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3))

        self.assertEqual(res.backend, "bluetooth")
        self.assertEqual(res.sink, "bluez_output.00_11_22_33_44_55.1")
        self.assertTrue(res.connected_by_us)
        self.assertTrue(res.disconnected_after)
        self.assertFalse(res.stopped_early)
        self.assertAlmostEqual(res.duration_seconds or 0.0, 905.2, places=1)

        self.assertIn(["pactl", "set-default-sink", "alsa_output.laptop_speaker"], commands)
        self.assertIn(["pactl", "set-sink-mute", "bluez_output.00_11_22_33_44_55.1", "0"], commands)
        self.assertIn(
            ["pactl", "set-sink-volume", "bluez_output.00_11_22_33_44_55.1", "85%"],
            commands,
        )
        self.assertIn(["bluetoothctl", "disconnect", "00:11:22:33:44:55"], commands)
        self.assertIn(2.5, sleeps)

        self.assertEqual(popen_cmds[0][0], "ffmpeg")
        self.assertEqual(popen_cmds[1][0], "pw-cat")
        self.assertIn("--target=bluez_output.00_11_22_33_44_55.1", popen_cmds[1])

    def test_already_connected_skips_connect_and_keep_connected(self) -> None:
        commands: list[list[str]] = []
        sleeps: list[float] = []

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
            return _cp()

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "clip.mp3"
            mp3.write_bytes(b"fake")

            backend = audio_mod.BluetoothAudioBackend(
                {
                    "mac_address": "00:11:22:33:44:55",
                    "device_name": "Echo Dot-Test",
                    "post_connect_delay_seconds": 3.0,
                    "disconnect_after": True,
                },
                run_fn=fake_run,
                popen_fn=lambda *a, **kw: _FakeProc(returncode=0),
                sleep_fn=sleeps.append,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3), disconnect_after=False)

        self.assertFalse(res.connected_by_us)
        self.assertFalse(res.disconnected_after)
        self.assertNotIn(["bluetoothctl", "connect", "00:11:22:33:44:55"], commands)
        self.assertNotIn(["bluetoothctl", "disconnect", "00:11:22:33:44:55"], commands)
        self.assertNotIn(3.0, sleeps)

    def test_early_stop_terminates_processes_and_disconnects(self) -> None:
        commands: list[list[str]] = []
        procs: list[_FakeProc] = []
        checks = {"count": 0}

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
            return _cp()

        def fake_popen(cmd, **kwargs):
            p = _FakeProc(returncode=0, polls_before_exit=10)
            procs.append(p)
            return p

        def stop_after_one_tick() -> bool:
            checks["count"] += 1
            return checks["count"] >= 2

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "long.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {"mac_address": "00:11:22:33:44:55", "disconnect_after": True},
                run_fn=fake_run,
                popen_fn=fake_popen,
                sleep_fn=lambda _s: None,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3), stop_event_fn=stop_after_one_tick)

        self.assertTrue(res.stopped_early)
        self.assertTrue(res.disconnected_after)
        self.assertTrue(all(p.terminated for p in procs))
        self.assertIn(["bluetoothctl", "disconnect", "00:11:22:33:44:55"], commands)

    def test_pause_and_resume_sends_sigstop_and_sigcont(self) -> None:
        procs: list[_FakeProc] = []
        tick = {"n": 0}

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
            return _cp()

        def fake_popen(cmd, **kwargs):
            p = _FakeProc(returncode=0, polls_before_exit=8)
            procs.append(p)
            return p

        def pause_sequence() -> bool:
            tick["n"] += 1
            return tick["n"] in {1, 2}

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "pausable.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {"mac_address": "00:11:22:33:44:55", "disconnect_after": False},
                run_fn=fake_run,
                popen_fn=fake_popen,
                sleep_fn=lambda _s: None,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3), pause_event_fn=pause_sequence)

        self.assertFalse(res.stopped_early)
        self.assertEqual(len(procs), 2)
        for p in procs:
            self.assertIn(sig_mod.SIGSTOP, p.signals)
            self.assertIn(sig_mod.SIGCONT, p.signals)

    def test_prefers_pw_cat_with_dont_reconnect_and_dont_fallback(self) -> None:
        popen_cmds: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
            return _cp()

        def fake_popen(cmd, **kwargs):
            popen_cmds.append(cmd)
            return _FakeProc(returncode=0, polls_before_exit=1)

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "pinned.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {"mac_address": "00:11:22:33:44:55", "disconnect_after": False},
                run_fn=fake_run,
                popen_fn=fake_popen,
                sleep_fn=lambda _s: None,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            backend.play(str(mp3))

        pw_cmd = next(c for c in popen_cmds if c[0] == "pw-cat")
        self.assertIn("--playback", pw_cmd)
        self.assertIn("--raw", pw_cmd)
        self.assertIn("--format=s16", pw_cmd)
        self.assertIn("--target=bluez_output.00_11_22_33_44_55.1", pw_cmd)
        props_idx = pw_cmd.index("-P") + 1
        self.assertIn("node.dont-reconnect = true", pw_cmd[props_idx])
        self.assertIn("node.dont-fallback = true", pw_cmd[props_idx])
        self.assertEqual(pw_cmd[-1], "-")

        # Also verify fallback to paplay when pw-cat is unavailable
        popen_cmds.clear()
        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "fallback.mp3"
            mp3.write_bytes(b"fake")
            backend_pa = audio_mod.BluetoothAudioBackend(
                {"mac_address": "00:11:22:33:44:55", "disconnect_after": False},
                run_fn=fake_run,
                popen_fn=fake_popen,
                sleep_fn=lambda _s: None,
                which_fn=lambda name: None if name == "pw-cat" else f"/usr/bin/{name}",
            )
            backend_pa.play(str(mp3))

        pa_cmd = next(c for c in popen_cmds if c[0] == "paplay")
        self.assertIn("--property=node.dont-reconnect=true", pa_cmd)
        self.assertIn("--property=node.dont-fallback=true", pa_cmd)

    def test_stale_connected_session_auto_reconnects_to_recover_sink(self) -> None:
        state = {"reconnected": False}
        commands: list[list[str]] = []
        now = {"t": 0.0}

        def fake_monotonic() -> float:
            now["t"] += 2.0
            return now["t"]

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd[:2] == ["bluetoothctl", "connect"]:
                state["reconnected"] = True
                return _cp(stdout="Connection successful\n")
            if cmd == ["pactl", "list", "short", "sinks"]:
                if state["reconnected"]:
                    return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
                return _cp(stdout="42\talsa_output.pci.analog-stereo\tPipeWire\n")
            return _cp()

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "recover.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {
                    "mac_address": "00:11:22:33:44:55",
                    "disconnect_after": False,
                    "sink_wait_seconds": 2,
                },
                run_fn=fake_run,
                popen_fn=lambda cmd, **kw: _FakeProc(returncode=0),
                sleep_fn=lambda _s: None,
                monotonic_fn=fake_monotonic,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3))

        self.assertEqual(res.sink, "bluez_output.00_11_22_33_44_55.1")
        self.assertTrue(res.connected_by_us)
        self.assertIn(["bluetoothctl", "disconnect", "00:11:22:33:44:55"], commands)
        self.assertIn(["bluetoothctl", "connect", "00:11:22:33:44:55"], commands)

    def test_br_connection_refused_falls_back_to_alexa_connect_command(self) -> None:
        state = {"connected": False}
        alexa_cmds: list[str] = []

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n" if state["connected"] else "Connected: no\n")
            if cmd[:2] == ["bluetoothctl", "connect"]:
                return _cp(
                    stdout="Failed to connect: org.bluez.Error.Failed br-connection-refused\n",
                    returncode=1,
                )
            if cmd == ["pactl", "list", "short", "sinks"]:
                return _cp(stdout="2640\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
            return _cp()

        def fake_alexa_connect(cmd: str) -> None:
            alexa_cmds.append(cmd)
            state["connected"] = True

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "fallback.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {
                    "mac_address": "00:11:22:33:44:55",
                    "connect_retries": 1,
                    "alexa_connect_command": "connect bluetooth",
                    "disconnect_after": False,
                },
                run_fn=fake_run,
                popen_fn=lambda *a, **kw: _FakeProc(returncode=0),
                sleep_fn=lambda _s: None,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            backend.alexa_connect_fn = fake_alexa_connect
            res = backend.play(str(mp3))

        self.assertEqual(alexa_cmds, ["connect bluetooth"])
        self.assertTrue(res.connected_by_us)
        self.assertEqual(res.sink, "bluez_output.00_11_22_33_44_55.1")

    def test_wait_for_sink_activates_a2dp_profile_when_card_starts_off(self) -> None:
        state = {"profile_set": False}
        commands: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if cmd[:2] == ["bluetoothctl", "info"]:
                return _cp(stdout="Connected: yes\n")
            if cmd == ["pactl", "list", "short", "cards"]:
                return _cp(stdout="3826\tbluez_card.00_11_22_33_44_55\tmodule-bluez5-device.c\n")
            if cmd == ["pactl", "set-card-profile", "bluez_card.00_11_22_33_44_55", "a2dp-sink"]:
                state["profile_set"] = True
                return _cp()
            if cmd == ["pactl", "list", "short", "sinks"]:
                if state["profile_set"]:
                    return _cp(stdout="3827\tbluez_output.00_11_22_33_44_55.1\tPipeWire\n")
                return _cp(stdout="2598\talsa_output.laptop_speaker\tPipeWire\n")
            return _cp()

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3 = Path(tmpdir) / "a2dp.mp3"
            mp3.write_bytes(b"fake")
            backend = audio_mod.BluetoothAudioBackend(
                {"mac_address": "00:11:22:33:44:55", "disconnect_after": False},
                run_fn=fake_run,
                popen_fn=lambda *a, **kw: _FakeProc(returncode=0),
                sleep_fn=lambda _s: None,
                which_fn=lambda name: f"/usr/bin/{name}",
            )
            res = backend.play(str(mp3))

        self.assertEqual(res.sink, "bluez_output.00_11_22_33_44_55.1")
        self.assertIn(
            ["pactl", "set-card-profile", "bluez_card.00_11_22_33_44_55", "a2dp-sink"],
            commands,
        )

    def test_future_backend_factory_raises_not_implemented(self) -> None:
        with self.assertRaises(NotImplementedError):
            audio_mod.create_audio_backend({"audio": {"backend": "mymedia"}})
        with self.assertRaises(NotImplementedError):
            audio_mod.create_audio_backend({"audio": {"backend": "alexa_skill"}})
        with self.assertRaises(RuntimeError):
            audio_mod.create_audio_backend({"audio": {"backend": "unknown_xyz"}})

    def test_play_audio_with_ha_volume_and_chimes_order(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            mp3 = tmp / "podcast.mp3"
            mp3.write_bytes(b"fake-audio")

            events: list[str] = []

            def fake_call_service(self, domain, service, payload):
                events.append(f"{domain}.{service}")
                return {}

            class _StubBackend(audio_mod.AudioBackend):
                name = "bluetooth"

                def describe_plan(self, source, **kwargs):
                    return {
                        "backend": "bluetooth",
                        "source": str(Path(source).resolve()),
                        "duration_seconds": 900.0,
                        "duration_label": "15m 00s",
                        "mac_address": "00:11:22:33:44:55",
                        "device_name": "Echo Dot-Test",
                        "auto_connect": True,
                        "disconnect_after": True,
                        "restore_default_sink": True,
                        "sink_volume_percent": None,
                    }

                def play(self, source, **kwargs):
                    events.append("bluetooth.play")
                    return audio_mod.AudioPlaybackResult(
                        backend="bluetooth",
                        source=str(Path(source).resolve()),
                        duration_seconds=900.0,
                        device="Echo Dot-Test (00:11:22:33:44:55)",
                        sink="bluez_output.00_11_22_33_44_55.1",
                        connected_by_us=True,
                        disconnected_after=True,
                    )

            with (
                mock.patch.object(ha_mod.HomeAssistantClient, "call_service", fake_call_service),
                mock.patch.object(audio_mod, "create_audio_backend", return_value=_StubBackend()),
            ):
                ha_mod.play_audio_file(
                    cfg_path,
                    str(mp3),
                    volume_level=0.6,
                    chimes_before=1,
                    chimes_after=1,
                    sleep_fn=lambda _s: None,
                )

        self.assertEqual(
            events,
            [
                "media_player.volume_set",
                "alexa_devices.send_sound",
                "bluetooth.play",
                "alexa_devices.send_sound",
            ],
        )


if __name__ == "__main__":
    unittest.main()
