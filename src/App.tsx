import { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import { useIsFetching, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bell, Check, ChevronDown, ChevronLeft, CircleHelp, Database, Filter, FilterX, LoaderCircle, LogOut, Menu, Plus, RefreshCw, Search, Settings2, ShieldCheck, Sparkles, TriangleAlert, X } from 'lucide-react';
import { api, display, initialFilters, istRange, queryString } from './api';
import type { Dashboard, Filters, Options, Row, User } from './api';
import { Badge, Card, Empty, ErrorState, KpiCard, Loading } from './components';
import { CreateTicket, CreateWork, DetailDrawer, Dialog, SettingsDialog } from './Dialogs';
import { Register } from './Register';
import { ChartPanels } from './ChartPanels';
import type { Chart } from './ChartPanels';
import { modules } from './modules';
import type { Module } from './modules';
import polarisLogo from './Polaris.png';

const CalendarBoard = lazy(() => import('./CalendarBoard').then(m => ({ default: m.CalendarBoard })));
const AIAssistant = lazy(() => import('./AIAssistant').then(m => ({ default: m.AIAssistant })));
const StudentsAtRiskView = lazy(() => import('./StudentsAtRiskView').then(m => ({ default: m.StudentsAtRiskView })));
const ConflictsView = lazy(() => import('./ConflictsView').then(m => ({ default: m.ConflictsView })));
const AcademicPerformanceView = lazy(() => import('./AcademicPerformanceView').then(m => ({ default: m.AcademicPerformanceView })));

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (config: {
            client_id: string;
            callback: (res: { credential?: string }) => void;
            auto_select?: boolean;
            cancel_on_tap_outside?: boolean;
          }) => void;
          renderButton: (
            parent: HTMLElement | null,
            options: {
              type?: 'standard' | 'icon';
              theme?: 'outline' | 'filled_blue' | 'filled_black';
              size?: 'large' | 'medium' | 'small';
              text?: 'signin_with' | 'signup_with' | 'continue_with' | 'signin';
              shape?: 'rectangular' | 'pill' | 'circle' | 'square';
              logo_alignment?: 'left' | 'center';
              width?: number | string;
            }
          ) => void;
          prompt?: () => void;
        };
      };
    };
  }
}

function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844c-.209 1.125-.843 2.078-1.796 2.717v2.258h2.908c1.702-1.567 2.684-3.874 2.684-6.616z" fill="#4285F4" />
      <path d="M9 18c2.43 0 4.467-.806 5.956-2.184l-2.908-2.258c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332C2.438 15.983 5.482 18 9 18z" fill="#34A853" />
      <path d="M3.964 10.707c-.18-.54-.282-1.117-.282-1.707 0-.59.102-1.167.282-1.707V4.961H.957C.347 6.175 0 7.55 0 9s.348 2.825.957 4.039l3.007-2.332z" fill="#FBBC05" />
      <path d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0 5.482 0 2.438 2.017.957 4.961l3.007 2.332c.708-2.127 2.692-3.713 5.036-3.713z" fill="#EA4335" />
    </svg>
  );
}

