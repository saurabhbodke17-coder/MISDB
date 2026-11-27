import csv
import io
import re
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from .analytics import Filters, filters
from .auth import current_user
from .db import connection, read_connection

router = APIRouter(prefix="/academic", tags=["Academic Performance"])

NUM_REGEX = r"^[0-9]+(\.[0-9]+)?$"


def clean_subject_title(name: str) -> str:
    s = name.strip()
    s = re.sub(r'(?i)\badvance\b(?=\s+[a-z])', 'Advanced', s)
    s = re.sub(r'(?i)programing', 'Programming', s)
    s = re.sub(r'(?i)dev[elo]*pment', 'Development', s)
    s = re.sub(r'(?i)with\s+programming', 'Using Programming', s)
    s = re.sub(r'\s*-\s*', ' - ', s)
    s = re.sub(r'\s+', ' ', s)
    return s


def canonical_subject_key(name: str) -> str:
    s = clean_subject_title(name)
    s = re.sub(r'\([^)]*\)', '', s)
    s = re.sub(r'(?i)[-\s]*sem(ester)?\s*[0-9]+', '', s)
    s = re.sub(r'[^a-z0-9]', '', s.lower())
    s = re.sub(r'systems$', 'system', s)
    s = re.sub(r'basics$', 'basic', s)
    return s


def build_exams_filter(
    conn,
    from_date: date | None = None,
    to_date: date | None = None,
    batch_id: UUID | None = None,
    semester_id: UUID | None = None,
    graduation_year_id: UUID | None = None,
    exam_type: str | None = None,
    subject: str | None = None,
    tier: str | None = None,
    search: str | None = None,
    batch: str | None = None,
    cohort: str | None = None,
):
    where = [
        "marks_scored ~ %(num_pat)s",
        "maximum_marks ~ %(num_pat)s",
        "maximum_marks::numeric > 0",
    ]
    params: dict[str, Any] = {"num_pat": NUM_REGEX, "p1": "1"}

    # If subject is specified, do not constrain by global attendance from_date/to_date
    if from_date and not subject:
        where.append("exam_date >= %(from_date)s")
        params["from_date"] = from_date
    if to_date and not subject:
        where.append("exam_date <= %(to_date)s")
        params["to_date"] = to_date

    if semester_id:
        sem = conn.execute(
            "SELECT number FROM semesters WHERE id = %(sid)s", {"sid": semester_id}
        ).fetchone()
        if sem:
            num = sem["number"]
            where.append("semester ILIKE %(sem_pat)s")
            params["sem_pat"] = f"%{num}%"
        else:
            return "1=0", {}

    if cohort and cohort.lower() != "all":
        coh_match = re.search(r'\d{4}', cohort)
        coh_val = coh_match.group(0) if coh_match else cohort.strip()
        where.append("batch LIKE %(cohort_filter_str)s")
        params["cohort_filter_str"] = f"{coh_val}%"

    if batch and batch.lower() != "all":
        where.append("batch ILIKE %(batch_filter_str)s")
        params["batch_filter_str"] = f"%{batch}%"

    if graduation_year_id:
        gy = conn.execute(
            "SELECT start_year FROM graduation_years WHERE id = %(gyid)s",
            {"gyid": graduation_year_id},
        ).fetchone()
        if gy:
            yr = gy["start_year"]
            where.append("batch LIKE %(gy_pat)s")
            params["gy_pat"] = f"{yr}%"
        else:
            return "1=0", {}

    if cohort and cohort.lower() != "all":
        coh_match = re.search(r'\d{4}', cohort)
        coh_val = coh_match.group(0) if coh_match else cohort.strip()
        where.append("batch LIKE %(cohort_filter_str)s")
        params["cohort_filter_str"] = f"{coh_val}%"

    if batch and batch.lower() != "all":
        where.append("batch ILIKE %(batch_filter_str)s")
        params["batch_filter_str"] = f"%{batch}%"

    if batch_id:
        b_info = conn.execute(
            """
            SELECT b.name, gy.start_year
            FROM batches b
            JOIN year_specializations ys ON ys.id=b.year_specialization_id
            JOIN graduation_years gy ON gy.id=ys.graduation_year_id
            WHERE b.id = %(bid)s
            """,
            {"bid": batch_id},
        ).fetchone()
        if b_info:
            yr = b_info["start_year"]
            b_name = b_info["name"].lower()
            sec = "A" if "section a" in b_name else ("B" if "section b" in b_name else ("C" if "section c" in b_name else None))
            if sec:
                where.append("batch = %(batch_name)s")
                params["batch_name"] = f"{yr} {sec}"
            else:
                return "1=0", {}
        else:
            return "1=0", {}

    if cohort and cohort.lower() != "all":
        coh_match = re.search(r'\d{4}', cohort)
        coh_val = coh_match.group(0) if coh_match else cohort.strip()
        where.append("batch LIKE %(cohort_filter_str)s")
        params["cohort_filter_str"] = f"{coh_val}%"

    if batch and batch.lower() != "all":
        where.append("batch ILIKE %(batch_filter_str)s")
        params["batch_filter_str"] = f"%{batch}%"

    if exam_type and exam_type.lower() != "all":
        et_lower = exam_type.lower()
        if any(k in et_lower for k in ["internal", "eval", "weekly"]):
            where.append("exam_type IN ('Internal Evaluation', 'Evaluations', 'Evaluation')")
        elif "viva" in et_lower:
            where.append("exam_type ILIKE %(etype_viva)s")
            params["etype_viva"] = "%Viva%"
        elif "mid" in et_lower:
            where.append("(exam_type ILIKE %(etype_mid1)s OR exam_type ILIKE %(etype_mid2)s)")
            params["etype_mid1"] = "%Mid-Sem%"
            params["etype_mid2"] = "%Mid Sem%"
        elif "end" in et_lower:
            where.append("(exam_type ILIKE %(etype_end1)s OR exam_type ILIKE %(etype_end2)s)")
            params["etype_end1"] = "%End-Sem%"
            params["etype_end2"] = "%End Sem%"
        else:
            where.append("exam_type ILIKE %(etype)s")
            params["etype"] = f"%{exam_type}%"

    if subject and subject.lower() != "all":
        target_ckey = canonical_subject_key(subject)
        matching_raws = []
        try:
            raw_rows = conn.execute("SELECT DISTINCT subject_name FROM internal_data.exams_latest WHERE length(trim(subject_name)) > 2").fetchall()
            matching_raws = [r["subject_name"] for r in raw_rows if canonical_subject_key(r["subject_name"]) == target_ckey or r["subject_name"].lower() == subject.lower() or subject.lower() in r["subject_name"].lower()]
        except Exception:
            pass
        if matching_raws:
            where.append("subject_name = ANY(%(subj_list)s)")
            params["subj_list"] = matching_raws
        else:
            where.append("subject_name ILIKE %(subj)s")
            params["subj"] = f"%{subject}%"

    if search and search.strip():
        where.append("(student_name ILIKE %(search)s OR email ILIKE %(search)s OR subject_name ILIKE %(search)s)")
        params["search"] = f"%{search.strip()}%"

    if tier and tier.lower() != "all":
        t = tier.lower()
        if "distinction" in t or "75" in t:
            where.append("(marks_scored::numeric / maximum_marks::numeric) >= 0.75")
        elif "first" in t or "60" in t:
            where.append("(marks_scored::numeric / maximum_marks::numeric) >= 0.60 AND (marks_scored::numeric / maximum_marks::numeric) < 0.75")
        elif "pass" in t or "40" in t:
            where.append("(marks_scored::numeric / maximum_marks::numeric) >= 0.40 AND (marks_scored::numeric / maximum_marks::numeric) < 0.60")
        elif "risk" in t or "fail" in t:
            where.append("(marks_scored::numeric / maximum_marks::numeric) < 0.40")

    return " AND ".join(where), params


def serialize_val(val):
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, (date,)):
        return str(val)
    if isinstance(val, UUID):
        return str(val)
    return val


