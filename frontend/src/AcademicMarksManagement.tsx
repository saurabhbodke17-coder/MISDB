import React, { useState, useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as XLSX from 'xlsx';
import {
  Upload,
  Download,
  Trash2,
  X,
  FileSpreadsheet,
  AlertCircle,
  CheckCircle2,
  RefreshCw,
  Plus,
  Layers,
  Sparkles,
} from 'lucide-react';
import { api } from './api';

export interface CatalogSubject {
  subject_name: string;
  canonical_key: string;
  source: 'warehouse' | 'custom';
  cohort: string;
  semester: string;
}

export interface CohortBatchesResponse {
  cohorts: string[];
  semesters: string[];
  batches_by_cohort: Record<string, string[]>;
}

export interface IterationOptionsResponse {
  existing_iterations: string[];
  next_suggested: string;
}

export interface ManagedBatch {
  id: string;
  subject_name: string;
  cohort: string;
  semester: string;
  batch: string;
  exam_type: string;
  exam_count: string;
  maximum_marks: number;
  exam_date: string | null;
  file_name: string;
  record_count: number;
  created_at: string | null;
  uploaded_by_name: string;
}

export interface ParsedStudentRow {
  student_name: string;
  email: string;
  roll_number?: string;
  marks_scored: number;
  maximum_marks?: number;
  attendance?: string;
  remarks?: string;
  viva_criteria?: {
    technical_understanding?: number;
    problem_solving?: number;
    communication?: number;
    progress_tracking?: number;
  };
}

// Robust CSV Line Parser
function parseCSV(text: string): { headers: string[]; rows: string[][] } {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length === 0) return { headers: [], rows: [] };

  const parseLine = (line: string): string[] => {
    const values: string[] = [];
    let current = '';
    let inQuotes = false;
    for (let i = 0; i < line.length; i++) {
      const char = line[i];
      if (char === '"') {
        if (inQuotes && line[i + 1] === '"') {
          current += '"';
          i++;
        } else {
          inQuotes = !inQuotes;
        }
      } else if (char === ',' && !inQuotes) {
        values.push(current.trim());
        current = '';
      } else {
        current += char;
      }
    }
    values.push(current.trim());
    return values;
  };

  const headers = parseLine(lines[0]).map((h) => h.toLowerCase().replace(/[^a-z0-9_]/g, '_'));
  const rows = lines.slice(1).map(parseLine);
  return { headers, rows };
}

// Generic Normalizer for tabular rows from CSV, Excel (XLSX), or Apple Numbers
function normalizeSpreadsheetRows(
  rawRows: any[][],
  defaultMaxMarks: number
): { records: ParsedStudentRow[]; errors: string[] } {
  let headerIdx = -1;
  for (let i = 0; i < Math.min(rawRows.length, 25); i++) {
    const rowStr = (rawRows[i] || []).map((c) => String(c ?? '').toLowerCase()).join(' ');
    if (
      (rowStr.includes('name') || rowStr.includes('student')) &&
      (rowStr.includes('email') || rowStr.includes('mail'))
    ) {
      headerIdx = i;
      break;
    }
  }

  if (headerIdx === -1) {
    return {
      records: [],
      errors: ["Could not identify header row. Ensure columns include 'student_name', 'email', and 'marks_scored'."],
    };
  }

  const headers = rawRows[headerIdx].map((c) =>
    String(c ?? '')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_]/g, '_')
  );

  const nameIdx = headers.findIndex((h) => h.includes('name') || h === 'student');
  const emailIdx = headers.findIndex((h) => h.includes('email') || h.includes('mail'));
  const marksIdx = headers.findIndex((h) => h.includes('marks') || h.includes('score') || h.includes('obtained'));
  const rollIdx = headers.findIndex((h) => h.includes('roll') || h.includes('reg') || h === 'id');
  const maxMarksIdx = headers.findIndex((h) => h.includes('max') || h.includes('maximum') || h.includes('total'));
  const attIdx = headers.findIndex((h) => h.includes('att') || h.includes('present') || h.includes('status'));
  const remarksIdx = headers.findIndex((h) => h.includes('remark') || h.includes('feedback') || h.includes('comment'));

  const techIdx = headers.findIndex((h) => h.includes('tech'));
  const psIdx = headers.findIndex((h) => h.includes('prob') || h.includes('dsa'));
  const commIdx = headers.findIndex((h) => h.includes('comm'));
  const progIdx = headers.findIndex((h) => h.includes('prog') || h.includes('track'));

  if (nameIdx === -1 || emailIdx === -1 || marksIdx === -1) {
    return {
      records: [],
      errors: [
        `Required headers missing. Needed: student_name, email, marks_scored. Found: ${headers.filter(Boolean).join(', ')}`,
      ],
    };
  }

  const records: ParsedStudentRow[] = [];
  const errors: string[] = [];

  for (let i = headerIdx + 1; i < rawRows.length; i++) {
    const row = rawRows[i];
    if (!row || !row.some((c) => c !== null && c !== undefined && String(c).trim() !== '')) continue;

    const rowNum = i + 1;
    const sName = String(row[nameIdx] ?? '').trim();
    const sEmail = String(row[emailIdx] ?? '').trim();

    if (!sName && !sEmail) continue;

    if (!sName) {
      errors.push(`Row ${rowNum}: Student name is missing.`);
      continue;
    }
    if (!sEmail || !sEmail.includes('@')) {
      errors.push(`Row ${rowNum} (${sName}): Valid email address is required.`);
      continue;
    }

    const rawMarks = row[marksIdx];
    if (rawMarks === null || rawMarks === undefined || String(rawMarks).trim() === '') {
      errors.push(`Row ${rowNum} (${sName}): Marks value is missing or empty.`);
      continue;
    }

    const marksVal = Number(String(rawMarks).replace('%', '').trim());
    if (isNaN(marksVal)) {
      errors.push(`Row ${rowNum} (${sName}): Marks '${rawMarks}' must be a valid number.`);
      continue;
    }

    let maxVal = defaultMaxMarks;
    if (maxMarksIdx !== -1 && row[maxMarksIdx] !== null && row[maxMarksIdx] !== undefined) {
      const parsedMax = Number(String(row[maxMarksIdx]).trim());
      if (!isNaN(parsedMax) && parsedMax > 0) maxVal = parsedMax;
    }

    if (marksVal < 0 || marksVal > maxVal) {
      errors.push(
        `Row ${rowNum} (${sName}): Marks (${marksVal}) cannot exceed maximum marks (${maxVal}) or be negative.`
      );
      continue;
    }

    const rawAtt = String(row[attIdx] ?? '').trim().toLowerCase();
    const attendance =
      ['1', '1.0', 'true', 'present', 'p', 'yes', 'y'].includes(rawAtt) || rawAtt === '' ? '1' : '0';

    const rec: ParsedStudentRow = {
      student_name: sName,
      email: sEmail.toLowerCase(),
      roll_number: rollIdx !== -1 && row[rollIdx] ? String(row[rollIdx]).trim() : undefined,
      marks_scored: marksVal,
      maximum_marks: maxVal,
      attendance,
      remarks: remarksIdx !== -1 && row[remarksIdx] ? String(row[remarksIdx]).trim() : undefined,
    };

    if (techIdx !== -1 || psIdx !== -1 || commIdx !== -1 || progIdx !== -1) {
      rec.viva_criteria = {
        technical_understanding: techIdx !== -1 && !isNaN(Number(row[techIdx])) ? Number(row[techIdx]) : undefined,
        problem_solving: psIdx !== -1 && !isNaN(Number(row[psIdx])) ? Number(row[psIdx]) : undefined,
        communication: commIdx !== -1 && !isNaN(Number(row[commIdx])) ? Number(row[commIdx]) : undefined,
        progress_tracking: progIdx !== -1 && !isNaN(Number(row[progIdx])) ? Number(row[progIdx]) : undefined,
      };
    }

    records.push(rec);
  }

  return { records, errors };
}

