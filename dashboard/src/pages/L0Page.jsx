import React, { useState, useEffect, useMemo } from 'react';
import {
  Box,
  Typography,
  Grid,
  Paper,
  Chip,
  LinearProgress,
  Alert,
  AlertTitle,
  Button,
  TextField,
  InputAdornment,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  useTheme,
} from '@mui/material';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import PauseCircleOutlineIcon from '@mui/icons-material/PauseCircleOutline';
import FilterAltIcon from '@mui/icons-material/FilterAlt';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TuneIcon from '@mui/icons-material/Tune';
import TimerOutlinedIcon from '@mui/icons-material/TimerOutlined';
import SearchIcon from '@mui/icons-material/Search';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import SmartToyOutlinedIcon from '@mui/icons-material/SmartToyOutlined';
import DataUsageIcon from '@mui/icons-material/DataUsage';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import ReceiptLongOutlinedIcon from '@mui/icons-material/ReceiptLongOutlined';
import FiberManualRecordIcon from '@mui/icons-material/FiberManualRecord';
import { getMoomooTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import { formatDurationMmSs, formatIntervalLabel } from '../utils/timeFormat';
import {
  formatMarketStatusLabel,
  normalizeDroppedReasons,
  toFiniteNumber,
} from '../utils/l0Helpers';
import { FunnelStepper } from '../components/FunnelStepper';
import { WatchlistTable } from '../components/WatchlistTable';
import SegmentedTabs from '../components/SegmentedTabs';

export function L0Page({ dataPayload, screenerConfig, configLoading, configError, onRefresh }) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);

  const [localConfig, setLocalConfig] = useState(
    screenerConfig || dataPayload?.screenerConfig || null
  );
  const [loading, setLoading] = useState(
    screenerConfig !== undefined
      ? Boolean(configLoading)
      : (dataPayload?.screenerConfig ? false : true)
  );
  const [error, setError] = useState(Boolean(configError));

  const [activeTab, setActiveTab] = useState('watchlist');
  const [laneFilter, setLaneFilter] = useState('ALL');
  const [auditSearch, setAuditSearch] = useState('');
  const [auditStageFilter, setAuditStageFilter] = useState('ALL');

  useEffect(() => {
    if (screenerConfig !== undefined) {
      setLocalConfig(screenerConfig);
      setLoading(Boolean(configLoading));
      setError(Boolean(configError));
      return;
    }
    if (dataPayload?.screenerConfig) {
      setLocalConfig(dataPayload.screenerConfig);
      setLoading(false);
      setError(false);
      return;
    }
    let isMounted = true;
    async function fetchConfig() {
      try {
        setLoading(true);
        const res = await apiFetch('/api/screener/config');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (isMounted) {
          setLocalConfig(data?.config || null);
          setError(false);
        }
      } catch (err) {
        if (isMounted) {
          setError(true);
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }
    fetchConfig();
    return () => {
      isMounted = false;
    };
  }, [screenerConfig, configLoading, configError, dataPayload?.screenerConfig]);

  const activeConfig = screenerConfig !== undefined ? screenerConfig : (localConfig || dataPayload?.screenerConfig);
  const tradingEnabled = activeConfig?.trading_enabled !== undefined
    ? Boolean(activeConfig.trading_enabled)
    : (dataPayload?.trading_enabled !== undefined ? Boolean(dataPayload.trading_enabled) : true);
  const pauseBuying = activeConfig?.pause_buying !== undefined
    ? Boolean(activeConfig.pause_buying)
    : (dataPayload?.pause_buying !== undefined ? Boolean(dataPayload.pause_buying) : false);
  const isL0Disabled = !tradingEnabled || pauseBuying;

  const watchlist = dataPayload?.watchlist || {};
  const funnel = watchlist.funnel || {};
  const items = Array.isArray(watchlist)
    ? watchlist
    : (Array.isArray(watchlist.watchlist) ? watchlist.watchlist : (watchlist.items || []));

  const marketInfo = formatMarketStatusLabel(watchlist.market_status);
  const isLive = Boolean(watchlist.is_live);
  const dataSource = String(watchlist.source || '').trim().toUpperCase();
  const warningText = String(watchlist.warning || '').trim();
  const showWarningBanner = dataSource === 'OPEND_UNAVAILABLE' || Boolean(warningText);

  const rawDataAsOf = watchlist.data_as_of || dataPayload?.timestamp || 'Latest';
  const dataAsOf = typeof rawDataAsOf === 'string' && rawDataAsOf.includes('T')
    ? rawDataAsOf.split('.')[0].replace('T', ' ')
    : rawDataAsOf;

  const finalCount = funnel.final_watchlist_count ?? items.length;
  const universeCount = funnel.cloud_raw_returned ?? funnel.stage1_universe ?? (watchlist.total_screened_cloud || 0);
  const conversionPct = universeCount > 0 ? ((finalCount / universeCount) * 100).toFixed(2) : '0.00';

  const momentumCount = items.filter(
    (i) => String(i.lane || '').toUpperCase() === 'MOMENTUM'
  ).length;
  const setupCount = items.filter(
    (i) => String(i.lane || '').toUpperCase() === 'SETUP'
  ).length;

  const totalCount = items.length;
  const momentumPercent = totalCount > 0 ? Math.round((momentumCount / totalCount) * 100) : 0;
  const setupPercent = totalCount > 0 ? Math.round((setupCount / totalCount) * 100) : 0;

  const quotaStatus = watchlist.quota_status || {};
  const klineUsedNum = toFiniteNumber(quotaStatus.kline_30d_used);
  const klineRemainingNum = toFiniteNumber(quotaStatus.kline_30d_remaining);
  const hasKlineQuota = klineUsedNum !== null && klineRemainingNum !== null && klineUsedNum >= 0 && klineRemainingNum >= 0;
  const klineUsed = hasKlineQuota ? klineUsedNum : 0;
  const klineRemaining = hasKlineQuota ? klineRemainingNum : 0;
  const klineTotal = klineUsed + klineRemaining;

  const realtimeUsedNum = toFiniteNumber(quotaStatus.realtime_subscribed);
  const realtimeRemainingNum = toFiniteNumber(quotaStatus.realtime_remaining);
  const hasRealtimeQuota = realtimeUsedNum !== null && realtimeRemainingNum !== null && realtimeUsedNum >= 0 && realtimeRemainingNum >= 0;
  const realtimeUsed = hasRealtimeQuota ? realtimeUsedNum : 0;
  const realtimeRemaining = hasRealtimeQuota ? realtimeRemainingNum : 0;
  const realtimeTotal = realtimeUsed + realtimeRemaining;

  const otcFilteredCount = Number(funnel.otc_filtered_count || 0);
  const cloudSkippedIncomplete = Number(funnel.cloud_skipped_incomplete || 0);

  const droppedReasons = useMemo(
    () => normalizeDroppedReasons(funnel.dropped_reasons),
    [funnel.dropped_reasons]
  );

  const availableAuditStages = useMemo(() => {
    const stages = new Set(droppedReasons.map((r) => r.stage));
    return ['ALL', ...Array.from(stages)];
  }, [droppedReasons]);

  const effectiveAuditStageFilter = availableAuditStages.includes(auditStageFilter)
    ? auditStageFilter
    : 'ALL';

  useEffect(() => {
    if (!availableAuditStages.includes(auditStageFilter)) {
      setAuditStageFilter('ALL');
    }
  }, [availableAuditStages, auditStageFilter]);

  const filteredDroppedReasons = useMemo(() => {
    const q = auditSearch.trim().toUpperCase();
    return droppedReasons.filter((entry) => {
      if (effectiveAuditStageFilter !== 'ALL' && entry.stage !== effectiveAuditStageFilter) return false;
      if (!q) return true;
      return (
        entry.symbol.toUpperCase().includes(q) ||
        entry.stage.toUpperCase().includes(q) ||
        entry.reason.toUpperCase().includes(q)
      );
    });
  }, [droppedReasons, effectiveAuditStageFilter, auditSearch]);

  // Countdown timer calculation (synced with activeConfig scan_interval_seconds)
  const rawScanInterval = Number(activeConfig?.scan_interval_seconds);
  const usingDefaultInterval = !(Number.isFinite(rawScanInterval) && rawScanInterval >= 60);
  const scanIntervalSeconds = !usingDefaultInterval ? Math.floor(rawScanInterval) : 300;
  const [secondsLeft, setSecondsLeft] = useState(() => {
    const rawTime = watchlist.generated_at || watchlist.data_as_of || dataPayload?.timestamp;
    if (!rawTime) return scanIntervalSeconds;
    const genMs = new Date(rawTime).getTime();
    if (isNaN(genMs)) return scanIntervalSeconds;
    const elapsed = Math.floor((Date.now() - genMs) / 1000);
    if (elapsed < 0) return scanIntervalSeconds;
    const rem = scanIntervalSeconds - (elapsed % scanIntervalSeconds);
    return rem > 0 ? rem : scanIntervalSeconds;
  });

  useEffect(() => {
    if (isL0Disabled) {
      return undefined;
    }

    const rawTime = watchlist.generated_at || watchlist.data_as_of || dataPayload?.timestamp;
    const calculateSecondsLeft = () => {
      if (!rawTime) return scanIntervalSeconds;
      const genMs = new Date(rawTime).getTime();
      if (isNaN(genMs)) return scanIntervalSeconds;
      const elapsed = Math.floor((Date.now() - genMs) / 1000);
      if (elapsed < 0) return scanIntervalSeconds;
      const rem = scanIntervalSeconds - (elapsed % scanIntervalSeconds);
      return rem > 0 ? rem : scanIntervalSeconds;
    };

    setSecondsLeft(calculateSecondsLeft());

    const timer = setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          if (typeof onRefresh === 'function') {
            onRefresh();
          }
          return scanIntervalSeconds;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(timer);
  }, [isL0Disabled, scanIntervalSeconds, watchlist.generated_at, watchlist.data_as_of, dataPayload?.timestamp, onRefresh]);

  const countdownFormatted = `${formatDurationMmSs(secondsLeft)} (${secondsLeft}s)`;
  const countdownProgressPct = Math.min(100, Math.max(0, Math.round(((scanIntervalSeconds - secondsLeft) / scanIntervalSeconds) * 100)));

  const tradingMode = String(dataPayload?.watchlist?.trading_mode || activeConfig?.trading_mode || dataPayload?.trading_mode || 'DAY').toUpperCase();
  const isSwingMode = tradingMode === 'SWING';

  const marketColor = tokens[marketInfo.color] || tokens.secondary;

  const handleKpiClick = (lane) => {
    if (activeTab === 'watchlist') {
      setLaneFilter((prev) => (prev === lane && lane !== 'ALL' ? 'ALL' : lane));
    } else {
      setLaneFilter(lane);
      setActiveTab('watchlist');
    }
  };

  return (
    <Box id="page-l0" sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {/* Compact Page Header Strip (kept as first direct .MuiBox-root child for test_hom305_playwright.js) */}
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', lg: 'row' },
          alignItems: { xs: 'flex-start', lg: 'center' },
          justifyContent: 'space-between',
          gap: 1.5,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <Box
            sx={{
              width: 40,
              height: 40,
              borderRadius: '10px',
              backgroundColor: tokens.primary.soft,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: tokens.primary.main,
              flexShrink: 0,
            }}
          >
            <FilterAltIcon sx={{ fontSize: 23 }} />
          </Box>
          <Box>
            <Typography
              variant="h5"
              sx={{
                fontWeight: 700,
                fontSize: { xs: '1.15rem', sm: '1.35rem' },
                lineHeight: 1.2,
                letterSpacing: -0.3,
              }}
            >
              L0: Stock Screening &amp; Dual-Lane Watchlist
            </Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.75, mt: 0.5 }}>
              <Chip
                data-testid="l0-market-status-badge"
                size="small"
                icon={<FiberManualRecordIcon sx={{ fontSize: '9px !important' }} />}
                label={`${marketInfo.raw} (${marketInfo.label})`}
                sx={{
                  height: 21,
                  fontSize: '0.68rem',
                  fontWeight: 700,
                  backgroundColor: marketColor.soft,
                  color: marketColor.main,
                }}
              />
              {isLive && (
                <Chip
                  size="small"
                  label="LIVE"
                  sx={{
                    height: 21,
                    fontSize: '0.65rem',
                    fontWeight: 800,
                    backgroundColor: tokens.success.soft,
                    color: tokens.success.main,
                  }}
                />
              )}
              <Chip
                size="small"
                label={`Mode: ${tradingMode}`}
                sx={{
                  height: 21,
                  fontSize: '0.68rem',
                  fontWeight: 700,
                  backgroundColor: isSwingMode ? tokens.info.soft : tokens.warning.soft,
                  color: isSwingMode ? tokens.info.main : tokens.warning.main,
                }}
              />
              <Chip
                size="small"
                label={`Selectivity: ${conversionPct}%`}
                sx={{
                  height: 21,
                  fontSize: '0.68rem',
                  fontWeight: 700,
                  backgroundColor: tokens.primary.soft,
                  color: tokens.primary.main,
                }}
              />
            </Box>
          </Box>
        </Box>

        {/* Quick Nav Links */}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
          <Button
            component="a"
            href="#/agents"
            size="small"
            variant="outlined"
            startIcon={<SmartToyOutlinedIcon sx={{ fontSize: 15 }} />}
            sx={{ fontSize: '0.74rem', py: 0.4, px: 1.1, borderColor: 'divider', color: 'text.primary' }}
          >
            Agents
          </Button>
          <Button
            component="a"
            href="#/quota"
            size="small"
            variant="outlined"
            startIcon={<DataUsageIcon sx={{ fontSize: 15 }} />}
            sx={{ fontSize: '0.74rem', py: 0.4, px: 1.1, borderColor: 'divider', color: 'text.primary' }}
          >
            Quota
          </Button>
          <Button
            component="a"
            href="#/settings"
            size="small"
            variant="outlined"
            startIcon={<SettingsOutlinedIcon sx={{ fontSize: 15 }} />}
            sx={{ fontSize: '0.74rem', py: 0.4, px: 1.1, borderColor: 'divider', color: 'text.primary' }}
          >
            Settings
          </Button>
          <Button
            component="a"
            href="#/logs"
            size="small"
            variant="outlined"
            startIcon={<ReceiptLongOutlinedIcon sx={{ fontSize: 15 }} />}
            sx={{ fontSize: '0.74rem', py: 0.4, px: 1.1, borderColor: 'divider', color: 'text.primary' }}
          >
            Logs
          </Button>
        </Box>
      </Box>

      {/* OpenD / Screener Warning Banner */}
      {showWarningBanner && (
        <Alert
          id="alert-l0-warning"
          severity="warning"
          variant="outlined"
          sx={{
            borderRadius: '10px',
            backgroundColor: tokens.warning.soft,
            borderColor: `${tokens.warning.main}60`,
          }}
        >
          <AlertTitle sx={{ fontWeight: 700, mb: 0.25 }}>
            {dataSource === 'OPEND_UNAVAILABLE' ? 'OpenD Unavailable' : 'Screener Warning'}
          </AlertTitle>
          {warningText || 'Moomoo OpenD feed is currently unavailable or unauthenticated. Watchlist data may be stale.'}
        </Alert>
      )}

      {/* Compact Countdown & Quota Bar */}
      <Paper
        id="card-watchlist-countdown"
        elevation={0}
        sx={{
          px: { xs: 1.75, sm: 2.25 },
          py: { xs: 1.25, sm: 1.5 },
          borderRadius: '10px',
          border: (t) => `1px solid ${isL0Disabled ? tokens.secondary.main : t.palette.divider}`,
          backgroundColor: isL0Disabled
            ? tokens.secondary.soft
            : (isSwingMode ? tokens.info.soft : tokens.warning.soft),
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          alignItems: { xs: 'flex-start', md: 'center' },
          justifyContent: 'space-between',
          gap: 1.5,
          opacity: isL0Disabled ? 0.88 : 1,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
          <Box
            sx={{
              width: 38,
              height: 38,
              borderRadius: '8px',
              backgroundColor: 'background.paper',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isL0Disabled ? tokens.secondary.main : (isSwingMode ? tokens.info.main : tokens.warning.main),
              flexShrink: 0,
            }}
          >
            {!tradingEnabled
              ? <PowerSettingsNewIcon sx={{ fontSize: 22 }} />
              : (pauseBuying
                ? <PauseCircleOutlineIcon sx={{ fontSize: 22 }} />
                : (isSwingMode ? <ShowChartIcon sx={{ fontSize: 22 }} /> : <TimerOutlinedIcon sx={{ fontSize: 22 }} />))}
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', flexWrap: 'wrap', gap: 1 }}>
              <Typography
                id="text-watchlist-countdown"
                variant="h6"
                sx={{
                  fontWeight: 800,
                  color: isL0Disabled ? tokens.secondary.main : (isSwingMode ? tokens.info.main : tokens.warning.main),
                  fontFamily: 'monospace',
                  letterSpacing: 0.5,
                  lineHeight: 1.1,
                }}
              >
                {isL0Disabled ? 'DISABLED' : (isSwingMode ? '09:00, 13:00, 16:30 NY' : countdownFormatted)}
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                {!tradingEnabled
                  ? 'Master Trading Switch OFF'
                  : (pauseBuying
                    ? 'Pause Buying Active (L4 monitoring continues)'
                    : (isSwingMode
                      ? 'Top-down 4H/Daily radar + 1H trigger'
                      : `${formatIntervalLabel(scanIntervalSeconds)} cycle until next refresh${error && usingDefaultInterval ? ' (default fallback)' : ''}`))}
              </Typography>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, mt: 0.4 }}>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                Data as of: <strong>{dataAsOf}</strong>
              </Typography>
              {hasKlineQuota && (
                <Chip
                  data-testid="l0-kline-quota-chip"
                  size="small"
                  label={`K-Line 30D: ${klineUsed}/${klineTotal} (${klineRemaining} left)`}
                  sx={{
                    height: 20,
                    fontSize: '0.67rem',
                    fontWeight: 700,
                    backgroundColor: 'background.paper',
                    color: klineRemaining <= 10 ? tokens.error.main : 'text.primary',
                  }}
                />
              )}
              {hasRealtimeQuota && (
                <Chip
                  data-testid="l0-realtime-quota-chip"
                  size="small"
                  label={`Realtime: ${realtimeUsed}/${realtimeTotal} (${realtimeRemaining} left)`}
                  sx={{
                    height: 20,
                    fontSize: '0.67rem',
                    fontWeight: 700,
                    backgroundColor: 'background.paper',
                    color: realtimeRemaining <= 10 ? tokens.error.main : 'text.primary',
                  }}
                />
              )}
            </Box>
          </Box>
        </Box>

        <Box sx={{ width: { xs: '100%', md: 210 }, display: 'flex', flexDirection: 'column', gap: 0.5, flexShrink: 0 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, fontSize: '0.68rem' }}>
              {isL0Disabled ? 'L0 Status' : (isSwingMode ? 'Radar Status' : 'Cycle progress')}
            </Typography>
            <Typography
              variant="caption"
              sx={{
                color: isL0Disabled ? tokens.secondary.main : (isSwingMode ? tokens.info.main : tokens.warning.main),
                fontWeight: 700,
                fontSize: '0.68rem',
              }}
            >
              {isL0Disabled ? 'DISABLED' : (isSwingMode ? 'ACTIVE' : `${countdownProgressPct}%`)}
            </Typography>
          </Box>
          <LinearProgress
            variant="determinate"
            value={isL0Disabled ? 0 : (isSwingMode ? 100 : countdownProgressPct)}
            sx={{
              height: 6,
              borderRadius: 3,
              backgroundColor: theme.palette.mode === 'dark' ? 'rgba(255,255,255,0.08)' : 'rgba(17,24,39,0.08)',
              '& .MuiLinearProgress-bar': {
                backgroundColor: isL0Disabled ? tokens.secondary.main : (isSwingMode ? tokens.info.main : tokens.warning.main),
                borderRadius: 3,
              },
            }}
          />
        </Box>
      </Paper>

      {/* Interactive KPI Filter Cards */}
      <Grid container spacing={1.5}>
        {[
          {
            key: 'ALL',
            testId: 'kpi-card-total',
            title: 'TOTAL WATCHLIST',
            subtitle: 'Passed 5-stage funnel',
            count: totalCount,
            meta: `${universeCount.toLocaleString()} scanned`,
            color: tokens.info.main,
            soft: tokens.info.soft,
            icon: <ShowChartIcon sx={{ fontSize: 20 }} />,
            progress: null,
          },
          {
            key: 'MOMENTUM',
            testId: 'kpi-card-momentum',
            title: 'MOMENTUM LANE',
            subtitle: 'Relative strength & high volume',
            count: momentumCount,
            meta: `${momentumPercent}% of watchlist`,
            color: tokens.primary.main,
            soft: tokens.primary.soft,
            icon: <TrendingUpIcon sx={{ fontSize: 20 }} />,
            progress: momentumPercent,
          },
          {
            key: 'SETUP',
            testId: 'kpi-card-setup',
            title: 'SETUP LANE',
            subtitle: 'Pullback & base support',
            count: setupCount,
            meta: `${setupPercent}% of watchlist`,
            color: tokens.warning.main,
            soft: tokens.warning.soft,
            icon: <TuneIcon sx={{ fontSize: 20 }} />,
            progress: setupPercent,
          },
        ].map((card) => {
          const isSelected = laneFilter === card.key && activeTab === 'watchlist';
          return (
            <Grid item xs={12} sm={4} key={card.key}>
              <Paper
                component="button"
                type="button"
                data-testid={card.testId}
                elevation={0}
                onClick={() => handleKpiClick(card.key)}
                sx={{
                  width: '100%',
                  textAlign: 'left',
                  cursor: 'pointer',
                  px: 2,
                  py: 1.5,
                  borderRadius: '10px',
                  border: `1px solid ${isSelected ? card.color : theme.palette.divider}`,
                  boxShadow: isSelected ? `0 0 0 1px ${card.color}` : 'none',
                  backgroundColor: isSelected ? card.soft : 'background.paper',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 1,
                  transition: 'border-color 0.15s ease, background-color 0.15s ease, transform 0.15s ease',
                  '&:hover': {
                    borderColor: card.color,
                    transform: 'translateY(-1px)',
                  },
                }}
              >
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
                    <Box
                      sx={{
                        width: 34,
                        height: 34,
                        borderRadius: '8px',
                        backgroundColor: isSelected ? 'background.paper' : card.soft,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: card.color,
                      }}
                    >
                      {card.icon}
                    </Box>
                    <Box>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: '0.04em', display: 'block', lineHeight: 1.1 }}>
                        {card.title}
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                        {card.subtitle}
                      </Typography>
                    </Box>
                  </Box>
                  <Typography variant="h4" sx={{ fontWeight: 800, color: card.color, lineHeight: 1, fontVariantNumeric: 'tabular-nums' }}>
                    {card.count}
                  </Typography>
                </Box>

                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
                  <Typography variant="caption" sx={{ color: isSelected ? card.color : 'text.secondary', fontWeight: 700, fontSize: '0.7rem' }}>
                    {card.meta}
                  </Typography>
                  {card.progress !== null && (
                    <LinearProgress
                      variant="determinate"
                      value={card.progress}
                      sx={{
                        flex: 1,
                        maxWidth: 120,
                        height: 5,
                        borderRadius: 3,
                        backgroundColor: theme.palette.mode === 'dark' ? 'rgba(255,255,255,0.08)' : 'rgba(17,24,39,0.08)',
                        '& .MuiLinearProgress-bar': {
                          backgroundColor: card.color,
                          borderRadius: 3,
                        },
                      }}
                    />
                  )}
                </Box>
              </Paper>
            </Grid>
          );
        })}
      </Grid>

      {/* Segmented View Switcher */}
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
        <SegmentedTabs
          value={activeTab}
          onChange={setActiveTab}
          ariaLabel="L0 view switcher"
          dataTestId="l0-segmented-tabs"
          options={[
            { value: 'watchlist', label: `Watchlist (${totalCount})`, color: 'primary', testId: 'l0-tab-watchlist' },
            { value: 'funnel', label: 'Funnel', color: 'info', testId: 'l0-tab-funnel' },
            { value: 'audit', label: `Audit (${droppedReasons.length})`, color: 'purple', testId: 'l0-tab-audit' },
          ]}
        />
      </Box>

      {/* Active Tab Content (single mounted #funnel-stage2-desc instance across tabs) */}
      {activeTab === 'watchlist' && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <FunnelStepper
            dataPayload={dataPayload}
            screenerConfig={activeConfig}
            configLoading={loading}
            configError={error}
            compact
          />
          <WatchlistTable
            dataPayload={dataPayload}
            laneFilter={laneFilter}
            onLaneFilterChange={setLaneFilter}
          />
        </Box>
      )}

      {activeTab === 'funnel' && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <FunnelStepper
            dataPayload={dataPayload}
            screenerConfig={activeConfig}
            configLoading={loading}
            configError={error}
            showCriteria
          />
          <Paper
            elevation={0}
            sx={{
              p: 2,
              borderRadius: '10px',
              border: (t) => `1px solid ${t.palette.divider}`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 1.5,
            }}
          >
            <Box>
              <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                Ready to inspect final candidates?
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                {finalCount} symbols passed all 5 funnel stages ({conversionPct}% selectivity from {universeCount.toLocaleString()} scanned).
              </Typography>
            </Box>
            <Button
              variant="contained"
              color="primary"
              size="small"
              endIcon={<ArrowForwardIcon />}
              onClick={() => setActiveTab('watchlist')}
            >
              Open Watchlist Table
            </Button>
          </Paper>
        </Box>
      )}

      {activeTab === 'audit' && (
        <Paper
          id="l0-audit-panel"
          elevation={0}
          sx={{
            borderRadius: '10px',
            border: (t) => `1px solid ${t.palette.divider}`,
            overflow: 'hidden',
          }}
        >
          <Box
            sx={{
              p: { xs: 1.5, sm: 2 },
              borderBottom: 1,
              borderColor: 'divider',
              backgroundColor: theme.palette.background.elevated,
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 1.5,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                Dropped Candidates &amp; Filter Audit
              </Typography>
              <Chip
                size="small"
                label={`OTC filtered: ${otcFilteredCount}`}
                sx={{ height: 22, fontSize: '0.7rem', fontWeight: 700, backgroundColor: tokens.secondary.soft, color: 'text.secondary' }}
              />
              <Chip
                size="small"
                label={`Incomplete skipped: ${cloudSkippedIncomplete}`}
                sx={{ height: 22, fontSize: '0.7rem', fontWeight: 700, backgroundColor: tokens.warning.soft, color: tokens.warning.main }}
              />
            </Box>

            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                {availableAuditStages.map((stage) => (
                  <Chip
                    key={stage}
                    size="small"
                    clickable
                    label={stage}
                    onClick={() => setAuditStageFilter(stage)}
                    sx={{
                      height: 24,
                      fontSize: '0.68rem',
                      fontWeight: 700,
                      backgroundColor: effectiveAuditStageFilter === stage ? tokens.primary.soft : 'transparent',
                      color: effectiveAuditStageFilter === stage ? tokens.primary.main : 'text.secondary',
                      border: `1px solid ${effectiveAuditStageFilter === stage ? tokens.primary.main : theme.palette.divider}`,
                    }}
                  />
                ))}
              </Box>
              <TextField
                size="small"
                placeholder="Filter symbol or reason..."
                value={auditSearch}
                onChange={(e) => setAuditSearch(e.target.value)}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 16, color: 'text.secondary' }} />
                    </InputAdornment>
                  ),
                }}
                sx={{
                  width: { xs: '100%', sm: 210 },
                  '& .MuiOutlinedInput-root': { height: 32, fontSize: '0.8rem', backgroundColor: 'background.paper' },
                }}
              />
            </Box>
          </Box>

          <TableContainer sx={{ maxHeight: 440, overflowX: 'auto' }}>
            <Table size="small" stickyHeader>
              <TableHead>
                <TableRow>
                  <TableCell>Symbol</TableCell>
                  <TableCell>Stage</TableCell>
                  <TableCell>Reason</TableCell>
                  <TableCell align="right">Actual</TableCell>
                  <TableCell align="right">Threshold</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {filteredDroppedReasons.length > 0 ? (
                  filteredDroppedReasons.map((entry, idx) => (
                    <TableRow key={`${entry.symbol}-${entry.stage}-${idx}`} hover>
                      <TableCell sx={{ fontWeight: 700, color: tokens.primary.main }}>{entry.symbol}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          label={entry.stage}
                          sx={{ height: 20, fontSize: '0.66rem', fontWeight: 700, backgroundColor: tokens.secondary.soft }}
                        />
                      </TableCell>
                      <TableCell sx={{ fontSize: '0.8rem' }}>{entry.reason}</TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace, sans-serif' }}>
                        {entry.actual_value !== null ? entry.actual_value.toLocaleString() : '-'}
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace, sans-serif' }}>
                        {entry.threshold !== null ? entry.threshold.toLocaleString() : '-'}
                      </TableCell>
                    </TableRow>
                  ))
                ) : (
                  <TableRow>
                    <TableCell colSpan={5} align="center" sx={{ py: 4, color: 'text.secondary' }}>
                      {droppedReasons.length === 0
                        ? 'No dropped candidate logs recorded for the latest scan.'
                        : 'No dropped candidate entries match the current filter.'}
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </TableContainer>
        </Paper>
      )}
    </Box>
  );
}
