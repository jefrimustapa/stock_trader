import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import {
  Box,
  Grid,
  Card,
  CardContent,
  Typography,
  Button,
  ButtonGroup,
  Chip,
  Stack,
  TextField,
  Autocomplete,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
  TablePagination,
  CircularProgress,
  Alert,
  Tooltip,
  useTheme,
} from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import RefreshIcon from '@mui/icons-material/Refresh';
import FilterAltOffIcon from '@mui/icons-material/FilterAltOff';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import { createChart, AreaSeries, ColorType, CrosshairMode } from 'lightweight-charts';
import { apiFetch } from '../utils/apiFetch';
import { getMoomooTokens, sneatTokens } from '../theme';
import {
  filterTrades,
  computeKpis,
  buildEquityCurve,
  buildPeriodPnlSeries,
  buildSymbolPnlRanking,
  buildExitTriggerBreakdown,
  sortTrades,
  tradesToCsv,
  getTradeNetPnl,
  getTradeNetPnlPct,
  getTradeEntryPrice,
  getTradeExitPrice,
  getTradeMode,
  getTradeSourceCategory,
  getTradeExitTrigger,
} from '../utils/pnlAnalytics';

const DATE_PRESETS = [
  { id: 'TODAY', label: 'Today' },
  { id: '7D', label: '7D' },
  { id: '30D', label: '30D' },
  { id: 'MTD', label: 'MTD' },
  { id: 'YTD', label: 'YTD' },
  { id: 'ALL', label: 'All Time' },
  { id: 'CUSTOM', label: 'Custom' },
];

