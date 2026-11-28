"""M4: stable, deterministic evidence identifiers.

Covers DiagnosticEvidence.evidence_id generation: determinism, independence from
timestamps and random values, normalization, canonical (collision-free) hash
input, legacy records, explicit IDs, and report/history compatibility.

These are unittest.TestCase classes so ``unittest discover`` actually runs them.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.diagnostics import (
    ConfidenceLevel,
    DiagnosticEvidence,
    DiagnosticFinding,
    FindingCategory,
    FindingSeverity,
    FindingStatus,
    _canonical_evidence_payload,
    _normalize_evidence_causes,
    _normalize_evidence_text,
    compute_evidence_id,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestEvidenceIdDeterminism(unittest.TestCase):
    def test_same_evidence_produces_the_same_id(self):
        first = DiagnosticEvidence(
            probe_id="batt_voltage", raw_reference="batt_volts",
            human_explanation="Battery voltage low",
        )
        second = DiagnosticEvidence(
            probe_id="batt_voltage", raw_reference="batt_volts",
            human_explanation="Battery voltage low",
        )
        self.assertEqual(first.evidence_id, second.evidence_id)

    def test_different_meaningful_evidence_produces_different_ids(self):
        first = DiagnosticEvidence(
            probe_id="batt_voltage", raw_reference="batt_volts",
            human_explanation="Battery voltage low",
        )
        second = DiagnosticEvidence(
            probe_id="temperature", raw_reference="temp_sensor",
            human_explanation="Temperature high",
        )
        self.assertNotEqual(first.evidence_id, second.evidence_id)

    def test_changing_only_the_explanation_changes_the_id(self):
        base = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="one")
        other = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="two")
        self.assertNotEqual(base.evidence_id, other.evidence_id)

    def test_changing_only_a_cause_changes_the_id(self):
        base = DiagnosticEvidence(probe_id="p", raw_reference="r",
                                  human_explanation="h", possible_causes=("a",))
        other = DiagnosticEvidence(probe_id="p", raw_reference="r",
                                   human_explanation="h", possible_causes=("b",))
        self.assertNotEqual(base.evidence_id, other.evidence_id)

    def test_id_is_a_full_sha256_digest(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h")
        self.assertEqual(len(evidence.evidence_id), 64)
        int(evidence.evidence_id, 16)  # raises if it is not hexadecimal


class TestEvidenceIdInsensitiveInputs(unittest.TestCase):
    def test_timestamp_does_not_change_the_id(self):
        first = DiagnosticEvidence(
            probe_id="probe", raw_reference="ref", human_explanation="explanation",
            detected_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        )
        second = DiagnosticEvidence(
            probe_id="probe", raw_reference="ref", human_explanation="explanation",
            detected_at=datetime.now(timezone.utc) + timedelta(days=400),
        )
        self.assertEqual(first.evidence_id, second.evidence_id)

    def test_random_runtime_values_do_not_change_the_id(self):
        ids = set()
        for _ in range(5):
            evidence = DiagnosticEvidence(
                probe_id="probe", raw_reference="ref", human_explanation="explanation",
            )
            ids.add(evidence.evidence_id)
        self.assertEqual(len(ids), 1)

    def test_possible_causes_ordering_does_not_change_the_id(self):
        first = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                   possible_causes=("cause1", "cause2"))
        second = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                    possible_causes=("cause2", "cause1"))
        self.assertEqual(first.evidence_id, second.evidence_id)

    def test_three_causes_are_order_independent(self):
        first = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                   possible_causes=("z", "a", "m"))
        second = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                    possible_causes=("m", "a", "z"))
        self.assertEqual(first.evidence_id, second.evidence_id)

    def test_tuple_and_list_causes_are_equivalent(self):
        as_tuple = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                      possible_causes=("c1", "c2"))
        as_list = DiagnosticEvidence(probe_id="t", raw_reference="r", human_explanation="h",
                                     possible_causes=["c2", "c1"])
        self.assertEqual(as_tuple.evidence_id, as_list.evidence_id)


class TestEvidenceIdNormalization(unittest.TestCase):
    def test_whitespace_is_stripped_and_collapsed(self):
        padded = DiagnosticEvidence(probe_id="  batt_voltage  ", raw_reference="  batt  volts  ",
                                    human_explanation="  batt voltage  ")
        plain = DiagnosticEvidence(probe_id="batt_voltage", raw_reference="batt volts",
                                   human_explanation="batt voltage")
        self.assertEqual(padded.evidence_id, plain.evidence_id)

    def test_casing_does_not_change_the_id(self):
        upper = DiagnosticEvidence(probe_id="BATT_VOLTAGE", raw_reference="BATT_VOLTS",
                                   human_explanation="BATT VOLTAGE")
        lower = DiagnosticEvidence(probe_id="batt_voltage", raw_reference="batt_volts",
                                   human_explanation="batt voltage")
        self.assertEqual(upper.evidence_id, lower.evidence_id)

    def test_unicode_form_is_normalized(self):
        composed = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="caf\u00e9")
        decomposed = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="cafe\u0301")
        self.assertEqual(composed.evidence_id, decomposed.evidence_id)

    def test_missing_optional_values_are_safe(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      possible_causes=())
        self.assertEqual(evidence.evidence_id, compute_evidence_id("p", "r", "h", ()))

    def test_none_values_normalize_to_empty_strings(self):
        self.assertEqual(_normalize_evidence_text(None), "")
        self.assertEqual(_normalize_evidence_causes(None), [])

    def test_non_string_values_are_handled(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      possible_causes=("cause", 123))  # type: ignore[arg-type]
        self.assertEqual(len(evidence.evidence_id), 64)

    def test_bare_string_cause_is_one_item(self):
        self.assertEqual(_normalize_evidence_causes("b, a"), ["b, a"])


class TestEvidenceIdFieldBoundaries(unittest.TestCase):
    """The hash input must be injective across field boundaries.

    A delimiter-joined encoding is not: distinct evidence can produce one and
    the same joined string, and therefore the same ID.
    """

    def test_pipe_delimited_encoding_collides_but_canonical_does_not(self):
        # Two genuinely different evidence identities.
        left = {"probe_id": "a", "raw_reference": "b|c", "human_explanation": "d", "causes": ()}
        right = {"probe_id": "a|b", "raw_reference": "c", "human_explanation": "d", "causes": ()}

        # The pre-M4 4-part "|" join cannot tell them apart.
        def pipe_join(item):
            parts = [item["probe_id"], item["raw_reference"],
                     item["human_explanation"], "|".join(item["causes"])]
            return "|".join(parts)

        self.assertEqual(pipe_join(left), pipe_join(right),
                         "sanity check: the old join is genuinely ambiguous here")

        # The canonical payload and the derived IDs stay distinct.
        self.assertNotEqual(_canonical_evidence_payload(
            left["probe_id"], left["raw_reference"], left["human_explanation"], left["causes"]),
            _canonical_evidence_payload(
            right["probe_id"], right["raw_reference"], right["human_explanation"], right["causes"]))

        first = DiagnosticEvidence(probe_id=left["probe_id"],
                                   raw_reference=left["raw_reference"],
                                   human_explanation=left["human_explanation"])
        second = DiagnosticEvidence(probe_id=right["probe_id"],
                                    raw_reference=right["raw_reference"],
                                    human_explanation=right["human_explanation"])
        self.assertNotEqual(first.evidence_id, second.evidence_id)

    def test_pipe_characters_in_values_are_escaped_not_split(self):
        two_fields = DiagnosticEvidence(probe_id="a|b", raw_reference="c", human_explanation="d")
        one_field = DiagnosticEvidence(probe_id="a", raw_reference="b|c", human_explanation="d")
        self.assertNotEqual(two_fields.evidence_id, one_field.evidence_id)

    def test_quote_and_backslash_characters_are_escaped(self):
        tricky = DiagnosticEvidence(probe_id='a"b', raw_reference="c\\d", human_explanation="e")
        other = DiagnosticEvidence(probe_id='a"b,c\\\\d', raw_reference="", human_explanation="e")
        self.assertNotEqual(tricky.evidence_id, other.evidence_id)

    def test_possible_causes_list_boundary_cannot_be_confused_with_a_text_field(self):
        # A single cause containing the old separator vs. two causes.
        one = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                 possible_causes=("a | b",))
        two = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                 possible_causes=("a", "b"))
        self.assertNotEqual(one.evidence_id, two.evidence_id)

    def test_swapping_two_field_values_changes_the_id(self):
        swapped = DiagnosticEvidence(probe_id="b", raw_reference="a", human_explanation="h")
        straight = DiagnosticEvidence(probe_id="a", raw_reference="b", human_explanation="h")
        self.assertNotEqual(swapped.evidence_id, straight.evidence_id)

    def test_canonical_payload_is_sorted_compact_json(self):
        payload = _canonical_evidence_payload("Probe", "Ref", "Expl", ("c", "b"))
        self.assertEqual(json.dumps(json.loads(payload), sort_keys=True,
                                    separators=(",", ":"), ensure_ascii=False), payload)
        self.assertNotIn(", ", payload)
        self.assertNotIn(": ", payload)


class TestEvidenceIdCrossProcess(unittest.TestCase):
    def test_id_is_reproducible_in_a_separate_process(self):
        script = (
            "from core.diagnostics import compute_evidence_id;"
            "print(compute_evidence_id('probe', 'ref', 'explanation', ('c1', 'c2')))"
        )
        completed = subprocess.run([sys.executable, "-c", script], cwd=str(REPO_ROOT),
                                   capture_output=True, text=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = compute_evidence_id("probe", "ref", "explanation", ("c1", "c2"))
        self.assertEqual(completed.stdout.strip(), expected)

    def test_id_matches_an_independent_sha256_of_the_canonical_payload(self):
        payload = _canonical_evidence_payload("probe", "ref", "explanation", ("c2", "c1"))
        expected = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        self.assertEqual(compute_evidence_id("probe", "ref", "explanation", ("c1", "c2")),
                         expected)


class TestEvidenceIdLegacyRecords(unittest.TestCase):
    def test_legacy_dict_without_evidence_id_loads(self):
        record = {
            "probe_id": "legacy_probe",
            "raw_reference": "legacy_ref",
            "human_explanation": "legacy explanation",
            "possible_causes": ["cause1"],
        }
        evidence = DiagnosticEvidence.from_dict(record)
        self.assertEqual(evidence.evidence_id,
                         compute_evidence_id("legacy_probe", "legacy_ref",
                                             "legacy explanation", ("cause1",)))

    def test_legacy_dict_missing_optional_fields_loads(self):
        evidence = DiagnosticEvidence.from_dict({"probe_id": "minimal", "raw_reference": "ref"})
        self.assertEqual(len(evidence.evidence_id), 64)
        self.assertEqual(evidence.human_explanation, "")

    def test_legacy_dict_with_null_values_loads(self):
        evidence = DiagnosticEvidence.from_dict({
            "probe_id": None, "raw_reference": None, "human_explanation": None,
            "possible_causes": None, "detected_at": None,
        })
        self.assertEqual(evidence.evidence_id, compute_evidence_id("", "", "", ()))

    def test_malformed_detected_at_does_not_raise(self):
        for bad in ("not-a-date", "", 12345, object()):
            evidence = DiagnosticEvidence.from_dict({"probe_id": "p", "detected_at": bad})
            self.assertEqual(len(evidence.evidence_id), 64)

    def test_empty_record_still_produces_an_id(self):
        evidence = DiagnosticEvidence.from_dict({})
        self.assertEqual(evidence.evidence_id, compute_evidence_id("", "", "", ()))

    def test_non_mapping_input_does_not_raise(self):
        evidence = DiagnosticEvidence.from_dict(None)  # type: ignore[arg-type]
        self.assertEqual(len(evidence.evidence_id), 64)


class TestEvidenceIdExplicit(unittest.TestCase):
    def test_explicit_id_is_preserved(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      evidence_id="custom-id-123")
        self.assertEqual(evidence.evidence_id, "custom-id-123")

    def test_explicit_id_survives_serialization(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      evidence_id="custom-id-123")
        restored = DiagnosticEvidence.from_dict(evidence.to_dict())
        self.assertEqual(restored.evidence_id, "custom-id-123")

    def test_empty_id_is_recomputed(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      evidence_id="")
        self.assertEqual(evidence.evidence_id, compute_evidence_id("p", "r", "h", ()))


class TestConstructorCompatibility(unittest.TestCase):
    def test_three_positional_arguments_still_work(self):
        evidence = DiagnosticEvidence("p", "r", "h")
        self.assertEqual((evidence.probe_id, evidence.raw_reference, evidence.human_explanation),
                         ("p", "r", "h"))
        self.assertEqual(len(evidence.evidence_id), 64)

    def test_four_positional_arguments_still_work(self):
        evidence = DiagnosticEvidence("p", "r", "h", ("c1", "c2"))
        self.assertEqual(evidence.possible_causes, ("c1", "c2"))
        self.assertEqual(len(evidence.evidence_id), 64)

    def test_keyword_construction_still_works(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h")
        self.assertIsInstance(evidence.detected_at, datetime)


class TestReportAndHistoryCompatibility(unittest.TestCase):
    def test_to_dict_carries_the_evidence_id(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h")
        self.assertEqual(evidence.to_dict()["evidence_id"], evidence.evidence_id)

    def test_round_trip_preserves_every_field_and_the_id(self):
        original = DiagnosticEvidence(
            probe_id="batt_voltage", raw_reference="batt_volts",
            human_explanation="Battery voltage low",
            possible_causes=("overcharge", "cell degradation"),
            detected_at=datetime(2024, 1, 15, 10, 30, tzinfo=timezone.utc),
        )
        restored = DiagnosticEvidence.from_dict(json.loads(json.dumps(original.to_dict())))
        self.assertEqual(restored.probe_id, original.probe_id)
        self.assertEqual(restored.raw_reference, original.raw_reference)
        self.assertEqual(restored.human_explanation, original.human_explanation)
        self.assertEqual(restored.possible_causes, original.possible_causes)
        self.assertEqual(restored.detected_at, original.detected_at)
        self.assertEqual(restored.evidence_id, original.evidence_id)

    def test_history_loading_an_old_session_computes_a_stable_id(self):
        old_record = {
            "probe_id": "old_history_probe",
            "raw_reference": "old_ref",
            "human_explanation": "old explanation",
            "possible_causes": ["old_cause"],
        }
        first = DiagnosticEvidence.from_dict(old_record).evidence_id
        second = DiagnosticEvidence.from_dict(old_record).evidence_id
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)

    def test_serialized_dict_is_json_safe(self):
        evidence = DiagnosticEvidence(probe_id="p", raw_reference="r", human_explanation="h",
                                      possible_causes=("c1",))
        self.assertEqual(json.loads(json.dumps(evidence.to_dict()))["evidence_id"],
                         evidence.evidence_id)


class TestFindingEvidenceDefault(unittest.TestCase):
    """``DiagnosticFinding.evidence`` is optional, and its default must exist.

    ``DiagnosticEvidence`` requires a source, so the dataclass default is an
    explicitly empty evidence object: a finding without captured evidence still
    constructs, serializes and reloads, and nothing is fabricated to fill it.
    """

    @staticmethod
    def _finding(**overrides):
        kwargs = dict(
            id="f1",
            category=FindingCategory.ME,
            severity=FindingSeverity.LOW,
            status=FindingStatus.VERIFIED,
            confidence=ConfidenceLevel.HIGH,
        )
        kwargs.update(overrides)
        return DiagnosticFinding(**kwargs)

    # ---------------------------------------------------- construction
    def test_finding_with_evidence_keeps_it(self):
        evidence = DiagnosticEvidence("meminfo", "MemTotal", "RAM usage is high")
        finding = self._finding(evidence=evidence)
        self.assertIs(finding.evidence, evidence)
        self.assertEqual(finding.evidence.evidence_id, evidence.evidence_id)

    def test_finding_without_evidence_constructs(self):
        finding = self._finding()
        self.assertIsInstance(finding.evidence, DiagnosticEvidence)
        self.assertEqual(finding.evidence.probe_id, "")
        self.assertEqual(finding.evidence.raw_reference, "")
        self.assertEqual(finding.evidence.human_explanation, "")
        self.assertEqual(finding.evidence.possible_causes, ())

    def test_default_evidence_fabricates_nothing(self):
        empty = self._finding().evidence
        self.assertNotEqual(empty.probe_id, "static")
        self.assertNotEqual(
            empty.evidence_id,
            DiagnosticEvidence("meminfo", "MemTotal", "RAM usage is high").evidence_id,
        )

    def test_default_evidence_id_is_deterministic(self):
        self.assertEqual(self._finding().evidence.evidence_id,
                         self._finding().evidence.evidence_id)
        self.assertEqual(self._finding().evidence.evidence_id,
                         compute_evidence_id("", "", "", ()))

    def test_default_evidence_is_a_fresh_object_per_finding(self):
        first, second = self._finding(), self._finding()
        self.assertIsNot(first.evidence, second.evidence)

    def test_evidence_constructor_still_requires_a_source(self):
        """The repair must not weaken DiagnosticEvidence's own contract."""
        with self.assertRaises(TypeError):
            DiagnosticEvidence()  # type: ignore[call-arg]

    # ----------------------------------------------------- serialization
    def test_serialization_with_evidence(self):
        finding = self._finding(evidence=DiagnosticEvidence("p", "r", "h", ("c",)))
        payload = json.loads(json.dumps(finding.to_dict()))
        self.assertEqual(payload["evidence"]["probe_id"], "p")
        self.assertEqual(payload["evidence"]["evidence_id"], finding.evidence.evidence_id)

    def test_serialization_without_evidence(self):
        finding = self._finding()
        payload = json.loads(json.dumps(finding.to_dict()))
        self.assertEqual(payload["evidence"]["probe_id"], "")
        self.assertEqual(payload["evidence"]["evidence_id"],
                         compute_evidence_id("", "", "", ()))

    # --------------------------------------------------- deserialization
    def test_deserialization_with_evidence(self):
        original = self._finding(evidence=DiagnosticEvidence("p", "r", "h", ("c",)))
        restored = DiagnosticFinding.from_dict(json.loads(json.dumps(original.to_dict())))
        self.assertEqual(restored.evidence.evidence_id, original.evidence.evidence_id)
        self.assertEqual(restored.evidence.raw_reference, "r")

    def test_deserialization_without_evidence(self):
        restored = DiagnosticFinding.from_dict(self._finding().to_dict())
        self.assertEqual(restored.evidence.probe_id, "")
        self.assertEqual(restored.evidence.evidence_id, compute_evidence_id("", "", "", ()))

    def test_round_trip_preserves_the_default_evidence(self):
        once = DiagnosticFinding.from_dict(self._finding().to_dict())
        twice = DiagnosticFinding.from_dict(once.to_dict())
        self.assertEqual(once.evidence.evidence_id, twice.evidence.evidence_id)

    def test_legacy_dict_without_evidence_key(self):
        payload = self._finding().to_dict()
        payload.pop("evidence")
        restored = DiagnosticFinding.from_dict(payload)
        self.assertEqual(restored.evidence.probe_id, "")
        self.assertEqual(restored.evidence.evidence_id, compute_evidence_id("", "", "", ()))


if __name__ == "__main__":
    unittest.main()