def fetch_subject_cards(
    conn,
    where_clause: str,
    params: dict[str, Any],
    sem_filter: str | None = None,
    cohort_filter: str | None = None,
    batch_filter: str | None = None,
    clean_subject: str | None = None,
    clean_search: str | None = None,
) -> list[dict[str, Any]]:
    # 1. Reading from internal_data.cwa via run_readonly_query
    cwa_rows = []
    where_cwa = ["maximum_marks > 0"]
    if sem_filter:
        where_cwa.append(f"semester ILIKE '%%{sem_filter}%%'")
    if cohort_filter:
        clean_coh_esc = cohort_filter.replace("'", "''")
        where_cwa.append(f"batch LIKE '%%{clean_coh_esc}%%'")
    if batch_filter:
        clean_batch_esc = batch_filter.replace("'", "''")
        where_cwa.append(f"batch ILIKE '%%{clean_batch_esc}%%'")
    if clean_subject:
        clean_subj_esc = clean_subject.replace("'", "''")
        where_cwa.append(f"subject_name ILIKE '%%{clean_subj_esc}%%'")
    if clean_search:
        clean_search_esc = clean_search.replace("'", "''")
        where_cwa.append(f"(subject_name ILIKE '%%{clean_search_esc}%%' OR batch ILIKE '%%{clean_search_esc}%%')")
    where_cwa_str = " AND ".join(where_cwa)

    cwa_sql = f"""
        SELECT 
            COALESCE(NULLIF(substring(batch from '^[0-9]{{4}}'), ''), 'General') as cohort,
            semester,
            subject_name,
            string_agg(DISTINCT batch, ', ' ORDER BY batch) as batches,
            count(DISTINCT email) as student_count,
            round(avg(CASE WHEN exam_type = 'Internal Evaluation' THEN marks_scored * 100.0 / NULLIF(maximum_marks, 0) END), 1) as eval_avg,
            round(avg(CASE WHEN exam_type = 'Mid-Sem' THEN marks_scored * 100.0 / NULLIF(maximum_marks, 0) END), 1) as midsem_avg,
            round(avg(CASE WHEN exam_type = 'End-Sem' THEN marks_scored * 100.0 / NULLIF(maximum_marks, 0) END), 1) as endsem_avg
        FROM internal_data.cwa
        WHERE {where_cwa_str}
        GROUP BY 1, semester, subject_name
        ORDER BY semester, cohort, subject_name
    """
    try:
        res = conn.execute("SELECT public.run_readonly_query(%s)", (cwa_sql,)).fetchall()
        cwa_rows = res[0]["run_readonly_query"] if res and res[0] and res[0]["run_readonly_query"] else []
    except Exception:
        cwa_rows = []

    # 2. Metrics from internal_data.exams_latest
    exams_where = ["maximum_marks::numeric > 0", "length(trim(subject_name)) > 2"]
    exams_params: dict[str, Any] = {}
    if sem_filter:
        exams_where.append("semester ILIKE %(sem_f)s")
        exams_params["sem_f"] = f"%{sem_filter}%"
    if cohort_filter:
        exams_where.append("batch LIKE %(coh_f)s")
        exams_params["coh_f"] = f"{cohort_filter}%"
    if batch_filter:
        exams_where.append("batch ILIKE %(bat_f)s")
        exams_params["bat_f"] = f"%{batch_filter}%"
    if clean_subject:
        exams_where.append("subject_name ILIKE %(sub_f)s")
        exams_params["sub_f"] = f"%{clean_subject}%"
    if clean_search:
        exams_where.append("(subject_name ILIKE %(sea_f)s OR batch ILIKE %(sea_f)s)")
        exams_params["sea_f"] = f"%{clean_search}%"
    exams_where_str = " AND ".join(exams_where)

    exams_sql = f"""
        SELECT 
            COALESCE(NULLIF(substring(batch from '^[0-9]{{4}}'), ''), 'General') as cohort,
            subject_name,
            semester,
            string_agg(DISTINCT batch, ', ' ORDER BY batch) as batches,
            count(DISTINCT email) as student_count,
            round(avg(CASE WHEN exam_type = 'Viva' THEN (marks_scored::numeric / maximum_marks::numeric) * 100 END), 1) as viva_avg,
            round(avg(CASE WHEN exam_type IN ('Evaluations', 'Evaluation') THEN (marks_scored::numeric / maximum_marks::numeric) * 100 END), 1) as raw_eval_avg,
            round(avg(CASE WHEN exam_type = 'Mid-Sem' THEN (marks_scored::numeric / maximum_marks::numeric) * 100 END), 1) as raw_midsem_avg
        FROM internal_data.exams_latest
        WHERE {exams_where_str}
        GROUP BY 1, subject_name, semester
    """
    try:
        exams_rows = conn.execute(exams_sql, exams_params).fetchall()
    except Exception:
        exams_rows = []

    combined: dict[tuple[str, str, str], dict[str, Any]] = {}

    for c in cwa_rows:
        cohort = c.get("cohort") or "General"
        sem = c.get("semester") or ""
        sn = clean_subject_title(c.get("subject_name") or "")
        ckey = canonical_subject_key(sn)
        key = (cohort, sem, ckey)

        combined[key] = {
            "cohort": cohort,
            "semester": sem,
            "subject_name": sn,
            "batches": set(b.strip() for b in (c.get("batches") or "").split(",") if b.strip()),
            "student_count": c.get("student_count") or 0,
            "eval_avg": float(c["eval_avg"]) if c.get("eval_avg") is not None else None,
            "midsem_avg": float(c["midsem_avg"]) if c.get("midsem_avg") is not None else None,
            "endsem_avg": float(c["endsem_avg"]) if c.get("endsem_avg") is not None else None,
            "viva_avg": None,
        }

    for r in exams_rows:
        cohort = r.get("cohort") or "General"
        sem = r.get("semester") or ""
        sn = clean_subject_title(r.get("subject_name") or "")
        ckey = canonical_subject_key(sn)
        key = (cohort, sem, ckey)

        ex_batches = set(b.strip() for b in (r.get("batches") or "").split(",") if b.strip())
        viva = float(r["viva_avg"]) if r.get("viva_avg") is not None else None
        raw_eval = float(r["raw_eval_avg"]) if r.get("raw_eval_avg") is not None else None
        raw_midsem = float(r["raw_midsem_avg"]) if r.get("raw_midsem_avg") is not None else None
        st_count = r.get("student_count") or 0

        if key in combined:
            entry = combined[key]
            entry["batches"].update(ex_batches)
            if st_count > entry["student_count"]:
                entry["student_count"] = st_count
            if viva is not None:
                entry["viva_avg"] = viva
            if entry["eval_avg"] is None and raw_eval is not None:
                entry["eval_avg"] = raw_eval
            if entry["midsem_avg"] is None and raw_midsem is not None:
                entry["midsem_avg"] = raw_midsem
            if len(sn) > len(entry["subject_name"]):
                entry["subject_name"] = sn
        else:
            combined[key] = {
                "cohort": cohort,
                "semester": sem,
                "subject_name": sn,
                "batches": ex_batches,
                "student_count": st_count,
                "eval_avg": raw_eval,
                "midsem_avg": raw_midsem,
                "endsem_avg": None,
                "viva_avg": viva,
            }

    # 3. Local application DB metrics (mis.academic_records & mis.assessment_batches)
    try:
        with connection() as local_conn:
            loc_where = ["r.deleted_at IS NULL", "b.deleted_at IS NULL", "r.maximum_marks > 0"]
            loc_params = {}
            if sem_filter:
                loc_where.append("b.semester ILIKE %(sem_f)s")
                loc_params["sem_f"] = f"%{sem_filter}%"
            if cohort_filter:
                loc_where.append("b.cohort = %(coh_f)s")
                loc_params["coh_f"] = str(cohort_filter)
            if batch_filter:
                loc_where.append("b.batch ILIKE %(bat_f)s")
                loc_params["bat_f"] = f"%{batch_filter}%"
            if clean_subject:
                loc_where.append("b.subject_name ILIKE %(sub_f)s")
                loc_params["sub_f"] = f"%{clean_subject}%"
            if clean_search:
                loc_where.append("(b.subject_name ILIKE %(sea_f)s OR b.batch ILIKE %(sea_f)s)")
                loc_params["sea_f"] = f"%{clean_search}%"

            loc_sql = f"""
                SELECT 
                    b.cohort,
                    b.semester,
                    b.subject_name,
                    string_agg(DISTINCT b.batch, ', ' ORDER BY b.batch) as batches,
                    count(DISTINCT r.email) as student_count,
                    round(avg(CASE WHEN b.exam_type IN ('Weekly Evaluation', 'Internal Evaluation', 'Evaluations', 'Evaluation') THEN (r.marks_scored / NULLIF(r.maximum_marks, 0)) * 100 END), 1) as eval_avg,
                    round(avg(CASE WHEN b.exam_type = 'Viva Voce' OR b.exam_type ILIKE '%%Viva%%' THEN (r.marks_scored / NULLIF(r.maximum_marks, 0)) * 100 END), 1) as viva_avg,
                    round(avg(CASE WHEN b.exam_type ILIKE '%%Mid%%' THEN (r.marks_scored / NULLIF(r.maximum_marks, 0)) * 100 END), 1) as midsem_avg,
                    round(avg(CASE WHEN b.exam_type ILIKE '%%End%%' THEN (r.marks_scored / NULLIF(r.maximum_marks, 0)) * 100 END), 1) as endsem_avg
                FROM mis.academic_records r
                JOIN mis.assessment_batches b ON b.id = r.batch_id
                WHERE {' AND '.join(loc_where)}
                GROUP BY 1, 2, 3
            """
            loc_rows = local_conn.execute(loc_sql, loc_params).fetchall()
            for lr in loc_rows:
                cohort = lr.get("cohort") or "General"
                sem = lr.get("semester") or ""
                sn = clean_subject_title(lr.get("subject_name") or "")
                ckey = canonical_subject_key(sn)
                key = (cohort, sem, ckey)

                loc_batches = set(b.strip() for b in (lr.get("batches") or "").split(",") if b.strip())
                st_count = lr.get("student_count") or 0
                loc_eval = float(lr["eval_avg"]) if lr.get("eval_avg") is not None else None
                loc_viva = float(lr["viva_avg"]) if lr.get("viva_avg") is not None else None
                loc_mid = float(lr["midsem_avg"]) if lr.get("midsem_avg") is not None else None
                loc_end = float(lr["endsem_avg"]) if lr.get("endsem_avg") is not None else None

                if key in combined:
                    entry = combined[key]
                    entry["batches"].update(loc_batches)
                    if st_count > entry["student_count"]:
                        entry["student_count"] = st_count
                    if loc_eval is not None:
                        entry["eval_avg"] = loc_eval
                    if loc_viva is not None:
                        entry["viva_avg"] = loc_viva
                    if loc_mid is not None:
                        entry["midsem_avg"] = loc_mid
                    if loc_end is not None:
                        entry["endsem_avg"] = loc_end
                else:
                    combined[key] = {
                        "cohort": cohort,
                        "semester": sem,
                        "subject_name": sn,
                        "batches": loc_batches,
                        "student_count": st_count,
                        "eval_avg": loc_eval,
                        "midsem_avg": loc_mid,
                        "endsem_avg": loc_end,
                        "viva_avg": loc_viva,
                    }
    except Exception:
        pass

    cards = []
    for (cohort, sem, ckey), entry in combined.items():
        cards.append({
            "id": f"{cohort}-{sem}-{ckey}",
            "cohort": cohort,
            "subject_name": entry["subject_name"],
            "semester": sem,
            "batches": ", ".join(sorted(entry["batches"])),
            "student_count": entry["student_count"],
            "eval_avg": entry["eval_avg"],
            "viva_avg": entry["viva_avg"],
            "midsem_avg": entry["midsem_avg"],
            "endsem_avg": entry["endsem_avg"],
            "overall_avg": 0.0,
            "tier": "Pass",
            "formula": "",
            "red_flags": [],
        })

    cards.sort(key=lambda x: (x["semester"], x["cohort"], x["subject_name"]))

    if clean_search:
        s_lower = clean_search.lower()
        cards = [
            c for c in cards
            if s_lower in c["subject_name"].lower()
            or s_lower in c["semester"].lower()
            or s_lower in c["batches"].lower()
            or s_lower in c.get("cohort", "").lower()
        ]

    return cards


