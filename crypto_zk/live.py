"""Application-specific threshold proofs. Witness travels only through stdin."""
import hashlib
import json
import math
from pathlib import Path
import secrets
import subprocess
import sys

OFFSET = 1 << 47
KEY = Path("runtime/zk/verification.json")


def run(data):
    node = Path(sys.executable).with_name("node.exe" if sys.platform == "win32" else "node")
    try:
        result = subprocess.run([str(node) if node.exists() else "node", str(Path(__file__).with_name("prove.cjs"))],
                                input=json.dumps(data), text=True, capture_output=True, timeout=40, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("Groth16 operation failed") from exc


def public(body, predicate):
    claim = body["claims"][predicate]
    context = [body["application"], body["policy"], predicate, body["claims"], body["issued"]]
    digest = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).digest()
    return [str(int(claim["result"] == "PASS")), str(OFFSET + math.ceil(claim["threshold"])),
            str(int.from_bytes(digest[:31], "big"))]


def generate(body, predicate, value):
    passed, threshold, context = public(body, predicate)
    result = run({"input": {"amount": str(OFFSET + math.floor(value)),
                            "salt": str(secrets.randbits(248)), "context": context, "threshold": threshold}})
    if result["signals"][1:] != [passed, threshold, context]:
        raise ValueError("Proof does not match claims")
    return result


def verify(body):
    demo = body["threshold_demo"]
    predicate = demo["predicate"]
    if demo.get("mode") != "groth16" or predicate not in ("minimum_income", "minimum_balance"):
        return False
    claim = body["claims"][predicate]
    if claim["operator"] != ">=" or claim["result"] not in ("PASS", "FAIL"):
        return False
    signals = demo["signals"]
    return (len(signals) == 4 and signals[1:] == public(body, predicate)
            and run({"proof": demo["proof"], "signals": signals}) is True)
