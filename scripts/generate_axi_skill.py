"""Generate or check the on-demand skill from AXI's own context guidance."""
import argparse
from pathlib import Path
from corelx.axi_context import SKILL

path = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "corelx-axi" / "SKILL.md"
parser = argparse.ArgumentParser()
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
if args.check:
    if not path.is_file() or path.read_text(encoding="utf-8") != SKILL:
        raise SystemExit("AXI skill out of date; run scripts/generate_axi_skill.py")
    print("AXI skill matches CLI guidance.")
else:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SKILL, encoding="utf-8", newline="\n")
