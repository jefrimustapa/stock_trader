import React from 'react';
import {
  Grid,
  Card,
  CardContent,
  Typography,
  Box,
  LinearProgress,
  Chip,
} from '@mui/material';
import HubIcon from '@mui/icons-material/Hub';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import ShieldIcon from '@mui/icons-material/Shield';
import QueryStatsIcon from '@mui/icons-material/QueryStats';
import ArrowForwardIosIcon from '@mui/icons-material/ArrowForwardIos';
import { sneatTokens } from '../theme';

export function KpiCards({ statusData, dataPayload, portfolioData }) {
  const bridge = statusData?.bridge || {};
  const watchlistData = dataPayload?.watchlist || {};
  const sentinelData = dataPayload?.sentinel || {};

  // OpenD Gateway KPI
  const opendStatus = bridge.opend_status || bridge.status || 'UNKNOWN';
  const trdEnv = bridge.trd_env || bridge.environment || bridge.account_info?.env || 'SIMULATE';
  const isOpendConnected = String(opendStatus).toUpperCase().includes('CONNECT') && !String(opendStatus).toUpperCase().includes('ERROR');

  const formatCurrency = (val) => {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    return `$${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  };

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
    { label: 'Total Portfolio', value: totalPortfolio },
    { label: 'Cash Balance', value: cashBalance },
    { label: 'Buying Power', value: buyingPower },
  ];
  const availableAccs = bridge.account_info?.available_accounts || bridge.available_accounts || bridge.accounts || [];
  const activeAccId = String(bridge.account_id || bridge.active_acc_id || availableAccs[0]?.account_id || availableAccs[0]?.acc_id || 'SIMULATED-ACC');

  // Sentinel L4 Engine KPI
  const sentinelStatus = sentinelData.status || 'OFFLINE';
  const managedPositions = sentinelData.managed_positions || 0;
  const isSentinelActive = sentinelStatus === 'ACTIVE';

  // Real Moomoo OpenAPI K-Line Quota (HOM-217)
  const moomooQuota = dataPayload?.moomoo_quota || watchlistData?.moomoo_quota;
  const isMoomooConnected = Boolean(
    moomooQuota &&
    moomooQuota.status === 'HEALTHY' &&
    moomooQuota.connected &&
    typeof moomooQuota.remain_quota === 'number'
  );
  const klineRemaining = isMoomooConnected ? moomooQuota.remain_quota : '-';
  const klineUsed = isMoomooConnected ? moomooQuota.used_quota : null;
  const computedTotal = isMoomooConnected
    ? (moomooQuota.total_quota ?? ((typeof moomooQuota.used_quota === 'number' && typeof moomooQuota.remain_quota === 'number') ? (moomooQuota.used_quota + moomooQuota.remain_quota) : null))
    : (dataPayload?.total_quota ?? watchlistData?.total_quota ?? null);
  const klineTotal = (typeof computedTotal === 'number' && computedTotal > 0) ? computedTotal : null;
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
      transform: 'translateY(-3px)',
      boxShadow: '0 8px 24px rgba(105, 108, 255, 0.12)',
      borderColor: 'primary.main',
    },
  };

  return (
    <Box id="overview">
      <Grid container spacing={2.5}>
        {/* Card 1: OpenD Gateway -> navigates to #/settings?tab=opend */}
        <Grid item xs={12} sm={6} md={4}>
          <Card
            sx={cardActionSx}
            onClick={() => { window.location.hash = '#/settings?tab=opend'; }}
            title="Click to view OpenD Gateway Settings & Management"
          >
            <CardContent sx={{ p: 2.5, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.5 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2 }}>
                  <Box
                    sx={{
                      width: 42,
                      height: 42,
                      borderRadius: '8px',
                      backgroundColor: isOpendConnected ? sneatTokens.success.soft : sneatTokens.warning.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: isOpendConnected ? sneatTokens.success.main : sneatTokens.warning.main,
                    }}
                  >
                    <HubIcon sx={{ fontSize: 22 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={trdEnv}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: trdEnv === 'REAL' ? sneatTokens.error.soft : sneatTokens.info.soft,
                      color: trdEnv === 'REAL' ? sneatTokens.error.main : sneatTokens.info.main,
                    }}
                  />
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.85rem' }}>
                  Moomoo OpenD Gateway
                </Typography>
                <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5, color: isOpendConnected ? sneatTokens.success.main : sneatTokens.warning.main }}>
                  {opendStatus}
                </Typography>
              </Box>

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mt: 2, pt: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.75rem' }}>
                  Port 11111 (API) &bull; 22222 (Telnet)
                </Typography>
                <ArrowForwardIosIcon sx={{ fontSize: 11, color: 'text.secondary' }} />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 2: Baki Akaun & Ekuiti -> navigates to #/portfolio */}
        <Grid item xs={12} sm={6} md={4}>
          <Card
            sx={cardActionSx}
            onClick={() => { window.location.hash = '#/portfolio'; }}
            title="Click to view Portfolio Holdings & Current Prices"
          >
            <CardContent sx={{ p: 2.5, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.5 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2 }}>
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
                    <AccountBalanceWalletIcon sx={{ fontSize: 22 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={`Acc: ${activeAccId}`}
                    sx={{
                      fontWeight: 600,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: sneatTokens.secondary.soft,
                      color: 'text.primary',
                    }}
                  />
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.85rem' }}>
                  Total Equity
                </Typography>
                <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                  {totalEquity}
                </Typography>
              </Box>

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, mt: 2, pt: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: { xs: 1.5, sm: 2 }, flex: 1, minWidth: 0 }}>
                  {accountFooterMetrics.map((item) => (
                    <Box key={item.label} sx={{ minWidth: 0 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.68rem', display: 'block', lineHeight: 1.2 }}>
                        {item.label}
                      </Typography>
                      <Typography variant="caption" sx={{ fontWeight: 700, fontSize: '0.75rem', color: 'text.primary' }}>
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

        {/* Card 3: Penjejak Kuota K-Line -> navigates to #/quota */}
        <Grid item xs={12} sm={12} md={4}>
          <Card
            id="kpi-card-kline-quota"
            sx={cardActionSx}
            onClick={() => { window.location.hash = '#/quota'; }}
            title="Click to view real Moomoo OpenAPI K-Line quota details"
          >
            <CardContent sx={{ p: 2.5, height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', '&:last-child': { pb: 2.5 } }}>
              <Box>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2 }}>
                  <Box
                    sx={{
                      width: 42,
                      height: 42,
                      borderRadius: '8px',
                      backgroundColor: (isMoomooConnected && klinePercent > 80) ? sneatTokens.error.soft : sneatTokens.info.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: (isMoomooConnected && klinePercent > 80) ? sneatTokens.error.main : sneatTokens.info.main,
                    }}
                  >
                    <QueryStatsIcon sx={{ fontSize: 22 }} />
                  </Box>
                  <Chip
                    size="small"
                    label={isMoomooConnected ? `${klineUsed} / ${klineTotal} Used` : 'Unavailable'}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      borderRadius: 1.5,
                      backgroundColor: isMoomooConnected ? (klinePercent > 80 ? sneatTokens.error.soft : sneatTokens.secondary.soft) : sneatTokens.error.soft,
                      color: isMoomooConnected ? (klinePercent > 80 ? sneatTokens.error.main : 'text.secondary') : sneatTokens.error.main,
                    }}
                  />
                </Box>

                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500, fontSize: '0.85rem' }}>
                  K-Line API Quota (Real Moomoo)
                </Typography>
                <Typography variant="h6" sx={{ fontWeight: 700, mt: 0.5 }}>
                  {isMoomooConnected ? `${klineRemaining} Remaining` : '-'}
                </Typography>
              </Box>

              <Box sx={{ mt: 2, pt: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.75 }}>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
                    Usage Rate
                  </Typography>
                  <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: '0.72rem' }}>
                    {isMoomooConnected ? `${Math.round(klinePercent)}%` : 'Unavailable'}
                  </Typography>
                </Box>
                <LinearProgress
                  variant="determinate"
                  value={isMoomooConnected ? klinePercent : 0}
                  sx={{
                    height: 5,
                    borderRadius: 3,
                    backgroundColor: theme => theme.palette.divider,
                    '& .MuiLinearProgress-bar': {
                      backgroundColor: (isMoomooConnected && klinePercent > 80) ? sneatTokens.error.main : sneatTokens.info.main,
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