def fetch_student_records(
    conn,
    subject: str | None = None,
    cohort: str | None = None,
    sem_filter: str | None = None,
    batch_filter: str | None = None,
    exam_type: str | None = None,
    exam_count: str | None = None,
    tier: str | None = None,
    search: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page: int = 1,
    page_size: int = 25,
    sort_by: str = "date_desc",
) -> tuple[list[dict[str, Any]], int]:
    where_u = ["u.maximum_marks::numeric > 0", "length(trim(u.subject_name)) > 2"]

    # 1. Subject filter with smart canonical resolution
    if subject and subject.lower() != "all":
        target_ckey = canonical_subject_key(subject)
        matching_raws = []
        try:
            raw_res = conn.execute("SELECT public.run_readonly_query(%s)", ("SELECT DISTINCT subject_name FROM internal_data.cwa UNION SELECT DISTINCT subject_name FROM internal_data.exams_latest",)).fetchall()
            all_raws = [r["subject_name"] for r in (raw_res[0]["run_readonly_query"] if raw_res else []) if r.get("subject_name") and len(r["subject_name"].strip()) > 2]
            matching_raws = [r for r in all_raws if canonical_subject_key(r) == target_ckey or r.lower() == subject.lower() or subject.lower() in r.lower()]
        except Exception:
            pass
        if matching_raws:
            clean_raws = [r.replace("'", "''") for r in matching_raws]
            in_clause = ", ".join(f"'{x}'" for x in clean_raws)
            where_u.append(f"u.subject_name IN ({in_clause})")
        else:
            subj_esc = subject.replace("'", "''")
            where_u.append(f"u.subject_name ILIKE '%%{subj_esc}%%'")

    # 2. Cohort filter
    if cohort and cohort.lower() != "all":
        coh_match = re.search(r'\d{4}', cohort)
        coh_val = coh_match.group(0) if coh_match else cohort.strip()
        coh_esc = coh_val.replace("'", "''")
        where_u.append(f"u.batch LIKE '{coh_esc}%%'")

    # 3. Semester filter
    if sem_filter:
        sem_esc = sem_filter.replace("'", "''")
        where_u.append(f"u.semester ILIKE '%%{sem_esc}%%'")

    # 4. Batch filter
    if batch_filter:
        bat_esc = batch_filter.replace("'", "''")
        where_u.append(f"u.batch ILIKE '%%{bat_esc}%%'")

    # 5. Exam type filter
    if exam_type and exam_type.lower() != "all":
        et_lower = exam_type.lower()
        if any(k in et_lower for k in ["internal", "eval", "weekly"]):
            where_u.append("u.exam_type IN ('Internal Evaluation', 'Evaluations', 'Evaluation')")
        elif "viva" in et_lower:
            where_u.append("u.exam_type ILIKE '%%viva%%'")
        elif "mid" in et_lower:
            where_u.append("(u.exam_type ILIKE '%%mid-sem%%' OR u.exam_type ILIKE '%%mid sem%%' OR u.exam_type ILIKE '%%midterm%%')")
        elif "end" in et_lower:
            where_u.append("(u.exam_type ILIKE '%%end-sem%%' OR u.exam_type ILIKE '%%end sem%%' OR u.exam_type ILIKE '%%endterm%%')")
        else:
            et_esc = exam_type.replace("'", "''")
            where_u.append(f"u.exam_type ILIKE '%%{et_esc}%%'")

    # 5b. Exam count / iteration filter (e.g. 'Eval 1', 'Eval 2', 'Viva 1', 'Viva 2')
    if exam_count and exam_count.lower() != "all":
        ec_clean = exam_count.strip()
        num_match = re.search(r'\d+', ec_clean)
        if num_match:
            num = num_match.group(0)
            if "viva" in ec_clean.lower() or (exam_type and "viva" in exam_type.lower()):
                where_u.append(f"(u.exam_count ILIKE '%%Viva {num}%%' OR u.exam_count ILIKE '%%Viva-{num}%%' OR u.exam_count ILIKE '%%Viva{num}%%')")
            else:
                where_u.append(f"(u.exam_count ILIKE '%%Eval {num}%%' OR u.exam_count ILIKE '%%Evaluation {num}%%' OR u.exam_count ILIKE '%%Evaluation-{num}%%' OR u.exam_count ILIKE '%%Eval{num}%%')")
        else:
            ec_esc = ec_clean.replace("'", "''")
            where_u.append(f"u.exam_count ILIKE '%%{ec_esc}%%'")

    # 6. Performance tier
    if tier and tier.lower() != "all":
        t = tier.lower()
        if "distinction" in t or "75" in t:
            where_u.append("(u.marks_scored::numeric / u.maximum_marks::numeric) >= 0.75")
        elif "first" in t or "60" in t:
            where_u.append("(u.marks_scored::numeric / u.maximum_marks::numeric) >= 0.60 AND (u.marks_scored::numeric / u.maximum_marks::numeric) < 0.75")
        elif "pass" in t or "40" in t:
            where_u.append("(u.marks_scored::numeric / u.maximum_marks::numeric) >= 0.40 AND (u.marks_scored::numeric / u.maximum_marks::numeric) < 0.60")
        elif "risk" in t or "fail" in t:
            where_u.append("(u.marks_scored::numeric / u.maximum_marks::numeric) < 0.40")

    # 7. Search filter
    if search and search.strip():
        s_esc = search.strip().replace("'", "''")
        s_conds = [
            f"u.student_name ILIKE '%%{s_esc}%%'",
            f"u.email ILIKE '%%{s_esc}%%'",
            f"u.subject_name ILIKE '%%{s_esc}%%'",
            f"u.batch ILIKE '%%{s_esc}%%'",
        ]
        if "advanced" in s_esc.lower():
            alt_s = re.sub(r'(?i)advanced', 'advance', s_esc)
            s_conds.append(f"u.subject_name ILIKE '%%{alt_s}%%'")
        elif "advance" in s_esc.lower():
            alt_s = re.sub(r'(?i)advance', 'advanced', s_esc)
            s_conds.append(f"u.subject_name ILIKE '%%{alt_s}%%'")
        where_u.append(f"({' OR '.join(s_conds)})")

    # 8. Date bounds
    # If a specific subject or cohort is queried, milestone assessments are bounded by that
    # subject's semester timeline; do not let global attendance date bounds prune historical student records.
    if from_date and not subject and not cohort:
        where_u.append(f"u.exam_date >= '{from_date}'")
    if to_date and not subject and not cohort:
        where_u.append(f"u.exam_date <= '{to_date}'")

    where_u_str = " AND ".join(where_u)

    # 9. Sort ordering
    sort_sql = {
        "date_desc": "u.exam_date DESC, u.student_name ASC",
        "date_asc": "u.exam_date ASC, u.student_name ASC",
        "score_desc": "(u.marks_scored::numeric / u.maximum_marks::numeric) DESC, u.student_name ASC",
        "score_asc": "(u.marks_scored::numeric / u.maximum_marks::numeric) ASC, u.student_name ASC",
        "name_asc": "u.student_name ASC, u.exam_date DESC",
    }.get(sort_by, "u.exam_date DESC, u.student_name ASC")

    limit = page_size
    offset = (page - 1) * page_size

    count_sql = f"""
    SELECT count(*) as total
    FROM (
        SELECT id::text, batch, semester, student_name, email, exam_date::text, exam_type, exam_count, attendance::text, subject_name, maximum_marks::text, marks_scored::text
        FROM internal_data.exams_latest
        WHERE maximum_marks::numeric > 0 AND length(trim(subject_name)) > 2
        UNION ALL
        SELECT id::text, batch, semester, student_name, email, exam_date::text, exam_type, exam_count, attendance::text, subject_name, maximum_marks::text, marks_scored::text
        FROM internal_data.cwa c
        WHERE maximum_marks > 0 AND length(trim(subject_name)) > 2
          AND NOT EXISTS (
              SELECT 1 FROM internal_data.exams_latest e
              WHERE e.email = c.email 
                AND e.exam_date::date = c.exam_date 
                AND (e.exam_type = c.exam_type OR (e.exam_type IN ('Evaluations', 'Evaluation') AND c.exam_type = 'Internal Evaluation'))
          )
    ) u
    WHERE {where_u_str}
    """

    rec_sql = f"""
    SELECT 
        u.id,
        u.batch,
        u.semester,
        u.student_name,
        u.email,
        u.exam_date::text as exam_date,
        u.exam_type,
        u.exam_count,
        u.attendance,
        u.subject_name,
        u.maximum_marks,
        u.marks_scored,
        ROUND((u.marks_scored::numeric / NULLIF(u.maximum_marks::numeric, 0)) * 100, 1) as score_pct,
        CASE
            WHEN (u.marks_scored::numeric / NULLIF(u.maximum_marks::numeric, 0)) >= 0.75 THEN 'Distinction'
            WHEN (u.marks_scored::numeric / NULLIF(u.maximum_marks::numeric, 0)) >= 0.60 THEN 'First Class'
            WHEN (u.marks_scored::numeric / NULLIF(u.maximum_marks::numeric, 0)) >= 0.40 THEN 'Pass'
            ELSE 'At Risk'
        END as tier,
        u.feedback_summary,
        u.question_one_progress_tracking,
        u.question_two_technical_understanding,
        u.question_three_problem_solving_data_structures,
        u.communication
    FROM (
        SELECT id::text, batch, semester, student_name, email, exam_date::text, exam_type, exam_count, attendance::text, subject_name, maximum_marks::text, marks_scored::text, feedback_summary, question_one_progress_tracking, question_two_technical_understanding, question_three_problem_solving_data_structures, communication
        FROM internal_data.exams_latest
        WHERE maximum_marks::numeric > 0 AND length(trim(subject_name)) > 2
        UNION ALL
        SELECT id::text, batch, semester, student_name, email, exam_date::text, exam_type, exam_count, attendance::text, subject_name, maximum_marks::text, marks_scored::text, NULL as feedback_summary, NULL as question_one_progress_tracking, NULL as question_two_technical_understanding, NULL as question_three_problem_solving_data_structures, NULL as communication
        FROM internal_data.cwa c
        WHERE maximum_marks > 0 AND length(trim(subject_name)) > 2
          AND NOT EXISTS (
              SELECT 1 FROM internal_data.exams_latest e
              WHERE e.email = c.email 
                AND e.exam_date::date = c.exam_date 
                AND (e.exam_type = c.exam_type OR (e.exam_type IN ('Evaluations', 'Evaluation') AND c.exam_type = 'Internal Evaluation'))
          )
    ) u
    WHERE {where_u_str}
    ORDER BY {sort_sql}
    LIMIT {limit} OFFSET {offset}
    """

    records_rows = []
    total_records = 0

    try:
        count_res = conn.execute("SELECT public.run_readonly_query(%s)", (count_sql,)).fetchall()
        total_records = count_res[0]["run_readonly_query"][0]["total"] if count_res and count_res[0].get("run_readonly_query") else 0
        
        rec_res = conn.execute("SELECT public.run_readonly_query(%s)", (rec_sql,)).fetchall()
        records_rows = rec_res[0]["run_readonly_query"] if rec_res and rec_res[0].get("run_readonly_query") else []
        for r in records_rows:
            r["subject_name"] = clean_subject_title(r.get("subject_name", ""))
            raw_et = (r.get("exam_type") or "").strip()
            if raw_et in ("Evaluations", "Evaluation", "Internal Evaluation"):
                r["exam_type"] = "Weekly Evaluation"
    except Exception:
        records_rows = []
        total_records = 0

    # Query local application DB (mis.academic_records & mis.assessment_batches)
    local_records = []
    try:
        with connection() as local_conn:
            loc_where = ["r.deleted_at IS NULL", "b.deleted_at IS NULL", "r.maximum_marks > 0"]
            loc_params: dict[str, Any] = {}
            if subject and subject.lower() != "all":
                target_ckey = canonical_subject_key(subject)
                sub_rows = local_conn.execute("SELECT DISTINCT subject_name FROM mis.assessment_batches WHERE deleted_at IS NULL").fetchall()
                matching_subs = [r["subject_name"] for r in sub_rows if canonical_subject_key(r["subject_name"]) == target_ckey or r["subject_name"].lower() == subject.lower() or subject.lower() in r["subject_name"].lower()]
                if matching_subs:
                    loc_where.append("b.subject_name = ANY(%(s_subs)s)")
                    loc_params["s_subs"] = matching_subs
                else:
                    loc_where.append("b.subject_name ILIKE %(s_sub)s")
                    loc_params["s_sub"] = f"%{subject}%"
            if cohort and cohort.lower() != "all":
                coh_m = re.search(r'\d{4}', cohort)
                coh_val = coh_m.group(0) if coh_m else cohort.strip()
                loc_where.append("b.cohort = %(coh_val)s")
                loc_params["coh_val"] = coh_val
            if sem_filter:
                loc_where.append("b.semester ILIKE %(sem_f)s")
                loc_params["sem_f"] = f"%{sem_filter}%"
            if batch_filter:
                loc_where.append("b.batch ILIKE %(bat_f)s")
                loc_params["bat_f"] = f"%{batch_filter}%"
            if exam_type and exam_type.lower() != "all":
                et_l = exam_type.lower()
                if any(k in et_l for k in ["internal", "eval", "weekly"]):
                    loc_where.append("b.exam_type IN ('Weekly Evaluation', 'Internal Evaluation', 'Evaluations', 'Evaluation')")
                elif "viva" in et_l:
                    loc_where.append("b.exam_type ILIKE '%%viva%%'")
                elif "mid" in et_l:
                    loc_where.append("b.exam_type ILIKE '%%mid%%'")
                elif "end" in et_l:
                    loc_where.append("b.exam_type ILIKE '%%end%%'")
            if exam_count and exam_count.lower() != "all":
                ec_clean = exam_count.strip()
                num_match = re.search(r'\d+', ec_clean)
                if num_match:
                    num = num_match.group(0)
                    if "viva" in ec_clean.lower() or (exam_type and "viva" in exam_type.lower()):
                        loc_where.append("(b.exam_count ILIKE %(v1)s OR b.exam_count ILIKE %(v2)s OR b.exam_count ILIKE %(v3)s)")
                        loc_params["v1"] = f"%Viva {num}%"
                        loc_params["v2"] = f"%Viva-{num}%"
                        loc_params["v3"] = f"%Viva{num}%"
                    else:
                        loc_where.append("(b.exam_count ILIKE %(e1)s OR b.exam_count ILIKE %(e2)s OR b.exam_count ILIKE %(e3)s OR b.exam_count ILIKE %(e4)s)")
                        loc_params["e1"] = f"%Eval {num}%"
                        loc_params["e2"] = f"%Evaluation {num}%"
                        loc_params["e3"] = f"%Evaluation-{num}%"
                        loc_params["e4"] = f"%Eval{num}%"
                else:
                    loc_where.append("b.exam_count ILIKE %(ec_pat)s")
                    loc_params["ec_pat"] = f"%{ec_clean}%"
            if tier and tier.lower() != "all":
                t = tier.lower()
                if "distinction" in t or "75" in t:
                    loc_where.append("(r.marks_scored / r.maximum_marks) >= 0.75")
                elif "first" in t or "60" in t:
                    loc_where.append("(r.marks_scored / r.maximum_marks) >= 0.60 AND (r.marks_scored / r.maximum_marks) < 0.75")
                elif "pass" in t or "40" in t:
                    loc_where.append("(r.marks_scored / r.maximum_marks) >= 0.40 AND (r.marks_scored / r.maximum_marks) < 0.60")
                elif "risk" in t or "fail" in t:
                    loc_where.append("(r.marks_scored / r.maximum_marks) < 0.40")
            if search and search.strip():
                loc_where.append("(r.student_name ILIKE %(search)s OR r.email ILIKE %(search)s OR b.subject_name ILIKE %(search)s OR b.batch ILIKE %(search)s)")
                loc_params["search"] = f"%{search.strip()}%"

            loc_sql = f"""
                SELECT 
                    r.id::text,
                    b.batch,
                    b.semester,
                    r.student_name,
                    r.email,
                    b.exam_date::text as exam_date,
                    b.exam_type,
                    b.exam_count,
                    r.attendance::text,
                    b.subject_name,
                    r.maximum_marks::text,
                    r.marks_scored::text,
                    ROUND((r.marks_scored::numeric / NULLIF(r.maximum_marks::numeric, 0)) * 100, 1) as score_pct,
                    CASE
                        WHEN (r.marks_scored::numeric / NULLIF(r.maximum_marks::numeric, 0)) >= 0.75 THEN 'Distinction'
                        WHEN (r.marks_scored::numeric / NULLIF(r.maximum_marks::numeric, 0)) >= 0.60 THEN 'First Class'
                        WHEN (r.marks_scored::numeric / NULLIF(r.maximum_marks::numeric, 0)) >= 0.40 THEN 'Pass'
                        ELSE 'At Risk'
                    END as tier,
                    r.feedback as feedback_summary,
                    r.viva_criteria->>'progress_tracking' as question_one_progress_tracking,
                    r.viva_criteria->>'technical_understanding' as question_two_technical_understanding,
                    r.viva_criteria->>'problem_solving' as question_three_problem_solving_data_structures,
                    r.viva_criteria->>'communication' as communication
                FROM mis.academic_records r
                JOIN mis.assessment_batches b ON b.id = r.batch_id
                WHERE {' AND '.join(loc_where)}
            """
            l_rows = local_conn.execute(loc_sql, loc_params).fetchall()
            for lr in l_rows:
                d = dict(lr)
                d["subject_name"] = clean_subject_title(d.get("subject_name", ""))
                raw_et = (d.get("exam_type") or "").strip()
                if raw_et in ("Evaluations", "Evaluation", "Internal Evaluation"):
                    d["exam_type"] = "Weekly Evaluation"
                local_records.append(d)
    except Exception:
        pass

    if local_records:
        if not records_rows:
            # Custom subject or only local records exist
            total_records = len(local_records)
            return local_records[offset : offset + limit], total_records
        else:
            # Merge local records and warehouse records
            total_records += len(local_records)
            combined_rows = local_records + records_rows
            return combined_rows[offset : offset + limit], total_records

    return records_rows, total_records


