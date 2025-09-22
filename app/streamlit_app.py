# streamlit_app.py
# this is a single-file aml case desk app
# fixes: triage now has a row-limit control and include-closed toggle; qa has a sample-size control; case tab triggers a rerun after actions
# run with: streamlit run streamlit_app.py

import streamlit as st
import pandas as pd
import pyodbc
import hashlib
import datetime
import random
from io import StringIO

# -------------- connection --------------
# update server / instance if needed; windows auth assumed
CONN_STR = (
    "Driver={ODBC Driver 17 for SQL Server};"
    "Server=localhost\\SQLEXPRESS;"   # change if different
    "Database=aml_cases;"
    "Trusted_Connection=yes;"
)

def get_conn():
    return pyodbc.connect(CONN_STR)

# small helper to force a ui refresh after writes
def rerun():
    try:
        st.rerun()
    except Exception:
        try:
            st.experimental_rerun()
        except Exception:
            pass

# -------------- generic sql helpers --------------
def df_query(sql, params=None):
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=params)

def exec_query(sql, params=None):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, params or [])
        conn.commit()

# -------------- reads --------------
def get_users_df():
    # used for owner / qa dropdowns
    return df_query("select user_id, name, role from users where active = 1 order by role, name;")

def get_cases(limit=50, owner=None, search=None, min_risk=None, max_risk=None, include_closed=False):
    # builds a triage-style query with filters; limit is caller-controlled
    where = []
    params = []
    if not include_closed:
        where.append("lower(status) <> 'closed'")
    if owner:
        where.append("owner = ?"); params.append(owner)
    if search:
        where.append("(case_id like ? or customer_id like ?)")
        params += [f"%{search}%", f"%{search}%"]
    if min_risk is not None:
        where.append("risk_score >= ?"); params.append(min_risk)
    if max_risk is not None:
        where.append("risk_score <= ?"); params.append(max_risk)

    where_sql = " where " + " and ".join(where) if where else ""
    sql = f"""
    select top ({int(limit)})
        case_id, customer_id, risk_score, status, owner, created_at, disposition, reason_code
    from cases
    {where_sql}
    order by risk_score desc, created_at desc;
    """
    return df_query(sql, params)

def get_case_header(case_id):
    return df_query("select * from cases where case_id = ?", [case_id])

def get_case_events(case_id):
    return df_query("""
        select ts, [user], action, notes, prev_hash, event_hash
        from case_events
        where case_id = ?
        order by ts asc;
    """, [case_id])

def get_last_event_hash(case_id):
    df = df_query("select top 1 event_hash from case_events where case_id=? order by ts desc;", [case_id])
    return df.iloc[0,0] if not df.empty else ""

def get_qa_sample(limit=20):
    # picks a deterministic ~10 percent of closed cases with no completed qa
    return df_query(f"""
        select top ({int(limit)})
            case_id, customer_id, risk_score, disposition, reason_code, owner
        from cases
        where lower(status) = 'closed'
          and (qa_status is null or lower(qa_status) <> 'done')
          and abs(checksum(case_id)) % 10 = 0
        order by risk_score desc;
    """, [])

# -------------- writes --------------
def assign_owner(case_id, new_owner, acting_user):
    # updates owner then logs an assign event with hash chain
    exec_query("update cases set owner=? where case_id=?", [new_owner, case_id])
    prev = get_last_event_hash(case_id)
    now = datetime.datetime.utcnow()
    action = "assign"
    notes = f"assigned to {new_owner}"
    raw = f"{prev}{case_id}{now}{acting_user}{action}{notes}"
    h = hashlib.sha256(raw.encode()).hexdigest()
    exec_query("""
        insert into case_events (event_id, case_id, ts, [user], action, notes, prev_hash, event_hash)
        values (?, ?, ?, ?, ?, ?, ?, ?)
    """, [f"e{random.randint(100000,999999)}", case_id, now, acting_user, action, notes, prev, h])

def add_note(case_id, user, text):
    # inserts a note event chained to previous hash
    prev = get_last_event_hash(case_id)
    now = datetime.datetime.utcnow()
    action = "note"
    notes = text
    raw = f"{prev}{case_id}{now}{user}{action}{notes}"
    h = hashlib.sha256(raw.encode()).hexdigest()
    exec_query("""
        insert into case_events (event_id, case_id, ts, [user], action, notes, prev_hash, event_hash)
        values (?, ?, ?, ?, ?, ?, ?, ?)
    """, [f"e{random.randint(100000,999999)}", case_id, now, user, action, notes, prev, h])

