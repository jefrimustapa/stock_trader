import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import {
  Box,
  Typography,
  Paper,
  Button,
  TextField,
  MenuItem,
  Switch,
  FormControlLabel,
  Chip,
  Alert,
  CircularProgress,
  LinearProgress,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TablePagination,
  Checkbox,
  IconButton,
  InputAdornment,
  Tooltip,
  useTheme,
} from '@mui/material';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import StopCircleIcon from '@mui/icons-material/StopCircle';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import RefreshIcon from '@mui/icons-material/Refresh';
import CompareArrowsIcon from '@mui/icons-material/CompareArrows';
import SearchIcon from '@mui/icons-material/Search';
import ClearIcon from '@mui/icons-material/Clear';
import VisibilityIcon from '@mui/icons-material/Visibility';
import FilterListOffIcon from '@mui/icons-material/FilterListOff';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import { createChart, AreaSeries, ColorType, CrosshairMode } from 'lightweight-charts';
import { apiFetch } from '../utils/apiFetch';
import { getMoomooTokens } from '../theme';
import { KlineDrawer } from '../components/KlineDrawer';
import SegmentedTabs from '../components/SegmentedTabs';
import {
  buildBacktestPayload,
  maxPastTradeDate,
  shiftIsoDateDays,
  computeRunComparison,
  normalizeEquityPoints,
  formatCurrency,
  formatPercent,
  formatProfitFactor,
  resolveSystemStrategyDefaults,
  hasStrategyOverrides,
  isRunActive,
  dedupeRunsById,
  summarizeRuns,
  filterAndSortRuns,
  computeRunDuration,
  formatRelativeTime,
  getBulkSelectionSummary,
} from '../utils/backtestHelpers';

function safeNum(value, fallback = 0) {
  if (value === null || value === undefined || typeof value === 'boolean') return fallback;
  if (typeof value === 'string' && !value.trim()) return fallback;
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function defaultDateRange() {
  const to = maxPastTradeDate();
  const from = shiftIsoDateDays(to, -7);
  return { from, to };
}

function formatSimTimeNy(simTime, fallbackDate) {
  if (!simTime) return fallbackDate || '—';
  const dt = new Date(simTime);
  if (Number.isNaN(dt.getTime())) return fallbackDate || '—';
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: 'America/New_York',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      hourCycle: 'h23',
    }).format(dt);
  } catch {
    return fallbackDate || '—';
  }
}

function getStatusChipColor(status) {
  const s = String(status || '').toUpperCase();
  if (s === 'COMPLETED') return 'success';
  if (s === 'RUNNING' || s === 'PENDING') return 'warning';
  if (s === 'FAILED') return 'error';
  return 'default';
}

function getExitReasonColor(reason) {
  const r = String(reason || '').toUpperCase();
  if (r === 'TAKE_PROFIT') return 'success';
  if (r === 'STOP_LOSS') return 'error';
  if (r === 'EOD_CUTOFF' || r === 'EOD_LAST_BAR' || r === 'MARK_TO_MARKET') return 'info';
  if (r.startsWith('FILTERED_OUT')) return 'default';
  return 'warning';
}

