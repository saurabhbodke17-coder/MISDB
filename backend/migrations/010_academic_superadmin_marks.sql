-- Migration 010: Superadmin Marks Upload and Academic Iteration Management
-- Stored strictly in MIS application database, NEVER modifying the source LMS database.

-- 1. Update role check constraint to include 'superadmin'
ALTER TABLE mis.accounts DROP CONSTRAINT IF EXISTS accounts_role_check;
ALTER TABLE mis.accounts ADD CONSTRAINT accounts_role_check CHECK (role IN ('superadmin', 'admin', 'operator', 'viewer'));

-- 2. Custom/manual Subject Catalog (bridges with DB team's warehouse subjects)
CREATE TABLE IF NOT EXISTS mis.subject_catalog (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_name VARCHAR(255) NOT NULL,
    canonical_key VARCHAR(255) NOT NULL,
    cohort VARCHAR(50),
    semester VARCHAR(50),
    source VARCHAR(50) NOT NULL DEFAULT 'custom' CHECK (source IN ('custom', 'db_team', 'reconciled')),
    created_by UUID REFERENCES mis.accounts(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (canonical_key, cohort, semester)
);
CREATE INDEX IF NOT EXISTS idx_subject_catalog_key ON mis.subject_catalog(canonical_key);

-- 3. Assessment Batches (iterations such as Eval 1, Eval 2, Viva 1)
CREATE TABLE IF NOT EXISTS mis.assessment_batches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_name VARCHAR(255) NOT NULL,
    cohort VARCHAR(50) NOT NULL,
    semester VARCHAR(50) NOT NULL,
    batch VARCHAR(100) NOT NULL,
    exam_type VARCHAR(100) NOT NULL,
    exam_count VARCHAR(100) NOT NULL,
    maximum_marks NUMERIC NOT NULL DEFAULT 100,
    exam_date DATE NOT NULL DEFAULT CURRENT_DATE,
    file_name VARCHAR(255),
    record_count INTEGER NOT NULL DEFAULT 0,
    uploaded_by UUID NOT NULL REFERENCES mis.accounts(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ NULL
);
CREATE INDEX IF NOT EXISTS idx_assessment_batches_sub ON mis.assessment_batches(subject_name, cohort, deleted_at);
CREATE INDEX IF NOT EXISTS idx_assessment_batches_iter ON mis.assessment_batches(exam_type, exam_count, deleted_at);

-- 4. Individual Student Academic Marks Records
CREATE TABLE IF NOT EXISTS mis.academic_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id UUID NOT NULL REFERENCES mis.assessment_batches(id) ON DELETE CASCADE,
    student_name VARCHAR(255) NOT NULL,
    email VARCHAR(255) NOT NULL,
    roll_number VARCHAR(100),
    marks_scored NUMERIC NOT NULL,
    maximum_marks NUMERIC NOT NULL,
    attendance VARCHAR(20) NOT NULL DEFAULT '1',
    feedback TEXT,
    viva_criteria JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ NULL
);
CREATE INDEX IF NOT EXISTS idx_academic_records_batch ON mis.academic_records(batch_id, deleted_at);
CREATE INDEX IF NOT EXISTS idx_academic_records_email ON mis.academic_records(email, deleted_at);

