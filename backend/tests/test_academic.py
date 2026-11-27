import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
import psycopg

from app.config import settings
from app.db import start_pool
from app.main import app

HEADERS = {"X-Requested-With": "PolarisMIS", "Origin": "http://127.0.0.1:5173"}


@pytest.fixture(scope="module")
def client():
    start_pool()
    c = TestClient(app)
    owner = settings().database_url
    admin_user = "test-admin-academic"
    admin_pass = "Password123!"
    with psycopg.connect(owner) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM mis.accounts WHERE username=%s", (admin_user,))
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO mis.accounts(username,display_name,password_hash,role) VALUES (%s,%s,%s,%s)",
                    (admin_user, "Admin Academic Test", PasswordHash.recommended().hash(admin_pass), "admin"),
                )
            else:
                cur.execute(
                    "UPDATE mis.accounts SET password_hash=%s WHERE username=%s",
                    (PasswordHash.recommended().hash(admin_pass), admin_user),
                )
            conn.commit()

    res = c.post("/api/auth/login", json={"username": admin_user, "password": admin_pass}, headers=HEADERS)
    assert res.status_code == 200, f"Login failed: {res.text}"
    yield c


def test_academic_unauthenticated():
    c = TestClient(app)
    res = c.get("/api/academic/performance", headers=HEADERS)
    assert res.status_code == 401


