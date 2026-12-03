"""Validate the active C-role ownership, memory and idle state after a numerical rejection."""
from pathlib import Path
import sys
import site_guard as g

if __name__=='__main__':
    folder=g.ROOT/sys.argv[1]
    g.need(folder.parent==g.ROOT and (folder/'gate-rejected.json').is_file(),'unknown recorded rejection')
    g.snapshot(folder/'site-after-rejected-gate.jsonl',expected_original=False)
