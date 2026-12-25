import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Box,
  Grid,
  Card,
  CardContent,
  Typography,
  Button,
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
  Divider,
  useTheme,
} from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import RefreshIcon from '@mui/icons-material/Refresh';
import FilterAltOffIcon from '@mui/icons-material/FilterAltOff';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  ReferenceLine,
  Tooltip as RechartsTooltip,
} from 'recharts';
import { apiFetch } from '../utils/apiFetch';
import { getMoomooTokens, sneatTokens } from '../theme';
import SegmentedTabs from '../components/SegmentedTabs';
import {
  filterTrades,
  computeKpis,
  buildEquityCurve,
  buildPeriodPnlSeries,
  buildSymbolPnlRanking,
  splitTopWorstSymbols,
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
  parseAnalyticsHashParams,
  serializeAnalyticsHashParams,
  countActiveAnalyticsFilters,
  normalizeSymbol,
} from '../utils/pnlAnalytics';

const TABULAR_NUMS_SX = { fontVariantNumeric: 'tabular-nums' };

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
  const formatted = d.toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: '2-digit',
    year: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
  return `${formatted} ET`;
}

function formatShortDate(dateStr) {
  if (!dateStr) return '';
  const parts = String(dateStr).split('-');
  if (parts.length !== 3) return String(dateStr);
  const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  if (Number.isNaN(d.getTime())) return String(dateStr);
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

function EquityCurveTooltip({ active, payload, tokens }) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;
  const cumPos = pt.value >= 0;
  const tradePos = (pt.tradePnl ?? 0) >= 0;

  return (
    <Box
      sx={{
        bgcolor: tokens.surface.elevated,
        border: `1px solid ${tokens.surface.border}`,
        borderRadius: 1.5,
        px: 1.5,
        py: 1,
        boxShadow: '0 8px 24px rgba(0, 0, 0, 0.28)',
      }}
    >
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.25 }}>
        {formatShortDate(pt.dateLabel) || pt.dateLabel || '-'}
        {pt.symbol ? ` • ${pt.symbol}` : ''}
      </Typography>
      <Typography
        variant="body2"
        sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: cumPos ? tokens.success.main : tokens.error.main }}
      >
        Cumulative: {formatUsd(pt.value, true)}
      </Typography>
      {pt.tradePnl !== undefined && (
        <Typography
          variant="caption"
          sx={{ ...TABULAR_NUMS_SX, fontWeight: 600, color: tradePos ? tokens.success.main : tokens.error.main }}
        >
          Trade P/L: {formatUsd(pt.tradePnl, true)}
        </Typography>
      )}
    </Box>
  );
}