/* =========================================================================
   1. UPLOAD MARKS MODAL
   ========================================================================= */
interface UploadMarksModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
  setToast?: (msg: string) => void;
}

export function UploadMarksModal({ isOpen, onClose, onSuccess, setToast }: UploadMarksModalProps) {
  const queryClient = useQueryClient();
  // Form fields
  const [selectedSubject, setSelectedSubject] = useState<string>('');
  const [isCustomSubject, setIsCustomSubject] = useState<boolean>(false);
  const [customSubjectName, setCustomSubjectName] = useState<string>('');
  const [isSavingSubject, setIsSavingSubject] = useState<boolean>(false);
  const [subjectSaveMsg, setSubjectSaveMsg] = useState<string | null>(null);
  const [cohort, setCohort] = useState<string>('2024');
  const [semester, setSemester] = useState<string>('SEM 2');
  const [batch, setBatch] = useState<string>('');
  const [examType, setExamType] = useState<string>('Weekly Evaluation');
  const [examCount, setExamCount] = useState<string>('Eval 1');
  const [maximumMarks, setMaximumMarks] = useState<number>(100);
  const [examDate, setExamDate] = useState<string>(() => new Date().toISOString().split('T')[0]);
  const [overwrite, setOverwrite] = useState<boolean>(false);

  // File & records state
  const [fileName, setFileName] = useState<string>('');
  const [detectedFormat, setDetectedFormat] = useState<string>('');
  const [isParsingFile, setIsParsingFile] = useState<boolean>(false);
  const [parsedRecords, setParsedRecords] = useState<ParsedStudentRow[]>([]);
  const [validationErrors, setValidationErrors] = useState<string[]>([]);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [conflictWarning, setConflictWarning] = useState<string | null>(null);

  // 1. Fetch catalog subjects
  const subjectsQuery = useQuery<{ subjects: CatalogSubject[] }>({
    queryKey: ['catalog-subjects'],
    queryFn: () => api<{ subjects: CatalogSubject[] }>('/academic/catalog-subjects'),
    enabled: isOpen,
    staleTime: 60000,
  });

  // 2. Fetch cohort batches
  const cohortBatchesQuery = useQuery<CohortBatchesResponse>({
    queryKey: ['cohort-batches'],
    queryFn: () => api<CohortBatchesResponse>('/academic/cohort-batches'),
    enabled: isOpen,
    staleTime: 60000,
  });

  // Set default subject once loaded
  useEffect(() => {
    if (subjectsQuery.data?.subjects && subjectsQuery.data.subjects.length > 0 && !selectedSubject && !isCustomSubject) {
      setSelectedSubject(subjectsQuery.data.subjects[0].subject_name);
    }
  }, [subjectsQuery.data, selectedSubject, isCustomSubject]);

  // Set default batch when cohort changes
  useEffect(() => {
    if (cohortBatchesQuery.data?.batches_by_cohort) {
      const batches = cohortBatchesQuery.data.batches_by_cohort[cohort] || [];
      if (batches.length > 0 && !batches.includes(batch)) {
        setBatch(batches[0]);
      }
    }
  }, [cohort, cohortBatchesQuery.data, batch]);

  const activeSubjectName = isCustomSubject ? customSubjectName.trim() : selectedSubject;

  // 3. Fetch iteration suggestion whenever subject, cohort, batch, or examType changes
  const iterationQuery = useQuery<IterationOptionsResponse>({
    queryKey: ['iteration-options', activeSubjectName, cohort, batch, examType],
    queryFn: () => {
      const p = new URLSearchParams({
        subject_name: activeSubjectName || 'General',
        cohort,
        batch: batch || '',
        exam_type: examType,
      });
      return api<IterationOptionsResponse>(`/academic/iteration-options?${p.toString()}`);
    },
    enabled: isOpen && !!activeSubjectName,
    staleTime: 10000,
  });

  // Auto-fill suggested iteration when suggestion changes
  useEffect(() => {
    if (iterationQuery.data?.next_suggested) {
      setExamCount(iterationQuery.data.next_suggested);
    }
  }, [iterationQuery.data?.next_suggested]);

  // Handle file selection and parsing (Apple Numbers, XLSX, CSV)
  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setConflictWarning(null);
    setIsParsingFile(true);
    setValidationErrors([]);
    setParsedRecords([]);

    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();

    // 1. Apple Numbers format (.numbers)
    if (ext === '.numbers') {
      setDetectedFormat('Apple Numbers (.numbers)');
      try {
        const formData = new FormData();
        formData.append('file', file);
        formData.append('max_marks', String(maximumMarks));
        const res = await fetch('/api/academic/parse-file', {
          method: 'POST',
          headers: { 'X-Requested-With': 'PolarisMIS' },
          body: formData,
        });
        const data = await res.json();
        if (!res.ok) {
          setValidationErrors([data.detail || 'Failed to parse Apple Numbers file.']);
        } else {
          setParsedRecords(data.records || []);
          setValidationErrors(data.errors || []);
        }
      } catch (err: any) {
        setValidationErrors([err.message || 'Error processing Apple Numbers file.']);
      } finally {
        setIsParsingFile(false);
      }
      return;
    }

    // 2. Microsoft Excel format (.xlsx, .xls, .xlsm)
    if (['.xlsx', '.xls', '.xlsm'].includes(ext)) {
      setDetectedFormat('Microsoft Excel (.xlsx)');
      try {
        const buffer = await file.arrayBuffer();
        const wb = XLSX.read(buffer, { type: 'array' });
        const sheetName = wb.SheetNames[0];
        const ws = wb.Sheets[sheetName];
        const rawRows = XLSX.utils.sheet_to_json<any[]>(ws, { header: 1 });
        const { records, errors } = normalizeSpreadsheetRows(rawRows, maximumMarks);
        setParsedRecords(records);
        setValidationErrors(errors);
      } catch (err: any) {
        // Fallback to server parse
        try {
          const formData = new FormData();
          formData.append('file', file);
          formData.append('max_marks', String(maximumMarks));
          const res = await fetch('/api/academic/parse-file', {
            method: 'POST',
            headers: { 'X-Requested-With': 'PolarisMIS' },
            body: formData,
          });
          const data = await res.json();
          setParsedRecords(data.records || []);
          setValidationErrors(data.errors || []);
        } catch (fallbackErr: any) {
          setValidationErrors([`Failed to parse Excel file: ${err?.message || fallbackErr?.message}`]);
        }
      } finally {
        setIsParsingFile(false);
      }
      return;
    }

    // 3. Comma-Separated Values (.csv)
    setDetectedFormat('CSV (.csv)');
    try {
      const text = await file.text();
      const { headers, rows } = parseCSV(text);
      const rawRows = [headers, ...rows];
      const { records, errors } = normalizeSpreadsheetRows(rawRows, maximumMarks);
      setParsedRecords(records);
      setValidationErrors(errors);
    } catch (err: any) {
      setValidationErrors([`Failed to parse CSV file: ${err?.message || 'Invalid format'}`]);
    } finally {
      setIsParsingFile(false);
    }
  };

  // Download pre-filled template (Excel .xlsx or CSV)
  const handleDownloadTemplate = (format: 'xlsx' | 'csv' = 'xlsx') => {
    const p = new URLSearchParams({
      cohort,
      batch: batch || 'General',
      exam_type: examType,
      exam_count: examCount,
      max_marks: String(maximumMarks),
      format,
    });
    window.location.href = `/api/academic/template-csv?${p.toString()}`;
  };

  // Submit Marks Upload
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeSubjectName) {
      setValidationErrors(['Please select or enter a subject name.']);
      return;
    }
    if (parsedRecords.length === 0) {
      setValidationErrors(['Please upload a CSV file containing at least 1 valid student record.']);
      return;
    }

    setIsSubmitting(true);
    setConflictWarning(null);

    try {
      const payload = {
        subject_name: activeSubjectName,
        cohort,
        semester,
        batch: batch || `${cohort} A`,
        exam_type: examType,
        exam_count: examCount,
        maximum_marks: maximumMarks,
        exam_date: examDate,
        file_name: fileName,
        overwrite,
        records: parsedRecords,
      };

      const res = await fetch('/api/academic/upload-marks', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'PolarisMIS',
        },
        body: JSON.stringify(payload),
      });

      if (res.status === 409) {
        const data = await res.json();
        setConflictWarning(data.detail || 'Assessment iteration already exists.');
        setIsSubmitting(false);
        return;
      }

      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `Upload failed with HTTP ${res.status}`);
      }

      const result = await res.json();
      setToast?.(`Successfully ingested ${result.record_count} student marks for ${result.subject_name} (${result.exam_count})!`);
      onSuccess();
      onClose();
    } catch (err: any) {
      setValidationErrors([err.message || 'An unexpected error occurred during marks ingestion.']);
    } finally {
      setIsSubmitting(false);
    }
  };

  if (!isOpen) return null;

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.65)',
        backdropFilter: 'blur(3px)',
        zIndex: 1050,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '20px',
        overflowY: 'auto',
      }}
      onClick={onClose}
    >
      <div
        style={{
          background: 'var(--surface)',
          border: '1px solid var(--line)',
          borderRadius: '10px',
          maxWidth: '720px',
          width: '100%',
          maxHeight: '92vh',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '0 20px 48px rgba(0,0,0,0.4)',
          overflow: 'hidden',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid var(--line)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            background: 'rgba(36, 87, 214, 0.04)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div
              style={{
                width: '32px',
                height: '32px',
                borderRadius: '8px',
                background: 'rgba(37, 99, 235, 0.15)',
                color: 'var(--accent)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <Upload size={18} />
            </div>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <h3 style={{ margin: 0, fontSize: '15px', fontWeight: 700, color: 'var(--ink)' }}>
                  Upload Student Assessment Marks
                </h3>
                <span
                  style={{
                    fontSize: '10px',
                    fontWeight: 700,
                    textTransform: 'uppercase',
                    letterSpacing: '0.04em',
                    padding: '2px 6px',
                    borderRadius: '4px',
                    background: '#8b5cf6',
                    color: '#fff',
                  }}
                >
                  Superadmin
                </span>
              </div>
              <p style={{ margin: '2px 0 0', fontSize: '12px', color: 'var(--secondary)' }}>
                Ingests weekly evaluations, oral vivas, or term marks directly into local application database.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--secondary)',
              cursor: 'pointer',
              padding: '6px',
              borderRadius: '4px',
            }}
          >
            <X size={18} />
          </button>
        </div>

        {/* Modal Body */}
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', flex: 1, overflowY: 'auto' }}>
          <div style={{ padding: '20px', display: 'flex', flexDirection: 'column', gap: '18px', overflowY: 'auto' }}>
            {/* Step 1: Metadata Configuration */}
            <div>
              <div style={{ fontSize: '11px', fontWeight: 700, textTransform: 'uppercase', color: 'var(--muted)', marginBottom: '10px', letterSpacing: '0.05em' }}>
                1. Assessment Metadata & Scope
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '12px' }}>
                {/* Subject Selector */}
                <div style={{ gridColumn: 'span 2', minWidth: 0 }}>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Subject Name <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  {!isCustomSubject ? (
                    <div style={{ display: 'flex', gap: '8px', minWidth: 0, alignItems: 'center' }}>
                      <select
                        value={selectedSubject}
                        onChange={(e) => setSelectedSubject(e.target.value)}
                        style={{
                          flex: 1,
                          minWidth: 0,
                          width: '100%',
                          padding: '8px 10px',
                          background: 'var(--surface2)',
                          border: '1px solid var(--line)',
                          borderRadius: '6px',
                          fontSize: '12px',
                          color: 'var(--ink)',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {(subjectsQuery.data?.subjects || []).map((s, idx) => (
                          <option key={idx} value={s.subject_name}>
                            {s.subject_name} ({s.semester || 'All Sem'} · {s.cohort || 'All Cohorts'} · {s.source})
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={() => {
                          setIsCustomSubject(true);
                          setCustomSubjectName('');
                        }}
                        style={{
                          flexShrink: 0,
                          padding: '8px 12px',
                          background: 'var(--surface2)',
                          border: '1px solid var(--line)',
                          borderRadius: '6px',
                          fontSize: '11px',
                          fontWeight: 600,
                          color: 'var(--accent)',
                          cursor: 'pointer',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '4px',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        <Plus size={13} /> Add Custom Subject
                      </button>
                    </div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                      <div style={{ display: 'flex', gap: '8px' }}>
                        <input
                          type="text"
                          placeholder="e.g. Distributed Systems & Cloud Computing - Sem 3"
                          value={customSubjectName}
                          onChange={(e) => {
                            setCustomSubjectName(e.target.value);
                            setSubjectSaveMsg(null);
                          }}
                          required
                          style={{
                            flex: 1,
                            padding: '8px 10px',
                            background: 'var(--surface2)',
                            border: '1px solid var(--accent)',
                            borderRadius: '6px',
                            fontSize: '12px',
                            color: 'var(--ink)',
                          }}
                        />
                        <button
                          type="button"
                          disabled={isSavingSubject || customSubjectName.trim().length < 2}
                          onClick={async () => {
                            const name = customSubjectName.trim();
                            if (name.length < 2) return;
                            setIsSavingSubject(true);
                            setSubjectSaveMsg(null);
                            try {
                              const res = await api<{ status: string; subject: CatalogSubject }>('/academic/subjects', {
                                method: 'POST',
                                body: JSON.stringify({ subject_name: name, cohort, semester }),
                              });
                              await queryClient.invalidateQueries({ queryKey: ['catalog-subjects'] });
                              await queryClient.invalidateQueries({ queryKey: ['academic-performance'] });
                              setSelectedSubject(res.subject.subject_name);
                              setIsCustomSubject(false);
                              setCustomSubjectName('');
                              const msg = res.status === 'exists'
                                ? `Subject "${res.subject.subject_name}" is already in the catalog.`
                                : `Created subject "${res.subject.subject_name}" in DB.`;
                              setSubjectSaveMsg(msg);
                              if (setToast) setToast(msg);
                            } catch (err: any) {
                              setSubjectSaveMsg(err?.message || 'Failed to create subject');
                            } finally {
                              setIsSavingSubject(false);
                            }
                          }}
                          style={{
                            padding: '8px 12px',
                            background: 'var(--accent)',
                            border: 'none',
                            borderRadius: '6px',
                            fontSize: '11px',
                            fontWeight: 600,
                            color: '#fff',
                            cursor: isSavingSubject || customSubjectName.trim().length < 2 ? 'not-allowed' : 'pointer',
                            opacity: isSavingSubject || customSubjectName.trim().length < 2 ? 0.6 : 1,
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {isSavingSubject ? 'Saving…' : 'Save Subject to DB'}
                        </button>
                        <button
                          type="button"
                          onClick={() => setIsCustomSubject(false)}
                          style={{
                            padding: '8px 12px',
                            background: 'var(--surface2)',
                            border: '1px solid var(--line)',
                            borderRadius: '6px',
                            fontSize: '11px',
                            color: 'var(--secondary)',
                            cursor: 'pointer',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          Choose Existing
                        </button>
                      </div>
                      <span style={{ fontSize: '11px', color: 'var(--muted)' }}>
                        Creates the subject in our MIS database using the Cohort &amp; Semester selected below, then loads it into the subject list.
                      </span>
                    </div>
                  )}
                  {subjectSaveMsg && !isCustomSubject && (
                    <div style={{ marginTop: '6px', fontSize: '11px', color: '#10b981', display: 'flex', alignItems: 'center', gap: '4px' }}>
                      <CheckCircle2 size={12} /> {subjectSaveMsg}
                    </div>
                  )}
                </div>

                {/* Cohort Year */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Cohort Year <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <select
                    value={cohort}
                    onChange={(e) => setCohort(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                    }}
                  >
                    {(cohortBatchesQuery.data?.cohorts || ['2024', '2025', '2026']).map((c, idx) => (
                      <option key={idx} value={c}>
                        Cohort {c}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Semester */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Semester <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <select
                    value={semester}
                    onChange={(e) => setSemester(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                    }}
                  >
                    {(cohortBatchesQuery.data?.semesters || ['SEM 1', 'SEM 2', 'SEM 3', 'SEM 4', 'SEM 5', 'SEM 6', 'SEM 7', 'SEM 8']).map((s, idx) => (
                      <option key={idx} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Batch Section */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Batch Section <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <select
                    value={batch}
                    onChange={(e) => setBatch(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                    }}
                  >
                    {(cohortBatchesQuery.data?.batches_by_cohort?.[cohort] || [`${cohort} A`]).map((b, idx) => (
                      <option key={idx} value={b}>
                        {b}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Assessment Type */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Assessment Type <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <select
                    value={examType}
                    onChange={(e) => setExamType(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                    }}
                  >
                    <option value="Weekly Evaluation">Weekly Evaluation (Internal)</option>
                    <option value="Viva Voce">Viva Voce (Oral Exam)</option>
                    <option value="Mid-Sem">Mid-Sem Examination</option>
                    <option value="End-Sem">End-Sem Examination</option>
                  </select>
                </div>

                {/* Assessment Iteration with Suggestion */}
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '5px' }}>
                    <label style={{ fontSize: '12px', fontWeight: 600, color: 'var(--ink)' }}>
                      Iteration / Exam Count <span style={{ color: '#ef4444' }}>*</span>
                    </label>
                    {iterationQuery.data?.next_suggested && iterationQuery.data.next_suggested !== examCount && (
                      <button
                        type="button"
                        onClick={() => setExamCount(iterationQuery.data.next_suggested)}
                        style={{
                          background: 'transparent',
                          border: 'none',
                          color: '#38bdf8',
                          fontSize: '10px',
                          fontWeight: 600,
                          cursor: 'pointer',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '3px',
                          padding: 0,
                        }}
                      >
                        <Sparkles size={11} /> Use {iterationQuery.data.next_suggested}
                      </button>
                    )}
                  </div>
                  <input
                    type="text"
                    placeholder="e.g. Eval 4, Viva 3, Mid-Sem"
                    value={examCount}
                    onChange={(e) => setExamCount(e.target.value)}
                    required
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                      boxSizing: 'border-box',
                    }}
                  />
                  {iterationQuery.data?.existing_iterations && iterationQuery.data.existing_iterations.length > 0 && (
                    <div style={{ marginTop: '4px', fontSize: '10px', color: 'var(--muted)' }}>
                      Existing in DB: {iterationQuery.data.existing_iterations.join(', ')}
                    </div>
                  )}
                </div>

                {/* Maximum Marks */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Maximum Marks <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="1000"
                    value={maximumMarks}
                    onChange={(e) => setMaximumMarks(Number(e.target.value))}
                    required
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                      boxSizing: 'border-box',
                    }}
                  />
                </div>

                {/* Exam Date */}
                <div>
                  <label style={{ display: 'block', fontSize: '12px', fontWeight: 600, color: 'var(--ink)', marginBottom: '5px' }}>
                    Assessment Date <span style={{ color: '#ef4444' }}>*</span>
                  </label>
                  <input
                    type="date"
                    value={examDate}
                    onChange={(e) => setExamDate(e.target.value)}
                    required
                    style={{
                      width: '100%',
                      padding: '8px 10px',
                      background: 'var(--surface2)',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      color: 'var(--ink)',
                      boxSizing: 'border-box',
                    }}
                  />
                </div>
              </div>
            </div>

            {/* Template Download Utility Banner */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '12px 14px',
                background: 'rgba(36, 87, 214, 0.08)',
                border: '1px dashed rgba(36, 87, 214, 0.3)',
                borderRadius: '8px',
                flexWrap: 'wrap',
                gap: '10px',
              }}
            >
              <div>
                <div style={{ fontSize: '12px', fontWeight: 600, color: 'var(--ink)' }}>
                  Download Pre-filled Student Template
                </div>
                <div style={{ fontSize: '11px', color: 'var(--secondary)' }}>
                  Pre-populates student names and institutional emails enrolled in <strong>{batch || `${cohort} A`}</strong> so you only enter marks.
                </div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                <button
                  type="button"
                  onClick={() => handleDownloadTemplate('xlsx')}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                    padding: '6px 12px',
                    background: 'var(--surface)',
                    border: '1px solid var(--line)',
                    borderRadius: '6px',
                    fontSize: '11px',
                    fontWeight: 600,
                    color: 'var(--accent)',
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                  title="Download template for Excel and Apple Numbers (.xlsx)"
                >
                  <FileSpreadsheet size={13} /> Template (.xlsx / Numbers)
                </button>
                <button
                  type="button"
                  onClick={() => handleDownloadTemplate('csv')}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                    padding: '6px 12px',
                    background: 'var(--surface)',
                    border: '1px solid var(--line)',
                    borderRadius: '6px',
                    fontSize: '11px',
                    fontWeight: 600,
                    color: 'var(--ink)',
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                  title="Download standard comma-separated values template (.csv)"
                >
                  <Download size={13} /> Template (.csv)
                </button>
              </div>
            </div>

            {/* Step 2: File Upload & Validation Preview */}
            <div>
              <div style={{ fontSize: '11px', fontWeight: 700, textTransform: 'uppercase', color: 'var(--muted)', marginBottom: '10px', letterSpacing: '0.05em' }}>
                2. Upload & Validate Assessment Spreadsheet
              </div>

              {/* Dropzone container */}
              <div
                style={{
                  border: '2px dashed var(--line)',
                  borderRadius: '8px',
                  padding: '20px',
                  textAlign: 'center',
                  background: 'var(--surface2)',
                  position: 'relative',
                  cursor: isParsingFile ? 'wait' : 'pointer',
                }}
              >
                <input
                  type="file"
                  accept=".csv, .xlsx, .xls, .xlsm, .numbers, text/csv, application/vnd.openxmlformats-officedocument.spreadsheetml.sheet, application/vnd.ms-excel, application/vnd.apple.numbers"
                  onChange={handleFileChange}
                  disabled={isParsingFile}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    opacity: 0,
                    cursor: isParsingFile ? 'wait' : 'pointer',
                    width: '100%',
                    height: '100%',
                  }}
                />
                <FileSpreadsheet size={28} style={{ color: 'var(--accent)', margin: '0 auto 8px' }} />
                <div style={{ fontSize: '13px', fontWeight: 600, color: 'var(--ink)', marginBottom: '2px' }}>
                  {isParsingFile ? (
                    `Reading and parsing ${detectedFormat || 'spreadsheet'} file...`
                  ) : fileName ? (
                    fileName
                  ) : (
                    'Choose Apple Numbers (.numbers), Excel (.xlsx), or CSV file or drag & drop here'
                  )}
                </div>
                <div style={{ fontSize: '11px', color: 'var(--secondary)' }}>
                  Accepted formats: Apple Numbers (.numbers), Microsoft Excel (.xlsx, .xls), CSV (.csv)
                </div>
              </div>

              {/* Conflict Warning Alert */}
              {conflictWarning && (
                <div
                  style={{
                    marginTop: '12px',
                    padding: '10px 14px',
                    background: 'rgba(245, 158, 11, 0.1)',
                    border: '1px solid rgba(245, 158, 11, 0.3)',
                    borderRadius: '6px',
                    fontSize: '12px',
                    color: '#d97706',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '10px',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <AlertCircle size={16} />
                    <span>{conflictWarning}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setOverwrite(true)}
                    style={{
                      background: '#d97706',
                      color: '#fff',
                      border: 'none',
                      borderRadius: '4px',
                      padding: '4px 10px',
                      fontSize: '11px',
                      fontWeight: 600,
                      cursor: 'pointer',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    Enable Overwrite
                  </button>
                </div>
              )}

              {/* Validation Feedback & Preview */}
              {validationErrors.length > 0 && (
                <div
                  style={{
                    marginTop: '12px',
                    padding: '10px 14px',
                    background: 'rgba(239, 68, 68, 0.1)',
                    border: '1px solid rgba(239, 68, 68, 0.3)',
                    borderRadius: '6px',
                    fontSize: '12px',
                    color: '#ef4444',
                  }}
                >
                  <div style={{ fontWeight: 600, marginBottom: '4px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <AlertCircle size={14} /> Validation Issues Found ({validationErrors.length}):
                  </div>
                  <ul style={{ margin: 0, paddingLeft: '18px', maxHeight: '120px', overflowY: 'auto' }}>
                    {validationErrors.map((err, idx) => (
                      <li key={idx}>{err}</li>
                    ))}
                  </ul>
                </div>
              )}

              {parsedRecords.length > 0 && validationErrors.length === 0 && (
                <div style={{ marginTop: '14px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '8px', flexWrap: 'wrap', gap: '8px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <span style={{ fontSize: '12px', color: '#10b981', fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                        <CheckCircle2 size={14} /> {parsedRecords.length} student records ready to ingest
                      </span>
                      {detectedFormat && (
                        <span style={{ background: 'rgba(36, 87, 214, 0.15)', color: 'var(--accent)', border: '1px solid rgba(36, 87, 214, 0.3)', padding: '2px 8px', borderRadius: '4px', fontSize: '10px', fontWeight: 700 }}>
                          {detectedFormat}
                        </span>
                      )}
                    </div>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '11px', color: 'var(--secondary)', cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={overwrite}
                        onChange={(e) => setOverwrite(e.target.checked)}
                      />
                      Overwrite if iteration already exists
                    </label>
                  </div>

                  {/* Preview Table */}
                  <div
                    style={{
                      maxHeight: '160px',
                      overflowY: 'auto',
                      border: '1px solid var(--line)',
                      borderRadius: '6px',
                      background: 'var(--surface)',
                    }}
                  >
                    <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '11px', textAlign: 'left' }}>
                      <thead>
                        <tr style={{ background: 'var(--surface2)', borderBottom: '1px solid var(--line)' }}>
                          <th style={{ padding: '6px 10px', color: 'var(--secondary)' }}>Student Name</th>
                          <th style={{ padding: '6px 10px', color: 'var(--secondary)' }}>Email</th>
                          <th style={{ padding: '6px 10px', color: 'var(--secondary)' }}>Marks Scored</th>
                          <th style={{ padding: '6px 10px', color: 'var(--secondary)' }}>Attendance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {parsedRecords.slice(0, 5).map((r, idx) => (
                          <tr key={idx} style={{ borderBottom: '1px solid var(--line)' }}>
                            <td style={{ padding: '6px 10px', fontWeight: 600, color: 'var(--ink)' }}>{r.student_name}</td>
                            <td style={{ padding: '6px 10px', color: 'var(--secondary)' }}>{r.email}</td>
                            <td style={{ padding: '6px 10px', fontWeight: 600, color: 'var(--accent)' }}>
                              {r.marks_scored} / {r.maximum_marks || maximumMarks}
                            </td>
                            <td style={{ padding: '6px 10px', color: r.attendance === '1' ? '#10b981' : '#ef4444' }}>
                              {r.attendance === '1' ? 'Present' : 'Absent'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {parsedRecords.length > 5 && (
                    <div style={{ fontSize: '10px', color: 'var(--muted)', marginTop: '4px', textAlign: 'right' }}>
                      Showing preview of top 5 of {parsedRecords.length} records.
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Modal Footer */}
          <div
            style={{
              padding: '14px 20px',
              borderTop: '1px solid var(--line)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'flex-end',
              gap: '10px',
              background: 'var(--surface)',
            }}
          >
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              style={{
                padding: '8px 16px',
                background: 'var(--surface2)',
                border: '1px solid var(--line)',
                color: 'var(--ink)',
                borderRadius: '6px',
                fontSize: '12px',
                fontWeight: 500,
                cursor: 'pointer',
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting || parsedRecords.length === 0 || validationErrors.length > 0}
              style={{
                padding: '8px 18px',
                background: 'var(--accent)',
                color: '#fff',
                border: 'none',
                borderRadius: '6px',
                fontSize: '12px',
                fontWeight: 600,
                cursor: isSubmitting || parsedRecords.length === 0 ? 'not-allowed' : 'pointer',
                opacity: isSubmitting || parsedRecords.length === 0 ? 0.6 : 1,
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
              }}
            >
              {isSubmitting ? (
                <>
                  <RefreshCw size={14} className="animate-spin" /> Ingesting Marks...
                </>
              ) : (
                <>
                  <Upload size={14} /> Confirm & Ingest Marks
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* =========================================================================
   2. MANAGE UPLOADED BATCHES MODAL
   ========================================================================= */
interface ManageBatchesModalProps {
  isOpen: boolean;
  onClose: () => void;
  onBatchDeleted: () => void;
  setToast?: (msg: string) => void;
}

export function ManageBatchesModal({ isOpen, onClose, onBatchDeleted, setToast }: ManageBatchesModalProps) {
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmBatch, setConfirmBatch] = useState<ManagedBatch | null>(null);

  const { data, isLoading, refetch } = useQuery<{ batches: ManagedBatch[] }>({
    queryKey: ['manage-batches'],
    queryFn: () => api<{ batches: ManagedBatch[] }>('/academic/manage-batches'),
    enabled: isOpen,
    staleTime: 5000,
  });

  const batches = data?.batches || [];

  const handleDelete = async (batch: ManagedBatch) => {
    setDeletingId(batch.id);
    try {
      const res = await fetch(`/api/academic/batch/${batch.id}`, {
        method: 'DELETE',
        headers: {
          'X-Requested-With': 'PolarisMIS',
        },
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to delete assessment batch.');
      }

      setToast?.(`Deleted assessment batch ${batch.subject_name} (${batch.exam_count})`);
      setConfirmBatch(null);
      refetch();
      onBatchDeleted();
    } catch (err: any) {
      alert(err.message || 'Error deleting batch.');
    } finally {
      setDeletingId(null);
    }
  };

  if (!isOpen) return null;

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.65)',
        backdropFilter: 'blur(3px)',
        zIndex: 1050,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '20px',
      }}
      onClick={onClose}
    >
      <div
        style={{
          background: 'var(--surface)',
          border: '1px solid var(--line)',
          borderRadius: '10px',
          maxWidth: '880px',
          width: '100%',
          maxHeight: '90vh',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '0 20px 48px rgba(0,0,0,0.4)',
          overflow: 'hidden',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid var(--line)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            background: 'rgba(36, 87, 214, 0.04)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div
              style={{
                width: '32px',
                height: '32px',
                borderRadius: '8px',
                background: 'rgba(139, 92, 246, 0.15)',
                color: '#8b5cf6',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <Layers size={18} />
            </div>
            <div>
              <h3 style={{ margin: 0, fontSize: '15px', fontWeight: 700, color: 'var(--ink)' }}>
                Manage Uploaded Assessment Batches
              </h3>
              <p style={{ margin: '2px 0 0', fontSize: '12px', color: 'var(--secondary)' }}>
                View and manage manually uploaded assessment iterations stored in local application database.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--secondary)',
              cursor: 'pointer',
              padding: '6px',
            }}
          >
            <X size={18} />
          </button>
        </div>

        {/* Content Table */}
        <div style={{ padding: '16px 20px', flex: 1, overflowY: 'auto' }}>
          {isLoading ? (
            <div style={{ padding: '40px', textAlign: 'center', color: 'var(--secondary)', fontSize: '12px' }}>
              Loading uploaded assessment batches...
            </div>
          ) : batches.length === 0 ? (
            <div style={{ padding: '48px 20px', textAlign: 'center' }}>
              <div
                style={{
                  width: '44px',
                  height: '44px',
                  borderRadius: '50%',
                  background: 'var(--surface2)',
                  color: 'var(--muted)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  margin: '0 auto 12px',
                }}
              >
                <Layers size={22} />
              </div>
              <div style={{ fontSize: '14px', fontWeight: 600, color: 'var(--ink)', marginBottom: '4px' }}>
                No Uploaded Batches Found
              </div>
              <div style={{ fontSize: '12px', color: 'var(--secondary)' }}>
                Use the "+ Upload Marks" button to upload new weekly evaluation or viva marks.
              </div>
            </div>
          ) : (
            <div
              style={{
                border: '1px solid var(--line)',
                borderRadius: '8px',
                overflow: 'hidden',
                background: 'var(--surface)',
              }}
            >
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12px', textAlign: 'left' }}>
                <thead>
                  <tr style={{ background: 'var(--surface2)', borderBottom: '1px solid var(--line)' }}>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Subject & Iteration</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Cohort & Batch</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Type</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Students</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Date</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600 }}>Uploaded By</th>
                    <th style={{ padding: '8px 12px', color: 'var(--secondary)', fontWeight: 600, textAlign: 'right' }}>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {batches.map((b) => (
                    <tr key={b.id} style={{ borderBottom: '1px solid var(--line)' }}>
                      <td style={{ padding: '10px 12px' }}>
                        <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{b.subject_name}</div>
                        <div style={{ fontSize: '11px', color: 'var(--accent)', fontWeight: 500 }}>
                          {b.exam_count} · Max: {b.maximum_marks}
                        </div>
                      </td>
                      <td style={{ padding: '10px 12px' }}>
                        <span style={{ fontWeight: 500, color: 'var(--ink)' }}>{b.batch}</span>
                        <div style={{ fontSize: '11px', color: 'var(--muted)' }}>
                          Cohort {b.cohort} · {b.semester}
                        </div>
                      </td>
                      <td style={{ padding: '10px 12px' }}>
                        <span
                          style={{
                            fontSize: '11px',
                            padding: '2px 8px',
                            borderRadius: '4px',
                            background: b.exam_type.includes('Viva') ? 'rgba(139, 92, 246, 0.12)' : 'rgba(56, 189, 248, 0.12)',
                            color: b.exam_type.includes('Viva') ? '#8b5cf6' : '#0284c7',
                            fontWeight: 600,
                          }}
                        >
                          {b.exam_type}
                        </span>
                      </td>
                      <td style={{ padding: '10px 12px', fontWeight: 600, color: 'var(--ink)' }}>
                        {b.record_count}
                      </td>
                      <td style={{ padding: '10px 12px', color: 'var(--secondary)', fontSize: '11px' }}>
                        {b.exam_date || '—'}
                      </td>
                      <td style={{ padding: '10px 12px', color: 'var(--secondary)', fontSize: '11px' }}>
                        {b.uploaded_by_name}
                      </td>
                      <td style={{ padding: '10px 12px', textAlign: 'right' }}>
                        <button
                          onClick={() => setConfirmBatch(b)}
                          disabled={deletingId === b.id}
                          style={{
                            background: 'rgba(239, 68, 68, 0.1)',
                            border: '1px solid rgba(239, 68, 68, 0.25)',
                            color: '#ef4444',
                            borderRadius: '4px',
                            padding: '4px 8px',
                            fontSize: '11px',
                            fontWeight: 600,
                            cursor: 'pointer',
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '4px',
                          }}
                          title="Delete assessment iteration"
                        >
                          <Trash2 size={12} /> Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Footer */}
        <div
          style={{
            padding: '12px 20px',
            borderTop: '1px solid var(--line)',
            display: 'flex',
            justifyContent: 'flex-end',
            background: 'var(--surface)',
          }}
        >
          <button
            onClick={onClose}
            style={{
              padding: '6px 14px',
              background: 'var(--surface2)',
              border: '1px solid var(--line)',
              borderRadius: '6px',
              fontSize: '12px',
              color: 'var(--ink)',
              cursor: 'pointer',
            }}
          >
            Close
          </button>
        </div>
      </div>

      {/* Delete Confirmation Alert Modal */}
      {confirmBatch && (
        <div
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0, 0, 0, 0.7)',
            zIndex: 1100,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '20px',
          }}
          onClick={() => setConfirmBatch(null)}
        >
          <div
            style={{
              background: 'var(--surface)',
              border: '1px solid var(--line)',
              borderRadius: '8px',
              maxWidth: '460px',
              width: '100%',
              padding: '20px',
              boxShadow: '0 16px 36px rgba(0,0,0,0.5)',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '12px' }}>
              <div
                style={{
                  width: '32px',
                  height: '32px',
                  borderRadius: '50%',
                  background: 'rgba(239, 68, 68, 0.15)',
                  color: '#ef4444',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Trash2 size={16} />
              </div>
              <h4 style={{ margin: 0, fontSize: '15px', color: 'var(--ink)', fontWeight: 700 }}>
                Delete Assessment Iteration?
              </h4>
            </div>
            <p style={{ margin: '0 0 16px', fontSize: '12px', color: 'var(--secondary)', lineHeight: 1.5 }}>
              Are you sure you want to delete <strong>{confirmBatch.exam_count}</strong> for{' '}
              <strong>{confirmBatch.subject_name}</strong> ({confirmBatch.batch})? This will immediately remove its{' '}
              <strong>{confirmBatch.record_count}</strong> uploaded student marks from scorecards and records.
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
              <button
                type="button"
                onClick={() => setConfirmBatch(null)}
                style={{
                  padding: '6px 14px',
                  background: 'var(--surface2)',
                  border: '1px solid var(--line)',
                  borderRadius: '6px',
                  fontSize: '12px',
                  color: 'var(--ink)',
                  cursor: 'pointer',
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => handleDelete(confirmBatch)}
                disabled={deletingId === confirmBatch.id}
                style={{
                  padding: '6px 14px',
                  background: '#ef4444',
                  color: '#fff',
                  border: 'none',
                  borderRadius: '6px',
                  fontSize: '12px',
                  fontWeight: 600,
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '4px',
                }}
              >
                {deletingId === confirmBatch.id ? 'Deleting...' : 'Confirm Delete'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