def set_disposition(case_id, user, disposition, reason_code=""):
    # sets disposition and status, then logs a disposition event
    disp = disposition.strip()
    new_status = "Closed" if disp in ("SAR", "No SAR") else "In Review"
    exec_query("update cases set disposition=?, reason_code=?, status=? where case_id=?",
               [disp, reason_code, new_status, case_id])
    prev = get_last_event_hash(case_id)
    now = datetime.datetime.utcnow()
    action = "disposition"
    notes = f"disposition: {disp} | reason: {reason_code}"
    raw = f"{prev}{case_id}{now}{user}{action}{notes}"
    h = hashlib.sha256(raw.encode()).hexdigest()
    exec_query("""
        insert into case_events (event_id, case_id, ts, [user], action, notes, prev_hash, event_hash)
        values (?, ?, ?, ?, ?, ?, ?, ?)
    """, [f"e{random.randint(100000,999999)}", case_id, now, user, action, notes, prev, h])

def record_qa_outcome(case_id, qa_user, outcome, notes=""):
    # records qa outcome, marks case as qa done, and logs qa_pass or qa_fail event
    out = outcome.lower()
    if out not in ("pass","fail"):
        raise ValueError("qa outcome must be pass or fail")
    exec_query("update cases set qa_status='Done', qa_user=?, qa_outcome=?, qa_notes=? where case_id=?",
               [qa_user, out, notes, case_id])
    prev = get_last_event_hash(case_id)
    now = datetime.datetime.utcnow()
    action = "qa_" + out
    log_notes = f"qa outcome: {out} | notes: {notes}"
    raw = f"{prev}{case_id}{now}{qa_user}{action}{log_notes}"
    h = hashlib.sha256(raw.encode()).hexdigest()
    exec_query("""
        insert into case_events (event_id, case_id, ts, [user], action, notes, prev_hash, event_hash)
        values (?, ?, ?, ?, ?, ?, ?, ?)
    """, [f"e{random.randint(100000,999999)}", case_id, now, qa_user, action, log_notes, prev, h])

# -------------- export builders --------------
def build_audit_csv(case_id) -> bytes:
    # returns csv bytes for a download button
    df = get_case_events(case_id)
    sio = StringIO()
    df.to_csv(sio, index=False)
    return sio.getvalue().encode("utf-8")

def build_sar_markdown(case_id) -> str:
    # generates a one-pager sar summary from case + notes + qa
    case = get_case_header(case_id)
    if case.empty:
        return "# case not found"
    row = case.iloc[0]
    notes = df_query("select ts, [user], notes from case_events where case_id=? and action='note' order by ts asc", [case_id])
    lines = []
    lines.append(f"# sar summary for case {case_id}")
    lines.append("")
    lines.append(f"- customer id: {row['customer_id']}")
    lines.append(f"- risk score: {row['risk_score']}")
    lines.append(f"- disposition: {row['disposition']}")
    lines.append(f"- reason code: {row['reason_code']}")
    lines.append(f"- created at: {row['created_at']}")
    lines.append("")
    lines.append("## analyst notes")
    if notes.empty:
        lines.append("no analyst notes recorded")
    else:
        for _, r in notes.iterrows():
            lines.append(f"- {r['ts']} ({r['user']}): {r['notes']}")
    lines.append("")
    lines.append("## qa outcome")
    if str(row.get("qa_status","")).lower() == "done":
        lines.append(f"- qa user: {row.get('qa_user','')}")
        lines.append(f"- qa outcome: {row.get('qa_outcome','')}")
        lines.append(f"- qa notes: {row.get('qa_notes','')}")
    else:
        lines.append("qa review not completed")
    return "\n".join(lines)

# -------------- ui --------------
st.set_page_config("aml case desk", layout="wide")
tab = st.sidebar.radio("go to", ["triage", "case", "qa", "exports"])

