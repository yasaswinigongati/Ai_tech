.PHONY: run test crawl sync
run: ; ./run.sh
test: ; for d in task1_brain task2_inbox task3_scope; do (cd $$d && python3 -m pytest -q) || exit 1; done
crawl: ; cd task1_brain && python3 -m brain.cli crawl
sync: ; cd task1_brain && python3 -m brain.cli sync