function Login({ onLogin }: { onLogin: () => void }) {
  const mutation = useMutation({ mutationFn: (body: object) => api('/auth/login', { method: 'POST', body: JSON.stringify(body) }), onSuccess: onLogin });
  const googleConfig = useQuery({ queryKey: ['google-config'], queryFn: () => api<{ enabled: boolean; client_id: string; dev_mock?: boolean; allowed_domains?: string[] }>('/auth/google/config') });
  const [googleNotice, setGoogleNotice] = useState('');
  const googleMutation = useMutation({
    mutationFn: (body: { credential: string }) => api('/auth/google', { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: onLogin,
  });

  useEffect(() => {
    const clientId = googleConfig.data?.client_id;
    if (!clientId || !googleConfig.data?.enabled) return;
    const initGsi = () => {
      if (!window.google?.accounts?.id) return;
      try {
        window.google.accounts.id.initialize({
          client_id: clientId,
          callback: (res: { credential?: string }) => {
            if (res.credential) googleMutation.mutate({ credential: res.credential });
          },
        });
        const slot = document.getElementById('google-btn-slot');
        if (slot) {
          slot.innerHTML = '';
          window.google.accounts.id.renderButton(slot, {
            theme: 'outline',
            size: 'large',
            type: 'standard',
            shape: 'rectangular',
            text: 'signin_with',
            width: 355,
          });
        }
      } catch (e) {
        console.error('Failed to initialize Google Sign-In', e);
      }
    };
    if (window.google?.accounts?.id) initGsi();
    else {
      const s = document.createElement('script');
      s.src = 'https://accounts.google.com/gsi/client';
      s.async = true;
      s.defer = true;
      s.onload = initGsi;
      document.head.appendChild(s);
    }
  }, [googleConfig.data?.enabled, googleConfig.data?.client_id]);

  return <main className="login-page">
    <section className="login-intro">
      <div className="brand"><span className="brand-mark"><img src={polarisLogo} alt="Polaris School of Technology" /></span></div>
      <span className="eyebrow">INSTITUTIONAL INTELLIGENCE</span>
      <h1>A clear view.<br />An accountable institution.</h1>
      <p>Connect academic delivery, student progress and operational follow-through in one command center.</p>
      <div className="login-lines"><span /><span /><span /><span /><span /></div>
      <div className="login-footer"><ShieldCheck size={17} /> Database-backed insights. Auditable decisions.</div>
    </section>
    <section className="login-panel">
      <div className="login-panel-inner">
        <span className="eyebrow">WELCOME BACK</span>
        <h2>Sign in to your workspace</h2>
        <p className="muted">{googleConfig.data?.allowed_domains?.length ? `Sign in with your @${googleConfig.data.allowed_domains.join(', @')} account.` : 'Use your institutional Google account or provisioned credentials.'}</p>

        <div className="google-auth-box">
          {googleConfig.data?.enabled ? (
            <>
              <div id="google-btn-slot" className="google-btn-slot" />
              <noscript>
                <a href="/api/auth/google/login" className="button google-oauth-link">
                  <GoogleIcon /> Sign in with Google
                </a>
              </noscript>
            </>
          ) : googleConfig.data?.dev_mock ? (
            <>
              <button
                type="button"
                className="button google-btn-unconfigured"
                disabled={googleMutation.isPending}
                onClick={() => googleMutation.mutate({ credential: 'mock:faculty.demo@polaris.edu.in' })}
                title="Click to sign in with local simulated Google Workspace account"
              >
                <GoogleIcon />
                <span>{googleMutation.isPending ? 'Signing in with Google…' : 'Sign in with Google (Dev Demo)'}</span>
              </button>
              <div className="google-notice-box">
                Running in local dev mode. Google OAuth integration is installed. Click above to test immediately, or add your <code>GOOGLE_CLIENT_ID</code> to <code>backend/.env</code> for live Google Cloud sign-in.
              </div>
            </>
          ) : (
            <button
              type="button"
              className="button google-btn-unconfigured"
              onClick={() => setGoogleNotice('Google authentication is installed. To enable live sign-in, configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in backend/.env.')}
            >
              <GoogleIcon />
              <span>Sign in with Google</span>
            </button>
          )}
          {googleNotice && <div className="google-notice-box">{googleNotice}</div>}
          {googleMutation.error && <ErrorState error={googleMutation.error} />}
          {googleMutation.isPending && !googleConfig.data?.dev_mock && <p className="google-loading">Verifying Google account…</p>}
        </div>

        <div className="auth-divider">
          <span>or sign in with password</span>
        </div>

        <form onSubmit={e => { e.preventDefault(); mutation.mutate(Object.fromEntries(new FormData(e.currentTarget))); }}>
          <label>Username<input name="username" autoComplete="username" required autoFocus maxLength={200} /></label>
          <label>Password<input name="password" type="password" autoComplete="current-password" required maxLength={1024} /></label>
          {mutation.error && <ErrorState error={mutation.error} />}
          <button className="button primary" disabled={mutation.isPending}>{mutation.isPending ? 'Signing in…' : 'Sign in →'}</button>
          <p className="login-note">Local setup credentials are in <code>local-access.txt</code>. LMS credentials are not reused.</p>
        </form>
      </div>
    </section>
  </main>;
}

function DashboardView({ data, isPending, error, onRetry, filters, queryFilters, onGo, onBatch: _onBatch, onDate }: { data?: Dashboard; isPending: boolean; error: Error | null; onRetry: () => void; filters: Filters; queryFilters: Filters & { source_range?: string }; onGo: (id: string, tabId?: string) => void; onBatch: (id: string) => void; onDate: (date: string) => void }) {
  const notifications = useQuery({ queryKey: ['notifications'], queryFn: () => api<Row[]>('/notifications') });
  const isSingleDay = Boolean(filters.from_date && filters.to_date && filters.from_date === filters.to_date);
  const [userGranularity, setUserGranularity] = useState<string | null>(null);
  const granularity = userGranularity ?? (isSingleDay ? 'daily' : 'weekly');
  const [breakdown, setBreakdown] = useState('institution');
  return <>
    {isPending ? <Loading /> : error ? <ErrorState error={error} retry={onRetry} /> : data && <div className="kpi-grid">{data.kpis.map(k => <KpiCard key={k.key} kpi={k} onClick={() => onGo(k.module, k.tab)} />)}</div>}
    <div className="chart-controls"><span>Attendance interval</span><select aria-label="Overview attendance interval" value={granularity} onChange={e => setUserGranularity(e.target.value)}><option value="daily">Daily</option><option value="weekly">Weekly</option></select><select aria-label="Attendance series" value={breakdown} onChange={e => setBreakdown(e.target.value)}><option value="institution">Institution-wide</option><option value="batch">By batch</option></select></div>
    <ChartPanels view="command" tab="overview" filters={queryFilters} granularity={granularity} breakdown={breakdown} onSelect={(chart, point) => { if (typeof point.name === 'string' && /^\d{4}-\d{2}-\d{2}/.test(point.name)) onDate(point.name.slice(0, 10)); else onGo(chart.source === 'support' ? 'experience' : 'trends'); }} />
    <Card title="Upcoming Operational Milestones · Next 7 Days" subtitle="Action items and deliverables due within seven days" action={<button className="icon-button" onClick={() => onGo('actions')} aria-label="Open action center"><ChevronDown size={16} /></button>}>
      {notifications.data?.length ? <div className="priority-list">{notifications.data.slice(0, 5).map(n => <button key={n.id} onClick={() => onGo('actions')}><span className="priority-date">{display(n.due_date)}</span><strong>{String(n.title)}</strong><Badge value={n.severity} /></button>)}</div> : <Empty title="Upcoming action data unavailable" message="Production has no mapped institutional action register with owners and deadlines." />}
    </Card>
  </>;
}

function parseHash(rawHash: string): { view: string; tab: number } {
  const clean = rawHash.replace(/^#/, '');
  if (clean === 'students-at-risk' || clean === 'risk') {
    return { view: 'attendance', tab: 0 };
  }
  const [modId, tabKey] = clean.split('/');
  const mod = modules.find(m => m.id === modId);
  if (!mod) return { view: 'command', tab: 0 };
  const idx = tabKey ? mod.tabs.findIndex(t => t.id === tabKey || t.source === tabKey) : 0;
  return { view: mod.id, tab: idx >= 0 ? idx : 0 };
}

function Workspace({ user, onLogout }: { user: User; onLogout: () => void }) {
  const client = useQueryClient();
  const isFetchingCount = useIsFetching();
  const [view, setView] = useState(() => parseHash(location.hash).view);
  const [tab, setTab] = useState(() => parseHash(location.hash).tab);

  // Draft filters: what is currently chosen in the filter dropdowns/inputs
  const [draftFilters, setDraftFilters] = useState<Filters>(() => ({ ...initialFilters(), from_date: '', to_date: '' }));
  const [draftRange, setDraftRange] = useState('source');

  // Applied filters: what queries, charts, and tables are actively filtered by
  const [appliedFilters, setAppliedFilters] = useState<Filters>(() => ({ ...initialFilters(), from_date: '', to_date: '' }));
  const [appliedRange, setAppliedRange] = useState('source');

  const [sourceRangeApplied, setSourceRangeApplied] = useState(false);
  const [isApplying, setIsApplying] = useState(false);

  const [collapsed, setCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [toast, setToast] = useState('');
  const [drawer, setDrawer] = useState<{ source: string; row: Row } | null>(null);
  const [create, setCreate] = useState<{ kind: string; source: string; sourceId?: string; title?: string } | null>(null);
  const [ticket, setTicket] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [coverageOpen, setCoverageOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [searchTerm, setSearchTerm] = useState('');

  const selected = modules.find(m => m.id === view) ?? modules[0];
  const selectedTab = selected.tabs[tab] || selected.tabs[0];

  const options = useQuery({ queryKey: ['options'], queryFn: () => api<Options>('/filters'), staleTime: 5 * 60_000 });
  useEffect(() => {
    if (options.data && !sourceRangeApplied) {
      const dates = {
        from_date: options.data.data_range.first_date,
        to_date: options.data.data_range.last_date,
      };
      setDraftFilters(f => ({ ...f, ...dates }));
      setAppliedFilters(f => ({ ...f, ...dates }));
      setSourceRangeApplied(true);
    }
  }, [options.data, sourceRangeApplied]);

  const queryFilters = useMemo(
    () => (appliedRange === 'source'
      ? { ...appliedFilters, from_date: '', to_date: '', source_range: 'true' }
      : appliedFilters),
    [appliedRange, appliedFilters]
  );

  const dashboard = useQuery({ queryKey: ['dashboard', queryFilters], queryFn: () => api<Dashboard>(`/dashboard?${queryString(queryFilters)}`) });
  const notifications = useQuery({ queryKey: ['notifications'], queryFn: () => api<Row[]>('/notifications'), staleTime: 5 * 60_000 });
  const coverage = useQuery({ queryKey: ['coverage'], queryFn: () => api<{ source: string; snapshot: string; available: string[]; missing: string[]; workflows: string; freshness: Record<string, string | null> }>('/coverage'), enabled: coverageOpen });
  const searchResult = useQuery({ queryKey: ['search', searchTerm], queryFn: () => api<{ id: string; title: string; source: string; type: string }[]>(`/search?q=${encodeURIComponent(searchTerm)}`), enabled: searchTerm.length >= 2 });

  useEffect(() => {
    const handler = () => {
      const parsed = parseHash(location.hash);
      setView(parsed.view);
      setTab(parsed.tab);
    };
    window.addEventListener('hashchange', handler);
    return () => window.removeEventListener('hashchange', handler);
  }, []);

  useEffect(() => {
    if (toast) {
      const id = setTimeout(() => setToast(''), 4500);
      return () => clearTimeout(id);
    }
  }, [toast]);

  useEffect(() => {
    const id = setTimeout(() => setSearchTerm(search.trim()), 250);
    return () => clearTimeout(id);
  }, [search]);

  function presetDates(value: string) {
    if (value === 'today') return istRange(1);
    if (['7', '14', '28', '56', '90'].includes(value)) return istRange(Number(value));
    return null;
  }

  function syncPresetRange(activeRange: string, target: 'applied' | 'draft' | 'both' = 'both') {
    const next = presetDates(activeRange);
    if (!next) return;
    if (target === 'both' || target === 'draft') {
      setDraftFilters(prev => prev.from_date === next.from_date && prev.to_date === next.to_date ? prev : { ...prev, ...next });
    }
    if (target === 'both' || target === 'applied') {
      setAppliedFilters(prev => prev.from_date === next.from_date && prev.to_date === next.to_date ? prev : { ...prev, ...next });
    }
  }

  useEffect(() => {
    if (appliedRange !== 'today' && draftRange !== 'today') return;
    const sync = () => {
      if (draftRange === 'today') syncPresetRange('today', 'draft');
      if (appliedRange === 'today') syncPresetRange('today', 'applied');
    };
    sync();
    const onFocus = () => sync();
    const onVis = () => { if (!document.hidden) sync(); };
    const id = setInterval(sync, 60000);
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      clearInterval(id);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [appliedRange, draftRange]);

  function go(id: string, tabId?: string) {
    if (id === 'students-at-risk' || id === 'risk') {
      setView('attendance');
      setTab(0);
      setMobile(false);
      location.hash = 'students-at-risk';
      return;
    }
    const targetModule = modules.find(m => m.id === id);
    if (!targetModule) return;
    const next = presetDates(appliedRange);
    if (id === 'internship') {
      const resetInternship = {
        ...(next ?? {}),
        graduation_year_id: '',
        semester_id: '',
        specialization_id: '',
        batch_id: '',
        mentor_id: ''
      };
      setDraftFilters(f => ({ ...f, ...resetInternship }));
      setAppliedFilters(f => ({ ...f, ...resetInternship }));
    } else if (next) {
      syncPresetRange(appliedRange, 'both');
    }
    const targetTabIndex = tabId
      ? targetModule.tabs.findIndex(t => t.id === tabId || t.source === tabId)
      : 0;
    setView(id);
    setTab(targetTabIndex >= 0 ? targetTabIndex : 0);
    setMobile(false);
    location.hash = tabId && targetTabIndex >= 0 ? `${id}/${tabId}` : id;
  }

  function changeDraftFilter(key: keyof Filters, value: string) {
    const next = presetDates(draftRange);
    setDraftFilters(f => ({
      ...f,
      ...(next ?? {}),
      [key]: value,
      ...(['specialization_id', 'graduation_year_id', 'semester_id'].includes(key) ? { batch_id: '' } : {})
    }));
  }

  function changeDraftRange(value: string) {
    setDraftRange(value);
    if (value === 'custom') {
      if (draftRange !== 'custom') {
        setDraftFilters(f => ({ ...f, from_date: '', to_date: '' }));
      }
      return;
    }
    if (value === 'source' && options.data?.data_range.first_date) {
      setDraftFilters(f => ({
        ...f,
        from_date: options.data!.data_range.first_date,
        to_date: options.data!.data_range.last_date
      }));
      return;
    }
    const next = presetDates(value);
    if (next) {
      setDraftFilters(prev => ({ ...prev, ...next }));
    }
  }

  const isCustomIncomplete = draftRange === 'custom' && (!draftFilters.from_date || !draftFilters.to_date);
  const hasPendingChanges = Boolean(
    !isCustomIncomplete && (
      draftRange !== appliedRange ||
      draftFilters.from_date !== appliedFilters.from_date ||
      draftFilters.to_date !== appliedFilters.to_date ||
      draftFilters.graduation_year_id !== appliedFilters.graduation_year_id ||
      draftFilters.semester_id !== appliedFilters.semester_id ||
      draftFilters.specialization_id !== appliedFilters.specialization_id ||
      draftFilters.batch_id !== appliedFilters.batch_id ||
      draftFilters.mentor_id !== appliedFilters.mentor_id
    )
  );

  function handleApply() {
    if (draftRange === 'custom') {
      if (!draftFilters.from_date || !draftFilters.to_date) {
        setToast('Please select both a start date and an end date.');
        return;
      }
      if (draftFilters.from_date > draftFilters.to_date) {
        setToast('Start date cannot be after end date.');
        return;
      }
    }
    setIsApplying(true);
    const next = presetDates(draftRange);
    const resolved = next ? { ...draftFilters, ...next } : { ...draftFilters };
    setDraftFilters(resolved);
    setAppliedFilters(resolved);
    setAppliedRange(draftRange);
  }

  useEffect(() => {
    if (isApplying && isFetchingCount === 0) {
      const timer = setTimeout(() => setIsApplying(false), 250);
      return () => clearTimeout(timer);
    }
  }, [isApplying, isFetchingCount]);

  const isLoadingData = isApplying || (isFetchingCount > 0 && sourceRangeApplied);

  function handleReset() {
    const initial = initialFilters();
    const defaultRange = options.data?.data_range.first_date ? 'source' : '28';
    const dates = options.data?.data_range.first_date ? {
      from_date: options.data.data_range.first_date,
      to_date: options.data.data_range.last_date,
    } : presetDates('28') ?? {};

    const resetFilters = { ...initial, ...dates };
    setDraftFilters(resetFilters);
    setAppliedFilters(resetFilters);
    setDraftRange(defaultRange);
    setAppliedRange(defaultRange);
    setIsApplying(false);
  }

  function saved() {
    void client.invalidateQueries();
    setCreate(null);
    setTicket(false);
    setSettingsOpen(false);
    setToast('Changes saved to the database.');
  }

  function openRecord(source: string, row: Row) {
    setDrawer({ source, row });
    setSearch('');
    setSearchTerm('');
  }

  const groups = [...new Set(modules.map(m => m.group))];
  const activeCount = Object.entries(draftFilters).filter(([k, v]) => !['from_date', 'to_date'].includes(k) && v).length;

  function filterSelect(label: string, key: keyof Filters, items: { id: string; name: string }[] | undefined) {
    return (
      <label className="filter">
        <span>{label}</span>
        <select value={draftFilters[key]} onChange={e => changeDraftFilter(key, e.target.value)}>
          <option value="">All {label === 'Batch' ? 'batches' : `${label.toLowerCase()}s`}</option>
          {items?.map(i => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
      </label>
    );
  }

  return (
    <div className={`app ${collapsed ? 'collapsed' : ''} ${mobile ? 'mobile-open' : ''}`}>
      {mobile && <button className="mobile-scrim" onClick={() => setMobile(false)} aria-label="Close navigation" />}
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark"><img src={polarisLogo} alt="Polaris School of Technology" /></span></div>
        <nav aria-label="Main navigation">{groups.map(g => <div key={g}><div className="nav-group">{g}</div>{modules.filter(m => m.group === g).map(m => (
          <div key={m.id}>
            <button className={view === m.id && (m.id !== 'attendance' || (location.hash !== '#students-at-risk' && tab !== 0)) ? 'active' : ''} onClick={() => go(m.id)} title={m.name} aria-current={view === m.id ? 'page' : undefined}><m.icon size={17} /><span>{m.name}</span>{m.id === 'actions' && !!notifications.data?.length && <b className="nav-count">{notifications.data.length}</b>}</button>
            {m.id === 'attendance' && (
              <button
                type="button"
                key="nav-students-at-risk"
                className={`sidebar-sub-item ${view === 'attendance' && tab === 0 ? 'active' : ''}`}
                onClick={() => go('students-at-risk')}
                title="Students at Risk (Based on Attendance)"
              >
                <TriangleAlert size={14} />
                <span>Students at Risk</span>
              </button>
            )}
          </div>
        ))}</div>)}</nav>
        <button className="collapse-toggle" onClick={() => setCollapsed(c => !c)}><ChevronLeft size={17} /><span>Collapse navigation</span></button>
        <div className="sidebar-footer"><span className="green-dot" /><span>Connected to PostgreSQL</span></div>
      </aside>
      <div className="workspace">
        <header className="header">
          <div className="header-top">
            <button className="icon-button mobile-menu" onClick={() => setMobile(true)} aria-label="Open navigation"><Menu size={20} /></button>
            <div className="institution"><strong>Polaris School of Technology</strong><span>Bengaluru campus · Institutional Management Information System</span></div>
            <button className="data-status" onClick={() => setCoverageOpen(true)}><Database size={12} /> {coverage.data?.snapshot === 'Live read-only' ? 'LIVE · READ ONLY' : 'DATABASE SNAPSHOT'}</button>
            <div className="header-actions">
              <div className="global-search"><Search size={16} /><input aria-label="Global search" placeholder="Search students, sessions, actions…" value={search} onChange={e => setSearch(e.target.value)} />{searchTerm.length >= 2 && <div className="search-results">{searchResult.isPending ? <Loading /> : searchResult.error ? <ErrorState error={searchResult.error} /> : searchResult.data?.length ? searchResult.data.map(r => <button key={`${r.source}-${r.id}`} onClick={() => openRecord(r.source, { id: r.id, title: r.title })}><strong>{r.title}</strong><span>{r.type}</span></button>) : <p>No results found.</p>}</div>}</div>
              <button className="icon-button notification-button" onClick={() => setNotifOpen(true)} aria-label="Notifications"><Bell size={18} />{!!notifications.data?.length && <i />}</button>
              <button className="icon-button" onClick={() => setSettingsOpen(true)} aria-label="Settings"><Settings2 size={18} /></button>
              <div className="user-chip"><span className="avatar">{user.display_name.split(' ').slice(0, 2).map(p => p[0]).join('')}</span><div><strong>{user.display_name}</strong><small>{user.role}</small></div></div>
              <button className="icon-button" aria-label="Sign out" onClick={async () => { try { await api('/auth/logout', { method: 'POST' }); client.clear(); onLogout(); } catch (e) { setToast((e as Error).message); } }}><LogOut size={17} /></button>
            </div>
          </div>
          <div className="filters">
            {filterSelect('Cohort', 'graduation_year_id', options.data?.years)}
            {filterSelect('Semester', 'semester_id', options.data?.semesters)}
            <label className="filter">
              <span>Date range</span>
              <select value={draftRange} onChange={e => changeDraftRange(e.target.value)}>
                <option value="today">Today (IST)</option>
                <option value="7">Last 7 days</option>
                <option value="14">Last 14 days</option>
                <option value="28">Last 28 days</option>
                <option value="56">Last 8 weeks</option>
                <option value="90">Last 90 days</option>
                <option value="source">All available dates</option>
                <option value="custom">Custom range</option>
              </select>
            </label>
            {draftRange === 'custom' && (
              <div className="date-inputs">
                <input aria-label="From date" type="date" value={draftFilters.from_date} max={draftFilters.to_date || undefined} onChange={e => changeDraftFilter('from_date', e.target.value)} />
                <span>to</span>
                <input aria-label="To date" type="date" value={draftFilters.to_date} min={draftFilters.from_date || undefined} onChange={e => changeDraftFilter('to_date', e.target.value)} />
              </div>
            )}
            {filterSelect('Program', 'specialization_id', options.data?.programs)}
            {filterSelect('Batch', 'batch_id', options.data?.batches.filter(b => (!draftFilters.specialization_id || b.specialization_id === draftFilters.specialization_id) && (!draftFilters.graduation_year_id || b.graduation_year_id === draftFilters.graduation_year_id) && (!draftFilters.semester_id || b.semester_ids?.includes(draftFilters.semester_id))))}
            {filterSelect('Mentor', 'mentor_id', options.data?.mentors)}

            <button
              type="button"
              className={`apply-button ${hasPendingChanges ? 'has-changes' : isCustomIncomplete ? 'pending-incomplete' : 'applied'} ${isLoadingData ? 'is-loading' : ''}`}
              onClick={handleApply}
              disabled={isLoadingData || isCustomIncomplete}
              title={
                isLoadingData
                  ? 'Applying filters…'
                  : isCustomIncomplete
                    ? 'Select both start and end dates to apply'
                    : hasPendingChanges
                      ? 'Apply selected filters'
                      : 'Filters are applied. Click to re-apply / refresh.'
              }
              aria-label="Apply filters"
            >
              {isLoadingData ? (
                <>
                  <LoaderCircle className="spin" size={13} />
                  <span>Applying…</span>
                </>
              ) : (hasPendingChanges || isCustomIncomplete) ? (
                <>
                  <Filter size={13} />
                  <span>Apply</span>
                  {hasPendingChanges && <span className="pending-dot" title="Unapplied changes" />}
                </>
              ) : (
                <>
                  <Check size={13} />
                  <span>Applied</span>
                </>
              )}
            </button>

            <button className="reset-button" onClick={handleReset}>
              <FilterX size={14} /> Reset{activeCount ? ` (${activeCount})` : ''}
            </button>
            <button className="ai-launch" onClick={() => setAiOpen(true)}>
              <Sparkles size={14} /> Ask Polaris AI
            </button>
          </div>
        </header>
        <main id="main-content">
          <div className="breadcrumbs">{selected.group}<span>/</span><strong>{selected.name}</strong></div>
          {isLoadingData && (
            <div className="filter-loading-banner" role="status">
              <LoaderCircle className="spin" size={14} />
              <span>Applying filters & loading database records…</span>
            </div>
          )}
          <div className="page-title">
            <div>
              <div className="page-heading"><selected.icon size={22} /><h1>{selected.name}</h1></div>
              <p>{selected.description}</p>
            </div>
            <div className="page-actions">
              <button className="button" onClick={() => { syncPresetRange(appliedRange, 'both'); void client.invalidateQueries(); setToast('Refreshing database records…'); }}><RefreshCw size={14} /> Refresh</button>
              {user.role !== 'viewer' && (options.data?.snapshot ?? coverage.data?.snapshot) !== 'Live read-only' && (selected.kind || view === 'tickets') && <button className="button primary" onClick={() => view === 'tickets' ? setTicket(true) : setCreate({ kind: selected.kind!, source: view })}><Plus size={15} /> New {view === 'tickets' ? 'ticket' : selected.kind}</button>}
            </div>
          </div>
          <div className="context-line">
            <span><i className="blue-dot" /> {appliedRange === 'today' ? `${display(appliedFilters.from_date)} · Today (IST)` : appliedFilters.from_date && appliedFilters.to_date ? `${display(appliedFilters.from_date)} – ${display(appliedFilters.to_date)}` : 'All available dates'}</span>
            <span>Source: {options.data?.source ?? coverage.data?.source ?? 'Production database'} · {options.data?.snapshot ?? coverage.data?.snapshot ?? 'Loading'}</span>
            <button onClick={() => setCoverageOpen(true)}><CircleHelp size={13} /> Data coverage</button>
          </div>
          {options.error && <ErrorState error={options.error} retry={() => void options.refetch()} />}
          {view === 'command' ? (
            <DashboardView
              data={dashboard.data}
              isPending={dashboard.isPending}
              error={dashboard.error}
              onRetry={() => void dashboard.refetch()}
              filters={appliedFilters}
              queryFilters={queryFilters}
              onGo={go}
              onBatch={id => {
                const updated = { ...appliedFilters, batch_id: id };
                setDraftFilters(updated);
                setAppliedFilters(updated);
              }}
              onDate={d => {
                const updated = { ...appliedFilters, from_date: d, to_date: d };
                setDraftFilters(updated);
                setDraftRange('custom');
                setAppliedFilters(updated);
                setAppliedRange('custom');
                go('attendance');
              }}
            />
          ) : (
            <ModuleView
              module={selected}
              selectedTab={tab}
              setTab={setTab}
              filters={queryFilters}
              options={options.data}
              dashboard={dashboard.data}
              openRecord={openRecord}
              setToast={setToast}
              user={user}
              onHeatSelect={(batch, date) => {
                const end = new Date(`${date}T00:00:00`);
                end.setDate(end.getDate() + 6);
                const to_date = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, '0')}-${String(end.getDate()).padStart(2, '0')}`;
                const updated = { ...appliedFilters, batch_id: batch, from_date: date, to_date };
                setDraftFilters(updated);
                setDraftRange('custom');
                setAppliedFilters(updated);
                setAppliedRange('custom');
              }}
            />
          )}
          <footer className="content-footer"><span>Polaris MIS · Institutional Command Center</span><span>Asia/Kolkata · {selectedTab?.missing ? 'Source connection required' : 'Database-backed records'}</span></footer>
        </main>
      </div>
      {toast && <div className="toast" role="status">{toast}<button onClick={() => setToast('')} aria-label="Dismiss message"><X size={15} /></button></div>}
      {drawer && <DetailDrawer key={`${drawer.source}-${drawer.row.id}`} {...drawer} filters={appliedFilters} user={user} onClose={() => setDrawer(null)} onSaved={saved} onCreate={(title, id) => { setCreate({ kind: 'action', source: view, sourceId: id, title }); setDrawer(null); }} />}
      {create && <CreateWork {...create} batchId={appliedFilters.batch_id} onClose={() => setCreate(null)} onSaved={saved} />}
      {ticket && <CreateTicket onClose={() => setTicket(false)} onSaved={saved} />}
      {settingsOpen && <SettingsDialog user={user} onClose={() => setSettingsOpen(false)} onSaved={saved} />}
      {coverageOpen && <Dialog title="Data coverage & definitions" onClose={() => setCoverageOpen(false)}>{coverage.isPending ? <Loading /> : coverage.error ? <ErrorState error={coverage.error} /> : coverage.data && <><p className="source-note">{coverage.data.source} · {coverage.data.snapshot}</p><h3>Latest source dates</h3><ul className="coverage-list">{Object.entries(coverage.data.freshness ?? {}).map(([key, value]) => <li key={key}>{key.replaceAll('_', ' ')}: {display(value)}</li>)}</ul><p className="muted">A live connection does not guarantee recent attendance entries. Scheduled sessions and assignment deadlines can be in the future.</p><h3>Available sources</h3><ul className="coverage-list">{coverage.data.available.map(x => <li key={x}>{x}</li>)}</ul><h3>Missing source evidence</h3><ul className="coverage-list missing">{coverage.data.missing.map(x => <li key={x}>{x}</li>)}</ul><p>{coverage.data.workflows}</p><h3>KPI definitions</h3>{dashboard.data?.kpis.map(k => <div className="definition" key={k.key}><strong>{k.label}</strong><p>{k.definition}</p></div>)}</>}</Dialog>}
      {notifOpen && <Dialog title="Upcoming & overdue work" onClose={() => setNotifOpen(false)}>{notifications.isPending ? <Loading /> : notifications.error ? <ErrorState error={notifications.error} /> : notifications.data?.length ? <div className="priority-list">{notifications.data.map(n => <button key={n.id} onClick={() => { go('actions'); setNotifOpen(false); }}><Badge value={n.severity} /><strong>{String(n.title)}</strong><span>Due {display(n.due_date)}</span></button>)}</div> : <Empty title="No urgent work assigned" message="Open work due within seven days will appear here." />}</Dialog>}
      {aiOpen && <Suspense fallback={null}><AIAssistant filters={queryFilters} user={user} onClose={() => setAiOpen(false)} /></Suspense>}
    </div>
  );
}

function ModuleView({ module, selectedTab, setTab, filters, options, dashboard, openRecord, setToast, user, onHeatSelect }: { module: Module; selectedTab: number; setTab: (i: number) => void; filters: Filters; options?: Options; dashboard?: Dashboard; openRecord: (s: string, r: Row) => void; setToast: (s: string) => void; user?: User; onHeatSelect: (batch: string, date: string) => void }) {
  const tab = module.tabs[selectedTab] || module.tabs[0];
  const [metric, setMetric] = useState('feedback'); const [granularity, setGranularity] = useState('weekly'); const [selection, setSelection] = useState(''); const [breakdown, setBreakdown] = useState('institution');

  const [trendsCohort, setTrendsCohort] = useState(filters.graduation_year_id || '');
  const [trendsSemester, setTrendsSemester] = useState(filters.semester_id || '');
  const [trendsBatch, setTrendsBatch] = useState(filters.batch_id || '');

  useEffect(() => {
    setTrendsCohort(filters.graduation_year_id || '');
    setTrendsSemester(filters.semester_id || '');
    setTrendsBatch(filters.batch_id || '');
  }, [filters.graduation_year_id, filters.semester_id, filters.batch_id]);

  const trendsBatches = useMemo(() => {
    return options?.batches.filter(b =>
      (!trendsCohort || b.graduation_year_id === trendsCohort) &&
      (!trendsSemester || b.semester_ids?.includes(trendsSemester))
    ) || [];
  }, [options?.batches, trendsCohort, trendsSemester]);

  const handleCohortChange = (cohortId: string) => {
    setTrendsCohort(cohortId);
    if (trendsBatch) {
      const stillValid = options?.batches.some(b =>
        b.id === trendsBatch &&
        (!cohortId || b.graduation_year_id === cohortId) &&
        (!trendsSemester || b.semester_ids?.includes(trendsSemester))
      );
      if (!stillValid) setTrendsBatch('');
    }
  };

  const handleSemesterChange = (semesterId: string) => {
    setTrendsSemester(semesterId);
    if (trendsBatch) {
      const stillValid = options?.batches.some(b =>
        b.id === trendsBatch &&
        (!trendsCohort || b.graduation_year_id === trendsCohort) &&
        (!semesterId || b.semester_ids?.includes(semesterId))
      );
      if (!stillValid) setTrendsBatch('');
    }
  };

  const effectiveFilters = useMemo(() => {
    if (module.id === 'trends') {
      return {
        ...filters,
        graduation_year_id: trendsCohort,
        semester_id: trendsSemester,
        batch_id: trendsBatch,
      };
    }
    return filters;
  }, [filters, module.id, trendsCohort, trendsSemester, trendsBatch]);

  const hasTrendsLocalFilters = Boolean(trendsCohort || trendsSemester || trendsBatch);

  const internshipSummary = useQuery({ queryKey: ['internship-summary', filters], queryFn: () => api<{ active_students: number; dropped_students: number; batches: number; sessions: number; completed_sessions: number; completion_rate: number | null; telemetry_coverage: number | null; on_time_rate: number | null }>(`/internship-summary?${queryString(filters)}`), enabled: module.id === 'internship' });
  useEffect(() => setSelection(''), [module.id, tab?.id, effectiveFilters]);
  const trendSources: Record<string, string> = { feedback: 'mentor_feedback', att: 'attendance', ontime: 'sessions', missed: 'sessions', assess: 'assignments', score: 'results', slaIssue: 'support', taskOn: 'tasks' };
  const source = module.id === 'trends' ? trendSources[metric] : tab?.source;
  function selectChart(chart: Chart, point: Record<string, unknown>) {
    const targetSource = String(point.source || (chart.id === 'attendance-2' || chart.render_as === 'class_absences' ? 'sessions' : chart.source || ''));
    if (point.id && targetSource) { openRecord(targetSource, { ...point, id: String(point.id) }); return; }
    if (point.batch_id && point.date) { onHeatSelect(String(point.batch_id), String(point.date)); return; }
    if (typeof point.name === 'string' && !/^\d{4}-\d{2}-\d{2}/.test(point.name)) { setSelection(point.name); return; }
    if (point.row) { setSelection(String(point.row)); return; }
    if (point.date) { setSelection(String(point.date)); return; }
    setToast('Use “View chart data” for the exact plotted values; the register below contains the scoped source records.');
  }
  const isAcademic = ['trends', 'attendance', 'sla', 'mentors', 'assess'].includes(module.id);
  const hideAcademicKpis = module.id === 'attendance' && (tab?.id === 'overall' || tab?.id === 'risk');

  return <>
    {isAcademic && !hideAcademicKpis && dashboard && <div className="compact-metrics">{dashboard.kpis.filter(k => ['attendance', 'delivery', 'completion', 'score'].includes(k.key)).map(k => <div key={k.key}><span>{k.label}</span><strong>{k.value == null ? '—' : `${k.value}%`}</strong></div>)}</div>}
    {module.id === 'internship' && internshipSummary.data && <div className="compact-metrics"><div><span>Active Interns</span><strong>{internshipSummary.data.active_students}</strong></div><div><span>Dropped Interns</span><strong>{internshipSummary.data.dropped_students}</strong></div><div><span>Active Batches</span><strong>{internshipSummary.data.batches}</strong></div><div><span>Scheduled Classes</span><strong>{internshipSummary.data.sessions}</strong></div><div><span>Class Completion Rate</span><strong>{internshipSummary.data.completion_rate == null ? '—' : `${internshipSummary.data.completion_rate}%`}</strong></div><div><span>On-Time Start Rate</span><strong>{internshipSummary.data.on_time_rate == null ? '—' : `${internshipSummary.data.on_time_rate}%`}</strong></div></div>}
    {module.id === 'internship' && internshipSummary.error && <ErrorState error={internshipSummary.error} retry={() => void internshipSummary.refetch()} />}
    <div className="tabs" role="tablist" aria-label={`${module.name} views`}>{module.tabs.map((t, i) => <button key={t.label} role="tab" aria-selected={i === selectedTab} className={i === selectedTab ? 'active' : ''} onClick={() => setTab(i)}>{t.label}</button>)}</div>
    {module.id === 'trends' && (
      <div className="chart-controls">
        <label>Metric <select value={metric} onChange={e => setMetric(e.target.value)}>{Object.entries({ feedback: 'Mentor feedback rating', att: 'Attendance', ontime: 'On-time class delivery', missed: 'Missed-class rate', assess: 'Assessment completion', score: 'Average score', slaIssue: 'Issue SLA compliance', taskOn: 'On-time task completion' }).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label>Interval <select value={granularity} onChange={e => setGranularity(e.target.value)}>{['daily', 'weekly', 'monthly', 'semester'].map(g => <option key={g}>{g}</option>)}</select></label>
        <label>Cohort <select value={trendsCohort} onChange={e => handleCohortChange(e.target.value)}><option value="">All cohorts</option>{options?.years?.map(y => <option key={y.id} value={y.id}>{y.name}</option>)}</select></label>
        <label>Semester <select value={trendsSemester} onChange={e => handleSemesterChange(e.target.value)}><option value="">All semesters</option>{options?.semesters?.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
        <label>Batch <select value={trendsBatch} onChange={e => setTrendsBatch(e.target.value)}><option value="">All batches</option>{trendsBatches.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}</select></label>
        {hasTrendsLocalFilters && (
          <button
            type="button"
            className="clear-local-filters"
            onClick={() => {
              setTrendsCohort('');
              setTrendsSemester('');
              setTrendsBatch('');
            }}
            title="Clear cohort, semester, and batch filters"
          >
            Clear filters ×
          </button>
        )}
      </div>
    )}
    {module.id==='calendar'&&tab?.id==='calendar'&&<Suspense fallback={<Loading/>}><CalendarBoard filters={filters} onOpen={openRecord}/></Suspense>}
    {module.id==='calendar'&&tab?.id==='conflicts' ? (
      <Suspense fallback={<Loading/>}><ConflictsView filters={filters} onOpen={openRecord} setToast={setToast} /></Suspense>
    ) : module.id === 'attendance' && tab?.id === 'risk' ? (
      <Suspense fallback={<Loading/>}><StudentsAtRiskView filters={filters} onOpen={openRecord} setToast={setToast} /></Suspense>
    ) : module.id === 'academic' ? (
      <Suspense fallback={<Loading/>}><AcademicPerformanceView filters={filters} activeTab={tab?.id || 'overview'} onOpen={openRecord} setToast={setToast} user={user} /></Suspense>
    ) : (
      <>
        {module.id === 'attendance' && ['daily', 'weekly'].includes(tab?.id || '') && <div className="chart-controls"><label>Attendance series <select value={breakdown} onChange={e => setBreakdown(e.target.value)}><option value="institution">Institution-wide</option><option value="batch">By batch</option></select></label></div>}
        <ChartPanels view={module.id} tab={tab?.id || 'overview'} filters={effectiveFilters} metric={metric} granularity={granularity} breakdown={breakdown} onSelect={selectChart} />
        {tab?.id === 'rules' && <Card title="Exception & risk rules"><div className="rules-panel"><h3>Evidence-based checks</h3><p>Completed classes without actual start timestamps and unmatched examination results are flagged from the source records.</p><p>Student risk currently uses one rule: recorded attendance below 40% is High Risk. Attendance at or above 40% is No Risk. Missing attendance remains unclassified as No attendance evidence and does not create an assumed risk.</p></div></Card>}
        {selection && <div className="selection-chip">Chart selection: {selection}<button onClick={() => setSelection('')}>Clear ×</button></div>}
        {source ? <Register key={`${module.id}-${tab?.id}-${source}`} source={source} filters={effectiveFilters} onOpen={openRecord} onError={setToast} showCharts={false} externalSearch={selection} preset={`${module.id}:${tab?.id}`} /> : tab?.missing && <Card title={tab.label}><Empty title="Additional source data required" message={tab.missing} /></Card>}
      </>
    )}
  </>;
}

export default function App() {
  const client = useQueryClient(); const [loggedOut, setLoggedOut] = useState(false);
  const me = useQuery({ queryKey: ['me'], queryFn: () => api<User>('/auth/me'), retry: false, enabled: !loggedOut });
  useEffect(() => { const expire = () => { client.clear(); setLoggedOut(true); }; window.addEventListener('polaris-session-expired', expire); return () => window.removeEventListener('polaris-session-expired', expire); }, [client]);
  if (me.isPending && !loggedOut) return <div className="boot"><img className="boot-logo" src={polarisLogo} alt="Polaris School of Technology" /><Loading /></div>;
  if (loggedOut || !me.data) return <Login onLogin={() => { setLoggedOut(false); void client.invalidateQueries({ queryKey: ['me'] }); }} />;
  return <Workspace user={me.data} onLogout={() => setLoggedOut(true)} />;
}