if tab == "triage":
    st.title("triage view")

    # controls: search, owner filter, risk range, include closed, row limit
    col1, col2, col3, col4, col5 = st.columns([2,2,1,1,1])
    with col1:
        search = st.text_input("search (case_id or customer_id)")
    with col2:
        users_df = get_users_df()
        owner = st.selectbox("owner (optional)", [""] + users_df["user_id"].tolist())
        owner = owner or None
    with col3:
        min_risk = st.number_input("min risk", 0.0, 100.0, value=0.0)
    with col4:
        max_risk = st.number_input("max risk", 0.0, 100.0, value=100.0)
    with col5:
        row_limit = st.number_input("rows", 10, 1000, 50, step=10)

    include_closed = st.checkbox("include closed", value=False)

    cases = get_cases(
        limit=row_limit,
        owner=owner,
        search=search,
        min_risk=min_risk,
        max_risk=max_risk,
        include_closed=include_closed
    )
    st.dataframe(cases, use_container_width=True, height=480)
    st.caption("tip: copy a case_id and open the case tab to view the timeline and take actions")

elif tab == "case":
    st.title("case details")
    case_id = st.text_input("enter case id")
    if case_id:
        header = get_case_header(case_id)
        if header.empty:
            st.warning("case not found")
        else:
            st.subheader("summary")
            st.dataframe(header[["case_id","customer_id","risk_score","status","owner","disposition","reason_code","qa_status","qa_outcome"]], use_container_width=True)

            st.subheader("timeline")
            st.dataframe(get_case_events(case_id), use_container_width=True, height=300)

            st.subheader("actions")
            c1, c2, c3 = st.columns(3)

            with c1:
                st.write("assign owner")
                owner_df = get_users_df().query("role in ['Analyst','Manager']")
                new_owner = st.selectbox("choose owner", owner_df["user_id"].tolist(), key="assign_owner")
                acting_user = st.selectbox("acted by (for audit)", get_users_df()["user_id"].tolist(), key="acting_user")
                if st.button("assign"):
                    assign_owner(case_id, new_owner, acting_user)
                    st.success("owner updated and event logged"); rerun()

            with c2:
                st.write("add note")
                note = st.text_area("note text", key="note_text")
                if st.button("save note"):
                    add_note(case_id, user=acting_user if 'acting_user' in st.session_state else header.iloc[0]["owner"], text=note)
                    st.success("note added"); rerun()

            with c3:
                st.write("set disposition")
                disp = st.selectbox("disposition", ["", "No SAR", "SAR", "Escalate"])
                reason = st.text_input("reason code (eg structuring, pep hit, name mismatch)")
                if st.button("update disposition"):
                    if disp:
                        set_disposition(case_id, user=acting_user if 'acting_user' in st.session_state else header.iloc[0]["owner"], disposition=disp, reason_code=reason)
                        st.success("disposition updated and event logged"); rerun()
                    else:
                        st.warning("select a disposition first")

elif tab == "qa":
    st.title("qa review")
    # let qa choose how many rows to sample
    sample_limit = st.number_input("sample size", 5, 200, 20, step=5)
    sample = get_qa_sample(sample_limit)
    st.dataframe(sample, use_container_width=True, height=400)

    case_id = st.text_input("case id to review", key="qa_case")
    outcome = st.selectbox("qa outcome", ["", "pass", "fail"])
    notes = st.text_input("qa notes")
    qa_user = st.selectbox("qa user", get_users_df().query("role == 'QA'")["user_id"].tolist())

    if st.button("record qa outcome"):
        if case_id and outcome:
            record_qa_outcome(case_id, qa_user, outcome, notes)
            st.success("qa outcome recorded and event logged"); rerun()
        else:
            st.warning("enter case id and pick pass or fail")

elif tab == "exports":
    st.title("exports")
    case_id = st.text_input("case id for export", key="exp_case")

    col1, col2 = st.columns(2)
    with col1:
        if st.button("build audit csv") and case_id:
            csv_bytes = build_audit_csv(case_id)
            st.download_button("download audit csv", csv_bytes, file_name=f"{case_id}_audit.csv", mime="text/csv")
    with col2:
        if st.button("build sar summary") and case_id:
            md_text = build_sar_markdown(case_id)
            st.download_button("download sar summary (md)", md_text, file_name=f"case_{case_id}_sar.md")
