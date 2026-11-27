"""Allowlisted reporting projections. Never expose arbitrary source tables or credential fields."""

from dataclasses import dataclass, replace

from .risk_projection import risk_projection


@dataclass(frozen=True)
class Source:
    title: str
    sql: str
    columns: tuple[str, ...]
    scope: str = "batch"
    note: str = ""
    date_filter: bool = True


SOURCES = {
    "attendance": Source(
        "Attendance register",
        """
        SELECT ar.id,ar.student_id,cs.id AS session_id,u.name AS student,coalesce(cs.title,su.name) AS session,b.name AS batch,
          su.name AS subject, ar.status, cs.scheduled_start AS date, ar.marked_at,
          ar.override_reason, ar.is_guest,
          coalesce(ar.home_batch_id,bs.batch_id) AS batch_id, cs.faculty_id AS mentor_id, yss.semester_id
        FROM attendance_records ar JOIN users u ON u.id=ar.student_id
        JOIN class_sessions cs ON cs.id=ar.session_id JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=coalesce(ar.home_batch_id,bs.batch_id) JOIN subjects su ON su.id=cs.subject_id
        WHERE cs.counts_for_attendance AND su.name !~* 'eval'
    """,
        ("student", "batch", "subject", "date", "status"),
    ),
    "sessions": Source(
        "Class delivery register",
        """
        SELECT cs.id,coalesce(cs.title,su.name) AS title,su.name AS subject,u.name AS mentor,b.name AS batch,
          cs.scheduled_start AS date,cs.scheduled_end,
          CASE
            WHEN cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' THEN
              CASE WHEN EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id = cs.id) THEN 'completed'
                   ELSE 'missed' END
            ELSE cs.status
          END AS status,
          ls.actual_start,ls.actual_end,
          cs.counts_for_attendance,bs.batch_id,cs.faculty_id AS mentor_id,yss.semester_id,
          ARRAY[]::uuid[] AS linked_batches
        FROM class_sessions cs JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id JOIN subjects su ON su.id=cs.subject_id JOIN users u ON u.id=cs.faculty_id
        LEFT JOIN LATERAL (SELECT min(actual_start) AS actual_start,max(actual_end) AS actual_end FROM live_sessions WHERE class_session_id=cs.id) ls ON true
        WHERE su.name !~* 'eval'
    """,
        ("title", "batch", "mentor", "date", "status", "actual_start"),
        note="Scheduled timestamps are stored as UTC. During class and up to 15 minutes after scheduled end, active sessions remain ongoing. After 15 minutes past scheduled end, attendance criteria applies: sessions with attendance records are marked completed; otherwise missed. Actual starts come from live-session telemetry; completion and punctuality are separate measures.",
    ),
    "students": Source(
        "Student performance",
        """
        SELECT coalesce(sb.id, u.id) AS id, u.id AS student_id, u.name AS student,
          CASE WHEN b.id IS NULL THEN 'Unassigned'
            WHEN current_sem.number IS NULL THEN b.name
            WHEN b.name ~* '^Section[[:space:]]+' THEN
              'Sem ' || current_sem.number::text || regexp_replace(b.name,'^Section[[:space:]]+','','i')
            ELSE 'Sem ' || current_sem.number::text || ' ' || b.name END AS batch,
          coalesce(sb.status, CASE WHEN u.is_active THEN 'active' ELSE 'inactive' END) AS status,
          coalesce(sb.joined_at, u.created_at) AS date,
          sb.batch_id,
          NULL::uuid AS mentor_id,
          current_sem.id AS semester_id,
          att.attendance,att.recorded,marks.average_score,marks.evaluated,
          CASE WHEN att.attendance < %(risk_attendance)s THEN 'Attendance follow-up' ELSE 'No attendance flag' END AS risk
        FROM users u
        JOIN roles r ON r.id = u.role_id AND r.name = 'student'
        LEFT JOIN student_batches sb ON sb.student_id = u.id
        LEFT JOIN batches b ON b.id = sb.batch_id
        LEFT JOIN LATERAL (
          SELECT s.id,s.number FROM batch_semesters active_bs
          JOIN year_specialization_semesters yss ON yss.id=active_bs.year_specialization_semester_id
          JOIN semesters s ON s.id=yss.semester_id
          WHERE active_bs.batch_id=b.id AND active_bs.status='active' AND yss.is_active
          ORDER BY active_bs.start_date DESC NULLS LAST,s.number DESC LIMIT 1
        ) current_sem ON true
        LEFT JOIN LATERAL (
          SELECT round(100.0*count(*) FILTER(WHERE ar.status='present' OR (%(late_counts_present)s AND ar.status='late'))/
              nullif(count(*) FILTER(WHERE ar.status IN ('present','late','absent')),0),1) AS attendance,count(*) AS recorded
          FROM attendance_records ar JOIN class_sessions cs ON cs.id=ar.session_id
          JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
          JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
          WHERE ar.student_id=u.id AND cs.counts_for_attendance
            AND (coalesce(ar.home_batch_id,bs.batch_id)=sb.batch_id)
            AND cs.scheduled_start >= %(from_date)s::date AND cs.scheduled_start < %(to_date)s::date+1
            AND (%(mentor_id)s::uuid IS NULL OR cs.faculty_id=%(mentor_id)s)
            AND (%(semester_id)s::uuid IS NULL OR yss.semester_id=%(semester_id)s)
        ) att ON true
        LEFT JOIN LATERAL (
          SELECT round(avg(sub.marks/nullif(a.max_score,0)*100),1) AS average_score,count(*) AS evaluated
          FROM assignment_submissions sub JOIN assignments a ON a.id=sub.assignment_id
          WHERE sub.student_id=u.id AND a.batch_id=sb.batch_id AND sub.graded_at IS NOT NULL AND sub.marks IS NOT NULL
            AND a.due_at >= %(from_date)s::date AND a.due_at < %(to_date)s::date+1
            AND (%(mentor_id)s::uuid IS NULL OR EXISTS (SELECT 1 FROM faculty_subjects fs JOIN curriculum cu ON cu.id=fs.curriculum_id WHERE fs.faculty_id=%(mentor_id)s AND fs.batch_semester_id=a.batch_semester_id AND cu.subject_id=a.subject_id))
            AND (%(semester_id)s::uuid IS NULL OR EXISTS (SELECT 1 FROM batch_semesters bs JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id WHERE bs.id=a.batch_semester_id AND yss.semester_id=%(semester_id)s))
        ) marks ON true
    """,
        ("student", "batch", "status", "attendance", "average_score", "risk"),
        "student",
        "Period attendance and evaluated assignment scores. Batch labels combine the active semester and section, for example Sem 3A. Current enrollment status is a snapshot; attendance follow-up is a rule flag, not an academic decision.",
        False,
    ),
    "internship_students": Source(
        "Internship Student Roster",
        """
        SELECT sb.id,u.id AS student_id,u.name AS student,
          concat(b.name,' · ',gy.start_year,'–',gy.end_year) AS batch,
          sp.name AS program,concat(gy.start_year,'–',gy.end_year) AS cohort,
          concat('Semester ',sem.number) AS semester,sb.status,sb.joined_at AS date,
          sb.batch_id,NULL::uuid AS mentor_id,sem.id AS semester_id,
          academic.academic_batch,academic.academic_batch_ids,
          attendance.academic_attendance,attendance.attendance_records
        FROM student_batches sb
        JOIN users u ON u.id=sb.student_id
        JOIN batches b ON b.id=sb.batch_id
        JOIN batch_types bt ON bt.id=b.batch_type_id AND bt.name='internship'
        JOIN year_specializations ys ON ys.id=b.year_specialization_id
        JOIN specializations sp ON sp.id=ys.specialization_id
        JOIN graduation_years gy ON gy.id=ys.graduation_year_id
        LEFT JOIN LATERAL (
          SELECT s.id,s.number FROM batch_semesters ibs
          JOIN year_specialization_semesters yss ON yss.id=ibs.year_specialization_semester_id
          JOIN semesters s ON s.id=yss.semester_id
          WHERE ibs.batch_id=b.id AND ibs.status='active' AND yss.is_active
          ORDER BY ibs.start_date DESC NULLS LAST,s.number DESC LIMIT 1
        ) sem ON true
        LEFT JOIN LATERAL (
          SELECT string_agg(DISTINCT concat(
                   CASE WHEN ab.name ~* '^Section[[:space:]]+' THEN regexp_replace(ab.name,'^Section[[:space:]]+','','i') ELSE ab.name END,
                   CASE WHEN asem.number IS NOT NULL THEN concat(' · Sem ',asem.number) ELSE '' END
                 ),', ' ORDER BY concat(
                   CASE WHEN ab.name ~* '^Section[[:space:]]+' THEN regexp_replace(ab.name,'^Section[[:space:]]+','','i') ELSE ab.name END,
                   CASE WHEN asem.number IS NOT NULL THEN concat(' · Sem ',asem.number) ELSE '' END
                 )) AS academic_batch,
                 array_agg(DISTINCT asb.batch_id) AS academic_batch_ids
          FROM student_batches asb
          JOIN batches ab ON ab.id=asb.batch_id
          JOIN batch_types abt ON abt.id=ab.batch_type_id AND abt.name='academics'
          LEFT JOIN LATERAL (
            SELECT s.number FROM batch_semesters abs
            JOIN year_specialization_semesters ayss ON ayss.id=abs.year_specialization_semester_id
            JOIN semesters s ON s.id=ayss.semester_id
            WHERE abs.batch_id=ab.id AND abs.status='active' AND ayss.is_active
            ORDER BY abs.start_date DESC NULLS LAST,s.number DESC LIMIT 1
          ) asem ON true
          WHERE asb.student_id=u.id AND asb.status='active'
        ) academic ON true
        LEFT JOIN LATERAL (
          SELECT round(100.0*count(*) FILTER(WHERE ar.status='present' OR (%(late_counts_present)s AND ar.status='late'))/
              nullif(count(*) FILTER(WHERE ar.status IN ('present','late','absent')),0),1) AS academic_attendance,
              count(*) FILTER(WHERE ar.status IN ('present','late','absent')) AS attendance_records
          FROM attendance_records ar JOIN class_sessions cs ON cs.id=ar.session_id
          WHERE ar.student_id=u.id AND cs.counts_for_attendance
            AND cs.scheduled_start >= %(from_date)s::date AND cs.scheduled_start < %(to_date)s::date+1
            AND (%(mentor_id)s::uuid IS NULL OR cs.faculty_id=%(mentor_id)s)
        ) attendance ON true
    """,
        (
            "student",
            "batch",
            "program",
            "cohort",
            "semester",
            "academic_batch",
            "status",
            "academic_attendance",
            "date",
        ),
        "student",
        "Real internship-batch memberships. Academic batch and attendance are contextual LMS evidence for the same students; the dump contains no attendance records against internship sessions.",
        False,
    ),
    "internship_sessions": Source(
        "Internship Class Delivery Register",
        """
        SELECT cs.id,coalesce(cs.title,su.name) AS title,
          concat(b.name,' · ',gy.start_year,'–',gy.end_year) AS batch,
          sp.name AS program,concat(gy.start_year,'–',gy.end_year) AS cohort,
          concat('Semester ',sem.number) AS semester,su.name AS subject,u.name AS mentor,
          cs.scheduled_start AS date,cs.scheduled_end,
          CASE
            WHEN cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' THEN
              CASE WHEN EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id = cs.id) THEN 'completed'
                   ELSE 'missed' END
            ELSE cs.status
          END AS status,
          live.actual_start,live.actual_end,
          CASE WHEN live.actual_start IS NOT NULL AND live.actual_start>cs.scheduled_start AT TIME ZONE 'UTC'+make_interval(mins=>%(late_tolerance)s) THEN 'Delayed'
               ELSE 'On time' END AS delivery_timing,
          bs.batch_id,cs.faculty_id AS mentor_id,sem.id AS semester_id,
          ARRAY[]::uuid[] AS linked_batches
        FROM class_sessions cs
        JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN batches b ON b.id=bs.batch_id
        JOIN batch_types bt ON bt.id=b.batch_type_id AND bt.name='internship'
        JOIN year_specializations ys ON ys.id=b.year_specialization_id
        JOIN specializations sp ON sp.id=ys.specialization_id
        JOIN graduation_years gy ON gy.id=ys.graduation_year_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN semesters sem ON sem.id=yss.semester_id
        JOIN subjects su ON su.id=cs.subject_id JOIN users u ON u.id=cs.faculty_id
        LEFT JOIN LATERAL (
          SELECT min(actual_start) AS actual_start,max(actual_end) AS actual_end
          FROM live_sessions WHERE class_session_id=cs.id
        ) live ON true
        WHERE su.name !~* 'eval'
    """,
        (
            "title",
            "batch",
            "program",
            "cohort",
            "semester",
            "subject",
            "mentor",
            "date",
            "status",
            "delivery_timing",
        ),
        note="Scheduled internship-batch sessions and live-session telemetry. Classes without telemetry are counted as on time unless recorded as starting more than 10 minutes late. No attendance was marked for these sessions in the supplied dump; completion and punctuality do not imply student attendance.",
    ),
    "assignments": Source(
        "Assignment lifecycle",
        """
        SELECT a.id,a.title,b.name AS batch,su.name AS subject,a.due_at AS date,a.status,a.type,
          a.approval_status,a.max_score,a.description,a.instructions,
          (SELECT count(*) FROM assignment_submissions ss WHERE ss.assignment_id=a.id) AS submissions,
          (SELECT count(*) FROM assignment_submissions ss WHERE ss.assignment_id=a.id AND ss.graded_at IS NOT NULL) AS evaluated,
          a.batch_id,NULL::uuid AS mentor_id,yss.semester_id,
          ARRAY(SELECT fs.faculty_id FROM faculty_subjects fs JOIN curriculum cu ON cu.id=fs.curriculum_id WHERE fs.batch_semester_id=a.batch_semester_id AND cu.subject_id=a.subject_id) AS mentor_ids
        FROM assignments a JOIN batches b ON b.id=a.batch_id JOIN subjects su ON su.id=a.subject_id
        JOIN batch_semesters bs ON bs.id=a.batch_semester_id JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        WHERE su.name !~* 'eval'
    """,
        ("title", "batch", "subject", "date", "submissions", "evaluated", "approval_status"),
    ),
    "results": Source(
        "Examination results",
        """
        SELECT r.id,coalesce(u.name,r.student_name,'Unmatched student') AS student,e.title,su.name AS subject,b.name AS batch,
          e.date,r.marks_obtained,r.total_marks,r.percentage,r.match_status AS status,r.tier,
          bs.batch_id,e.faculty AS mentor_id,yss.semester_id
        FROM examination_results r JOIN examinations e ON e.id=r.examination_id
        LEFT JOIN users u ON u.id=r.student_id JOIN batch_semesters bs ON bs.id=e.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id LEFT JOIN subjects su ON su.id=e.subject_id
        WHERE (su.name IS NULL OR su.name !~* 'eval')
    """,
        ("student", "title", "batch", "marks_obtained", "total_marks", "percentage", "status"),
    ),
    "examinations": Source(
        "Examination schedule",
        """
        SELECT e.id::text AS id,e.title,b.name AS batch,su.name AS subject,e.date,e.start_time,e.duration,e.marks,
          e.type AS status,e.evaluation_type,bs.batch_id,e.faculty AS mentor_id,yss.semester_id
        FROM examinations e JOIN batch_semesters bs ON bs.id=e.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id LEFT JOIN subjects su ON su.id=e.subject_id
        WHERE (su.name IS NULL OR su.name !~* 'eval')
    """,
        ("title", "batch", "subject", "date", "start_time", "status"),
    ),
    "mentors": Source(
        "Mentor delivery",
        """
        SELECT u.id,u.name AS mentor,count(cs.id) AS sessions,
          count(cs.id) FILTER(WHERE cs.status='completed' OR (cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' AND EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id=cs.id))) AS completed,
          count(cs.id) FILTER(WHERE ls.actual_start IS NOT NULL OR cs.status='completed' OR (cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' AND EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id=cs.id))) AS timed_sessions,
          count(cs.id) FILTER(WHERE ls.actual_start IS NOT NULL AND ls.actual_start > cs.scheduled_start AT TIME ZONE 'UTC' + make_interval(mins=>%(late_tolerance)s)) AS delayed_sessions,
          round(100.0 * (
            count(cs.id) FILTER(WHERE ls.actual_start IS NOT NULL OR cs.status='completed' OR (cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' AND EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id=cs.id))) -
            count(cs.id) FILTER(WHERE ls.actual_start IS NOT NULL AND ls.actual_start > cs.scheduled_start AT TIME ZONE 'UTC' + make_interval(mins=>%(late_tolerance)s))
          ) / nullif(count(cs.id) FILTER(WHERE ls.actual_start IS NOT NULL OR cs.status='completed' OR (cs.status IN ('scheduled', 'in_progress') AND (coalesce(cs.scheduled_end, cs.scheduled_start + interval '1 hour') + interval '15 minutes') < now() AT TIME ZONE 'UTC' AND EXISTS (SELECT 1 FROM attendance_records ar WHERE ar.session_id=cs.id))), 0), 1) AS on_time_delivery,
          NULL::date AS date,NULL::uuid AS batch_id,u.id AS mentor_id,NULL::uuid AS semester_id
        FROM users u JOIN class_sessions cs ON cs.faculty_id=u.id
        JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN subjects su ON su.id=cs.subject_id
        LEFT JOIN LATERAL (SELECT min(actual_start) AS actual_start FROM live_sessions WHERE class_session_id=cs.id) ls ON true
        WHERE cs.scheduled_start >= %(from_date)s::date AND cs.scheduled_start < %(to_date)s::date+1
        AND bs.batch_id IN (SELECT id FROM scoped_batches)
        AND (%(mentor_id)s::uuid IS NULL OR cs.faculty_id=%(mentor_id)s)
        AND (%(semester_id)s::uuid IS NULL OR yss.semester_id=%(semester_id)s)
        AND su.name !~* 'eval'
        GROUP BY u.id,u.name
    """,
        ("mentor", "sessions", "completed", "timed_sessions", "delayed_sessions", "on_time_delivery"),
        "aggregate",
        "Delivery workload and on-time adherence. Delays over 10 minutes count as delayed; completed sessions without telemetry count as timed.",
        False,
    ),
    "feedback": Source(
        "Session feedback",
        """
        SELECT fr.id,stu.name AS student,u.name AS mentor,coalesce(cs.title,su.name) AS session,
          su.name AS subject,
          sq.question_text AS question,sq.question_type,fr.response_text AS response,
          b.name AS batch,cs.scheduled_start AS date,fr.submitted_at,bs.batch_id,fr.faculty_id AS mentor_id,yss.semester_id
        FROM session_feedback_responses fr JOIN class_sessions cs ON cs.id=fr.session_id
        JOIN batch_semesters bs ON bs.id=cs.batch_semester_id JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id JOIN subjects su ON su.id=cs.subject_id
        JOIN users u ON u.id=fr.faculty_id JOIN users stu ON stu.id=fr.student_id
        JOIN session_questions sq ON sq.id=fr.session_question_id
        WHERE su.name !~* 'eval'
    """,
        ("student", "mentor", "session", "batch", "question", "response", "date"),
    ),
    "mentor_feedback": Source(
        "Student ratings & feedback",
        """
        SELECT fr.student_id::text || ':' || fr.session_id::text || ':' || fr.faculty_id::text AS id,
          stu.name AS student,fac.name AS mentor,coalesce(cs.title,su.name) AS session,b.name AS batch,
          su.name AS subject,
          round(avg(fr.response_text::numeric) FILTER (
            WHERE sq.question_type='rating' AND fr.response_text ~ '^[1-5](\\.0+)?$'
          ),2) AS rating,
          string_agg(fr.response_text,E'\n' ORDER BY sq.display_order) FILTER (
            WHERE sq.question_type='long_text' AND nullif(trim(fr.response_text),'') IS NOT NULL
          ) AS feedback,
          cs.scheduled_start AS date,max(fr.submitted_at) AS submitted_at,bs.batch_id,fr.faculty_id AS mentor_id,yss.semester_id
        FROM session_feedback_responses fr
        JOIN session_questions sq ON sq.id=fr.session_question_id
        JOIN class_sessions cs ON cs.id=fr.session_id
        JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id JOIN subjects su ON su.id=cs.subject_id
        JOIN users stu ON stu.id=fr.student_id JOIN users fac ON fac.id=fr.faculty_id
        WHERE su.name !~* 'eval'
        GROUP BY fr.student_id,fr.session_id,fr.faculty_id,stu.name,fac.name,cs.title,su.name,
          b.name,bs.batch_id,yss.semester_id,cs.scheduled_start
        HAVING count(*) FILTER (
          WHERE sq.question_type='rating' AND fr.response_text ~ '^[1-5](\\.0+)?$'
        )>0
    """,
        ("student", "mentor", "session", "batch", "rating", "feedback", "date"),
        note="One row per student submission. Filtered by scheduled session date.",
    ),
    "support": Source(
        "Support reports",
        """
        SELECT r.id,u.name AS raised_by,r.category::text AS category,r.description,r.status::text AS status,
          r.created_at AS date,r.resolved_at,r.platform,
          coalesce(m.severity,'Unclassified') AS severity,a.display_name AS owner,m.sla_due,
          coalesce(m.version,0) AS version,m.owner_id,
          ARRAY(SELECT sb.batch_id FROM student_batches sb WHERE sb.student_id=r.user_id) AS batch_ids,
          NULL::uuid AS batch_id,NULL::uuid AS mentor_id,NULL::uuid AS semester_id
        FROM support_reports r LEFT JOIN users u ON u.id=r.user_id
        LEFT JOIN mis.support_metadata m ON m.report_id=r.id LEFT JOIN mis.accounts a ON a.id=m.owner_id
    """,
        ("raised_by", "category", "status", "severity", "owner", "date", "sla_due"),
        "multi",
        "Imported support reports have no priority or SLA policy. SLA starts when a report is triaged here; it is not backdated.",
    ),
    "concerns": Source(
        "Student and parent concerns",
        """
        SELECT c.id,c.title,c.category,c.status,c.content,coalesce(u.name,'Unlinked') AS student,c.created_at AS date,
          ARRAY(SELECT sb.batch_id FROM student_batches sb WHERE sb.student_id=c.student_id) AS batch_ids,
          NULL::uuid AS batch_id,NULL::uuid AS mentor_id,NULL::uuid AS semester_id
        FROM concerns c LEFT JOIN users u ON u.id=c.student_id
    """,
        ("title", "student", "category", "status", "date"),
        "multi",
        "Concerns are separate from support reports and do not have resolution SLA timestamps.",
    ),
    "announcements": Source(
        "Student communications",
        """
        SELECT a.uuid AS id,a.title,a.body,a.author_role,coalesce(b.name,'Program / cohort') AS batch,
          a.publish_at AS date,a.is_pinned,a.attachment_url,a.batch_id,a.specialization_id,a.graduation_year_id,
          NULL::uuid AS mentor_id,NULL::uuid AS semester_id
        FROM announcements a LEFT JOIN batches b ON b.id=a.batch_id
    """,
        ("title", "batch", "author_role", "date", "attachment_url", "is_pinned"),
        "announcement",
        "Published announcement records. Delivery, acknowledgement and parent-contact coverage are not inferred from publication.",
    ),
    "parents": Source(
        "Parent communications & inquiries",
        """
        SELECT cr.id,
          coalesce(u.name,'Unlinked student') AS student,
          coalesce(p.name,'Parent') AS parent,
          coalesce(initcap(sp.relation),'Parent') AS relation,
          coalesce(
            (SELECT b.name FROM student_batches sb JOIN batches b ON b.id=sb.batch_id
             WHERE sb.student_id=cr.student_id AND sb.status='active'
             ORDER BY sb.joined_at DESC NULLS LAST LIMIT 1),
            'Unassigned'
          ) AS batch,
          cr.reason AS inquiry,
          cr.created_at AS date,
          cr.status,
          p.phone AS parent_phone,
          p.email AS parent_email,
          ARRAY(SELECT sb.batch_id FROM student_batches sb WHERE sb.student_id=cr.student_id) AS batch_ids,
          NULL::uuid AS batch_id,
          NULL::uuid AS mentor_id,
          NULL::uuid AS semester_id
        FROM callback_requests cr
        LEFT JOIN users u ON u.id=cr.student_id
        LEFT JOIN users p ON p.id=cr.requested_by
        LEFT JOIN LATERAL (
          SELECT relation FROM student_parents
          WHERE student_id=cr.student_id AND parent_id=cr.requested_by
          LIMIT 1
        ) sp ON true
    """,
        ("student", "parent", "relation", "batch", "inquiry", "date", "status"),
        "multi",
        "Inbound parent inquiries and callback requests logged in the LMS (callback_requests).",
    ),
    "calendar": Source(
        "Academic calendar",
        """
        SELECT ac.id,ac.title,ac.type AS category,ac.start_date AS date,ac.duration_days,ac.is_break,ac.description,
          gy.start_year::text || '–' || gy.end_year::text AS cohort,ac.graduation_year_id,ac.semester_id,
          NULL::uuid AS batch_id,NULL::uuid AS mentor_id
        FROM academic_calendar ac JOIN graduation_years gy ON gy.id=ac.graduation_year_id
    """,
        ("title", "category", "cohort", "date", "duration_days", "is_break"),
        "calendar",
        "Cohort-level calendar entries. Class timetables and examinations appear in separate tabs.",
    ),
    "holidays": Source(
        "Holiday calendar",
        """
        SELECT id,name AS title,type::text AS category,start_date AS date,end_date,academic_year,description,
          NULL::uuid AS batch_id,NULL::uuid AS mentor_id,NULL::uuid AS semester_id FROM holidays
    """,
        ("title", "category", "date", "end_date", "academic_year"),
        "institution",
    ),
    "events": Source(
        "Industry and impact events",
        """
        SELECT e.id,e.title,e.category,e.start_date AS date,e.end_date,e.application_deadline,e.venue,
          e.description,e.is_team_event,
          (SELECT count(*) FROM impact_event_participants p WHERE p.event_id=e.id) AS participants,
          ARRAY(SELECT bs.batch_id FROM impact_event_batches eb JOIN batch_semesters bs ON bs.id=eb.batch_semester_id WHERE eb.event_id=e.id) AS batch_ids,
          NULL::uuid AS batch_id,NULL::uuid AS mentor_id,NULL::uuid AS semester_id
        FROM impact_events e WHERE e.archived_at IS NULL
    """,
        ("title", "category", "date", "application_deadline", "participants"),
        "multi",
        "Impact events are available, but they are not a substitute for an OJT project/milestone source.",
    ),
    "data_quality": Source(
        "Data quality findings",
        """
        SELECT 'timing:' || cs.id AS id,'Missing actual start' AS title,'Class delivery' AS category,
          'High' AS severity,'Open' AS status,cs.scheduled_start AS date,b.name AS batch,
          cs.title AS detail,bs.batch_id,cs.faculty_id AS mentor_id,yss.semester_id
        FROM class_sessions cs JOIN batch_semesters bs ON bs.id=cs.batch_semester_id
        JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id JOIN batches b ON b.id=bs.batch_id
        WHERE cs.status='completed' AND NOT EXISTS (SELECT 1 FROM live_sessions ls WHERE ls.class_session_id=cs.id AND ls.actual_start IS NOT NULL)
        UNION ALL
        SELECT 'result:' || r.id,'Unmatched examination result','Examinations','Medium','Open',e.date::timestamp,
          b.name,e.title,bs.batch_id,e.faculty,yss.semester_id
        FROM examination_results r JOIN examinations e ON e.id=r.examination_id
        JOIN batch_semesters bs ON bs.id=e.batch_semester_id JOIN year_specialization_semesters yss ON yss.id=bs.year_specialization_semester_id
        JOIN batches b ON b.id=bs.batch_id WHERE r.student_id IS NULL OR r.match_status<>'matched'
    """,
        ("title", "category", "batch", "severity", "date"),
        note="Computed checks for missing completion timestamps and unmatched examination results. No audited denominator exists for an institutional error-rate KPI.",
    ),
    "tech_live_sessions": Source(
        "Live classes & recording infrastructure",
        """
        SELECT ls.id,
          coalesce(cs.title, su.name, 'Live Class') AS session_title,
          coalesce(b.name, 'Unassigned') AS batch,
          coalesce(u.name, 'Unassigned') AS faculty,
          ls.status,
          CASE
            WHEN ls.recording_url IS NOT NULL AND ls.recording_url <> '' THEN 'Recorded'
            WHEN ls.status = 'scheduled' THEN 'Not started'
            ELSE 'Missing'
          END AS recording,
          coalesce(ls.actual_start, ls.created_at) AS date,
          ls.recording_url,
          ls.hms_room_id,
          ls.actual_start,
          ls.actual_end,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM live_sessions ls
        LEFT JOIN class_sessions cs ON cs.id = ls.class_session_id
        LEFT JOIN subjects su ON su.id = cs.subject_id
        LEFT JOIN batch_semesters bs ON bs.id = cs.batch_semester_id
        LEFT JOIN batches b ON b.id = bs.batch_id
        LEFT JOIN users u ON u.id = ls.faculty_id
    """,
        ("session_title", "batch", "faculty", "status", "recording", "date"),
        "institution",
        "Live video class rooms and cloud recording status from the LMS (live_sessions).",
    ),
    "tech_auth_sessions": Source(
        "User login & security sessions",
        """
        SELECT a.id,
          coalesce(u.name, 'Unknown User') AS user_name,
          coalesce(initcap(replace(r.name, '_', ' ')), 'User') AS role,
          CASE
            WHEN a.revoked_at IS NULL AND a.expires_at > now() THEN 'Active'
            WHEN a.revoked_reason = 'rotated' THEN 'Rotated'
            WHEN a.revoked_reason = 'reuse_detected' THEN 'Reuse Detected'
            WHEN a.revoked_reason = 'logout' THEN 'Logged Out'
            WHEN a.revoked_reason = 'inactive_user' THEN 'Inactive User'
            WHEN a.revoked_reason IS NOT NULL THEN initcap(replace(a.revoked_reason, '_', ' '))
            ELSE 'Expired'
          END AS state,
          coalesce(nullif(split_part(a.user_agent, ' ', 1), ''), 'Mobile / App') AS client,
          a.created_at AS date,
          a.last_used_at,
          a.expires_at,
          a.revoked_at,
          a.user_agent,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM auth_sessions a
        LEFT JOIN users u ON u.id = a.user_id
        LEFT JOIN roles r ON r.id = u.role_id
    """,
        ("user_name", "role", "state", "client", "date"),
        "institution",
        "Authentication sessions and security revocation events from the LMS (auth_sessions).",
    ),
    "tech_otp": Source(
        "OTP verification logs",
        """
        SELECT o.id,
          initcap(coalesce(o.purpose, 'login')) AS purpose,
          CASE WHEN o.is_used THEN 'Verified' ELSE 'Expired / Unused' END AS status,
          o.attempts,
          CASE
            WHEN length(o.identifier) > 4 THEN repeat('*', greatest(2, length(o.identifier) - 4)) || right(o.identifier, 4)
            ELSE o.identifier
          END AS identifier,
          o.created_at AS date,
          o.expires_at,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM otp_verifications o
    """,
        ("purpose", "status", "attempts", "identifier", "date"),
        "institution",
        "One-time password (OTP) delivery and verification records from the LMS (otp_verifications).",
    ),
    "tech_devices": Source(
        "Registered user devices",
        """
        SELECT d.id,
          coalesce(u.name, 'Unknown User') AS user_name,
          coalesce(initcap(replace(r.name, '_', ' ')), 'User') AS role,
          coalesce(
            CASE
              WHEN lower(d.platform) = 'ios' THEN 'iOS'
              WHEN lower(d.platform) = 'android' THEN 'Android'
              ELSE initcap(d.platform)
            END,
            'Unspecified'
          ) AS platform,
          CASE WHEN d.fcm_token IS NOT NULL AND d.fcm_token <> '' THEN 'Enabled' ELSE 'Disabled' END AS push_notifications,
          coalesce(d.last_seen_at, d.bound_at) AS date,
          d.bound_at,
          d.device_id,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM user_devices d
        LEFT JOIN users u ON u.id = d.user_id
        LEFT JOIN roles r ON r.id = u.role_id
    """,
        ("user_name", "role", "platform", "push_notifications", "date"),
        "institution",
        "Mobile and app devices registered by students, faculty, and parents (user_devices).",
    ),
    "gov_access_scopes": Source(
        "Staff & user access permissions",
        """
        SELECT s.id,
          coalesce(u.name, 'Unknown User') AS user_name,
          coalesce(initcap(replace(r.name, '_', ' ')), 'User') AS role,
          coalesce(p.name, 'All Pages') AS page_access,
          coalesce(b.name, 'All Batches') AS batch,
          coalesce(cb.name, 'System') AS granted_by,
          s.created_at AS date,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM iam_user_scopes s
        LEFT JOIN users u ON u.id = s.user_id
        LEFT JOIN roles r ON r.id = u.role_id
        LEFT JOIN iam_pages p ON p.id = s.page_id
        LEFT JOIN batches b ON b.id = s.batch_id
        LEFT JOIN users cb ON cb.id = s.created_by
    """,
        ("user_name", "role", "page_access", "batch", "granted_by", "date"),
        "institution",
        "Role-based page and batch access permissions granted in the LMS (iam_user_scopes).",
    ),
    "gov_approvals": Source(
        "Academic assignment approvals",
        """
        SELECT a.id,
          a.title,
          coalesce(b.name, 'Unassigned') AS batch,
          coalesce(su.name, 'General') AS subject,
          initcap(coalesce(a.approval_status, 'pending')) AS status,
          coalesce(a.created_at, a.due_at) AS date,
          a.batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM assignments a
        LEFT JOIN batches b ON b.id = a.batch_id
        LEFT JOIN subjects su ON su.id = a.subject_id
    """,
        ("title", "batch", "subject", "status", "date"),
        "batch",
        "Faculty-created assignments tracked through academic approval status (assignments).",
    ),
    "student_subject_attendance": Source(
        "Student Subjectwise Attendance",
        """
        WITH
        filtered_sessions AS (
            SELECT
                cs.id AS session_id,
                b.id AS batch_id,
                b.name AS batch,
                (gy.start_year::text || '-' || gy.end_year::text) AS cohort,
                ('SEM ' || sem.number::text) AS semester,
                sem.id AS semester_id,
                s.id AS subject_id,
                s.name AS subject,
                cs.scheduled_start
            FROM class_sessions cs
            JOIN subjects s ON s.id = cs.subject_id
            JOIN batch_semesters bs ON bs.id = cs.batch_semester_id
            JOIN year_specialization_semesters yss ON yss.id = bs.year_specialization_semester_id
            JOIN semesters sem ON sem.id = yss.semester_id
            JOIN batches b ON b.id = bs.batch_id
            JOIN year_specializations ys ON ys.id = b.year_specialization_id
            JOIN graduation_years gy ON gy.id = ys.graduation_year_id
            WHERE
                s.name IS NOT NULL
                AND sem.number IS NOT NULL
                AND s.is_considered_for_attendance = TRUE
                AND cs.counts_for_attendance = TRUE
                AND COALESCE(cs.status, '') <> 'cancelled'
                AND (cs.attendance_token IS NOT NULL OR cs.scheduled_end <= (NOW() AT TIME ZONE 'UTC'))
                AND LOWER(TRIM(s.name)) NOT LIKE '%%test%%'
                AND LOWER(TRIM(s.name)) NOT LIKE '%%tests%%'
                AND LOWER(TRIM(s.name)) NOT LIKE 'eval%%'
                AND LOWER(TRIM(b.name)) NOT LIKE '%%internship%%'
                AND (cs.scheduled_start AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata')::date >= %(from_date)s::date
                AND (cs.scheduled_start AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata')::date < %(to_date)s::date + 1
        ),
        active_students AS (
            SELECT
                sb.student_id,
                sb.batch_id,
                TRIM(u.name) AS student_name,
                LOWER(TRIM(u.email)) AS email
            FROM student_batches sb
            JOIN users u ON u.id = sb.student_id
            WHERE
                sb.status = 'active'
                AND u.role_id = '0c6bd1b1-6845-416c-afd9-86a027eade94'
                AND u.email IS NOT NULL
        ),
        guest_counts AS (
            SELECT
                ast.email,
                fs.semester,
                fs.subject,
                COUNT(DISTINCT fs.session_id) AS guest_present
            FROM filtered_sessions fs
            JOIN (
                SELECT DISTINCT ON (session_id, student_id) *
                FROM attendance_records
                ORDER BY session_id, student_id, marked_at
            ) ar
                ON ar.session_id = fs.session_id
                AND LOWER(TRIM(ar.status)) = 'present'
                AND ar.is_guest = TRUE
            JOIN active_students ast ON ast.student_id = ar.student_id
            WHERE fs.batch_id <> ast.batch_id
              AND NOT EXISTS (
                  SELECT 1
                  FROM filtered_sessions own
                  WHERE own.batch_id = ast.batch_id
                    AND own.session_id = fs.session_id
              )
            GROUP BY ast.email, fs.semester, fs.subject
        ),
        base AS (
            SELECT
                md5(ast.student_id::text || ':' || fs.batch_id::text || ':' || fs.semester_id::text || ':' || fs.subject_id::text) AS id,
                ast.student_name,
                ast.email,
                fs.cohort,
                fs.batch,
                fs.semester,
                fs.subject,
                COUNT(DISTINCT fs.session_id) FILTER (WHERE LOWER(TRIM(ar.status)) = 'present') + COALESCE(MAX(gc.guest_present), 0) AS present,
                COUNT(DISTINCT fs.session_id) FILTER (WHERE ar.id IS NULL OR LOWER(TRIM(ar.status)) <> 'present') AS absent,
                COUNT(DISTINCT fs.session_id) AS total_sessions,
                MAX(fs.scheduled_start) AS date,
                fs.batch_id,
                NULL::uuid AS mentor_id,
                fs.semester_id
            FROM filtered_sessions fs
            JOIN active_students ast ON ast.batch_id = fs.batch_id
            LEFT JOIN (
                SELECT DISTINCT ON (session_id, student_id) *
                FROM attendance_records
                ORDER BY session_id, student_id, marked_at
            ) ar ON ar.session_id = fs.session_id AND ar.student_id = ast.student_id
            LEFT JOIN guest_counts gc ON gc.email = ast.email AND gc.semester = fs.semester AND gc.subject = fs.subject
            WHERE NOT (
                fs.semester = 'SEM 3'
                AND ast.email IN (
                    'mouli.p25@medhaviskillsuniversity.edu.in','siddharth.p25@medhaviskillsuniversity.edu.in','anant.p25@medhaviskillsuniversity.edu.in','sarthak.p25@medhaviskillsuniversity.edu.in','khan.p25@medhaviskillsuniversity.edu.in','vijayabaskar.p25@medhaviskillsuniversity.edu.in','ishita.p25@medhaviskillsuniversity.edu.in','tanay.p25@medhaviskillsuniversity.edu.in','sourashis.p25@medhaviskillsuniversity.edu.in','shrey.p25@medhaviskillsuniversity.edu.in','abhiraj.p25@medhaviskillsuniversity.edu.in','padhmashikha.p25@medhaviskillsuniversity.edu.in','ayushrp.p25@medhaviskillsuniversity.edu.in','avni.p25@medhaviskillsuniversity.edu.in','ojas.p25@medhaviskillsuniversity.edu.in','gouri.p25@medhaviskillsuniversity.edu.in','prateek.p25@medhaviskillsuniversity.edu.in','parth.p25@medhaviskillsuniversity.edu.in','agrawalvaradraj.p25@medhaviskillsuniversity.edu.in','garvit.p25@medhaviskillsuniversity.edu.in','sehajdeep.p25@medhaviskillsuniversity.edu.in','kushal.p25@medhaviskillsuniversity.edu.in','gangupam.p25@medhaviskillsuniversity.edu.in','pooja.p25@medhaviskillsuniversity.edu.in','nakshatra.p25@medhaviskillsuniversity.edu.in','abhishekk.p25@medhaviskillsuniversity.edu.in','vaibhav.p25@medhaviskillsuniversity.edu.in','jamal.p25@medhaviskillsuniversity.edu.in','aditya84.p25@medhaviskillsuniversity.edu.in','saransh.p25@medhaviskillsuniversity.edu.in','yash.p25@medhaviskillsuniversity.edu.in','harsh.p25@medhaviskillsuniversity.edu.in','chandra.p25@medhaviskillsuniversity.edu.in','vaishnavi.p25@medhaviskillsuniversity.edu.in','revaa.p25@medhaviskillsuniversity.edu.in','supriya.p25@medhaviskillsuniversity.edu.in','aditya.p25@medhaviskillsuniversity.edu.in','surbhi.p25@medhaviskillsuniversity.edu.in','yatin.p25@medhaviskillsuniversity.edu.in','madhvan.p25@medhaviskillsuniversity.edu.in','pushkar.p25@medhaviskillsuniversity.edu.in','monika.p25@medhaviskillsuniversity.edu.in','kulratan.p25@medhaviskillsuniversity.edu.in','rajdeepm.p25@medhaviskillsuniversity.edu.in','prathamch.p25@medhaviskillsuniversity.edu.in','rehan.p25@medhaviskillsuniversity.edu.in','deepanshu.p25@medhaviskillsuniversity.edu.in','harshs.p25@medhaviskillsuniversity.edu.in','charan.p25@medhaviskillsuniversity.edu.in'
                )
            )
            GROUP BY ast.student_id, ast.student_name, ast.email, fs.cohort, fs.batch_id, fs.batch, fs.semester_id, fs.semester, fs.subject_id, fs.subject
        )
        SELECT
            id, student_name, email, cohort, batch, semester, subject,
            present, absent, total_sessions,
            ROUND(LEAST(100, present * 100.0 / NULLIF(total_sessions, 0)), 2) AS attendance,
            CASE
                WHEN ROUND(LEAST(100, present * 100.0 / NULLIF(total_sessions, 0)), 2) >= 75 THEN '>=75%%'
                WHEN ROUND(LEAST(100, present * 100.0 / NULLIF(total_sessions, 0)), 2) >= 50 THEN '<75%% & >=50%%'
                WHEN ROUND(LEAST(100, present * 100.0 / NULLIF(total_sessions, 0)), 2) >= 30 THEN '<50%% & >=30%%'
                WHEN ROUND(LEAST(100, present * 100.0 / NULLIF(total_sessions, 0)), 2) > 0 THEN '<30%% & >0%%'
                ELSE '=0%%'
            END AS bucket,
            date, batch_id, mentor_id, semester_id
        FROM base
    """,
        ("student_name", "email", "cohort", "batch", "semester", "subject", "present", "absent", "total_sessions", "attendance", "bucket"),
        "student",
        "Subject-wise attendance per active student, including guest attendance and excluding cancelled/test sessions and SEM 3 internship-batch students.",
        date_filter=False,
    ),
    "gov_exemptions": Source(
        "Policy & domain exemptions",
        """
        SELECT e.id,
          e.email,
          lower(split_part(e.email, '@', 2)) AS domain,
          e.created_at AS date,
          NULL::uuid AS batch_id, NULL::uuid AS mentor_id, NULL::uuid AS semester_id
        FROM exempted_emails e
    """,
        ("email", "domain", "date"),
        "institution",
        "Email accounts exempted from standard LMS domain or access policies (exempted_emails).",
    ),
}

