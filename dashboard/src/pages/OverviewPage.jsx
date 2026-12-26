import React from 'react';
import {
  Box,
  Typography,
  Grid,
  Card,
  CardContent,
  Button,
  Chip,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Divider,
  useTheme,
} from '@mui/material';
import DashboardIcon from '@mui/icons-material/Dashboard';
import TuneIcon from '@mui/icons-material/Tune';
import FilterAltIcon from '@mui/icons-material/FilterAlt';
import ViewListIcon from '@mui/icons-material/ViewList';
import SettingsIcon from '@mui/icons-material/Settings';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import PsychologyIcon from '@mui/icons-material/Psychology';
import TerminalIcon from '@mui/icons-material/Terminal';
import StorageIcon from '@mui/icons-material/Storage';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import ArrowOutwardIcon from '@mui/icons-material/ArrowOutward';
import AccessTimeIcon from '@mui/icons-material/AccessTime';
import PlayArrowRoundedIcon from '@mui/icons-material/PlayArrowRounded';
import PauseRoundedIcon from '@mui/icons-material/PauseRounded';
import { getMoomooTokens } from '../theme';
import { KpiCards, formatCurrency, formatSignedCurrency } from '../components/KpiCards';

export function parseFinite(val) {
  if (val === null || val === undefined || val === '' || typeof val === 'boolean') return null;
  const num = Number(val);
  return Number.isFinite(num) ? num : null;
}

export function deriveDiagnostics(statusData, moomooQuota) {
  const bridge = statusData?.bridge || null;
  const bridgeUp = Boolean(
    bridge &&
    !bridge.error &&
    String(bridge.status || '').toLowerCase() !== 'unavailable' &&
    String(bridge.status || '').toLowerCase() !== 'error'
  );
  const opendStatus = bridge?.opend_status || bridge?.status || 'UNKNOWN';
  const opendUpper = String(opendStatus).toUpperCase();
  const isOpendConnected = opendUpper.includes('CONNECT') && !opendUpper.includes('ERROR') && !opendUpper.includes('DISCONNECT');
  const isApiHealthy = String(statusData?.status || '').toLowerCase() === 'healthy';

  const isMoomooConnected = Boolean(
    moomooQuota &&
    moomooQuota.status === 'HEALTHY' &&
    moomooQuota.connected &&
    typeof moomooQuota.remain_quota === 'number'
  );
  const computedTotal = isMoomooConnected
    ? (moomooQuota.total_quota ?? ((typeof moomooQuota.used_quota === 'number' && typeof moomooQuota.remain_quota === 'number') ? (moomooQuota.used_quota + moomooQuota.remain_quota) : null))
    : null;
  const klineTotal = (typeof computedTotal === 'number' && computedTotal > 0) ? computedTotal : null;
  const klinePercent = isMoomooConnected && klineTotal > 0
    ? Math.min(100, Math.max(0, ((moomooQuota.used_quota || 0) / klineTotal) * 100))
    : 0;

  let overall = { label: 'System Healthy', tone: 'success' };
  if (!bridgeUp || !isApiHealthy) {
    overall = { label: 'System Offline', tone: 'error' };
  } else if (!isOpendConnected || !isMoomooConnected || klinePercent > 80) {
    overall = { label: 'Degraded', tone: 'warning' };
  }

  return {
    overall,
    bridge: {
      label: bridgeUp ? 'ACTIVE' : 'UNAVAILABLE',
      tone: bridgeUp ? 'success' : 'error',
    },
    opend: {
      label: opendStatus,
      tone: isOpendConnected ? 'success' : (bridgeUp ? 'warning' : 'error'),
    },
    db: {
      label: isApiHealthy ? 'API OK' : 'UNKNOWN',
      tone: isApiHealthy ? 'info' : 'warning',
    },
    quota: {
      isConnected: isMoomooConnected,
      remaining: isMoomooConnected ? moomooQuota.remain_quota : '-',
      percent: klinePercent,
      label: isMoomooConnected ? `${moomooQuota.remain_quota} REMAINING` : 'UNAVAILABLE',
      tone: !isMoomooConnected ? 'error' : (klinePercent > 80 ? 'error' : 'success'),
    },
  };
}

