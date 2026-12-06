import React, { useState, useEffect } from 'react';
import {
  Box,
  Typography,
  Card,
  CardContent,
  Grid,
  Paper,
  Chip,
  LinearProgress,
  Alert,
} from '@mui/material';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import PauseCircleOutlineIcon from '@mui/icons-material/PauseCircleOutline';
import FilterAltIcon from '@mui/icons-material/FilterAlt';
import ViewListIcon from '@mui/icons-material/ViewList';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TuneIcon from '@mui/icons-material/Tune';
import TimerOutlinedIcon from '@mui/icons-material/TimerOutlined';
import RefreshIcon from '@mui/icons-material/Refresh';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import { FunnelStepper } from '../components/FunnelStepper';
import { WatchlistTable } from '../components/WatchlistTable';

export function L0Page({ dataPayload, screenerConfig, configLoading, configError, onRefresh }) {
  const [localConfig, setLocalConfig] = useState(
    screenerConfig || dataPayload?.screenerConfig || null
  );
  const [loading, setLoading] = useState(
    screenerConfig !== undefined
      ? Boolean(configLoading)
      : (dataPayload?.screenerConfig ? false : true)
  );
  const [error, setError] = useState(Boolean(configError));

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

  const marketStatus = watchlist.market_status || 'CLOSED';
  const isMarketOpen = String(marketStatus).toUpperCase() === 'OPEN';
  const isLive = watchlist.is_live || false;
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

  // Countdown timer calculation (L0 Screener runs every 300 seconds / 5 minutes)
  const scanIntervalSeconds = 300;
  const [secondsLeft, setSecondsLeft] = useState(() => {
    const rawTime = watchlist.generated_at || watchlist.data_as_of || dataPayload?.timestamp;
    if (!rawTime) return 300;
    const genMs = new Date(rawTime).getTime();
    if (isNaN(genMs)) return 300;
    const elapsed = Math.floor((Date.now() - genMs) / 1000);
    if (elapsed < 0) return 300;
    const rem = scanIntervalSeconds - (elapsed % scanIntervalSeconds);
    return rem > 0 ? rem : scanIntervalSeconds;
  });

  useEffect(() => {
    if (isL0Disabled) {
      return undefined;
    }

    const rawTime = watchlist.generated_at || watchlist.data_as_of || dataPayload?.timestamp;
    const calculateSecondsLeft = () => {
      if (!rawTime) return 300;
      const genMs = new Date(rawTime).getTime();
      if (isNaN(genMs)) return 300;
      const elapsed = Math.floor((Date.now() - genMs) / 1000);
      if (elapsed < 0) return 300;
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
  }, [isL0Disabled, watchlist.generated_at, watchlist.data_as_of, dataPayload?.timestamp, onRefresh]);

  const countdownMinutes = Math.floor(secondsLeft / 60);
  const countdownSeconds = secondsLeft % 60;
  const countdownFormatted = `${String(countdownMinutes).padStart(2, '0')}:${String(countdownSeconds).padStart(2, '0')}`;
  const countdownProgressPct = Math.min(100, Math.max(0, Math.round(((scanIntervalSeconds - secondsLeft) / scanIntervalSeconds) * 100)));

  const tradingMode = String(dataPayload?.watchlist?.trading_mode || localConfig?.trading_mode || dataPayload?.trading_mode || 'DAY').toUpperCase();
  const isSwingMode = tradingMode === 'SWING';

  return (
    <Box id="page-l0" sx={{ display: 'flex', flexDirection: 'column', gap: { xs: 2.5, sm: 3 } }}>
      {/* Page Header */}
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          alignItems: { xs: 'flex-start', md: 'center' },
          justifyContent: 'space-between',
          gap: 2,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.75 }}>
          <Box
            sx={{
              width: 44,
              height: 44,
              borderRadius: '10px',
              backgroundColor: sneatTokens.primary.soft,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: sneatTokens.primary.main,
              boxShadow: '0 4px 12px 0 rgba(105, 108, 255, 0.35)',
              flexShrink: 0,
            }}
          >
            <FilterAltIcon sx={{ fontSize: 26 }} />
          </Box>
          <Box>
            <Typography
              variant="h5"
              sx={{
                fontWeight: 700,
                fontSize: { xs: '1.25rem', sm: '1.45rem' },
                lineHeight: 1.25,
                letterSpacing: -0.4,
              }}
            >
              L0: Stock Screening &amp; Dual-Lane Watchlist
            </Typography>
            <Typography
              variant="body2"
              sx={{
                color: 'text.secondary',
                mt: 0.35,
                fontSize: { xs: '0.8rem', sm: '0.875rem' },
                lineHeight: 1.4,
              }}
            >
              Hybrid screening architecture (L0 Screener): progressive 5-stage funnel filtering and active MOMENTUM &amp; SETUP stock monitoring.
            </Typography>
          </Box>
        </Box>
      </Box>

      {/* 5-Stage Stock Screening Funnel (Funnel Stepper) */}
      <FunnelStepper
        dataPayload={dataPayload}
        screenerConfig={activeConfig}
        configLoading={loading}
        configError={error}
      />

      {/* Trading Disabled Banner */}
      {!tradingEnabled && (
        <Alert
          id="alert-l0-trading-disabled"
          severity="warning"
          icon={<PowerSettingsNewIcon />}
          sx={{
            borderRadius: '10px',
            border: '1px solid #8592a3',
            backgroundColor: 'rgba(133, 146, 163, 0.12)',
            color: 'text.primary',
            '& .MuiAlert-icon': { color: '#8592a3' },
          }}
        >
          <strong>TRADING: OFF (DISABLED)</strong> — Master Trading Switch is OFF. L0 market screening, countdown refresh, and watchlist generation are halted.
        </Alert>
      )}

      {/* Pause Buying (Monitor-Only) Banner */}
      {tradingEnabled && pauseBuying && (
        <Alert
          id="alert-l0-pause-buying"
          severity="warning"
          icon={<PauseCircleOutlineIcon />}
          sx={{
            borderRadius: '10px',
            border: '1px solid #8592a3',
            backgroundColor: 'rgba(133, 146, 163, 0.12)',
            color: 'text.primary',
            '& .MuiAlert-icon': { color: '#8592a3' },
          }}
        >
          <strong>PAUSE BUYING ACTIVE (L0 SCREENER DISABLED)</strong> — Monitor-Only mode is active. L0 market screening, K-line enrichment, and watchlist generation are halted. Bridge L4 portfolio monitoring and selling remain active.
        </Alert>
      )}

      {/* Countdown Card / Bar until Next Watchlist */}
      <Paper
        id="card-watchlist-countdown"
        elevation={0}
        sx={{
          p: { xs: 2, sm: 2.5 },
          borderRadius: '10px',
          border: (t) => `1px solid ${isL0Disabled ? '#8592a3' : t.palette.divider}`,
          backgroundColor: (t) => isL0Disabled
            ? 'rgba(133, 146, 163, 0.08)'
            : (t.palette.mode === 'dark' ? 'rgba(255, 171, 0, 0.06)' : 'rgba(255, 171, 0, 0.04)'),
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          alignItems: { xs: 'flex-start', md: 'center' },
          justifyContent: 'space-between',
          gap: 2,
          opacity: isL0Disabled ? 0.85 : 1,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
          <Box
            sx={{
              width: 48,
              height: 48,
              borderRadius: '10px',
              backgroundColor: isL0Disabled
                ? 'rgba(133, 146, 163, 0.18)'
                : (isSwingMode ? 'rgba(105, 108, 255, 0.16)' : sneatTokens.warning.soft),
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isL0Disabled ? '#8592a3' : (isSwingMode ? '#696cff' : sneatTokens.warning.main),
              boxShadow: isL0Disabled
                ? 'none'
                : (isSwingMode ? '0 4px 12px 0 rgba(105, 108, 255, 0.25)' : '0 4px 12px 0 rgba(255, 171, 0, 0.25)'),
              flexShrink: 0,
            }}
          >
            {!tradingEnabled
              ? <PowerSettingsNewIcon sx={{ fontSize: 26 }} />
              : (pauseBuying
                ? <PauseCircleOutlineIcon sx={{ fontSize: 26 }} />
                : (isSwingMode ? <ShowChartIcon sx={{ fontSize: 26 }} /> : <TimerOutlinedIcon sx={{ fontSize: 26 }} />))}
          </Box>
          <Box>
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: '0.04em', textTransform: 'uppercase' }}>
              {!tradingEnabled
                ? 'L0 Screener Halted (Master Trading Switch OFF)'
                : (pauseBuying
                  ? 'L0 Screener Disabled (Pause Buying Active)'
                  : (isSwingMode
                    ? 'Scheduled & Adaptive Top-Down L0 Radar (Swing Trading)'
                    : 'L0 Screener Scan Countdown (5-Minute / 300s Cycle)'))}
            </Typography>
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1.5, mt: 0.2 }}>
              <Typography
                id="text-watchlist-countdown"
                variant="h4"
                sx={{
                  fontWeight: 800,
                  color: isL0Disabled ? '#8592a3' : (isSwingMode ? '#696cff' : sneatTokens.warning.main),
                  fontFamily: 'monospace',
                  letterSpacing: 1,
                  lineHeight: 1,
                  fontSize: { xs: '1.45rem', sm: '1.85rem' },
                }}
              >
                {isL0Disabled ? 'DISABLED' : (isSwingMode ? '09:00, 13:00, 16:30 NY' : countdownFormatted)}
              </Typography>
              <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                {!tradingEnabled
                  ? 'L0 screening & countdown paused until Trading is switched ON'
                  : (pauseBuying
                    ? 'L0 screening & watchlist generation halted while Pause Buying is ON (L4 monitoring active)'
                    : (isSwingMode ? '4H/Daily structure schedule + 1H zone trigger' : 'until next watchlist refresh'))}
              </Typography>
            </Box>
            <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.4, display: 'block' }}>
              Current timestamp: <strong>{dataAsOf}</strong> • Market status: <strong>{marketStatus}</strong> ({isMarketOpen ? 'Open' : 'Closed'}) • Mode: <strong>{tradingMode}</strong>
            </Typography>
          </Box>
        </Box>

        <Box sx={{ width: { xs: '100%', md: 260 }, display: 'flex', flexDirection: 'column', gap: 0.8 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
              {isL0Disabled ? 'L0 Screener Status' : (isSwingMode ? 'Top-Down Radar Status' : 'Scan cycle progress')}
            </Typography>
            <Typography variant="caption" sx={{ color: isL0Disabled ? '#8592a3' : (isSwingMode ? '#696cff' : sneatTokens.warning.main), fontWeight: 700 }}>
              {isL0Disabled ? 'DISABLED' : (isSwingMode ? 'ACTIVE (4H / 1H)' : `${countdownProgressPct}%`)}
            </Typography>
          </Box>
          <LinearProgress
            variant="determinate"
            value={isL0Disabled ? 0 : (isSwingMode ? 100 : countdownProgressPct)}
            sx={{
              height: 8,
              borderRadius: 4,
              backgroundColor: (t) => isL0Disabled
                ? 'rgba(133, 146, 163, 0.2)'
                : (t.palette.mode === 'dark'
                  ? (isSwingMode ? 'rgba(105, 108, 255, 0.15)' : 'rgba(255, 171, 0, 0.15)')
                  : (isSwingMode ? 'rgba(105, 108, 255, 0.12)' : 'rgba(255, 171, 0, 0.12)')),
              '& .MuiLinearProgress-bar': {
                backgroundColor: isL0Disabled ? '#8592a3' : (isSwingMode ? '#696cff' : sneatTokens.warning.main),
                borderRadius: 4,
              },
            }}
          />
        </Box>
      </Paper>

      {/* Watchlist KPI Metric Cards */}
      <Grid container spacing={2}>
        {/* Card 1: Total Watchlist */}
        <Grid item xs={12} sm={4}>
          <Paper
            elevation={0}
            sx={{
              p: 2.5,
              borderRadius: '10px',
              border: (t) => `1px solid ${t.palette.divider}`,
              backgroundColor: 'background.paper',
              boxShadow: (t) => t.palette.mode === 'dark'
                ? '0 2px 14px 0 rgba(0, 0, 0, 0.28)'
                : '0 2px 10px 0 rgba(67, 89, 113, 0.08)',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'space-between',
              height: '100%',
              transition: 'transform 0.2s ease, box-shadow 0.2s ease',
              '&:hover': {
                transform: 'translateY(-2px)',
                boxShadow: (t) => t.palette.mode === 'dark' ? '0 6px 18px rgba(0,0,0,0.4)' : '0 6px 18px rgba(67,89,113,0.14)',
              },
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', mb: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <Box
                  sx={{
                    width: 42,
                    height: 42,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.info.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.info.main,
                  }}
                >
                  <ShowChartIcon sx={{ fontSize: 22 }} />
                </Box>
                <Box>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: '0.04em' }}>
                    TOTAL STOCKS
                  </Typography>
                  <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.75rem', mt: 0.2 }}>
                    Passed 5-stage funnel
                  </Typography>
                </Box>
              </Box>
              <Chip
                label="L0 Watchlist"
                size="small"
                sx={{
                  backgroundColor: sneatTokens.info.soft,
                  color: sneatTokens.info.main,
                  fontWeight: 700,
                  fontSize: '0.72rem',
                  borderRadius: 1.5,
                  height: 24,
                }}
              />
            </Box>

            <Box>
              <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', mb: 1 }}>
                <Typography variant="h3" sx={{ fontWeight: 800, lineHeight: 1, letterSpacing: -1, color: sneatTokens.info.main }}>
                  {totalCount}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  From thousands of US stocks
                </Typography>
              </Box>
              <LinearProgress
                variant="determinate"
                value={100}
                sx={{
                  height: 6,
                  borderRadius: 3,
                  backgroundColor: (t) => t.palette.mode === 'dark' ? 'rgba(3, 195, 236, 0.15)' : 'rgba(3, 195, 236, 0.1)',
                  '& .MuiLinearProgress-bar': {
                    backgroundColor: sneatTokens.info.main,
                    borderRadius: 3,
                  },
                }}
              />
            </Box>
          </Paper>
        </Grid>

        {/* Card 2: Momentum Lane */}
        <Grid item xs={12} sm={4}>
          <Paper
            elevation={0}
            sx={{
              p: 2.5,
              borderRadius: '10px',
              border: (t) => `1px solid ${t.palette.divider}`,
              backgroundColor: 'background.paper',
              boxShadow: (t) => t.palette.mode === 'dark'
                ? '0 2px 14px 0 rgba(0, 0, 0, 0.28)'
                : '0 2px 10px 0 rgba(67, 89, 113, 0.08)',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'space-between',
              height: '100%',
              transition: 'transform 0.2s ease, box-shadow 0.2s ease',
              '&:hover': {
                transform: 'translateY(-2px)',
                boxShadow: '0 6px 18px rgba(105, 108, 255, 0.2)',
              },
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', mb: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <Box
                  sx={{
                    width: 42,
                    height: 42,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.primary.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.primary.main,
                  }}
                >
                  <TrendingUpIcon sx={{ fontSize: 22 }} />
                </Box>
                <Box>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: '0.04em' }}>
                    MOMENTUM LANE
                  </Typography>
                  <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.75rem', mt: 0.2 }}>
                    Relative strength &amp; high volume
                  </Typography>
                </Box>
              </Box>
              <Chip
                label="Momentum"
                size="small"
                sx={{
                  backgroundColor: sneatTokens.primary.soft,
                  color: sneatTokens.primary.main,
                  fontWeight: 700,
                  fontSize: '0.72rem',
                  borderRadius: 1.5,
                  height: 24,
                }}
              />
            </Box>

            <Box>
              <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', mb: 1 }}>
                <Typography variant="h3" sx={{ fontWeight: 800, lineHeight: 1, letterSpacing: -1, color: sneatTokens.primary.main }}>
                  {momentumCount}
                </Typography>
                <Typography variant="caption" sx={{ color: sneatTokens.primary.main, fontWeight: 700 }}>
                  {momentumPercent}% of watchlist
                </Typography>
              </Box>
              <LinearProgress
                variant="determinate"
                value={momentumPercent}
                sx={{
                  height: 6,
                  borderRadius: 3,
                  backgroundColor: (t) => t.palette.mode === 'dark' ? 'rgba(105, 108, 255, 0.15)' : 'rgba(105, 108, 255, 0.1)',
                  '& .MuiLinearProgress-bar': {
                    backgroundColor: sneatTokens.primary.main,
                    borderRadius: 3,
                  },
                }}
              />
            </Box>
          </Paper>
        </Grid>

        {/* Card 3: Setup Lane */}
        <Grid item xs={12} sm={4}>
          <Paper
            elevation={0}
            sx={{
              p: 2.5,
              borderRadius: '10px',
              border: (t) => `1px solid ${t.palette.divider}`,
              backgroundColor: 'background.paper',
              boxShadow: (t) => t.palette.mode === 'dark'
                ? '0 2px 14px 0 rgba(0, 0, 0, 0.28)'
                : '0 2px 10px 0 rgba(67, 89, 113, 0.08)',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'space-between',
              height: '100%',
              transition: 'transform 0.2s ease, box-shadow 0.2s ease',
              '&:hover': {
                transform: 'translateY(-2px)',
                boxShadow: '0 6px 18px rgba(255, 171, 0, 0.2)',
              },
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', mb: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <Box
                  sx={{
                    width: 42,
                    height: 42,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.warning.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.warning.main,
                  }}
                >
                  <TuneIcon sx={{ fontSize: 22 }} />
                </Box>
                <Box>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: '0.04em' }}>
                    SETUP LANE
                  </Typography>
                  <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.75rem', mt: 0.2 }}>
                    Technical pullback &amp; base support
                  </Typography>
                </Box>
              </Box>
              <Chip
                label="Setup"
                size="small"
                sx={{
                  backgroundColor: sneatTokens.warning.soft,
                  color: sneatTokens.warning.main,
                  fontWeight: 700,
                  fontSize: '0.72rem',
                  borderRadius: 1.5,
                  height: 24,
                }}
              />
            </Box>

            <Box>
              <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', mb: 1 }}>
                <Typography variant="h3" sx={{ fontWeight: 800, lineHeight: 1, letterSpacing: -1, color: sneatTokens.warning.main }}>
                  {setupCount}
                </Typography>
                <Typography variant="caption" sx={{ color: sneatTokens.warning.main, fontWeight: 700 }}>
                  {setupPercent}% of watchlist
                </Typography>
              </Box>
              <LinearProgress
                variant="determinate"
                value={setupPercent}
                sx={{
                  height: 6,
                  borderRadius: 3,
                  backgroundColor: (t) => t.palette.mode === 'dark' ? 'rgba(255, 171, 0, 0.15)' : 'rgba(255, 171, 0, 0.1)',
                  '& .MuiLinearProgress-bar': {
                    backgroundColor: sneatTokens.warning.main,
                    borderRadius: 3,
                  },
                }}
              />
            </Box>
          </Paper>
        </Grid>
      </Grid>

      {/* Main Watchlist Table Component */}
      <WatchlistTable dataPayload={dataPayload} />
    </Box>
  );
}
