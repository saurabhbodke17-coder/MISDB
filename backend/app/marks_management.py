import csv
import io
import json
import os
import re
import tempfile
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import numbers_parser
import openpyxl
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from .auth import current_user, superadmin
from .db import connection, read_connection
from .exams import canonical_subject_key, clean_subject_title

router = APIRouter(prefix="/academic", tags=["Academic Marks Management"])


def parse_spreadsheet_content(
    filename: str,
    content: bytes,
    default_max: float = 100.0,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """
    Parses spreadsheet content from Apple Numbers (.numbers), Microsoft Excel (.xlsx, .xls),
    or Comma-Separated Values (.csv), returning normalized student records and error messages.
    """
    ext = os.path.splitext(filename)[1].lower()
    raw_rows: list[list[Any]] = []
    detected_format = "csv"

    if ext == ".numbers":
        detected_format = "numbers"
        with tempfile.NamedTemporaryFile(suffix=".numbers", delete=False) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        try:
            doc = numbers_parser.Document(tmp_path)
            for sheet in doc.sheets:
                if sheet.tables:
                    t = sheet.tables[0]
                    raw_rows = [list(r) for r in t.rows(values_only=True)]
                    break
        except Exception as e:
            return [], [f"Failed to parse Apple Numbers file: {e}"], "numbers"
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
    elif ext in (".xlsx", ".xlsm", ".xltx", ".xls"):
        detected_format = "xlsx"
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
            ws = wb.active
            raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
        except Exception as e:
            return [], [f"Failed to read Excel workbook: {e}"], "xlsx"
    else:
        detected_format = "csv"
        text = ""
        for encoding in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            return [], ["Unable to decode CSV file with supported text encodings."], "csv"

        reader = csv.reader(io.StringIO(text))
        raw_rows = [row for row in reader if any(str(cell or "").strip() for cell in row)]

    if not raw_rows:
        return [], ["Spreadsheet file contains no readable data or tables."], detected_format

    # Find header row
    header_idx = -1
    for i, r in enumerate(raw_rows[:20]):
        row_str = " ".join(str(cell or "").lower() for cell in r)
        if ("name" in row_str or "student" in row_str) and ("email" in row_str or "mail" in row_str):
            header_idx = i
            break

    if header_idx == -1:
        return [], [
            "Could not identify header row. Please ensure columns include 'student_name', 'email', and 'marks_scored'."
        ], detected_format

    headers = [str(c or "").strip().lower().replace(" ", "_") for c in raw_rows[header_idx]]

    name_idx = next((i for i, h in enumerate(headers) if "name" in h or "student" in h), -1)
    email_idx = next((i for i, h in enumerate(headers) if "email" in h or "mail" in h), -1)
    marks_idx = next((i for i, h in enumerate(headers) if "mark" in h or "score" in h or "obtained" in h), -1)
    roll_idx = next((i for i, h in enumerate(headers) if "roll" in h or "reg" in h or h == "id"), -1)
    max_idx = next((i for i, h in enumerate(headers) if "max" in h or "total" in h), -1)
    att_idx = next((i for i, h in enumerate(headers) if "att" in h or "present" in h or "status" in h), -1)
    rem_idx = next((i for i, h in enumerate(headers) if "remark" in h or "feedback" in h or "comment" in h), -1)

    tech_idx = next((i for i, h in enumerate(headers) if "tech" in h), -1)
    ps_idx = next((i for i, h in enumerate(headers) if "prob" in h or "dsa" in h), -1)
    comm_idx = next((i for i, h in enumerate(headers) if "comm" in h), -1)
    prog_idx = next((i for i, h in enumerate(headers) if "prog" in h or "track" in h), -1)

    if name_idx == -1 or email_idx == -1 or marks_idx == -1:
        return [], [
            f"Required columns missing. Needed: student_name, email, marks_scored. Found: {', '.join(h for h in headers if h)}"
        ], detected_format

    records = []
    errors = []

    for row_num, row in enumerate(raw_rows[header_idx + 1:], start=header_idx + 2):
        if not any(row):
            continue

        name_val = str(row[name_idx] or "").strip() if name_idx < len(row) else ""
        email_val = str(row[email_idx] or "").strip() if email_idx < len(row) else ""

        if not name_val and not email_val:
            continue

        if not name_val:
            errors.append(f"Row {row_num}: Student name is missing.")
            continue
        if not email_val or "@" not in email_val:
            errors.append(f"Row {row_num} ({name_val}): Valid institutional email is required.")
            continue

        raw_marks = row[marks_idx] if marks_idx < len(row) else None
        if raw_marks is None or str(raw_marks).strip() == "":
            errors.append(f"Row {row_num} ({name_val}): Marks value is missing or empty.")
            continue

        try:
            marks_val = float(str(raw_marks).strip().replace("%", ""))
        except (ValueError, TypeError):
            errors.append(f"Row {row_num} ({name_val}): Marks '{raw_marks}' must be a valid number.")
            continue

        row_max = default_max
        if max_idx != -1 and max_idx < len(row) and row[max_idx] is not None:
            try:
                parsed_max = float(str(row[max_idx]).strip())
                if parsed_max > 0:
                    row_max = parsed_max
            except (ValueError, TypeError):
                pass

        if marks_val < 0 or marks_val > row_max:
            errors.append(
                f"Row {row_num} ({name_val}): Marks ({marks_val:g}) cannot exceed maximum marks ({row_max:g}) or be negative."
            )
            continue

        roll_val = str(row[roll_idx]).strip() if roll_idx != -1 and roll_idx < len(row) and row[roll_idx] is not None else None
        rem_val = str(row[rem_idx]).strip() if rem_idx != -1 and rem_idx < len(row) and row[rem_idx] is not None else None

        att_raw = str(row[att_idx] or "").strip().lower() if att_idx != -1 and att_idx < len(row) and row[att_idx] is not None else "1"
        att_val = "1" if att_raw in ("1", "1.0", "true", "present", "p", "yes", "y") else "0"

        rec: dict[str, Any] = {
            "student_name": name_val,
            "email": email_val.lower(),
            "roll_number": roll_val,
            "marks_scored": marks_val,
            "maximum_marks": row_max,
            "attendance": att_val,
            "remarks": rem_val,
        }

        if any(idx != -1 for idx in (tech_idx, ps_idx, comm_idx, prog_idx)):
            viva: dict[str, Any] = {}
            if tech_idx != -1 and tech_idx < len(row) and row[tech_idx] is not None:
                try: viva["technical_understanding"] = float(row[tech_idx])
                except: pass
            if ps_idx != -1 and ps_idx < len(row) and row[ps_idx] is not None:
                try: viva["problem_solving"] = float(row[ps_idx])
                except: pass
            if comm_idx != -1 and comm_idx < len(row) and row[comm_idx] is not None:
                try: viva["communication"] = float(row[comm_idx])
                except: pass
            if prog_idx != -1 and prog_idx < len(row) and row[prog_idx] is not None:
                try: viva["progress_tracking"] = float(row[prog_idx])
                except: pass
            if viva:
                rec["viva_criteria"] = viva

        records.append(rec)

    return records, errors, detected_format


class RecordItem(BaseModel):
    student_name: str = Field(min_length=1)
    email: str = Field(min_length=3)
    roll_number: str | None = None
    marks_scored: float = Field(ge=0)
    maximum_marks: float | None = None
    attendance: str | None = "1"
    remarks: str | None = None
    viva_criteria: dict[str, Any] | None = None


class MarksUploadPayload(BaseModel):
    subject_name: str = Field(min_length=2)
    cohort: str = Field(min_length=4)
    semester: str = Field(min_length=3)
    batch: str = Field(min_length=2)
    exam_type: str = Field(min_length=3)
    exam_count: str = Field(min_length=1)
    maximum_marks: float = Field(gt=0, default=100.0)
    exam_date: date = Field(default_factory=date.today)
    file_name: str | None = None
    overwrite: bool = False
    records: list[RecordItem] = Field(min_length=1)


@router.get("/catalog-subjects")
def get_catalog_subjects(user=Depends(current_user)):
    """
    Returns deduplicated list of all academic subjects across LMS warehouse
    and local custom catalog, canonicalized and tagged by source.
    """
    subjects_map: dict[str, dict[str, Any]] = {}

    # 1. Warehouse subjects
    try:
        with read_connection("internal_data.exams_latest") as conn:
            raw_res = conn.execute(
                "SELECT public.run_readonly_query(%s)",
                (
                    """
                    SELECT DISTINCT subject_name, semester, substring(batch from '^[0-9]{4}') as cohort
                    FROM internal_data.exams_latest
                    WHERE length(trim(subject_name)) > 2
                    UNION
                    SELECT DISTINCT subject_name, semester, substring(batch from '^[0-9]{4}') as cohort
                    FROM internal_data.cwa
                    WHERE length(trim(subject_name)) > 2
                    """,
                ),
            ).fetchall()
            warehouse_rows = raw_res[0]["run_readonly_query"] if raw_res and raw_res[0].get("run_readonly_query") else []
            for r in warehouse_rows:
                sn = clean_subject_title(r.get("subject_name") or "")
                ckey = canonical_subject_key(sn)
                if not ckey:
                    continue
                if ckey not in subjects_map or len(sn) > len(subjects_map[ckey]["subject_name"]):
                    subjects_map[ckey] = {
                        "subject_name": sn,
                        "canonical_key": ckey,
                        "source": "warehouse",
                        "cohort": r.get("cohort") or "General",
                        "semester": r.get("semester") or "",
                    }
    except Exception:
        pass

    # 2. Local custom subjects from mis.subject_catalog
    try:
        with connection() as conn:
            custom_rows = conn.execute(
                """
                SELECT subject_name, canonical_key, cohort, semester, source
                FROM mis.subject_catalog
                ORDER BY created_at DESC
                """
            ).fetchall()
            for cr in custom_rows:
                sn = clean_subject_title(cr["subject_name"])
                ckey = cr["canonical_key"] or canonical_subject_key(sn)
                if ckey not in subjects_map:
                    subjects_map[ckey] = {
                        "subject_name": sn,
                        "canonical_key": ckey,
                        "source": cr["source"] or "custom",
                        "cohort": cr["cohort"] or "General",
                        "semester": cr["semester"] or "",
                    }
    except Exception:
        pass

    result = sorted(subjects_map.values(), key=lambda x: (x["semester"], x["cohort"], x["subject_name"]))
    return {"subjects": result}


class CreateSubjectPayload(BaseModel):
    subject_name: str = Field(..., min_length=2, max_length=255)
    cohort: str = Field(default="2024", max_length=50)
    semester: str = Field(default="SEM 2", max_length=50)


@router.post("/subjects")
def create_subject(payload: CreateSubjectPayload, user=Depends(superadmin)):
    """
    Explicitly creates a new subject in mis.subject_catalog so it appears
    in the subject catalog and behaves identically to warehouse subjects.
    """
    clean_subj = clean_subject_title(payload.subject_name)
    if not clean_subj or len(clean_subj) < 2:
        raise HTTPException(400, "Subject name must be at least 2 characters.")
    ckey = canonical_subject_key(clean_subj)
    clean_cohort = (payload.cohort or "General").strip()
    clean_sem = (payload.semester or "").strip()
    now = datetime.now(UTC)

    with connection() as conn:
        existing = conn.execute(
            """
            SELECT id, subject_name, canonical_key, cohort, semester, source
            FROM mis.subject_catalog
            WHERE canonical_key = %s AND coalesce(cohort, '') = %s AND coalesce(semester, '') = %s
            """,
            (ckey, clean_cohort, clean_sem),
        ).fetchone()
        if existing:
            return {"status": "exists", "subject": dict(existing)}

        sid = uuid4()
        conn.execute(
            """
            INSERT INTO mis.subject_catalog (id, subject_name, canonical_key, cohort, semester, source, created_by, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (sid, clean_subj, ckey, clean_cohort, clean_sem, "custom", user["id"], now),
        )
        conn.execute(
            """
            INSERT INTO mis.audit_events (
                actor_id, entity_type, entity_id, event, after_data, note, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user["id"],
                "subject_catalog",
                sid,
                "create_subject",
                json.dumps({"subject_name": clean_subj, "cohort": clean_cohort, "semester": clean_sem}),
                f"Superadmin created custom subject {clean_subj} ({clean_cohort} {clean_sem})",
                now,
            ),
        )
        conn.commit()

    return {
        "status": "created",
        "subject": {
            "id": str(sid),
            "subject_name": clean_subj,
            "canonical_key": ckey,
            "cohort": clean_cohort,
            "semester": clean_sem,
            "source": "custom",
        },
    }


@router.get("/cohort-batches")
def get_cohort_batches(user=Depends(current_user)):
    """
    Returns available cohorts, semesters, and batch names mapped by cohort.
    """
    cohorts_set = set()
    semesters_set = set(["SEM 1", "SEM 2", "SEM 3", "SEM 4", "SEM 5", "SEM 6", "SEM 7", "SEM 8"])
    batches_by_cohort: dict[str, set[str]] = {}

    try:
        with read_connection("internal_data.exams_latest") as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT batch, semester
                FROM internal_data.exams_latest
                WHERE batch IS NOT NULL AND length(trim(batch)) > 0
                """
            ).fetchall()
            for r in rows:
                b = (r["batch"] or "").strip()
                sem = (r["semester"] or "").strip()
                if sem:
                    semesters_set.add(sem.upper())
                m = re.match(r"^(\d{4})", b)
                if m:
                    coh = m.group(1)
                    cohorts_set.add(coh)
                    batches_by_cohort.setdefault(coh, set()).add(b)
                elif b:
                    cohorts_set.add("General")
                    batches_by_cohort.setdefault("General", set()).add(b)
    except Exception:
        pass

    # Include local custom batches
    try:
        with connection() as conn:
            custom_batches = conn.execute(
                """
                SELECT DISTINCT batch, cohort, semester
                FROM mis.assessment_batches
                WHERE deleted_at IS NULL
                """
            ).fetchall()
            for cb in custom_batches:
                b = (cb["batch"] or "").strip()
                coh = (cb["cohort"] or "").strip()
                sem = (cb["semester"] or "").strip()
                if sem:
                    semesters_set.add(sem.upper())
                if coh:
                    cohorts_set.add(coh)
                    batches_by_cohort.setdefault(coh, set()).add(b)
    except Exception:
        pass

    cohorts_list = sorted(list(cohorts_set))
    if not cohorts_list:
        cohorts_list = ["2024", "2025", "2026"]
    
    formatted_batches = {k: sorted(list(v)) for k, v in batches_by_cohort.items()}

    return {
        "cohorts": cohorts_list,
        "semesters": sorted(list(semesters_set)),
        "batches_by_cohort": formatted_batches,
    }


@router.get("/iteration-options")
def get_iteration_options(
    subject_name: str = Query(...),
    cohort: str | None = Query(default=None),
    batch: str | None = Query(default=None),
    exam_type: str = Query(default="Weekly Evaluation"),
    user=Depends(current_user),
):
    """
    Computes existing iterations and automatically suggests the next iteration
    for the selected subject, batch, and exam type.
    """
    existing_iterations = set()
    et_clean = exam_type.strip().lower()

    # 1. Check LMS warehouse
    try:
        with read_connection("internal_data.exams_latest") as conn:
            target_ckey = canonical_subject_key(subject_name)
            where = ["length(trim(exam_count)) > 0"]
            params: dict[str, Any] = {}

            raw_rows = conn.execute("SELECT DISTINCT subject_name FROM internal_data.exams_latest WHERE length(trim(subject_name)) > 2").fetchall()
            matching_subjs = [r["subject_name"] for r in raw_rows if canonical_subject_key(r["subject_name"]) == target_ckey or r["subject_name"].lower() == subject_name.lower()]
            if matching_subjs:
                where.append("subject_name = ANY(%(s_list)s)")
                params["s_list"] = matching_subjs
            else:
                where.append("subject_name ILIKE %(s_name)s")
                params["s_name"] = f"%{subject_name}%"

            if batch:
                where.append("batch ILIKE %(batch)s")
                params["batch"] = f"%{batch}%"
            elif cohort:
                coh_m = re.search(r'\d{4}', cohort)
                if coh_m:
                    where.append("batch LIKE %(coh_pat)s")
                    params["coh_pat"] = f"{coh_m.group(0)}%"

            if any(k in et_clean for k in ["internal", "eval", "weekly"]):
                where.append("exam_type IN ('Internal Evaluation', 'Evaluations', 'Evaluation')")
            elif "viva" in et_clean:
                where.append("exam_type ILIKE '%%viva%%'")
            elif "mid" in et_clean:
                where.append("exam_type ILIKE '%%mid%%'")
            elif "end" in et_clean:
                where.append("exam_type ILIKE '%%end%%'")

            rows = conn.execute(f"SELECT DISTINCT exam_count FROM internal_data.exams_latest WHERE {' AND '.join(where)}", params).fetchall()
            for r in rows:
                if r.get("exam_count"):
                    existing_iterations.add(r["exam_count"].strip())
    except Exception:
        pass

    # 2. Check local application assessment_batches
    try:
        with connection() as conn:
            c_where = ["deleted_at IS NULL", "length(trim(exam_count)) > 0"]
            c_params: dict[str, Any] = {}

            c_where.append("canonical_subject_key(subject_name) = %(ckey)s")
            c_params["ckey"] = canonical_subject_key(subject_name)

            if batch:
                c_where.append("batch ILIKE %(batch)s")
                c_params["batch"] = f"%{batch}%"
            elif cohort:
                coh_m = re.search(r'\d{4}', cohort)
                if coh_m:
                    c_where.append("cohort = %(coh)s")
                    c_params["coh"] = coh_m.group(0)

            c_rows = conn.execute(
                f"""
                SELECT DISTINCT exam_count, exam_type 
                FROM mis.assessment_batches 
                WHERE deleted_at IS NULL AND subject_name ILIKE %(sname)s
                """,
                {"sname": f"%{subject_name}%"},
            ).fetchall()
            for cr in c_rows:
                if cr.get("exam_count"):
                    existing_iterations.add(cr["exam_count"].strip())
    except Exception:
        pass

    # Suggest next iteration
    next_suggested = ""
    if any(k in et_clean for k in ["internal", "eval", "weekly"]):
        eval_nums = []
        for it in existing_iterations:
            m = re.search(r'\d+', it)
            if m:
                eval_nums.append(int(m.group(0)))
        max_num = max(eval_nums) if eval_nums else 0
        next_suggested = f"Eval {max_num + 1}"
    elif "viva" in et_clean:
        viva_nums = []
        for it in existing_iterations:
            m = re.search(r'\d+', it)
            if m:
                viva_nums.append(int(m.group(0)))
        max_num = max(viva_nums) if viva_nums else 0
        next_suggested = f"Viva {max_num + 1}"
    elif "mid" in et_clean:
        next_suggested = "Mid-Sem"
    elif "end" in et_clean:
        next_suggested = "End-Sem"
    else:
        next_suggested = "Assessment 1"

    return {
        "existing_iterations": sorted(list(existing_iterations)),
        "next_suggested": next_suggested,
    }


@router.post("/parse-file")
async def parse_spreadsheet_file_endpoint(
    file: UploadFile = File(...),
    max_marks: float = Form(default=100.0),
    user=Depends(current_user),
):
    """
    Parses an uploaded spreadsheet (Apple Numbers, Excel .xlsx, or CSV),
    validates student rows, and returns normalized records and error messages.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    records, errors, detected_fmt = parse_spreadsheet_content(file.filename, content, max_marks)
    return {
        "file_name": file.filename,
        "format": detected_fmt,
        "records": records,
        "errors": errors,
        "record_count": len(records),
    }


@router.get("/template-csv")
def download_template_csv(
    cohort: str = Query(...),
    batch: str = Query(...),
    exam_type: str = Query(default="Weekly Evaluation"),
    exam_count: str = Query(default="Eval 1"),
    max_marks: float = Query(default=100.0),
    format: str = Query(default="xlsx"),
    user=Depends(current_user),
):
    """
    Generates a pre-populated template (Excel .xlsx or CSV) with the active enrolled student names
    and institutional emails for the selected cohort and batch.
    """
    students: list[dict[str, str]] = []

    # Fetch enrolled students for this batch
    try:
        with read_connection("internal_data.exams_latest") as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT student_name, email
                FROM internal_data.exams_latest
                WHERE batch ILIKE %(batch)s AND student_name IS NOT NULL AND email IS NOT NULL
                ORDER BY student_name ASC
                """,
                {"batch": f"%{batch}%"},
            ).fetchall()
            for r in rows:
                students.append({
                    "student_name": r["student_name"].strip(),
                    "email": r["email"].strip(),
                })
    except Exception:
        pass

    # If warehouse had no students for that exact string, try cohort pattern
    if not students:
        coh_m = re.search(r'\d{4}', cohort)
        if coh_m:
            try:
                with read_connection("internal_data.exams_latest") as conn:
                    rows = conn.execute(
                        """
                        SELECT DISTINCT student_name, email
                        FROM internal_data.exams_latest
                        WHERE batch LIKE %(cpat)s AND student_name IS NOT NULL AND email IS NOT NULL
                        ORDER BY student_name ASC
                        LIMIT 120
                        """,
                        {"cpat": f"{coh_m.group(0)}%"},
                    ).fetchall()
                    for r in rows:
                        students.append({
                            "student_name": r["student_name"].strip(),
                            "email": r["email"].strip(),
                        })
            except Exception:
                pass

    is_viva = "viva" in exam_type.lower()
    if is_viva:
        headers = [
            "student_name",
            "email",
            "roll_number",
            "marks_scored",
            "maximum_marks",
            "attendance",
            "remarks",
            "technical_understanding",
            "problem_solving",
            "communication",
            "progress_tracking",
        ]
    else:
        headers = [
            "student_name",
            "email",
            "roll_number",
            "marks_scored",
            "maximum_marks",
            "attendance",
            "remarks",
        ]

    safe_batch = re.sub(r'[^a-zA-Z0-9_-]', '_', batch)
    safe_iter = re.sub(r'[^a-zA-Z0-9_-]', '_', exam_count)

    # 1. Excel XLSX Format (compatible with Apple Numbers & Microsoft Excel)
    if format.lower() in ("xlsx", "excel", "numbers"):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = safe_iter[:31]

        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_align = Alignment(horizontal="center", vertical="center")

        ws.append(headers)
        for col_num in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align

        if students:
            for idx, s in enumerate(students, 1):
                row = [s["student_name"], s["email"], f"R-{idx:03d}", "", max_marks, 1, ""]
                if is_viva:
                    row.extend(["", "", "", ""])
                ws.append(row)
        else:
            sample_row = ["Sample Student", "student@polariscampus.com", "R-001", "", max_marks, 1, "Good performance"]
            if is_viva:
                sample_row.extend([4.5, 4.0, 4.5, 4.0])
            ws.append(sample_row)

        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 14)

        output_bytes = io.BytesIO()
        wb.save(output_bytes)
        filename = f"marks_template_{safe_batch}_{safe_iter}.xlsx"

        return Response(
            content=output_bytes.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # 2. CSV Format
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)

    if students:
        for idx, s in enumerate(students, 1):
            row = [
                s["student_name"],
                s["email"],
                f"R-{idx:03d}",
                "",
                f"{max_marks:g}",
                "1",
                "",
            ]
            if is_viva:
                row.extend(["", "", "", ""])
            writer.writerow(row)
    else:
        sample_row = [
            "Sample Student",
            "student@polariscampus.com",
            "R-001",
            "",
            f"{max_marks:g}",
            "1",
            "Good performance",
        ]
        if is_viva:
            sample_row.extend(["4.5", "4.0", "4.5", "4.0"])
        writer.writerow(sample_row)

    csv_data = output.getvalue()
    filename = f"marks_template_{safe_batch}_{safe_iter}.csv"

    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/upload-marks")
def upload_marks(payload: MarksUploadPayload, user=Depends(superadmin)):
    """
    Ingests student marks into the application's local database (mis schema).
    STRICTLY LOCAL APP DB WRITES ONLY. Never writes to LMS warehouse.
    """
    clean_subj = clean_subject_title(payload.subject_name)
    ckey = canonical_subject_key(clean_subj)
    clean_batch = payload.batch.strip()
    clean_cohort = payload.cohort.strip()
    clean_sem = payload.semester.strip().upper()
    clean_type = payload.exam_type.strip()
    clean_count = payload.exam_count.strip()

    # Normalize exam type
    if any(k in clean_type.lower() for k in ["internal", "eval", "weekly"]):
        clean_type = "Weekly Evaluation"
    elif "viva" in clean_type.lower():
        clean_type = "Viva Voce"

    now = datetime.now(UTC)

    with connection() as conn:
        # 1. Check for existing active batch
        existing = conn.execute(
            """
            SELECT id, record_count 
            FROM mis.assessment_batches
            WHERE subject_name ILIKE %s 
              AND batch ILIKE %s 
              AND exam_type = %s 
              AND exam_count = %s 
              AND deleted_at IS NULL
            """,
            (clean_subj, clean_batch, clean_type, clean_count),
        ).fetchone()

        if existing:
            if not payload.overwrite:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Assessment '{clean_count}' for subject '{clean_subj}' and batch '{clean_batch}' "
                        f"already exists ({existing['record_count']} records). Check 'Overwrite existing iteration' "
                        f"to replace it."
                    ),
                )
            else:
                # Soft delete existing batch and records
                old_id = existing["id"]
                conn.execute("UPDATE mis.assessment_batches SET deleted_at = %s, updated_at = %s WHERE id = %s", (now, now, old_id))
                conn.execute("UPDATE mis.academic_records SET deleted_at = %s, updated_at = %s WHERE batch_id = %s", (now, now, old_id))

        # 2. Reconcile with mis.subject_catalog
        catalog_entry = conn.execute(
            "SELECT id FROM mis.subject_catalog WHERE canonical_key = %s",
            (ckey,),
        ).fetchone()
        if not catalog_entry:
            conn.execute(
                """
                INSERT INTO mis.subject_catalog (id, subject_name, canonical_key, cohort, semester, source, created_by, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (uuid4(), clean_subj, ckey, clean_cohort, clean_sem, "custom", user["id"], now),
            )

        # 3. Insert new batch
        batch_id = uuid4()
        record_count = len(payload.records)
        conn.execute(
            """
            INSERT INTO mis.assessment_batches (
                id, subject_name, cohort, semester, batch, exam_type, exam_count,
                maximum_marks, exam_date, file_name, record_count, uploaded_by,
                created_at, updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s
            )
            """,
            (
                batch_id, clean_subj, clean_cohort, clean_sem, clean_batch, clean_type, clean_count,
                payload.maximum_marks, payload.exam_date, payload.file_name or f"{clean_count}.csv",
                record_count, user["id"], now, now,
            ),
        )

        # 4. Bulk insert records
        for rec in payload.records:
            rec_id = uuid4()
            max_m = rec.maximum_marks if rec.maximum_marks and rec.maximum_marks > 0 else payload.maximum_marks
            att = "1" if rec.attendance in ("1", 1, True, "Present", "present") else "0"
            viva_json = json.dumps(rec.viva_criteria) if rec.viva_criteria else None

            conn.execute(
                """
                INSERT INTO mis.academic_records (
                    id, batch_id, student_name, email, roll_number, marks_scored,
                    maximum_marks, attendance, feedback, viva_criteria, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    rec_id, batch_id, rec.student_name.strip(), rec.email.strip().lower(),
                    rec.roll_number, rec.marks_scored, max_m, att, rec.remarks,
                    viva_json, now, now,
                ),
            )

        # 5. Audit event
        conn.execute(
            """
            INSERT INTO mis.audit_events (
                actor_id, entity_type, entity_id, event, after_data, note, created_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                user["id"],
                "assessment_batch",
                str(batch_id),
                "academic_marks_uploaded",
                json.dumps({
                    "subject_name": clean_subj,
                    "batch": clean_batch,
                    "cohort": clean_cohort,
                    "exam_type": clean_type,
                    "exam_count": clean_count,
                    "record_count": record_count,
                }),
                f"Uploaded {record_count} student marks for {clean_subj} ({clean_count})",
                now,
            ),
        )
        conn.commit()

    return {
        "status": "ok",
        "batch_id": str(batch_id),
        "subject_name": clean_subj,
        "batch": clean_batch,
        "exam_count": clean_count,
        "record_count": record_count,
    }


@router.get("/manage-batches")
def list_managed_batches(user=Depends(superadmin)):
    """
    Lists all active uploaded assessment batches from the local application database.
    """
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT 
                b.id,
                b.subject_name,
                b.cohort,
                b.semester,
                b.batch,
                b.exam_type,
                b.exam_count,
                b.maximum_marks,
                b.exam_date,
                b.file_name,
                b.record_count,
                b.created_at,
                COALESCE(a.display_name, a.username, 'Superadmin') as uploaded_by_name
            FROM mis.assessment_batches b
            LEFT JOIN mis.accounts a ON a.id = b.uploaded_by
            WHERE b.deleted_at IS NULL
            ORDER BY b.created_at DESC
            """
        ).fetchall()

        batches = []
        for r in rows:
            batches.append({
                "id": str(r["id"]),
                "subject_name": r["subject_name"],
                "cohort": r["cohort"],
                "semester": r["semester"],
                "batch": r["batch"],
                "exam_type": r["exam_type"],
                "exam_count": r["exam_count"],
                "maximum_marks": float(r["maximum_marks"]) if r.get("maximum_marks") is not None else 100.0,
                "exam_date": str(r["exam_date"]) if r.get("exam_date") else None,
                "file_name": r["file_name"],
                "record_count": r["record_count"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
                "uploaded_by_name": r["uploaded_by_name"],
            })

    return {"batches": batches}


@router.delete("/batch/{batch_id}")
def delete_managed_batch(batch_id: UUID, user=Depends(superadmin)):
    """
    Soft-deletes an uploaded assessment batch and its student records from local database.
    """
    now = datetime.now(UTC)
    with connection() as conn:
        batch = conn.execute(
            """
            SELECT id, subject_name, batch, exam_count, record_count
            FROM mis.assessment_batches
            WHERE id = %s AND deleted_at IS NULL
            """,
            (batch_id,),
        ).fetchone()

        if not batch:
            raise HTTPException(status_code=404, detail="Assessment batch not found or already deleted")

        conn.execute(
            "UPDATE mis.assessment_batches SET deleted_at = %s, updated_at = %s WHERE id = %s",
            (now, now, batch_id),
        )
        conn.execute(
            "UPDATE mis.academic_records SET deleted_at = %s, updated_at = %s WHERE batch_id = %s",
            (now, now, batch_id),
        )

        # Audit event
        conn.execute(
            """
            INSERT INTO mis.audit_events (
                actor_id, entity_type, entity_id, event, after_data, note, created_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                user["id"],
                "assessment_batch",
                str(batch_id),
                "academic_marks_batch_deleted",
                json.dumps({
                    "subject_name": batch["subject_name"],
                    "batch": batch["batch"],
                    "exam_count": batch["exam_count"],
                    "record_count": batch["record_count"],
                }),
                f"Deleted assessment batch {batch['subject_name']} ({batch['exam_count']})",
                now,
            ),
        )
        conn.commit()

    return {"status": "deleted", "id": str(batch_id)}

