import React from 'react';
import {
  Card,
  CardContent,
  Typography,
  Box,
  Grid,
  Paper,
  Chip,
  Tooltip,
  useTheme,
} from '@mui/material';
import FilterListIcon from '@mui/icons-material/FilterList';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import CloudQueueIcon from '@mui/icons-material/CloudQueue';
import VerifiedUserIcon from '@mui/icons-material/VerifiedUser';
import AltRouteIcon from '@mui/icons-material/AltRoute';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import { getMoomooTokens } from '../theme';
import {
  getStage0Summary,
  getStage3Summary,
  getStage0Detail,
  getStage3Detail,
} from '../utils/formatters';
import { toFiniteNumber } from '../utils/l0Helpers';

export function FunnelStepper({
  dataPayload,
  screenerConfig,
  configLoading = false,
  configError = false,
  compact = false,
  showCriteria = false,
}) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);
  const watchlist = dataPayload?.watchlist || {};
  const funnel = watchlist.funnel || {};

  const rawWatchlist = Array.isArray(watchlist)
    ? watchlist
    : (Array.isArray(watchlist.watchlist) ? watchlist.watchlist : (watchlist.items || []));

  const stage1Count = funnel.cloud_raw_returned ?? funnel.stage1_universe ?? (watchlist.total_screened_cloud || 0);
  const cloudMaxResults = funnel.cloud_max_results;
  const scanTradingMode = String(funnel.trading_mode || watchlist.trading_mode || screenerConfig?.trading_mode || '').toUpperCase();
  const descMode = scanTradingMode;
  const scanConfig = {
    trading_mode: scanTradingMode || undefined,
    max_candidates_per_lane: funnel.max_candidates_per_lane ?? screenerConfig?.max_candidates_per_lane,
    min_price: funnel.min_price ?? screenerConfig?.min_price,
    min_market_cap: funnel.min_market_cap ?? screenerConfig?.min_market_cap,
    min_volume: funnel.min_volume ?? screenerConfig?.min_volume,
    min_rvol: funnel.min_rvol ?? screenerConfig?.min_rvol,
    max_rvol: funnel.max_rvol ?? screenerConfig?.max_rvol,
  };
  const hasFunnelThresholds = (
    funnel.min_price !== undefined ||
    funnel.min_market_cap !== undefined ||
    funnel.min_volume !== undefined
  );
  const status = configLoading && !hasFunnelThresholds
    ? 'loading'
    : (configError && !hasFunnelThresholds && !screenerConfig ? 'error' : 'ready');

  const maxPerLane = scanConfig.max_candidates_per_lane;
  const laneQuotaText = maxPerLane ? `Up to ${maxPerLane}/lane` : 'Configured lane quota';
  const stage2Count = funnel.stage0_quality_passed ?? funnel.stage2_quality ?? (watchlist.stage1_passed || 0);
  const momentumNum = toFiniteNumber(funnel.lane_momentum_candidates);
  const setupNum = toFiniteNumber(funnel.lane_setup_candidates);
  const hasLaneSplit = momentumNum !== null || setupNum !== null;
  const momentumCandidates = momentumNum ?? 0;
  const setupCandidates = setupNum ?? 0;
  const stage3Count = hasLaneSplit
    ? (momentumCandidates + setupCandidates)
    : (funnel.stage3_dual_lane ?? watchlist.stage2_passed ?? 0);
  const stage4Count = funnel.kline_analyzed_count ?? funnel.stage4_kline ?? 0;
  const stage5Count = funnel.final_watchlist_count ?? rawWatchlist.length;

  const otcFilteredCount = Number(funnel.otc_filtered_count || 0);
  const cloudSkippedIncomplete = Number(funnel.cloud_skipped_incomplete || 0);

  const quotaStatus = watchlist.quota_status || {};
  const klineUsedNum = toFiniteNumber(quotaStatus.kline_30d_used);
  const klineRemainingNum = toFiniteNumber(quotaStatus.kline_30d_remaining);
  const hasKlineQuota = klineUsedNum !== null && klineRemainingNum !== null && klineUsedNum >= 0 && klineRemainingNum >= 0;
  const klineUsed = hasKlineQuota ? klineUsedNum : 0;
  const klineRemaining = hasKlineQuota ? klineRemainingNum : 0;
  const klineTotal = klineUsed + klineRemaining;

  const steps = [
    {
      stage: 'Stage 1',
      title: 'Cloud Universe',
      count: stage1Count,
      unit: 'Symbols',
      desc: cloudMaxResults ? 'US stocks sorted by 20D avg vol' : 'Scanned US stocks on Moomoo',
      detail: 'Raw cloud screening fetches active US symbols (NYSE & NASDAQ) for initial filtering.',
      ratio: cloudMaxResults ? `Cap: ${cloudMaxResults.toLocaleString()}` : 'Scanned Universe',
      color: tokens.secondary.main,
      bg: tokens.secondary.soft,
      icon: <CloudQueueIcon sx={{ fontSize: 18 }} />,
    },
    {
      stage: 'Stage 2',
      title: 'Quality Gate',
      count: stage2Count,
      unit: 'Symbols',
      desc: getStage0Summary(scanConfig, status, descMode),
      detail: getStage0Detail(scanConfig, status, descMode),
      ratio: stage1Count > 0 ? `${((stage2Count / stage1Count) * 100).toFixed(1)}% Passed` : '0.0% Passed',
      color: tokens.info.main,
      bg: tokens.info.soft,
      icon: <VerifiedUserIcon sx={{ fontSize: 18 }} />,
    },
    {
      stage: 'Stage 3',
      title: 'Dual-Lane',
      count: stage3Count,
      unit: 'Candidates',
      desc: getStage3Summary(scanConfig, status, descMode),
      detail: getStage3Detail(scanConfig, status, descMode),
      ratio: hasLaneSplit
        ? `Mom: ${momentumCandidates || 0} | Set: ${setupCandidates || 0}`
        : (stage2Count > 0 ? `${((stage3Count / stage2Count) * 100).toFixed(1)}% Dual-Lane` : '0.0% Dual-Lane'),
      color: tokens.warning.main,
      bg: tokens.warning.soft,
      icon: <AltRouteIcon sx={{ fontSize: 18 }} />,
    },
    {
      stage: 'Stage 4',
      title: 'Enriched K-Line',
      count: stage4Count,
      unit: 'Top Candidates',
      desc: descMode === 'DAY'
        ? `${laneQuotaText} (Momentum first)`
        : descMode === 'SWING'
          ? `${laneQuotaText} (RS Setup first)`
          : (maxPerLane ? `Up to ${maxPerLane} symbols per lane` : 'Configured symbols per lane'),
      detail: descMode === 'DAY'
        ? `High-precision K-line retrieval for ${laneQuotaText} (Momentum lane prioritized).`
        : descMode === 'SWING'
          ? `High-precision K-line retrieval for ${laneQuotaText} (RS Setup lane prioritized).`
          : `High-precision K-line retrieval for ${laneQuotaText} to protect API quota.`,
      ratio: 'Quota Optimized',
      color: tokens.primary.main,
      bg: tokens.primary.soft,
      icon: <ShowChartIcon sx={{ fontSize: 18 }} />,
    },
    {
      stage: 'Stage 5',
      title: 'Final Watchlist',
      count: stage5Count,
      unit: 'Selected Stocks',
      desc: 'Ready for Tariq & Nawwar execution',
      detail: hasKlineQuota
        ? `Selected stocks ready for Tariq (technical) and Nawwar (fundamental) analysis. K-Line 30D: ${klineUsed}/${klineTotal} used (${klineRemaining} left).`
        : 'Selected stocks ready for Tariq (technical) and Nawwar (fundamental) analysis.',
      ratio: stage1Count > 0 ? `${((stage5Count / stage1Count) * 100).toFixed(2)}% Total` : 'Execution Ready',
      color: tokens.success.main,
      bg: tokens.success.soft,
      icon: <CheckCircleIcon sx={{ fontSize: 18 }} />,
    },
  ];

  if (compact) {
    return (
      <Box id="funnel" sx={{ width: '100%' }}>
        <Paper
          elevation={0}
          sx={{
            px: { xs: 1.5, sm: 2 },
            py: 1.25,
            borderRadius: '10px',
            border: (t) => `1px solid ${t.palette.divider}`,
            backgroundColor: 'background.paper',
          }}
        >
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 1,
              mb: 1,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <FilterListIcon sx={{ fontSize: 17, color: tokens.primary.main }} />
              <Typography variant="caption" sx={{ fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                5-Stage Funnel
              </Typography>
              {scanTradingMode && (
                <Chip
                  data-testid="funnel-trading-mode-badge"
                  size="small"
                  label={`Last Scan: ${scanTradingMode}`}
                  sx={{
                    height: 20,
                    fontWeight: 700,
                    fontSize: '0.66rem',
                    borderRadius: '5px',
                    backgroundColor: scanTradingMode === 'SWING' ? tokens.info.soft : tokens.warning.soft,
                    color: scanTradingMode === 'SWING' ? tokens.info.main : tokens.warning.main,
                  }}
                />
              )}
            </Box>

            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
              {otcFilteredCount > 0 && (
                <Chip
                  size="small"
                  label={`OTC filtered: ${otcFilteredCount}`}
                  sx={{
                    height: 20,
                    fontSize: '0.65rem',
                    fontWeight: 600,
                    backgroundColor: tokens.secondary.soft,
                    color: 'text.secondary',
                  }}
                />
              )}
              {cloudSkippedIncomplete > 0 && (
                <Chip
                  size="small"
                  label={`Incomplete skipped: ${cloudSkippedIncomplete}`}
                  sx={{
                    height: 20,
                    fontSize: '0.65rem',
                    fontWeight: 600,
                    backgroundColor: tokens.warning.soft,
                    color: tokens.warning.main,
                  }}
                />
              )}
            </Box>
          </Box>

          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(3, minmax(0, 1fr))', md: 'repeat(5, minmax(0, 1fr))' },
              gap: 1,
            }}
          >
            {steps.map((step, idx) => (
              <Tooltip
                key={step.stage}
                title={step.detail}
                arrow
                placement="top"
              >
                <Box
                  id={step.stage === 'Stage 2' ? 'card-funnel-stage2' : undefined}
                  sx={{
                    px: 1.25,
                    py: 1,
                    borderRadius: '8px',
                    border: `1px solid ${step.color}38`,
                    backgroundColor: theme.palette.mode === 'dark' ? 'rgba(255,255,255,0.015)' : theme.palette.background.elevated,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 0.25,
                    minWidth: 0,
                    ...(idx === steps.length - 1 ? { gridColumn: { xs: '1 / -1', sm: 'auto' } } : {}),
                  }}
                >
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ fontSize: '0.66rem', fontWeight: 700, color: step.color, textTransform: 'uppercase' }}>
                      {step.stage}: {step.title}
                    </Typography>
                    {idx < steps.length - 1 && (
                      <ChevronRightIcon sx={{ fontSize: 13, color: 'text.disabled', display: { xs: 'none', md: 'block' } }} />
                    )}
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 0.5 }}>
                    <Typography variant="subtitle1" sx={{ fontWeight: 800, color: step.color, lineHeight: 1.1, fontVariantNumeric: 'tabular-nums' }}>
                      {step.count.toLocaleString()}
                    </Typography>
                    <Typography
                      data-testid={step.stage === 'Stage 1' ? 'funnel-stage1-ratio' : undefined}
                      variant="caption"
                      sx={{ fontSize: '0.65rem', fontWeight: 700, color: 'text.secondary', whiteSpace: 'nowrap' }}
                    >
                      {step.ratio}
                    </Typography>
                  </Box>
                  <Typography
                    id={step.stage === 'Stage 1' ? 'funnel-stage1-desc' : (step.stage === 'Stage 2' ? 'funnel-stage2-desc' : undefined)}
                    data-testid={step.stage === 'Stage 1' ? 'funnel-stage1-desc' : (step.stage === 'Stage 2' ? 'funnel-stage2-desc' : undefined)}
                    variant="caption"
                    sx={{
                      fontSize: '0.64rem',
                      color: 'text.secondary',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {step.desc}
                  </Typography>
                </Box>
              </Tooltip>
            ))}
          </Box>
        </Paper>
      </Box>
    );
  }

  return (
    <Box id="funnel" sx={{ width: '100%' }}>
      <Card
        sx={{
          borderRadius: '10px',
          overflow: 'hidden',
          border: (t) => `1px solid ${t.palette.divider}`,
        }}
      >
        <Box
          sx={{
            p: { xs: 2, sm: 2.5 },
            pb: { xs: 1.5, sm: 2 },
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 1.5,
            borderBottom: 1,
            borderColor: 'divider',
            backgroundColor: theme.palette.background.elevated,
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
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
              }}
            >
              <FilterListIcon sx={{ fontSize: 22 }} />
            </Box>
            <Box>
              <Typography variant="subtitle1" sx={{ fontWeight: 700, lineHeight: 1.25 }}>
                5-Stage Screening Funnel &amp; Criteria
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mt: 0.25 }}>
                Multi-stage quantitative screening from Cloud Universe to execution-ready candidates
              </Typography>
            </Box>
          </Box>

          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            {otcFilteredCount > 0 && (
              <Chip
                size="small"
                label={`OTC filtered: ${otcFilteredCount}`}
                sx={{
                  fontWeight: 600,
                  fontSize: '0.72rem',
                  backgroundColor: tokens.secondary.soft,
                  color: 'text.secondary',
                }}
              />
            )}
            {cloudSkippedIncomplete > 0 && (
              <Chip
                size="small"
                label={`Incomplete skipped: ${cloudSkippedIncomplete}`}
                sx={{
                  fontWeight: 600,
                  fontSize: '0.72rem',
                  backgroundColor: tokens.warning.soft,
                  color: tokens.warning.main,
                }}
              />
            )}
            {scanTradingMode && (
              <Chip
                data-testid="funnel-trading-mode-badge"
                size="small"
                label={`Last Scan: ${scanTradingMode}`}
                sx={{
                  fontWeight: 700,
                  fontSize: '0.72rem',
                  borderRadius: '6px',
                  backgroundColor: scanTradingMode === 'SWING' ? tokens.info.soft : tokens.warning.soft,
                  color: scanTradingMode === 'SWING' ? tokens.info.main : tokens.warning.main,
                  border: `1px solid ${scanTradingMode === 'SWING' ? tokens.info.main : tokens.warning.main}40`,
                }}
              />
            )}
          </Box>
        </Box>

        <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
          <Grid container spacing={2} alignItems="stretch">
            {steps.map((step, idx) => (
              <Grid item xs={12} sm={6} md={2.4} key={step.stage}>
                <Paper
                  id={step.stage === 'Stage 2' ? 'card-funnel-stage2' : undefined}
                  elevation={0}
                  sx={{
                    p: 2,
                    borderRadius: '8px',
                    backgroundColor: 'background.paper',
                    border: `1px solid ${step.color}40`,
                    height: '100%',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'space-between',
                    transition: 'border-color 0.15s ease, transform 0.15s ease',
                    '&:hover': {
                      transform: 'translateY(-2px)',
                      borderColor: step.color,
                    },
                  }}
                >
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                    <Chip
                      size="small"
                      label={step.stage}
                      sx={{
                        fontSize: '0.68rem',
                        fontWeight: 700,
                        backgroundColor: step.bg,
                        color: step.color,
                        borderRadius: 1.5,
                        px: 0.5,
                      }}
                    />
                    <Box
                      sx={{
                        width: 30,
                        height: 30,
                        borderRadius: '6px',
                        backgroundColor: step.bg,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: step.color,
                      }}
                    >
                      {step.icon}
                    </Box>
                  </Box>

                  <Box sx={{ my: 0.75 }}>
                    <Typography
                      variant="h4"
                      sx={{
                        fontWeight: 800,
                        color: step.color,
                        lineHeight: 1.1,
                        fontSize: { xs: '1.65rem', sm: '1.9rem' },
                        fontVariantNumeric: 'tabular-nums',
                      }}
                    >
                      {step.count.toLocaleString()}
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', display: 'block', mt: 0.25 }}>
                      {step.unit}
                    </Typography>
                  </Box>

                  <Box sx={{ mt: 1, pt: 1, borderTop: 1, borderColor: 'divider' }}>
                    <Typography variant="subtitle2" sx={{ fontWeight: 700, fontSize: '0.85rem', color: 'text.primary' }}>
                      {step.title}
                    </Typography>
                    <Typography
                      id={step.stage === 'Stage 1' ? 'funnel-stage1-desc' : (step.stage === 'Stage 2' ? 'funnel-stage2-desc' : undefined)}
                      data-testid={step.stage === 'Stage 1' ? 'funnel-stage1-desc' : (step.stage === 'Stage 2' ? 'funnel-stage2-desc' : undefined)}
                      variant="caption"
                      sx={{
                        color: 'text.secondary',
                        display: 'block',
                        mt: 0.5,
                        lineHeight: 1.4,
                        fontSize: '0.73rem',
                      }}
                    >
                      {showCriteria ? step.detail : step.desc}
                    </Typography>
                  </Box>

                  <Box sx={{ mt: 1.5, pt: 1, borderTop: 1, borderColor: 'divider', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Typography
                      data-testid={step.stage === 'Stage 1' ? 'funnel-stage1-ratio' : undefined}
                      variant="caption"
                      sx={{ fontSize: '0.68rem', fontWeight: 700, color: step.color }}
                    >
                      {step.ratio}
                    </Typography>
                    {idx < steps.length - 1 ? (
                      <ArrowForwardIcon sx={{ fontSize: 14, color: 'text.secondary', opacity: 0.6 }} />
                    ) : (
                      <CheckCircleIcon sx={{ fontSize: 14, color: tokens.success.main }} />
                    )}
                  </Box>
                </Paper>
              </Grid>
            ))}
          </Grid>
        </CardContent>
      </Card>
    </Box>
  );
}
