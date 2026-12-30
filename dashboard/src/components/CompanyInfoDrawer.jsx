import React, { useState, useEffect, useRef } from 'react';
import {
  Drawer,
  Box,
  Typography,
  IconButton,
  Button,
  CircularProgress,
  Chip,
  Card,
  CardContent,
  Divider,
  Grid,
  Tooltip,
  useTheme,
  useMediaQuery,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import RefreshIcon from '@mui/icons-material/Refresh';
import BusinessIcon from '@mui/icons-material/Business';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import LaunchIcon from '@mui/icons-material/Launch';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import { getMoomooTokens, sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';

function toFiniteNumber(val) {
  if (val === null || val === undefined || typeof val === 'boolean') return null;
  if (typeof val === 'string' && val.trim() === '') return null;
  const n = Number(val);
  return Number.isFinite(n) ? n : null;
}

function formatCompactMoney(val) {
  const n = toFiniteNumber(val);
  if (n === null || n <= 0) return '—';
  if (n >= 1e12) return `$${(n / 1e12).toFixed(2)}T`;
  if (n >= 1e9) return `$${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `$${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `$${(n / 1e3).toFixed(1)}K`;
  return `$${n.toFixed(0)}`;
}

function formatCompactNumber(val) {
  const n = toFiniteNumber(val);
  if (n === null || n <= 0) return '—';
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return n.toLocaleString();
}

function formatPrice(val, allowZero = false) {
  const n = toFiniteNumber(val);
  if (n === null || (allowZero ? n < 0 : n <= 0)) return '—';
  return `$${n.toFixed(2)}`;
}

function formatRatio(val, suffix = '') {
  const n = toFiniteNumber(val);
  if (n === null) return '—';
  return `${n.toFixed(2)}${suffix}`;
}

function MetricRow({ label, value, valueColor }) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 1.5,
        py: 0.65,
        borderBottom: (t) => `1px dashed ${t.palette.divider}`,
        '&:last-of-type': { borderBottom: 'none' },
      }}
    >
      <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 500 }}>
        {label}
      </Typography>
      <Typography
        variant="body2"
        sx={{
          fontWeight: 700,
          fontFamily: 'monospace, sans-serif',
          fontSize: '0.8rem',
          color: valueColor || 'text.primary',
          textAlign: 'right',
        }}
      >
        {value ?? '—'}
      </Typography>
    </Box>
  );
}

function getSourceChipProps(status, isDark) {
  const norm = String(status || 'UNKNOWN').toUpperCase();
  if (norm === 'OK' || norm === 'HIT' || norm === 'CACHE_HIT') {
    return {
      label: norm === 'CACHE_HIT' ? 'Cached' : 'Live',
      bg: sneatTokens.success.soft,
      color: sneatTokens.success.main,
    };
  }
  if (norm === 'DISCONNECTED' || norm === 'UNCONFIGURED' || norm === 'EMPTY') {
    return {
      label: norm === 'UNCONFIGURED' ? 'No Key' : norm === 'DISCONNECTED' ? 'Offline' : 'Empty',
      bg: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(67, 89, 113, 0.08)',
      color: 'text.secondary',
    };
  }
  return {
    label: 'Unavailable',
    bg: sneatTokens.warning.soft,
    color: sneatTokens.warning.main,
  };
}

