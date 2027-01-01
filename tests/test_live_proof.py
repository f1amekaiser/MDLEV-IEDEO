import unittest
from crypto_zk import live


@unittest.skipUnless(live.KEY.exists(), "Provision the local Groth16 circuit first")
class ApplicationProof(unittest.TestCase):
    def test_signed_context_and_threshold(self):
        for amount, result in [(1000, "PASS"), (999.99, "FAIL"), (-1, "FAIL")]:
            name = "minimum_balance"
            body = dict(application="first", policy="test", issued=1, claims={
                name: dict(result=result, threshold=1000, operator=">=")})
            proof = live.generate(body, name, amount)
            body["threshold_demo"] = dict(mode="groth16", predicate=name, **proof)
            self.assertTrue(live.verify(body))
            self.assertFalse(live.verify(dict(body, application="other")))
            self.assertFalse(live.verify(dict(body, policy="other")))
            proof["signals"][0] = "0"
            self.assertFalse(live.verify(body))
