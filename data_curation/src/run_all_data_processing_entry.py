"""run_all_data_processing_entry.py: One-click run of the full step00 ~ step08 pipeline.

Sequentially calls the main() of each step's entry script, with all outputs published uniformly under exported/stepXX_*/.
Any stepXX entry script can also be run individually (each is independent and supports resuming from cached checkpoints).
"""

from __future__ import annotations

from dz_common import find_project_root, say
from dz_pipeline import STEP_NAMES

import step00_raw_papers_entry as step00
import step01_inclusion_screened_entry as step01
import step02_single_case_entry as step02
import step03_rss_filtered_entry as step03
import step04_qa_generated_entry as step04
import step05_manual_confirmed_qa_entry as step05
import step06_public_licence_qa_entry as step06
import step07_validation_entry as step07
import step08_validation_evaluation_entry as step08

STEPS = [
    ("step00", step00.main),
    ("step01", step01.main),
    ("step02", step02.main),
    ("step03", step03.main),
    ("step04", step04.main),
    ("step05", step05.main),
    ("step06", step06.main),
    ("step07", step07.main),
    ("step08", step08.main),
]


def main() -> None:
    root = find_project_root()
    say(f"[run_all] 项目根={root}")
    for key, func in STEPS:
        say(f"[run_all] ==== 开始 {key} ({STEP_NAMES[key]}) ====")
        func()
        say(f"[run_all] ==== 完成 {key} ====")
    say("[run_all] 全流程完成。")


if __name__ == "__main__":
    main()
