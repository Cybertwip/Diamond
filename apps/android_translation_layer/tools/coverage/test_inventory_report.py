# SPDX-License-Identifier: GPL-3.0-only
import hashlib
import tempfile
import unittest
from pathlib import Path

import inventory_report as report


class ContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.api = self.root / "api-impl.jar"
        self.api.write_bytes(b"test build")
        self.table = self.root / "raw"
        self.comparison = self.root / "comparison"
        self.contracts = self.root / "contracts"
        self.results = self.root / "results"
        self.out = self.root / "out"
        defaults = [("a.C", "call", "()V", "empty"),
                    ("a.C", "call", "(I)V", "empty"),
                    ("a.C", "value", "()I", "const")]
        self.table.write_text("".join(f"{n}\t" + "\t".join(row) + "\n" for n, row in enumerate(defaults)))
        report.write_rows(self.comparison, report.HEADER,
                          [(*row, state) for row, state in zip(defaults, report.STATES)])
        report.write_rows(self.contracts, report.CONTRACT,
                          [(*defaults[1][:3], "C.java", "Optional callback", "a.CTest#testCall")])
        self.log = (f"ATL-BUILD\t{hashlib.sha256(self.api.read_bytes()).hexdigest()}\n"
                    "ATL-TEST\ta.CTest#testCall\n"
                    "ATL-NAME\t1\ta.C\tcall\t(I)V\tempty\n"
                    "ATL-PASS\ta.CTest#testCall\t1\n"
                    "ATL-END\t1\t0\n")

    def check(self, log):
        self.results.write_text(log)
        report.summarize(self.table, self.comparison, self.out, contracts=self.contracts,
                         results=self.results, framework=self.api)
        return (self.out / "unresolved.tsv").read_text().splitlines()[1:]

    def test_no_contracts(self):
        report.summarize(self.table, self.comparison, self.out)
        self.assertEqual(3, len((self.out / "unresolved.tsv").read_text().splitlines()))

    def test_matching_call(self):
        self.assertEqual(["a.C\tvalue\t()I\tconst\tunmatched"], self.check(self.log))
        self.assertEqual(self.table.read_bytes(), (self.out / "stub-hits.tsv").read_bytes())
        self.assertEqual(self.comparison.read_bytes(), (self.out / "comparison.tsv").read_bytes())
        self.assertEqual(self.contracts.read_bytes(), (self.out / "verified.tsv").read_bytes())

    def test_pass_alone_does_not_resolve(self):
        self.assertEqual(2, len(self.check(self.log.replace("testCall\t1", "testCall"))))

    def test_unrelated_test_does_not_resolve(self):
        self.assertEqual(2, len(self.check(self.log.replace("testCall", "testOther"))))

    def test_invalid_results(self):
        for bad in (self.log.split("ATL-END")[0], self.log.replace("(I)V", "()V"),
                    self.log.replace("testCall\t1", "testCall\t2"), self.log.replace("PASS", "FAIL"),
                    self.log.replace("END\t1\t0", "END\t2\t0"), self.log + self.log):
            with self.subTest(log=bad), self.assertRaises(ValueError):
                self.check(bad)

    def test_different_build(self):
        self.api.write_bytes(b"another build")
        with self.assertRaises(ValueError):
            self.check(self.log)

    def test_stale_contract(self):
        self.contracts.write_text(self.contracts.read_text().replace("(I)V", "(J)V"))
        with self.assertRaises(ValueError):
            self.check(self.log)


if __name__ == "__main__":
    unittest.main()