function EquityCurveChart({ data, isDark }) {
  if (!data || data.length === 0) {
    return (
      <Box sx={{ height: 260, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No closed trades in selected range
        </Typography>
      </Box>
    );
  }

  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
  const lastVal = data[data.length - 1]?.value ?? 0;
  const isPositive = lastVal >= 0;
  const lineColor = isPositive ? tokens.success.main : tokens.error.main;
  const gradientId = isPositive ? 'equityPosGrad' : 'equityNegGrad';
  const gridColor = isDark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(17, 24, 39, 0.08)';
  const chartData = data.map((d, idx) => ({
    ...d,
    idx,
    shortLabel: formatShortDate(d.dateLabel),
  }));

  return (
    <Box sx={{ width: '100%', height: 260, ...TABULAR_NUMS_SX }}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={chartData} margin={{ top: 12, right: 12, left: 4, bottom: 4 }}>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor={lineColor} stopOpacity={isDark ? 0.34 : 0.28} />
              <stop offset="95%" stopColor={lineColor} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={gridColor} strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey="idx"
            tickFormatter={(i) => chartData[i]?.shortLabel || ''}
            tick={{ fill: tokens.surface.textSecondary, fontSize: 11 }}
            axisLine={{ stroke: tokens.surface.border }}
            tickLine={false}
            minTickGap={32}
          />
          <YAxis
            width={74}
            tickFormatter={(v) => {
              const num = Number(v || 0);
              if (!Number.isFinite(num)) return '$0';
              const sign = num < 0 ? '-' : '';
              return `${sign}$${Math.abs(num).toLocaleString('en-US', {
                maximumFractionDigits: Math.abs(num) >= 100 ? 0 : 2,
              })}`;
            }}
            tick={{ fill: tokens.surface.textSecondary, fontSize: 11 }}
            axisLine={false}
            tickLine={false}
            domain={[(min) => Math.min(min, 0), (max) => Math.max(max, 0)]}
          />
          <ReferenceLine y={0} stroke={isDark ? 'rgba(255,255,255,0.28)' : 'rgba(17,24,39,0.28)'} strokeDasharray="4 4" />
          <RechartsTooltip
            content={<EquityCurveTooltip tokens={tokens} />}
            cursor={{ stroke: 'rgba(255, 107, 0, 0.55)', strokeWidth: 1, strokeDasharray: '3 3' }}
          />
          <Area
            type="monotone"
            dataKey="value"
            baseValue={0}
            stroke={lineColor}
            strokeWidth={2}
            fill={`url(#${gradientId})`}
            dot={chartData.length <= 2 ? { r: 3, fill: lineColor } : false}
            activeDot={{ r: 4, fill: lineColor, stroke: tokens.surface.card, strokeWidth: 2 }}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </Box>
  );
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

  // Filters (initialized from URL hash query string for reload persistence)
  const initialFilters = useMemo(
    () => parseAnalyticsHashParams(typeof window !== 'undefined' ? window.location.hash : ''),
    []
  );
  const [datePreset, setDatePreset] = useState(initialFilters.datePreset);
  const [customStart, setCustomStart] = useState(initialFilters.customStart);
  const [customEnd, setCustomEnd] = useState(initialFilters.customEnd);
  const [selectedSymbols, setSelectedSymbols] = useState(initialFilters.symbols);
  const [modeFilter, setModeFilter] = useState(initialFilters.mode);
  const [sourceFilter, setSourceFilter] = useState(initialFilters.source);
  const [outcomeFilter, setOutcomeFilter] = useState(initialFilters.outcome);
  const [sideFilter, setSideFilter] = useState(initialFilters.side);
  const [exitTriggerFilter, setExitTriggerFilter] = useState(initialFilters.exitTrigger);
  const [periodGranularity, setPeriodGranularity] = useState(initialFilters.periodGranularity);
  const [showAllSymbols, setShowAllSymbols] = useState(false);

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

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const nextHash = serializeAnalyticsHashParams(
      {
        datePreset,
        customStart,
        customEnd,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
        periodGranularity,
      },
      window.location.hash || '#/analytics'
    );
    if (nextHash !== window.location.hash) {
      window.history.replaceState(null, '', nextHash);
    }
  }, [
    datePreset,
    customStart,
    customEnd,
    selectedSymbols,
    modeFilter,
    sourceFilter,
    outcomeFilter,
    sideFilter,
    exitTriggerFilter,
    periodGranularity,
  ]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const onHashChange = () => {
      const route = (window.location.hash || '').split('?')[0].replace(/^#\/?/, '').trim().toLowerCase();
      if (route !== 'analytics') return;
      const next = parseAnalyticsHashParams(window.location.hash);
      setDatePreset(next.datePreset);
      setCustomStart(next.customStart);
      setCustomEnd(next.customEnd);
      setSelectedSymbols(next.symbols);
      setModeFilter(next.mode);
      setSourceFilter(next.source);
      setOutcomeFilter(next.outcome);
      setSideFilter(next.side);
      setExitTriggerFilter(next.exitTrigger);
      setPeriodGranularity(next.periodGranularity);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const availableSymbols = useMemo(() => {
    const set = new Set();
    for (const t of rawTrades) {
      const sym = normalizeSymbol(t?.symbol);
      if (sym) set.add(sym);
    }
    for (const s of selectedSymbols) {
      const sym = normalizeSymbol(s);
      if (sym) set.add(sym);
    }
    return Array.from(set).sort();
  }, [rawTrades, selectedSymbols]);

  const availableExitTriggers = useMemo(() => {
    const set = new Set();
    for (const t of rawTrades) {
      const trig = getTradeExitTrigger(t);
      if (trig) set.add(trig);
    }
    if (exitTriggerFilter && exitTriggerFilter !== 'ALL') {
      set.add(exitTriggerFilter);
    }
    return Array.from(set).sort();
  }, [rawTrades, exitTriggerFilter]);

  const activeFilterCount = useMemo(
    () =>
      countActiveAnalyticsFilters({
        datePreset,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
      }),
    [datePreset, selectedSymbols, modeFilter, sourceFilter, outcomeFilter, sideFilter, exitTriggerFilter]
  );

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
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
      }),
    [
      rawTrades,
      datePreset,
      customStart,
      customEnd,
      selectedSymbols,
      modeFilter,
      sourceFilter,
      outcomeFilter,
      sideFilter,
      exitTriggerFilter,
    ]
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
  }, [datePreset, customStart, customEnd, selectedSymbols, modeFilter, sourceFilter, outcomeFilter, sideFilter, exitTriggerFilter]);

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
    setSideFilter('ALL');
    setExitTriggerFilter('ALL');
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

  const maxSymbolAbs = useMemo(
    () => Math.max(1, ...symbolRanking.map((s) => Math.abs(s.pnl))),
    [symbolRanking]
  );
  const symbolSplit = useMemo(() => splitTopWorstSymbols(symbolRanking, 5), [symbolRanking]);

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

      {/* Filter Bar (placed above KPI cards it controls) */}
      <Card data-testid="analytics-filter-bar" sx={{ mb: 3 }}>
        <CardContent>
          <Stack spacing={2}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
                <SegmentedTabs
                  ariaLabel="Analytics date range presets"
                  dataTestId="filter-date-presets"
                  value={datePreset}
                  onChange={setDatePreset}
                  sx={{ flexWrap: { xs: 'wrap', sm: 'nowrap' } }}
                  options={DATE_PRESETS.map((p) => ({
                    value: p.id,
                    label: p.label,
                    color: 'neutral',
                    testId: `filter-date-${p.id.toLowerCase()}`,
                  }))}
                />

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
              </Box>

              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                {activeFilterCount > 0 && (
                  <Chip
                    data-testid="active-filter-count-chip"
                    size="small"
                    color="primary"
                    variant="outlined"
                    label={`${activeFilterCount} active`}
                  />
                )}
                <Chip
                  data-testid="matching-trades-chip"
                  size="small"
                  variant="outlined"
                  label={`Showing ${filteredTrades.length} of ${rawTrades.length} trades`}
                  sx={TABULAR_NUMS_SX}
                />
                <Button
                  size="small"
                  color="inherit"
                  startIcon={<FilterAltOffIcon />}
                  onClick={handleResetFilters}
                  data-testid="filter-reset-btn"
                >
                  Reset Filters
                </Button>
              </Stack>
            </Box>

            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: {
                  xs: '1fr',
                  sm: 'repeat(2, minmax(0, 1fr))',
                  md: 'repeat(3, minmax(0, 1fr))',
                },
                gap: 2,
              }}
            >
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

              <FormControl fullWidth size="small">
                <InputLabel>Side</InputLabel>
                <Select
                  value={sideFilter}
                  label="Side"
                  onChange={(e) => setSideFilter(e.target.value)}
                  data-testid="filter-side-select"
                >
                  <MenuItem value="ALL">All Sides</MenuItem>
                  <MenuItem value="LONG">LONG</MenuItem>
                  <MenuItem value="SHORT">SHORT</MenuItem>
                </Select>
              </FormControl>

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

              <FormControl fullWidth size="small">
                <InputLabel>Exit Trigger</InputLabel>
                <Select
                  value={exitTriggerFilter}
                  label="Exit Trigger"
                  onChange={(e) => setExitTriggerFilter(e.target.value)}
                  data-testid="filter-exit-trigger-select"
                >
                  <MenuItem value="ALL">All Exit Triggers</MenuItem>
                  {availableExitTriggers.map((trig) => (
                    <MenuItem key={trig} value={trig}>
                      {trig}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          </Stack>
        </CardContent>
      </Card>

      {/* Top KPI Grid: 3x2 on desktop for readable financial values */}
      <Grid container spacing={2} sx={{ mb: 3 }} data-testid="analytics-kpi-grid">
        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-net-realized" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                NET REALIZED P/L
              </Typography>
              <Typography
                variant="h6"
                sx={{
                  ...TABULAR_NUMS_SX,
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.netRealizedPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                }}
              >
                {formatUsd(kpis.netRealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                {kpis.netRealizedPnlPct >= 0 ? '+' : ''}
                {kpis.netRealizedPnlPct.toFixed(2)}% net return
              </Typography>
              <Typography variant="caption" color="text.secondary" data-testid="kpi-gross-realized" display="block" sx={TABULAR_NUMS_SX}>
                Gross: {formatUsd(kpis.grossRealizedPnl, true)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-unrealized" sx={{ height: '100%' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                  UNREALIZED P/L
                </Typography>
                <Chip
                  data-testid="kpi-unrealized-scope"
                  size="small"
                  variant="outlined"
                  label="Live Snapshot"
                  sx={{ height: 18, fontSize: '0.62rem' }}
                />
              </Box>
              <Typography
                variant="h6"
                sx={{
                  ...TABULAR_NUMS_SX,
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.unrealizedPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                }}
              >
                {formatUsd(kpis.unrealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                {kpis.openPositionsCount} open ({kpis.unrealizedPnlPct >= 0 ? '+' : ''}
                {kpis.unrealizedPnlPct.toFixed(2)}%)
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block">
                Unfiltered • account-wide
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-win-rate" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                WIN RATE
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.winRate.toFixed(1)}%
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                {kpis.winnersCount}W / {kpis.losersCount}L ({kpis.evenCount}E)
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-profit-factor" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                PROFIT FACTOR
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.profitFactor === Infinity ? '∞' : Number(kpis.profitFactor).toFixed(2)}
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                +{formatUsd(kpis.grossProfit)} / -{formatUsd(kpis.grossLoss)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-avg-win-loss" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                AVG WIN / AVG LOSS
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                <Box component="span" sx={{ color: sneatTokens.success.main }}>
                  {formatUsd(kpis.avgWin)}
                </Box>
                {' / '}
                <Box component="span" sx={{ color: sneatTokens.error.main }}>
                  {formatUsd(kpis.avgLoss)}
                </Box>
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                R:R {kpis.riskRewardRatio === Infinity ? '∞' : `${Number(kpis.riskRewardRatio).toFixed(2)} : 1`}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-trades-fees" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                TRADES &amp; FEES
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.totalTrades} trades
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                Total fees: {formatUsd(kpis.totalFees)}
              </Typography>
              <Typography
                variant="caption"
                data-testid="kpi-fee-drag-pct"
                display="block"
                sx={{
                  ...TABULAR_NUMS_SX,
                  color: kpis.feeDragPct > 2 ? sneatTokens.error.main : 'text.secondary',
                  fontWeight: 600,
                }}
              >
                Fee Drag: {kpis.feeDragPct.toFixed(2)}%
              </Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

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
                    <SegmentedTabs
                      ariaLabel="P/L breakdown granularity"
                      size="sm"
                      value={periodGranularity}
                      onChange={setPeriodGranularity}
                      options={[
                        { value: 'daily', label: 'Daily', color: 'neutral' },
                        { value: 'monthly', label: 'Monthly', color: 'neutral' },
                      ]}
                    />
                  </Box>
                  <PeriodPnlBarChart series={periodSeries} isDark={isDark} />
                </CardContent>
              </Card>
            </Grid>

            {/* 3. P/L by Symbol */}
            <Grid item xs={12} lg={6}>
              <Card data-testid="chart-symbol-pnl" sx={{ height: '100%' }}>
                <CardContent>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2, gap: 1 }}>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                      P/L by Symbol ({showAllSymbols ? `All ${symbolRanking.length}` : symbolSplit.hasSplit ? 'Top 5 & Worst 5' : symbolRanking.length})
                    </Typography>
                    {symbolSplit.hasSplit && (
                      <Button
                        size="small"
                        variant="text"
                        onClick={() => setShowAllSymbols((prev) => !prev)}
                        data-testid="toggle-all-symbols-btn"
                      >
                        {showAllSymbols ? 'Show Top & Worst' : `Show All (${symbolRanking.length})`}
                      </Button>
                    )}
                  </Box>
                  <Stack spacing={1.25}>
                    {(() => {
                      const renderSymbolRow = (item) => {
                        const pctWidth = Math.max(4, Math.round((Math.abs(item.pnl) / maxSymbolAbs) * 100));
                        const isPos = item.pnl >= 0;
                        return (
                          <Box key={item.symbol}>
                            <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.25 }}>
                              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                                {item.symbol}{' '}
                                <Typography component="span" variant="caption" color="text.secondary">
                                  ({item.tradesCount} {item.tradesCount === 1 ? 'trade' : 'trades'})
                                </Typography>
                              </Typography>
                              <Typography
                                variant="body2"
                                sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: isPos ? sneatTokens.success.main : sneatTokens.error.main }}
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
                      };

                      if (showAllSymbols || !symbolSplit.hasSplit) {
                        return symbolRanking.map(renderSymbolRow);
                      }

                      return (
                        <>
                          <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }} data-testid="symbols-top-heading">
                            TOP 5 PERFORMERS
                          </Typography>
                          {symbolSplit.top.map(renderSymbolRow)}
                          <Divider data-testid="symbols-split-divider" sx={{ my: 0.5 }}>
                            <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }}>
                              WORST 5 PERFORMERS
                            </Typography>
                          </Divider>
                          {symbolSplit.worst.map(renderSymbolRow)}
                        </>
                      );
                    })()}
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
            <TableContainer sx={{ overflowX: 'auto' }}>
              <Table size="small" sx={{ '& .MuiTableCell-root': { px: 1, py: 0.9, fontSize: '0.78rem' } }}>
                <TableHead>
                  <TableRow>
                    {[
                      { id: 'exit_date', label: 'Date/Time' },
                      { id: 'symbol', label: 'Symbol' },
                      { id: 'trading_mode', label: 'Mode' },
                      { id: 'source', label: 'Source' },
                      { id: 'entry_price', label: 'Entry / Exit', align: 'right' },
                      { id: 'quantity', label: 'Qty', align: 'right' },
                      { id: 'fees_usd', label: 'Fees ($)', align: 'right' },
                      { id: 'hold_duration', label: 'Hold' },
                      { id: 'net_realized_pnl_usd', label: 'Net P/L ($ / %)', align: 'right' },
                      { id: 'exit_trigger', label: 'Exit Trigger' },
                    ].map((col) => (
                      <TableCell
                        key={col.id}
                        align={col.align || 'left'}
                        sortDirection={sortBy === col.id ? sortDir : false}
                        sx={{ fontWeight: 700, whiteSpace: 'nowrap', fontSize: '0.72rem' }}
                      >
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
                          <Chip label={trade.side || 'LONG'} size="small" variant="outlined" sx={{ ml: 0.25, height: 17, fontSize: '0.62rem' }} />
                        </TableCell>
                        <TableCell>
                          <Chip
                            label={getTradeMode(trade)}
                            size="small"
                            variant={getTradeMode(trade) === 'UNKNOWN' ? 'outlined' : 'filled'}
                            color={getTradeMode(trade) === 'SWING' ? 'info' : 'default'}
                            sx={{ height: 19, fontSize: '0.66rem' }}
                          />
                        </TableCell>
                        <TableCell>
                          <Chip
                            label={srcCat === 'MANUAL' ? 'Manual' : 'Auto'}
                            size="small"
                            variant="outlined"
                            color={srcCat === 'MANUAL' ? 'warning' : 'primary'}
                            sx={{ height: 19, fontSize: '0.66rem' }}
                          />
                        </TableCell>
                        <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, whiteSpace: 'nowrap' }}>
                          ${getTradeEntryPrice(trade).toFixed(2)}
                          <Typography component="span" variant="caption" color="text.secondary" sx={{ mx: 0.5 }}>/</Typography>
                          ${getTradeExitPrice(trade).toFixed(2)}
                        </TableCell>
                        <TableCell align="right" sx={TABULAR_NUMS_SX}>{trade.quantity ?? 0}</TableCell>
                        <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, whiteSpace: 'nowrap', color: 'text.secondary' }}>
                          {formatUsd(Number.isFinite(Number(trade.fees_usd)) ? Number(trade.fees_usd) : 0)}
                        </TableCell>
                        <TableCell sx={{ whiteSpace: 'nowrap' }}>{trade.hold_duration || '-'}</TableCell>
                        <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: pnlColor, whiteSpace: 'nowrap' }}>
                          <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4 }}>
                            {isWin && <TrendingUpIcon sx={{ fontSize: 14 }} />}
                            {isLoss && <TrendingDownIcon sx={{ fontSize: 14 }} />}
                            {formatUsd(netUsd, true)}
                          </Box>
                          <Typography component="span" variant="caption" sx={{ ...TABULAR_NUMS_SX, fontWeight: 600, color: pnlColor, ml: 0.5 }}>
                            ({netPct >= 0 ? '+' : ''}{netPct.toFixed(2)}%)
                          </Typography>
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
