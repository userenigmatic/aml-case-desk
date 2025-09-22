# create venv if missing
if (-not (Test-Path ".venv")) {
  python -m venv .venv
}
. .\.venv\Scripts\Activate.ps1

pip install -U pip
pip install -r requirements.txt

# run the app
streamlit run app\streamlit_app.py