export function CompanyInfoDrawer({ open, onClose, stock, onOpenChart = null }) {
  const theme = useTheme();
  const isSmallHeight = useMediaQuery('(max-height: 560px)');
  const isMobilePortrait = useMediaQuery(theme.breakpoints.down('sm')) && !isSmallHeight;
  const isDark = theme.palette.mode === 'dark';
  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');

  const [loading, setLoading] = useState(false);
  const [infoData, setInfoData] = useState(null);
  const [errorMsg, setErrorMsg] = useState(null);
  const [logoError, setLogoError] = useState(false);
  const reqIdRef = useRef(0);

  const symbol = stock?.symbol || '';
  const cleanTicker = symbol.replace(/^US\./i, '').trim().toUpperCase();

  const fetchCompanyInfo = async (sym, force = false) => {
    const reqId = ++reqIdRef.current;
    if (!sym) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const params = new URLSearchParams({ symbol: sym });
      if (force) params.set('refresh', 'true');
      const res = await apiFetch(`/api/market/company-info?${params.toString()}`);
      const data = await res.json();
      if (reqIdRef.current !== reqId) return;
      if (!res.ok && !data?.profile) {
        throw new Error(data?.error || `HTTP ${res.status}`);
      }
      setInfoData(data);
      if (data?.error) {
        setErrorMsg(data.error);
      }
    } catch (err) {
      if (reqIdRef.current !== reqId) return;
      setErrorMsg(err.message || 'Failed to load company information');
      setInfoData(null);
    } finally {
      if (reqIdRef.current === reqId) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    if (open && symbol) {
      setLogoError(false);
      fetchCompanyInfo(symbol, false);
    } else if (!open) {
      reqIdRef.current += 1;
      setInfoData(null);
      setErrorMsg(null);
      setLogoError(false);
    }
  }, [open, symbol]);

  const profile = infoData?.profile || {};
  const snapshot = infoData?.snapshot || {};
  const sources = infoData?.sources || {};

  const companyName = profile.name || stock?.name || stock?.company_name || stock?.company || 'US Equities';
  const exchange = profile.exchange || stock?.exchange || null;
  const industry = profile.industry || stock?.sector || stock?.industry || null;
  const themes = Array.isArray(profile.themes) ? profile.themes : [];

  const price = toFiniteNumber(snapshot.last_price) ?? toFiniteNumber(stock?.price ?? stock?.last_price);
  const changePct = toFiniteNumber(snapshot.change_pct) ?? toFiniteNumber(stock?.change_pct ?? stock?.change);
  const isPositive = changePct !== null ? changePct >= 0 : true;

  const isOtc = Boolean(cleanTicker && cleanTicker.length === 5 && (cleanTicker.endsWith('Y') || cleanTicker.endsWith('F')));
  const safeLogo =
    !logoError && typeof profile.logo === 'string' && (profile.logo.startsWith('https://') || profile.logo.startsWith('http://'))
      ? profile.logo
      : null;
  const safeWebUrl =
    typeof profile.weburl === 'string' && (profile.weburl.startsWith('https://') || profile.weburl.startsWith('http://'))
      ? profile.weburl
      : null;

  const hasScreenerMetrics = Boolean(
    stock && (
      stock.lane !== undefined ||
      stock.lane_score !== undefined ||
      stock.adv_20 !== undefined ||
      stock.rvol_15m !== undefined ||
      stock.rs_spy !== undefined ||
      stock.setup_metrics
    )
  );

  const sectorChip = getSourceChipProps(sources.sector_cache?.status, isDark);
  const finnhubChip = getSourceChipProps(sources.finnhub?.status, isDark);
  const snapChip = getSourceChipProps(sources.moomoo_snapshot?.status, isDark);

  return (
    <Drawer
      anchor={isMobilePortrait ? 'bottom' : 'right'}
      open={open}
      onClose={onClose}
      data-testid="company-info-drawer"
      slotProps={{
        backdrop: {
          sx: { backgroundColor: 'rgba(0, 0, 0, 0.45)' },
        },
      }}
      PaperProps={{
        sx: {
          width: isMobilePortrait ? '100%' : 480,
          maxWidth: '100vw',
          height: isMobilePortrait ? 'calc(100dvh - 36px)' : '100%',
          maxHeight: isMobilePortrait ? 'calc(100dvh - 24px)' : '100%',
          borderTopLeftRadius: isMobilePortrait ? 16 : 0,
          borderTopRightRadius: isMobilePortrait ? 16 : 0,
          backgroundColor: (t) => t.palette.background.paper,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        },
      }}
    >
      {isMobilePortrait && (
        <Box
          sx={{
            width: 36,
            height: 4,
            borderRadius: 2,
            backgroundColor: isDark ? 'rgba(255,255,255,0.25)' : 'rgba(0,0,0,0.18)',
            mx: 'auto',
            mt: 1,
            mb: 0.25,
            flexShrink: 0,
          }}
        />
      )}

      {/* Header */}
      <Box
        sx={{
          px: 2.25,
          py: 1.75,
          borderBottom: 1,
          borderColor: 'divider',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 1.25,
          flexShrink: 0,
          backgroundColor: isDark ? 'rgba(255,255,255,0.02)' : '#FAFAFC',
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
          <Box
            sx={{
              width: 40,
              height: 40,
              borderRadius: 2,
              backgroundColor: sneatTokens.primary.soft,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: sneatTokens.primary.main,
              overflow: 'hidden',
              flexShrink: 0,
            }}
          >
            {safeLogo ? (
              <Box
                component="img"
                src={safeLogo}
                alt={`${cleanTicker} logo`}
                onError={() => setLogoError(true)}
                sx={{ width: '100%', height: '100%', objectFit: 'contain', p: 0.5, backgroundColor: '#fff' }}
              />
            ) : (
              <BusinessIcon fontSize="small" />
            )}
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
              <Typography data-testid="company-info-symbol" variant="h6" sx={{ fontWeight: 800, lineHeight: 1.2 }}>
                {symbol}
              </Typography>
              {exchange && (
                <Chip
                  size="small"
                  label={exchange}
                  sx={{ height: 20, fontSize: '0.65rem', fontWeight: 700, backgroundColor: tokens.secondary.soft, color: 'text.secondary' }}
                />
              )}
              {isOtc && (
                <Chip
                  size="small"
                  label="OTC"
                  sx={{ height: 20, fontSize: '0.65rem', fontWeight: 700, backgroundColor: sneatTokens.info.soft, color: sneatTokens.info.main }}
                />
              )}
              {stock?.lane && (
                <Chip
                  size="small"
                  label={String(stock.lane).toUpperCase()}
                  sx={{
                    height: 20,
                    fontSize: '0.65rem',
                    fontWeight: 700,
                    backgroundColor: String(stock.lane).toUpperCase() === 'MOMENTUM' ? sneatTokens.primary.soft : sneatTokens.warning.soft,
                    color: String(stock.lane).toUpperCase() === 'MOMENTUM' ? sneatTokens.primary.main : sneatTokens.warning.main,
                  }}
                />
              )}
            </Box>
            <Typography data-testid="company-info-name" variant="caption" noWrap sx={{ color: 'text.secondary', fontWeight: 500, display: 'block', maxWidth: 280 }}>
              {companyName}
            </Typography>
          </Box>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexShrink: 0 }}>
          {typeof onOpenChart === 'function' && (
            <Tooltip title="Open K-Line chart">
              <IconButton
                size="small"
                onClick={() => onOpenChart(stock)}
                aria-label="Open K-Line chart"
                data-testid="company-info-open-chart"
              >
                <ShowChartIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
          <Tooltip title="Refresh company info">
            <IconButton
              size="small"
              onClick={() => fetchCompanyInfo(symbol, true)}
              disabled={loading}
              aria-label="Refresh company info"
            >
              <RefreshIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Close panel">
            <IconButton size="small" onClick={onClose} aria-label="Close company info">
              <CloseIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      </Box>

      {/* Body */}
      <Box sx={{ flex: 1, overflowY: 'auto', p: 2, display: 'flex', flexDirection: 'column', gap: 1.75 }}>
        {loading && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, p: 1.5, borderRadius: 2, border: (t) => `1px solid ${t.palette.divider}` }}>
            <CircularProgress size={18} sx={{ color: sneatTokens.primary.main }} />
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
              Loading live company profile &amp; snapshot...
            </Typography>
          </Box>
        )}

        {errorMsg && (
          <Box
            data-testid="company-info-error"
            sx={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 1,
              p: 1.25,
              borderRadius: 1.5,
              backgroundColor: sneatTokens.warning.soft,
              color: isDark ? '#FFCA55' : '#9C6500',
              border: `1px solid ${sneatTokens.warning.main}44`,
            }}
          >
            <InfoOutlinedIcon fontSize="small" sx={{ mt: 0.1, flexShrink: 0 }} />
            <Typography variant="caption" sx={{ fontWeight: 600, lineHeight: 1.45 }}>
              Some metadata sources could not be loaded: {errorMsg}. Missing fields show &ldquo;—&rdquo;.
            </Typography>
          </Box>
        )}

        {/* Price Summary Card */}
        <Card variant="outlined" sx={{ borderRadius: 2, boxShadow: 'none', flexShrink: 0 }}>
          <CardContent sx={{ p: 1.75, '&:last-child': { pb: 1.75 } }}>
            <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
                <Typography data-testid="company-info-price" variant="h5" sx={{ fontWeight: 800 }}>
                  {formatPrice(price)}
                </Typography>
                {changePct !== null && (
                  <Chip
                    size="small"
                    label={`${isPositive ? '+' : ''}${changePct.toFixed(2)}%`}
                    sx={{
                      height: 22,
                      fontWeight: 700,
                      fontSize: '0.72rem',
                      backgroundColor: isPositive ? sneatTokens.success.soft : sneatTokens.error.soft,
                      color: isPositive ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  />
                )}
              </Box>
              {snapshot.sec_status && (
                <Chip
                  size="small"
                  label={snapshot.sec_status}
                  sx={{ height: 20, fontSize: '0.64rem', fontWeight: 700, backgroundColor: tokens.secondary.soft, color: 'text.secondary' }}
                />
              )}
            </Box>

            <Grid container spacing={1}>
              <Grid item xs={6}>
                <MetricRow label="Open" value={formatPrice(snapshot.open)} />
                <MetricRow label="High" value={formatPrice(snapshot.high)} />
                <MetricRow label="Volume" value={formatCompactNumber(snapshot.volume)} />
              </Grid>
              <Grid item xs={6}>
                <MetricRow label="Prev Close" value={formatPrice(snapshot.prev_close)} />
                <MetricRow label="Low" value={formatPrice(snapshot.low)} />
                <MetricRow label="Turnover" value={formatCompactMoney(snapshot.turnover)} />
              </Grid>
            </Grid>
          </CardContent>
        </Card>

        {/* Company Profile Card */}
        <Card variant="outlined" sx={{ borderRadius: 2, boxShadow: 'none', flexShrink: 0 }}>
          <CardContent sx={{ p: 1.75, '&:last-child': { pb: 1.75 } }}>
            <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1 }}>
              Company Profile
            </Typography>
            <MetricRow label="Sector / Industry" value={industry || '—'} />
            <MetricRow label="Exchange" value={exchange || '—'} />
            <MetricRow label="Country / Currency" value={profile.country || profile.currency ? `${profile.country || '—'} / ${profile.currency || '—'}` : '—'} />
            <MetricRow label="IPO Date" value={profile.ipo_date || '—'} />
            <MetricRow label="Market Cap" value={formatCompactMoney(profile.market_cap_usd)} />
            <MetricRow label="Shares Outstanding" value={formatCompactNumber(profile.shares_outstanding)} />
            {themes.length > 0 && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexWrap: 'wrap', mt: 1.25 }}>
                {themes.map((t) => (
                  <Chip
                    key={t}
                    size="small"
                    label={t}
                    sx={{ height: 20, fontSize: '0.64rem', fontWeight: 600, backgroundColor: sneatTokens.info.soft, color: sneatTokens.info.main }}
                  />
                ))}
              </Box>
            )}
          </CardContent>
        </Card>

        {/* Valuation & Trading Specs */}
        <Card variant="outlined" sx={{ borderRadius: 2, boxShadow: 'none', flexShrink: 0 }}>
          <CardContent sx={{ p: 1.75, '&:last-child': { pb: 1.75 } }}>
            <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1 }}>
              Valuation &amp; Trading Details
            </Typography>
            <MetricRow label="P/E Ratio" value={formatRatio(snapshot.pe_ratio)} />
            <MetricRow label="P/B Ratio" value={formatRatio(snapshot.pb_ratio)} />
            <MetricRow label="Dividend (TTM)" value={formatPrice(snapshot.dividend_ttm, true)} />
            <MetricRow label="52W High / Low" value={snapshot.high_52w || snapshot.low_52w ? `${formatPrice(snapshot.high_52w)} / ${formatPrice(snapshot.low_52w)}` : '—'} />
            <MetricRow label="Lot Size" value={snapshot.lot_size ? String(snapshot.lot_size) : '—'} />
            {snapshot.stock_status && snapshot.stock_status !== snapshot.sec_status && (
              <MetricRow label="Stock Status" value={snapshot.stock_status} />
            )}
          </CardContent>
        </Card>

        {/* Screener Context (if opened from Watchlist/Screener) */}
        {hasScreenerMetrics && (
          <Card variant="outlined" sx={{ borderRadius: 2, boxShadow: 'none', flexShrink: 0 }}>
            <CardContent sx={{ p: 1.75, '&:last-child': { pb: 1.75 } }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 1 }}>
                Screener Metrics
              </Typography>
              <MetricRow label="Lane Score" value={toFiniteNumber(stock.lane_score) !== null ? Number(stock.lane_score).toFixed(1) : '—'} />
              <MetricRow label="ADV 20" value={formatCompactNumber(stock.adv_20 ?? stock.adv20 ?? stock.adv)} />
              <MetricRow label="RVOL 15m" value={toFiniteNumber(stock.rvol_15m ?? stock.rvol15m) !== null ? `${Number(stock.rvol_15m ?? stock.rvol15m).toFixed(2)}x` : '—'} />
              <MetricRow label="RS vs SPY" value={formatRatio(stock.rs_spy ?? stock.rs_vs_spy)} />
              <MetricRow
                label="52W High Dist"
                value={
                  toFiniteNumber(stock.setup_metrics?.dist_to_52w_high_pct ?? stock.dist_52w_high) !== null
                    ? `${Number(stock.setup_metrics?.dist_to_52w_high_pct ?? stock.dist_52w_high).toFixed(2)}%`
                    : '—'
                }
              />
              {stock.setup_metrics?.atr_14_pct !== undefined && (
                <MetricRow
                  label="ATR 14 (%)"
                  value={toFiniteNumber(stock.setup_metrics.atr_14_pct) !== null ? `${(Number(stock.setup_metrics.atr_14_pct) * 100).toFixed(2)}%` : '—'}
                />
              )}
              {stock.setup_metrics?.bb_width !== undefined && (
                <MetricRow label="BB Width" value={formatRatio(stock.setup_metrics.bb_width)} />
              )}
            </CardContent>
          </Card>
        )}

        {/* Source Status Badges */}
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, pt: 0.25, flexShrink: 0 }}>
          <Typography variant="caption" sx={{ color: 'text.disabled', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '0.64rem' }}>
            Data Sources
          </Typography>
          <Box data-testid="company-info-sources" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
            <Chip size="small" label={`Sector Cache: ${sectorChip.label}`} sx={{ height: 20, fontSize: '0.64rem', fontWeight: 600, backgroundColor: sectorChip.bg, color: sectorChip.color }} />
            <Chip size="small" label={`Finnhub: ${finnhubChip.label}`} sx={{ height: 20, fontSize: '0.64rem', fontWeight: 600, backgroundColor: finnhubChip.bg, color: finnhubChip.color }} />
            <Chip size="small" label={`Moomoo Snapshot: ${snapChip.label}`} sx={{ height: 20, fontSize: '0.64rem', fontWeight: 600, backgroundColor: snapChip.bg, color: snapChip.color }} />
          </Box>
        </Box>

        <Divider sx={{ my: 0.25 }} />

        {/* External Links */}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', flexShrink: 0, pb: 1 }}>
          {safeWebUrl && (
            <Button
              size="small"
              variant="outlined"
              startIcon={<LaunchIcon />}
              href={safeWebUrl}
              target="_blank"
              rel="noopener noreferrer"
              sx={{ textTransform: 'none', fontWeight: 600 }}
            >
              Company Website
            </Button>
          )}
          {cleanTicker && (
            <Button
              size="small"
              variant="outlined"
              startIcon={<LaunchIcon />}
              href={`https://finance.yahoo.com/quote/${encodeURIComponent(cleanTicker)}`}
              target="_blank"
              rel="noopener noreferrer"
              sx={{ textTransform: 'none', fontWeight: 600 }}
            >
              Yahoo Finance
            </Button>
          )}
        </Box>
      </Box>
    </Drawer>
  );
}

export default CompanyInfoDrawer;