function EquityCurveChart({ equityCurve, isDark, tokens }) {
  const containerRef = useRef(null);
  const points = useMemo(() => normalizeEquityPoints(equityCurve), [equityCurve]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || points.length === 0) return undefined;

    const chart = createChart(el, {
      width: el.clientWidth || 600,
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: isDark ? '#94a3b8' : '#475569',
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(148,163,184,0.08)' : 'rgba(15,23,42,0.06)' },
        horzLines: { color: isDark ? 'rgba(148,163,184,0.08)' : 'rgba(15,23,42,0.06)' },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false },
    });

    const isPositive = points[points.length - 1].value >= points[0].value;
    const lineColor = isPositive ? tokens.success.main : tokens.error.main;
    const series = chart.addSeries(AreaSeries, {
      lineColor,
      lineWidth: 2,
      topColor: isPositive ? 'rgba(34,197,94,0.28)' : 'rgba(239,68,68,0.28)',
      bottomColor: 'rgba(0,0,0,0)',
    });
    series.setData(points);
    chart.timeScale().fitContent();

    const ro = new ResizeObserver(() => {
      if (el.clientWidth > 0) {
        chart.applyOptions({ width: el.clientWidth });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [points, isDark, tokens.success.main, tokens.error.main]);

  if (points.length === 0) {
    return (
      <Box sx={{ py: 6, textAlign: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No executed trades in this run to plot an equity curve.
        </Typography>
      </Box>
    );
  }

  return <Box ref={containerRef} sx={{ width: '100%', height: 260 }} />;
}

export function BacktestPage({ statusData, screenerConfig, portfolioData } = {}) {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const tokens = getMoomooTokens(theme.palette.mode);
  const initialDates = defaultDateRange();
  const maxDate = initialDates.to;

  const systemDefaults = useMemo(
    () => resolveSystemStrategyDefaults({ statusData, screenerConfig, portfolioData }),
    [statusData, screenerConfig, portfolioData]
  );

  const [form, setForm] = useState({
    engine_mode: 'replay',
    data_provider: 'moomoo_subscribed',
    decision_engine: 'rule_based',
    include_news: true,
    symbols: '',
    from_date: initialDates.from,
    to_date: initialDates.to,
    source: systemDefaults.source,
    trading_mode: systemDefaults.trading_mode,
    interval: systemDefaults.interval,
    sl_pct: systemDefaults.sl_pct,
    tp_pct: systemDefaults.tp_pct,
    min_rvol: systemDefaults.min_rvol,
    max_rvol: systemDefaults.max_rvol,
    min_price: systemDefaults.min_price,
    min_volume: systemDefaults.min_volume,
    max_candidates_per_lane: systemDefaults.max_candidates_per_lane,
    slippage_bps: systemDefaults.slippage_bps,
    starting_equity: systemDefaults.starting_equity,
    mode_exit_enforcement_enabled: systemDefaults.mode_exit_enforcement_enabled,
    allow_scale_in: systemDefaults.allow_scale_in,
    max_buying_power: systemDefaults.max_buying_power,
    scan_interval_seconds: systemDefaults.scan_interval_seconds,
    entry_start: systemDefaults.entry_start,
    entry_cutoff: systemDefaults.entry_cutoff,
    allow_fetch: false,
  });

  const touchedFieldsRef = useRef(new Set());
  const [detailTab, setDetailTab] = useState('chart');
  const [logDecisionFilter, setLogDecisionFilter] = useState('ALL');
  const [logSearch, setLogSearch] = useState('');

  // Mirror live system defaults without overwriting fields manually edited by the user.
  useEffect(() => {
    const touched = touchedFieldsRef.current;
    setForm((prev) => {
      const nextMode = touched.has('trading_mode') ? prev.trading_mode : systemDefaults.trading_mode;
      const nextInterval = touched.has('trading_mode')
        ? (nextMode === 'SWING' ? 'day' : '')
        : systemDefaults.interval;
      return {
        ...prev,
        trading_mode: nextMode,
        interval: nextInterval,
        sl_pct: touched.has('sl_pct') ? prev.sl_pct : systemDefaults.sl_pct,
        tp_pct: touched.has('tp_pct') ? prev.tp_pct : systemDefaults.tp_pct,
        min_rvol: touched.has('min_rvol') ? prev.min_rvol : systemDefaults.min_rvol,
        max_rvol: touched.has('max_rvol') ? prev.max_rvol : systemDefaults.max_rvol,
        min_price: touched.has('min_price') ? prev.min_price : systemDefaults.min_price,
        min_volume: touched.has('min_volume') ? prev.min_volume : systemDefaults.min_volume,
        max_candidates_per_lane: touched.has('max_candidates_per_lane')
          ? prev.max_candidates_per_lane
          : systemDefaults.max_candidates_per_lane,
        starting_equity: touched.has('starting_equity') ? prev.starting_equity : systemDefaults.starting_equity,
        mode_exit_enforcement_enabled: touched.has('mode_exit_enforcement_enabled')
          ? prev.mode_exit_enforcement_enabled
          : systemDefaults.mode_exit_enforcement_enabled,
        allow_scale_in: touched.has('allow_scale_in') ? prev.allow_scale_in : systemDefaults.allow_scale_in,
        max_buying_power: touched.has('max_buying_power') ? prev.max_buying_power : systemDefaults.max_buying_power,
        scan_interval_seconds: touched.has('scan_interval_seconds')
          ? prev.scan_interval_seconds
          : systemDefaults.scan_interval_seconds,
        entry_start: touched.has('entry_start')
          ? prev.entry_start
          : systemDefaults.entry_start,
        entry_cutoff: touched.has('entry_cutoff')
          ? prev.entry_cutoff
          : systemDefaults.entry_cutoff,
      };
    });
  }, [
    systemDefaults.starting_equity,
    systemDefaults.trading_mode,
    systemDefaults.interval,
    systemDefaults.min_rvol,
    systemDefaults.max_rvol,
    systemDefaults.min_price,
    systemDefaults.min_volume,
    systemDefaults.max_candidates_per_lane,
    systemDefaults.sl_pct,
    systemDefaults.tp_pct,
    systemDefaults.mode_exit_enforcement_enabled,
    systemDefaults.allow_scale_in,
    systemDefaults.max_buying_power,
    systemDefaults.scan_interval_seconds,
    systemDefaults.entry_start,
    systemDefaults.entry_cutoff,
  ]);

  const [runs, setRuns] = useState([]);
  const [totalRuns, setTotalRuns] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selectedRun, setSelectedRun] = useState(null);
  const [compareIds, setCompareIds] = useState([]);
  const [selectedIds, setSelectedIds] = useState([]);
  const [confirmBulkDelete, setConfirmBulkDelete] = useState(false);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [historyStatusFilter, setHistoryStatusFilter] = useState('ALL');
  const [historyModeFilter, setHistoryModeFilter] = useState('ALL');
  const [historySearch, setHistorySearch] = useState('');
  const [historySortBy, setHistorySortBy] = useState('newest');
  const [historyPage, setHistoryPage] = useState(0);
  const [historyRowsPerPage, setHistoryRowsPerPage] = useState(10);
  const [cacheStatus, setCacheStatus] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [cancellingRunId, setCancellingRunId] = useState(null);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);
  const [infoMsg, setInfoMsg] = useState(null);
  const [drawerStock, setDrawerStock] = useState(null);

  const pollTimerRef = useRef(null);
  const mountedRef = useRef(true);
  const activeRunIdRef = useRef(null);
  const reqSeqRef = useRef(0);
  const runsReqSeqRef = useRef(0);

  const clearPoll = useCallback(() => {
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const fetchCacheStatus = useCallback(async () => {
    try {
      const res = await apiFetch('/api/backtest/cache-status');
      if (res.ok && mountedRef.current) {
        setCacheStatus(await res.json());
      }
    } catch {
      // Non-fatal status bar refresh
    }
  }, []);

  const fetchRuns = useCallback(async () => {
    const seq = ++runsReqSeqRef.current;
    if (mountedRef.current) {
      setLoadingRuns(true);
      setLoadingMore(false);
    }
    try {
      const res = await apiFetch('/api/backtest/runs?limit=100&offset=0');
      if (!mountedRef.current || seq !== runsReqSeqRef.current) return;
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setErrorMsg(body?.error || body?.detail || `Failed to load backtest runs (HTTP ${res.status}).`);
        return;
      }
      const data = await res.json();
      if (!mountedRef.current || seq !== runsReqSeqRef.current) return;
      const nextRuns = Array.isArray(data.runs) ? data.runs : [];
      setRuns(nextRuns);
      setTotalRuns(typeof data.total === 'number' && Number.isFinite(data.total) ? data.total : nextRuns.length);
      const validIds = new Set(nextRuns.map((r) => r.run_id));
      setSelectedIds((prev) => prev.filter((id) => validIds.has(id)));
    } catch (err) {
      if (mountedRef.current && seq === runsReqSeqRef.current) {
        setErrorMsg(err?.message || 'Failed to load backtest runs.');
      }
    } finally {
      if (mountedRef.current && seq === runsReqSeqRef.current) setLoadingRuns(false);
    }
  }, []);

  const handleLoadMoreRuns = useCallback(async () => {
    if (loadingMore || runs.length >= totalRuns) return;
    const seq = ++runsReqSeqRef.current;
    if (mountedRef.current) {
      setLoadingMore(true);
      setLoadingRuns(false);
    }
    try {
      const res = await apiFetch(`/api/backtest/runs?limit=100&offset=${runs.length}`);
      if (!mountedRef.current || seq !== runsReqSeqRef.current) return;
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setErrorMsg(body?.error || body?.detail || `Failed to load more backtest runs (HTTP ${res.status}).`);
        return;
      }
      const data = await res.json();
      if (!mountedRef.current || seq !== runsReqSeqRef.current) return;
      const incoming = Array.isArray(data.runs) ? data.runs : [];
      setRuns((prev) => dedupeRunsById(prev, incoming));
      if (typeof data.total === 'number' && Number.isFinite(data.total)) {
        setTotalRuns(data.total);
      }
    } catch (err) {
      if (mountedRef.current && seq === runsReqSeqRef.current) {
        setErrorMsg(err?.message || 'Failed to load more backtest runs.');
      }
    } finally {
      if (mountedRef.current && seq === runsReqSeqRef.current) setLoadingMore(false);
    }
  }, [loadingMore, runs.length, totalRuns]);

  const loadRunDetail = useCallback(async (runId) => {
    const seq = ++reqSeqRef.current;
    activeRunIdRef.current = runId;
    try {
      const res = await apiFetch(`/api/backtest/runs/${encodeURIComponent(runId)}`);
      if (!mountedRef.current || seq !== reqSeqRef.current || activeRunIdRef.current !== runId) {
        return { stale: true, detail: null, fatal: false };
      }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setErrorMsg(body?.error || `Failed to load run ${runId}.`);
        const fatal = res.status === 401 || res.status === 403 || res.status === 404;
        return { stale: false, detail: null, fatal };
      }
      const detail = await res.json();
      if (!mountedRef.current || seq !== reqSeqRef.current || activeRunIdRef.current !== runId) {
        return { stale: true, detail: null, fatal: false };
      }
      setSelectedRun(detail);
      return { stale: false, detail, fatal: false };
    } catch (err) {
      if (!mountedRef.current || seq !== reqSeqRef.current || activeRunIdRef.current !== runId) {
        return { stale: true, detail: null, fatal: false };
      }
      setErrorMsg(err?.message || 'Failed to load run detail.');
      return { stale: false, detail: null, fatal: false };
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    fetchRuns();
    fetchCacheStatus();
    return () => {
      mountedRef.current = false;
      reqSeqRef.current += 1;
      runsReqSeqRef.current += 1;
      clearPoll();
    };
  }, [fetchRuns, fetchCacheStatus, clearPoll]);

  useEffect(() => {
    clearPoll();
    const runId = selectedRun?.run_id;
    const status = selectedRun?.status;
    if (!runId || (status !== 'PENDING' && status !== 'RUNNING')) return undefined;
    activeRunIdRef.current = runId;

    let cancelled = false;
    let consecutiveErrors = 0;

    const scheduleNext = () => {
      if (cancelled || !mountedRef.current || activeRunIdRef.current !== runId) return;
      pollTimerRef.current = setTimeout(async () => {
        if (cancelled || !mountedRef.current || activeRunIdRef.current !== runId) return;
        const outcome = await loadRunDetail(runId);
        if (cancelled || activeRunIdRef.current !== runId) return;
        if (outcome.stale) {
          scheduleNext();
          return;
        }
        if (outcome.detail) {
          consecutiveErrors = 0;
          setRuns((prev) =>
            prev.map((r) =>
              r.run_id === runId
                ? {
                    ...r,
                    status: outcome.detail.status,
                    progress: outcome.detail.progress,
                    summary: outcome.detail.summary ?? r.summary,
                  }
                : r
            )
          );
          if (outcome.detail.status !== 'PENDING' && outcome.detail.status !== 'RUNNING') {
            if (outcome.detail.status === 'CANCELLED') {
              setInfoMsg(`Cancelled backtest run ${runId}.`);
            }
            clearPoll();
            fetchRuns();
            fetchCacheStatus();
            return;
          }
          scheduleNext();
        } else {
          consecutiveErrors += 1;
          if (outcome.fatal || consecutiveErrors >= 3) {
            clearPoll();
            return;
          }
          scheduleNext();
        }
      }, 1500);
    };

    scheduleNext();

    return () => {
      cancelled = true;
      clearPoll();
    };
  }, [selectedRun?.run_id, selectedRun?.status, loadRunDetail, fetchRuns, fetchCacheStatus, clearPoll]);

  const handleField = (key) => (e) => {
    const val = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    touchedFieldsRef.current.add(key);
    setForm((prev) => {
      if (key === 'trading_mode') {
        const nextInterval = val === 'SWING' ? 'day' : '';
        touchedFieldsRef.current.delete('entry_start');
        touchedFieldsRef.current.delete('entry_cutoff');
        const nextEntryStart = val === 'SWING'
          ? ''
          : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_start : '09:45:00');
        const nextEntryCutoff = val === 'SWING'
          ? ''
          : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_cutoff : '14:45:00');
        return {
          ...prev,
          trading_mode: val,
          interval: nextInterval,
          entry_start: nextEntryStart,
          entry_cutoff: nextEntryCutoff,
        };
      }
      return { ...prev, [key]: val };
    });
  };

  const handleResetToLive = () => {
    touchedFieldsRef.current.clear();
    setForm((prev) => ({
      ...prev,
      source: systemDefaults.source,
      trading_mode: systemDefaults.trading_mode,
      interval: systemDefaults.interval,
      sl_pct: systemDefaults.sl_pct,
      tp_pct: systemDefaults.tp_pct,
      min_rvol: systemDefaults.min_rvol,
      max_rvol: systemDefaults.max_rvol,
      min_price: systemDefaults.min_price,
      min_volume: systemDefaults.min_volume,
      max_candidates_per_lane: systemDefaults.max_candidates_per_lane,
      slippage_bps: systemDefaults.slippage_bps,
      starting_equity: systemDefaults.starting_equity,
      mode_exit_enforcement_enabled: systemDefaults.mode_exit_enforcement_enabled,
      allow_scale_in: systemDefaults.allow_scale_in,
      max_buying_power: systemDefaults.max_buying_power,
      scan_interval_seconds: systemDefaults.scan_interval_seconds,
      entry_start: systemDefaults.entry_start,
      entry_cutoff: systemDefaults.entry_cutoff,
    }));
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);

    const { payload, error } = buildBacktestPayload(form);
    if (error) {
      setErrorMsg(error);
      return;
    }

    setSubmitting(true);
    try {
      const res = await apiFetch('/api/backtest/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMsg(body?.error || body?.detail || `Failed to start backtest (HTTP ${res.status}).`);
        return;
      }
      setInfoMsg(`Queued backtest ${body.run_id}.`);
      reqSeqRef.current += 1;
      activeRunIdRef.current = body.run_id;
      clearPoll();
      setSelectedRun(body);
      fetchRuns();
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to start backtest.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (runId) => {
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const res = await apiFetch(`/api/backtest/runs/${encodeURIComponent(runId)}`, { method: 'DELETE' });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMsg(body?.error || body?.detail || `Failed to delete run (HTTP ${res.status}).`);
        return;
      }
      if (selectedRun?.run_id === runId || activeRunIdRef.current === runId) {
        reqSeqRef.current += 1;
        activeRunIdRef.current = null;
        clearPoll();
        setSelectedRun(null);
      }
      setCompareIds((prev) => prev.filter((id) => id !== runId));
      setSelectedIds((prev) => prev.filter((id) => id !== runId));
      setConfirmBulkDelete(false);
      setInfoMsg(`Deleted run ${runId}.`);
      fetchRuns();
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to delete run.');
    }
  };

  const resetBulkConfirm = () => setConfirmBulkDelete(false);

  const handleHistoryStatusChange = (val) => {
    setHistoryStatusFilter(val);
    setSelectedIds([]);
    setConfirmBulkDelete(false);
    setHistoryPage(0);
  };

  const handleHistoryModeChange = (val) => {
    setHistoryModeFilter(val);
    setSelectedIds([]);
    setConfirmBulkDelete(false);
    setHistoryPage(0);
  };

  const handleHistorySearchChange = (val) => {
    setHistorySearch(val);
    setSelectedIds([]);
    setConfirmBulkDelete(false);
    setHistoryPage(0);
  };

  const handleHistorySortChange = (val) => {
    setHistorySortBy(val);
    setHistoryPage(0);
  };

  const handleClearHistoryFilters = () => {
    setHistoryStatusFilter('ALL');
    setHistoryModeFilter('ALL');
    setHistorySearch('');
    setHistorySortBy('newest');
    setSelectedIds([]);
    setConfirmBulkDelete(false);
    setHistoryPage(0);
  };

  const handleCancelRun = async (runId) => {
    if (!runId || cancellingRunId) return;
    setCancellingRunId(runId);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const res = await apiFetch(`/api/backtest/runs/${encodeURIComponent(runId)}/cancel`, {
        method: 'POST',
      });
      const body = await res.json().catch(() => ({}));
      if (!mountedRef.current) return;
      if (!res.ok) {
        setErrorMsg(body?.error || body?.detail || `Failed to cancel run (HTTP ${res.status})`);
        if (res.status === 409) {
          await Promise.all([
            activeRunIdRef.current === runId ? loadRunDetail(runId) : Promise.resolve(),
            fetchRuns(),
          ]);
        }
        return;
      }
      const stillViewing = activeRunIdRef.current === runId;
      if (stillViewing) {
        if (body?.status === 'CANCELLED') {
          setInfoMsg(`Cancelled backtest run ${runId}.`);
        } else {
          setInfoMsg(`Cancellation requested for ${runId}. Stopping safely...`);
        }
      }
      await Promise.all([
        stillViewing ? loadRunDetail(runId) : Promise.resolve(),
        fetchRuns(),
      ]);
    } catch (err) {
      if (mountedRef.current) {
        setErrorMsg(err?.message || 'Failed to cancel backtest run');
      }
    } finally {
      if (mountedRef.current) {
        setCancellingRunId(null);
      }
    }
  };

  const toggleSelectRow = (runId) => {
    setConfirmBulkDelete(false);
    setSelectedIds((prev) => (prev.includes(runId) ? prev.filter((id) => id !== runId) : [...prev, runId]));
  };

  const handleCompareSelected = () => {
    const bulkSummary = getBulkSelectionSummary(runs, selectedIds);
    if (!bulkSummary.canCompare) return;
    setCompareIds(bulkSummary.completedIds.slice(0, 2));
    setConfirmBulkDelete(false);
    setInfoMsg(`Comparing ${bulkSummary.completedIds[0]} vs ${bulkSummary.completedIds[1]}.`);
  };

  const handleBulkDelete = async () => {
    const bulkSummary = getBulkSelectionSummary(runs, selectedIds);
    if (!bulkSummary.canDelete || bulkDeleting) return;
    setErrorMsg(null);
    setInfoMsg(null);
    setBulkDeleting(true);

    let deletedCount = 0;
    let skippedActiveCount = bulkSummary.activeIds.length;
    let failedCount = 0;
    let firstFailureDetail = '';
    const deletedIds = [];

    for (const runId of bulkSummary.deletableIds) {
      if (!mountedRef.current) break;
      try {
        const res = await apiFetch(`/api/backtest/runs/${encodeURIComponent(runId)}`, { method: 'DELETE' });
        if (res.ok) {
          deletedCount += 1;
          deletedIds.push(runId);
        } else if (res.status === 409) {
          skippedActiveCount += 1;
        } else {
          failedCount += 1;
          if (!firstFailureDetail) {
            const body = await res.json().catch(() => ({}));
            firstFailureDetail = body?.error || body?.detail || `HTTP ${res.status}`;
          }
        }
      } catch (err) {
        failedCount += 1;
        if (!firstFailureDetail) {
          firstFailureDetail = err?.message || 'network error';
        }
      }
    }

    if (!mountedRef.current) return;

    const deletedSet = new Set(deletedIds);
    if (deletedIds.length > 0) {
      if (selectedRun?.run_id && deletedSet.has(selectedRun.run_id)) {
        reqSeqRef.current += 1;
        activeRunIdRef.current = null;
        clearPoll();
        setSelectedRun(null);
      } else if (activeRunIdRef.current && deletedSet.has(activeRunIdRef.current)) {
        reqSeqRef.current += 1;
        activeRunIdRef.current = null;
        clearPoll();
      }
      setCompareIds((prev) => prev.filter((id) => !deletedSet.has(id)));
    }
    setSelectedIds([]);
    setConfirmBulkDelete(false);
    setBulkDeleting(false);

    const parts = [`Deleted ${deletedCount} run(s)`];
    if (skippedActiveCount > 0) parts.push(`skipped ${skippedActiveCount} active`);
    if (failedCount > 0) {
      parts.push(`failed ${failedCount}${firstFailureDetail ? ` (${firstFailureDetail})` : ''}`);
    }
    const summaryText = `${parts.join(', ')}.`;
    if (failedCount > 0) {
      setErrorMsg(summaryText);
    } else {
      setInfoMsg(summaryText);
    }
    fetchRuns();
  };

  const historySummary = useMemo(() => summarizeRuns(runs), [runs]);
  const filteredRuns = useMemo(
    () =>
      filterAndSortRuns(runs, {
        status: historyStatusFilter,
        engineMode: historyModeFilter,
        search: historySearch,
        sortBy: historySortBy,
      }),
    [runs, historyStatusFilter, historyModeFilter, historySearch, historySortBy]
  );
  const maxHistoryPage = Math.max(0, Math.ceil(filteredRuns.length / historyRowsPerPage) - 1);
  const safeHistoryPage = Math.min(historyPage, maxHistoryPage);
  const pagedRuns = useMemo(() => {
    const start = safeHistoryPage * historyRowsPerPage;
    return filteredRuns.slice(start, start + historyRowsPerPage);
  }, [filteredRuns, safeHistoryPage, historyRowsPerPage]);
  const pagedRunIds = useMemo(() => pagedRuns.map((r) => r.run_id), [pagedRuns]);
  const selectedOnPageCount = useMemo(
    () => pagedRunIds.filter((id) => selectedIds.includes(id)).length,
    [pagedRunIds, selectedIds]
  );
  const allOnPageSelected = pagedRunIds.length > 0 && selectedOnPageCount === pagedRunIds.length;
  const someOnPageSelected = selectedOnPageCount > 0 && selectedOnPageCount < pagedRunIds.length;
  const bulkSelection = useMemo(() => getBulkSelectionSummary(runs, selectedIds), [runs, selectedIds]);
  const hasActiveHistoryFilter =
    historyStatusFilter !== 'ALL' ||
    historyModeFilter !== 'ALL' ||
    historySearch.trim().length > 0 ||
    historySortBy !== 'newest';

  const toggleSelectAllOnPage = () => {
    setConfirmBulkDelete(false);
    if (pagedRunIds.length === 0) return;
    setSelectedIds((prev) => {
      if (allOnPageSelected) {
        const pageSet = new Set(pagedRunIds);
        return prev.filter((id) => !pageSet.has(id));
      }
      const next = new Set(prev);
      for (const id of pagedRunIds) next.add(id);
      return [...next];
    });
  };

  const comparison = useMemo(() => {
    if (compareIds.length < 2) return null;
    const rA = runs.find((r) => r.run_id === compareIds[0]) || null;
    const rB = runs.find((r) => r.run_id === compareIds[1]) || null;
    return computeRunComparison(rA, rB);
  }, [compareIds, runs]);
  const summary = selectedRun?.summary || selectedRun?.result?.summary || null;
  const trades = Array.isArray(selectedRun?.result?.trades) ? selectedRun.result.trades : [];
  const equityCurve = Array.isArray(selectedRun?.result?.equity_curve) ? selectedRun.result.equity_curve : [];

  const kpiCards = summary
    ? [
        { label: 'Net P&L', value: formatCurrency(summary.net_pnl, { signed: true }), color: summary.net_pnl >= 0 ? tokens.success.main : tokens.error.main },
        { label: 'Gross P&L', value: formatCurrency(summary.gross_pnl, { signed: true }) },
        { label: 'Est Fees / Interest', value: `${formatCurrency(summary.est_fees)} / ${formatCurrency(summary.interest_fees)}` },
        { label: 'Fee Drag', value: formatPercent(summary.fee_drag_pct, 3) },
        { label: 'Win Rate', value: formatPercent(summary.win_rate_pct, 1) },
        { label: 'Profit Factor', value: formatProfitFactor(summary.profit_factor) },
        { label: 'Max Drawdown', value: `${formatCurrency(summary.max_drawdown_usd)} (${formatPercent(summary.max_drawdown_pct)})`, color: summary.max_drawdown_usd > 0 ? tokens.error.main : undefined },
        { label: 'Executed / Filtered / No Data', value: `${summary.executed_trades ?? 0} / ${summary.filtered_out ?? 0} / ${summary.no_data ?? 0}` },
      ]
    : [];

  const isFullSystemMode = form.engine_mode === 'full_system';
  const hasOverrides = useMemo(
    () => hasStrategyOverrides(form, systemDefaults),
    [form, systemDefaults]
  );
  const equityLabelSuffix = systemDefaults.equity_source;
  const decisionLogRows = Array.isArray(selectedRun?.result?.decision_log) ? selectedRun.result.decision_log : [];
  const l0LogRows = useMemo(
    () => decisionLogRows.filter((row) => {
      const st = String(row?.stage || '');
      return st === 'L0' || st.startsWith('L0/');
    }),
    [decisionLogRows]
  );
  const l1L4LogRows = useMemo(
    () => decisionLogRows.filter((row) => {
      const st = String(row?.stage || '');
      return !(st === 'L0' || st.startsWith('L0/'));
    }),
    [decisionLogRows]
  );
  const activeLogSource = detailTab === 'log_l0' ? l0LogRows : l1L4LogRows;

  // Reset stale split-log tab when switching to a run that lacks those rows (no blank panel).
  useEffect(() => {
    if (detailTab === 'log_l0' && l0LogRows.length === 0) {
      setDetailTab('chart');
      setLogDecisionFilter('ALL');
      setLogSearch('');
    } else if (detailTab === 'log_l1_l4' && l1L4LogRows.length === 0) {
      setDetailTab('chart');
      setLogDecisionFilter('ALL');
      setLogSearch('');
    }
  }, [selectedRun?.run_id, detailTab, l0LogRows.length, l1L4LogRows.length]);

  useEffect(() => {
    setLogDecisionFilter('ALL');
    setLogSearch('');
  }, [selectedRun?.run_id]);
  const filteredDecisionLog = useMemo(() => {
    const q = logSearch.trim().toUpperCase();
    return activeLogSource.filter((row) => {
      if (logDecisionFilter !== 'ALL' && String(row.decision || '').toUpperCase() !== logDecisionFilter) {
        return false;
      }
      if (q && !String(row.symbol || '').toUpperCase().includes(q) && !String(row.reason || '').toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [activeLogSource, logDecisionFilter, logSearch]);

  const funnelStats = useMemo(() => {
    if (decisionLogRows.length === 0) return null;
    const entryRows = decisionLogRows.filter((d) => String(d.stage || '') !== 'EXIT');
    const uniqueScanned = new Set(entryRows.map((d) => `${d.ny_date || ''}|${d.symbol || ''}`));
    const uniqueL0Passed = new Set(
      entryRows
        .filter((d) => !String(d.stage || '').startsWith('L0') || d.stage === 'L0-L4')
        .map((d) => `${d.ny_date || ''}|${d.symbol || ''}`)
    );
    const buyDecisions = entryRows.filter((d) => d.decision === 'BUY').length;
    return {
      scanned: uniqueScanned.size,
      l0Passed: uniqueL0Passed.size,
      buyDecisions,
      executed: trades.length,
    };
  }, [decisionLogRows, trades.length]);

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700 }}>
            Backtest Lab
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {isFullSystemMode
              ? 'Full L0 → L4 simulation using current system setup, point-in-time news, and Moomoo fees.'
              : 'Read-only historical replay of saved orders/candidates against cached K-line bars.'}
          </Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Tooltip title="Cached bars stored in Moomoo OpenD backtest_cache.sqlite">
            <Chip
              size="small"
              variant="outlined"
              label={`Moomoo Cache: ${cacheStatus?.cache?.total_bars ?? '0'} bars`}
            />
          </Tooltip>
          <Chip
            size="small"
            color={cacheStatus?.quota?.status === 'HEALTHY' ? 'success' : 'default'}
            variant="outlined"
            label={
              cacheStatus?.quota?.remain_quota !== null && cacheStatus?.quota?.remain_quota !== undefined
                ? `OpenD Quota: ${cacheStatus.quota.remain_quota} left`
                : `OpenD Quota: ${cacheStatus?.quota?.status || 'UNKNOWN'}`
            }
          />
          <Tooltip title="Refresh runs & cache status">
            <IconButton
              size="small"
              onClick={() => {
                fetchRuns();
                fetchCacheStatus();
              }}
            >
              <RefreshIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      </Box>

      {errorMsg && (
        <Alert severity="error" onClose={() => setErrorMsg(null)}>
          {errorMsg}
        </Alert>
      )}
      {infoMsg && (
        <Alert severity="info" onClose={() => setInfoMsg(null)}>
          {infoMsg}
        </Alert>
      )}

      {/* Control Panel */}
      <Paper
        component="form"
        onSubmit={handleSubmit}
        sx={{
          p: 2.25,
          borderRadius: 2.5,
          border: `1px solid ${theme.palette.divider}`,
          display: 'flex',
          flexDirection: 'column',
          gap: 1.75,
        }}
      >
        {/* Engine Mode Switcher */}
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
          <SegmentedTabs
            value={form.engine_mode}
            onChange={(val) => setForm((prev) => ({
              ...prev,
              engine_mode: val,
              allow_fetch: false,
            }))}
            ariaLabel="Backtest engine mode"
            options={[
              { value: 'replay', label: 'Historical Replay (Orders / Candidates)', color: 'neutral' },
              { value: 'full_system', label: 'Full System Simulation (Relive Date L0→L4)', color: 'primary' },
            ]}
          />
        </Box>

        {/* Primary Inputs */}
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', md: form.engine_mode === 'full_system' ? 'repeat(5, 1fr)' : 'repeat(4, 1fr)' },
            gap: 1.5,
          }}
        >
          <TextField size="small" type="date" label="From (NY)" InputLabelProps={{ shrink: true }} inputProps={{ max: maxDate }} value={form.from_date} onChange={handleField('from_date')} />
          <TextField size="small" type="date" label="To (NY)" InputLabelProps={{ shrink: true }} inputProps={{ max: maxDate }} value={form.to_date} onChange={handleField('to_date')} />
          <TextField size="small" select label="Trading Mode" value={form.trading_mode} onChange={handleField('trading_mode')}>
            <MenuItem value="DAY">DAY</MenuItem>
            <MenuItem value="SWING">SWING</MenuItem>
          </TextField>
          {form.engine_mode !== 'full_system' && (
            <TextField size="small" select label="Source" value={form.source} onChange={handleField('source')}>
              <MenuItem value="orders">orders (paper_orders)</MenuItem>
              <MenuItem value="candidates">candidates (pipeline_candidates)</MenuItem>
            </TextField>
          )}
          {form.engine_mode === 'full_system' && (
            <>
              <TextField size="small" select label="K-Line Provider" value="moomoo_subscribed" disabled>
                <MenuItem value="moomoo_subscribed">Moomoo OpenD</MenuItem>
              </TextField>
              <TextField size="small" select label="Decision Engine" value={form.decision_engine} onChange={handleField('decision_engine')}>
                <MenuItem value="rule_based">Rule-Based (Fast)</MenuItem>
                <MenuItem value="llm">LLM (Paperclip / Live Model)</MenuItem>
              </TextField>
            </>
          )}
        </Box>

        {form.engine_mode === 'full_system' && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
              <TextField
                size="small"
                label="Tickers (optional, max 20, comma-separated)"
                placeholder="NVDA, MSFT, AAPL, PLTR"
                value={form.symbols}
                onChange={handleField('symbols')}
                sx={{ flex: 1, minWidth: 240 }}
              />
              <FormControlLabel
                control={<Switch checked={form.include_news} onChange={handleField('include_news')} size="small" />}
                label="Include historical news (strict <= cutoff)"
              />
            </Box>
            {form.decision_engine === 'llm' && (
              <Alert severity="warning" sx={{ py: 0.25 }}>
                Uses your live Paperclip <strong>Trade: Haziq</strong> agent automatically with <strong>unlimited LLM calls</strong> (no call cap; skips if Haziq is busy, and creates isolated cancelled <code>[BACKTEST]</code> issues). If <code>BACKTEST_LLM_*</code> env vars are set, that OpenAI-compat endpoint takes precedence (also unlimited). Warning: continuous intraday LLM runs can take a long time, incur API cost, contend with live <strong>Trade: Haziq</strong>, and block other queued backtest jobs (single worker).
              </Alert>
            )}
          </Box>
        )}

        {/* Configurable Strategy & Risk Settings (Default = Live Settings) */}
        <Box
          id="backtest-strategy-settings"
          sx={{
            p: 1.5,
            borderRadius: 2,
            border: `1px solid ${hasOverrides ? theme.palette.warning.main : theme.palette.divider}`,
            bgcolor: isDark ? 'rgba(255,255,255,0.02)' : 'rgba(15,23,42,0.02)',
            display: 'flex',
            flexDirection: 'column',
            gap: 1.5,
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                Strategy &amp; Risk Settings
              </Typography>
              <Chip
                size="small"
                color={hasOverrides ? 'warning' : 'success'}
                variant="outlined"
                label={hasOverrides ? 'Custom Override' : 'Live Default'}
                sx={{ height: 20, fontSize: '0.68rem', fontWeight: 700 }}
              />
            </Box>
            <Button
              id="btn-backtest-reset-live"
              size="small"
              variant="text"
              startIcon={<RestartAltIcon fontSize="small" />}
              disabled={!hasOverrides}
              onClick={handleResetToLive}
              sx={{ textTransform: 'none' }}
            >
              Reset to Live Settings
            </Button>
          </Box>

          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', md: 'repeat(3, 1fr)' },
              gap: 1.25,
            }}
          >
            <TextField
              id="backtest-input-min-rvol"
              size="small"
              type="number"
              label="Min RVOL"
              value={form.min_rvol}
              onChange={handleField('min_rvol')}
              placeholder="off"
              InputProps={{ inputProps: { min: 0, step: 'any' } }}
            />
            <TextField
              id="backtest-input-max-rvol"
              size="small"
              type="number"
              label="Max RVOL"
              value={form.max_rvol}
              onChange={handleField('max_rvol')}
              placeholder="off"
              helperText={isFullSystemMode ? '0.1 – 100.0' : 'Full System only'}
              InputProps={{ inputProps: { min: 0.1, max: 100, step: 'any' } }}
            />
            <TextField
              id="backtest-input-min-price"
              size="small"
              type="number"
              label="Min Price ($)"
              value={form.min_price}
              onChange={handleField('min_price')}
              helperText={isFullSystemMode ? '$5 – $10,000 (Rule 4)' : 'Full System only'}
              InputProps={{
                startAdornment: <InputAdornment position="start">$</InputAdornment>,
                inputProps: { min: 5, max: 10000, step: 'any' },
              }}
            />
            <TextField
              id="backtest-input-min-volume"
              size="small"
              type="number"
              label="Min ADV20 Volume"
              value={form.min_volume}
              onChange={handleField('min_volume')}
              helperText={isFullSystemMode ? '50,000 – 1B (L0)' : 'Full System only'}
              InputProps={{ inputProps: { min: 50000, max: 1000000000, step: 'any' } }}
            />
            <TextField
              id="backtest-input-max-candidates-per-lane"
              size="small"
              type="number"
              label="Max Candidates / Lane"
              value={form.max_candidates_per_lane}
              onChange={handleField('max_candidates_per_lane')}
              helperText={isFullSystemMode ? '1 – 20 per lane (dual-lane L0)' : 'Full System only'}
              InputProps={{ inputProps: { min: 1, max: 20, step: 1 } }}
            />
            <TextField
              id="backtest-input-scan-interval"
              size="small"
              type="number"
              label="Scan Interval (s)"
              value={form.scan_interval_seconds}
              onChange={handleField('scan_interval_seconds')}
              helperText={isFullSystemMode ? '60 – 3600s' : 'Full System only'}
              InputProps={{
                endAdornment: <InputAdornment position="end">s</InputAdornment>,
                inputProps: { min: 60, max: 3600, step: 30 },
              }}
            />
            <TextField
              id="backtest-input-entry-start"
              size="small"
              label="Entry Start (NY)"
              value={form.entry_start}
              onChange={handleField('entry_start')}
              placeholder={form.trading_mode === 'SWING' ? '09:30:00' : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_start : '09:45:00')}
              helperText="HH:MM:SS NY (blank = default)"
            />
            <TextField
              id="backtest-input-entry-cutoff"
              size="small"
              label="Entry Cutoff (NY)"
              value={form.entry_cutoff}
              onChange={handleField('entry_cutoff')}
              placeholder={form.trading_mode === 'SWING' ? '16:00:00' : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_cutoff : '14:45:00')}
              helperText="HH:MM:SS NY (blank = default)"
            />
          </Box>

          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Box>
              <FormControlLabel
                control={
                  <Switch
                    id="backtest-switch-mode-exit-enforcement"
                    size="small"
                    checked={Boolean(form.mode_exit_enforcement_enabled)}
                    onChange={handleField('mode_exit_enforcement_enabled')}
                    color="primary"
                  />
                }
                label={
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    Enforce Mode-Specific Exit Rules (DAY / SWING)
                  </Typography>
                }
              />
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', pl: 5 }}>
                {form.mode_exit_enforcement_enabled
                  ? 'Enabled: DAY 15:50 NY EOD close; SWING overnight hold.'
                  : 'Disabled: Legacy mode-agnostic exit behavior (no 15:50 NY time-exit).'}
              </Typography>
            </Box>

            <Box>
              <FormControlLabel
                control={
                  <Switch
                    id="backtest-switch-allow-scale-in"
                    size="small"
                    checked={form.allow_scale_in !== false}
                    onChange={handleField('allow_scale_in')}
                    color="primary"
                  />
                }
                label={
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    Allow Scale-In on Held Positions
                  </Typography>
                }
              />
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', pl: 5 }}>
                {form.allow_scale_in !== false
                  ? 'Enabled: Pipeline may add shares to an already held position.'
                  : 'Disabled: Blocks scale-in BUY signals for held symbols.'}
              </Typography>
            </Box>
          </Box>

          <Box
            sx={{
              p: 1.25,
              borderRadius: 1.5,
              border: `1px solid ${theme.palette.divider}`,
              bgcolor: isDark ? 'rgba(255,255,255,0.02)' : 'rgba(255,255,255,0.7)',
              display: 'flex',
              flexDirection: 'column',
              gap: 1,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                <Box
                  sx={{
                    width: 32,
                    height: 32,
                    borderRadius: '8px',
                    bgcolor: 'rgba(16,185,129,0.14)',
                    color: tokens.success.main,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                >
                  <AccountBalanceWalletIcon sx={{ fontSize: 18 }} />
                </Box>
                <Box>
                  <Typography variant="body2" sx={{ fontWeight: 700 }}>
                    Maximum Capital Ceiling (Limit Buying Power)
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Effective capital cap for simulation sizing &amp; risk audit (Full System mode)
                  </Typography>
                </Box>
              </Box>
              <Chip
                size="small"
                label={String(form.max_buying_power ?? '').trim()
                  ? formatCurrency(form.max_buying_power)
                  : `Live (${formatCurrency(systemDefaults.max_buying_power)})`}
                sx={{ fontWeight: 700, height: 22, fontSize: '0.72rem' }}
              />
            </Box>

            <TextField
              id="backtest-input-max-buying-power"
              size="small"
              fullWidth
              type="number"
              value={form.max_buying_power}
              onChange={handleField('max_buying_power')}
              helperText="Range: $50.00 – $100M. Does not modify live trading settings."
              InputProps={{
                startAdornment: <InputAdornment position="start">$</InputAdornment>,
                endAdornment: <InputAdornment position="end">USD</InputAdornment>,
                inputProps: { min: 50, max: 100000000, step: 50 },
              }}
            />

            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75 }}>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                Presets:
              </Typography>
              {[
                { label: '$10,000', val: '10000' },
                { label: '$25,000 (PDT)', val: '25000' },
                { label: '$50,000', val: '50000' },
                { label: '$100,000 (Default)', val: '100000' },
                { label: '$500,000', val: '500000' },
              ].map((p) => {
                const active = Number(form.max_buying_power) === Number(p.val);
                return (
                  <Chip
                    key={p.label}
                    size="small"
                    label={p.label}
                    clickable
                    variant={active ? 'filled' : 'outlined'}
                    color={active ? 'primary' : 'default'}
                    onClick={() => {
                      touchedFieldsRef.current.add('max_buying_power');
                      setForm((prev) => ({ ...prev, max_buying_power: p.val }));
                    }}
                  />
                );
              })}
            </Box>
          </Box>
        </Box>

        {/* Read-only Active Setup Summary (reflects current form including overrides) */}
        <Box
          id="backtest-system-strategy-summary"
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 0.75,
            px: 1.25,
            py: 1,
            borderRadius: 1.5,
            bgcolor: isDark ? 'rgba(255,255,255,0.03)' : 'rgba(15,23,42,0.03)',
            border: `1px solid ${theme.palette.divider}`,
          }}
        >
          <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.secondary', mr: 0.25 }}>
            Active Setup:
          </Typography>
          {!isFullSystemMode && (
            <Chip size="small" variant="outlined" label={`Source: ${form.source}`} />
          )}
          <Chip size="small" variant="outlined" label={`Mode: ${form.trading_mode}`} />
          <Chip size="small" variant="outlined" label={isFullSystemMode ? (form.interval || 'auto') : (form.interval || '5m')} />
          <Chip size="small" variant="outlined" label={`SL: ${safeNum(form.sl_pct, null) !== null ? `${(safeNum(form.sl_pct, 0) * 100).toFixed(1)}%` : '—'}`} />
          <Chip size="small" variant="outlined" label={`TP: ${safeNum(form.tp_pct, null) !== null ? `${(safeNum(form.tp_pct, 0) * 100).toFixed(1)}%` : '—'}`} />
          <Chip
            size="small"
            variant="outlined"
            label={`Eq: ${formatCurrency(form.starting_equity)} (${equityLabelSuffix})`}
          />
          <Chip
            size="small"
            variant="outlined"
            label={`RVOL: ${String(form.min_rvol ?? '').trim() && String(form.max_rvol ?? '').trim() ? `${String(form.min_rvol).trim()}–${String(form.max_rvol).trim()}` : String(form.min_rvol ?? '').trim() ? `>= ${String(form.min_rvol).trim()}` : String(form.max_rvol ?? '').trim() ? `<= ${String(form.max_rvol).trim()}` : 'off'}`}
          />
          <Chip size="small" variant="outlined" label={`MinPx: $${safeNum(form.min_price, 10)}`} />
          <Chip size="small" variant="outlined" label={`MinVol: ${safeNum(form.min_volume, 1000000).toLocaleString('en-US')}`} />
          <Chip size="small" variant="outlined" label={`Lane: ${safeNum(form.max_candidates_per_lane, 5)}/lane`} />
          <Chip size="small" variant="outlined" label={`Scan: ${safeNum(form.scan_interval_seconds, 300)}s`} />
          <Chip
            size="small"
            variant="outlined"
            label={`Window: ${String(form.entry_start || '').trim() || (form.trading_mode === 'SWING' ? '09:30:00' : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_start : '09:45:00'))}–${String(form.entry_cutoff || '').trim() || (form.trading_mode === 'SWING' ? '16:00:00' : (systemDefaults.active_mode === 'DAY' ? systemDefaults.entry_cutoff : '14:45:00'))} NY`}
          />
          <Chip
            size="small"
            variant="outlined"
            color={form.mode_exit_enforcement_enabled ? 'primary' : 'default'}
            label={`Exit Rules: ${form.mode_exit_enforcement_enabled ? 'ON' : 'OFF'}`}
          />
          <Chip
            size="small"
            variant="outlined"
            color={form.allow_scale_in !== false ? 'primary' : 'default'}
            label={`Scale-In: ${form.allow_scale_in !== false ? 'ON' : 'OFF'}`}
          />
          <Chip
            size="small"
            variant="outlined"
            label={`Cap: ${String(form.max_buying_power ?? '').trim()
              ? formatCurrency(form.max_buying_power)
              : `Live (${formatCurrency(systemDefaults.max_buying_power)})`}`}
          />
        </Box>

          {/* Actions */}
        <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
          <FormControlLabel
            control={<Switch checked={form.allow_fetch} onChange={handleField('allow_fetch')} size="small" />}
            label={
              form.engine_mode === 'replay'
                ? 'Allow live OpenD K-line fetch on cache miss (uses 30-day quota)'
                : 'Fetch fresh Moomoo K-line if not subscribed (OFF: subscribed only, 0 quota; ON: 30-day quota)'
            }
          />
          <Button
            type="submit"
            variant="contained"
            startIcon={submitting ? <CircularProgress size={16} color="inherit" /> : <PlayArrowIcon />}
            disabled={submitting}
          >
            {form.engine_mode === 'full_system' ? 'Run Full Simulation' : 'Run Backtest'}
          </Button>
        </Box>
      </Paper>

      {/* Run Comparison Card */}
      {comparison && (
        <Paper sx={{ p: 2, borderRadius: 2.5, border: `1px solid ${tokens.primary.main}` }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.5 }}>
            <CompareArrowsIcon fontSize="small" color="primary" />
            <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
              Compare Runs: {comparison.runAId} vs {comparison.runBId}
            </Typography>
          </Box>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(3, 1fr)' }, gap: 1.5 }}>
            {[
              ['Net P&L', comparison.net_pnl, (v) => formatCurrency(v, { signed: true }), (v) => formatCurrency(v, { signed: true })],
              ['Gross P&L', comparison.gross_pnl, (v) => formatCurrency(v, { signed: true }), (v) => formatCurrency(v, { signed: true })],
              ['Est Fees', comparison.est_fees, (v) => formatCurrency(v), (v) => formatCurrency(v, { signed: true })],
              ['Win Rate', comparison.win_rate_pct, (v) => formatPercent(v, 1), (v) => `${v >= 0 ? '+' : ''}${formatPercent(v, 1)}`],
              ['Max Drawdown', comparison.max_drawdown_usd, (v) => formatCurrency(v), (v) => formatCurrency(v, { signed: true })],
              ['Executed Trades', comparison.executed_trades, (v) => `${v}`, (v) => `${v >= 0 ? '+' : ''}${v}`],
            ].map(([label, metric, fmt, fmtDelta]) => (
              <Box key={label} sx={{ p: 1.25, borderRadius: 1.5, bgcolor: isDark ? 'rgba(255,255,255,0.03)' : 'rgba(15,23,42,0.03)' }}>
                <Typography variant="caption" color="text.secondary">{label}</Typography>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {fmt(metric.a)} → {fmt(metric.b)} ({fmtDelta(metric.delta)})
                </Typography>
              </Box>
            ))}
          </Box>
        </Paper>
      )}

      {/* Selected Run Header + Metadata + Funnel Strip + Tabs */}
      {selectedRun && (
        <>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
              Run {selectedRun.run_id}
            </Typography>
            <Chip size="small" label={selectedRun.status} color={getStatusChipColor(selectedRun.status)} />
            <Chip
              size="small"
              variant="outlined"
              color={selectedRun?.params?.engine_mode === 'full_system' ? 'primary' : 'default'}
              label={selectedRun?.params?.engine_mode === 'full_system' ? 'FULL SYSTEM' : 'REPLAY'}
            />
            {selectedRun?.params?.engine_mode === 'full_system' && (
              <>
                <Chip
                  size="small"
                  variant="outlined"
                  label={selectedRun?.params?.data_provider === 'moomoo_subscribed' ? 'Moomoo OpenD' : 'Yahoo'}
                />
                <Chip
                  size="small"
                  variant="outlined"
                  label={selectedRun?.params?.decision_engine === 'llm' ? 'LLM' : 'Rule-Based'}
                />
              </>
            )}
            {selectedRun?.params?.from_date && (
              <Chip
                size="small"
                variant="outlined"
                label={`${selectedRun.params.from_date} → ${selectedRun.params.to_date || selectedRun.params.from_date}`}
              />
            )}
            {selectedRun?.result?.meta?.llm_backend && (
              <Chip
                size="small"
                variant="outlined"
                color="info"
                label={`LLM: ${selectedRun.result.meta.llm_backend}`}
              />
            )}
            {(selectedRun.status === 'PENDING' || selectedRun.status === 'RUNNING') && (
              <>
                <CircularProgress size={16} />
                {(() => {
                  const isRunningReplay =
                    selectedRun.status === 'RUNNING' &&
                    String(selectedRun?.params?.engine_mode || 'replay').toLowerCase() !== 'full_system';
                  const isCancelRequested = Boolean(selectedRun?.progress?.cancel_requested);
                  return (
                    <Tooltip
                      title={
                        isRunningReplay
                          ? 'Running legacy replay runs cannot be cancelled mid-run'
                          : isCancelRequested
                          ? 'Cancellation already requested; stopping safely'
                          : 'Cancel this backtest run'
                      }
                      arrow
                    >
                      <span>
                        <Button
                          id="backtest-cancel-run-btn"
                          size="small"
                          color="error"
                          variant="outlined"
                          startIcon={<StopCircleIcon fontSize="small" />}
                          disabled={isRunningReplay || isCancelRequested || cancellingRunId === selectedRun.run_id}
                          onClick={() => handleCancelRun(selectedRun.run_id)}
                        >
                          {isCancelRequested ? 'Cancelling...' : 'Cancel Run'}
                        </Button>
                      </span>
                    </Tooltip>
                  );
                })()}
              </>
            )}
            {selectedRun.error && (
              <Typography variant="body2" color={selectedRun.status === 'CANCELLED' ? 'text.secondary' : 'error'}>
                {selectedRun.error}
              </Typography>
            )}
          </Box>

          {/* Live Backtest Progress Bar */}
          {(selectedRun.status === 'PENDING' || selectedRun.status === 'RUNNING') && (() => {
            const prog = selectedRun?.progress || selectedRun?.result?.meta?.progress || null;
            const rawPct = safeNum(prog?.progress_pct, null);
            const pct = rawPct !== null ? Math.max(0, Math.min(100, rawPct)) : null;
            const phase = String(prog?.phase || selectedRun.status || 'PENDING').toUpperCase();
            const simClock = prog?.sim_time
              ? String(prog.sim_time)
              : prog?.current_symbol
              ? String(prog.current_symbol)
              : '';
            const dayIdx = safeNum(prog?.day_index, null);
            const totalDays = safeNum(prog?.total_days, null);
            const llmCalls = safeNum(prog?.llm_calls_used, null);
            const openPos = safeNum(prog?.open_positions_count, null);
            return (
              <Paper
                id="backtest-live-progress"
                sx={{
                  px: 2,
                  py: 1.25,
                  borderRadius: 2,
                  border: `1px solid ${theme.palette.divider}`,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 0.75,
                }}
              >
                <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                  <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75 }}>
                    <Chip size="small" color={phase === 'CANCELLING' ? 'error' : 'warning'} variant="outlined" label={phase} />
                    {simClock && (
                      <Typography variant="caption" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                        {simClock}
                      </Typography>
                    )}
                    {dayIdx !== null && dayIdx > 0 && totalDays !== null && totalDays > 0 && (
                      <Typography variant="caption" color="text.secondary">
                        Day {dayIdx}/{totalDays}
                      </Typography>
                    )}
                    {openPos !== null && (
                      <Typography variant="caption" color="text.secondary">
                        Open: {openPos}
                      </Typography>
                    )}
                    {llmCalls !== null && llmCalls > 0 && (
                      <Typography variant="caption" color="text.secondary">
                        LLM Calls: {llmCalls}
                      </Typography>
                    )}
                  </Box>
                  <Typography variant="caption" sx={{ fontWeight: 700, fontFamily: 'monospace' }}>
                    {pct !== null ? `${pct.toFixed(1)}%` : 'Starting...'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant={pct !== null ? 'determinate' : 'indeterminate'}
                  value={pct !== null ? pct : 0}
                  color={phase === 'CANCELLING' ? 'error' : 'primary'}
                  sx={{ height: 8, borderRadius: 4 }}
                />
              </Paper>
            );
          })()}

          {/* Saved Run Parameters Snapshot */}
          {selectedRun?.params && (
            <Paper
              id="backtest-run-params"
              sx={{
                px: 2,
                py: 1.1,
                borderRadius: 2,
                border: `1px solid ${theme.palette.divider}`,
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: 0.75,
              }}
            >
              <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.secondary', mr: 0.25 }}>
                Run Params:
              </Typography>
              {selectedRun.params.engine_mode !== 'full_system' && (
                <Chip size="small" variant="outlined" label={`Source: ${selectedRun.params.source || 'orders'}`} />
              )}
              <Chip size="small" variant="outlined" label={`Mode: ${selectedRun.params.trading_mode || '—'}`} />
              <Chip size="small" variant="outlined" label={`Interval: ${selectedRun.params.interval || selectedRun.result?.meta?.interval || 'auto'}`} />
              <Chip
                size="small"
                variant="outlined"
                label={`SL: ${safeNum(selectedRun.params.sl_pct, null) !== null ? `${(safeNum(selectedRun.params.sl_pct, 0) * 100).toFixed(1)}%` : '—'}`}
              />
              <Chip
                size="small"
                variant="outlined"
                label={`TP: ${safeNum(selectedRun.params.tp_pct, null) !== null ? `${(safeNum(selectedRun.params.tp_pct, 0) * 100).toFixed(1)}%` : '—'}`}
              />
              <Chip size="small" variant="outlined" label={`Equity: ${formatCurrency(selectedRun.params.starting_equity)}`} />
              <Chip
                size="small"
                variant="outlined"
                label={`Slip: ${safeNum(selectedRun.params.slippage_bps, null) !== null ? `${safeNum(selectedRun.params.slippage_bps, 0)} bps` : '—'}`}
              />
              <Chip
                size="small"
                variant="outlined"
                label={`RVOL: ${safeNum(selectedRun.params.min_rvol, null) !== null ? `>= ${safeNum(selectedRun.params.min_rvol, 0)}` : 'off'}${safeNum(selectedRun.params.max_rvol, null) !== null ? ` <= ${safeNum(selectedRun.params.max_rvol, 0)}` : ''}`}
              />
              {safeNum(selectedRun.params.min_price, null) !== null && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`MinPx: $${safeNum(selectedRun.params.min_price, 5)}`}
                />
              )}
              {safeNum(selectedRun.params.min_volume, null) !== null && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`MinVol: ${safeNum(selectedRun.params.min_volume, 0).toLocaleString('en-US')}`}
                />
              )}
              <Chip
                size="small"
                variant="outlined"
                label={`Fetch: ${selectedRun.params.force_refresh ? 'fresh' : (selectedRun.params.allow_fetch ? 'on' : 'off')}`}
              />
              {safeNum(selectedRun.params.max_candidates_per_lane, null) !== null && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Lane: ${safeNum(selectedRun.params.max_candidates_per_lane, 5)}/lane`}
                />
              )}
              {selectedRun.params.mode_exit_enforcement_enabled !== null && selectedRun.params.mode_exit_enforcement_enabled !== undefined && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Exit Rules: ${selectedRun.params.mode_exit_enforcement_enabled ? 'ON' : 'OFF'}`}
                />
              )}
              {selectedRun.params.allow_scale_in !== null && selectedRun.params.allow_scale_in !== undefined && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Scale-In: ${selectedRun.params.allow_scale_in ? 'ON' : 'OFF'}`}
                />
              )}
              {(() => {
                const effCap = safeNum(
                  selectedRun.params.max_buying_power ?? selectedRun?.result?.meta?.screener_config_used?.max_buying_power,
                  null
                );
                return effCap !== null ? (
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`Cap: ${formatCurrency(effCap)}`}
                  />
                ) : null;
              })()}
              {safeNum(selectedRun.params.scan_interval_seconds, null) !== null && (
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Scan: ${safeNum(selectedRun.params.scan_interval_seconds, 300)}s`}
                />
              )}
              {(() => {
                const effStart = selectedRun.params.entry_start ?? selectedRun?.result?.meta?.entry_start;
                const effCutoff = selectedRun.params.entry_cutoff ?? selectedRun?.result?.meta?.entry_cutoff;
                return (effStart || effCutoff) ? (
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`Window: ${effStart || 'default'}–${effCutoff || 'default'} NY`}
                  />
                ) : null;
              })()}
              {selectedRun.params.engine_mode === 'full_system' && (
                <>
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`News: ${selectedRun.params.include_news ? 'on' : 'off'}`}
                  />
                  {safeNum(selectedRun.params.scan_interval_seconds, null) === null &&
                    selectedRun?.result?.meta?.screener_config_used?.scan_interval_seconds != null && (
                    <Chip
                      size="small"
                      variant="outlined"
                      label={`Scan: ${safeNum(selectedRun.result.meta.screener_config_used.scan_interval_seconds, 300)}s`}
                    />
                  )}
                  {Array.isArray(selectedRun.params.symbols) && selectedRun.params.symbols.length > 0 && (
                    <Tooltip title={selectedRun.params.symbols.join(', ')} arrow>
                      <Chip
                        size="small"
                        variant="outlined"
                        label={`Tickers: ${selectedRun.params.symbols.length}`}
                      />
                    </Tooltip>
                  )}
                </>
              )}
            </Paper>
          )}

          {/* Mini L0 -> L4 Funnel Strip */}
          {funnelStats && (
            <Paper
              id="backtest-funnel-strip"
              sx={{
                px: 2,
                py: 1.25,
                borderRadius: 2,
                border: `1px solid ${theme.palette.divider}`,
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 1.25,
              }}
            >
              <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}>
                <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.secondary' }}>
                  Funnel:
                </Typography>
                {selectedRun?.result?.meta?.l0_funnel && (
                  <>
                    <Chip size="small" variant="outlined" label={`${selectedRun.result.meta.l0_funnel.pool_size ?? 0} Pool`} />
                    <Typography variant="caption" color="text.secondary">→</Typography>
                    <Chip size="small" variant="outlined" label={`${selectedRun.result.meta.l0_funnel.stage2_quality_passed ?? 0} L0 Quality`} />
                    <Typography variant="caption" color="text.secondary">→</Typography>
                  </>
                )}
                <Chip size="small" variant="outlined" label={`${funnelStats.scanned} Scanned`} />
                <Typography variant="caption" color="text.secondary">→</Typography>
                <Chip size="small" variant="outlined" label={`${funnelStats.l0Passed} L0 Passed`} />
                <Typography variant="caption" color="text.secondary">→</Typography>
                <Chip size="small" variant="outlined" color="info" label={`${funnelStats.buyDecisions} BUY`} />
                <Typography variant="caption" color="text.secondary">→</Typography>
                <Chip size="small" color={funnelStats.executed > 0 ? 'success' : 'default'} label={`${funnelStats.executed} Executed`} />
              </Box>
              {selectedRun?.result?.news_audit && (
                <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
                  <Chip size="small" variant="outlined" label={`News Used: ${selectedRun.result.news_audit.used_news_count ?? 0}`} />
                  <Chip size="small" variant="outlined" color="warning" label={`Dropped Future News: ${selectedRun.result.news_audit.dropped_future_news ?? 0}`} />
                </Box>
              )}
            </Paper>
          )}

          {summary && summary.executed_trades === 0 && selectedRun.status !== 'PENDING' && selectedRun.status !== 'RUNNING' && (
            <Alert severity="warning">
              {selectedRun?.params?.allow_fetch
                ? `0 executed trades (${summary.no_data ?? 0} no_data, ${summary.filtered_out ?? 0} filtered_out). Check date range, filters, or K-line availability for these symbols.`
                : selectedRun?.params?.engine_mode === 'full_system'
                  ? `0 executed trades (${summary.no_data ?? 0} no_data, ${summary.filtered_out ?? 0} filtered_out). Turn on "Fetch fresh Moomoo K-line if not subscribed" to pull uncovered bars or check the L0 → L4 Decision Log below.`
                  : `0 executed trades (${summary.no_data ?? 0} no_data, ${summary.filtered_out ?? 0} filtered_out). Turn on "Allow live OpenD K-line fetch" to pull bars (uses 0-quota subscribe first).`}
            </Alert>
          )}

          {kpiCards.length > 0 && (
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, 1fr)' }, gap: 1.5 }}>
              {kpiCards.map((c) => (
                <Paper key={c.label} sx={{ p: 1.75, borderRadius: 2, border: `1px solid ${theme.palette.divider}` }}>
                  <Typography variant="caption" color="text.secondary">{c.label}</Typography>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, color: c.color || 'text.primary', mt: 0.25 }}>
                    {c.value}
                  </Typography>
                </Paper>
              ))}
            </Box>
          )}

          {/* Tabbed Run Details */}
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
            <SegmentedTabs
              value={detailTab}
              onChange={(nextTab) => {
                setDetailTab(nextTab);
                setLogDecisionFilter('ALL');
                setLogSearch('');
              }}
              ariaLabel="Run detail sections"
              options={[
                { value: 'chart', label: 'Equity Curve', color: 'primary' },
                ...(l0LogRows.length > 0
                  ? [{ value: 'log_l0', label: `L0 Log (${l0LogRows.length})`, color: 'info' }]
                  : []),
                ...(l1L4LogRows.length > 0
                  ? [{ value: 'log_l1_l4', label: `L1 → L4 Log (${l1L4LogRows.length})`, color: 'warning' }]
                  : []),
                { value: 'trades', label: `Trades (${trades.length})`, color: 'success' },
              ]}
            />
          </Box>

          {detailTab === 'chart' && (
            <Paper sx={{ p: 2, borderRadius: 2.5, border: `1px solid ${theme.palette.divider}` }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1 }}>
                Equity Curve
              </Typography>
              <EquityCurveChart equityCurve={equityCurve} isDark={isDark} tokens={tokens} />
            </Paper>
          )}

          {/* Full System L0 & L1->L4 Decision Logs (split tabs) */}
          {(detailTab === 'log_l0' || detailTab === 'log_l1_l4') && activeLogSource.length > 0 && (
            <Paper id="backtest-decision-log" sx={{ borderRadius: 2.5, border: `1px solid ${theme.palette.divider}`, overflow: 'hidden' }}>
              <Box sx={{ px: 2, py: 1.5, borderBottom: `1px solid ${theme.palette.divider}`, display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                    {detailTab === 'log_l0'
                      ? `L0 Screener Log (${filteredDecisionLog.length} / ${l0LogRows.length})`
                      : `L1 → L4 Pipeline Log (${filteredDecisionLog.length} / ${l1L4LogRows.length})`}
                  </Typography>
                  <SegmentedTabs
                    size="sm"
                    value={logDecisionFilter}
                    onChange={setLogDecisionFilter}
                    ariaLabel="Filter decision log"
                    options={[
                      { value: 'ALL', label: 'All', color: 'neutral' },
                      { value: 'BUY', label: 'BUY', color: 'success' },
                      { value: 'SELL', label: 'SELL', color: 'info' },
                      { value: 'SKIP', label: 'SKIP', color: 'neutral' },
                    ]}
                  />
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  <TextField
                    size="small"
                    placeholder="Search symbol or reason..."
                    value={logSearch}
                    onChange={(e) => setLogSearch(e.target.value)}
                    sx={{ minWidth: 200 }}
                  />
                  {selectedRun.result.news_audit && (
                    <Chip size="small" variant="outlined" color="warning" label={`Dropped Future News: ${selectedRun.result.news_audit.dropped_future_news ?? 0}`} />
                  )}
                </Box>
              </Box>
              <TableContainer sx={{ maxHeight: 380 }}>
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      <TableCell>Date</TableCell>
                      <TableCell>Time (NY)</TableCell>
                      <TableCell>Symbol</TableCell>
                      <TableCell>Stage</TableCell>
                      <TableCell>Decision</TableCell>
                      <TableCell>Reason</TableCell>
                      <TableCell align="right">News (Used/Drop)</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {filteredDecisionLog.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={7} align="center" sx={{ py: 3 }}>
                          <Typography variant="body2" color="text.secondary">
                            No decision log rows match this filter.
                          </Typography>
                        </TableCell>
                      </TableRow>
                    ) : (
                      filteredDecisionLog.map((d, idx) => (
                        <TableRow key={`${d.ny_date}-${d.sim_time || ''}-${d.symbol}-${idx}`} hover>
                          <TableCell>{d.ny_date}</TableCell>
                          <TableCell sx={{ fontVariantNumeric: 'tabular-nums' }}>{formatSimTimeNy(d.sim_time, '—')}</TableCell>
                          <TableCell sx={{ fontWeight: 600 }}>{d.symbol}</TableCell>
                          <TableCell>{d.stage}</TableCell>
                          <TableCell>
                            <Chip
                              size="small"
                              label={d.decision}
                              color={d.decision === 'BUY' ? 'success' : (d.decision === 'SELL' ? 'info' : 'default')}
                            />
                          </TableCell>
                          <TableCell sx={{ maxWidth: 340 }}>{d.reason}</TableCell>
                          <TableCell align="right">{d.news_used ?? 0} / {d.news_dropped_future ?? 0}</TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              </TableContainer>
            </Paper>
          )}

          {/* Trades Table */}
          {detailTab === 'trades' && (
          <Paper sx={{ borderRadius: 2.5, border: `1px solid ${theme.palette.divider}`, overflow: 'hidden' }}>
            <Box sx={{ px: 2, py: 1.5, borderBottom: `1px solid ${theme.palette.divider}` }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                Trades ({trades.length})
              </Typography>
            </Box>
            <TableContainer sx={{ maxHeight: 420 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell>Symbol</TableCell>
                    <TableCell>Side / Mode</TableCell>
                    <TableCell>Entry</TableCell>
                    <TableCell>Exit</TableCell>
                    <TableCell>Reason</TableCell>
                    <TableCell align="right">MFE / MAE</TableCell>
                    <TableCell align="right">Fees</TableCell>
                    <TableCell align="right">Net P&L</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {trades.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={8} align="center" sx={{ py: 3 }}>
                        <Typography variant="body2" color="text.secondary">
                          No trade rows for this run.
                        </Typography>
                      </TableCell>
                    </TableRow>
                  ) : (
                    trades.map((t, idx) => (
                      <TableRow key={`${t.ref_id}-${idx}`} hover>
                        <TableCell>
                          <Button
                            size="small"
                            variant="text"
                            sx={{ p: 0, minWidth: 0, fontWeight: 700, textTransform: 'none' }}
                            onClick={() => setDrawerStock({ symbol: t.symbol, name: t.symbol, price: t.entry_price })}
                          >
                            {t.symbol || '—'}
                          </Button>
                        </TableCell>
                        <TableCell>{t.position_side} / {t.trading_mode}</TableCell>
                        <TableCell>{formatCurrency(t.entry_price)}</TableCell>
                        <TableCell>{t.exit_price !== null && t.exit_price !== undefined ? formatCurrency(t.exit_price) : '—'}</TableCell>
                        <TableCell>
                          <Chip size="small" label={t.exit_reason || '—'} color={getExitReasonColor(t.exit_reason)} variant="outlined" />
                        </TableCell>
                        <TableCell align="right">{safeNum(t.mfe).toFixed(2)} / {safeNum(t.mae).toFixed(2)}</TableCell>
                        <TableCell align="right">{formatCurrency(safeNum(t.est_fees) + safeNum(t.interest_fee))}</TableCell>
                        <TableCell align="right" sx={{ fontWeight: 700, color: safeNum(t.net_pnl) >= 0 ? tokens.success.main : tokens.error.main }}>
                          {formatCurrency(t.net_pnl, { signed: true })}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
          )}
        </>
      )}

      {/* Run History Table */}
      <Paper id="backtest-run-history" sx={{ borderRadius: 2.5, border: `1px solid ${theme.palette.divider}`, overflow: 'hidden' }}>
        {/* Header & Quick Summary Strip */}
        <Box
          sx={{
            px: 2,
            py: 1.5,
            borderBottom: `1px solid ${theme.palette.divider}`,
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 1,
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
              Run History ({filteredRuns.length}
              {hasActiveHistoryFilter ? ` / ${runs.length}` : ''}
              {totalRuns > runs.length ? ` · ${totalRuns} total` : ''})
            </Typography>
            <Tooltip title={`${historySummary.profitable} profitable run(s)`}>
              <Chip size="small" variant="outlined" label={`Completed: ${historySummary.completed}`} color={historySummary.completed > 0 ? 'success' : 'default'} />
            </Tooltip>
            {historySummary.active > 0 && (
              <Chip size="small" variant="outlined" label={`Active: ${historySummary.active}`} color="warning" />
            )}
            {historySummary.failed > 0 && (
              <Chip size="small" variant="outlined" label={`Failed: ${historySummary.failed}`} color="error" />
            )}
            {historySummary.bestNetPnl !== null && (
              <Chip
                size="small"
                variant="outlined"
                color={historySummary.bestNetPnl >= 0 ? 'success' : 'error'}
                label={`Best P&L: ${formatCurrency(historySummary.bestNetPnl, { signed: true })}`}
              />
            )}
          </Box>
          <Typography variant="caption" color="text.secondary">
            Select 2 completed runs to compare KPI deltas
          </Typography>
        </Box>

        {/* Filter, Search & Sort Toolbar */}
        <Box
          sx={{
            px: 2,
            py: 1.25,
            borderBottom: `1px solid ${theme.palette.divider}`,
            bgcolor: isDark ? 'rgba(255,255,255,0.015)' : 'rgba(15,23,42,0.015)',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 1.25,
          }}
        >
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}>
            <SegmentedTabs
              size="sm"
              value={historyStatusFilter}
              onChange={handleHistoryStatusChange}
              ariaLabel="Filter run history by status"
              options={[
                { value: 'ALL', label: `All (${historySummary.total})`, color: 'neutral' },
                { value: 'COMPLETED', label: `Completed (${historySummary.completed})`, color: 'success' },
                { value: 'ACTIVE', label: `Active (${historySummary.active})`, color: 'warning' },
                { value: 'CANCELLED', label: `Cancelled (${historySummary.cancelled || 0})`, color: 'neutral' },
                { value: 'FAILED', label: `Failed (${historySummary.failed})`, color: 'error' },
              ]}
            />
            <TextField
              select
              size="small"
              label="Mode"
              value={historyModeFilter}
              onChange={(e) => handleHistoryModeChange(e.target.value)}
              sx={{ minWidth: 132 }}
            >
              <MenuItem value="ALL">All modes</MenuItem>
              <MenuItem value="full_system">Full System</MenuItem>
              <MenuItem value="replay">Replay</MenuItem>
            </TextField>
            <TextField
              select
              size="small"
              label="Sort"
              value={historySortBy}
              onChange={(e) => handleHistorySortChange(e.target.value)}
              sx={{ minWidth: 155 }}
            >
              <MenuItem value="newest">Newest first</MenuItem>
              <MenuItem value="oldest">Oldest first</MenuItem>
              <MenuItem value="pnl_desc">Highest Net P&L</MenuItem>
              <MenuItem value="pnl_asc">Lowest Net P&L</MenuItem>
              <MenuItem value="trades_desc">Most trades</MenuItem>
              <MenuItem value="win_rate_desc">Highest win rate</MenuItem>
            </TextField>
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', flex: { xs: '1 1 100%', md: '0 0 auto' } }}>
            <TextField
              size="small"
              placeholder="Search ID, symbol, date..."
              value={historySearch}
              onChange={(e) => handleHistorySearchChange(e.target.value)}
              sx={{ minWidth: { xs: '100%', sm: 240 } }}
              InputProps={{
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon fontSize="small" color="action" />
                  </InputAdornment>
                ),
                endAdornment: historySearch ? (
                  <InputAdornment position="end">
                    <IconButton size="small" aria-label="Clear search" onClick={() => handleHistorySearchChange('')}>
                      <ClearIcon fontSize="small" />
                    </IconButton>
                  </InputAdornment>
                ) : null,
              }}
            />
            {hasActiveHistoryFilter && (
              <Button
                size="small"
                variant="text"
                startIcon={<FilterListOffIcon fontSize="small" />}
                onClick={handleClearHistoryFilters}
              >
                Clear filters
              </Button>
            )}
          </Box>
        </Box>

        {/* Contextual Bulk Action Bar */}
        {bulkSelection.selectedCount > 0 && (
          <Box
            id="backtest-bulk-action-bar"
            sx={{
              px: 2,
              py: 1,
              borderBottom: `1px solid ${theme.palette.divider}`,
              bgcolor: isDark ? 'rgba(59,130,246,0.12)' : 'rgba(59,130,246,0.08)',
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 1,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="body2" sx={{ fontWeight: 700 }}>
                {bulkSelection.selectedCount} selected
              </Typography>
              {bulkSelection.activeIds.length > 0 && (
                <Chip
                  size="small"
                  color="warning"
                  variant="outlined"
                  label={`${bulkSelection.activeIds.length} active will be skipped`}
                />
              )}
              {bulkSelection.selectedCount < filteredRuns.length && allOnPageSelected && (
                <Button
                  size="small"
                  variant="text"
                  sx={{ textTransform: 'none' }}
                  onClick={() => {
                    setConfirmBulkDelete(false);
                    setSelectedIds(filteredRuns.map((r) => r.run_id));
                  }}
                >
                  Select all {filteredRuns.length} filtered
                </Button>
              )}
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Tooltip title={bulkSelection.canCompare ? 'Compare the 2 selected completed runs' : 'Select exactly 2 completed runs'}>
                <span>
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<CompareArrowsIcon fontSize="small" />}
                    disabled={!bulkSelection.canCompare || bulkDeleting}
                    onClick={handleCompareSelected}
                  >
                    {bulkSelection.canCompare
                      ? 'Compare Selected (2)'
                      : `Compare (${bulkSelection.completedIds.length}/2)`}
                  </Button>
                </span>
              </Tooltip>
              {confirmBulkDelete ? (
                <>
                  <Button
                    size="small"
                    variant="contained"
                    color="error"
                    disabled={bulkDeleting || !bulkSelection.canDelete}
                    startIcon={bulkDeleting ? <CircularProgress size={14} color="inherit" /> : <DeleteOutlineIcon fontSize="small" />}
                    onClick={handleBulkDelete}
                  >
                    {bulkDeleting ? 'Deleting...' : `Confirm Delete (${bulkSelection.deletableIds.length})`}
                  </Button>
                  <Button size="small" variant="text" disabled={bulkDeleting} onClick={resetBulkConfirm}>
                    Cancel
                  </Button>
                </>
              ) : (
                <Tooltip title={bulkSelection.canDelete ? `Delete ${bulkSelection.deletableIds.length} finished run(s)` : 'Selected runs are active and cannot be deleted'}>
                  <span>
                    <Button
                      size="small"
                      variant="outlined"
                      color="error"
                      disabled={!bulkSelection.canDelete || bulkDeleting}
                      startIcon={<DeleteOutlineIcon fontSize="small" />}
                      onClick={() => setConfirmBulkDelete(true)}
                    >
                      Delete Selected ({bulkSelection.deletableIds.length})
                    </Button>
                  </span>
                </Tooltip>
              )}
              <Button
                size="small"
                variant="text"
                disabled={bulkDeleting}
                onClick={() => {
                  setSelectedIds([]);
                  setConfirmBulkDelete(false);
                }}
              >
                Clear
              </Button>
            </Box>
          </Box>
        )}

        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell padding="checkbox">
                  <Tooltip title={allOnPageSelected ? 'Deselect all on this page' : 'Select all on this page'}>
                    <Checkbox
                      size="small"
                      inputProps={{ 'aria-label': 'Select all runs on page' }}
                      checked={allOnPageSelected}
                      indeterminate={someOnPageSelected}
                      disabled={pagedRunIds.length === 0 || bulkDeleting}
                      onChange={toggleSelectAllOnPage}
                    />
                  </Tooltip>
                </TableCell>
                <TableCell>Run / Created</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Range & Strategy</TableCell>
                <TableCell align="right">Trades</TableCell>
                <TableCell align="right">Win Rate</TableCell>
                <TableCell align="right">Net P&L</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loadingRuns && runs.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} align="center" sx={{ py: 4 }}>
                    <CircularProgress size={22} />
                  </TableCell>
                </TableRow>
              ) : runs.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} align="center" sx={{ py: 4 }}>
                    <Typography variant="body2" color="text.secondary">
                      No backtest runs yet. Submit parameters above to start.
                    </Typography>
                  </TableCell>
                </TableRow>
              ) : filteredRuns.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} align="center" sx={{ py: 4 }}>
                    <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
                      No runs match your current filters.
                    </Typography>
                    <Button size="small" variant="outlined" startIcon={<FilterListOffIcon fontSize="small" />} onClick={handleClearHistoryFilters}>
                      Reset filters
                    </Button>
                  </TableCell>
                </TableRow>
              ) : (
                pagedRuns.map((r) => {
                  const active = isRunActive(r.status);
                  const checked = selectedIds.includes(r.run_id);
                  const viewing = selectedRun?.run_id === r.run_id;
                  const compared = compareIds.includes(r.run_id);
                  const params = r.params || {};
                  const isFull = params.engine_mode === 'full_system';
                  const duration = computeRunDuration(r.started_at, r.finished_at);
                  const relTime = formatRelativeTime(r.created_at);
                  const hasSummary = Boolean(r.summary && typeof r.summary === 'object');
                  const netPnlNum = hasSummary ? safeNum(r.summary.net_pnl, 0) : 0;
                  const feesTotal = hasSummary ? safeNum(r.summary.est_fees, 0) + safeNum(r.summary.interest_fees, 0) : 0;
                  const symbols = Array.isArray(params.symbols) ? params.symbols : [];

                  return (
                    <TableRow
                      key={r.run_id}
                      hover
                      selected={checked || viewing}
                      sx={{
                        borderLeft: viewing ? `3px solid ${theme.palette.primary.main}` : '3px solid transparent',
                      }}
                    >
                      <TableCell padding="checkbox">
                        <Checkbox
                          size="small"
                          inputProps={{ 'aria-label': `Select run ${r.run_id}` }}
                          checked={checked}
                          disabled={bulkDeleting}
                          onChange={() => toggleSelectRow(r.run_id)}
                        />
                      </TableCell>
                      <TableCell>
                        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.25 }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                            <Button
                              size="small"
                              variant="text"
                              sx={{ p: 0, minWidth: 0, textTransform: 'none', fontWeight: 700, fontFamily: 'monospace' }}
                              onClick={() => loadRunDetail(r.run_id)}
                            >
                              {r.run_id}
                            </Button>
                            {compared && (
                              <Chip size="small" label="CMP" color="info" variant="outlined" sx={{ height: 18, fontSize: '0.65rem' }} />
                            )}
                          </Box>
                          <Typography variant="caption" color="text.secondary">
                            {relTime}
                            {duration !== '—' ? ` · ${duration}` : ''}
                          </Typography>
                        </Box>
                      </TableCell>
                      <TableCell>
                        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.35, alignItems: 'flex-start' }}>
                          <Tooltip title={(r.status === 'FAILED' || r.status === 'CANCELLED') && r.error ? String(r.error) : ''} arrow>
                            <Chip
                              size="small"
                              label={r.status}
                              color={getStatusChipColor(r.status)}
                              icon={active ? <CircularProgress size={12} color="inherit" /> : undefined}
                            />
                          </Tooltip>
                          {active && safeNum(r.progress?.progress_pct, null) !== null && (
                            <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>
                              {Math.max(0, Math.min(100, safeNum(r.progress?.progress_pct, 0))).toFixed(1)}%
                              {r.progress?.phase === 'CANCELLING' ? ' · cancelling' : ''}
                            </Typography>
                          )}
                        </Box>
                      </TableCell>
                      <TableCell>
                        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.4 }}>
                          <Typography variant="caption" sx={{ fontWeight: 600 }}>
                            {params.from_date || '—'} → {params.to_date || '—'}
                          </Typography>
                          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                            <Chip
                              size="small"
                              variant="outlined"
                              color={isFull ? 'primary' : 'default'}
                              label={isFull ? 'Full System' : 'Replay'}
                              sx={{ height: 20, fontSize: '0.68rem' }}
                            />
                            {isFull ? (
                              <>
                                <Chip
                                  size="small"
                                  variant="outlined"
                                  label={params.data_provider === 'moomoo_subscribed' ? 'Moomoo' : 'Yahoo'}
                                  sx={{ height: 20, fontSize: '0.68rem' }}
                                />
                                <Chip
                                  size="small"
                                  variant="outlined"
                                  label={params.decision_engine === 'llm' ? 'LLM' : 'Rule-Based'}
                                  sx={{ height: 20, fontSize: '0.68rem' }}
                                />
                              </>
                            ) : (
                              <>
                                <Chip size="small" variant="outlined" label={params.source || 'orders'} sx={{ height: 20, fontSize: '0.68rem' }} />
                                <Chip size="small" variant="outlined" label={params.trading_mode || 'ALL'} sx={{ height: 20, fontSize: '0.68rem' }} />
                              </>
                            )}
                            {params.interval && (
                              <Chip size="small" variant="outlined" label={params.interval} sx={{ height: 20, fontSize: '0.68rem' }} />
                            )}
                            {symbols.length > 0 && (
                              <Tooltip title={symbols.join(', ')} arrow>
                                <Chip size="small" variant="outlined" label={`${symbols.length} sym`} sx={{ height: 20, fontSize: '0.68rem' }} />
                              </Tooltip>
                            )}
                          </Box>
                        </Box>
                      </TableCell>
                      <TableCell align="right">
                        <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                          <Typography variant="body2" sx={{ fontWeight: 600 }}>
                            {hasSummary && r.summary.executed_trades !== null && r.summary.executed_trades !== undefined
                              ? safeNum(r.summary.executed_trades)
                              : '—'}
                          </Typography>
                          {hasSummary && (safeNum(r.summary.filtered_out) > 0 || safeNum(r.summary.no_data) > 0) && (
                            <Typography variant="caption" color="text.secondary">
                              {safeNum(r.summary.filtered_out)} flt · {safeNum(r.summary.no_data)} nd
                            </Typography>
                          )}
                        </Box>
                      </TableCell>
                      <TableCell align="right">
                        <Typography variant="body2">
                          {hasSummary ? formatPercent(r.summary.win_rate_pct, 1) : '—'}
                        </Typography>
                      </TableCell>
                      <TableCell align="right">
                        <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                          <Typography
                            variant="body2"
                            sx={{
                              fontWeight: 700,
                              color: hasSummary
                                ? (netPnlNum > 0 ? tokens.success.main : netPnlNum < 0 ? tokens.error.main : 'text.primary')
                                : 'text.secondary',
                            }}
                          >
                            {hasSummary ? formatCurrency(r.summary.net_pnl, { signed: true }) : '—'}
                          </Typography>
                          {hasSummary && (
                            <Typography variant="caption" color="text.secondary">
                              Fee {formatCurrency(feesTotal)}
                              {safeNum(r.summary.max_drawdown_usd) > 0 ? ` · DD ${formatCurrency(r.summary.max_drawdown_usd)}` : ''}
                            </Typography>
                          )}
                        </Box>
                      </TableCell>
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                        <Tooltip title="View run details">
                          <IconButton size="small" aria-label={`View run ${r.run_id}`} onClick={() => loadRunDetail(r.run_id)}>
                            <VisibilityIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip title={active ? 'Cannot delete active run' : 'Delete run'}>
                          <span>
                            <IconButton
                              size="small"
                              aria-label={`Delete run ${r.run_id}`}
                              disabled={active || bulkDeleting}
                              onClick={() => handleDelete(r.run_id)}
                            >
                              <DeleteOutlineIcon fontSize="small" />
                            </IconButton>
                          </span>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        </TableContainer>

        {/* Pagination & Server Load More */}
        {(filteredRuns.length > 0 || totalRuns > runs.length) && (
          <Box
            sx={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              px: 1,
              borderTop: `1px solid ${theme.palette.divider}`,
            }}
          >
            <Box sx={{ pl: 1, py: 0.75 }}>
              {totalRuns > runs.length && (
                <Button
                  size="small"
                  variant="outlined"
                  disabled={loadingMore}
                  startIcon={loadingMore ? <CircularProgress size={14} /> : undefined}
                  onClick={handleLoadMoreRuns}
                >
                  {loadingMore ? 'Loading...' : `Load more (${totalRuns - runs.length} remaining)`}
                </Button>
              )}
            </Box>
            <TablePagination
              component="div"
              count={filteredRuns.length}
              page={safeHistoryPage}
              onPageChange={(_, newPage) => setHistoryPage(newPage)}
              rowsPerPage={historyRowsPerPage}
              onRowsPerPageChange={(e) => {
                setHistoryRowsPerPage(parseInt(e.target.value, 10));
                setHistoryPage(0);
              }}
              rowsPerPageOptions={[10, 25, 50]}
            />
          </Box>
        )}
      </Paper>

      <KlineDrawer
        open={Boolean(drawerStock)}
        onClose={() => setDrawerStock(null)}
        stock={drawerStock}
        tradingMode={form?.trading_mode || systemDefaults?.trading_mode || 'DAY'}
      />
    </Box>
  );
}
