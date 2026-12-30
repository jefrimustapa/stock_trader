import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Box,
  Typography,
  Grid,
  TextField,
  Button,
  Chip,
  Alert,
  CircularProgress,
  Card,
  CardContent,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
  Paper,
  InputAdornment,
  LinearProgress,
  Tooltip,
  IconButton,
  MenuItem,
  Select,
  FormControl,
  Stack,
  useTheme,
} from '@mui/material';
import QueryStatsIcon from '@mui/icons-material/QueryStats';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import SearchIcon from '@mui/icons-material/Search';
import CloseIcon from '@mui/icons-material/Close';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import ScheduleIcon from '@mui/icons-material/Schedule';
import PieChartIcon from '@mui/icons-material/PieChart';
import InventoryIcon from '@mui/icons-material/Inventory';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import DownloadIcon from '@mui/icons-material/Download';
import CandlestickChartIcon from '@mui/icons-material/CandlestickChart';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import FilterListOffIcon from '@mui/icons-material/FilterListOff';
import { getMoomooTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import { KlineDrawer } from '../components/KlineDrawer';
import {
  toFiniteNumber,
  getQuotaStatusMeta,
  isCounterExpired,
  computeQuotaSummary,
  filterAndSortCounters,
  formatQuotaDate,
  buildQuotaCsv,
} from '../utils/quotaHelpers';

const SORT_OPTIONS = [
  { value: 'days_remaining:asc', label: 'Soonest Expiry' },
  { value: 'days_remaining:desc', label: 'Latest Expiry' },
  { value: 'expires_at:asc', label: 'Expiry Date (Asc)' },
  { value: 'expires_at:desc', label: 'Expiry Date (Desc)' },
  { value: 'request_time:desc', label: 'Newest Request' },
  { value: 'request_time:asc', label: 'Oldest Request' },
  { value: 'symbol:asc', label: 'Symbol (A-Z)' },
  { value: 'symbol:desc', label: 'Symbol (Z-A)' },
  { value: 'watchlist:desc', label: 'Watchlist First' },
  { value: 'watchlist:asc', label: 'Removed First' },
];

export function QuotaPage({ initialQuotaData = null, onNavigate = null, tradingMode = 'DAY' }) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);

  const [quotaData, setQuotaData] = useState(initialQuotaData);
  const [loading, setLoading] = useState(!initialQuotaData);
  const [error, setError] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [activeFilter, setActiveFilter] = useState('all');
  const [sortBy, setSortBy] = useState('days_remaining');
  const [sortDir, setSortDir] = useState('asc');
  const [chartStock, setChartStock] = useState(null);

  const navigateTo = useCallback(
    (pageId) => {
      if (typeof onNavigate === 'function') {
        onNavigate(pageId);
        return;
      }
      if (typeof window !== 'undefined') {
        window.location.hash = `#/${pageId}`;
      }
    },
    [onNavigate]
  );

  const fetchQuotaData = useCallback(async (force = false) => {
    setLoading(true);
    setError(null);
    try {
      const url = force ? '/api/screener/kline-quota?force=1' : '/api/screener/kline-quota';
      const res = await apiFetch(url);
      if (!res.ok) {
        throw new Error(`Server error: ${res.status} ${res.statusText}`);
      }
      const data = await res.json();
      setQuotaData(data);
    } catch (err) {
      console.error('[QuotaPage] Failed to load K-line quota:', err);
      setError(err.message || 'Failed to connect to K-line quota endpoint.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!initialQuotaData) {
      fetchQuotaData(false);
    }
  }, [fetchQuotaData, initialQuotaData]);

  const moomooQuota = quotaData?.moomoo_quota;
  const rawRemainNum = toFiniteNumber(moomooQuota?.remain_quota);
  const rawUsedNum = toFiniteNumber(moomooQuota?.used_quota);
  const isMoomooConnected = Boolean(
    moomooQuota &&
      moomooQuota.status === 'HEALTHY' &&
      moomooQuota.connected &&
      rawRemainNum !== null &&
      rawUsedNum !== null
  );
  const realRemain = isMoomooConnected ? Math.max(0, rawRemainNum) : null;
  const realUsed = isMoomooConnected ? Math.max(0, rawUsedNum) : null;
  const rawTotalNum = toFiniteNumber(moomooQuota?.total_quota);
  const computedRealTotal = isMoomooConnected
    ? (rawTotalNum !== null && rawTotalNum > 0 ? rawTotalNum : (realUsed + realRemain))
    : toFiniteNumber(quotaData?.total_quota);
  const realTotal = computedRealTotal !== null && computedRealTotal > 0 ? computedRealTotal : null;
  const realTotalLabel = realTotal !== null ? String(realTotal) : '-';
  const realPercent =
    isMoomooConnected && realTotal > 0 ? Number(((realUsed / realTotal) * 100).toFixed(1)) : null;
  const clampedPercent = realPercent === null ? 0 : Math.min(100, Math.max(0, realPercent));

  const isCacheHit = Boolean(quotaData?.cache_hit ?? moomooQuota?.cache_hit);
  const lastUpdatedIso = quotaData?.cached_at || moomooQuota?.cached_at || quotaData?.as_of || null;
  const realtimeQuota = quotaData?.realtime_quota || null;
  const hasRealtimeQuota = Boolean(
    realtimeQuota &&
      realtimeQuota.available &&
      toFiniteNumber(realtimeQuota.used_slots) !== null &&
      toFiniteNumber(realtimeQuota.total_slots) !== null
  );

  // Real Moomoo OpenAPI counter list (fail-closed: empty when OpenD unavailable)
  const rawCounters = useMemo(() => {
    if (!isMoomooConnected) return [];
    if (Array.isArray(moomooQuota?.detail_list)) return moomooQuota.detail_list;
    if (Array.isArray(quotaData?.moomoo_counters)) return quotaData.moomoo_counters;
    return [];
  }, [isMoomooConnected, moomooQuota, quotaData]);

  const summary = useMemo(() => computeQuotaSummary(rawCounters), [rawCounters]);

  const filteredCounters = useMemo(
    () =>
      filterAndSortCounters(rawCounters, {
        query: searchQuery,
        filter: activeFilter,
        sortBy,
        sortDir,
      }),
    [rawCounters, searchQuery, activeFilter, sortBy, sortDir]
  );

  const statusMeta = getQuotaStatusMeta(isMoomooConnected, realPercent ?? 0);
  const tonePalette = tokens[statusMeta.tone] || tokens.secondary;

  const formatMoomooError = (rawErr) => {
    if (!rawErr) return 'Moomoo OpenD unreachable';
    const str = String(rawErr);
    if (/ECONNREFUSED|Connection refused|not reachable/i.test(str)) {
      return 'Moomoo OpenD unreachable';
    }
    if (/ETIMEDOUT|timeout/i.test(str)) {
      return 'Connection to Moomoo OpenD timed out';
    }
    if (/not authenticated|WAIT_LOGIN/i.test(str)) {
      return 'OpenD gateway not logged in to broker';
    }
    return str;
  };

  const handleSortClick = (column) => {
    if (sortBy === column) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(column);
      setSortDir(column === 'request_time' || column === 'watchlist' ? 'desc' : 'asc');
    }
  };

  const handleClearFilters = () => {
    setSearchQuery('');
    setActiveFilter('all');
  };

  const handleExportCsv = () => {
    if (!isMoomooConnected || filteredCounters.length === 0 || typeof document === 'undefined') return;
    const csv = buildQuotaCsv(filteredCounters);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    const dateTag = new Date().toISOString().slice(0, 10);
    link.href = url;
    link.setAttribute('download', `kline-quota-${dateTag}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const hasActiveFilters = Boolean(searchQuery.trim() || activeFilter !== 'all');

  const filterChips = [
    { key: 'all', label: `All (${summary.total})` },
    { key: 'in_watchlist', label: `In Watchlist (${summary.inWatchlist})` },
    { key: 'removed', label: `Removed (${summary.removed})` },
    { key: 'expiring_7d', label: `Expiring <= 7d (${summary.expiring7d})` },
    { key: 'expired', label: `Expired (${summary.expired})` },
  ];

  const expiryBuckets = [
    { key: 'expiring_3d', label: '<= 3 days', count: summary.buckets.due3d, tone: 'warning' },
    { key: 'expiring_4_7d', label: '4-7 days', count: summary.buckets.due4to7d, tone: 'primary' },
    { key: 'expiring_8_14d', label: '8-14 days', count: summary.buckets.due8to14d, tone: 'info' },
    { key: 'expiring_15_30d', label: '15-30 days', count: summary.buckets.due15to30d, tone: 'success' },
    { key: 'expired', label: 'Expired', count: summary.buckets.expired, tone: 'secondary' },
  ];

  const getDaysChipColors = (expired, days) => {
    if (expired) return { bg: tokens.secondary.soft, text: tokens.secondary.main, bar: tokens.secondary.main };
    if (days !== null && days <= 3) return { bg: tokens.warning.soft, text: tokens.warning.main, bar: tokens.warning.main };
    if (days !== null && days <= 7) return { bg: tokens.primary.soft, text: tokens.primary.main, bar: tokens.primary.main };
    return { bg: tokens.info.soft, text: tokens.info.main, bar: tokens.info.main };
  };

  const cardSx = {
    height: '100%',
    borderRadius: 2.5,
    border: '1px solid',
    borderColor: 'divider',
    boxShadow: 'none',
  };

  return (
    <Box id="quota-page" sx={{ width: '100%', mb: 4 }}>
      {/* Header */}
      <Box
        sx={{
          mb: 3,
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: { xs: 'flex-start', md: 'center' },
          justifyContent: 'space-between',
          gap: 2,
        }}
      >
        <Box>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.25 }}>
            <Box
              sx={{
                width: 38,
                height: 38,
                borderRadius: '8px',
                backgroundColor: tokens.primary.soft,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: tokens.primary.main,
                flexShrink: 0,
              }}
            >
              <QueryStatsIcon sx={{ fontSize: 22 }} />
            </Box>
            <Typography variant="h5" sx={{ fontWeight: 700, letterSpacing: -0.5 }}>
              30-Day K-Line Quota Usage
            </Typography>
            <Chip
              size="small"
              label={isMoomooConnected ? `Quota Limit: ${realTotalLabel} Symbols` : 'Quota Limit: -'}
              sx={{
                fontWeight: 700,
                fontSize: '0.72rem',
                backgroundColor: isMoomooConnected ? tokens.primary.soft : tokens.secondary.soft,
                color: isMoomooConnected ? tokens.primary.main : 'text.secondary',
              }}
            />
            {isCacheHit && (
              <Chip
                id="chip-quota-cached"
                size="small"
                label="Cached (30s)"
                sx={{
                  fontWeight: 600,
                  fontSize: '0.68rem',
                  backgroundColor: tokens.secondary.soft,
                  color: tokens.secondary.main,
                }}
              />
            )}
          </Box>
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            spacing={{ xs: 0.5, sm: 1.5 }}
            alignItems={{ xs: 'flex-start', sm: 'center' }}
            sx={{ mt: 0.6, ml: { xs: 0, sm: 6 } }}
          >
            <Typography variant="body2" sx={{ color: 'text.secondary' }}>
              Live Moomoo OpenAPI 30-day rolling historical K-Line quota &amp; expiry forecast.
            </Typography>
            {lastUpdatedIso && (
              <Typography id="text-quota-last-updated" variant="caption" sx={{ color: 'text.disabled' }}>
                Updated: {formatQuotaDate(lastUpdatedIso)}
              </Typography>
            )}
          </Stack>
        </Box>

        <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}>
          <Button
            id="btn-goto-watchlist"
            variant="text"
            size="small"
            endIcon={<OpenInNewIcon sx={{ fontSize: 14 }} />}
            onClick={() => navigateTo('l0')}
            sx={{ textTransform: 'none', fontWeight: 600, borderRadius: 2 }}
          >
            Watchlist
          </Button>
          <Button
            id="btn-goto-settings"
            variant="text"
            size="small"
            endIcon={<OpenInNewIcon sx={{ fontSize: 14 }} />}
            onClick={() => navigateTo('settings')}
            sx={{ textTransform: 'none', fontWeight: 600, borderRadius: 2 }}
          >
            Settings
          </Button>
          <Tooltip title="Refresh live 30-day K-line quota & real-time slots (bypasses 30s cache)" arrow>
            <span>
              <Button
                id="btn-refresh-quota"
                variant="contained"
                size="small"
                startIcon={<RestartAltIcon />}
                onClick={() => fetchQuotaData(true)}
                disabled={loading}
                sx={{ textTransform: 'none', fontWeight: 600, borderRadius: 2, boxShadow: 'none' }}
              >
                Refresh Quota
              </Button>
            </span>
          </Tooltip>
        </Box>
      </Box>

      {/* Unavailable Alert (Only shown when OpenD unavailable / error; green banner stays removed per HOM-239) */}
      {moomooQuota && !isMoomooConnected ? (
        <Alert
          id="banner-moomoo-quota-unavailable"
          severity="warning"
          icon={<WarningAmberIcon sx={{ fontSize: 20 }} />}
          action={
            <Button
              color="inherit"
              size="small"
              onClick={() => navigateTo('settings')}
              sx={{ textTransform: 'none', fontWeight: 700, whiteSpace: 'nowrap' }}
            >
              Open Settings
            </Button>
          }
          sx={{
            mb: 2.5,
            borderRadius: 2,
            fontSize: '0.82rem',
            backgroundColor: tokens.warning.soft,
            color: 'text.primary',
            '& .MuiAlert-icon': { color: tokens.warning.main },
          }}
        >
          <Typography variant="body2" sx={{ fontSize: '0.82rem', fontWeight: 700, display: 'inline' }}>
            Real Moomoo OpenAPI Quota:&nbsp;
          </Typography>
          <Chip
            size="small"
            label="UNAVAILABLE"
            sx={{
              fontWeight: 700,
              fontSize: '0.68rem',
              mr: 1,
              backgroundColor: tokens.error.soft,
              color: tokens.error.main,
            }}
          />
          Real Remaining: <strong>-</strong> ({formatMoomooError(moomooQuota?.error)}). Under fail-closed rules, remaining quota is unavailable.
        </Alert>
      ) : null}

      {/* High Utilization Alert */}
      {isMoomooConnected && (statusMeta.level === 'warning' || statusMeta.level === 'critical') && (
        <Alert
          severity={statusMeta.level === 'critical' ? 'error' : 'warning'}
          sx={{
            mb: 2.5,
            borderRadius: 2,
            fontSize: '0.82rem',
            backgroundColor: statusMeta.level === 'critical' ? tokens.error.soft : tokens.warning.soft,
            color: 'text.primary',
          }}
        >
          Quota utilization is <strong>{realPercent ?? '-'}%</strong> ({realUsed}/{realTotalLabel} symbols).{' '}
          {summary.removed > 0
            ? `${summary.removed} removed symbol(s) still occupy slots until expiration.`
            : 'All used symbols are currently in your watchlist.'}
        </Alert>
      )}

      {error && (
        <Alert
          severity="error"
          sx={{ mb: 2.5, borderRadius: 2 }}
          action={
            <Button color="inherit" size="small" onClick={() => fetchQuotaData(true)}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}

      {/* 4 Actionable KPI Cards */}
      <Grid container spacing={2} sx={{ mb: 2.5 }}>
        {/* Card 1: Remaining Capacity */}
        <Grid item xs={12} sm={6} md={3}>
          <Card id="kpi-quota-remaining" sx={cardSx}>
            <CardContent
              sx={{
                p: 2.25,
                height: '100%',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                '&:last-child': { pb: 2.25 },
              }}
            >
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: isMoomooConnected ? tokens.info.soft : tokens.secondary.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: isMoomooConnected ? tokens.info.main : 'text.secondary',
                    }}
                  >
                    <InventoryIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={isMoomooConnected ? `${realRemain} Remaining` : 'Unavailable'}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: isMoomooConnected ? tokens.info.soft : tokens.error.soft,
                      color: isMoomooConnected ? tokens.info.main : tokens.error.main,
                    }}
                  />
                </Box>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Real Remaining Quota (Moomoo)
                </Typography>
                <Typography variant="h5" sx={{ fontWeight: 700, mt: 0.4 }}>
                  {isMoomooConnected ? `${realRemain} / ${realTotalLabel}` : '-'}
                </Typography>
              </Box>

              <Box sx={{ mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.6 }}>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                    Available Capacity
                  </Typography>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: '0.72rem' }}>
                    {isMoomooConnected ? `${Math.max(0, 100 - Math.round(clampedPercent))}%` : '-'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  value={isMoomooConnected ? Math.max(0, 100 - clampedPercent) : 0}
                  sx={{
                    height: 5,
                    borderRadius: 3,
                    backgroundColor: (t) => t.palette.divider,
                    '& .MuiLinearProgress-bar': {
                      backgroundColor: tokens.info.main,
                      borderRadius: 3,
                    },
                  }}
                />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 2: Used Quota & Watchlist Split */}
        <Grid item xs={12} sm={6} md={3}>
          <Card id="kpi-quota-used" sx={cardSx}>
            <CardContent
              sx={{
                p: 2.25,
                height: '100%',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                '&:last-child': { pb: 2.25 },
              }}
            >
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: isMoomooConnected ? tokens.primary.soft : tokens.secondary.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: isMoomooConnected ? tokens.primary.main : 'text.secondary',
                    }}
                  >
                    <PieChartIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={isMoomooConnected ? `${realUsed} / ${realTotalLabel} Used` : 'Unavailable'}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: isMoomooConnected ? tokens.primary.soft : tokens.error.soft,
                      color: isMoomooConnected ? tokens.primary.main : tokens.error.main,
                    }}
                  />
                </Box>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Used Quota (Moomoo)
                </Typography>
                <Typography variant="h5" sx={{ fontWeight: 700, mt: 0.4 }}>
                  {isMoomooConnected ? `${realUsed} Symbols` : '-'}
                </Typography>
              </Box>

              <Box sx={{ mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.6 }}>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                    {isMoomooConnected
                      ? `${summary.inWatchlist} in Watchlist · ${summary.removed} Removed`
                      : '30-Day Rolling Window'}
                  </Typography>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: '0.72rem' }}>
                    {isMoomooConnected ? `Max ${realTotalLabel}` : '-'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  value={isMoomooConnected ? clampedPercent : 0}
                  sx={{
                    height: 5,
                    borderRadius: 3,
                    backgroundColor: (t) => t.palette.divider,
                    '& .MuiLinearProgress-bar': {
                      backgroundColor:
                        statusMeta.level === 'critical'
                          ? tokens.error.main
                          : statusMeta.level === 'warning'
                            ? tokens.warning.main
                            : tokens.primary.main,
                      borderRadius: 3,
                    },
                  }}
                />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 3: Utilization Rate & Next Quota Release */}
        <Grid item xs={12} sm={6} md={3}>
          <Card id="kpi-quota-percent" sx={cardSx}>
            <CardContent
              sx={{
                p: 2.25,
                height: '100%',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                '&:last-child': { pb: 2.25 },
              }}
            >
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: isMoomooConnected ? tonePalette.soft : tokens.secondary.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: isMoomooConnected ? tonePalette.main : 'text.secondary',
                    }}
                  >
                    <ShowChartIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={isMoomooConnected ? statusMeta.severityLabel : '-'}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: isMoomooConnected ? tonePalette.soft : tokens.secondary.soft,
                      color: isMoomooConnected ? tonePalette.main : 'text.secondary',
                    }}
                  />
                </Box>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Utilization &amp; Next Release
                </Typography>
                <Typography variant="h5" sx={{ fontWeight: 700, mt: 0.4 }}>
                  {isMoomooConnected && realPercent !== null ? `${realPercent}%` : '-'}
                </Typography>
              </Box>

              <Box sx={{ mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.6, gap: 1 }}>
                  <Typography variant="caption" noWrap sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                    {isMoomooConnected && summary.nearestExpiry
                      ? `Next: ${summary.nearestExpiry.daysRemaining}d (${summary.nearestExpiry.symbol})`
                      : 'Thresholds: 75% / 90%'}
                  </Typography>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: '0.72rem', flexShrink: 0 }}>
                    {isMoomooConnected ? `${summary.expiring7d} in <=7d` : '-'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  value={isMoomooConnected ? clampedPercent : 0}
                  sx={{
                    height: 5,
                    borderRadius: 3,
                    backgroundColor: (t) => t.palette.divider,
                    '& .MuiLinearProgress-bar': {
                      backgroundColor: tonePalette.main,
                      borderRadius: 3,
                    },
                  }}
                />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 4: Status & Real-Time Subscription Slots */}
        <Grid item xs={12} sm={6} md={3}>
          <Card id="kpi-quota-status" sx={cardSx}>
            <CardContent
              sx={{
                p: 2.25,
                height: '100%',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                '&:last-child': { pb: 2.25 },
              }}
            >
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: tonePalette.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: tonePalette.main,
                    }}
                  >
                    {!isMoomooConnected || statusMeta.level === 'critical' ? (
                      <ErrorOutlineIcon sx={{ fontSize: 20 }} />
                    ) : statusMeta.level === 'warning' ? (
                      <WarningAmberIcon sx={{ fontSize: 20 }} />
                    ) : (
                      <CheckCircleOutlineIcon sx={{ fontSize: 20 }} />
                    )}
                  </Box>
                  <Chip
                    size="small"
                    label={statusMeta.label}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: tonePalette.soft,
                      color: tonePalette.main,
                    }}
                  />
                </Box>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Moomoo Quota Status
                </Typography>
                <Typography variant="h5" sx={{ fontWeight: 700, mt: 0.4, color: tonePalette.main }}>
                  {statusMeta.label}
                </Typography>
              </Box>

              <Box sx={{ mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Typography
                  id="text-realtime-quota"
                  variant="caption"
                  noWrap
                  sx={{ color: 'text.secondary', fontSize: '0.72rem', display: 'block' }}
                >
                  {hasRealtimeQuota
                    ? `RT Slots: ${realtimeQuota.used_slots}/${realtimeQuota.total_slots} (${realtimeQuota.subscribed_symbols} sym)`
                    : isMoomooConnected
                      ? 'OpenD Gateway Active'
                      : 'OpenD Gateway Unavailable'}
                </Typography>
              </Box>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* Expiry Forecast Strip */}
      {isMoomooConnected && rawCounters.length > 0 && (
        <Paper
          id="quota-expiry-forecast"
          elevation={0}
          sx={{
            mb: 2.5,
            px: 2,
            py: 1.25,
            borderRadius: 2,
            border: '1px solid',
            borderColor: 'divider',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 1,
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mr: 0.5 }}>
            <ScheduleIcon sx={{ fontSize: 16, color: 'text.secondary' }} />
            <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4 }}>
              Expiry Forecast
            </Typography>
          </Box>
          {expiryBuckets.map((bucket) => {
            const isSelected = activeFilter === bucket.key;
            const palette = tokens[bucket.tone] || tokens.secondary;
            return (
              <Chip
                key={bucket.key}
                size="small"
                clickable
                onClick={() => setActiveFilter((prev) => (prev === bucket.key ? 'all' : bucket.key))}
                label={`${bucket.label}: ${bucket.count}`}
                sx={{
                  fontWeight: 700,
                  fontSize: '0.72rem',
                  borderRadius: 1.5,
                  border: '1px solid',
                  borderColor: isSelected ? palette.main : 'transparent',
                  backgroundColor: isSelected || bucket.count > 0 ? palette.soft : tokens.secondary.soft,
                  color: isSelected || bucket.count > 0 ? palette.main : 'text.secondary',
                }}
              />
            );
          })}
        </Paper>
      )}

      {/* Search, Filter, Sort & Table Card */}
      <Card sx={{ borderRadius: 2.5, border: '1px solid', borderColor: 'divider', boxShadow: 'none' }}>
        <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
          {/* Title & Count */}
          <Box
            sx={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 1.5,
              mb: 2,
            }}
          >
            <Box>
              <Typography variant="h6" sx={{ fontWeight: 700, fontSize: '1.05rem' }}>
                Retrieved Symbols List (Moomoo OpenAPI)
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                Historical K-lines retrieved within the 30-day rolling window.
              </Typography>
            </Box>

            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}>
              <Chip
                id="chip-quota-counter-count"
                size="small"
                label={
                  isMoomooConnected
                    ? `${filteredCounters.length} / ${rawCounters.length} Symbols Retrieved`
                    : 'Unavailable'
                }
                sx={{
                  fontWeight: 600,
                  fontSize: '0.75rem',
                  borderRadius: 1.5,
                  backgroundColor: isMoomooConnected ? tokens.primary.soft : tokens.secondary.soft,
                  color: isMoomooConnected ? tokens.primary.main : 'text.secondary',
                }}
              />
              <Tooltip title="Download currently displayed table rows as CSV" arrow>
                <span>
                  <Button
                    id="btn-export-quota-csv"
                    variant="outlined"
                    size="small"
                    startIcon={<DownloadIcon />}
                    onClick={handleExportCsv}
                    disabled={!isMoomooConnected || filteredCounters.length === 0}
                    sx={{ textTransform: 'none', fontWeight: 600, borderRadius: 2 }}
                  >
                    Export CSV
                  </Button>
                </span>
              </Tooltip>
            </Box>
          </Box>

          {/* Controls Toolbar */}
          <Box
            sx={{
              display: 'flex',
              flexDirection: { xs: 'column', md: 'row' },
              alignItems: { xs: 'stretch', md: 'center' },
              justifyContent: 'space-between',
              gap: 1.5,
              mb: 2,
            }}
          >
            {/* Quick Filter Chips */}
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
              {filterChips.map((chip) => {
                const selected = activeFilter === chip.key;
                return (
                  <Chip
                    key={chip.key}
                    id={`chip-filter-${chip.key}`}
                    size="small"
                    label={chip.label}
                    clickable={isMoomooConnected}
                    disabled={!isMoomooConnected}
                    onClick={() => setActiveFilter(chip.key)}
                    sx={{
                      fontWeight: 600,
                      fontSize: '0.72rem',
                      borderRadius: 1.5,
                      border: '1px solid',
                      borderColor: selected ? tokens.primary.main : 'divider',
                      backgroundColor: selected ? tokens.primary.soft : 'transparent',
                      color: selected ? tokens.primary.main : 'text.secondary',
                    }}
                  />
                );
              })}
            </Box>

            {/* Search & Sort */}
            <Box
              sx={{
                display: 'flex',
                flexDirection: { xs: 'column', sm: 'row' },
                alignItems: { xs: 'stretch', sm: 'center' },
                gap: 1,
              }}
            >
              <TextField
                id="input-search-quota-symbol"
                size="small"
                placeholder="Search e.g. US.AAPL"
                value={searchQuery}
                disabled={!isMoomooConnected}
                onChange={(e) => setSearchQuery(e.target.value)}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 18, color: 'text.secondary' }} />
                    </InputAdornment>
                  ),
                  endAdornment: searchQuery ? (
                    <InputAdornment position="end">
                      <IconButton
                        id="btn-clear-quota-search"
                        size="small"
                        aria-label="Clear search"
                        onClick={() => setSearchQuery('')}
                      >
                        <CloseIcon sx={{ fontSize: 16 }} />
                      </IconButton>
                    </InputAdornment>
                  ) : null,
                }}
                sx={{
                  width: { xs: '100%', sm: 240 },
                  '& .MuiOutlinedInput-root': { borderRadius: 2 },
                }}
              />

              <FormControl size="small" sx={{ minWidth: { xs: '100%', sm: 165 } }}>
                <Select
                  id="select-quota-sort"
                  value={`${sortBy}:${sortDir}`}
                  disabled={!isMoomooConnected}
                  onChange={(e) => {
                    const [col, dir] = String(e.target.value).split(':');
                    setSortBy(col);
                    setSortDir(dir === 'desc' ? 'desc' : 'asc');
                  }}
                  sx={{ borderRadius: 2, fontSize: '0.82rem' }}
                >
                  {SORT_OPTIONS.map((opt) => (
                    <MenuItem key={opt.value} value={opt.value} sx={{ fontSize: '0.82rem' }}>
                      Sort: {opt.label}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          </Box>

          {/* States */}
          {loading && !quotaData ? (
            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', py: 8 }}>
              <CircularProgress size={36} color="primary" />
              <Typography variant="body2" sx={{ mt: 2, color: 'text.secondary' }}>
                Loading K-line quota records...
              </Typography>
            </Box>
          ) : !isMoomooConnected ? (
            <Box
              id="quota-opend-unavailable"
              sx={{
                p: 4,
                textAlign: 'center',
                border: '1px dashed',
                borderColor: tokens.error.main,
                borderRadius: 2,
                backgroundColor: tokens.error.soft,
              }}
            >
              <ErrorOutlineIcon sx={{ fontSize: 44, color: tokens.error.main, mb: 1 }} />
              <Typography variant="body1" sx={{ fontWeight: 700, color: tokens.error.main }}>
                Moomoo Symbol Data Unavailable
              </Typography>
              <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5, maxWidth: 520, mx: 'auto' }}>
                Connection to Moomoo OpenD gateway is not active ({formatMoomooError(moomooQuota?.error)}). K-line symbol list from Moomoo OpenAPI cannot be loaded (not a false empty list).
              </Typography>
              <Button
                variant="outlined"
                size="small"
                onClick={() => navigateTo('settings')}
                sx={{ mt: 2, textTransform: 'none', fontWeight: 600, borderRadius: 2 }}
              >
                Open Gateway Settings
              </Button>
            </Box>
          ) : rawCounters.length === 0 ? (
            <Box
              id="quota-table-empty"
              sx={{
                p: 4,
                textAlign: 'center',
                border: '1px dashed',
                borderColor: 'divider',
                borderRadius: 2,
              }}
            >
              <InventoryIcon sx={{ fontSize: 44, color: 'text.secondary', mb: 1, opacity: 0.6 }} />
              <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.primary' }}>
                No Symbols Retrieved (0 Symbols)
              </Typography>
              <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5, maxWidth: 500, mx: 'auto' }}>
                No historical K-lines retrieved from Moomoo OpenAPI within this 30-day window (0 / {realTotal ?? '-'} quota used).
              </Typography>
            </Box>
          ) : filteredCounters.length === 0 ? (
            <Box
              id="quota-no-matches"
              sx={{
                p: 4,
                textAlign: 'center',
                border: '1px dashed',
                borderColor: 'divider',
                borderRadius: 2,
              }}
            >
              <FilterListOffIcon sx={{ fontSize: 40, color: 'text.secondary', mb: 1, opacity: 0.7 }} />
              <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.primary' }}>
                No Matching Symbols
              </Typography>
              <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5 }}>
                No symbols match your current search or filter criteria.
              </Typography>
              {hasActiveFilters && (
                <Button
                  id="btn-clear-quota-filters"
                  variant="outlined"
                  size="small"
                  onClick={handleClearFilters}
                  sx={{ mt: 2, textTransform: 'none', fontWeight: 600, borderRadius: 2 }}
                >
                  Clear Filters
                </Button>
              )}
            </Box>
          ) : (
            <>
              {/* Mobile Card List (xs only) */}
              <Stack
                id="quota-mobile-list"
                spacing={1.25}
                sx={{ display: { xs: 'flex', sm: 'none' } }}
              >
                {filteredCounters.map((row, idx) => {
                  const expired = isCounterExpired(row);
                  const days = toFiniteNumber(row.days_remaining);
                  const isInWatchlist = Boolean(row.in_watchlist);
                  const sym = row.symbol || row.code || '-';
                  const dayColors = getDaysChipColors(expired, days);
                  const barPct = days === null || expired ? 0 : Math.min(100, Math.max(0, (days / 30) * 100));

                  return (
                    <Paper
                      key={`mob-${sym}-${row.request_time || ''}-${idx}`}
                      elevation={0}
                      sx={{
                        p: 1.5,
                        borderRadius: 2,
                        border: '1px solid',
                        borderColor: 'divider',
                        backgroundColor: 'background.paper',
                      }}
                    >
                      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, mb: 0.75 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0 }}>
                          <Chip
                            label={sym}
                            size="small"
                            sx={{
                              fontWeight: 700,
                              fontSize: '0.78rem',
                              borderRadius: 1.5,
                              backgroundColor: expired ? tokens.secondary.soft : tokens.primary.soft,
                              color: expired ? 'text.secondary' : tokens.primary.main,
                            }}
                          />
                          {row.name && row.name !== 'N/A' && (
                            <Typography variant="caption" noWrap sx={{ color: 'text.secondary' }}>
                              {row.name}
                            </Typography>
                          )}
                        </Box>
                        <IconButton
                          size="small"
                          aria-label={`View chart for ${sym}`}
                          onClick={() => setChartStock({ symbol: sym, name: row.name && row.name !== 'N/A' ? row.name : sym })}
                          sx={{ color: tokens.primary.main }}
                        >
                          <CandlestickChartIcon sx={{ fontSize: 20 }} />
                        </IconButton>
                      </Box>

                      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, mb: 1 }}>
                        <Chip
                          label={isInWatchlist ? 'IN WATCHLIST' : 'REMOVED'}
                          size="small"
                          sx={{
                            fontWeight: 700,
                            fontSize: '0.68rem',
                            borderRadius: 1.5,
                            backgroundColor: isInWatchlist ? tokens.success.soft : tokens.secondary.soft,
                            color: isInWatchlist ? tokens.success.main : 'text.secondary',
                          }}
                        />
                        {days !== null && (
                          <Chip
                            icon={<ScheduleIcon sx={{ fontSize: '13px !important' }} />}
                            label={expired ? 'Expired' : `${days} Days Left`}
                            size="small"
                            sx={{
                              fontWeight: 600,
                              fontSize: '0.68rem',
                              borderRadius: 1.5,
                              backgroundColor: dayColors.bg,
                              color: dayColors.text,
                            }}
                          />
                        )}
                      </Box>

                      <LinearProgress
                        variant="determinate"
                        value={barPct}
                        sx={{
                          height: 4,
                          borderRadius: 2,
                          mb: 1,
                          backgroundColor: (t) => t.palette.divider,
                          '& .MuiLinearProgress-bar': { backgroundColor: dayColors.bar, borderRadius: 2 },
                        }}
                      />

                      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.25 }}>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                          Requested: {formatQuotaDate(row.request_time)}
                        </Typography>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                          Expires: {formatQuotaDate(row.expires_at)}
                        </Typography>
                      </Box>
                    </Paper>
                  );
                })}
              </Stack>

              {/* Desktop / Tablet Table (sm+ and SSR) */}
              <TableContainer
                component={Paper}
                elevation={0}
                sx={{
                  display: { xs: 'none', sm: 'block' },
                  border: '1px solid',
                  borderColor: 'divider',
                  borderRadius: 2,
                  overflowX: 'auto',
                }}
              >
                <Table id="table-kline-quota" size="small" aria-label="K-Line Quota Table">
                  <TableHead sx={{ backgroundColor: tokens.surface.elevated }}>
                    <TableRow>
                      <TableCell sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4 }}>
                        <TableSortLabel
                          active={sortBy === 'symbol'}
                          direction={sortBy === 'symbol' ? sortDir : 'asc'}
                          onClick={() => handleSortClick('symbol')}
                        >
                          SYMBOL
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4 }}>
                        <TableSortLabel
                          active={sortBy === 'request_time'}
                          direction={sortBy === 'request_time' ? sortDir : 'desc'}
                          onClick={() => handleSortClick('request_time')}
                        >
                          REQUEST TIME
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4 }}>
                        <TableSortLabel
                          active={sortBy === 'expires_at'}
                          direction={sortBy === 'expires_at' ? sortDir : 'asc'}
                          onClick={() => handleSortClick('expires_at')}
                        >
                          EXPIRATION DATE (+30 DAYS)
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4, minWidth: 150 }}>
                        <TableSortLabel
                          active={sortBy === 'days_remaining'}
                          direction={sortBy === 'days_remaining' ? sortDir : 'asc'}
                          onClick={() => handleSortClick('days_remaining')}
                        >
                          DAYS REMAINING
                        </TableSortLabel>
                      </TableCell>
                      <TableCell align="center" sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4 }}>
                        <TableSortLabel
                          active={sortBy === 'watchlist'}
                          direction={sortBy === 'watchlist' ? sortDir : 'desc'}
                          onClick={() => handleSortClick('watchlist')}
                        >
                          WATCHLIST STATUS
                        </TableSortLabel>
                      </TableCell>
                      <TableCell align="center" sx={{ fontWeight: 700, fontSize: '0.76rem', py: 1.4 }}>
                        CHART
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {filteredCounters.map((row, idx) => {
                      const expired = isCounterExpired(row);
                      const days = toFiniteNumber(row.days_remaining);
                      const isInWatchlist = Boolean(row.in_watchlist);
                      const sym = row.symbol || row.code || '-';
                      const dayColors = getDaysChipColors(expired, days);
                      const barPct = days === null || expired ? 0 : Math.min(100, Math.max(0, (days / 30) * 100));

                      return (
                        <TableRow
                          key={`${sym}-${row.request_time || ''}-${idx}`}
                          hover
                          sx={{
                            '&:last-child td, &:last-child th': { border: 0 },
                            transition: 'background-color 0.15s ease',
                          }}
                        >
                          <TableCell component="th" scope="row" sx={{ py: 1.35 }}>
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                              <Chip
                                label={sym}
                                size="small"
                                sx={{
                                  fontWeight: 700,
                                  fontSize: '0.78rem',
                                  borderRadius: 1.5,
                                  backgroundColor: expired ? tokens.secondary.soft : tokens.primary.soft,
                                  color: expired ? 'text.secondary' : tokens.primary.main,
                                }}
                              />
                              {row.name && row.name !== 'N/A' && (
                                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                                  {row.name}
                                </Typography>
                              )}
                            </Box>
                          </TableCell>
                          <TableCell sx={{ fontSize: '0.78rem', color: 'text.secondary', py: 1.35, whiteSpace: 'nowrap' }}>
                            {row.request_time ? (
                              <Tooltip title={`Raw: ${row.request_time}`} arrow>
                                <span>{formatQuotaDate(row.request_time)}</span>
                              </Tooltip>
                            ) : (
                              '-'
                            )}
                          </TableCell>
                          <TableCell sx={{ fontSize: '0.78rem', color: 'text.secondary', py: 1.35, whiteSpace: 'nowrap' }}>
                            {row.expires_at ? (
                              <Tooltip title={`Raw: ${row.expires_at}`} arrow>
                                <span>{formatQuotaDate(row.expires_at)}</span>
                              </Tooltip>
                            ) : (
                              '-'
                            )}
                          </TableCell>
                          <TableCell sx={{ py: 1.35 }}>
                            {days !== null ? (
                              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, maxWidth: 140 }}>
                                <Chip
                                  icon={<ScheduleIcon sx={{ fontSize: '13px !important' }} />}
                                  label={expired ? 'Expired' : `${days} Days Left`}
                                  size="small"
                                  sx={{
                                    fontWeight: 600,
                                    fontSize: '0.7rem',
                                    borderRadius: 1.5,
                                    backgroundColor: dayColors.bg,
                                    color: dayColors.text,
                                    width: 'fit-content',
                                  }}
                                />
                                <LinearProgress
                                  variant="determinate"
                                  value={barPct}
                                  sx={{
                                    height: 4,
                                    borderRadius: 2,
                                    backgroundColor: (t) => t.palette.divider,
                                    '& .MuiLinearProgress-bar': {
                                      backgroundColor: dayColors.bar,
                                      borderRadius: 2,
                                    },
                                  }}
                                />
                              </Box>
                            ) : (
                              '-'
                            )}
                          </TableCell>
                          <TableCell align="center" sx={{ py: 1.35 }}>
                            <Chip
                              label={isInWatchlist ? 'IN WATCHLIST' : 'REMOVED'}
                              size="small"
                              sx={{
                                fontWeight: 700,
                                fontSize: '0.68rem',
                                borderRadius: 1.5,
                                backgroundColor: isInWatchlist ? tokens.success.soft : tokens.secondary.soft,
                                color: isInWatchlist ? tokens.success.main : 'text.secondary',
                              }}
                            />
                          </TableCell>
                          <TableCell align="center" sx={{ py: 1.35 }}>
                            <Tooltip title={`Open K-Line chart for ${sym}`} arrow>
                              <IconButton
                                size="small"
                                aria-label={`Open chart for ${sym}`}
                                onClick={() =>
                                  setChartStock({
                                    symbol: sym,
                                    name: row.name && row.name !== 'N/A' ? row.name : sym,
                                  })
                                }
                                sx={{ color: tokens.primary.main }}
                              >
                                <CandlestickChartIcon sx={{ fontSize: 19 }} />
                              </IconButton>
                            </Tooltip>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            </>
          )}
        </CardContent>
      </Card>

      {chartStock && (
        <KlineDrawer
          open={Boolean(chartStock)}
          onClose={() => setChartStock(null)}
          stock={chartStock}
          tradingMode={tradingMode}
        />
      )}
    </Box>
  );
}
