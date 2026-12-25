#!/bin/bash
# Script to run tests for open-responses-server using uv

set -e  # Exit on error

# Check if uv is installed
if ! command -v uv &> /dev/null; then
    echo "uv is not installed. Installing now..."
    python3 -m pip install uv
fi

# Use the committed dependency lock for the application and test tools.
uv run --locked --extra dev python -m pytest tests/ -v

echo "Checking call_* script syntax..."
bash test_tools/verify_call_scripts.sh --syntax-only

echo "All tests completed successfully!"
