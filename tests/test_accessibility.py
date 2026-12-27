import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from elite_access.accessibility import AccessibilityEngine, CRITICAL, GUI_FOCUS, ROLES, NativeSourceContract
from elite_access.i18n import use_language
from elite_access.protocol import Observation


class AccessibilityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(use_language('ko'))
        self.now = datetime(2026, 11, 3, 10, tzinfo=timezone.utc)
        self.seq = 0
        self.contract = NativeSourceContract("build", "verified-fixture-producer", "a" * 64, "b" * 64,
                                             frozenset({"control-to-localized-label"}))
        self.engine = AccessibilityEngine(now=lambda: self.now, trusted_native_sources=[self.contract])

    def obs(self, source="status", payload=None, kind="Status", **changes):
        self.seq += 1
        data = dict(build_id="build", session_id="run", seq=self.seq,
                    observed_at=self.now.isoformat(), source=source, kind=kind,
                    payload={"timestamp": self.now.isoformat(), "event": "Status", "Flags": 0} if payload is None else payload)
        data.update(changes)
        return Observation(**data)

    def status(self, **data):
        return self.obs(payload={"timestamp": self.now.isoformat(), "event": "Status", **data})

    def native(self, label="게임 시작", generation=1, **changes):
        state = dict(screen_id="main", control_id="start", role="button", label=label,
                     focused=True, selected=None, enabled=True, visible=True, position=1, count=3,
                     generation=generation, source="native", observed_at=self.now.isoformat())
        state.update(changes)
        proof = dict(producer_id=self.contract.producer_id, producer_sha256="a" * 64,
                     binding_contract_sha256="b" * 64, binding_id="control-to-localized-label",
                     build_id="build", session_id="run", source_kind="runtime-binding",
                     control_id=state["control_id"], control_owner="control-model", label_owner="localized-model",
                     generation=generation, label_sha256=hashlib.sha256(label.encode()).hexdigest())
        return self.obs("native", {"state": state, "provenance": proof}, "semantic_state")

    def test_status_unknown_missing_and_high_bits_do_not_warn(self):
        for data in ({}, {"Flags": 0}, {"Flags": 1 << 31}, {"Flags": 1 << 48}, {"Flags2": 1 << 40}):
            self.assertEqual(self.engine.consume(self.status(**data)), [])
        for bad in (-1, True, 2**64, "524288"):
            self.assertEqual(self.engine.consume(self.status(Flags=bad)), [])
            self.assertIn("invalid_payload", self.engine.last_rejection)

    def test_explicit_alert_bits_priority_duplicate_and_rearm(self):
        flags = (1 << 19) | (1 << 20) | (1 << 31)
        messages = self.engine.consume(self.status(Flags=flags))
        self.assertEqual([message.key for message in messages], ["status:overheating", "status:low_fuel"])
        self.assertEqual(messages[0].priority, CRITICAL)
        self.assertEqual(self.engine.consume(self.status(Flags=flags)), [])
        self.engine.consume(self.status(Flags=0))
        self.assertEqual(len(self.engine.consume(self.status(Flags=flags))), 2)

    def test_foot_warning_requires_on_foot_flag(self):
        self.assertEqual(self.engine.consume(self.status(Flags2=(1 << 6) | (1 << 7))), [])
        messages = self.engine.consume(self.status(Flags2=1 | (1 << 6) | (1 << 7)))
        self.assertEqual({m.key for m in messages}, {"status:low_oxygen", "status:low_health"})

    def test_gui_focus_describes_panel_not_selected_control(self):
        messages = self.engine.consume(self.status(Flags=0, GuiFocus=6))
        self.assertEqual([m.text for m in messages], ["Galaxy Map"])
        self.assertIsNone(self.engine.semantic_state)
        self.assertEqual(self.engine.consume(self.status(Flags=0, GuiFocus=99)), [])

    def test_no_stale_or_future_official_event(self):
        for delta in (-60, 5):
            timestamp = (self.now + timedelta(seconds=delta)).isoformat()
            self.assertEqual(self.engine.consume(self.obs(payload={"event": "Status", "timestamp": timestamp, "Flags": 1 << 20})), [])
        self.assertEqual(self.engine.consume(self.obs(payload={"event": "Status", "Flags": 1 << 20})), [])

    def test_sequence_session_build_and_clock_guards(self):
        first = self.status(Flags=0)
        self.engine.consume(first)
        self.assertEqual(self.engine.consume(first), [])
        self.assertEqual(self.engine.last_rejection, "sequence_not_increasing")
        self.assertEqual(self.engine.consume(self.obs(session_id="foreign")), [])
        self.assertEqual(self.engine.last_rejection, "session_changed")
        self.assertEqual(self.engine.consume(self.obs(build_id="other")), [])
        self.assertEqual(self.engine.last_rejection, "build_changed")
        self.assertEqual(self.engine.consume(self.obs(observed_at=(self.now - timedelta(seconds=1)).isoformat())), [])
        self.assertEqual(self.engine.last_rejection, "observation_time_reversed")

    def test_snapshot_expires_and_explicit_session_reset(self):
        self.engine.consume(self.status(Flags=0))
        self.assertIsNotNone(self.engine.status_snapshot())
        self.now += timedelta(seconds=6)
        self.assertIsNone(self.engine.status_snapshot())
        self.engine.reset_session("build", "new-run")
        self.assertIsNone(self.engine.status_snapshot())
        self.assertTrue(self.engine.consume(self.obs(session_id="new-run", payload={"event": "Status", "timestamp": self.now.isoformat(), "Flags": 1 << 20})))

    def test_snapshot_age_uses_game_timestamp_not_just_reader_time(self):
        self.engine.consume(self.obs(payload={"event": "Status", "Flags": 0,
            "timestamp": (self.now - timedelta(seconds=4)).isoformat()}))
        self.assertIsNotNone(self.engine.status_snapshot())
        self.now += timedelta(seconds=2)
        self.assertIsNone(self.engine.status_snapshot())

    def test_last_known_is_separate_from_current_and_keeps_original_time(self):
        event = self.status(Flags=1 << 24, Fuel={"FuelMain": 2.0})
        self.engine.consume(event)
        self.now += timedelta(seconds=125)
        self.assertIsNone(self.engine.status_snapshot())
        self.assertEqual(self.engine.status_availability(), "expired")
        previous = self.engine.last_known_status_snapshot()
        self.assertEqual(previous.freshness, "last_known")
        self.assertEqual(previous.age_seconds, 125)
        self.assertEqual(previous.source_timestamp, event.payload["timestamp"])
        self.assertEqual(previous.observed_at, event.observed_at)
        self.assertEqual((previous.build_id, previous.session_id), ("build", "run"))
        previous.payload["Fuel"]["FuelMain"] = 999
        self.assertEqual(self.engine.last_known_status_snapshot().payload["Fuel"]["FuelMain"], 2.0)
        self.assertIsNone(self.engine.status_snapshot())

    def test_last_known_age_includes_game_timestamp_age_at_reception(self):
        stamp = (self.now - timedelta(seconds=4)).isoformat()
        self.engine.consume(self.obs(payload={"timestamp": stamp, "event": "Status", "Flags": 0}))
        self.now += timedelta(seconds=10)
        self.assertEqual(self.engine.last_known_status_snapshot().age_seconds, 14)
        self.assertEqual(self.engine.last_known_status_snapshot().payload["timestamp"], stamp)

    def test_old_or_nonofficial_snapshot_never_seeds_last_known(self):
        stale = (self.now - timedelta(seconds=30)).isoformat()
        self.engine.consume(self.obs(payload={"timestamp": stale, "event": "Status", "Flags": 1 << 20}))
        self.assertIsNone(self.engine.last_known_status_snapshot())
        for source in ("visual", "fixture", "system", "input"):
            self.engine.consume(self.obs(source, {"timestamp": self.now.isoformat(), "event": "Status", "Flags": 1 << 20}))
            self.assertIsNone(self.engine.last_known_status_snapshot())

    def test_rejected_old_update_does_not_replace_last_known_or_create_warning(self):
        accepted = self.status(Flags=1 << 24, Fuel={"FuelMain": 2.0})
        self.engine.consume(accepted)
        self.now += timedelta(seconds=120)
        stale = {"event": "Status", "timestamp": accepted.payload["timestamp"], "Flags": 1 << 20}
        self.assertEqual(self.engine.consume(self.obs(payload=stale)), [])
        self.assertEqual(self.engine.last_rejection, "official_event_stale_or_future")
        self.assertEqual(self.engine.last_known_status_snapshot().payload["Flags"], 1 << 24)

    def test_session_end_and_reset_discard_all_status_history(self):
        self.engine.consume(self.status(Flags=1 << 20))
        self.engine.consume(self.native())
        self.engine.end_session()
        self.assertFalse(self.engine.session_active)
        self.assertIsNone(self.engine.status_snapshot())
        self.assertIsNone(self.engine.last_known_status_snapshot())
        self.assertIsNone(self.engine.semantic_state)
        self.assertEqual(self.engine.consume(self.status(Flags=1 << 20)), [])
        self.assertEqual(self.engine.last_rejection, "session_ended")
        self.engine.reset_session("build", "next-run")
        self.assertTrue(self.engine.session_active)
        self.assertIsNone(self.engine.last_known_status_snapshot())
        self.assertTrue(self.engine.consume(self.obs(session_id="next-run", payload={
            "event": "Status", "timestamp": self.now.isoformat(), "Flags": 1 << 20})))

    def test_fresh_shutdown_ends_cache_but_stale_shutdown_does_not(self):
        self.engine.consume(self.status(Flags=0))
        stale = (self.now - timedelta(seconds=60)).isoformat()
        self.engine.consume(self.obs("journal", {"event": "Shutdown", "timestamp": stale}, "Shutdown"))
        self.assertTrue(self.engine.session_active)
        self.assertIsNotNone(self.engine.last_known_status_snapshot())
        self.engine.consume(self.obs("journal", {"event": "Shutdown", "timestamp": self.now.isoformat()}, "Shutdown"))
        self.assertFalse(self.engine.session_active)
        self.assertIsNone(self.engine.last_known_status_snapshot())

    def test_visual_fixture_and_arbitrary_native_claim_cannot_speak(self):
        for source in ("visual", "fixture", "system", "input"):
            self.assertEqual(self.engine.consume(self.obs(source, {"verified": True, "label": "test"})), [])
        untrusted = AccessibilityEngine(now=lambda: self.now)
        self.assertEqual(untrusted.consume(self.native()), [])
        self.assertEqual(untrusted.last_rejection, "native_producer_not_enrolled")

    def test_native_binding_owner_evidence_and_duplicate(self):
        first = self.native()
        messages = self.engine.consume(first)
        self.assertEqual(len(messages), 1)
        self.assertIn("게임 시작", messages[0].text)
        self.assertEqual(self.engine.consume(self.native()), [])
        missing_owner = self.native()
        del missing_owner.payload["provenance"]["label_owner"]
        self.assertEqual(self.engine.consume(missing_owner), [])
        altered = self.native()
        altered.payload["state"]["label"] = "another item"
        self.assertEqual(self.engine.consume(altered), [])
        self.assertEqual(self.engine.last_rejection, "native_label_proof_mismatch")

    def test_native_generation_exit_and_reentry(self):
        self.engine.consume(self.native(generation=4))
        self.assertEqual(self.engine.consume(self.native(generation=3)), [])
        self.assertEqual(self.engine.last_rejection, "native_generation_stale")
        exit_obs = self.native(generation=4, visible=False, focused=False).to_dict()
        exit_obs["kind"] = "semantic_exit"
        self.engine.consume(exit_obs)
        self.assertIsNone(self.engine.semantic_state)
        self.assertEqual(self.engine.consume(self.native(generation=4)), [])
        self.assertEqual(self.engine.last_rejection, "native_generation_already_closed")
        self.assertEqual(len(self.engine.consume(self.native(generation=5))), 1)
        self.now += timedelta(seconds=6)
        self.assertIsNone(self.engine.semantic_state)

    def test_native_wrong_binding_artifact_cannot_open_speech(self):
        altered = self.native()
        altered.payload["provenance"]["binding_contract_sha256"] = "c" * 64
        altered.payload["verified"] = True
        self.assertEqual(self.engine.consume(altered), [])
        self.assertEqual(self.engine.last_rejection, "native_provenance_mismatch")

    def test_replay_has_explicit_nonlive_messages(self):
        engine = AccessibilityEngine(live=False, now=lambda: self.now + timedelta(days=1))
        messages = engine.consume(self.status(Flags=1 << 19))
        self.assertEqual(len(messages), 1)
        self.assertFalse(messages[0].live_eligible)

    def test_journal_new_event_and_duplicate(self):
        payload = {"timestamp": self.now.isoformat(), "event": "FSDJump", "StarSystem": "Sol"}
        messages = self.engine.consume(self.obs("journal", payload, "FSDJump"))
        self.assertEqual(messages[0].text, "Sol에 도착했습니다")
        self.engine.consume(self.obs("journal", {"timestamp": self.now.isoformat(), "event": "Music"}, "Music"))
        self.assertEqual(self.engine.consume(self.obs("journal", payload, "FSDJump")), [])
        old = dict(payload, timestamp=(self.now - timedelta(minutes=5)).isoformat())
        self.assertEqual(self.engine.consume(self.obs("journal", old, "FSDJump")), [])

    def test_stale_loadgame_does_not_wipe_newer_status_balance(self):
        # Status.json reports newer balance at T=0; older LoadGame (T=-1s) must not wipe it.
        status_ts = self.now
        stale_lg_ts = self.now - timedelta(seconds=1)
        self.engine.consume(self.status(Flags=(1 << 24) | 1, Balance=39798))
        self.assertEqual(self.engine.read_state("commander.balance").value, 39798.0)

        self.engine.consume(self.obs("journal", {
            "event": "LoadGame", "timestamp": stale_lg_ts.isoformat(),
            "Ship": "SideWinder", "Credits": 21127,
        }, "LoadGame"))
        bal = self.engine.read_state("commander.balance")
        self.assertEqual(bal.status, "current")
        self.assertEqual(bal.value, 39798.0)

        # A newer LoadGame (T=+10s) supersedes the older Status.json balance cleanly.
        self.now = status_ts + timedelta(seconds=10)
        self.engine.consume(self.obs("journal", {
            "event": "LoadGame", "timestamp": self.now.isoformat(),
            "Ship": "SideWinder", "Credits": 50000,
        }, "LoadGame"))
        bal2 = self.engine.read_state("commander.balance")
        self.assertEqual(bal2.status, "current")
        self.assertEqual(bal2.value, 50000.0)

    def test_status_availability_avoids_deepcopy(self):
        import copy
        from unittest.mock import patch

        self.assertEqual(self.engine.status_availability(), "unavailable")
        self.engine.consume(self.status(Flags=1 << 24, Fuel={"FuelMain": 2.0}))
        with patch.object(copy, "deepcopy", side_effect=AssertionError("status_availability must not deepcopy")):
            self.assertEqual(self.engine.status_availability(), "current")
            self.now += timedelta(seconds=6)
            self.assertEqual(self.engine.status_availability(), "expired")

    def test_consume_official_reuses_origin_canonical_digest(self):
        import json
        from unittest.mock import patch
        from elite_access import accessibility as acc_mod, state_catalog as sc_mod
        from elite_access.official_data import OfficialOrigin, OfficialSample

        run_id = "1" * 32
        self.engine.bind_official_reader("status", run_id)
        self.engine.bind_official_reader("journal", run_id)
        ts = self.now.isoformat().replace("+00:00", "Z")
        status_payload = {"event": "Status", "timestamp": ts, "Flags": 1 << 24}
        status_raw = json.dumps(status_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        status_sha = hashlib.sha256(status_raw).hexdigest()
        status_origin = OfficialOrigin(
            source="status", reader_run_id=run_id, path="C:\\fake\\Status.json",
            device_id="0x1", file_id="0x2", identity_method="os.fstat.st_dev_st_ino",
            continuity_epoch=1, continuity_reason="initial", start_offset=0, end_offset=len(status_raw),
            raw_sha256=status_sha, canonical_payload_sha256=status_sha,
            read_started_monotonic_ns=10, read_completed_monotonic_ns=20,
            read_completed_at=ts, revision=1,
        )
        status_sample = OfficialSample(status_payload, status_origin)
        journal_payload = {"event": "FSDJump", "timestamp": ts, "StarSystem": "Sol"}
        journal_raw = json.dumps(journal_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        journal_sha = hashlib.sha256(journal_raw).hexdigest()
        journal_origin = OfficialOrigin(
            source="journal", reader_run_id=run_id, path="C:\\fake\\Journal.log",
            device_id="0x1", file_id="0x3", identity_method="os.fstat.st_dev_st_ino",
            continuity_epoch=1, continuity_reason="initial", start_offset=0, end_offset=len(journal_raw),
            raw_sha256=journal_sha, canonical_payload_sha256=journal_sha,
            read_started_monotonic_ns=30, read_completed_monotonic_ns=40,
            read_completed_at=ts, revision=1,
        )
        journal_sample = OfficialSample(journal_payload, journal_origin)

        with patch.object(acc_mod, "_canonical_digest", side_effect=AssertionError("should reuse origin sha256")), \
                patch.object(sc_mod, "_canonical_digest", side_effect=AssertionError("should reuse origin sha256")):
            self.engine.consume_official(self.obs("status", status_payload, "Status"), status_sample)
            self.assertEqual(self.engine.read_state("context.vehicle").value, "ship")
            msgs = self.engine.consume_official(self.obs("journal", journal_payload, "FSDJump"), journal_sample)
            self.assertEqual([m.text for m in msgs], ["Sol에 도착했습니다"])

    def test_mission_completed_includes_reward_in_single_message(self):
        payload = {
            "timestamp": self.now.isoformat(), "event": "MissionCompleted",
            "MissionID": 7, "LocalisedName": "Data Run", "Reward": 25000,
        }
        msgs = self.engine.consume(self.obs("journal", payload, "MissionCompleted"))
        self.assertEqual([m.text for m in msgs], ["미션 완료, Data Run, 보상 25,000 크레딧"])

    def test_mission_failed_announces_warning_and_falls_back_to_active_mission_name(self):
        from elite_access.accessibility import WARNING

        self.engine.consume(self.obs("journal", {
            "timestamp": self.now.isoformat(), "event": "MissionAccepted",
            "MissionID": 99, "LocalisedName": "Courier Run",
        }, "MissionAccepted"))
        self.now += timedelta(seconds=1)
        msgs_ko = self.engine.consume(self.obs("journal", {
            "timestamp": self.now.isoformat(), "event": "MissionFailed",
            "MissionID": 99, "Name": "$Mission_Courier_name;",
        }, "MissionFailed"))
        self.assertEqual([m.text for m in msgs_ko], ["미션 실패, Courier Run"])
        self.assertEqual(msgs_ko[0].priority, WARNING)
        self.assertEqual(msgs_ko[0].key, "journal:MissionFailed")

        with use_language("en"):
            self.now += timedelta(seconds=1)
            msgs_en = self.engine.consume(self.obs("journal", {
                "timestamp": self.now.isoformat(), "event": "MissionFailed",
                "MissionID": 100, "LocalisedName": "Data Delivery",
            }, "MissionFailed"))
            self.assertEqual([m.text for m in msgs_en], ["Mission failed, Data Delivery"])
            self.assertEqual(msgs_en[0].priority, WARNING)

    def test_transient_status_invalidation_does_not_repeat_unchanged_gui_focus(self):
        # First valid Status sets GuiFocus=0 ("패널 포커스 없음").
        msgs = self.engine.consume(self.status(Flags=1 << 24, GuiFocus=0))
        self.assertEqual([m.text for m in msgs], ["패널 포커스 없음"])

        # Transient 0-byte Status.json invalidation clears live status, but next valid
        # Status with unchanged GuiFocus=0 must NOT re-announce "패널 포커스 없음".
        self.engine.invalidate_official_source("status", "invalid_status_snapshot")
        self.now += timedelta(seconds=1)
        msgs = self.engine.consume(self.status(Flags=1 << 24, GuiFocus=0))
        self.assertEqual(msgs, [])

        # A real panel change after invalidation must still be announced.
        self.engine.invalidate_official_source("status", "invalid_status_snapshot")
        self.now += timedelta(seconds=1)
        msgs = self.engine.consume(self.status(Flags=1 << 24, GuiFocus=1))
        self.assertEqual([m.text for m in msgs], ["Internal Panel"])

        # Same GuiFocus=1 after another invalidation stays silent.
        self.engine.invalidate_official_source("status", "invalid_status_snapshot")
        self.now += timedelta(seconds=1)
        msgs = self.engine.consume(self.status(Flags=1 << 24, GuiFocus=1))
        self.assertEqual(msgs, [])

        # LoadGame resets session GUI memory so fresh GuiFocus is announced again.
        self.now += timedelta(seconds=1)
        self.engine.consume(self.obs("journal", {
            "event": "LoadGame", "timestamp": self.now.isoformat(), "Ship": "SideWinder",
        }, "LoadGame"))
        self.now += timedelta(seconds=1)
        msgs = self.engine.consume(self.status(Flags=1 << 24, GuiFocus=1))
        self.assertEqual([m.text for m in msgs], ["Internal Panel"])

    def test_transient_status_invalidation_does_not_repeat_active_danger_alert_ko_en(self):
        for lang, danger_text in (("ko", "위험 상태입니다"), ("en", "In danger")):
            with self.subTest(lang=lang), use_language(lang):
                now = [self.now]
                engine = AccessibilityEngine(now=lambda: now[0])
                seq = 0

                def _status(flags: int):
                    nonlocal seq
                    seq += 1
                    return Observation(
                        "build", "run", seq, now[0].isoformat(), "status", "Status",
                        {"event": "Status", "timestamp": now[0].isoformat(), "Flags": flags, "GuiFocus": 0},
                    )

                msgs = engine.consume(_status((1 << 24) | (1 << 22)))
                self.assertIn(danger_text, [m.text for m in msgs])

                # Transient Status.json invalidation must not re-announce unchanged InDanger.
                engine.invalidate_official_source("status", "invalid_status_snapshot")
                now[0] += timedelta(seconds=1)
                msgs = engine.consume(_status((1 << 24) | (1 << 22)))
                self.assertNotIn(danger_text, [m.text for m in msgs])

                # Genuine clear followed by re-entry announces again.
                now[0] += timedelta(seconds=1)
                engine.consume(_status(1 << 24))
                now[0] += timedelta(seconds=1)
                msgs = engine.consume(_status((1 << 24) | (1 << 22)))
                self.assertIn(danger_text, [m.text for m in msgs])

    def test_official_clock_offset_accepts_skewed_live_events_and_rejects_excessive_future(self):
        for lang, ext_label in (("ko", "External Panel"), ("en", "External Panel")):
            with self.subTest(lang=lang), use_language(lang):
                now = [self.now]
                offset = [3.5]  # Local PC clock 3.5s behind Frontier UTC.
                engine = AccessibilityEngine(
                    now=lambda: now[0],
                    official_clock_offset=lambda: offset[0],
                )
                frontier_ts = (now[0] + timedelta(seconds=3.5)).isoformat()
                obs_status = Observation(
                    "build", "run", 1, now[0].isoformat(), "status", "Status",
                    {"event": "Status", "timestamp": frontier_ts, "Flags": 1 << 24, "GuiFocus": 2},
                )
                msgs = engine.consume(obs_status)
                self.assertIsNone(engine.last_rejection)
                self.assertEqual([m.text for m in msgs], [ext_label])
                gui_entry = engine.read_state("navigation.gui_focus")
                self.assertEqual(gui_entry.status, "current")
                self.assertEqual(gui_entry.value, 2)
                # Raw Frontier timestamp is preserved without mutation.
                self.assertEqual(gui_entry.source_timestamp, frontier_ts)

                # Events genuinely far in the future beyond offset + 2s are still rejected.
                bad_ts = (now[0] + timedelta(seconds=10.0)).isoformat()
                obs_future = Observation(
                    "build", "run", 2, now[0].isoformat(), "status", "Status",
                    {"event": "Status", "timestamp": bad_ts, "Flags": 1 << 24, "GuiFocus": 1},
                )
                self.assertEqual(engine.consume(obs_future), [])
                self.assertEqual(engine.last_rejection, "official_event_stale_or_future")

    def test_docked_gui_focus_zero_suppresses_no_panel_focus_while_undocked_keeps_it_ko_en(self):
        cases = (
            ("ko", "패널 포커스 없음", "Internal Panel", "Starport Services"),
            ("en", "No panel focus", "Internal Panel", "Starport Services"),
        )
        for lang, no_panel, internal, services in cases:
            with self.subTest(lang=lang), use_language(lang):
                engine = AccessibilityEngine(now=lambda: self.now)
                seq = 0

                def _st(flags: int, gui: int):
                    nonlocal seq
                    seq += 1
                    self.now += timedelta(seconds=1)
                    return engine.consume(Observation(
                        build_id="build", session_id="run", seq=seq,
                        observed_at=self.now.isoformat(), source="status", kind="Status",
                        payload={"timestamp": self.now.isoformat(), "event": "Status", "Flags": flags, "GuiFocus": gui},
                    ))

                docked_flags = (1 << 24) | 1
                flight_flags = 1 << 24

                # 1. Initial docked load (GuiFocus=0 is Station Menu) -> silent.
                self.assertEqual([m.text for m in _st(docked_flags, 0)], [])
                # 2. Docked open Internal Panel -> speaks panel name; close back to Station Menu -> silent.
                self.assertEqual([m.text for m in _st(docked_flags, 1)], [internal])
                self.assertEqual([m.text for m in _st(docked_flags, 0)], [])
                # 3. Docked open Starport Services -> speaks service; Backspace back to Station Menu -> silent.
                self.assertEqual([m.text for m in _st(docked_flags, 5)], [services])
                self.assertEqual([m.text for m in _st(docked_flags, 0)], [])
                # 4. Undock keeps GuiFocus=0 silent; opening & closing panel in flight still speaks No panel focus.
                self.assertEqual([m.text for m in _st(flight_flags, 0)], [])
                self.assertEqual([m.text for m in _st(flight_flags, 1)], [internal])
                self.assertEqual([m.text for m in _st(flight_flags, 0)], [no_panel])

    def test_docking_denied_speaks_plain_reason_in_ko_and_en(self):
        msgs_ko = self.engine.consume(self.obs("journal", {
            "timestamp": self.now.isoformat(), "event": "DockingDenied", "Reason": "Distance",
        }, "DockingDenied"))
        self.assertEqual([m.text for m in msgs_ko], ["도킹 거부, 거리가 너무 멂, 7.5km 이내로 접근"])

        self.now += timedelta(seconds=1)
        msgs_ko_fighter = self.engine.consume(self.obs("journal", {
            "timestamp": self.now.isoformat(), "event": "DockingDenied", "Reason": "ActiveFighter",
        }, "DockingDenied"))
        self.assertEqual([m.text for m in msgs_ko_fighter], ["도킹 거부, 함재기 미회수"])

        self.now += timedelta(seconds=1)
        msgs_ko_none = self.engine.consume(self.obs("journal", {
            "timestamp": self.now.isoformat(), "event": "DockingDenied",
        }, "DockingDenied"))
        self.assertEqual([m.text for m in msgs_ko_none], ["도킹 거부"])

        with use_language("en"):
            self.now += timedelta(seconds=1)
            msgs_en = self.engine.consume(self.obs("journal", {
                "timestamp": self.now.isoformat(), "event": "DockingDenied", "Reason": "NoSpace",
            }, "DockingDenied"))
            self.assertEqual([m.text for m in msgs_en], ["Docking denied, no free landing pad"])

            self.now += timedelta(seconds=1)
            msgs_en_fighter = self.engine.consume(self.obs("journal", {
                "timestamp": self.now.isoformat(), "event": "DockingDenied", "Reason": "ActiveFighter",
            }, "DockingDenied"))
            self.assertEqual([m.text for m in msgs_en_fighter], ["Docking denied, your fighter is still deployed"])

            # An unlisted code is still spoken, and "NoReason" adds nothing.
            for code, expected in (("BrandNewCode", "Docking denied, BrandNewCode"), ("NoReason", "Docking denied")):
                self.now += timedelta(seconds=1)
                msgs = self.engine.consume(self.obs("journal", {
                    "timestamp": self.now.isoformat(), "event": "DockingDenied", "Reason": code,
                }, "DockingDenied"))
                self.assertEqual([m.text for m in msgs], [expected])

            self.now += timedelta(seconds=1)
            msgs_en_none = self.engine.consume(self.obs("journal", {
                "timestamp": self.now.isoformat(), "event": "DockingDenied",
            }, "DockingDenied"))
            self.assertEqual([m.text for m in msgs_en_none], ["Docking denied"])

    def test_english_parity_for_status_journal_gui_focus_and_native(self):
        with use_language("en"):
            self.assertEqual(GUI_FOCUS[8], "Orrery")
            self.assertEqual(GUI_FOCUS[11], "Codex")
            self.assertEqual(ROLES["button"], "button")

            msgs_gui = self.engine.consume(self.status(Flags=(1 << 24) | (1 << 20), GuiFocus=11))
            texts = [m.text for m in msgs_gui]
            self.assertIn("Overheating", texts)
            self.assertIn("Codex", texts)

            self.now += timedelta(seconds=1)
            msgs_foot = self.engine.consume(self.status(Flags=0, Flags2=1 | (1 << 6)))
            self.assertIn("Low oxygen", [m.text for m in msgs_foot])

            self.now += timedelta(seconds=1)
            self.assertEqual(
                [m.text for m in self.engine.consume(self.obs("journal", {
                    "timestamp": self.now.isoformat(), "event": "Docked", "StationName": "Coelho Station",
                }, "Docked"))],
                ["Docked at Coelho Station"],
            )
            self.now += timedelta(seconds=1)
            self.assertEqual(
                [m.text for m in self.engine.consume(self.obs("journal", {
                    "timestamp": self.now.isoformat(), "event": "DockingGranted", "LandingPad": 16,
                }, "DockingGranted"))],
                ["Docking granted, landing pad 16"],
            )
            self.now += timedelta(seconds=1)
            self.assertEqual(
                [m.text for m in self.engine.consume(self.obs("journal", {
                    "timestamp": self.now.isoformat(), "event": "FSDJump", "StarSystem": "Sol",
                }, "FSDJump"))],
                ["Arrived in Sol"],
            )
            self.now += timedelta(seconds=1)
            self.assertEqual(
                [m.text for m in self.engine.consume(self.obs("journal", {
                    "timestamp": self.now.isoformat(), "event": "MissionCompleted",
                    "MissionID": 8, "LocalisedName": "Data Run", "Reward": 25000,
                }, "MissionCompleted"))],
                ["Mission completed, Data Run, reward 25,000 credits"],
            )

            msgs_native = self.engine.consume(self.native(label="Continue", selected=True, enabled=False))
            self.assertEqual([m.text for m in msgs_native], ["Continue, button, selected, unavailable, 1 of 3"])


if __name__ == "__main__":
    unittest.main()