def fetch_local_analytics_rows(
    cohort: str | None = None,
    sem_filter: str | None = None,
    batch_filter: str | None = None,
    exam_type: str | None = None,
    exam_count: str | None = None,
    subject: str | None = None,
    tier: str | None = None,
    search: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    """Fetch filtered local mis.academic_records rows for seamless chart/KPI merging."""
    try:
        with connection() as local_conn:
            loc_where = ["r.deleted_at IS NULL", "b.deleted_at IS NULL", "r.maximum_marks > 0"]
            loc_params: dict[str, Any] = {}
            if subject and subject.lower() != "all":
                target_ckey = canonical_subject_key(subject)
                sub_rows = local_conn.execute(
                    "SELECT DISTINCT subject_name FROM mis.assessment_batches WHERE deleted_at IS NULL"
                ).fetchall()
                matching_subs = [
                    r["subject_name"]
                    for r in sub_rows
                    if canonical_subject_key(r["subject_name"]) == target_ckey
                    or r["subject_name"].lower() == subject.lower()
                    or subject.lower() in r["subject_name"].lower()
                ]
                if not matching_subs:
                    return []
                loc_where.append("b.subject_name = ANY(%(s_subs)s)")
                loc_params["s_subs"] = matching_subs
            if cohort and cohort.lower() != "all":
                coh_match = re.search(r"\d{4}", cohort)
                loc_where.append("b.cohort = %(coh)s")
                loc_params["coh"] = coh_match.group(0) if coh_match else cohort
            if sem_filter:
                loc_where.append("b.semester ILIKE %(sem_f)s")
                loc_params["sem_f"] = f"%{sem_filter}%"
            if batch_filter:
                loc_where.append("b.batch ILIKE %(bat_f)s")
                loc_params["bat_f"] = f"%{batch_filter}%"
            if exam_type and exam_type.lower() != "all":
                if exam_type.lower() in ("evaluations", "evaluation", "weekly evaluation", "internal evaluation"):
                    loc_where.append("b.exam_type IN ('Weekly Evaluation', 'Internal Evaluation', 'Evaluations', 'Evaluation')")
                elif "viva" in exam_type.lower():
                    loc_where.append("b.exam_type ILIKE '%%Viva%%'")
                elif "mid" in exam_type.lower():
                    loc_where.append("b.exam_type ILIKE '%%Mid%%'")
                elif "end" in exam_type.lower():
                    loc_where.append("b.exam_type ILIKE '%%End%%'")
                else:
                    loc_where.append("b.exam_type = %(et_f)s")
                    loc_params["et_f"] = exam_type
            if exam_count and exam_count.lower() != "all":
                m = re.search(r"\d+", exam_count)
                if m:
                    loc_where.append("b.exam_count ~ %(ec_pat)s")
                    loc_params["ec_pat"] = f"\\y{m.group(0)}\\y"
                else:
                    loc_where.append("b.exam_count = %(ec_f)s")
                    loc_params["ec_f"] = exam_count
            if tier and tier.lower() != "all":
                if "distinction" in tier.lower() or "75" in tier:
                    loc_where.append("(r.marks_scored / NULLIF(r.maximum_marks, 0)) >= 0.75")
                elif "first" in tier.lower() or "60" in tier:
                    loc_where.append("(r.marks_scored / NULLIF(r.maximum_marks, 0)) >= 0.60 AND (r.marks_scored / NULLIF(r.maximum_marks, 0)) < 0.75")
                elif "pass" in tier.lower() or "40" in tier:
                    loc_where.append("(r.marks_scored / NULLIF(r.maximum_marks, 0)) >= 0.40 AND (r.marks_scored / NULLIF(r.maximum_marks, 0)) < 0.60")
                elif "risk" in tier.lower():
                    loc_where.append("(r.marks_scored / NULLIF(r.maximum_marks, 0)) < 0.40")
            if search:
                loc_where.append("(r.student_name ILIKE %(sea_f)s OR r.email ILIKE %(sea_f)s OR b.subject_name ILIKE %(sea_f)s)")
                loc_params["sea_f"] = f"%{search}%"
            if from_date:
                loc_where.append("b.exam_date >= %(fd)s")
                loc_params["fd"] = from_date
            if to_date:
                loc_where.append("b.exam_date <= %(td)s")
                loc_params["td"] = to_date

            sql = f"""
                SELECT
                    b.subject_name,
                    b.batch,
                    b.exam_type,
                    b.exam_count,
                    r.email,
                    r.marks_scored::float AS marks_scored,
                    r.maximum_marks::float AS maximum_marks,
                    ((r.marks_scored / NULLIF(r.maximum_marks, 0)) * 100)::float AS pct,
                    r.attendance,
                    r.viva_criteria
                FROM mis.academic_records r
                JOIN mis.assessment_batches b ON b.id = r.batch_id
                WHERE {' AND '.join(loc_where)}
            """
            rows = local_conn.execute(sql, loc_params).fetchall()
            out = []
            for lr in rows:
                d = dict(lr)
                d["subject_name"] = clean_subject_title(d.get("subject_name") or "")
                raw_et = (d.get("exam_type") or "").strip()
                if raw_et in ("Evaluations", "Evaluation", "Internal Evaluation"):
                    d["exam_type"] = "Weekly Evaluation"
                out.append(d)
            return out
    except Exception:
        return []


@router.get("/performance")
def academic_performance(
    f: Filters = Depends(filters),
    cohort: str | None = Query(default=None),
    batch: str | None = Query(default=None),
    exam_type: str | None = Query(default=None),
    exam_count: str | None = Query(default=None),
    subject: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=5, le=100),
    sort_by: str = Query(default="date_desc", pattern="^(date_desc|date_asc|score_desc|score_asc|name_asc)$"),
    user=Depends(current_user),
):
    # Ensure parameter types when invoked directly in tests
    clean_cohort = cohort if isinstance(cohort, str) and cohort.lower() != "all" else None
    clean_batch = batch if isinstance(batch, str) and batch.lower() != "all" else None
    clean_exam_type = exam_type if isinstance(exam_type, str) else None
    clean_exam_count = exam_count if isinstance(exam_count, str) and exam_count.lower() != "all" else None
    clean_subject = subject if isinstance(subject, str) else None
    clean_tier = tier if isinstance(tier, str) else None
    clean_search = search if isinstance(search, str) else None
    clean_page = page if isinstance(page, int) else 1
    clean_page_size = page_size if isinstance(page_size, int) else 25
    clean_sort_by = sort_by if isinstance(sort_by, str) else "date_desc"

    with read_connection("internal_data.exams_latest") as conn:
        where_clause, params = build_exams_filter(
            conn,
            from_date=f.from_date,
            to_date=f.to_date,
            batch_id=f.batch_id,
            semester_id=f.semester_id,
            graduation_year_id=f.graduation_year_id,
            exam_type=clean_exam_type,
            subject=clean_subject,
            tier=clean_tier,
            search=clean_search,
            batch=clean_batch,
            cohort=clean_cohort,
        )

        # 1. KPIs
        kpi_row = conn.execute(
            f"""
            SELECT
                COUNT(*) as total_submissions,
                COUNT(DISTINCT email) as unique_students,
                COUNT(DISTINCT subject_name) as unique_subjects,
                ROUND(AVG((marks_scored::numeric / maximum_marks::numeric) * 100), 1) as avg_score_pct,
                ROUND(COUNT(CASE WHEN attendance = %(p1)s THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as attendance_rate,
                ROUND(COUNT(CASE WHEN (marks_scored::numeric / maximum_marks::numeric) >= 0.40 THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as pass_rate,
                ROUND(COUNT(CASE WHEN (marks_scored::numeric / maximum_marks::numeric) >= 0.75 THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as distinction_rate
            FROM internal_data.exams_latest
            WHERE {where_clause}
            """,
            params,
        ).fetchone()

        kpis = {k: serialize_val(v) for k, v in (dict(kpi_row) if kpi_row else {}).items()}
        if not kpis.get("total_submissions"):
            kpis = {
                "total_submissions": 0,
                "unique_students": 0,
                "unique_subjects": 0,
                "avg_score_pct": 0.0,
                "attendance_rate": 0.0,
                "pass_rate": 0.0,
                "distinction_rate": 0.0,
            }

        # 2. Grade distribution
        grade_params = dict(params)
        grade_params.update({
            "t1": "Distinction (>=75%)",
            "t2": "First Class (60-74%)",
            "t3": "Pass (40-59%)",
            "t4": "At Risk (<40%)",
        })
        grade_rows = conn.execute(
            f"""
            SELECT
                CASE
                    WHEN pct >= 75 THEN %(t1)s
                    WHEN pct >= 60 THEN %(t2)s
                    WHEN pct >= 40 THEN %(t3)s
                    ELSE %(t4)s
                END as name,
                COUNT(*) as count,
                ROUND(COUNT(*) * 100.0 / NULLIF(SUM(COUNT(*)) OVER (), 0), 1) as percentage
            FROM (
                SELECT (marks_scored::numeric / maximum_marks::numeric) * 100 as pct
                FROM internal_data.exams_latest
                WHERE {where_clause}
            ) s
            GROUP BY 1
            ORDER BY MIN(pct) DESC
            """,
            grade_params,
        ).fetchall()
        grade_distribution = [{k: serialize_val(v) for k, v in dict(r).items()} for r in grade_rows]

        # 3. Subject-wise performance
        subj_rows = conn.execute(
            f"""
            SELECT
                subject_name as name,
                COUNT(*) as count,
                COUNT(DISTINCT email) as students,
                ROUND(AVG((marks_scored::numeric / maximum_marks::numeric) * 100), 1) as avg_score,
                ROUND(COUNT(CASE WHEN attendance = %(p1)s THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as attendance_rate,
                ROUND(COUNT(CASE WHEN (marks_scored::numeric / maximum_marks::numeric) >= 0.40 THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as pass_rate
            FROM internal_data.exams_latest
            WHERE {where_clause}
            GROUP BY 1
            ORDER BY avg_score DESC
            """,
            params,
        ).fetchall()
        subject_performance = [{k: serialize_val(v) for k, v in dict(r).items()} for r in subj_rows]

        # 4. Assessment types breakdown
        type_rows = conn.execute(
            f"""
            SELECT
                exam_type as name,
                COUNT(*) as count,
                ROUND(AVG((marks_scored::numeric / maximum_marks::numeric) * 100), 1) as avg_score,
                ROUND(COUNT(CASE WHEN attendance = %(p1)s THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as attendance_rate
            FROM internal_data.exams_latest
            WHERE {where_clause}
            GROUP BY 1
            ORDER BY count DESC
            """,
            params,
        ).fetchall()
        assessment_types = [{k: serialize_val(v) for k, v in dict(r).items()} for r in type_rows]

        # 5. Batch comparison
        batch_rows = conn.execute(
            f"""
            SELECT
                batch as name,
                COUNT(*) as count,
                COUNT(DISTINCT email) as students,
                ROUND(AVG((marks_scored::numeric / maximum_marks::numeric) * 100), 1) as avg_score,
                ROUND(COUNT(CASE WHEN attendance = %(p1)s THEN 1 END) * 100.0 / NULLIF(COUNT(*), 0), 1) as attendance_rate
            FROM internal_data.exams_latest
            WHERE {where_clause}
            GROUP BY 1
            ORDER BY name ASC
            """,
            params,
        ).fetchall()
        batch_comparison = [{k: serialize_val(v) for k, v in dict(r).items()} for r in batch_rows]

        # 6. Viva skills (where exam_type = Viva)
        viva_params = dict(params)
        viva_params["viva_str"] = "%Viva%"
        viva_row = conn.execute(
            f"""
            SELECT
                ROUND(AVG(CASE WHEN question_one_progress_tracking ~ %(num_pat)s THEN question_one_progress_tracking::numeric END), 2) as progress_tracking,
                ROUND(AVG(CASE WHEN question_two_technical_understanding ~ %(num_pat)s THEN question_two_technical_understanding::numeric END), 2) as technical_understanding,
                ROUND(AVG(CASE WHEN question_three_problem_solving_data_structures ~ %(num_pat)s THEN question_three_problem_solving_data_structures::numeric END), 2) as problem_solving,
                ROUND(AVG(CASE WHEN communication ~ %(num_pat)s THEN communication::numeric END), 2) as communication,
                COUNT(*) as viva_count
            FROM internal_data.exams_latest
            WHERE {where_clause} AND exam_type ILIKE %(viva_str)s
            """,
            viva_params,
        ).fetchone()
        viva_skills = {k: serialize_val(v) for k, v in (dict(viva_row) if viva_row else {}).items()}

        # 7. Unified Subject Cards with Viva, Weekly Eval, Mid-Sem, End-Sem & Cohort grouping
        cohort_filter = clean_cohort
        if not cohort_filter and f.graduation_year_id:
            try:
                gy_row = conn.execute("SELECT start_year FROM graduation_years WHERE id = %(gyid)s", {"gyid": f.graduation_year_id}).fetchone()
                if gy_row and gy_row[0]:
                    cohort_filter = str(gy_row[0])
            except Exception:
                pass

        sem_filter = None
        if f.semester_id:
            try:
                sem_row = conn.execute("SELECT number FROM semesters WHERE id = %(sid)s", {"sid": f.semester_id}).fetchone()
                if sem_row and sem_row[0]:
                    sem_filter = f"SEM {sem_row[0]}"
            except Exception:
                pass

        global_batch_filter = None
        if f.batch_id:
            try:
                b_row = conn.execute("SELECT name FROM batches WHERE id = %(bid)s", {"bid": f.batch_id}).fetchone()
                if b_row and b_row[0]:
                    global_batch_filter = b_row[0]
            except Exception:
                pass
        batch_filter = clean_batch or global_batch_filter

        subject_cards = fetch_subject_cards(
            conn,
            where_clause,
            params,
            sem_filter=sem_filter,
            cohort_filter=cohort_filter,
            batch_filter=global_batch_filter,
            clean_subject=None,
            clean_search=None,
        )

        # 8. Unified Student Records Paginated Table (from exams_latest + cwa)
        records, total_records = fetch_student_records(
            conn,
            subject=clean_subject,
            cohort=cohort_filter,
            sem_filter=sem_filter,
            batch_filter=batch_filter,
            exam_type=clean_exam_type,
            exam_count=clean_exam_count,
            tier=clean_tier,
            search=clean_search,
            from_date=f.from_date,
            to_date=f.to_date,
            page=clean_page,
            page_size=clean_page_size,
            sort_by=clean_sort_by,
        )

        avail_types = [
            "Weekly Evaluation",
            "Mid-Sem",
            "Viva",
            "End-Sem",
        ]

        # Merge local mis.academic_records into KPIs and charts for full parity
        local_analytics = fetch_local_analytics_rows(
            cohort=cohort_filter,
            sem_filter=sem_filter,
            batch_filter=batch_filter,
            exam_type=clean_exam_type,
            exam_count=clean_exam_count,
            subject=clean_subject,
            tier=clean_tier,
            search=clean_search,
            from_date=f.from_date,
            to_date=f.to_date,
        )
        if local_analytics:
            wh_total = int(kpis.get("total_submissions") or 0)
            loc_total = len(local_analytics)
            new_total = wh_total + loc_total
            loc_pcts = [float(r["pct"]) for r in local_analytics if r.get("pct") is not None]
            loc_att = sum(1 for r in local_analytics if str(r.get("attendance") or "1") == "1")
            loc_pass = sum(1 for p in loc_pcts if p >= 40.0)
            loc_dist = sum(1 for p in loc_pcts if p >= 75.0)
            loc_students = len({(r.get("email") or "").lower() for r in local_analytics if r.get("email")})
            loc_subjects = {r["subject_name"] for r in local_analytics if r.get("subject_name")}

            kpis["total_submissions"] = new_total
            kpis["unique_students"] = int(kpis.get("unique_students") or 0) + loc_students
            kpis["unique_subjects"] = int(kpis.get("unique_subjects") or 0) + len(loc_subjects)
            if new_total > 0:
                wh_avg = float(kpis.get("avg_score_pct") or 0.0)
                wh_att = float(kpis.get("attendance_rate") or 0.0)
                wh_pass = float(kpis.get("pass_rate") or 0.0)
                wh_dist = float(kpis.get("distinction_rate") or 0.0)
                kpis["avg_score_pct"] = round((wh_avg * wh_total + sum(loc_pcts)) / new_total, 1)
                kpis["attendance_rate"] = round((wh_att * wh_total + loc_att * 100.0) / new_total, 1)
                kpis["pass_rate"] = round((wh_pass * wh_total + loc_pass * 100.0) / new_total, 1)
                kpis["distinction_rate"] = round((wh_dist * wh_total + loc_dist * 100.0) / new_total, 1)

            # Merge grade_distribution
            tier_names = [
                "Distinction (>=75%)",
                "First Class (60-74%)",
                "Pass (40-59%)",
                "At Risk (<40%)",
            ]
            tier_counts = {g["name"]: int(g["count"]) for g in grade_distribution}
            for p in loc_pcts:
                tname = tier_names[0] if p >= 75 else tier_names[1] if p >= 60 else tier_names[2] if p >= 40 else tier_names[3]
                tier_counts[tname] = tier_counts.get(tname, 0) + 1
            total_g = sum(tier_counts.values())
            grade_distribution = [
                {"name": tn, "count": tier_counts[tn], "percentage": round(tier_counts[tn] * 100.0 / total_g, 1) if total_g else 0.0}
                for tn in tier_names if tier_counts.get(tn, 0) > 0
            ]

            # Merge subject_performance
            sp_map: dict[str, dict[str, Any]] = {
                s["name"]: {
                    "name": s["name"],
                    "count": int(s["count"]),
                    "students": int(s["students"]),
                    "score_sum": float(s["avg_score"] or 0.0) * int(s["count"]),
                    "att_sum": float(s["attendance_rate"] or 0.0) * int(s["count"]) / 100.0,
                    "pass_sum": float(s["pass_rate"] or 0.0) * int(s["count"]) / 100.0,
                }
                for s in subject_performance
            }
            for r in local_analytics:
                sn = r["subject_name"]
                pct = float(r["pct"] or 0.0)
                att = 1.0 if str(r.get("attendance") or "1") == "1" else 0.0
                pas = 1.0 if pct >= 40.0 else 0.0
                if sn not in sp_map:
                    sp_map[sn] = {"name": sn, "count": 0, "students": 0, "score_sum": 0.0, "att_sum": 0.0, "pass_sum": 0.0, "_emails": set()}
                sp_map[sn]["count"] += 1
                sp_map[sn]["score_sum"] += pct
                sp_map[sn]["att_sum"] += att
                sp_map[sn]["pass_sum"] += pas
                if r.get("email"):
                    sp_map[sn].setdefault("_emails", set()).add(r["email"].lower())
            subject_performance = []
            for v in sp_map.values():
                c = v["count"]
                extra_st = len(v.get("_emails", set()))
                subject_performance.append({
                    "name": v["name"],
                    "count": c,
                    "students": max(v["students"], extra_st) if v["students"] == 0 else v["students"] + extra_st,
                    "avg_score": round(v["score_sum"] / c, 1) if c else 0.0,
                    "attendance_rate": round(v["att_sum"] * 100.0 / c, 1) if c else 0.0,
                    "pass_rate": round(v["pass_sum"] * 100.0 / c, 1) if c else 0.0,
                })
            subject_performance.sort(key=lambda x: x["avg_score"], reverse=True)

            # Merge assessment_types
            at_map: dict[str, dict[str, Any]] = {
                a["name"]: {
                    "name": a["name"],
                    "count": int(a["count"]),
                    "score_sum": float(a["avg_score"] or 0.0) * int(a["count"]),
                    "att_sum": float(a["attendance_rate"] or 0.0) * int(a["count"]) / 100.0,
                }
                for a in assessment_types
            }
            for r in local_analytics:
                et = r["exam_type"]
                pct = float(r["pct"] or 0.0)
                att = 1.0 if str(r.get("attendance") or "1") == "1" else 0.0
                if et not in at_map:
                    at_map[et] = {"name": et, "count": 0, "score_sum": 0.0, "att_sum": 0.0}
                at_map[et]["count"] += 1
                at_map[et]["score_sum"] += pct
                at_map[et]["att_sum"] += att
            assessment_types = [
                {
                    "name": v["name"],
                    "count": v["count"],
                    "avg_score": round(v["score_sum"] / v["count"], 1) if v["count"] else 0.0,
                    "attendance_rate": round(v["att_sum"] * 100.0 / v["count"], 1) if v["count"] else 0.0,
                }
                for v in at_map.values()
            ]
            assessment_types.sort(key=lambda x: x["count"], reverse=True)

            # Merge batch_comparison
            bc_map: dict[str, dict[str, Any]] = {
                b["name"]: {
                    "name": b["name"],
                    "count": int(b["count"]),
                    "students": int(b["students"]),
                    "score_sum": float(b["avg_score"] or 0.0) * int(b["count"]),
                    "att_sum": float(b["attendance_rate"] or 0.0) * int(b["count"]) / 100.0,
                }
                for b in batch_comparison
            }
            for r in local_analytics:
                bn = r["batch"]
                pct = float(r["pct"] or 0.0)
                att = 1.0 if str(r.get("attendance") or "1") == "1" else 0.0
                if bn not in bc_map:
                    bc_map[bn] = {"name": bn, "count": 0, "students": 0, "score_sum": 0.0, "att_sum": 0.0, "_emails": set()}
                bc_map[bn]["count"] += 1
                bc_map[bn]["score_sum"] += pct
                bc_map[bn]["att_sum"] += att
                if r.get("email"):
                    bc_map[bn].setdefault("_emails", set()).add(r["email"].lower())
            batch_comparison = [
                {
                    "name": v["name"],
                    "count": v["count"],
                    "students": v["students"] + len(v.get("_emails", set())),
                    "avg_score": round(v["score_sum"] / v["count"], 1) if v["count"] else 0.0,
                    "attendance_rate": round(v["att_sum"] * 100.0 / v["count"], 1) if v["count"] else 0.0,
                }
                for v in bc_map.values()
            ]
            batch_comparison.sort(key=lambda x: x["name"])

            # Merge viva_skills
            loc_vivas = [r for r in local_analytics if "viva" in (r.get("exam_type") or "").lower() and isinstance(r.get("viva_criteria"), dict)]
            if loc_vivas:
                wh_vc = int(viva_skills.get("viva_count") or 0)
                new_vc = wh_vc + len(loc_vivas)
                for field in ("progress_tracking", "technical_understanding", "problem_solving", "communication"):
                    vals = [float(r["viva_criteria"][field]) for r in loc_vivas if r["viva_criteria"].get(field) is not None]
                    if vals:
                        wh_val = float(viva_skills.get(field) or 0.0)
                        viva_skills[field] = round((wh_val * wh_vc + sum(vals)) / (wh_vc + len(vals)), 2)
                viva_skills["viva_count"] = new_vc

        catalog_subjs = []
        try:
            with connection() as local_conn:
                cat_rows = local_conn.execute("SELECT DISTINCT subject_name FROM mis.subject_catalog").fetchall()
                catalog_subjs = [clean_subject_title(r["subject_name"]) for r in cat_rows if r.get("subject_name")]
        except Exception:
            pass

        avail_subjs = sorted(list(set([c["subject_name"] for c in subject_cards] + catalog_subjs)))
        avail_cohorts = sorted(list(set(c["cohort"] for c in subject_cards if c.get("cohort") and c["cohort"] != "General")))

        # Compute dynamically available iterations for evals and vivas
        avail_eval_counts = []
        avail_viva_counts = []
        try:
            where_iter = ["length(trim(exam_count)) > 0"]
            params_iter: dict[str, Any] = {}
            wh_has_subject = True
            if clean_subject:
                target_ckey = canonical_subject_key(clean_subject)
                raw_rows = conn.execute("SELECT DISTINCT subject_name FROM internal_data.exams_latest WHERE length(trim(subject_name)) > 2").fetchall()
                matching_subjs = [r["subject_name"] for r in raw_rows if canonical_subject_key(r["subject_name"]) == target_ckey or r["subject_name"].lower() == clean_subject.lower() or clean_subject.lower() in r["subject_name"].lower()]
                if matching_subjs:
                    where_iter.append("subject_name = ANY(%(s_list)s)")
                    params_iter["s_list"] = matching_subjs
                else:
                    wh_has_subject = False
            if cohort_filter:
                coh_match = re.search(r'\d{4}', cohort_filter)
                if coh_match:
                    where_iter.append("batch LIKE %(c_pat)s")
                    params_iter["c_pat"] = f"{coh_match.group(0)}%"

            eval_nums = []
            viva_nums = []
            if wh_has_subject:
                iter_sql = f"SELECT DISTINCT exam_type, exam_count FROM internal_data.exams_latest WHERE {' AND '.join(where_iter)}"
                iter_rows = conn.execute(iter_sql, params_iter).fetchall()
                eval_nums = [int(re.search(r'\d+', r['exam_count']).group(0)) for r in iter_rows if r['exam_type'] in ('Evaluations', 'Evaluation') and re.search(r'\d+', r['exam_count'])]
                viva_nums = [int(re.search(r'\d+', r['exam_count']).group(0)) for r in iter_rows if 'viva' in r['exam_type'].lower() and re.search(r'\d+', r['exam_count'])]

            # Also check local assessment_batches (filtered by subject & cohort if set)
            try:
                with connection() as local_conn:
                    loc_iter_where = ["deleted_at IS NULL"]
                    loc_iter_params: dict[str, Any] = {}
                    if cohort_filter:
                        loc_iter_where.append("cohort = %(coh)s")
                        loc_iter_params["coh"] = cohort_filter
                    loc_rows = local_conn.execute(
                        f"SELECT DISTINCT subject_name, exam_type, exam_count FROM mis.assessment_batches WHERE {' AND '.join(loc_iter_where)}",
                        loc_iter_params,
                    ).fetchall()
                    for lr in loc_rows:
                        if clean_subject:
                            t_ckey = canonical_subject_key(clean_subject)
                            l_sub = lr.get("subject_name") or ""
                            if canonical_subject_key(l_sub) != t_ckey and clean_subject.lower() not in l_sub.lower():
                                continue
                        ec = lr.get("exam_count") or ""
                        et = lr.get("exam_type") or ""
                        m = re.search(r'\d+', ec)
                        if m:
                            val = int(m.group(0))
                            if "viva" in et.lower() or "viva" in ec.lower():
                                viva_nums.append(val)
                            else:
                                eval_nums.append(val)
            except Exception:
                pass

            eval_nums = sorted(list(set(eval_nums)))
            viva_nums = sorted(list(set(viva_nums)))

            avail_eval_counts = [f"Eval {n}" for n in eval_nums] if eval_nums else ["Eval 1", "Eval 2", "Eval 3", "Eval 4", "Eval 5", "Eval 6"]
            avail_viva_counts = [f"Viva {n}" for n in viva_nums] if viva_nums else ["Viva 1", "Viva 2", "Viva 3"]
        except Exception:
            avail_eval_counts = ["Eval 1", "Eval 2", "Eval 3", "Eval 4", "Eval 5", "Eval 6"]
            avail_viva_counts = ["Viva 1", "Viva 2", "Viva 3"]

        avail_batches_set: set[str] = set()
        for c in subject_cards:
            if cohort_filter and c.get("cohort") and c["cohort"] != cohort_filter:
                continue
            if clean_subject:
                if canonical_subject_key(c["subject_name"]) != canonical_subject_key(clean_subject) and clean_subject.lower() not in c["subject_name"].lower():
                    continue
            for b_item in (c.get("batches") or "").split(","):
                b_clean = b_item.strip()
                if not b_clean:
                    continue
                if cohort_filter and not b_clean.startswith(cohort_filter):
                    continue
                avail_batches_set.add(b_clean)
        avail_batches = sorted(avail_batches_set)

        return {
            "kpis": kpis,
            "subject_cards": subject_cards,
            "charts": {
                "grade_distribution": grade_distribution,
                "subject_performance": subject_performance,
                "assessment_types": assessment_types,
                "batch_comparison": batch_comparison,
                "viva_skills": viva_skills,
            },
            "records": records,
            "pagination": {
                "total": total_records,
                "page": clean_page,
                "page_size": clean_page_size,
                "total_pages": max(1, (total_records + clean_page_size - 1) // clean_page_size),
            },
            "filter_options": {
                "exam_types": avail_types,
                "subjects": avail_subjs,
                "cohorts": avail_cohorts,
                "batches": avail_batches,
                "eval_counts": avail_eval_counts,
                "viva_counts": avail_viva_counts,
            },
        }


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else text


@router.get("/export")
def export_academic_csv(
    f: Filters = Depends(filters),
    cohort: str | None = Query(default=None),
    batch: str | None = Query(default=None),
    exam_type: str | None = Query(default=None),
    exam_count: str | None = Query(default=None),
    subject: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: str = Query(default="date_desc", pattern="^(date_desc|date_asc|score_desc|score_asc|name_asc)$"),
    user=Depends(current_user),
):
    """Export all academic performance records matching the active global and local filters."""
    clean_cohort = cohort if isinstance(cohort, str) and cohort.lower() != "all" else None
    clean_batch = batch if isinstance(batch, str) and batch.lower() != "all" else None
    clean_exam_type = exam_type if isinstance(exam_type, str) else None
    clean_exam_count = exam_count if isinstance(exam_count, str) and exam_count.lower() != "all" else None
    clean_subject = subject if isinstance(subject, str) else None
    clean_tier = tier if isinstance(tier, str) else None
    clean_search = search if isinstance(search, str) else None
    clean_sort_by = sort_by if isinstance(sort_by, str) else "date_desc"

    with read_connection("internal_data.exams_latest") as conn:
        cohort_filter = clean_cohort
        if not cohort_filter and f.graduation_year_id:
            try:
                gy_row = conn.execute("SELECT start_year FROM graduation_years WHERE id = %(gyid)s", {"gyid": f.graduation_year_id}).fetchone()
                if gy_row and gy_row[0]:
                    cohort_filter = str(gy_row[0])
            except Exception:
                pass

        sem_filter = None
        if f.semester_id:
            try:
                sem_row = conn.execute("SELECT number FROM semesters WHERE id = %(sid)s", {"sid": f.semester_id}).fetchone()
                if sem_row and sem_row[0]:
                    sem_filter = f"SEM {sem_row[0]}"
            except Exception:
                pass

        batch_filter = clean_batch
        if not batch_filter and f.batch_id:
            try:
                b_row = conn.execute("SELECT name FROM batches WHERE id = %(bid)s", {"bid": f.batch_id}).fetchone()
                if b_row and b_row[0]:
                    batch_filter = b_row[0]
            except Exception:
                pass

        rows, _ = fetch_student_records(
            conn,
            subject=clean_subject,
            cohort=cohort_filter,
            sem_filter=sem_filter,
            batch_filter=batch_filter,
            exam_type=clean_exam_type,
            exam_count=clean_exam_count,
            tier=clean_tier,
            search=clean_search,
            from_date=f.from_date,
            to_date=f.to_date,
            page=1,
            page_size=100000,
            sort_by=clean_sort_by,
        )

    def generate_csv():
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow([
            "Student Name",
            "Email",
            "Batch",
            "Semester",
            "Subject",
            "Assessment Type",
            "Assessment Count",
            "Exam Date",
            "Attendance",
            "Marks Scored",
            "Max Marks",
            "Score %",
            "Performance Tier",
            "Feedback Summary",
        ])
        yield stream.getvalue()
        stream.seek(0)
        stream.truncate(0)
        for idx, r in enumerate(rows):
            att_val = str(r.get("attendance") or "")
            att_label = "Present" if att_val == "1" else "Absent" if att_val == "0" else "Excused"
            feedback = str(r.get("feedback_summary") or "").replace("\n", " ").replace("\r", " ")
            writer.writerow([
                _csv_cell(r.get("student_name") or ""),
                _csv_cell(r.get("email") or ""),
                _csv_cell(r.get("batch") or ""),
                _csv_cell(r.get("semester") or ""),
                _csv_cell(r.get("subject_name") or ""),
                _csv_cell(r.get("exam_type") or ""),
                _csv_cell(r.get("exam_count") or ""),
                _csv_cell(r.get("exam_date") or ""),
                _csv_cell(att_label),
                _csv_cell(r.get("marks_scored") if r.get("marks_scored") is not None else ""),
                _csv_cell(r.get("maximum_marks") if r.get("maximum_marks") is not None else ""),
                _csv_cell(f"{r.get('score_pct') or 0}%"),
                _csv_cell(r.get("tier") or ""),
                _csv_cell(feedback),
            ])
            if (idx + 1) % 500 == 0:
                yield stream.getvalue()
                stream.seek(0)
                stream.truncate(0)
        if stream.tell() > 0:
            yield stream.getvalue()

    filename = f"academic_performance_{date.today().isoformat()}.csv"
    return StreamingResponse(
        generate_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
