import csv
import hashlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from zhizao import reference as ref


class ReferenceChecks(unittest.TestCase):
    def test_corrupt_cache_refilled_and_same_hash_reused_offline(self):
        data = b"pinned upstream asset"
        expected = hashlib.sha256(data).hexdigest()
        with TemporaryDirectory() as work:
            cache = Path(work)
            path = cache/"sources"/expected
            path.parent.mkdir()
            path.write_bytes(b"corrupt")
            with patch.object(ref, "urlopen", return_value=io.BytesIO(data)) as fetch:
                self.assertEqual(ref._cached(cache, expected, ["https://example.invalid/x"]), data)
                self.assertEqual(ref._cached(cache, expected, []), data)
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(path.read_bytes(), data)

    def test_unknown_and_alternative_materials_kept_out_of_procurement(self):
        with TemporaryDirectory() as work:
            out = Path(work)
            scripts = [b'var bom = {"Frame":{"test":2,"unresolved":"?"},"Bowden":{"alt":1}}; var upgrade_bom = {};',
                       b'if(build_type == "upgrade")']
            with patch.object(ref, "_cached", side_effect=scripts):
                bom, pending = ref._bom(out,out)
            self.assertEqual([(b["name"], b["qty"]) for b in bom], [("test",2)])
            self.assertIn("unresolved", pending[0])
            with (out/"upstream-bom.csv").open(encoding="utf-8-sig") as f:
                csv_rows = list(csv.DictReader(f))
            self.assertEqual([r["selected_variant"] for r in csv_rows], ["selected","quantity_unspecified","alternative_toolhead"])

    def test_tools_and_surplus_variants_excluded_even_with_quantity_suffix(self):
        self.assertEqual(ref._print_choice("STLs/Example_x3.stl"), (3, "filename"))
        self.assertIsNone(ref._print_choice("STLs/Tools/Jig_x1.STL")[0])
        self.assertIsNone(ref._print_choice("STLs/Multibody_STLs/Skirts/Example_x2.STL")[0])
        self.assertEqual(ref._print_choice("STLs/Electronics/RPi_or_BTT-Pico_Mount.STL")[0], 2)

    def test_failed_first_clone_leaves_no_published_directory_then_retry_succeeds(self):
        def fail_fetch(repo, *args, **kwargs):
            if args[0] == "fetch":
                (repo/"partial.pack").write_bytes(b"incomplete")
                raise RuntimeError("network interrupted")
            return b""
        with TemporaryDirectory() as work:
            cache = Path(work)
            with patch.object(ref, "_git", side_effect=fail_fetch):
                with self.assertRaises(RuntimeError):
                    ref._repository(cache)
            self.assertEqual(list(cache.iterdir()), [])
            with patch.object(ref, "_git", return_value=b""):
                self.assertEqual(ref._repository(cache), cache/"v0r1.git")
                self.assertTrue((cache/"v0r1.git").is_dir())
