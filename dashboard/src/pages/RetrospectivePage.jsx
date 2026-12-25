import React, { useState, useEffect, useCallback } from 'react';
import {
  Box,
  Typography,
  Grid,
  Card,
  CardContent,
  Button,
  Chip,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  CircularProgress,
  Alert,
  TextField,
  Divider,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Tooltip,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import AssessmentIcon from '@mui/icons-material/Assessment';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { apiFetch } from '../utils/apiFetch';
import { sneatTokens } from '../theme';

function formatUsd(val, showSign = false) {
  const num = Number(val ?? 0);
  if (!Number.isFinite(num)) return '$0.00';
  const sign = num < 0 ? '-' : showSign && num > 0 ? '+' : '';
  return `${sign}$${Math.abs(num).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatFeeUsd(val) {
  const num = Number(val ?? 0);
  if (!Number.isFinite(num) || num === 0) return '$0.00';
  return `-${formatUsd(Math.abs(num))}`;
}

function formatNyDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

function getAnomalyColor(severity) {
  const s = String(severity || '').toLowerCase();
  if (s === 'high') return { bg: sneatTokens.error.soft, text: sneatTokens.error.main };
  if (s === 'warning') return { bg: sneatTokens.warning.soft, text: sneatTokens.warning.main };
  return { bg: sneatTokens.info.soft, text: sneatTokens.info.main };
}

export function RetrospectivePage() {
  const [sessions, setSessions] = useState([]);
  const [selectedDate, setSelectedDate] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [generateDate, setGenerateDate] = useState('');
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  const fetchDetail = useCallback(async (tradeDate) => {
    if (!tradeDate) {
      setDetail(null);
      return;
    }
    try {
      setDetailLoading(true);
      const res = await apiFetch(`/api/agents/retrospectives/${encodeURIComponent(tradeDate)}`);
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error || `Failed to load retrospective ${tradeDate}`);
      }
      const json = await res.json();
      setDetail(json);
    } catch (err) {
      setError(err.message || 'Failed to load retrospective detail');
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const fetchSessions = useCallback(async (preferredDate = null) => {
    try {
      setLoading(true);
      setError(null);
      const res = await apiFetch('/api/agents/retrospectives?limit=60');
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error || 'Failed to load session retrospectives');
      }
      const json = await res.json();
      const list = Array.isArray(json.retrospectives) ? json.retrospectives : [];
      setSessions(list);

      const nextDate =
        preferredDate && list.some((s) => s.trade_date === preferredDate)
          ? preferredDate
          : list.length > 0
            ? list[0].trade_date
            : null;
      setSelectedDate(nextDate);
      if (nextDate) {
        await fetchDetail(nextDate);
      } else {
        setDetail(null);
      }
    } catch (err) {
      setError(err.message || 'Failed to load retrospectives');
    } finally {
      setLoading(false);
    }
  }, [fetchDetail]);

  useEffect(() => {
    const readPreferredDate = () => {
      if (typeof window === 'undefined' || !window.location.hash) return null;
      const qIdx = window.location.hash.indexOf('?');
      if (qIdx === -1) return null;
      try {
        const params = new URLSearchParams(window.location.hash.slice(qIdx + 1));
        const rawDate = String(params.get('date') || '').trim().slice(0, 10);
        return /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : null;
      } catch {
        return null;
      }
    };
    fetchSessions(readPreferredDate());
    const onHashChange = () => {
      const route = (window.location.hash || '').split('?')[0].replace(/^#\/?/, '').trim().toLowerCase();
      if (route !== 'retrospective') return;
      const nextDate = readPreferredDate();
      if (nextDate) fetchSessions(nextDate);
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', onHashChange);
      return () => window.removeEventListener('hashchange', onHashChange);
    }
    return undefined;
  }, [fetchSessions]);

  const handleSelectSession = async (tradeDate) => {
    setSelectedDate(tradeDate);
    setSuccessMsg(null);
    await fetchDetail(tradeDate);
  };

  const handleGenerate = async () => {
    try {
      setGenerating(true);
      setError(null);
      setSuccessMsg(null);
      const payload = generateDate.trim() ? { trade_date: generateDate.trim() } : {};
      const res = await apiFetch('/api/agents/retrospectives/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.error || 'Failed to generate retrospective');
      }
      const record = await res.json();
      setSuccessMsg(`Generated retrospective for ${record.trade_date}.`);
      await fetchSessions(record.trade_date);
    } catch (err) {
      setError(err.message || 'Failed to generate retrospective');
    } finally {
      setGenerating(false);
    }
  };

  const activeSummary = detail?.summary || {};
  const perTicker = Array.isArray(activeSummary.per_ticker) ? activeSummary.per_ticker : [];
  const anomalies = Array.isArray(activeSummary.anomalies) ? activeSummary.anomalies : [];
  const orders = Array.isArray(activeSummary.orders) ? activeSummary.orders : [];

  const activeRecord = detail || sessions.find((s) => s.trade_date === selectedDate) || null;
  const grossPnl = Number(activeRecord?.gross_pnl ?? 0);
  const estFees = Number(activeRecord?.est_fees ?? 0);
  const netPnl = Number(activeRecord?.net_pnl ?? 0);
  const feeDragPct = Number(activeRecord?.fee_drag_pct ?? 0);
  const ordersCount = Number(activeRecord?.orders_count ?? 0);
  const maxBp = Number(activeRecord?.max_buying_power ?? 0);
  const toFiniteNumber = (val, fallback = 0) => {
    const num = Number(val);
    return Number.isFinite(num) ? num : fallback;
  };
  const formatRatePct = (rawRate, fallbackPct) => {
    const num = Number(rawRate);
    const pct = Number.isFinite(num) && num > 0 ? num * 100 : fallbackPct;
    const trimmed = pct.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
    return trimmed.includes('.') ? trimmed : `${trimmed}.0`;
  };
  const marginInterest = toFiniteNumber(activeSummary.margin_interest, 0);
  const shortInterest = toFiniteNumber(activeSummary.short_interest, 0);
  const totalInterestFees = toFiniteNumber(activeSummary.total_interest_fees, marginInterest + shortInterest);
  const netPnlAfterInterest = toFiniteNumber(activeSummary.net_pnl_after_interest, netPnl - totalInterestFees);
  const marginRateLabel = formatRatePct(activeSummary.margin_interest_rate, 4.8);
  const shortRateLabel = formatRatePct(activeSummary.short_interest_rate, 6.0);

  return (
    <Box sx={{ pb: 6 }} data-testid="retrospective-page">
      {/* Header */}
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          justifyContent: 'space-between',
          alignItems: { xs: 'flex-start', md: 'center' },
          mb: 3,
          gap: 2,
        }}
      >
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
            <Box
              sx={{
                width: 38,
                height: 38,
                borderRadius: '10px',
                backgroundColor: sneatTokens.primary.soft,
                color: sneatTokens.primary.main,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <AssessmentIcon />
            </Box>
            <Box>
              <Typography variant="h5" sx={{ fontWeight: 700 }}>
                Session Retrospective
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Automated post-session Gross vs Net P&amp;L after Moomoo fees, fee drag %, slippage &amp; anomalies
              </Typography>
            </Box>
          </Box>
        </Box>

        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ xs: 'stretch', sm: 'center' }}>
          <TextField
            size="small"
            type="date"
            label="Session Date (NY)"
            InputLabelProps={{ shrink: true }}
            value={generateDate}
            onChange={(e) => setGenerateDate(e.target.value)}
            inputProps={{ 'data-testid': 'retro-generate-date' }}
            sx={{ minWidth: 165, mt: { xs: 0.75, sm: 0 } }}
          />
          <Button
            variant="contained"
            size="small"
            startIcon={generating ? <CircularProgress size={16} color="inherit" /> : <AutoFixHighIcon />}
            onClick={handleGenerate}
            disabled={generating}
            data-testid="btn-generate-retrospective"
          >
            {generating ? 'Generating...' : generateDate ? 'Generate Date' : 'Generate Today'}
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<RefreshIcon />}
            onClick={() => fetchSessions(selectedDate)}
            disabled={loading}
            data-testid="btn-refresh-retrospective"
          >
            Refresh
          </Button>
        </Stack>
      </Box>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      {successMsg && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSuccessMsg(null)}>
          {successMsg}
        </Alert>
      )}

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
          <CircularProgress />
        </Box>
      ) : sessions.length === 0 ? (
        <Card data-testid="retro-empty-state">
          <CardContent sx={{ textAlign: 'center', py: 6 }}>
            <AssessmentIcon sx={{ fontSize: 44, color: 'text.secondary', mb: 1 }} />
            <Typography variant="h6" sx={{ fontWeight: 600 }}>
              No session retrospectives yet
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2.5 }}>
              Bridge auto-generates a retrospective on weekdays at 16:05 EST (05:05 MYT), or click below to generate now.
            </Typography>
            <Button
              variant="contained"
              startIcon={<AutoFixHighIcon />}
              onClick={handleGenerate}
              disabled={generating}
            >
              Generate Retrospective Now
            </Button>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* Selected Session KPI Cards */}
          <Grid container spacing={2} sx={{ mb: 3 }}>
            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-gross" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }} noWrap display="block">
                    GROSS P&amp;L
                  </Typography>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      mt: 0.5,
                      color: grossPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  >
                    {formatUsd(grossPnl, true)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Cost basis: {formatUsd(activeSummary.total_cost_basis || 0)}
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-fees" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    EST. MOOMOO FEES
                  </Typography>
                  <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, color: sneatTokens.warning.main }}>
                    {formatFeeUsd(estFees)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Max BP: {formatUsd(maxBp)}
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-net" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    NET P&amp;L (AFTER FEES)
                  </Typography>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      mt: 0.5,
                      color: netPnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  >
                    {formatUsd(netPnl, true)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {activeSummary.closed_trades_count ?? 0} closed trades
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-fee-drag" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    FEE DRAG %
                  </Typography>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      mt: 0.5,
                      color: feeDragPct > 2 ? sneatTokens.error.main : sneatTokens.success.main,
                    }}
                  >
                    {feeDragPct.toFixed(2)}%
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Fees / cost basis
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-orders" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    ORDERS
                  </Typography>
                  <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                    {ordersCount}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {activeSummary.filled_orders_count ?? 0} filled / {activeSummary.cancelled_orders_count ?? 0} cancelled
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={4} lg={2}>
              <Card data-testid="retro-kpi-anomalies" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                    ANOMALIES
                  </Typography>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      mt: 0.5,
                      color: anomalies.length > 0 ? sneatTokens.error.main : sneatTokens.success.main,
                    }}
                  >
                    {anomalies.length}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Failed cycles: {activeSummary.cycles_dispatch_failed ?? 0}
                  </Typography>
                </CardContent>
              </Card>
            </Grid>
          </Grid>

          {/* Moomoo Rule #16 Margin & Short Selling Interest KPIs */}
          <Grid container spacing={2} sx={{ mb: 3 }} data-testid="retro-interest-section">
            <Grid item xs={12} sm={6} md={3}>
              <Card data-testid="retro-kpi-margin-interest" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }} noWrap display="block">
                    MARGIN FINANCING INTEREST
                  </Typography>
                  <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, color: marginInterest > 0 ? sneatTokens.warning.main : 'text.primary' }}>
                    {formatFeeUsd(marginInterest)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Overnight LONG borrowed ({marginRateLabel}%/yr)
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={3}>
              <Card data-testid="retro-kpi-short-interest" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }} noWrap display="block">
                    SHORT SELLING INTEREST
                  </Typography>
                  <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, color: shortInterest > 0 ? sneatTokens.warning.main : 'text.primary' }}>
                    {formatFeeUsd(shortInterest)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Overnight SHORT notional ({shortRateLabel}%/yr)
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={3}>
              <Card data-testid="retro-kpi-total-interest" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }} noWrap display="block">
                    TOTAL INTEREST FEES
                  </Typography>
                  <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, color: totalInterestFees > 0 ? sneatTokens.warning.main : 'text.primary' }}>
                    {formatFeeUsd(totalInterestFees)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Rule #16 daily post-close accrual
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} sm={6} md={3}>
              <Card data-testid="retro-kpi-net-after-interest" sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }} noWrap display="block">
                    NET P&amp;L (AFTER INTEREST)
                  </Typography>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      mt: 0.5,
                      color: netPnlAfterInterest >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  >
                    {formatUsd(netPnlAfterInterest, true)}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Net P&amp;L minus interest fees
                  </Typography>
                </CardContent>
              </Card>
            </Grid>
          </Grid>

          {/* Historical Sessions Table */}
          <Card sx={{ mb: 3 }} data-testid="retro-sessions-card">
            <CardContent>
              <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1.5 }}>
                Historical Sessions
              </Typography>
              <TableContainer component={Paper} variant="outlined">
                <Table size="small" data-testid="retro-sessions-table">
                  <TableHead>
                    <TableRow>
                      <TableCell>Trade Date (NY)</TableCell>
                      <TableCell align="right">Max BP</TableCell>
                      <TableCell align="right">Orders</TableCell>
                      <TableCell align="right">Gross P&amp;L</TableCell>
                      <TableCell align="right">Est. Fees</TableCell>
                      <TableCell align="right">Net P&amp;L</TableCell>
                      <TableCell align="right">Fee Drag %</TableCell>
                      <TableCell align="center">Anomalies</TableCell>
                      <TableCell align="right">Action</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {sessions.map((s) => {
                      const isSelected = s.trade_date === selectedDate;
                      return (
                        <TableRow
                          key={s.trade_date}
                          hover
                          selected={isSelected}
                          onClick={() => handleSelectSession(s.trade_date)}
                          sx={{ cursor: 'pointer' }}
                          data-testid={`retro-row-${s.trade_date}`}
                        >
                          <TableCell sx={{ fontWeight: isSelected ? 700 : 500, fontFamily: 'monospace' }}>
                            {s.trade_date}
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                            {formatUsd(s.max_buying_power)}
                          </TableCell>
                          <TableCell align="right">{s.orders_count}</TableCell>
                          <TableCell
                            align="right"
                            sx={{
                              fontFamily: 'monospace',
                              color: s.gross_pnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                            }}
                          >
                            {formatUsd(s.gross_pnl, true)}
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                            {formatFeeUsd(s.est_fees)}
                          </TableCell>
                          <TableCell
                            align="right"
                            sx={{
                              fontFamily: 'monospace',
                              fontWeight: 700,
                              color: s.net_pnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                            }}
                          >
                            {formatUsd(s.net_pnl, true)}
                          </TableCell>
                          <TableCell
                            align="right"
                            sx={{
                              fontFamily: 'monospace',
                              color: s.fee_drag_pct > 2 ? sneatTokens.error.main : 'text.primary',
                              fontWeight: 600,
                            }}
                          >
                            {Number(s.fee_drag_pct || 0).toFixed(2)}%
                          </TableCell>
                          <TableCell align="center">
                            <Chip
                              size="small"
                              label={s.anomalies_count || 0}
                              sx={{
                                fontWeight: 700,
                                backgroundColor: s.anomalies_count > 0 ? sneatTokens.error.soft : sneatTokens.success.soft,
                                color: s.anomalies_count > 0 ? sneatTokens.error.main : sneatTokens.success.main,
                              }}
                            />
                          </TableCell>
                          <TableCell align="right">
                            <Button
                              size="small"
                              variant={isSelected ? 'contained' : 'outlined'}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectSession(s.trade_date);
                              }}
                            >
                              {isSelected ? 'Viewing' : 'Inspect'}
                            </Button>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>

          {/* Drill-down Details */}
          {detailLoading ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
              <CircularProgress size={28} />
            </Box>
          ) : detail ? (
            <Stack spacing={3} data-testid="retro-drilldown">
              {/* Per-Ticker Breakdown */}
              <Card>
                <CardContent>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1.5 }}>
                    Per-Ticker Breakdown — {detail.trade_date}
                  </Typography>
                  {perTicker.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      No ticker activity recorded for this session.
                    </Typography>
                  ) : (
                    <TableContainer component={Paper} variant="outlined">
                      <Table size="small" data-testid="retro-ticker-table">
                        <TableHead>
                          <TableRow>
                            <TableCell>Symbol</TableCell>
                            <TableCell align="right">Orders</TableCell>
                            <TableCell align="right">Cost Basis</TableCell>
                            <TableCell align="right">Proceeds</TableCell>
                            <TableCell align="right">Gross P&amp;L</TableCell>
                            <TableCell align="right">Est. Fees</TableCell>
                            <TableCell align="right">Net P&amp;L</TableCell>
                            <TableCell align="right">Fee Drag %</TableCell>
                            <TableCell align="right">Avg Slippage</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {perTicker.map((row) => (
                            <TableRow key={row.symbol}>
                              <TableCell sx={{ fontWeight: 700, fontFamily: 'monospace' }}>
                                {row.symbol}
                              </TableCell>
                              <TableCell align="right">{row.orders_count}</TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {formatUsd(row.cost_basis)}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {formatUsd(row.proceeds)}
                              </TableCell>
                              <TableCell
                                align="right"
                                sx={{
                                  fontFamily: 'monospace',
                                  color: row.gross_pnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatUsd(row.gross_pnl, true)}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {formatFeeUsd(row.est_fees)}
                              </TableCell>
                              <TableCell
                                align="right"
                                sx={{
                                  fontFamily: 'monospace',
                                  fontWeight: 700,
                                  color: row.net_pnl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatUsd(row.net_pnl, true)}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {Number(row.fee_drag_pct || 0).toFixed(2)}%
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {row.avg_entry_slippage !== null && row.avg_entry_slippage !== undefined
                                  ? `${row.avg_entry_slippage >= 0 ? '+' : '-'}$${Math.abs(row.avg_entry_slippage).toFixed(4)}`
                                  : '—'}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  )}
                </CardContent>
              </Card>

              {/* Anomalies */}
              <Card>
                <CardContent>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.5 }}>
                    <WarningAmberIcon sx={{ color: anomalies.length > 0 ? sneatTokens.warning.main : sneatTokens.success.main }} />
                    <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                      Detected Anomalies ({anomalies.length})
                    </Typography>
                  </Box>
                  {anomalies.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      No cancelled orders, cutoff breaches, late entries, or DISPATCH_FAILED cycles detected.
                    </Typography>
                  ) : (
                    <Stack spacing={1} data-testid="retro-anomalies-list">
                      {anomalies.map((a, idx) => {
                        const palette = getAnomalyColor(a.severity);
                        return (
                          <Box
                            key={`${a.type}-${a.order_id || a.cycle_id || idx}`}
                            sx={{
                              p: 1.25,
                              borderRadius: '8px',
                              border: '1px solid',
                              borderColor: 'divider',
                              display: 'flex',
                              flexWrap: 'wrap',
                              alignItems: 'center',
                              gap: 1.25,
                            }}
                          >
                            <Chip
                              size="small"
                              label={a.type}
                              sx={{ backgroundColor: palette.bg, color: palette.text, fontWeight: 700, fontSize: '0.7rem' }}
                            />
                            <Typography variant="body2" sx={{ flex: 1, minWidth: 200 }}>
                              {a.message}
                            </Typography>
                            {a.timestamp && (
                              <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>
                                {formatNyDateTime(a.timestamp)} NY
                              </Typography>
                            )}
                          </Box>
                        );
                      })}
                    </Stack>
                  )}
                </CardContent>
              </Card>

              {/* Order Telemetry Table */}
              <Card>
                <CardContent>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1.5 }}>
                    Order Fee &amp; Slippage Telemetry ({orders.length})
                  </Typography>
                  {orders.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      No orders placed on {detail.trade_date}.
                    </Typography>
                  ) : (
                    <TableContainer component={Paper} variant="outlined">
                      <Table size="small" data-testid="retro-orders-table">
                        <TableHead>
                          <TableRow>
                            <TableCell>Time (NY)</TableCell>
                            <TableCell>Symbol</TableCell>
                            <TableCell>Side</TableCell>
                            <TableCell align="right">Qty</TableCell>
                            <TableCell align="right">Fill / Entry</TableCell>
                            <TableCell align="right">Market</TableCell>
                            <TableCell align="right">
                              <Tooltip title="dealt_avg_price - market_price">
                                <span>Slippage</span>
                              </Tooltip>
                            </TableCell>
                            <TableCell align="right">Est. Fee</TableCell>
                            <TableCell align="right">Actual Fee</TableCell>
                            <TableCell>Status</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {orders.map((o) => (
                            <TableRow key={o.client_order_id || o.order_id}>
                              <TableCell sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                                {formatNyDateTime(o.created_at)}
                              </TableCell>
                              <TableCell sx={{ fontWeight: 700, fontFamily: 'monospace' }}>
                                {o.symbol}
                              </TableCell>
                              <TableCell>{o.order_side}</TableCell>
                              <TableCell align="right">{o.dealt_qty > 0 ? o.dealt_qty : o.quantity}</TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {formatUsd(o.dealt_avg_price || o.entry_price)}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {o.market_price != null ? formatUsd(o.market_price) : '—'}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {o.entry_slippage != null
                                  ? `${o.entry_slippage >= 0 ? '+' : '-'}$${Math.abs(o.entry_slippage).toFixed(4)}`
                                  : '—'}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {o.estimated_fee != null ? formatUsd(o.estimated_fee) : '—'}
                              </TableCell>
                              <TableCell align="right" sx={{ fontFamily: 'monospace' }}>
                                {o.actual_fee != null ? formatUsd(o.actual_fee) : '—'}
                              </TableCell>
                              <TableCell>
                                <Chip size="small" label={o.status} variant="outlined" />
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  )}
                </CardContent>
              </Card>

              {/* Markdown Summary */}
              {detail.summary_md && (
                <Accordion>
                  <AccordionSummary expandIcon={<ExpandMoreIcon />}>
                    <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>
                      Raw Markdown Report (summary_md)
                    </Typography>
                  </AccordionSummary>
                  <Divider />
                  <AccordionDetails>
                    <Box
                      component="pre"
                      sx={{
                        m: 0,
                        p: 2,
                        borderRadius: '8px',
                        backgroundColor: 'action.hover',
                        overflowX: 'auto',
                        fontFamily: 'monospace',
                        fontSize: '0.8rem',
                        whiteSpace: 'pre-wrap',
                      }}
                    >
                      {detail.summary_md}
                    </Box>
                  </AccordionDetails>
                </Accordion>
              )}
            </Stack>
          ) : null}
        </>
      )}
    </Box>
  );
}
