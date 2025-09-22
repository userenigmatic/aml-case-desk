#!/usr/bin/env bash
set -e

# create venv if missing
if [ ! -d ".venv" ]; then
  python -m venv .venv
fi
source .venv/bin/activate

pip install -U pip
pip install -r requirements.txt

# run the app
streamlit run app/streamlit_app.py
