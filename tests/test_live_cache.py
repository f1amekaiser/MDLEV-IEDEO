"""Optional isolated Redis integration check. Only uses synthetic input."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dotenv import load_dotenv
from backend.storage.encryption import generate_key
from backend.storage.repository import cache, process, database


@unittest.skipUnless(os.getenv("MDLEV_TEST_REDIS") == "1", "Opt in with MDLEV_TEST_REDIS=1")
class RedisIntegration(unittest.TestCase):
    def test_encrypted_ttl_and_cleanup(self):
        load_dotenv()
        client = cache()
        read = client.get
        seen = []

        def inspect(name):
            seen.append(name)
            ttl = client.ttl(name)
            self.assertIn(ttl, (299, 300))
            stored = read(name)
            self.assertNotIn(b"transaction", stored)
            self.assertNotIn(b"ACME", stored)
            return stored

        fixture = json.loads(Path("tests/fixtures/regular_salaried.json").read_text())
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DATA_ENCRYPTION_KEY=generate_key()):
            path = Path(tmp) / "audit.sqlite3"
            with patch.object(client, "get", side_effect=inspect):
                result = process(fixture, None, "synthetic", path, client=client)
            self.assertEqual(result["analysis_status"], "completed")
            self.assertEqual(client.exists(*seen), 0)
            with database(path) as db:
                self.assertEqual(db.execute("SELECT event FROM audit ORDER BY id DESC").fetchone()[0],
                                 "raw_cache_cleared")
            self.assertNotIn(b"ACME", path.read_bytes())
