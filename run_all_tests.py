#!/usr/bin/env python3
import subprocess
import sys


def main():
    print("=== Running all tests via pytest (stub suites are skipped, not passed: eDB#435) ===")
    result = subprocess.run(["pytest", "tests/unit", "tests/functional", "tests/performance", "tests/simulation", "-v"], capture_output=False)
    sys.exit(result.returncode)

if __name__ == "__main__":
    main()
