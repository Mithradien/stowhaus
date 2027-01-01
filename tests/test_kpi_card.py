"""KpiCard räknar ut linje och mätare i webbläsaren, så testet kör koden med node (hoppas över om node saknas)."""
import json, shutil, subprocess
from pathlib import Path

import pytest

CARD = Path(__file__).resolve().parent.parent / "app" / "static" / "kpicard.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node saknas")

def run(call):
    done = subprocess.run(["node", "-e", f"const k = require(process.argv[1]); console.log(JSON.stringify(k.{call}))", str(CARD)],
                          capture_output=True, text=True, check=True)
    return json.loads(done.stdout)

def test_spark_points_fill_the_box():
    assert run("sparkPoints([0, 10, 5], 100, 28, 2)") == [[0, 26], [50, 2], [100, 14]]

def test_spark_flat_line_is_centered():
    assert run("sparkPoints([4, 4], 100, 28)") == [[0, 14], [100, 14]]

@pytest.mark.parametrize("values", ["undefined", "[]", "[3]", "[1, null]", "[1, NaN]"])
def test_spark_needs_two_numbers(values):
    assert run(f"sparkPoints({values})") is None

@pytest.mark.parametrize("progress, percent", [
    ("{value: 3, max: 12}", 25), ("{value: 40}", 40), ("{value: 0, max: 5}", 0),
    ("{value: 9, max: 5}", 100), ("{value: -1, max: 5}", 0), ("{value: 0, max: 0}", None), ("{}", None)])
def test_progress_percent(progress, percent):
    assert run(f"progressPercent({progress})") == percent
