import React from 'react';
import {
  Grid,
  Card,
  CardContent,
  Typography,
  Box,
  LinearProgress,
  Chip,
  Tooltip,
  useTheme,
} from '@mui/material';
import HubIcon from '@mui/icons-material/Hub';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import QueryStatsIcon from '@mui/icons-material/QueryStats';
import ArrowForwardIosIcon from '@mui/icons-material/ArrowForwardIos';
import { getMoomooTokens } from '../theme';

export function parseFinite(val) {
  if (val === null || val === undefined || typeof val === 'boolean') return null;
  if (typeof val === 'string' && val.trim() === '') return null;
  const num = Number(val);
  return Number.isFinite(num) ? num : null;
}

export function isOpendConnectedStatus(status) {
  const s = String(status || '').trim().toUpperCase();
  return /\bCONNECTED\b/.test(s) && !/\bNOT\s+CONNECTED\b/.test(s) && !s.includes('DISCONNECT') && !s.includes('ERROR') && !s.includes('UNCONNECT');
}

export function formatCurrency(val) {
  const num = parseFinite(val);
  if (num === null) return 'N/A';
  const sign = num < 0 ? '-' : '';
  return `${sign}$${Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatSignedCurrency(val) {
  const num = parseFinite(val);
  if (num === null) return 'N/A';
  const sign = num > 0 ? '+' : (num < 0 ? '-' : '');
  return `${sign}$${Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function maskAccountId(rawId) {
  const id = String(rawId || '').trim();
  if (!id) return 'N/A';
  if (id.toUpperCase() === 'SIMULATED-ACC' || id.toUpperCase() === 'N/A') return id;
  if (id.length <= 6) return id;
  return `••${id.slice(-5)}`;
}

export function KpiCards({ statusData, dataPayload, portfolioData, onNavigate }) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);
  const bridge = statusData?.bridge || {};
  const watchlistData = dataPayload?.watchlist || {};

  const navigate = (target) => {
    if (onNavigate) {
      onNavigate(target);
    } else if (typeof window !== 'undefined') {
      window.location.hash = `#/${target}`;
    }
  };

  const makeCardKeyHandler = (target) => (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      navigate(target);
    }
  };

  // OpenD Gateway KPI
  const opendStatus = bridge.opend_status || bridge.status || 'UNKNOWN';
  const trdEnv = bridge.trd_env || bridge.environment || bridge.account_info?.env || 'SIMULATE';
  const isOpendConnected = isOpendConnectedStatus(opendStatus);

  // Moomoo Account Balance KPI
  const rawTotalPortfolio =
    bridge.total_portfolio ??
    bridge.account_info?.total_portfolio ??
    bridge.market_value ??
    bridge.account_info?.market_value ??
    bridge.portfolio_value ??
    bridge.account_info?.portfolio_value ??
    portfolioData?.summary?.total_market_value;
  const totalPortfolio = formatCurrency(rawTotalPortfolio);
  const cashBalance = formatCurrency(bridge.cash_balance ?? bridge.account_info?.cash_balance);
  const totalEquity = formatCurrency(bridge.total_equity ?? bridge.account_info?.total_equity);
  const buyingPower = formatCurrency(bridge.buying_power ?? bridge.account_info?.buying_power);
  const accountFooterMetrics = [
    { label: 'Portfolio', value: totalPortfolio },
    { label: 'Cash', value: cashBalance },
    { label: 'Buying Power', value: buyingPower },
  ];
  const availableAccs = bridge.account_info?.available_accounts || bridge.available_accounts || bridge.accounts || [];
  const activeAccId = String(
    bridge.account_id ||
    bridge.active_acc_id ||
    availableAccs[0]?.account_id ||
    availableAccs[0]?.acc_id ||
    'SIMULATED-ACC'
  );
  const maskedAccId = maskAccountId(activeAccId);

  // Active Positions & Unrealized P/L KPI (from portfolioData)
  const summary = portfolioData?.summary || {};
  const positionsList = Array.isArray(portfolioData?.positions) ? portfolioData.positions : [];
  const rawPosCount = summary.position_count ?? positionsList.length;
  const parsedPosCount = parseFinite(rawPosCount);
  const positionCount = parsedPosCount !== null ? parsedPosCount : 0;
  const rawNetPl = summary.total_net_pl ?? summary.total_unrealized_pl ?? null;
  const netPlNum = parseFinite(rawNetPl);
  const hasPortfolioData = Boolean(portfolioData && (portfolioData.summary || Array.isArray(portfolioData.positions)));
  const isPlPositive = netPlNum !== null && netPlNum >= 0;
  const isPortfolioStale = Boolean(portfolioData?.is_stale || portfolioData?.stale);
  const grossPlDisplay = hasPortfolioData ? formatSignedCurrency(summary.total_gross_pl ?? summary.total_unrealized_pl ?? 0) : 'N/A';
  const estFeesDisplay = hasPortfolioData ? formatCurrency(summary.total_estimated_fees ?? 0) : 'N/A';
  const netPlPctNum = parseFinite(summary.total_net_pl_pct ?? summary.total_pl_pct);
  const netPlPct = netPlPctNum !== null
    ? `${netPlPctNum >= 0 ? '+' : ''}${netPlPctNum.toFixed(2)}%`
    : null;

  // Real Moomoo OpenAPI K-Line Quota (HOM-217)
  const moomooQuota = dataPayload?.moomoo_quota || watchlistData?.moomoo_quota;
  const remainQuotaNum = parseFinite(moomooQuota?.remain_quota);
  const usedQuotaNum = parseFinite(moomooQuota?.used_quota);
  const isMoomooConnected = Boolean(
    moomooQuota &&
    moomooQuota.status === 'HEALTHY' &&
    moomooQuota.connected &&
    remainQuotaNum !== null
  );
  const klineRemaining = isMoomooConnected ? remainQuotaNum : '-';
  const klineUsed = isMoomooConnected ? usedQuotaNum : null;
  const computedTotal = isMoomooConnected
    ? (parseFinite(moomooQuota.total_quota) ?? ((usedQuotaNum !== null && remainQuotaNum !== null) ? (usedQuotaNum + remainQuotaNum) : null))
    : parseFinite(dataPayload?.total_quota ?? watchlistData?.total_quota);
  const klineTotal = (computedTotal !== null && computedTotal > 0) ? computedTotal : null;
  const klinePercent = isMoomooConnected && klineTotal > 0 ? Math.min(100, Math.max(0, ((klineUsed || 0) / klineTotal) * 100)) : 0;

  const cardActionSx = {
    height: '100%',
    cursor: 'pointer',
    transition: 'all 0.2s ease-in-out',
    border: '1px solid',
    borderColor: 'divider',
    borderRadius: 2.5,
    backgroundColor: 'background.paper',
    '&:hover': {
      transform: 'translateY(-2px)',
      boxShadow: theme.palette.mode === 'dark'
        ? '0 8px 24px rgba(0, 0, 0, 0.35)'
        : '0 8px 20px rgba(17, 24, 39, 0.08)',
      borderColor: 'primary.main',
    },
    '&:focus-visible': {
      transform: 'translateY(-2px)',
      boxShadow: theme.palette.mode === 'dark'
        ? '0 8px 24px rgba(0, 0, 0, 0.35)'
        : '0 8px 20px rgba(17, 24, 39, 0.08)',
      borderColor: 'primary.main',
      outline: `2px solid ${tokens.primary.main}`,
      outlineOffset: 2,
    },
  };

  return (
    <Box id="overview">
      <Grid container spacing={2}>
        {/* Card 1: OpenD Gateway -> #/settings?tab=opend */}
        <Grid item xs={12} sm={6} lg={3}>
          <Card
            role="button"
            tabIndex={0}
            aria-label="OpenD Gateway settings"
            sx={cardActionSx}
            onClick={() => navigate('settings?tab=opend')}
            onKeyDown={makeCardKeyHandler('settings?tab=opend')}
            title="Click to view OpenD Gateway Settings & Management"
          >
            <CardContent sx={{ p: 2.25, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.25 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.75 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: isOpendConnected ? tokens.success.soft : tokens.warning.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: isOpendConnected ? tokens.success.main : tokens.warning.main,
                    }}
                  >
                    <HubIcon sx={{ fontSize: 21 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={trdEnv}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.68rem',
                      borderRadius: 1.5,
                      backgroundColor: trdEnv === 'REAL' ? tokens.error.soft : tokens.info.soft,
                      color: trdEnv === 'REAL' ? tokens.error.main : tokens.info.main,
                    }}
                  />
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Moomoo OpenD Gateway
                </Typography>
                <Typography
                  variant="h6"
                  sx={{
                    fontWeight: 700,
                    mt: 0.4,
                    fontSize: '1.15rem',
                    color: isOpendConnected ? tokens.success.main : tokens.warning.main,
                  }}
                >
                  {opendStatus}
                </Typography>
              </Box>

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                  Port 11111 (API) &bull; 22222 (Telnet)
                </Typography>
                <ArrowForwardIosIcon sx={{ fontSize: 11, color: 'text.secondary' }} />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 2: Total Equity -> #/portfolio */}
        <Grid item xs={12} sm={6} lg={3}>
          <Card
            role="button"
            tabIndex={0}
            aria-label="Portfolio total equity details"
            sx={cardActionSx}
            onClick={() => navigate('portfolio')}
            onKeyDown={makeCardKeyHandler('portfolio')}
            title="Click to view Portfolio Holdings & Current Prices"
          >
            <CardContent sx={{ p: 2.25, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.25 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.75, gap: 1 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: tokens.primary.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: tokens.primary.main,
                      flexShrink: 0,
                    }}
                  >
                    <AccountBalanceWalletIcon sx={{ fontSize: 21 }} />
                  </Box>
                  <Tooltip title={`Account ID: ${activeAccId}`} arrow>
                    <Chip
                      size="small"
                      label={`Acc: ${maskedAccId}`}
                      sx={{
                        fontWeight: 600,
                        fontSize: '0.68rem',
                        borderRadius: 1.5,
                        backgroundColor: tokens.secondary.soft,
                        color: 'text.primary',
                      }}
                    />
                  </Tooltip>
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Total Equity
                </Typography>
                <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.4, fontSize: '1.15rem' }}>
                  {totalEquity}
                </Typography>
              </Box>

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.25, flex: 1, minWidth: 0 }}>
                  {accountFooterMetrics.map((item) => (
                    <Box key={item.label} sx={{ minWidth: 0 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.66rem', display: 'block', lineHeight: 1.2 }}>
                        {item.label}
                      </Typography>
                      <Typography variant="caption" sx={{ fontWeight: 700, fontSize: '0.73rem', color: 'text.primary' }}>
                        {item.value}
                      </Typography>
                    </Box>
                  ))}
                </Box>
                <ArrowForwardIosIcon sx={{ fontSize: 11, color: 'text.secondary', flexShrink: 0 }} />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 3: Active Positions & Net Unrealized P/L -> #/portfolio */}
        <Grid item xs={12} sm={6} lg={3}>
          <Card
            id="kpi-card-positions"
            role="button"
            tabIndex={0}
            aria-label="Active positions and unrealized P/L"
            sx={cardActionSx}
            onClick={() => navigate('portfolio')}
            onKeyDown={makeCardKeyHandler('portfolio')}
            title="Click to view open positions and P/L breakdown"
          >
            <CardContent sx={{ p: 2.25, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.25 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.75, gap: 1 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: !hasPortfolioData
                        ? tokens.secondary.soft
                        : (isPlPositive ? tokens.success.soft : tokens.error.soft),
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: !hasPortfolioData
                        ? tokens.secondary.main
                        : (isPlPositive ? tokens.success.main : tokens.error.main),
                      flexShrink: 0,
                    }}
                  >
                    {(!hasPortfolioData || isPlPositive) ? (
                      <TrendingUpIcon sx={{ fontSize: 21 }} />
                    ) : (
                      <TrendingDownIcon sx={{ fontSize: 21 }} />
                    )}
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                    {isPortfolioStale && (
                      <Chip
                        size="small"
                        label="Stale"
                        sx={{
                          fontWeight: 700,
                          fontSize: '0.64rem',
                          borderRadius: 1.5,
                          backgroundColor: tokens.warning.soft,
                          color: tokens.warning.main,
                        }}
                      />
                    )}
                    <Chip
                      size="small"
                      label={`${positionCount} Open`}
                      sx={{
                        fontWeight: 700,
                        fontSize: '0.68rem',
                        borderRadius: 1.5,
                        backgroundColor: positionCount > 0 ? tokens.primary.soft : tokens.secondary.soft,
                        color: positionCount > 0 ? tokens.primary.main : tokens.secondary.main,
                      }}
                    />
                  </Box>
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  Active Positions P/L (Net)
                </Typography>
                <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, mt: 0.4, flexWrap: 'wrap' }}>
                  <Typography
                    variant="h6"
                    sx={{
                      fontWeight: 700,
                      fontSize: '1.15rem',
                      color: netPlNum === null
                        ? 'text.primary'
                        : (isPlPositive ? tokens.success.main : tokens.error.main),
                    }}
                  >
                    {hasPortfolioData ? formatSignedCurrency(netPlNum ?? 0) : 'N/A'}
                  </Typography>
                  {hasPortfolioData && netPlPct && (
                    <Typography
                      variant="caption"
                      sx={{
                        fontWeight: 700,
                        color: netPlPctNum === null ? 'text.secondary' : (netPlPctNum >= 0 ? tokens.success.main : tokens.error.main),
                      }}
                    >
                      ({netPlPct})
                    </Typography>
                  )}
                </Box>
              </Box>

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', gap: 1.5, flex: 1, minWidth: 0 }}>
                  <Box>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.66rem', display: 'block', lineHeight: 1.2 }}>
                      Gross P/L
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 700, fontSize: '0.73rem', color: 'text.primary' }}>
                      {grossPlDisplay}
                    </Typography>
                  </Box>
                  <Box>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.66rem', display: 'block', lineHeight: 1.2 }}>
                      Est. Fees
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 700, fontSize: '0.73rem', color: 'text.primary' }}>
                      {estFeesDisplay}
                    </Typography>
                  </Box>
                </Box>
                <ArrowForwardIosIcon sx={{ fontSize: 11, color: 'text.secondary', flexShrink: 0 }} />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 4: K-Line Quota -> #/quota */}
        <Grid item xs={12} sm={6} lg={3}>
          <Card
            id="kpi-card-kline-quota"
            role="button"
            tabIndex={0}
            aria-label="K-line API quota details"
            sx={cardActionSx}
            onClick={() => navigate('quota')}
            onKeyDown={makeCardKeyHandler('quota')}
            title="Click to view real Moomoo OpenAPI K-Line quota details"
          >
            <CardContent sx={{ p: 2.25, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.25 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.75 }}>
                  <Box
                    sx={{
                      width: 40,
                      height: 40,
                      borderRadius: '8px',
                      backgroundColor: (isMoomooConnected && klinePercent > 80) ? tokens.error.soft : tokens.info.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: (isMoomooConnected && klinePercent > 80) ? tokens.error.main : tokens.info.main,
                    }}
                  >
                    <QueryStatsIcon sx={{ fontSize: 21 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={
                      !isMoomooConnected
                        ? 'Unavailable'
                        : (klineUsed !== null && klineTotal !== null
                          ? `${klineUsed} / ${klineTotal} Used`
                          : `${klineRemaining} Left`)
                    }
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.68rem',
                      borderRadius: 1.5,
                      backgroundColor: isMoomooConnected ? (klinePercent > 80 ? tokens.error.soft : tokens.secondary.soft) : tokens.error.soft,
                      color: isMoomooConnected ? (klinePercent > 80 ? tokens.error.main : 'text.secondary') : tokens.error.main,
                    }}
                  />
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.82rem' }}>
                  K-Line API Quota (Real Moomoo)
                </Typography>
                <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.4, fontSize: '1.15rem' }}>
                  {isMoomooConnected ? `${klineRemaining} Remaining` : '-'}
                </Typography>
              </Box>

              <Box sx={{ mt: 1.75, pt: 1.25, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.75 }}>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                    Usage Rate
                  </Typography>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: '0.7rem' }}>
                    {isMoomooConnected ? `${Math.round(klinePercent)}%` : 'Unavailable'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  value={isMoomooConnected ? klinePercent : 0}
                  sx={{
                    height: 5,
                    borderRadius: 3,
                    backgroundColor: (t) => t.palette.divider,
                    '& .MuiLinearProgress-bar': {
                      backgroundColor: (isMoomooConnected && klinePercent > 80) ? tokens.error.main : tokens.info.main,
                      borderRadius: 3,
                    },
                  }}
                />
              </Box>
            </CardContent>
          </Card>
        </Grid>
      </Grid>
    </Box>
  );
}