for key, kind, title in [
    ("actions", "action", "Action register"),
    ("tasks", "task", "Operational tasks"),
    ("compliance", "compliance", "University compliance register"),
    ("projects", "project", "OJT projects"),
    ("incidents", "incident", "Technology incidents"),
    ("interventions", "intervention", "Student interventions"),
    ("corrections", "correction", "Correction register"),
]:
    SOURCES[key] = Source(
        title,
        f"""
        SELECT w.id,w.kind,w.title,w.description,w.status,w.severity,a.display_name AS owner,
          w.owner_id,w.due_date AS date,w.due_date,w.root_cause,w.evidence,w.source_module,w.source_id,
          w.version,w.created_at,w.updated_at,w.closed_at,w.completed_at,w.function_name,w.category,w.escalation_level,b.name AS batch,w.batch_id,
          NULL::uuid AS mentor_id,NULL::uuid AS semester_id
        FROM mis.work_items w JOIN mis.accounts a ON a.id=w.owner_id LEFT JOIN batches b ON b.id=w.batch_id
        WHERE w.kind='{kind}'
    """,
        ("title", "status", "severity", "owner", "date", "batch"),
        "work",
        "Persisted MIS register. No historical records for this workflow were supplied in the LMS dump. Date filter uses due date; unassigned items appear only in institution-wide scope.",
    )

# Risk remains a query projection; flags do not alter student records or outcomes.

SOURCES["students"] = replace(
    SOURCES["students"],
    sql=risk_projection(SOURCES["students"].sql, SOURCES["attendance"].sql),
    note="Single attendance-based risk rule: below 40% is High Risk, 40% or above is No Risk, and missing attendance is No attendance evidence. Other metrics use the selected period.",
)
