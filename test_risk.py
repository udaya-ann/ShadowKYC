"""
Quick sanity check: verify new risk formula classifies correctly.
Run:  python test_risk.py
"""
import numpy as np

_RISK_LOW  = 0.30
_RISK_HIGH = 0.45
BASELINE   = 0.75
CNN_WEIGHT       = 0.65
CNN_BOOST_CUTOFF = 0.60
CNN_BOOST_FACTOR = 1.40


def excess(score):
    return max(0.0, (BASELINE - score) / BASELINE)


def classify(risk):
    if risk >= _RISK_HIGH:
        return "HIGH_RISK"
    elif risk >= _RISK_LOW:
        return "MEDIUM_RISK"
    return "LOW_RISK"


def compute(deepfake_p, liveness=0.85, artifact=0.85, geometry=0.85, env=0.85):
    support_risk = (
        excess(liveness) * 0.12 +
        excess(artifact) * 0.10 +
        excess(geometry) * 0.07 +
        excess(env)      * 0.06
    )
    raw_cnn = deepfake_p * CNN_BOOST_FACTOR if deepfake_p > CNN_BOOST_CUTOFF else deepfake_p
    raw_cnn = min(raw_cnn, 1.0)
    risk = float(np.clip(raw_cnn * CNN_WEIGHT + support_risk * (1.0 - CNN_WEIGHT), 0.0, 1.0))
    return risk


print("=" * 65)
print("  RISK SCORING SANITY CHECK")
print("=" * 65)

cases = [
    ("REAL - very clean",   0.08,  "LOW"),
    ("REAL - normal",       0.20,  "LOW"),
    ("REAL - borderline",   0.38,  "LOW"),
    ("FAKE - weak signal",  0.55,  "MED"),
    ("FAKE - moderate",     0.62,  "HIGH"),
    ("FAKE - strong",       0.75,  "HIGH"),
    ("FAKE - certain",      0.90,  "HIGH"),
]

print("")
print("{:<26} {:>6} {:>7}   {}".format("Label", "CNN", "Risk", "Result"))
print("-" * 65)

for label, dp, expected in cases:
    risk = compute(dp)
    result = classify(risk)
    if expected in result:
        status = "PASS"
    else:
        status = "FAIL <---"
    print("  {:<24} {:>6.2f} {:>7.3f}   {:<12}  {}".format(label, dp, risk, result, status))

print("-" * 65)
print("")
print("  Thresholds:  LOW < {}  |  MEDIUM {}-{}  |  HIGH >= {}".format(
    _RISK_LOW, _RISK_LOW, _RISK_HIGH, _RISK_HIGH))
print("  CNN weight:  {}%   |  Boost x{} when CNN > {}".format(
    int(CNN_WEIGHT * 100), CNN_BOOST_FACTOR, CNN_BOOST_CUTOFF))
print("=" * 65)
