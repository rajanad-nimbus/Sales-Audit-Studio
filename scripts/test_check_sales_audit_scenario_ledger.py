import tempfile
import unittest
from pathlib import Path

from check_sales_audit_scenario_ledger import (
    local_reference_count,
    shared_evidence_references,
    validate_ledger,
)


class ScenarioLedgerCheckTests(unittest.TestCase):
    def test_accepts_unique_scenarios_and_existing_test_links(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            documents = root / "documents"
            frontend = root / "frontend"
            documents.mkdir()
            frontend.mkdir()
            (frontend / "case.test.tsx").write_text("test", encoding="utf-8")
            ledger = documents / "ledger.md"
            text = "\n".join(
                (
                    "| SA-001 | Valid sale | Supported | UI: [balanced case](../frontend/case.test.tsx) |",
                    "| SA-002 | Missing tender | Supported | [balanced case](../frontend/case.test.tsx) |",
                )
            )

            self.assertEqual(validate_ledger(text, ledger, expected_scenarios=2), [])
            self.assertEqual(local_reference_count(text), 2)
            self.assertEqual(
                shared_evidence_references(text),
                {
                    ("balanced case", "../frontend/case.test.tsx"): ["SA-001", "SA-002"],
                },
            )

    def test_reports_duplicate_ids_and_missing_local_links(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            ledger = Path(temporary_directory) / "ledger.md"
            text = "\n".join(
                (
                    "| SA-001 | Valid sale | Supported | [existing](present.test.tsx) |",
                    "| SA-001 | Repeated sale | Supported | [missing](missing.test.tsx) |",
                )
            )
            (ledger.parent / "present.test.tsx").write_text("test", encoding="utf-8")

            errors = validate_ledger(text, ledger, expected_scenarios=2)

            self.assertEqual(len(errors), 2)
            self.assertIn("duplicate SA-001", errors[0])
            self.assertIn("points to missing missing.test.tsx", errors[1])


if __name__ == "__main__":
    unittest.main()
