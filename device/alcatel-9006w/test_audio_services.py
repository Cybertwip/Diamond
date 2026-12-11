#!/usr/bin/env python3
"""Exercise real mixer policy with an injected ALSA transcript, no hardware."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("diamond_audio", Path(__file__).parent / "applications/audio.py")
audio = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audio)


class Mixer:
    def __init__(self):
        self.controls = {name: ["INTEGER", 60] for name in audio.DIGITAL}
        self.controls.update({name: ["BOOLEAN", "off"] for name in audio.MUTE})
        self.enums = {}
        self.writes = []
        self.fail = None
        self.maximum = 124

    def __call__(self, index, op, name, value=None):
        if index != 0 or name not in self.controls:
            raise RuntimeError("unavailable: " + name)
        kind, old = self.controls[name]
        if op == "cset":
            if name == self.fail:
                self.fail = None
                raise RuntimeError("injected I/O failure")
            if kind == "ENUMERATED":
                choices = self.enums[name]
                if value in choices:
                    stored = str(choices.index(value))
                elif str(value).isdecimal() and 0 <= int(value) < len(choices):
                    stored = str(value)
                else:
                    raise RuntimeError("invalid ALSA enum: " + str(value))
            elif kind == "BOOLEAN":
                if value not in ("on", "off", "0", "1"):
                    raise RuntimeError("invalid ALSA boolean: " + str(value))
                stored = value
            else:
                stored = value
            self.writes.append((name, value))
            self.controls[name][1] = stored
        bounds = f",min=0,max={self.maximum},step=0" if kind == "INTEGER" else ""
        items = "".join(f"  ; Item #{i} '{v}'\n" for i, v in enumerate(self.enums.get(name, [])))
        return f"numid=1,iface=MIXER,name='{name}'\n  ; type={kind},access=rw---R--,values=1{bounds}\n{items}  : values={self.controls[name][1]}\n"

    def media_controls(self):
        # Linux 6.12 msm8916-wcd-digital/analog and q6routing controls. Real
        # amixer cget returns enum indices; cset accepts the displayed items.
        for name in ("RX1 MIX1 INP1", "RX2 MIX1 INP1", "RX3 MIX1 INP1"):
            self.enums[name] = ["ZERO", "IIR1", "IIR2", "RX1", "RX2", "RX3"]
        self.enums["RDAC2 MUX"] = ["RX1", "RX2"]
        for name in ("HPHL", "HPHR"):
            self.enums[name] = ["ZERO", "Switch"]
        for name in self.enums:
            self.controls[name] = ["ENUMERATED", "0"]
        for name in ("PRI_MI2S_RX Audio Mixer MultiMedia1", "SPK DAC Switch"):
            self.controls[name] = ["BOOLEAN", "off"]
        return self


class AudioPolicyTests(unittest.TestCase):
    def test_card_discovery_works_without_proc_and_rejects_unrelated_or_mismatched_control(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            devices = root / "snd"
            devices.mkdir()
            (devices / "controlC2").touch()
            with patch.object(audio, "PROC_CARDS", root / "missing-cards"), patch.object(audio, "SOUND_DEVICES", devices):
                with patch.object(audio, "control_card", return_value=(2, "Diamond-Pixi7")):
                    self.assertEqual(audio.card(), 2)
                for value in ((0, "Diamond-Pixi7"), (2, "HDMI"), (2, "Other-Pixi7")):
                    with patch.object(audio, "control_card", return_value=value), self.assertRaisesRegex(RuntimeError, "proc interface"):
                        audio.card()

    def test_proc_and_control_discovery_deduplicate_and_no_card_reports_registration_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            devices = root / "snd"
            devices.mkdir()
            (devices / "controlC0").touch()
            cards = root / "cards"
            cards.write_text(" 0 [DiamondPixi7   ]: qcom - Diamond-Pixi7\n")
            with patch.object(audio, "PROC_CARDS", cards), patch.object(audio, "SOUND_DEVICES", devices):
                with patch.object(audio, "control_card", return_value=(0, "Diamond-Pixi7")):
                    self.assertEqual(audio.card(), 0)
                cards.write_text("--- no soundcards ---\n")
                with patch.object(audio, "control_card", side_effect=OSError("not ready")), self.assertRaisesRegex(RuntimeError, "has not registered"):
                    audio.card()

    def test_missing_card_failure_saves_dependency_diagnostics_without_mixer_writes(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(audio, "RUN", root), patch.object(audio, "card", side_effect=RuntimeError("QDSP6 missing")), \
                 patch.object(audio, "dependency_status", return_value={"alsa_proc_available": True, "apr_devices": []}), \
                 patch.object(audio.os, "getuid", return_value=0), patch.object(audio.os, "geteuid", return_value=0), \
                 patch.object(audio, "mixer") as mixer, self.assertRaisesRegex(RuntimeError, "QDSP6 missing"):
                audio.main(["status"])
            data = json.loads((root / "status.json").read_text())
            self.assertFalse(data["available"])
            self.assertEqual(data["dependencies"]["apr_devices"], [])
            mixer.assert_not_called()

    def test_gain_never_exceeds_verified_zero_db(self):
        mixer = Mixer()
        with patch.object(audio, "mixer", mixer):
            audio.set_gain(0, 84, False)
            for value in (85, -1, True):
                with self.assertRaises(RuntimeError):
                    audio.set_gain(0, value, False)
        self.assertEqual([v for n, v in mixer.writes if n in audio.DIGITAL], [84, 84, 84])

    def test_absolute_gain_coalescing_uses_only_changed_controls(self):
        mixer = Mixer()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(audio, "RUN", root), patch.object(audio, "STATE", root / "settings.json"), \
                 patch.object(audio, "card", return_value=0), patch.object(audio, "mixer", mixer), \
                 patch.object(audio, "load_native_alsa", return_value=None):
                result = audio.action("set", 76)
                self.assertEqual(result["levels"], [76] * 3)
                self.assertEqual(result["level_percent"], 90)
                self.assertEqual(mixer.writes, [(name, 76) for name in audio.DIGITAL])
                self.assertEqual(audio.settings(), {"level": 76, "muted": False})
                mixer.writes.clear()
                audio.action("set", 76)
                self.assertEqual(mixer.writes, [])

    def test_absolute_set_validates_before_hardware_access(self):
        with patch.object(audio, "card") as card:
            for value in (-1, 85, 124, True, "30", None):
                with self.subTest(value=value), self.assertRaises(RuntimeError):
                    audio.action("set", value)
            card.assert_not_called()
        for arg in ("-1", "+1", "85", "124", "", "1.0", " 1", "٣", "000"):
            with self.subTest(arg=arg), self.assertRaises(SystemExit):
                audio.parse_action(["set", arg])
        self.assertEqual(audio.parse_action(["set", "84"]), ("set", 84))
        self.assertEqual(audio.parse_action(["up"]), ("up", None))
        for args in ([], ["set"], ["up", "20"], ["set", "1", "2"]):
            with self.assertRaises(SystemExit):
                audio.parse_action(args)

    def test_absolute_set_unmutes_and_preserves_rollback(self):
        mixer = Mixer()
        for name in audio.MUTE: mixer.controls[name][1] = "on"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(audio, "RUN", root), patch.object(audio, "STATE", root / "settings.json"), \
                 patch.object(audio, "card", return_value=0), patch.object(audio, "mixer", mixer), \
                 patch.object(audio, "load_native_alsa", return_value=None):
                original = {k: list(v) for k, v in mixer.controls.items()}
                mixer.fail = audio.MUTE[1]
                with self.assertRaises(RuntimeError):
                    audio.action("set", 80)
                self.assertEqual(mixer.controls, original)
                self.assertFalse((root / "settings.json").exists())
                self.assertFalse(audio.action("set", 80)["muted"])

    def test_native_transaction_validates_coalesces_and_rolls_back(self):
        class Controls:
            def __init__(self):
                self.values = {name: 60 if name in audio.DIGITAL else 1 for name in (*audio.DIGITAL, *audio.MUTE)}
                self.writes = []
                self.fail = None
            def read(self, name):
                return self.values[name]
            def write(self, name, value):
                self.writes.append((name, value))
                self.values[name] = value
                if name == self.fail:
                    self.fail = None
                    raise RuntimeError("injected failure after write")
        controls = Controls()
        old = controls.values.copy()
        controls.fail = audio.MUTE[1]
        with self.assertRaisesRegex(RuntimeError, "injected failure"):
            audio.apply_native_gain(controls, 72)
        self.assertEqual(controls.values, old)
        controls.writes.clear()
        with self.assertRaises(RuntimeError):
            audio.apply_native_gain(controls, 85)
        self.assertEqual(controls.writes, [])
        audio.apply_native_gain(controls, 72)
        self.assertEqual(len(controls.writes), 6)
        controls.writes.clear()
        audio.apply_native_gain(controls, 72)
        self.assertEqual(controls.writes, [])

    def test_native_backend_reports_confirmed_absolute_gain_without_amixer(self):
        with patch.object(audio, "load_native_alsa", return_value=object()), \
             patch.object(audio, "NativeControls", return_value=object()) as control, \
             patch.object(audio, "apply_native_gain") as apply_gain, \
             patch.object(audio, "mixer") as subprocess_mixer:
            result = audio.set_absolute_gain(0, 72)
            self.assertEqual(result["backend"], "native-alsa")
            self.assertEqual(result["levels"], [72]*3)
            self.assertFalse(result["muted"])
            apply_gain.assert_called_once_with(control.return_value, 72)
            subprocess_mixer.assert_not_called()

    def test_native_backend_never_falls_back_after_failed_transaction(self):
        with patch.object(audio, "load_native_alsa", return_value=object()), \
             patch.object(audio, "NativeControls", side_effect=RuntimeError("hardware unavailable")), \
             patch.object(audio, "set_gain") as fallback, self.assertRaisesRegex(RuntimeError, "hardware unavailable"):
            audio.set_absolute_gain(0, 70)
        fallback.assert_not_called()

    def test_changed_driver_bounds_cause_no_writes(self):
        mixer = Mixer()
        mixer.maximum = 127
        with patch.object(audio, "mixer", mixer), self.assertRaises(RuntimeError):
            audio.set_gain(0, 60, False)
        self.assertEqual(mixer.writes, [])

    def test_missing_mute_control_does_not_partially_set_volume(self):
        mixer = Mixer()
        del mixer.controls[audio.MUTE[-1]]
        with patch.object(audio, "mixer", mixer), self.assertRaises(RuntimeError):
            audio.set_gain(0, 80, False)
        self.assertEqual(mixer.writes, [])

    def test_gain_io_error_restores_previous_controls(self):
        mixer = Mixer()
        mixer.fail = audio.MUTE[1]
        before = {k: list(v) for k, v in mixer.controls.items()}
        with patch.object(audio, "mixer", mixer), self.assertRaises(RuntimeError):
            audio.set_gain(0, 76, True)
        self.assertEqual(mixer.controls, before)

    def test_real_dapm_names_select_speaker_and_headphones(self):
        mixer = Mixer().media_controls()
        with patch.object(audio, "mixer", mixer):
            audio.route(0, False)
            self.assertEqual(mixer.controls["SPK DAC Switch"][1], "on")
            self.assertEqual(mixer.controls["HPHL"][1], "0")
            audio.route(0, True)
        self.assertEqual(mixer.controls["SPK DAC Switch"][1], "off")
        self.assertEqual(mixer.controls["HPHL"][1], "1")
        self.assertEqual(mixer.controls["HPHR"][1], "1")
        self.assertIn(("HPHL", "ZERO"), mixer.writes)
        self.assertIn(("HPHR", "Switch"), mixer.writes)

    def test_headphone_boolean_words_are_rejected_by_native_enum_fixture(self):
        mixer = Mixer().media_controls()
        for value in ("on", "off"):
            with self.assertRaisesRegex(RuntimeError, "invalid ALSA enum"):
                mixer(0, "cset", "HPHL", value)

    def test_changed_route_schema_causes_no_partial_writes(self):
        mixer = Mixer().media_controls()
        mixer.controls["HPHL"] = ["BOOLEAN", "off"]
        with patch.object(audio, "mixer", mixer), self.assertRaisesRegex(RuntimeError, "HPHL"):
            audio.route(0, False)
        self.assertEqual(mixer.writes, [])

    def test_route_write_error_restores_real_numeric_enum_values(self):
        mixer = Mixer().media_controls()
        mixer.fail = "SPK DAC Switch"
        before = {name: list(value) for name, value in mixer.controls.items()}
        with patch.object(audio, "mixer", mixer), self.assertRaisesRegex(RuntimeError, "I/O failure"):
            audio.route(0, True)
        self.assertEqual(mixer.controls, before)

    def test_media_snapshot_does_not_claim_voice_route(self):
        with patch.object(audio, "mixer", Mixer()):
            self.assertFalse(audio.snapshot(0)["voice_route_configured"])

    def test_settings_validate_bounds_and_preserve_private_file(self):
        with tempfile.TemporaryDirectory() as d, patch.object(audio, "STATE", Path(d)/"audio.json"):
            audio.save({"level": 80, "muted": True})
            self.assertEqual(audio.settings(), {"level": 80, "muted": True})
            self.assertEqual(audio.STATE.stat().st_mode & 0o777, 0o600)
            audio.STATE.write_text('{"level":124,"muted":false}')
            self.assertEqual(audio.settings()["level"], audio.INITIAL)

    def test_mixer_lock_is_root_private_and_refuses_symlink(self):
        with tempfile.TemporaryDirectory() as d, patch.object(audio, "RUN", Path(d)):
            with audio.locked_control():
                self.assertEqual((Path(d)/"control.lock").stat().st_mode & 0o777, 0o600)
            (Path(d)/"control.lock").unlink()
            (Path(d)/"control.lock").symlink_to(Path(d)/"unrelated")
            with self.assertRaises(OSError), audio.locked_control():
                pass
            self.assertFalse((Path(d)/"unrelated").exists())


if __name__ == "__main__":
    unittest.main()
