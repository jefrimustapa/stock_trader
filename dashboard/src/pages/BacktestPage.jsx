import React, { useState, useEffect, useCallback, useRef } from 'react';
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
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Checkbox,
  IconButton,
  Tooltip,
  useTheme,
} from '@mui/material';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import RefreshIcon from '@mui/icons-material/Refresh';
import CompareArrowsIcon from '@mui/icons-material/CompareArrows';
import { createChart, AreaSeries, ColorType, CrosshairMode } from 'lightweight-charts';
import { apiFetch } from '../utils/apiFetch';
import { getMoomooTokens } from '../theme';
import { KlineDrawer } from '../components/KlineDrawer';
import {
  buildBacktestPayload,
  computeRunComparison,
  normalizeEquityPoints,
  formatCurrency,
  formatPercent,
  formatProfitFactor,
} from '../utils/backtestHelpers';

function defaultDateRange() {
  const now = new Date();
  const to = now.toISOString().slice(0, 10);
  const fromDate = new Date(now.getTime() - 7 * 86400000);
  const from = fromDate.toISOString().slice(0, 10);
  return { from, to };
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
  const points = normalizeEquityPoints(equityCurve);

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
  }, [equityCurve, isDark, tokens.success.main, tokens.error.main]);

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

export function BacktestPage() {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const tokens = getMoomooTokens(theme.palette.mode);
  const initialDates = defaultDateRange();

  const [form, setForm] = useState({
    from_date: initialDates.from,
    to_date: initialDates.to,
    source: 'orders',
    trading_mode: 'ALL',
    interval: '5m',
    sl_pct: '0.02',
    tp_pct: '0.04',
    min_rvol: '',
    slippage_bps: '0',
    default_quantity: '10',
    starting_equity: '10000',
    allow_fetch: false,
    max_new_fetches: '20',
  });

  const [runs, setRuns] = useState([]);
  const [selectedRun, setSelectedRun] = useState(null);
  const [compareIds, setCompareIds] = useState([]);
  const [compareRuns, setCompareRuns] = useState([null, null]);
  const [cacheStatus, setCacheStatus] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);
  const [infoMsg, setInfoMsg] = useState(null);
  const [drawerStock, setDrawerStock] = useState(null);

  const pollTimerRef = useRef(null);

  const clearPoll = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const fetchCacheStatus = useCallback(async () => {
    try {
      const res = await apiFetch('/api/backtest/cache-status');
      if (res.ok) {
        setCacheStatus(await res.json());
      }
    } catch {
      // Non-fatal status bar refresh
    }
  }, []);

  const fetchRuns = useCallback(async () => {
    setLoadingRuns(true);
    try {
      const res = await apiFetch('/api/backtest/runs?limit=25&offset=0');
      if (res.ok) {
        const data = await res.json();
        setRuns(Array.isArray(data.runs) ? data.runs : []);
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to load backtest runs.');
    } finally {
      setLoadingRuns(false);
    }
  }, []);

  const loadRunDetail = useCallback(async (runId) => {
    try {
      const res = await apiFetch(`/api/backtest/runs/${encodeURIComponent(runId)}`);
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setErrorMsg(body?.error || `Failed to load run ${runId}.`);
        return null;
      }
      const detail = await res.json();
      setSelectedRun(detail);
      return detail;
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to load run detail.');
      return null;
    }
  }, []);

  useEffect(() => {
    fetchRuns();
    fetchCacheStatus();
    return () => clearPoll();
  }, [fetchRuns, fetchCacheStatus, clearPoll]);

  useEffect(() => {
    clearPoll();
    if (!selectedRun) return undefined;
    if (selectedRun.status !== 'PENDING' && selectedRun.status !== 'RUNNING') return undefined;

    pollTimerRef.current = setInterval(async () => {
      const updated = await loadRunDetail(selectedRun.run_id);
      if (updated && updated.status !== 'PENDING' && updated.status !== 'RUNNING') {
        clearPoll();
        fetchRuns();
        fetchCacheStatus();
      }
    }, 1500);

    return () => clearPoll();
  }, [selectedRun?.run_id, selectedRun?.status, loadRunDetail, fetchRuns, fetchCacheStatus, clearPoll]);

  const handleField = (key) => (e) => {
    const val = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setForm((prev) => ({ ...prev, [key]: val }));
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
      if (selectedRun?.run_id === runId) {
        clearPoll();
        setSelectedRun(null);
      }
      setCompareIds((prev) => prev.filter((id) => id !== runId));
      setInfoMsg(`Deleted run ${runId}.`);
      fetchRuns();
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to delete run.');
    }
  };

  const toggleCompare = (runId) => {
    setCompareIds((prev) => {
      if (prev.includes(runId)) return prev.filter((id) => id !== runId);
      if (prev.length >= 2) return [prev[1], runId];
      return [...prev, runId];
    });
  };

  useEffect(() => {
    let active = true;
    if (compareIds.length < 2) {
      setCompareRuns([null, null]);
      return undefined;
    }
    const rA = runs.find((r) => r.run_id === compareIds[0]) || null;
    const rB = runs.find((r) => r.run_id === compareIds[1]) || null;
    if (active) setCompareRuns([rA, rB]);
    return () => {
      active = false;
    };
  }, [compareIds, runs]);

  const comparison = computeRunComparison(compareRuns[0], compareRuns[1]);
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

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700 }}>
            Backtest Replay
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Read-only historical replay against cached K-line bars with Moomoo fees and overnight interest.
          </Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Chip
            size="small"
            variant="outlined"
            label={`Cache: ${cacheStatus?.cache?.total_bars ?? '—'} bars (${cacheStatus?.cache?.total_ranges ?? '—'} ranges)`}
          />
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
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', md: 'repeat(4, 1fr)' },
          gap: 1.5,
        }}
      >
        <TextField size="small" type="date" label="From (NY)" InputLabelProps={{ shrink: true }} value={form.from_date} onChange={handleField('from_date')} />
        <TextField size="small" type="date" label="To (NY)" InputLabelProps={{ shrink: true }} value={form.to_date} onChange={handleField('to_date')} />
        <TextField size="small" select label="Source" value={form.source} onChange={handleField('source')}>
          <MenuItem value="orders">orders (paper_orders)</MenuItem>
          <MenuItem value="candidates">candidates (pipeline_candidates)</MenuItem>
        </TextField>
        <TextField size="small" select label="Trading Mode" value={form.trading_mode} onChange={handleField('trading_mode')}>
          <MenuItem value="ALL">ALL</MenuItem>
          <MenuItem value="DAY">DAY</MenuItem>
          <MenuItem value="SWING">SWING</MenuItem>
        </TextField>
        <TextField size="small" select label="Interval" value={form.interval} onChange={handleField('interval')}>
          <MenuItem value="1m">1m</MenuItem>
          <MenuItem value="5m">5m</MenuItem>
          <MenuItem value="15m">15m</MenuItem>
          <MenuItem value="day">day (SWING only)</MenuItem>
        </TextField>
        <TextField size="small" label="SL Fraction (0-1)" value={form.sl_pct} onChange={handleField('sl_pct')} />
        <TextField size="small" label="TP Fraction (0-1)" value={form.tp_pct} onChange={handleField('tp_pct')} />
        <TextField size="small" label="Min RVOL (optional)" value={form.min_rvol} onChange={handleField('min_rvol')} />
        <TextField size="small" label="Slippage (bps)" value={form.slippage_bps} onChange={handleField('slippage_bps')} />
        <TextField size="small" label="Default Qty (candidates)" value={form.default_quantity} onChange={handleField('default_quantity')} />
        <TextField size="small" label="Starting Equity ($)" value={form.starting_equity} onChange={handleField('starting_equity')} />
        <TextField size="small" label="Max New Fetches (0-50)" value={form.max_new_fetches} onChange={handleField('max_new_fetches')} />
        <Box sx={{ gridColumn: { xs: '1 / -1' }, display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5, pt: 0.5 }}>
          <FormControlLabel
            control={<Switch checked={form.allow_fetch} onChange={handleField('allow_fetch')} size="small" />}
            label="Allow live OpenD K-line fetch on cache miss (uses 30-day quota)"
          />
          <Button
            type="submit"
            variant="contained"
            startIcon={submitting ? <CircularProgress size={16} color="inherit" /> : <PlayArrowIcon />}
            disabled={submitting}
          >
            Run Backtest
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
              ['Net P&L', comparison.net_pnl, (v) => formatCurrency(v, { signed: true })],
              ['Gross P&L', comparison.gross_pnl, (v) => formatCurrency(v, { signed: true })],
              ['Est Fees', comparison.est_fees, (v) => formatCurrency(v)],
              ['Win Rate', comparison.win_rate_pct, (v) => formatPercent(v, 1)],
              ['Max Drawdown', comparison.max_drawdown_usd, (v) => formatCurrency(v)],
              ['Executed Trades', comparison.executed_trades, (v) => `${v}`],
            ].map(([label, metric, fmt]) => (
              <Box key={label} sx={{ p: 1.25, borderRadius: 1.5, bgcolor: isDark ? 'rgba(255,255,255,0.03)' : 'rgba(15,23,42,0.03)' }}>
                <Typography variant="caption" color="text.secondary">{label}</Typography>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {fmt(metric.a)} → {fmt(metric.b)} ({metric.delta >= 0 ? '+' : ''}{metric.delta})
                </Typography>
              </Box>
            ))}
          </Box>
        </Paper>
      )}

      {/* Selected Run KPIs & Chart */}
      {selectedRun && (
        <>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
              Run {selectedRun.run_id}
            </Typography>
            <Chip size="small" label={selectedRun.status} color={getStatusChipColor(selectedRun.status)} />
            {(selectedRun.status === 'PENDING' || selectedRun.status === 'RUNNING') && (
              <CircularProgress size={16} />
            )}
            {selectedRun.error && (
              <Typography variant="body2" color="error">
                {selectedRun.error}
              </Typography>
            )}
          </Box>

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

          <Paper sx={{ p: 2, borderRadius: 2.5, border: `1px solid ${theme.palette.divider}` }}>
            <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1 }}>
              Equity Curve
            </Typography>
            <EquityCurveChart equityCurve={equityCurve} isDark={isDark} tokens={tokens} />
          </Paper>

          {/* Trades Table */}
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
                        <TableCell align="right">{Number(t.mfe || 0).toFixed(2)} / {Number(t.mae || 0).toFixed(2)}</TableCell>
                        <TableCell align="right">{formatCurrency(Number(t.est_fees || 0) + Number(t.interest_fee || 0))}</TableCell>
                        <TableCell align="right" sx={{ fontWeight: 700, color: Number(t.net_pnl || 0) >= 0 ? tokens.success.main : tokens.error.main }}>
                          {formatCurrency(t.net_pnl, { signed: true })}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        </>
      )}

      {/* Run History Table */}
      <Paper sx={{ borderRadius: 2.5, border: `1px solid ${theme.palette.divider}`, overflow: 'hidden' }}>
        <Box sx={{ px: 2, py: 1.5, borderBottom: `1px solid ${theme.palette.divider}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
            Run History ({runs.length})
          </Typography>
          <Typography variant="caption" color="text.secondary">
            Select 2 runs to compare KPI deltas
          </Typography>
        </Box>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell padding="checkbox">Cmp</TableCell>
                <TableCell>Run ID</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Range / Source</TableCell>
                <TableCell align="right">Trades</TableCell>
                <TableCell align="right">Net P&L</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loadingRuns && runs.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7} align="center" sx={{ py: 3 }}>
                    <CircularProgress size={20} />
                  </TableCell>
                </TableRow>
              ) : runs.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7} align="center" sx={{ py: 3 }}>
                    <Typography variant="body2" color="text.secondary">
                      No backtest runs yet. Submit parameters above to start.
                    </Typography>
                  </TableCell>
                </TableRow>
              ) : (
                runs.map((r) => (
                  <TableRow key={r.run_id} hover selected={selectedRun?.run_id === r.run_id}>
                    <TableCell padding="checkbox">
                      <Checkbox
                        size="small"
                        checked={compareIds.includes(r.run_id)}
                        disabled={r.status !== 'COMPLETED'}
                        onChange={() => toggleCompare(r.run_id)}
                      />
                    </TableCell>
                    <TableCell>
                      <Button size="small" variant="text" sx={{ p: 0, textTransform: 'none', fontWeight: 600 }} onClick={() => loadRunDetail(r.run_id)}>
                        {r.run_id}
                      </Button>
                    </TableCell>
                    <TableCell>
                      <Chip size="small" label={r.status} color={getStatusChipColor(r.status)} />
                    </TableCell>
                    <TableCell>
                      {r.params?.from_date || '—'} → {r.params?.to_date || '—'} ({r.params?.source || '—'})
                    </TableCell>
                    <TableCell align="right">{r.summary?.executed_trades ?? '—'}</TableCell>
                    <TableCell align="right">{r.summary ? formatCurrency(r.summary.net_pnl, { signed: true }) : '—'}</TableCell>
                    <TableCell align="right">
                      <Tooltip title={r.status === 'PENDING' || r.status === 'RUNNING' ? 'Cannot delete active run' : 'Delete run'}>
                        <span>
                          <IconButton
                            size="small"
                            disabled={r.status === 'PENDING' || r.status === 'RUNNING'}
                            onClick={() => handleDelete(r.run_id)}
                          >
                            <DeleteOutlineIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      <KlineDrawer
        open={Boolean(drawerStock)}
        onClose={() => setDrawerStock(null)}
        stock={drawerStock}
      />
    </Box>
  );
}
