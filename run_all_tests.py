#!/usr/bin/env python3
import subprocess
import sys


def main():
    print("=== Running every test under tests/ with pytest ===")
    # sys.executable -m pytest: a bare "pytest" can be another environment's.
    result = subprocess.run([sys.executable, "-m", "pytest", "tests", "-v"], check=False)
    sys.exit(result.returncode)

if __name__ == "__main__":
    main()