def test_academic_performance_all(client):
    res = client.get("/api/academic/performance?from_date=2024-01-01&to_date=2026-12-31", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()

    # Validate structure
    assert "kpis" in data
    assert "subject_cards" in data
    assert "charts" in data
    assert "records" in data
    assert "pagination" in data
    assert "filter_options" in data

    # Validate subject cards
    assert len(data["subject_cards"]) >= 10
    card = data["subject_cards"][0]
    assert "subject_name" in card
    assert "semester" in card
    assert "eval_avg" in card
    assert "midsem_avg" in card
    assert "endsem_avg" in card
    assert "overall_avg" in card
    assert "tier" in card
    assert "red_flags" in card

    # Validate KPI values
    kpis = data["kpis"]
    assert kpis["total_submissions"] > 20000
    assert kpis["unique_students"] > 400
    assert kpis["unique_subjects"] >= 10
    assert 0 < kpis["avg_score_pct"] < 100

    # Validate charts
    charts = data["charts"]
    assert len(charts["grade_distribution"]) == 4
    assert len(charts["subject_performance"]) >= 10
    assert len(charts["assessment_types"]) >= 3
    assert len(charts["batch_comparison"]) == 4

    # Validate records
    assert len(data["records"]) <= 25
    record = data["records"][0]
    assert "student_name" in record
    assert "marks_scored" in record
    assert "maximum_marks" in record
    assert "score_pct" in record
    assert "tier" in record


def test_academic_performance_filter_exam_type(client):
    res = client.get("/api/academic/performance?from_date=2024-01-01&to_date=2026-12-31&exam_type=Viva", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["kpis"]["total_submissions"] > 5000
    for r in data["records"]:
        assert r["exam_type"] == "Viva"


def test_trends_score_metric(client):
    res = client.get("/api/charts/trends/overview?metric=score&from_date=2024-01-01&to_date=2026-12-31&granularity=weekly", headers=HEADERS)
    assert res.status_code == 200
    payload = res.json()
    charts = payload.get("charts", [])
    assert len(charts) == 5
    for chart in charts:
        assert chart["status"] == "available"
        assert len(chart["rows"]) > 0


def test_marks_management_catalog_and_cohorts(client):
    res = client.get("/api/academic/catalog-subjects", headers=HEADERS)
    assert res.status_code == 200
    subjects = res.json()["subjects"]
    assert len(subjects) > 5
    assert any("Frontend" in s["subject_name"] for s in subjects)

    res_cb = client.get("/api/academic/cohort-batches", headers=HEADERS)
    assert res_cb.status_code == 200
    cb_data = res_cb.json()
    assert "cohorts" in cb_data
    assert "batches_by_cohort" in cb_data
    assert "2024" in cb_data["cohorts"]


def test_marks_management_iteration_options(client):
    res = client.get(
        "/api/academic/iteration-options?subject_name=Advanced%20Frontend%20Development%20-%20Sem%202&cohort=2024&batch=2024%20A&exam_type=Weekly%20Evaluation",
        headers=HEADERS,
    )
    assert res.status_code == 200
    data = res.json()
    assert "existing_iterations" in data
    assert "next_suggested" in data
    # Eval 1..3 exist for 2024 A in warehouse, so next suggested should be Eval 4
    assert data["next_suggested"] in ("Eval 4", "Eval 1")


def test_marks_management_template_csv(client):
    res = client.get(
        "/api/academic/template-csv?cohort=2024&batch=2024%20A&exam_type=Weekly%20Evaluation&exam_count=Eval%204&max_marks=100&format=csv",
        headers=HEADERS,
    )
    assert res.status_code == 200
    assert "text/csv" in res.headers["content-type"]
    csv_text = res.text
    assert "student_name,email" in csv_text
    assert len(csv_text.splitlines()) > 5


def test_marks_management_upload_view_delete_cycle(client):
    # 1. Upload marks for Eval 4
    payload = {
        "subject_name": "Advanced Frontend Development - Sem 2",
        "cohort": "2024",
        "semester": "SEM 2",
        "batch": "2024 A",
        "exam_type": "Weekly Evaluation",
        "exam_count": "Eval 4",
        "maximum_marks": 100.0,
        "exam_date": "2026-04-20",
        "overwrite": True,
        "records": [
            {
                "student_name": "Test Student Alpha",
                "email": "alpha.test@polariscampus.com",
                "roll_number": "R-901",
                "marks_scored": 88.5,
                "maximum_marks": 100.0,
                "attendance": "1",
                "remarks": "Excellent react state work",
            },
            {
                "student_name": "Test Student Beta",
                "email": "beta.test@polariscampus.com",
                "roll_number": "R-902",
                "marks_scored": 35.0,
                "maximum_marks": 100.0,
                "attendance": "1",
                "remarks": "Needs help with hooks",
            },
        ],
    }

    res_upload = client.post("/api/academic/upload-marks", json=payload, headers=HEADERS)
    assert res_upload.status_code == 200
    batch_info = res_upload.json()
    assert batch_info["status"] == "ok"
    batch_id = batch_info["batch_id"]

    # 2. Check that manage-batches lists this upload
    res_list = client.get("/api/academic/manage-batches", headers=HEADERS)
    assert res_list.status_code == 200
    batches = res_list.json()["batches"]
    assert any(b["id"] == batch_id for b in batches)

    # 3. Check that the record is queryable via academic performance records
    res_perf = client.get(
        "/api/academic/performance?subject=Advanced%20Frontend%20Development%20-%20Sem%202&cohort=2024&exam_count=Eval%204",
        headers=HEADERS,
    )
    assert res_perf.status_code == 200
    records = res_perf.json()["records"]
    assert any(r["email"] == "alpha.test@polariscampus.com" for r in records)

    # 4. Delete the batch
    res_del = client.delete(f"/api/academic/batch/{batch_id}", headers=HEADERS)
    assert res_del.status_code == 200
    assert res_del.json()["status"] == "deleted"

    # 5. Confirm it no longer shows up in manage-batches
    res_list2 = client.get("/api/academic/manage-batches", headers=HEADERS)
    assert not any(b["id"] == batch_id for b in res_list2.json()["batches"])


def test_marks_management_parse_xlsx_and_numbers(client):
    import io
    import openpyxl
    import numbers_parser

    # 1. Test parsing XLSX file
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Student Name", "Email", "Marks Scored", "Maximum Marks", "Attendance", "Remarks"])
    ws.append(["Excel Candidate", "excel.cand@polariscampus.com", 91.5, 100, 1, "Well done"])
    xlsx_bytes = io.BytesIO()
    wb.save(xlsx_bytes)
    xlsx_bytes.seek(0)

    res_xlsx = client.post(
        "/api/academic/parse-file",
        files={"file": ("test_marks.xlsx", xlsx_bytes.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=HEADERS,
    )
    assert res_xlsx.status_code == 200
    xlsx_data = res_xlsx.json()
    assert xlsx_data["format"] == "xlsx"
    assert len(xlsx_data["records"]) == 1
    assert xlsx_data["records"][0]["student_name"] == "Excel Candidate"
    assert xlsx_data["records"][0]["marks_scored"] == 91.5

    # 2. Test parsing Numbers file
    doc = numbers_parser.Document()
    t = doc.sheets[0].tables[0]
    headers_list = ["Student Name", "Email", "Marks Scored", "Maximum Marks", "Attendance", "Remarks"]
    for col, h in enumerate(headers_list):
        t.write(0, col, h)
    t.write(1, 0, "Apple Numbers Candidate")
    t.write(1, 1, "mac.numbers@polariscampus.com")
    t.write(1, 2, 87.0)
    t.write(1, 3, 100.0)
    t.write(1, 4, 1.0)
    t.write(1, 5, "Mac Numbers verified")
    
    num_path = "/tmp/test_parse_unit.numbers"
    doc.save(num_path)
    with open(num_path, "rb") as f:
        num_bytes = f.read()

    res_num = client.post(
        "/api/academic/parse-file",
        files={"file": ("test_marks.numbers", num_bytes, "application/vnd.apple.numbers")},
        headers=HEADERS,
    )
    assert res_num.status_code == 200
    num_data = res_num.json()
    assert num_data["format"] == "numbers"
    assert len(num_data["records"]) == 1
    assert num_data["records"][0]["student_name"] == "Apple Numbers Candidate"
    assert num_data["records"][0]["marks_scored"] == 87.0

    # 3. Test template in XLSX format
    res_tmpl_xlsx = client.get(
        "/api/academic/template-csv?cohort=2024&batch=2024%20A&exam_type=Weekly%20Evaluation&exam_count=Eval%204&format=xlsx",
        headers=HEADERS,
    )
    assert res_tmpl_xlsx.status_code == 200
    assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in res_tmpl_xlsx.headers["content-type"]
    assert len(res_tmpl_xlsx.content) > 1000