export function formatLastUpdated(isoTimestamp) {
  if (!isoTimestamp) return null;
  const d = new Date(isoTimestamp);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function OverviewPage({ statusData, dataPayload, portfolioData, onNavigate }) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);

  const navigate = (target) => {
    if (onNavigate) {
      onNavigate(target);
    } else if (typeof window !== 'undefined') {
      window.location.hash = `#/${target}`;
    }
  };

  const makeRowKeyHandler = (target) => (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      navigate(target);
    }
  };

  const watchlist = dataPayload?.watchlist || {};
  const items = Array.isArray(watchlist.watchlist) ? watchlist.watchlist : [];
  const moomooQuota = dataPayload?.moomoo_quota || watchlist?.moomoo_quota;
  const diag = deriveDiagnostics(statusData, moomooQuota);

  const activeTradingMode = String(statusData?.trading_mode || statusData?.bridge?.trading_mode || 'DAY').toUpperCase();
  const isSwingMode = activeTradingMode === 'SWING';
  const tradingEnabled = typeof statusData?.trading_enabled === 'boolean' ? statusData.trading_enabled : null;
  const autoTradeMeta = tradingEnabled === true
    ? { label: 'AUTO-TRADE: ARMED', tone: 'success', icon: <PlayArrowRoundedIcon sx={{ fontSize: '14px !important' }} /> }
    : tradingEnabled === false
      ? { label: 'AUTO-TRADE: PAUSED', tone: 'warning', icon: <PauseRoundedIcon sx={{ fontSize: '14px !important' }} /> }
      : { label: 'AUTO-TRADE: UNKNOWN', tone: 'secondary', icon: <AccessTimeIcon sx={{ fontSize: '13px !important' }} /> };
  const lastUpdated = formatLastUpdated(statusData?.timestamp);

  const momentumCount = items.filter((i) => String(i.lane || '').toUpperCase() === 'MOMENTUM').length;
  const setupCount = items.filter((i) => String(i.lane || '').toUpperCase() === 'SETUP').length;
  const previewItems = items.slice(0, 5);

  const positions = Array.isArray(portfolioData?.positions) ? portfolioData.positions : [];
  const previewPositions = positions.slice(0, 5);
  const isPortfolioStale = Boolean(portfolioData?.is_stale || portfolioData?.stale);

  const quickActions = [
    { id: 'btn-nav-portfolio', label: 'Portfolio', target: 'portfolio', icon: <AccountBalanceWalletIcon sx={{ fontSize: 17 }} />, tone: 'primary' },
    { id: 'btn-nav-analytics', label: 'P/L Analytics', target: 'analytics', icon: <ShowChartIcon sx={{ fontSize: 17 }} />, tone: 'info' },
    { id: 'btn-nav-watchlist', label: 'Watchlist', target: 'l0?tab=watchlist', icon: <ViewListIcon sx={{ fontSize: 17 }} />, tone: 'primary' },
    { id: 'btn-nav-funnel', label: 'Screening Funnel', target: 'l0?tab=funnel', icon: <FilterAltIcon sx={{ fontSize: 17 }} />, tone: 'info' },
    { id: 'btn-nav-agents', label: 'L1–L4 Agents', target: 'agents', icon: <PsychologyIcon sx={{ fontSize: 17 }} />, tone: 'warning' },
    { id: 'btn-nav-opend', label: 'OpenD Control', target: 'settings?tab=opend', icon: <TuneIcon sx={{ fontSize: 17 }} />, tone: 'warning' },
    { id: 'btn-nav-settings', label: 'Screener Settings', target: 'settings', icon: <SettingsIcon sx={{ fontSize: 17 }} />, tone: 'success' },
    { id: 'btn-nav-logs', label: 'Container Logs', target: 'logs', icon: <TerminalIcon sx={{ fontSize: 17 }} />, tone: 'secondary' },
  ];

  const toneStyle = (tone) => {
    const palette = tokens[tone] || tokens.info;
    return { backgroundColor: palette.soft, color: palette.main };
  };

  return (
    <Box id="page-overview" sx={{ display: 'flex', flexDirection: 'column', gap: { xs: 2, sm: 2.5 } }}>
      {/* 1. Overview Header (No duplicate Mode / US Market chips — those live in the sticky topbar) */}
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 1.5,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
          <Box
            sx={{
              width: 40,
              height: 40,
              borderRadius: '8px',
              backgroundColor: tokens.primary.main,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#FFFFFF',
              boxShadow: '0 2px 8px 0 rgba(255, 107, 0, 0.30)',
              flexShrink: 0,
            }}
          >
            <DashboardIcon sx={{ fontSize: 22 }} />
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Typography
              variant="h5"
              sx={{
                fontWeight: 700,
                fontSize: { xs: '1.15rem', sm: '1.4rem' },
                lineHeight: 1.25,
              }}
            >
              Overview &amp; Market Performance
            </Typography>
            <Typography
              variant="body2"
              sx={{
                color: 'text.secondary',
                mt: 0.25,
                fontSize: { xs: '0.78rem', sm: '0.84rem' },
              }}
            >
              Live snapshot of equity, active positions, watchlist, OpenD gateway, and API quota.
            </Typography>
          </Box>
        </Box>

        {/* Actionable Status Pills */}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Chip
            size="small"
            id="chip-trading-enabled-overview"
            icon={autoTradeMeta.icon}
            label={autoTradeMeta.label}
            sx={{
              fontWeight: 700,
              borderRadius: 1.5,
              ...toneStyle(autoTradeMeta.tone),
            }}
          />
          {lastUpdated && (
            <Chip
              size="small"
              id="chip-last-updated-overview"
              icon={<AccessTimeIcon sx={{ fontSize: '13px !important' }} />}
              label={`Updated ${lastUpdated}`}
              sx={{
                fontWeight: 600,
                borderRadius: 1.5,
                ...toneStyle('secondary'),
              }}
            />
          )}
        </Box>
      </Box>

      {/* 2. Unified 4-Card KPI Row */}
      <KpiCards
        statusData={statusData}
        dataPayload={dataPayload}
        portfolioData={portfolioData}
        onNavigate={onNavigate}
      />

      {/* 3. Balanced 2-Column Content Architecture */}
      <Grid container spacing={2.5} alignItems="stretch">
        {/* Left Column (8 Col): Open Positions & Watchlist Snapshots */}
        <Grid item xs={12} lg={8}>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, height: '100%' }}>
            {/* Card A: Open Positions Snapshot */}
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper' }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 }, '&:last-child': { pb: { xs: 2, sm: 2.5 } } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <AccountBalanceWalletIcon sx={{ color: tokens.primary.main, fontSize: 20 }} />
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, fontSize: { xs: '0.94rem', sm: '1rem' } }}>
                      Open Positions Snapshot
                    </Typography>
                    {isPortfolioStale && (
                      <Chip size="small" label="Stale" sx={{ height: 20, fontSize: '0.66rem', fontWeight: 700, ...toneStyle('warning') }} />
                    )}
                  </Box>
                  <Button
                    size="small"
                    endIcon={<ArrowOutwardIcon sx={{ fontSize: 14 }} />}
                    onClick={() => navigate('portfolio')}
                    sx={{ textTransform: 'none', fontWeight: 600, fontSize: '0.78rem' }}
                  >
                    View Portfolio ({positions.length})
                  </Button>
                </Box>

                {previewPositions.length === 0 ? (
                  <Box sx={{ py: 2.5, textAlign: 'center' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                      No active open positions right now.
                    </Typography>
                  </Box>
                ) : (
                  <>
                    {/* Desktop Table */}
                    <TableContainer sx={{ display: { xs: 'none', sm: 'block' }, borderRadius: 1.5 }}>
                      <Table size="small">
                        <TableHead>
                          <TableRow sx={{ '& th': { fontWeight: 700, fontSize: '0.73rem', color: 'text.secondary', py: 1 } }}>
                            <TableCell>Symbol</TableCell>
                            <TableCell align="right">Qty</TableCell>
                            <TableCell align="right">Entry &rarr; Now</TableCell>
                            <TableCell align="right">Net Unrealized P/L</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {previewPositions.map((pos, idx) => {
                            const sym = pos.symbol || pos.code || `POS-${idx}`;
                            const plNum = parseFinite(pos.net_unrealized_pl ?? pos.unrealized_pl);
                            const plPctNum = parseFinite(pos.net_pl_pct ?? pos.unrealized_pl_pct);
                            const qtyNum = parseFinite(pos.qty);
                            const isPos = plNum !== null && plNum >= 0;
                            const cost = pos.bought_price ?? pos.cost_price;
                            const now = pos.current_price ?? pos.nominal_price;
                            const plLabel = plNum === null
                              ? 'N/A'
                              : `${formatSignedCurrency(plNum)}${plPctNum !== null ? ` (${plPctNum >= 0 ? '+' : ''}${plPctNum.toFixed(2)}%)` : ''}`;
                            return (
                              <TableRow
                                key={pos.position_id || sym}
                                hover
                                role="button"
                                tabIndex={0}
                                aria-label={`Open portfolio position ${sym}`}
                                onClick={() => navigate('portfolio')}
                                onKeyDown={makeRowKeyHandler('portfolio')}
                                sx={{
                                  cursor: 'pointer',
                                  '& td': { py: 1, fontSize: '0.8rem' },
                                  '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                                }}
                              >
                                <TableCell sx={{ maxWidth: 220 }}>
                                  <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.primary' }}>
                                    {sym}
                                  </Typography>
                                  {pos.stock_name && (
                                    <Typography
                                      variant="caption"
                                      noWrap
                                      sx={{ display: 'block', color: 'text.secondary', fontSize: '0.7rem', maxWidth: 200 }}
                                    >
                                      {pos.stock_name}
                                    </Typography>
                                  )}
                                </TableCell>
                                <TableCell align="right" sx={{ fontWeight: 600 }}>
                                  {qtyNum !== null ? qtyNum : '-'}
                                </TableCell>
                                <TableCell align="right" sx={{ color: 'text.secondary', whiteSpace: 'nowrap' }}>
                                  {formatCurrency(cost)} &rarr; <Box component="span" sx={{ color: 'text.primary', fontWeight: 600 }}>{formatCurrency(now)}</Box>
                                </TableCell>
                                <TableCell align="right">
                                  <Chip
                                    size="small"
                                    label={plLabel}
                                    sx={{
                                      height: 22,
                                      fontSize: '0.7rem',
                                      fontWeight: 700,
                                      borderRadius: 1,
                                      ...toneStyle(plNum === null ? 'secondary' : (isPos ? 'success' : 'error')),
                                    }}
                                  />
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </TableContainer>

                    {/* Mobile Stacked Cards */}
                    <Box sx={{ display: { xs: 'flex', sm: 'none' }, flexDirection: 'column', gap: 1 }}>
                      {previewPositions.map((pos, idx) => {
                        const sym = pos.symbol || pos.code || `POS-${idx}`;
                        const plNum = parseFinite(pos.net_unrealized_pl ?? pos.unrealized_pl);
                        const plPctNum = parseFinite(pos.net_pl_pct ?? pos.unrealized_pl_pct);
                        const qtyNum = parseFinite(pos.qty);
                        const isPos = plNum !== null && plNum >= 0;
                        const cost = pos.bought_price ?? pos.cost_price;
                        const now = pos.current_price ?? pos.nominal_price;
                        const plLabel = plNum === null
                          ? 'N/A'
                          : `${formatSignedCurrency(plNum)}${plPctNum !== null ? ` (${plPctNum >= 0 ? '+' : ''}${plPctNum.toFixed(1)}%)` : ''}`;
                        return (
                          <Box
                            key={pos.position_id || sym}
                            role="button"
                            tabIndex={0}
                            aria-label={`Open portfolio position ${sym}`}
                            onClick={() => navigate('portfolio')}
                            onKeyDown={makeRowKeyHandler('portfolio')}
                            sx={{
                              p: 1.25,
                              borderRadius: 1.5,
                              border: '1px solid',
                              borderColor: 'divider',
                              cursor: 'pointer',
                              display: 'flex',
                              justifyContent: 'space-between',
                              alignItems: 'center',
                              gap: 1,
                              '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                            }}
                          >
                            <Box sx={{ minWidth: 0 }}>
                              <Typography variant="body2" sx={{ fontWeight: 700 }}>{sym}</Typography>
                              <Typography variant="caption" noWrap sx={{ display: 'block', color: 'text.secondary' }}>
                                Qty {qtyNum !== null ? qtyNum : '-'} &bull; {formatCurrency(cost)} &rarr; {formatCurrency(now)}
                              </Typography>
                            </Box>
                            <Chip
                              size="small"
                              label={plLabel}
                              sx={{ height: 22, fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(plNum === null ? 'secondary' : (isPos ? 'success' : 'error')) }}
                            />
                          </Box>
                        );
                      })}
                    </Box>
                  </>
                )}
              </CardContent>
            </Card>

            {/* Card B: Watchlist Snapshot Preview */}
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', flexGrow: 1 }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 }, '&:last-child': { pb: { xs: 2, sm: 2.5 } } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                    <TrendingUpIcon sx={{ color: tokens.primary.main, fontSize: 20 }} />
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, fontSize: { xs: '0.94rem', sm: '1rem' } }}>
                      Watchlist Snapshot
                    </Typography>
                    <Chip size="small" label={`${momentumCount} Mom • ${setupCount} Setup`} sx={{ height: 20, fontSize: '0.66rem', fontWeight: 600, ...toneStyle('primary') }} />
                  </Box>
                  <Button
                    size="small"
                    endIcon={<ArrowOutwardIcon sx={{ fontSize: 14 }} />}
                    onClick={() => navigate('l0?tab=watchlist')}
                    sx={{ textTransform: 'none', fontWeight: 600, fontSize: '0.78rem' }}
                  >
                    View All ({items.length})
                  </Button>
                </Box>
                <Typography variant="caption" sx={{ display: 'block', color: 'text.secondary', mb: 1.25 }}>
                  Top {previewItems.length} active stocks in current screener order. Click a row to open L0 Watchlist.
                </Typography>

                {previewItems.length === 0 ? (
                  <Box sx={{ py: 3, textAlign: 'center' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                      No active stocks currently. Run Screening Funnel to load watchlist.
                    </Typography>
                  </Box>
                ) : (
                  <>
                    {/* Desktop Table */}
                    <TableContainer sx={{ display: { xs: 'none', sm: 'block' }, borderRadius: 1.5 }}>
                      <Table size="small">
                        <TableHead>
                          <TableRow sx={{ '& th': { fontWeight: 700, fontSize: '0.73rem', color: 'text.secondary', py: 1 } }}>
                            <TableCell>Symbol</TableCell>
                            <TableCell>Lane</TableCell>
                            <TableCell align="right">Price</TableCell>
                            <TableCell align="right">Change</TableCell>
                            <TableCell align="right">15m RVOL</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {previewItems.map((c) => {
                            const chg = Number.isFinite(Number(c.change_pct)) ? Number(c.change_pct) : 0;
                            const isPos = chg >= 0;
                            const isMomentum = String(c.lane || '').toUpperCase() === 'MOMENTUM';
                            return (
                              <TableRow
                                key={c.symbol}
                                hover
                                role="button"
                                tabIndex={0}
                                aria-label={`Open watchlist for ${c.symbol}`}
                                onClick={() => navigate('l0?tab=watchlist')}
                                onKeyDown={makeRowKeyHandler('l0?tab=watchlist')}
                                sx={{
                                  cursor: 'pointer',
                                  '& td': { py: 1, fontSize: '0.8rem' },
                                  '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                                }}
                              >
                                <TableCell sx={{ maxWidth: 240 }}>
                                  <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.primary' }}>
                                    {c.symbol}
                                  </Typography>
                                  <Typography
                                    variant="caption"
                                    noWrap
                                    sx={{ display: 'block', color: 'text.secondary', fontSize: '0.7rem', maxWidth: 220 }}
                                    title={c.name || ''}
                                  >
                                    {c.name || '-'}
                                  </Typography>
                                </TableCell>
                                <TableCell>
                                  <Chip
                                    size="small"
                                    label={c.lane || 'SETUP'}
                                    sx={{
                                      height: 20,
                                      fontSize: '0.65rem',
                                      fontWeight: 700,
                                      borderRadius: 1,
                                      ...toneStyle(isMomentum ? 'primary' : 'info'),
                                    }}
                                  />
                                </TableCell>
                                <TableCell align="right" sx={{ fontWeight: 600 }}>
                                  {formatCurrency(c.price)}
                                </TableCell>
                                <TableCell align="right">
                                  <Chip
                                    size="small"
                                    label={`${isPos ? '+' : ''}${chg.toFixed(2)}%`}
                                    sx={{
                                      height: 20,
                                      fontSize: '0.68rem',
                                      fontWeight: 700,
                                      borderRadius: 1,
                                      ...toneStyle(isPos ? 'success' : 'error'),
                                    }}
                                  />
                                </TableCell>
                                <TableCell align="right" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                                  {Number.isFinite(Number(c.rvol_15m)) ? `${Number(c.rvol_15m).toFixed(2)}x` : '0.00x'}
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </TableContainer>

                    {/* Mobile Stacked Rows (no clipped Change / RVOL) */}
                    <Box sx={{ display: { xs: 'flex', sm: 'none' }, flexDirection: 'column', gap: 1 }}>
                      {previewItems.map((c) => {
                        const chg = Number.isFinite(Number(c.change_pct)) ? Number(c.change_pct) : 0;
                        const isPos = chg >= 0;
                        const isMomentum = String(c.lane || '').toUpperCase() === 'MOMENTUM';
                        return (
                          <Box
                            key={c.symbol}
                            role="button"
                            tabIndex={0}
                            aria-label={`Open watchlist for ${c.symbol}`}
                            onClick={() => navigate('l0?tab=watchlist')}
                            onKeyDown={makeRowKeyHandler('l0?tab=watchlist')}
                            sx={{
                              p: 1.25,
                              borderRadius: 1.5,
                              border: '1px solid',
                              borderColor: 'divider',
                              cursor: 'pointer',
                              display: 'flex',
                              justifyContent: 'space-between',
                              alignItems: 'center',
                              gap: 1,
                              '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                            }}
                          >
                            <Box sx={{ minWidth: 0, flex: 1 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                                <Typography variant="body2" sx={{ fontWeight: 700 }}>{c.symbol}</Typography>
                                <Chip
                                  size="small"
                                  label={c.lane || 'SETUP'}
                                  sx={{ height: 18, fontSize: '0.6rem', fontWeight: 700, borderRadius: 1, ...toneStyle(isMomentum ? 'primary' : 'info') }}
                                />
                              </Box>
                              <Typography variant="caption" noWrap sx={{ display: 'block', color: 'text.secondary', fontSize: '0.7rem' }}>
                                {c.name || '-'}
                              </Typography>
                            </Box>
                            <Box sx={{ textAlign: 'right', flexShrink: 0 }}>
                              <Typography variant="body2" sx={{ fontWeight: 700, lineHeight: 1.2 }}>
                                {formatCurrency(c.price)}
                              </Typography>
                              <Typography
                                variant="caption"
                                sx={{
                                  fontWeight: 700,
                                  fontSize: '0.68rem',
                                  color: isPos ? tokens.success.main : tokens.error.main,
                                }}
                              >
                                {`${isPos ? '+' : ''}${chg.toFixed(2)}%`} &bull; {Number.isFinite(Number(c.rvol_15m)) ? `${Number(c.rvol_15m).toFixed(2)}x` : '0.00x'}
                              </Typography>
                            </Box>
                          </Box>
                        );
                      })}
                    </Box>
                  </>
                )}
              </CardContent>
            </Card>
          </Box>
        </Grid>

        {/* Right Column (4 Col): Dynamic Diagnostics & Compact Quick Actions */}
        <Grid item xs={12} lg={4}>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, height: '100%' }}>
            {/* Card C: Dynamic System Health & Diagnostics */}
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper' }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 }, '&:last-child': { pb: { xs: 2, sm: 2.5 } } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2, gap: 1 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
                    <StorageIcon sx={{ color: tokens.primary.main, fontSize: 20 }} />
                    <Typography variant="subtitle1" noWrap sx={{ fontWeight: 700, fontSize: { xs: '0.94rem', sm: '1rem' } }}>
                      Health &amp; Diagnostics
                    </Typography>
                  </Box>
                  <Chip
                    id="chip-diagnostics-overall"
                    size="small"
                    label={diag.overall.label}
                    sx={{ fontWeight: 700, fontSize: '0.68rem', borderRadius: 1, flexShrink: 0, ...toneStyle(diag.overall.tone) }}
                  />
                </Box>

                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.4 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.82rem' }}>
                        Active Trading Mode
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                        {isSwingMode ? 'Top-Down Radar + 1H Trigger' : 'Intraday Scan 5M + Wyckoff 5M/15M'}
                      </Typography>
                    </Box>
                    <Chip
                      size="small"
                      id="chip-diagnostics-trading-mode"
                      label={isSwingMode ? 'SWING' : 'DAY'}
                      sx={{ fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(isSwingMode ? 'primary' : 'info') }}
                    />
                  </Box>
                  <Divider />

                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.82rem' }}>
                        Moomoo OpenD Gateway
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                        127.0.0.1:11111 (API) &bull; 22222 (Telnet)
                      </Typography>
                    </Box>
                    <Chip
                      size="small"
                      label={diag.opend.label}
                      sx={{ fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(diag.opend.tone) }}
                    />
                  </Box>
                  <Divider />

                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.82rem' }}>
                        MCP FastAPI Bridge
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                        Internal API gateway
                      </Typography>
                    </Box>
                    <Chip
                      id="chip-diagnostics-bridge"
                      size="small"
                      label={diag.bridge.label}
                      sx={{ fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(diag.bridge.tone) }}
                    />
                  </Box>
                  <Divider />

                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.82rem' }}>
                        Dashboard Config API
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                        /api/status liveness
                      </Typography>
                    </Box>
                    <Chip
                      id="chip-diagnostics-db"
                      size="small"
                      label={diag.db.label}
                      sx={{ fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(diag.db.tone) }}
                    />
                  </Box>
                  <Divider />

                  <Box
                    id="overview-kline-quota-row"
                    role="button"
                    tabIndex={0}
                    aria-label="Open K-Line quota details"
                    onClick={() => navigate('quota')}
                    onKeyDown={makeRowKeyHandler('quota')}
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      cursor: 'pointer',
                      gap: 1,
                      p: 0.5,
                      borderRadius: 1,
                      '&:hover': { backgroundColor: 'action.hover' },
                      '&:focus-visible': { backgroundColor: 'action.hover', outline: `2px solid ${tokens.primary.main}`, outlineOffset: 1 },
                    }}
                    title="Click to view real Moomoo K-line quota details"
                  >
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.82rem' }}>
                        K-Line Quota (OpenAPI)
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                        {diag.quota.isConnected
                          ? `${diag.quota.remaining} remaining (Click for details)`
                          : 'Quota unavailable (Click for details)'}
                      </Typography>
                    </Box>
                    <Chip
                      size="small"
                      label={diag.quota.label}
                      sx={{ fontSize: '0.68rem', fontWeight: 700, borderRadius: 1, flexShrink: 0, ...toneStyle(diag.quota.tone) }}
                    />
                  </Box>
                </Box>
              </CardContent>
            </Card>

            {/* Card D: Compact Quick Actions (8 direct module shortcuts) */}
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', flexGrow: 1 }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 }, '&:last-child': { pb: { xs: 2, sm: 2.5 } } }}>
                <Typography variant="subtitle1" sx={{ fontWeight: 700, fontSize: { xs: '0.94rem', sm: '1rem' }, mb: 0.4 }}>
                  Quick Actions
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mb: 1.75 }}>
                  Direct shortcuts to core trading &amp; ops views
                </Typography>

                <Grid container spacing={1.25}>
                  {quickActions.map((action) => (
                    <Grid item xs={6} key={action.id}>
                      <Button
                        id={action.id}
                        fullWidth
                        variant="outlined"
                        size="small"
                        onClick={() => navigate(action.target)}
                        startIcon={action.icon}
                        sx={{
                          justifyContent: 'flex-start',
                          borderRadius: '8px',
                          py: 1,
                          px: 1.25,
                          fontSize: '0.76rem',
                          fontWeight: 600,
                          textTransform: 'none',
                          borderColor: 'divider',
                          color: 'text.primary',
                          '& .MuiButton-startIcon': { color: (tokens[action.tone] || tokens.primary).main, mr: 0.75 },
                          '&:hover': {
                            borderColor: (tokens[action.tone] || tokens.primary).main,
                            backgroundColor: (tokens[action.tone] || tokens.primary).soft,
                          },
                        }}
                      >
                        <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {action.label}
                        </Box>
                      </Button>
                    </Grid>
                  ))}
                </Grid>
              </CardContent>
            </Card>
          </Box>
        </Grid>
      </Grid>
    </Box>
  );
}