function formatUsd(val, showSign = false) {
  const num = Number(val || 0);
  if (!Number.isFinite(num)) return '$0.00';
  const sign = num < 0 ? '-' : showSign && num > 0 ? '+' : '';
  return `${sign}$${Math.abs(num).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatDateTime(iso) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: '2-digit',
    year: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function EquityCurveChart({ data, isDark }) {
  const containerRef = useRef(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !data || data.length === 0) return;

    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const chart = createChart(el, {
      width: el.clientWidth || 500,
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: tokens.surface.textSecondary,
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(42, 45, 53, 0.7)' : 'rgba(229, 231, 235, 0.8)' },
        horzLines: { color: isDark ? 'rgba(42, 45, 53, 0.7)' : 'rgba(229, 231, 235, 0.8)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: '#FF6B00' },
        horzLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: '#FF6B00' },
      },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: true },
    });

    const lastVal = data[data.length - 1]?.value ?? 0;
    const isPositive = lastVal >= 0;
    const lineColor = isPositive ? tokens.success.main : tokens.error.main;

    const series = chart.addSeries(AreaSeries, {
      lineColor,
      topColor: isPositive
        ? (isDark ? 'rgba(0, 192, 135, 0.32)' : 'rgba(0, 184, 124, 0.28)')
        : (isDark ? 'rgba(246, 70, 93, 0.32)' : 'rgba(230, 57, 80, 0.28)'),
      bottomColor: isPositive
        ? (isDark ? 'rgba(0, 192, 135, 0.02)' : 'rgba(0, 184, 124, 0.02)')
        : (isDark ? 'rgba(246, 70, 93, 0.02)' : 'rgba(230, 57, 80, 0.02)'),
      lineWidth: 2,
    });

    series.setData(data.map((d) => ({ time: d.time, value: d.value })));
    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [data, isDark]);

  if (!data || data.length === 0) {
    return (
      <Box sx={{ height: 260, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No closed trades in selected range
        </Typography>
      </Box>
    );
  }

  return <Box ref={containerRef} sx={{ width: '100%', height: 260 }} />;
}

function PeriodPnlBarChart({ series, isDark }) {
  if (!series || series.length === 0) {
    return (
      <Box sx={{ height: 260, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No period P/L data available
        </Typography>
      </Box>
    );
  }

  const maxAbs = Math.max(1, ...series.map((s) => Math.abs(s.pnl)));
  const chartHeight = 220;
  const zeroY = chartHeight / 2;
  const barMaxHeight = chartHeight / 2 - 18;
  const visible = series.slice(-24);

  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
  return (
    <Box sx={{ width: '100%', height: 260, display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
      <Box
        sx={{
          position: 'relative',
          height: chartHeight,
          display: 'flex',
          alignItems: 'center',
          gap: '4px',
          px: 1,
          borderBottom: `1px solid ${tokens.surface.border}`,
        }}
      >
        <Box
          sx={{
            position: 'absolute',
            left: 0,
            right: 0,
            top: `${zeroY}px`,
            borderTop: `1px dashed ${isDark ? 'rgba(255,255,255,0.2)' : 'rgba(67,89,113,0.25)'}`,
            pointerEvents: 'none',
          }}
        />
        {visible.map((item) => {
          const isPos = item.pnl >= 0;
          const h = Math.max(3, Math.round((Math.abs(item.pnl) / maxAbs) * barMaxHeight));
          const color = isPos ? tokens.success.main : tokens.error.main;
          return (
            <Tooltip
              key={item.period}
              title={`${item.period}: ${formatUsd(item.pnl, true)} (${item.tradesCount} trades, ${item.wins}W/${item.losses}L)`}
              arrow
            >
              <Box
                sx={{
                  flex: 1,
                  minWidth: 8,
                  height: chartHeight,
                  position: 'relative',
                  cursor: 'pointer',
                }}
              >
                <Box
                  sx={{
                    position: 'absolute',
                    left: '15%',
                    right: '15%',
                    height: `${h}px`,
                    top: isPos ? `${zeroY - h}px` : `${zeroY}px`,
                    bgcolor: color,
                    borderRadius: isPos ? '3px 3px 0 0' : '0 0 3px 3px',
                    opacity: 0.9,
                    transition: 'opacity 0.15s',
                    '&:hover': { opacity: 1 },
                  }}
                />
              </Box>
            </Tooltip>
          );
        })}
      </Box>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', px: 1, pt: 0.5 }}>
        <Typography variant="caption" color="text.secondary">
          {visible[0]?.period}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          Showing {visible.length} of {series.length} periods
        </Typography>
        <Typography variant="caption" color="text.secondary">
          {visible[visible.length - 1]?.period}
        </Typography>
      </Box>
    </Box>
  );
}

export function AnalyticsPage() {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [rawTrades, setRawTrades] = useState([]);
  const [unrealizedData, setUnrealizedData] = useState({});

  // Filters
  const [datePreset, setDatePreset] = useState('ALL');
  const [customStart, setCustomStart] = useState('');
  const [customEnd, setCustomEnd] = useState('');
  const [selectedSymbols, setSelectedSymbols] = useState([]);
  const [modeFilter, setModeFilter] = useState('ALL');
  const [sourceFilter, setSourceFilter] = useState('ALL');
  const [outcomeFilter, setOutcomeFilter] = useState('ALL');
  const [periodGranularity, setPeriodGranularity] = useState('daily');

  // Table sort & pagination
  const [sortBy, setSortBy] = useState('exit_date');
  const [sortDir, setSortDir] = useState('desc');
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(15);

  const fetchAnalytics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch('/api/analytics/pnl');
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.error || `HTTP ${res.status}`);
      }
      const json = await res.json();
      setRawTrades(Array.isArray(json.trades) ? json.trades : []);
      setUnrealizedData(json.unrealized_pnl || {});
    } catch (err) {
      setError(err.message || 'Failed to load P/L analytics');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAnalytics();
  }, [fetchAnalytics]);

  const availableSymbols = useMemo(() => {
    const set = new Set();
    for (const t of rawTrades) {
      if (t?.symbol) set.add(String(t.symbol).toUpperCase());
    }
    return Array.from(set).sort();
  }, [rawTrades]);

  const filteredTrades = useMemo(
    () =>
      filterTrades(rawTrades, {
        datePreset,
        customStart,
        customEnd,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
      }),
    [rawTrades, datePreset, customStart, customEnd, selectedSymbols, modeFilter, sourceFilter, outcomeFilter]
  );

  const kpis = useMemo(() => computeKpis(filteredTrades, unrealizedData), [filteredTrades, unrealizedData]);
  const equityCurve = useMemo(() => buildEquityCurve(filteredTrades), [filteredTrades]);
  const periodSeries = useMemo(
    () => buildPeriodPnlSeries(filteredTrades, periodGranularity),
    [filteredTrades, periodGranularity]
  );
  const symbolRanking = useMemo(() => buildSymbolPnlRanking(filteredTrades), [filteredTrades]);
  const exitBreakdown = useMemo(() => buildExitTriggerBreakdown(filteredTrades), [filteredTrades]);
  const sortedTrades = useMemo(
    () => sortTrades(filteredTrades, sortBy, sortDir),
    [filteredTrades, sortBy, sortDir]
  );

  const paginatedTrades = useMemo(
    () => sortedTrades.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage),
    [sortedTrades, page, rowsPerPage]
  );

  useEffect(() => {
    setPage(0);
  }, [datePreset, customStart, customEnd, selectedSymbols, modeFilter, sourceFilter, outcomeFilter]);

  const handleSort = (col) => {
    if (sortBy === col) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
  };

  const handleResetFilters = () => {
    setDatePreset('ALL');
    setCustomStart('');
    setCustomEnd('');
    setSelectedSymbols([]);
    setModeFilter('ALL');
    setSourceFilter('ALL');
    setOutcomeFilter('ALL');
  };

  const handleExportCsv = () => {
    const csv = tradesToCsv(sortedTrades);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `stock_trader_pnl_ledger_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const maxSymbolAbs = Math.max(1, ...symbolRanking.map((s) => Math.abs(s.pnl)));
  const topAndWorstSymbols = useMemo(() => {
    if (symbolRanking.length <= 10) return symbolRanking;
    return [...symbolRanking.slice(0, 5), ...symbolRanking.slice(-5)];
  }, [symbolRanking]);

  return (
    <Box data-testid="analytics-page" sx={{ pb: 4 }}>
      {/* Header */}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2, mb: 3 }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 1 }}>
            <ShowChartIcon color="primary" />
            Profit &amp; Loss (P/L) Analytics
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Realized &amp; unrealized performance, strategy attribution, and trade ledger
          </Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          <Button
            variant="outlined"
            size="small"
            startIcon={<RefreshIcon />}
            onClick={fetchAnalytics}
            disabled={loading}
          >
            Refresh
          </Button>
          <Button
            data-testid="export-csv-btn"
            variant="contained"
            size="small"
            startIcon={<DownloadIcon />}
            onClick={handleExportCsv}
            disabled={sortedTrades.length === 0}
          >
            Export CSV
          </Button>
        </Stack>
      </Box>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* Top Row: 6 KPI Cards */}
      <Grid container spacing={2} sx={{ mb: 3 }}>
        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-net-realized" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                NET REALIZED P/L
              </Typography>
              <Typography
                variant="h6"
                sx={{
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.netRealizedPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                }}
              >
                {formatUsd(kpis.netRealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block">
                {kpis.netRealizedPnlPct >= 0 ? '+' : ''}
                {kpis.netRealizedPnlPct.toFixed(2)}% net return
              </Typography>
              <Typography variant="caption" color="text.secondary" data-testid="kpi-gross-realized" display="block">
                Gross: {formatUsd(kpis.grossRealizedPnl, true)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-unrealized" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                UNREALIZED P/L
              </Typography>
              <Typography
                variant="h6"
                sx={{
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.unrealizedPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                }}
              >
                {formatUsd(kpis.unrealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {kpis.openPositionsCount} open ({kpis.unrealizedPnlPct >= 0 ? '+' : ''}
                {kpis.unrealizedPnlPct.toFixed(2)}%)
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-win-rate" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                WIN RATE
              </Typography>
              <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                {kpis.winRate.toFixed(1)}%
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {kpis.winnersCount}W / {kpis.losersCount}L ({kpis.evenCount}E)
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-profit-factor" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                PROFIT FACTOR
              </Typography>
              <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                {kpis.profitFactor === Infinity ? '∞' : Number(kpis.profitFactor).toFixed(2)}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                +{formatUsd(kpis.grossProfit)} / -{formatUsd(kpis.grossLoss)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-avg-win-loss" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                AVG WIN / AVG LOSS
              </Typography>
              <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, fontSize: '1.05rem' }}>
                <Box component="span" sx={{ color: sneatTokens.success.main }}>
                  {formatUsd(kpis.avgWin)}
                </Box>
                {' / '}
                <Box component="span" sx={{ color: sneatTokens.error.main }}>
                  {formatUsd(kpis.avgLoss)}
                </Box>
              </Typography>
              <Typography variant="caption" color="text.secondary">
                R:R {kpis.riskRewardRatio === Infinity ? '∞' : `${Number(kpis.riskRewardRatio).toFixed(2)} : 1`}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={2}>
          <Card data-testid="kpi-card-trades-fees" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                TRADES &amp; FEES
              </Typography>
              <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                {kpis.totalTrades} trades
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block">
                Total fees: {formatUsd(kpis.totalFees)}
              </Typography>
              <Typography
                variant="caption"
                data-testid="kpi-fee-drag-pct"
                display="block"
                sx={{ color: kpis.feeDragPct > 2 ? sneatTokens.error.main : 'text.secondary', fontWeight: 600 }}
              >
                Fee Drag: {kpis.feeDragPct.toFixed(2)}%
              </Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* Filter Bar */}
      <Card sx={{ mb: 3 }}>
        <CardContent>
          <Stack spacing={2}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
              <ButtonGroup size="small" variant="outlined" data-testid="filter-date-presets">
                {DATE_PRESETS.map((p) => (
                  <Button
                    key={p.id}
                    data-testid={`filter-date-${p.id.toLowerCase()}`}
                    variant={datePreset === p.id ? 'contained' : 'outlined'}
                    onClick={() => setDatePreset(p.id)}
                  >
                    {p.label}
                  </Button>
                ))}
              </ButtonGroup>

              {datePreset === 'CUSTOM' && (
                <Stack direction="row" spacing={1} alignItems="center">
                  <TextField
                    size="small"
                    type="date"
                    label="Start"
                    InputLabelProps={{ shrink: true }}
                    value={customStart}
                    onChange={(e) => setCustomStart(e.target.value)}
                    inputProps={{ 'data-testid': 'filter-custom-start' }}
                  />
                  <TextField
                    size="small"
                    type="date"
                    label="End"
                    InputLabelProps={{ shrink: true }}
                    value={customEnd}
                    onChange={(e) => setCustomEnd(e.target.value)}
                    inputProps={{ 'data-testid': 'filter-custom-end' }}
                  />
                </Stack>
              )}

              <Button
                size="small"
                color="inherit"
                startIcon={<FilterAltOffIcon />}
                onClick={handleResetFilters}
                data-testid="filter-reset-btn"
              >
                Reset Filters
              </Button>
            </Box>

            <Grid container spacing={2}>
              <Grid item xs={12} md={4}>
                <Autocomplete
                  multiple
                  size="small"
                  options={availableSymbols}
                  value={selectedSymbols}
                  onChange={(_, val) => setSelectedSymbols(val)}
                  limitTags={2}
                  renderInput={(params) => (
                    <TextField
                      {...params}
                      label="Symbols (e.g. US.JAN, US.SMA)"
                      placeholder="All symbols"
                    />
                  )}
                />
              </Grid>

              <Grid item xs={12} sm={4} md={2.5}>
                <FormControl fullWidth size="small">
                  <InputLabel>Mode</InputLabel>
                  <Select
                    value={modeFilter}
                    label="Mode"
                    onChange={(e) => setModeFilter(e.target.value)}
                    data-testid="filter-mode-select"
                  >
                    <MenuItem value="ALL">All Modes</MenuItem>
                    <MenuItem value="DAY">DAY</MenuItem>
                    <MenuItem value="SWING">SWING</MenuItem>
                  </Select>
                </FormControl>
              </Grid>

              <Grid item xs={12} sm={4} md={3}>
                <FormControl fullWidth size="small">
                  <InputLabel>Order Source</InputLabel>
                  <Select
                    value={sourceFilter}
                    label="Order Source"
                    onChange={(e) => setSourceFilter(e.target.value)}
                    data-testid="filter-source-select"
                  >
                    <MenuItem value="ALL">All Sources</MenuItem>
                    <MenuItem value="AUTOMATED">Automated System</MenuItem>
                    <MenuItem value="MANUAL">Manual Moomoo</MenuItem>
                  </Select>
                </FormControl>
              </Grid>

              <Grid item xs={12} sm={4} md={2.5}>
                <FormControl fullWidth size="small">
                  <InputLabel>Outcome</InputLabel>
                  <Select
                    value={outcomeFilter}
                    label="Outcome"
                    onChange={(e) => setOutcomeFilter(e.target.value)}
                    data-testid="filter-outcome-select"
                  >
                    <MenuItem value="ALL">All Trades</MenuItem>
                    <MenuItem value="WINNERS">Winners Only</MenuItem>
                    <MenuItem value="LOSERS">Losers Only</MenuItem>
                  </Select>
                </FormControl>
              </Grid>
            </Grid>
          </Stack>
        </CardContent>
      </Card>

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
          <CircularProgress />
        </Box>
      ) : filteredTrades.length === 0 ? (
        <Card data-testid="analytics-empty-state" sx={{ py: 6, textAlign: 'center', mb: 3 }}>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              No Closed Trades Match Your Filters
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Try widening your date range, clearing symbol filters, or switching outcome criteria.
            </Typography>
            <Button variant="outlined" startIcon={<FilterAltOffIcon />} onClick={handleResetFilters}>
              Reset All Filters
            </Button>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* Charts Grid */}
          <Grid container spacing={2.5} sx={{ mb: 3 }}>
            {/* 1. Cumulative P/L Equity Curve */}
            <Grid item xs={12} lg={6}>
              <Card data-testid="chart-equity-curve" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>
                    Cumulative P/L Equity Curve
                  </Typography>
                  <EquityCurveChart data={equityCurve} isDark={isDark} />
                </CardContent>
              </Card>
            </Grid>

            {/* 2. Daily / Monthly P/L Breakdown */}
            <Grid item xs={12} lg={6}>
              <Card data-testid="chart-period-pnl" sx={{ height: '100%' }}>
                <CardContent>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                      {periodGranularity === 'monthly' ? 'Monthly' : 'Daily'} P/L Breakdown
                    </Typography>
                    <ButtonGroup size="small">
                      <Button
                        variant={periodGranularity === 'daily' ? 'contained' : 'outlined'}
                        onClick={() => setPeriodGranularity('daily')}
                      >
                        Daily
                      </Button>
                      <Button
                        variant={periodGranularity === 'monthly' ? 'contained' : 'outlined'}
                        onClick={() => setPeriodGranularity('monthly')}
                      >
                        Monthly
                      </Button>
                    </ButtonGroup>
                  </Box>
                  <PeriodPnlBarChart series={periodSeries} isDark={isDark} />
                </CardContent>
              </Card>
            </Grid>

            {/* 3. P/L by Symbol */}
            <Grid item xs={12} lg={6}>
              <Card data-testid="chart-symbol-pnl" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 2 }}>
                    P/L by Symbol (Top &amp; Worst)
                  </Typography>
                  <Stack spacing={1.25}>
                    {topAndWorstSymbols.map((item) => {
                      const pctWidth = Math.max(4, Math.round((Math.abs(item.pnl) / maxSymbolAbs) * 100));
                      const isPos = item.pnl >= 0;
                      return (
                        <Box key={item.symbol}>
                          <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.25 }}>
                            <Typography variant="body2" sx={{ fontWeight: 600 }}>
                              {item.symbol}{' '}
                              <Typography component="span" variant="caption" color="text.secondary">
                                ({item.tradesCount} trades)
                              </Typography>
                            </Typography>
                            <Typography
                              variant="body2"
                              sx={{ fontWeight: 700, color: isPos ? sneatTokens.success.main : sneatTokens.error.main }}
                            >
                              {formatUsd(item.pnl, true)}
                            </Typography>
                          </Box>
                          <Box sx={{ width: '100%', height: 8, bgcolor: isDark ? 'rgba(255,255,255,0.06)' : 'rgba(67,89,113,0.08)', borderRadius: 1 }}>
                            <Box
                              sx={{
                                width: `${pctWidth}%`,
                                height: '100%',
                                bgcolor: isPos ? sneatTokens.success.main : sneatTokens.error.main,
                                borderRadius: 1,
                              }}
                            />
                          </Box>
                        </Box>
                      );
                    })}
                  </Stack>
                </CardContent>
              </Card>
            </Grid>

            {/* 4. Win/Loss & Exit Reason Distribution */}
            <Grid item xs={12} lg={6}>
              <Card data-testid="chart-exit-distribution" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1.5 }}>
                    Win/Loss &amp; Exit Reason Distribution
                  </Typography>

                  {/* Win/Loss Ratio Bar */}
                  <Box sx={{ mb: 2.5 }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.5 }}>
                      <Typography variant="caption" sx={{ color: sneatTokens.success.main, fontWeight: 700 }}>
                        Winners: {kpis.winnersCount} ({kpis.winRate.toFixed(1)}%)
                      </Typography>
                      <Typography variant="caption" sx={{ color: sneatTokens.error.main, fontWeight: 700 }}>
                        Losers: {kpis.losersCount} (
                        {kpis.totalTrades > 0 ? ((kpis.losersCount / kpis.totalTrades) * 100).toFixed(1) : '0.0'}%)
                      </Typography>
                    </Box>
                    <Box sx={{ display: 'flex', height: 10, borderRadius: 1, overflow: 'hidden', bgcolor: 'action.hover' }}>
                      <Box sx={{ width: `${kpis.winRate}%`, bgcolor: sneatTokens.success.main }} />
                      <Box
                        sx={{
                          width: `${kpis.totalTrades > 0 ? (kpis.losersCount / kpis.totalTrades) * 100 : 0}%`,
                          bgcolor: sneatTokens.error.main,
                        }}
                      />
                    </Box>
                  </Box>

                  <Stack spacing={1.25}>
                    {exitBreakdown.map((item) => {
                      const sharePct = kpis.totalTrades > 0 ? (item.count / kpis.totalTrades) * 100 : 0;
                      const isPos = item.pnl >= 0;
                      return (
                        <Box key={item.trigger} sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 2 }}>
                          <Box sx={{ flex: 1 }}>
                            <Typography variant="body2" sx={{ fontWeight: 600 }}>
                              {item.trigger}
                            </Typography>
                            <Box sx={{ width: '100%', height: 6, mt: 0.5, bgcolor: isDark ? 'rgba(255,255,255,0.06)' : 'rgba(67,89,113,0.08)', borderRadius: 1 }}>
                              <Box sx={{ width: `${sharePct}%`, height: '100%', bgcolor: sneatTokens.primary.main, borderRadius: 1 }} />
                            </Box>
                          </Box>
                          <Box sx={{ textAlign: 'right', minWidth: 110 }}>
                            <Typography variant="body2" sx={{ fontWeight: 700 }}>
                              {item.count} ({sharePct.toFixed(0)}%)
                            </Typography>
                            <Typography variant="caption" sx={{ color: isPos ? sneatTokens.success.main : sneatTokens.error.main }}>
                              {formatUsd(item.pnl, true)}
                            </Typography>
                          </Box>
                        </Box>
                      );
                    })}
                  </Stack>
                </CardContent>
              </Card>
            </Grid>
          </Grid>

          {/* Trade Ledger Table */}
          <Card data-testid="trade-ledger-table">
            <CardContent sx={{ pb: 0 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                  Detailed Trade Ledger ({sortedTrades.length})
                </Typography>
              </Box>
            </CardContent>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    {[
                      { id: 'exit_date', label: 'Date/Time' },
                      { id: 'symbol', label: 'Symbol' },
                      { id: 'trading_mode', label: 'Mode' },
                      { id: 'source', label: 'Source' },
                      { id: 'entry_price', label: 'Entry Price', align: 'right' },
                      { id: 'exit_price', label: 'Exit Price', align: 'right' },
                      { id: 'quantity', label: 'Qty', align: 'right' },
                      { id: 'hold_duration', label: 'Hold Duration' },
                      { id: 'net_realized_pnl_usd', label: 'Net P/L ($)', align: 'right' },
                      { id: 'net_realized_pnl_pct', label: 'Net P/L (%)', align: 'right' },
                      { id: 'exit_trigger', label: 'Exit Trigger' },
                    ].map((col) => (
                      <TableCell key={col.id} align={col.align || 'left'} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={sortBy === col.id}
                          direction={sortBy === col.id ? sortDir : 'asc'}
                          onClick={() => handleSort(col.id)}
                        >
                          {col.label}
                        </TableSortLabel>
                      </TableCell>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {paginatedTrades.map((trade, idx) => {
                    const netUsd = getTradeNetPnl(trade);
                    const netPct = getTradeNetPnlPct(trade);
                    const isWin = netUsd > 0;
                    const isLoss = netUsd < 0;
                    const pnlColor = isWin ? sneatTokens.success.main : isLoss ? sneatTokens.error.main : 'text.primary';
                    const srcCat = getTradeSourceCategory(trade);

                    return (
                      <TableRow key={trade.id || idx} hover>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{formatDateTime(trade.exit_date || trade.entry_date)}</TableCell>
                        <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                          {trade.symbol}{' '}
                          <Chip label={trade.side || 'LONG'} size="small" variant="outlined" sx={{ ml: 0.5, height: 18, fontSize: '0.65rem' }} />
                        </TableCell>
                        <TableCell>
                          <Chip
                            label={getTradeMode(trade)}
                            size="small"
                            variant={getTradeMode(trade) === 'UNKNOWN' ? 'outlined' : 'filled'}
                            color={getTradeMode(trade) === 'SWING' ? 'info' : 'default'}
                            sx={{ height: 20, fontSize: '0.7rem' }}
                          />
                        </TableCell>
                        <TableCell>
                          <Chip
                            label={srcCat === 'MANUAL' ? 'Manual Moomoo' : 'Automated'}
                            size="small"
                            variant="outlined"
                            color={srcCat === 'MANUAL' ? 'warning' : 'primary'}
                            sx={{ height: 20, fontSize: '0.7rem' }}
                          />
                        </TableCell>
                        <TableCell align="right">${getTradeEntryPrice(trade).toFixed(2)}</TableCell>
                        <TableCell align="right">${getTradeExitPrice(trade).toFixed(2)}</TableCell>
                        <TableCell align="right">{trade.quantity ?? 0}</TableCell>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{trade.hold_duration || '-'}</TableCell>
                        <TableCell align="right" sx={{ fontWeight: 700, color: pnlColor, whiteSpace: 'nowrap' }}>
                          <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                            {isWin && <TrendingUpIcon sx={{ fontSize: 15 }} />}
                            {isLoss && <TrendingDownIcon sx={{ fontSize: 15 }} />}
                            {formatUsd(netUsd, true)}
                          </Box>
                        </TableCell>
                        <TableCell align="right" sx={{ fontWeight: 600, color: pnlColor }}>
                          {netPct >= 0 ? '+' : ''}
                          {netPct.toFixed(2)}%
                        </TableCell>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{getTradeExitTrigger(trade)}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
            <TablePagination
              component="div"
              count={sortedTrades.length}
              page={page}
              onPageChange={(_, newPage) => setPage(newPage)}
              rowsPerPage={rowsPerPage}
              onRowsPerPageChange={(e) => {
                setRowsPerPage(parseInt(e.target.value, 10));
                setPage(0);
              }}
              rowsPerPageOptions={[10, 15, 25, 50]}
            />
          </Card>
        </>
      )}
    </Box>
  );
}
