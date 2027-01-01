import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Box,
  Typography,
  Grid,
  Card,
  CardContent,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableFooter,
  Paper,
  Chip,
  IconButton,
  Button,
  TextField,
  InputAdornment,
  CircularProgress,
  Alert,
  Tooltip,
  TableSortLabel,
  Skeleton,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TablePagination,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  Tabs,
  Tab,
  Divider,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import RefreshIcon from '@mui/icons-material/Refresh';
import SearchIcon from '@mui/icons-material/Search';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import AttachMoneyIcon from '@mui/icons-material/AttachMoney';
import Inventory2Icon from '@mui/icons-material/Inventory2';
import { formatDualDateTime, formatDualTime } from '../utils/timeFormat';
import CloseIcon from '@mui/icons-material/Close';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import SegmentedTabs from '../components/SegmentedTabs';
import ReceiptLongIcon from '@mui/icons-material/ReceiptLong';
import HistoryIcon from '@mui/icons-material/History';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import AnalyticsIcon from '@mui/icons-material/Insights';
import ClearIcon from '@mui/icons-material/Clear';
import DownloadIcon from '@mui/icons-material/Download';
import TodayIcon from '@mui/icons-material/Today';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import {
  safeNumber,
  isValidNumber,
  formatPortfolioCurrency,
  formatPortfolioPrice,
  formatPortfolioPct,
  formatMarketPrice,
  isActivePosition,
  isShortPosition,
  computeGrossExposure,
  computeAllocationPct,
  computeTargetDistancePct,
  computeFilterCounts,
  computePositionsTotals,
  closedTradesToCsv,
  activePositionsToCsv,
  closedTodayToCsv,
} from '../utils/portfolioDisplay';

export function PortfolioPage({ onNavigate, screenerConfig }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [isFetching, setIsFetching] = useState(false);
  const [error, setError] = useState(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [activeTab, setActiveTab] = useState('holdings'); // holdings | closed_today | closed_trades
  const [searchTerm, setSearchTerm] = useState('');
  const [filterType, setFilterType] = useState('ALL'); // ALL, LONG, SHORT, GAINERS, LOSERS
  const [orderBy, setOrderBy] = useState('market_value');
  const [orderDir, setOrderDir] = useState('desc');
  const [lastRefreshed, setLastRefreshed] = useState(null);

  // Closed Trades History state (HOM-417/418 Option D)
  const [closedTrades, setClosedTrades] = useState([]);
  const [closedTradesTotal, setClosedTradesTotal] = useState(0);
  const [closedTradesPage, setClosedTradesPage] = useState(0);
  const [closedTradesRowsPerPage, setClosedTradesRowsPerPage] = useState(() => Number(screenerConfig?.agent_orders_per_page || 10));
  const [closedTradesSearch, setClosedTradesSearch] = useState('');
  const [closedTradesResult, setClosedTradesResult] = useState('all');
  const [closedTradesLoading, setClosedTradesLoading] = useState(false);
  const [closedTradesError, setClosedTradesError] = useState(null);
  const [closedTradesSummary, setClosedTradesSummary] = useState({
    total_gross_realized_pnl: 0,
    total_fees: 0,
    total_net_realized_pnl: 0,
    total_net_realized_pnl_pct: 0,
    trade_count: 0,
  });
  const [thesisModalTrade, setThesisModalTrade] = useState(null);
  const portfolioReqIdRef = useRef(0);
  const closedTradesReqIdRef = useRef(0);
  const drillDownReqIdRef = useRef(0);
  const sessionExpiredRef = useRef(false);

  const formatDateTime = (val) => {
    if (!val) return '-';
    return formatDualDateTime(val, { naiveTimezone: 'NY', fallback: '-' });
  };

  useEffect(() => {
    if (screenerConfig?.agent_orders_per_page) {
      setClosedTradesRowsPerPage(Number(screenerConfig.agent_orders_per_page));
    }
  }, [screenerConfig?.agent_orders_per_page]);

  const fetchClosedTrades = useCallback(async (p = closedTradesPage, limit = closedTradesRowsPerPage, search = closedTradesSearch, resFilter = closedTradesResult) => {
    const reqId = ++closedTradesReqIdRef.current;
    try {
      setClosedTradesLoading(true);
      let url = `/api/agents/closed-trades?page=${p + 1}&limit=${limit}`;
      if (search && search.trim()) url += `&symbol=${encodeURIComponent(search.trim())}`;
      if (resFilter && resFilter !== 'all') url += `&result=${encodeURIComponent(resFilter)}`;
      const res = await apiFetch(url);
      if (reqId !== closedTradesReqIdRef.current || sessionExpiredRef.current) return;
      if (!res.ok) {
        console.warn(`[PortfolioPage] Closed trades HTTP ${res.status}`);
        setClosedTradesError(`Failed to load closed trades (HTTP ${res.status}).`);
        return;
      }
      const json = await res.json();
      if (reqId !== closedTradesReqIdRef.current || sessionExpiredRef.current) return;
      setClosedTrades(json.trades || []);
      setClosedTradesTotal(json.total !== undefined ? json.total : (json.trades?.length || 0));
      setClosedTradesError(null);
      if (json.summary) {
        setClosedTradesSummary(json.summary);
      }
    } catch (err) {
      if (err?.isAuthExpired) {
        sessionExpiredRef.current = true;
        setSessionExpired(true);
      } else if (reqId === closedTradesReqIdRef.current && !sessionExpiredRef.current) {
        console.warn('[PortfolioPage] Fetch closed trades error:', err);
        setClosedTradesError(err.message || 'Failed to load closed trades.');
      }
    } finally {
      if (reqId === closedTradesReqIdRef.current) {
        setClosedTradesLoading(false);
      }
    }
  }, [closedTradesPage, closedTradesRowsPerPage, closedTradesSearch, closedTradesResult]);

  useEffect(() => {
    if (sessionExpired) return;
    fetchClosedTrades(closedTradesPage, closedTradesRowsPerPage, closedTradesSearch, closedTradesResult);
  }, [fetchClosedTrades, closedTradesPage, closedTradesRowsPerPage, closedTradesSearch, closedTradesResult, sessionExpired]);

  // Drill-down dialog state (HOM-396)
  const [selectedPosition, setSelectedPosition] = useState(null);
  const [drillDownOrders, setDrillDownOrders] = useState([]);
  const [drillDownLoading, setDrillDownLoading] = useState(false);
  const [drillDownError, setDrillDownError] = useState(null);

  const handleOpenDrillDown = useCallback(async (position) => {
    const reqId = ++drillDownReqIdRef.current;
    setSelectedPosition(position);
    setDrillDownLoading(true);
    setDrillDownError(null);
    setDrillDownOrders([]);
    try {
      const sym = position.symbol || '';
      const res = await apiFetch(`/api/agents/orders?symbol=${encodeURIComponent(sym)}&limit=100`);
      if (reqId !== drillDownReqIdRef.current || sessionExpiredRef.current) return;
      if (!res.ok) {
        throw new Error(`Server returned HTTP ${res.status}`);
      }
      const json = await res.json();
      if (reqId !== drillDownReqIdRef.current || sessionExpiredRef.current) return;
      setDrillDownOrders(json.orders || []);
    } catch (err) {
      if (err?.isAuthExpired) {
        sessionExpiredRef.current = true;
        setSessionExpired(true);
        setSelectedPosition(null);
      } else if (reqId === drillDownReqIdRef.current && !sessionExpiredRef.current) {
        console.error('[Portfolio] Error fetching orders drilldown:', err);
        setDrillDownError(err.message || 'Failed to load agent orders for this symbol.');
      }
    } finally {
      if (reqId === drillDownReqIdRef.current) {
        setDrillDownLoading(false);
      }
    }
  }, []);

  const handleCloseDrillDown = useCallback(() => {
    drillDownReqIdRef.current += 1;
    setSelectedPosition(null);
    setDrillDownOrders([]);
    setDrillDownError(null);
  }, []);

  const fetchPortfolio = useCallback(async () => {
    const reqId = ++portfolioReqIdRef.current;
    setIsFetching(true);
    try {
      const res = await apiFetch('/api/portfolio');
      if (!res.ok) {
        throw new Error(`Server error: HTTP ${res.status}`);
      }
      const json = await res.json();
      if (reqId !== portfolioReqIdRef.current || sessionExpiredRef.current) return;
      setData(json);
      setError(null);
      setLastRefreshed(new Date());
    } catch (err) {
      if (err?.isAuthExpired) {
        sessionExpiredRef.current = true;
        setSessionExpired(true);
        setError(null);
      } else if (reqId === portfolioReqIdRef.current && !sessionExpiredRef.current) {
        console.error('[Portfolio] Failed to load portfolio:', err);
        setError(err.message || 'Failed to load portfolio data.');
      }
    } finally {
      if (reqId === portfolioReqIdRef.current) {
        setLoading(false);
        setIsFetching(false);
      }
    }
  }, []);

  useEffect(() => {
    const handleSessionExpired = () => {
      sessionExpiredRef.current = true;
      setSessionExpired(true);
      setError(null);
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('auth-session-expired', handleSessionExpired);
      return () => window.removeEventListener('auth-session-expired', handleSessionExpired);
    }
    return undefined;
  }, []);

  useEffect(() => {
    if (sessionExpired) return undefined;
    fetchPortfolio();
    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      fetchPortfolio();
    }, 5000);
    return () => clearInterval(timer);
  }, [fetchPortfolio, sessionExpired]);

  const handleRequestSort = (property) => {
    const isAsc = orderBy === property && orderDir === 'asc';
    setOrderDir(isAsc ? 'desc' : 'asc');
    setOrderBy(property);
  };

  const handleClearFilters = () => {
    setSearchTerm('');
    setFilterType('ALL');
  };

  const downloadCsv = (csv, filename) => {
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const handleExportClosedTradesCsv = () => {
    downloadCsv(closedTradesToCsv(closedTrades), `closed-trades-page-${closedTradesPage + 1}.csv`);
  };

  const handleExportHoldingsCsv = () => {
    downloadCsv(activePositionsToCsv(filteredPositions, grossExposure), 'active-holdings.csv');
  };

  const handleExportClosedTodayCsv = () => {
    downloadCsv(closedTodayToCsv(closedTodayPositions), 'closed-today.csv');
  };

  const handleQuickNav = (pageId) => {
    if (typeof onNavigate === 'function') {
      onNavigate(pageId);
    } else if (typeof window !== 'undefined') {
      window.location.hash = `#/${pageId}`;
    }
  };

  const allPositions = useMemo(() => (Array.isArray(data?.positions) ? data.positions : []), [data]);
  const closedTodayPositions = useMemo(
    () => (Array.isArray(data?.closed_today_positions) ? data.closed_today_positions : []),
    [data]
  );

  const filterCounts = useMemo(() => computeFilterCounts(allPositions), [allPositions]);
  const grossExposure = useMemo(() => computeGrossExposure(allPositions), [allPositions]);

  const filteredPositions = useMemo(() => {
    return allPositions.filter((p) => {
      // Exclude closed positions (p.qty === 0)
      if (!isActivePosition(p)) return false;

      // Search filter
      const needle = searchTerm.trim().toLowerCase();
      const matchesSearch = !needle
        || (p.symbol || '').toLowerCase().includes(needle)
        || (p.stock_name || '').toLowerCase().includes(needle);
      if (!matchesSearch) return false;

      // Side / PnL filter
      if (filterType === 'LONG') return !isShortPosition(p);
      if (filterType === 'SHORT') return isShortPosition(p);
      if (filterType === 'GAINERS') return safeNumber(p.unrealized_pl, 0) > 0;
      if (filterType === 'LOSERS') return safeNumber(p.unrealized_pl, 0) < 0;
      return true;
    }).sort((a, b) => {
      if (orderBy === 'take_profit_price') {
        const hasA = isValidNumber(a.take_profit_price) && Number(a.take_profit_price) > 0;
        const hasB = isValidNumber(b.take_profit_price) && Number(b.take_profit_price) > 0;
        if (!hasA && !hasB) return 0;
        if (!hasA) return 1;
        if (!hasB) return -1;
        const numA = Number(a.take_profit_price);
        const numB = Number(b.take_profit_price);
        if (numA < numB) return orderDir === 'asc' ? -1 : 1;
        if (numA > numB) return orderDir === 'asc' ? 1 : -1;
        return 0;
      }

      let valA = a[orderBy];
      let valB = b[orderBy];

      if (typeof valA === 'string' || typeof valB === 'string') {
        valA = String(valA || '').toLowerCase();
        valB = String(valB || '').toLowerCase();
      } else {
        valA = safeNumber(valA, 0);
        valB = safeNumber(valB, 0);
      }

      if (valA < valB) return orderDir === 'asc' ? -1 : 1;
      if (valA > valB) return orderDir === 'asc' ? 1 : -1;
      return 0;
    });
  }, [allPositions, searchTerm, filterType, orderBy, orderDir]);

  const filteredTotals = useMemo(() => computePositionsTotals(filteredPositions), [filteredPositions]);

  const summary = data?.summary || {
    total_cost_basis: 0,
    total_market_value: 0,
    total_unrealized_pl: 0,
    total_gross_pl: 0,
    total_estimated_fees: 0,
    total_net_pl: 0,
    total_pl_pct: 0,
    total_net_pl_pct: 0,
    position_count: 0,
  };

  const totalMarketValue = safeNumber(summary.total_market_value, 0);
  const totalCostBasis = safeNumber(summary.total_cost_basis, 0);
  const shortLiability = safeNumber(summary.short_liability, 0);
  const longMarketValue = safeNumber(summary.long_market_value, totalMarketValue);
  const netAssetValue = isValidNumber(summary.net_asset_value)
    ? safeNumber(summary.net_asset_value, longMarketValue - shortLiability)
    : longMarketValue - shortLiability;

  const totalGrossPl = isValidNumber(summary.total_gross_pl)
    ? safeNumber(summary.total_gross_pl, 0)
    : safeNumber(summary.total_unrealized_pl, 0);
  const totalFees = safeNumber(summary.total_estimated_fees, 0);
  const totalNetPl = isValidNumber(summary.total_net_pl)
    ? safeNumber(summary.total_net_pl, totalGrossPl - totalFees)
    : totalGrossPl - totalFees;
  const totalNetPlPct = isValidNumber(summary.total_net_pl_pct)
    ? safeNumber(summary.total_net_pl_pct, 0)
    : safeNumber(summary.total_pl_pct, 0);
  const unrealizedFeeDragPct = totalCostBasis > 0
    ? Number(((totalFees / totalCostBasis) * 100).toFixed(2))
    : 0;
  const isPositiveNet = totalNetPl >= 0;

  const totalGrossRealizedPl = safeNumber(closedTradesSummary.total_gross_realized_pnl, 0);
  const totalRealizedFees = safeNumber(closedTradesSummary.total_fees, 0);
  const totalNetRealizedPl = isValidNumber(closedTradesSummary.total_net_realized_pnl)
    ? safeNumber(closedTradesSummary.total_net_realized_pnl, totalGrossRealizedPl - totalRealizedFees)
    : Number((totalGrossRealizedPl - totalRealizedFees).toFixed(2));
  const totalNetRealizedPlPct = safeNumber(closedTradesSummary.total_net_realized_pnl_pct, 0);
  const totalRealizedCostBasis = safeNumber(closedTradesSummary.total_cost_basis, 0);
  const realizedFeeDragPct = totalRealizedCostBasis > 0
    ? Number(((totalRealizedFees / totalRealizedCostBasis) * 100).toFixed(2))
    : 0;
  const isPositiveRealizedNet = totalNetRealizedPl >= 0;

  const todayNetUnrealizedPl = isValidNumber(summary.today_net_unrealized_pl)
    ? safeNumber(summary.today_net_unrealized_pl, 0)
    : safeNumber(summary.today_unrealized_pl, 0);
  const todayNetRealizedPl = safeNumber(closedTradesSummary.today_net_realized_pnl, 0);
  const todayBrokerPl = safeNumber(summary.today_broker_pl, 0);
  const hasActiveFilters = searchTerm.trim().length > 0 || filterType !== 'ALL';

  const renderAttributionChip = (pos) => {
    const label = pos.source === 'AGENT_PIPELINE'
      ? 'Agent'
      : pos.source === 'BROKER_IMPORT'
      ? 'Broker'
      : 'Recon.';
    const title = pos.source === 'AGENT_PIPELINE'
      ? `Source: Agent Pipeline | Cycle: ${pos.cycle_id || '-'} | Order: ${pos.order_id || '-'}${pos.attribution_date ? ` | Date: ${pos.attribution_date}` : ''}`
      : pos.source === 'BROKER_IMPORT'
      ? `Source: OpenD Broker Order Import | Order: ${pos.order_id || '-'}`
      : pos.source === 'POSITION_RECONCILED'
      ? `Source: Automatic OpenD Position Reconciliation | Audit ID: ${pos.order_id || '-'}`
      : `Source: OpenD Position Reconciliation | Audit ID: ${pos.order_id || '-'}`;
    const bgColor = pos.source === 'AGENT_PIPELINE'
      ? sneatTokens.primary.soft
      : pos.source === 'BROKER_IMPORT'
      ? sneatTokens.warning.soft
      : sneatTokens.secondary.soft;
    const textColor = pos.source === 'AGENT_PIPELINE'
      ? sneatTokens.primary.main
      : pos.source === 'BROKER_IMPORT'
      ? sneatTokens.warning.main
      : sneatTokens.secondary.main;

    return (
      <Tooltip title={title} arrow>
        <Chip
          size="small"
          label={label}
          sx={{
            fontWeight: 700,
            fontSize: '0.72rem',
            borderRadius: 1.5,
            backgroundColor: bgColor,
            color: textColor,
          }}
        />
      </Tooltip>
    );
  };

  return (
    <Box sx={{ pb: 6 }}>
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
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexWrap: 'wrap' }}>
            <Box
              sx={{
                width: 38,
                height: 38,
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
            <Typography variant="h5" sx={{ fontWeight: 700 }}>
              Portfolio Holdings
            </Typography>
            <Chip
              size="small"
              label={data?.env ? `Account ${data.env}` : 'SIMULATE'}
              sx={{
                fontWeight: 700,
                fontSize: '0.72rem',
                backgroundColor: data?.env === 'REAL' ? sneatTokens.error.soft : sneatTokens.info.soft,
                color: data?.env === 'REAL' ? sneatTokens.error.main : sneatTokens.info.main,
              }}
            />
          </Box>
          <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5 }}>
            Active holdings, allocation weights, intraday P&amp;L, fees, and completed round-trip trades.
          </Typography>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', alignSelf: { xs: 'stretch', md: 'center' } }}>
          <Button
            variant="outlined"
            size="small"
            startIcon={<AnalyticsIcon fontSize="small" />}
            onClick={() => handleQuickNav('analytics')}
            data-testid="portfolio-nav-analytics"
            sx={{ textTransform: 'none', fontWeight: 600 }}
          >
            P&amp;L Analytics
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<ReceiptLongIcon fontSize="small" />}
            onClick={() => handleQuickNav('agents')}
            data-testid="portfolio-nav-agents"
            sx={{ textTransform: 'none', fontWeight: 600 }}
          >
            Agent Orders
          </Button>
          {lastRefreshed && (
            <Typography variant="caption" sx={{ color: 'text.secondary', display: { xs: 'none', lg: 'inline-block' }, mx: 0.5 }}>
              Updated: {formatDualTime(lastRefreshed, { includeSeconds: true, fallback: '-' })}
            </Typography>
          )}
          <Button
            variant="contained"
            size="small"
            startIcon={
              <RefreshIcon
                sx={{
                  animation: isFetching ? 'spin 1s linear infinite' : 'none',
                  '@keyframes spin': {
                    '0%': { transform: 'rotate(0deg)' },
                    '100%': { transform: 'rotate(360deg)' },
                  },
                }}
              />
            }
            onClick={() => fetchPortfolio()}
            disabled={isFetching && !data}
            sx={{ textTransform: 'none', fontWeight: 600 }}
          >
            {isFetching ? 'Refreshing...' : 'Refresh'}
          </Button>
        </Box>
      </Box>

      {sessionExpired && (
        <Alert
          severity="warning"
          data-testid="portfolio-session-expired-alert"
          sx={{ mb: 3 }}
          action={
            <Button color="inherit" size="small" onClick={() => window.location.reload()}>
              Sign In
            </Button>
          }
        >
          Your session has expired. Please reload the page to sign in again and resume live portfolio updates.
        </Alert>
      )}

      {data?.is_stale && !sessionExpired && (
        <Alert severity="warning" sx={{ mb: 3 }}>
          Warning: OpenD/Bridge connection temporarily lost. Showing last known portfolio data ({data.stale_reason || 'OpenD disconnected'}).
        </Alert>
      )}

      {error && !sessionExpired && (
        <Alert severity="error" sx={{ mb: 3 }}>
          {error}
        </Alert>
      )}

      {/* 5 Summary KPI Cards */}
      <Grid container spacing={2} sx={{ mb: 3 }}>
        {/* Card 1: Total Market Value */}
        <Grid item xs={12} sm={6} md={4} lg={2.4}>
          <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', height: '100%' }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Portfolio Market Value
                </Typography>
                <Box
                  sx={{
                    width: 34,
                    height: 34,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.primary.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.primary.main,
                    flexShrink: 0,
                  }}
                >
                  <AttachMoneyIcon sx={{ fontSize: 19 }} />
                </Box>
              </Box>
              {loading && !data ? (
                <Skeleton variant="rounded" width={130} height={32} sx={{ my: 0.5 }} />
              ) : (
                <Typography variant="h5" sx={{ fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                  {formatPortfolioCurrency(totalMarketValue)}
                </Typography>
              )}
              <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.75, display: 'block', lineHeight: 1.45 }}>
                {shortLiability > 0
                  ? `Long: ${formatPortfolioCurrency(longMarketValue)} • Short: ${formatPortfolioCurrency(shortLiability)} • NAV: ${formatPortfolioCurrency(netAssetValue)}`
                  : 'Total current value of active long holdings'}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 2: Total Cost Basis */}
        <Grid item xs={12} sm={6} md={4} lg={2.4}>
          <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', height: '100%' }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Total Cost Basis
                </Typography>
                <Box
                  sx={{
                    width: 34,
                    height: 34,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.secondary.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: 'text.primary',
                    flexShrink: 0,
                  }}
                >
                  <Inventory2Icon sx={{ fontSize: 19 }} />
                </Box>
              </Box>
              {loading && !data ? (
                <Skeleton variant="rounded" width={130} height={32} sx={{ my: 0.5 }} />
              ) : (
                <Typography variant="h5" sx={{ fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                  {formatPortfolioCurrency(totalCostBasis)}
                </Typography>
              )}
              <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.75, display: 'block', lineHeight: 1.45 }}>
                Capital deployed • Est. Fee Drag: {unrealizedFeeDragPct.toFixed(2)}%
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 3: Net Unrealized P&L */}
        <Grid item xs={12} sm={6} md={4} lg={2.4}>
          <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', height: '100%' }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Net Unrealized P&amp;L
                </Typography>
                <Box
                  sx={{
                    width: 34,
                    height: 34,
                    borderRadius: '8px',
                    backgroundColor: isPositiveNet ? sneatTokens.success.soft : sneatTokens.error.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: isPositiveNet ? sneatTokens.success.main : sneatTokens.error.main,
                    flexShrink: 0,
                  }}
                >
                  {isPositiveNet ? <TrendingUpIcon sx={{ fontSize: 19 }} /> : <TrendingDownIcon sx={{ fontSize: 19 }} />}
                </Box>
              </Box>
              {loading && !data ? (
                <Skeleton variant="rounded" width={140} height={32} sx={{ my: 0.5 }} />
              ) : (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                  <Typography
                    variant="h5"
                    sx={{
                      fontWeight: 700,
                      fontVariantNumeric: 'tabular-nums',
                      color: isPositiveNet ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  >
                    {formatPortfolioCurrency(totalNetPl, true)}
                  </Typography>
                  <Chip
                    size="small"
                    label={formatPortfolioPct(totalNetPlPct, true)}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      height: 21,
                      fontVariantNumeric: 'tabular-nums',
                      backgroundColor: isPositiveNet ? sneatTokens.success.soft : sneatTokens.error.soft,
                      color: isPositiveNet ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  />
                </Box>
              )}
              <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.75, display: 'block', lineHeight: 1.45 }}>
                Gross: {formatPortfolioCurrency(totalGrossPl, true)} • Fees: -{formatPortfolioCurrency(totalFees)}
              </Typography>
              <Typography
                variant="caption"
                data-testid="today-unrealized-pnl"
                sx={{
                  color: todayNetUnrealizedPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                  fontWeight: 600,
                  mt: 0.25,
                  display: 'block',
                  fontVariantNumeric: 'tabular-nums',
                }}
              >
                Today Net Unrealized: {formatPortfolioCurrency(todayNetUnrealizedPl, true)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 4: Net Realized P&L */}
        <Grid item xs={12} sm={6} md={4} lg={2.4}>
          <Card data-testid="net-realized-pnl-card" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', height: '100%' }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Net Realized P&amp;L
                </Typography>
                <Box
                  sx={{
                    width: 34,
                    height: 34,
                    borderRadius: '8px',
                    backgroundColor: isPositiveRealizedNet ? sneatTokens.success.soft : sneatTokens.error.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: isPositiveRealizedNet ? sneatTokens.success.main : sneatTokens.error.main,
                    flexShrink: 0,
                  }}
                >
                  {isPositiveRealizedNet ? <TrendingUpIcon sx={{ fontSize: 19 }} /> : <TrendingDownIcon sx={{ fontSize: 19 }} />}
                </Box>
              </Box>
              {closedTradesLoading && closedTrades.length === 0 && closedTradesSummary.trade_count === 0 ? (
                <Skeleton variant="rounded" width={140} height={32} sx={{ my: 0.5 }} />
              ) : (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                  <Typography
                    variant="h5"
                    sx={{
                      fontWeight: 700,
                      fontVariantNumeric: 'tabular-nums',
                      color: isPositiveRealizedNet ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  >
                    {formatPortfolioCurrency(totalNetRealizedPl, true)}
                  </Typography>
                  <Chip
                    size="small"
                    label={formatPortfolioPct(totalNetRealizedPlPct, true)}
                    sx={{
                      fontWeight: 700,
                      fontSize: '0.7rem',
                      height: 21,
                      fontVariantNumeric: 'tabular-nums',
                      backgroundColor: isPositiveRealizedNet ? sneatTokens.success.soft : sneatTokens.error.soft,
                      color: isPositiveRealizedNet ? sneatTokens.success.main : sneatTokens.error.main,
                    }}
                  />
                </Box>
              )}
              <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.75, display: 'block', lineHeight: 1.45 }} data-testid="portfolio-realized-fee-drag">
                Gross: {formatPortfolioCurrency(totalGrossRealizedPl, true)} • Fees: -{formatPortfolioCurrency(totalRealizedFees)} • Drag: {realizedFeeDragPct.toFixed(2)}%
              </Typography>
              <Typography
                variant="caption"
                data-testid="today-realized-pnl"
                sx={{
                  color: todayNetRealizedPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                  fontWeight: 600,
                  mt: 0.25,
                  display: 'block',
                  fontVariantNumeric: 'tabular-nums',
                }}
              >
                Today Net Realized: {formatPortfolioCurrency(todayNetRealizedPl, true)}
                {safeNumber(summary.closed_today_count, 0) > 0 && (
                  <> • Broker: {formatPortfolioCurrency(todayBrokerPl, true)}</>
                )}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        {/* Card 5: Active Positions Count */}
        <Grid item xs={12} sm={6} md={4} lg={2.4}>
          <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, backgroundColor: 'background.paper', height: '100%' }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Active Positions
                </Typography>
                <Box
                  sx={{
                    width: 34,
                    height: 34,
                    borderRadius: '8px',
                    backgroundColor: sneatTokens.info.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.info.main,
                    flexShrink: 0,
                  }}
                >
                  <AccountBalanceWalletIcon sx={{ fontSize: 19 }} />
                </Box>
              </Box>
              {loading && !data ? (
                <Skeleton variant="rounded" width={110} height={32} sx={{ my: 0.5 }} />
              ) : (
                <Typography variant="h5" sx={{ fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                  {safeNumber(summary.position_count, filterCounts.all)} Positions
                </Typography>
              )}
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mt: 0.75, flexWrap: 'wrap' }}>
                <Chip
                  size="small"
                  label={`${filterCounts.long} Long`}
                  sx={{ height: 19, fontSize: '0.68rem', fontWeight: 700, bgcolor: sneatTokens.primary.soft, color: sneatTokens.primary.main }}
                />
                <Chip
                  size="small"
                  label={`${filterCounts.short} Short`}
                  sx={{ height: 19, fontSize: '0.68rem', fontWeight: 700, bgcolor: sneatTokens.warning.soft, color: sneatTokens.warning.main }}
                />
              </Box>
              <Typography variant="caption" sx={{ color: 'text.secondary', mt: 0.5, display: 'block' }}>
                Account: {data?.account_id || '-'} • Closed Today: {closedTodayPositions.length}
              </Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* Section Navigation Tabs */}
      <Paper
        sx={{
          mb: 2.5,
          border: '1px solid',
          borderColor: 'divider',
          borderRadius: 2.5,
          px: 1.5,
        }}
      >
        <Tabs
          value={activeTab}
          onChange={(_, next) => setActiveTab(next)}
          variant="scrollable"
          scrollButtons="auto"
          allowScrollButtonsMobile
          data-testid="portfolio-tabs"
        >
          <Tab
            value="holdings"
            data-testid="portfolio-tab-holdings"
            label={`Active Holdings (${loading && !data ? '...' : filterCounts.all})`}
          />
          <Tab
            value="closed_today"
            data-testid="portfolio-tab-closed-today"
            icon={<TodayIcon sx={{ fontSize: 16 }} />}
            iconPosition="start"
            label={`Closed Today (${loading && !data ? '...' : closedTodayPositions.length})`}
          />
          <Tab
            value="closed_trades"
            data-testid="portfolio-tab-closed-trades"
            icon={<HistoryIcon sx={{ fontSize: 16 }} />}
            iconPosition="start"
            label={`Closed Trades (${closedTradesTotal})`}
          />
        </Tabs>
      </Paper>

      {/* TAB 1: Active Holdings */}
      {activeTab === 'holdings' && (
        <>
          {/* Filter and Search Bar */}
          <Paper
            sx={{
              p: 2,
              mb: 2.5,
              border: '1px solid',
              borderColor: 'divider',
              borderRadius: 2.5,
              display: 'flex',
              flexDirection: { xs: 'column', md: 'row' },
              alignItems: { xs: 'stretch', md: 'center' },
              justifyContent: 'space-between',
              gap: 1.5,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flex: 1 }}>
              <TextField
                size="small"
                placeholder="Search symbol or company..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                sx={{ width: { xs: '100%', md: 320 } }}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 20, color: 'text.secondary' }} />
                    </InputAdornment>
                  ),
                }}
              />
              {hasActiveFilters && (
                <Button
                  size="small"
                  color="inherit"
                  startIcon={<ClearIcon fontSize="small" />}
                  onClick={handleClearFilters}
                  data-testid="portfolio-clear-filters-btn"
                  sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}
                >
                  Clear
                </Button>
              )}
            </Box>

            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, alignItems: 'center' }}>
              <SegmentedTabs
                ariaLabel="Portfolio position filters"
                value={filterType}
                onChange={setFilterType}
                size="sm"
                options={[
                  { value: 'ALL', label: `All (${loading && !data ? '...' : filterCounts.all})`, color: 'primary' },
                  { value: 'LONG', label: `Long (${filterCounts.long})`, color: 'info' },
                  { value: 'SHORT', label: `Short (${filterCounts.short})`, color: 'purple' },
                  { value: 'GAINERS', label: `Gainers (${filterCounts.gainers})`, color: 'success' },
                  { value: 'LOSERS', label: `Losers (${filterCounts.losers})`, color: 'error' },
                ]}
              />
              <Button
                size="small"
                variant="outlined"
                startIcon={<DownloadIcon fontSize="small" />}
                onClick={handleExportHoldingsCsv}
                disabled={filteredPositions.length === 0}
                data-testid="holdings-export-csv-btn"
                sx={{ textTransform: 'none', borderRadius: 2 }}
              >
                Export CSV
              </Button>
            </Box>
          </Paper>

          {/* Desktop/Tablet Positions Table */}
          <Paper
            sx={{
              display: { xs: 'none', sm: 'block' },
              border: '1px solid',
              borderColor: 'divider',
              borderRadius: 2.5,
              overflow: 'hidden',
            }}
          >
            <TableContainer sx={{ maxHeight: 560 }}>
              <Table
                size="small"
                stickyHeader
                data-testid="open-positions-table"
                sx={{
                  '& th, & td': { px: 0.4, py: 0.8, fontSize: '0.70rem', fontVariantNumeric: 'tabular-nums' },
                  '& th': { fontSize: '0.62rem', lineHeight: 1.2, whiteSpace: 'normal', verticalAlign: 'bottom' },
                  '& th:first-child, & td:first-child': { pl: 2 },
                  '& th:last-child, & td:last-child': { pr: 2 },
                  '& .MuiTableSortLabel-icon': { fontSize: 12, ml: 0.1 },
                }}
              >
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'symbol'}
                        direction={orderBy === 'symbol' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('symbol')}
                      >
                        Symbol
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="center" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'source'}
                        direction={orderBy === 'source' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('source')}
                      >
                        Source
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                      <TableSortLabel
                        active={orderBy === 'qty'}
                        direction={orderBy === 'qty' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('qty')}
                      >
                        Qty / Side
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'bought_price'}
                        direction={orderBy === 'bought_price' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('bought_price')}
                      >
                        Buy ($)
                      </TableSortLabel>
                    </TableCell>
                    <TableCell
                      align="right"
                      aria-label="Current Market Price (Live) ($)"
                      sx={{ fontWeight: 700, maxWidth: 88 }}
                    >
                      <Tooltip title="Current Market Price (Live) ($)" arrow placement="top">
                        <TableSortLabel
                          active={orderBy === 'current_price'}
                          direction={orderBy === 'current_price' ? orderDir : 'asc'}
                          onClick={() => handleRequestSort('current_price')}
                        >
                          Live ($)
                        </TableSortLabel>
                      </Tooltip>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, maxWidth: 108 }}>
                      <Tooltip title="Take Profit 1 (TP1) & Stop Loss (SL) targets from active entry order" arrow placement="top">
                        <TableSortLabel
                          active={orderBy === 'take_profit_price'}
                          direction={orderBy === 'take_profit_price' ? orderDir : 'asc'}
                          onClick={() => handleRequestSort('take_profit_price')}
                        >
                          TP1 / SL ($)
                        </TableSortLabel>
                      </Tooltip>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'total_cost'}
                        direction={orderBy === 'total_cost' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('total_cost')}
                      >
                        Cost ($)
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, maxWidth: 92 }}>
                      <TableSortLabel
                        active={orderBy === 'market_value'}
                        direction={orderBy === 'market_value' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('market_value')}
                      >
                        Value / Wt.
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'today_pl_val'}
                        direction={orderBy === 'today_pl_val' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('today_pl_val')}
                      >
                        Today
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'unrealized_pl'}
                        direction={orderBy === 'unrealized_pl' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('unrealized_pl')}
                      >
                        Gross P&amp;L
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'estimated_fees'}
                        direction={orderBy === 'estimated_fees' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('estimated_fees')}
                      >
                        Fees
                      </TableSortLabel>
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>
                      <TableSortLabel
                        active={orderBy === 'net_unrealized_pl'}
                        direction={orderBy === 'net_unrealized_pl' ? orderDir : 'asc'}
                        onClick={() => handleRequestSort('net_unrealized_pl')}
                      >
                        Net P&amp;L
                      </TableSortLabel>
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {loading && !data ? (
                    [1, 2, 3, 4].map((idx) => (
                      <TableRow key={`skeleton-row-${idx}`}>
                        <TableCell>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                            <Skeleton variant="rounded" width={65} height={24} sx={{ borderRadius: 1.5 }} />
                            <Skeleton variant="text" width={110} height={20} />
                          </Box>
                        </TableCell>
                        <TableCell align="center">
                          <Skeleton variant="rounded" width={80} height={24} sx={{ mx: 'auto', borderRadius: 1.5 }} />
                        </TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={50} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={60} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={60} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={72} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={70} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={70} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={60} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={60} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right"><Skeleton variant="text" width={50} sx={{ ml: 'auto' }} /></TableCell>
                        <TableCell align="right">
                          <Skeleton variant="rounded" width={60} height={24} sx={{ ml: 'auto', borderRadius: 1.5 }} />
                        </TableCell>
                      </TableRow>
                    ))
                  ) : filteredPositions.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={12} align="center" sx={{ py: 6 }}>
                        <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                          No active positions found
                        </Typography>
                        <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5 }}>
                          {hasActiveFilters ? 'No symbols match your current filters.' : 'Account currently has no active holdings.'}
                        </Typography>
                        {hasActiveFilters && (
                          <Button size="small" variant="outlined" onClick={handleClearFilters} sx={{ mt: 1.5, textTransform: 'none' }}>
                            Clear Filters
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  ) : (
                    filteredPositions.map((pos) => {
                      const isShort = isShortPosition(pos);
                      const absQty = isValidNumber(pos.abs_qty) ? safeNumber(pos.abs_qty) : Math.abs(safeNumber(pos.qty));
                      const totalCost = Math.abs(safeNumber(pos.total_cost, 0));
                      const marketValue = Math.abs(safeNumber(pos.market_value, 0));
                      const grossPl = safeNumber(pos.unrealized_pl, 0);
                      const grossPlPct = isValidNumber(pos.unrealized_pl_pct)
                        ? safeNumber(pos.unrealized_pl_pct, 0)
                        : (totalCost > 0 ? Number(((grossPl / totalCost) * 100).toFixed(2)) : 0);
                      const estFees = Math.max(0, safeNumber(pos.estimated_fees, 0));
                      const netPl = isValidNumber(pos.net_unrealized_pl)
                        ? safeNumber(pos.net_unrealized_pl, 0)
                        : Number((grossPl - estFees).toFixed(2));
                      const netPlPct = isValidNumber(pos.net_pl_pct)
                        ? safeNumber(pos.net_pl_pct, 0)
                        : (totalCost > 0 ? Number(((netPl / totalCost) * 100).toFixed(2)) : 0);
                      const todayPl = safeNumber(pos.today_pl_val, 0);
                      const allocPct = computeAllocationPct(pos, grossExposure);
                      const isPos = grossPl >= 0;
                      const isNetPos = netPl >= 0;
                      const isTodayPos = todayPl >= 0;
                      const buyPriceNum = isValidNumber(pos.bought_price) && Number(pos.bought_price) > 0 ? Number(pos.bought_price) : null;
                      const livePriceNum = isValidNumber(pos.current_price) && Number(pos.current_price) > 0 ? Number(pos.current_price) : null;
                      const rawPriceDelta = (buyPriceNum !== null && livePriceNum !== null)
                        ? (isShort ? (buyPriceNum - livePriceNum) : (livePriceNum - buyPriceNum))
                        : null;
                      const priceDelta = rawPriceDelta !== null && Math.abs(rawPriceDelta) < 0.0005 ? 0 : rawPriceDelta;
                      const rawPriceDeltaPct = (priceDelta !== null && buyPriceNum > 0)
                        ? ((priceDelta / buyPriceNum) * 100)
                        : null;
                      const priceDeltaPct = rawPriceDeltaPct !== null && Math.abs(rawPriceDeltaPct) < 0.05 ? 0 : rawPriceDeltaPct;
                      const hasTp1 = isValidNumber(pos.take_profit_price) && Number(pos.take_profit_price) > 0;
                      const hasSl = isValidNumber(pos.stop_loss_price) && Number(pos.stop_loss_price) > 0;
                      const tp1Val = hasTp1 ? Number(pos.take_profit_price) : null;
                      const slVal = hasSl ? Number(pos.stop_loss_price) : null;
                      const tp1DistPct = hasTp1 ? computeTargetDistancePct(pos.current_price, tp1Val, isShort) : null;
                      const slDistPct = hasSl ? computeTargetDistancePct(pos.current_price, slVal, isShort) : null;
                      const tp1Hit = Boolean(pos.tp1_hit);
                      const tp1Tooltip = hasTp1 || hasSl
                        ? `Mode: ${pos.trading_mode || '-'} | Entry: ${formatPortfolioPrice(pos.bought_price, 3)} | Live: ${formatPortfolioPrice(pos.current_price, 3)}${hasTp1 ? ` | TP1: ${formatPortfolioPrice(tp1Val, 3)}${tp1Hit ? ' (HIT)' : tp1DistPct !== null ? ` (${tp1DistPct >= 0 ? '+' : ''}${tp1DistPct.toFixed(1)}% away)` : ''}` : ''}${hasSl ? ` | SL: ${formatPortfolioPrice(slVal, 3)}${slDistPct !== null ? ` (${slDistPct >= 0 ? '+' : ''}${slDistPct.toFixed(1)}%)` : ''}` : ''}`
                        : 'No active agent entry order (no TP1/SL target recorded)';

                      return (
                        <TableRow
                          key={pos.position_id || pos.symbol}
                          hover
                          onClick={() => handleOpenDrillDown(pos)}
                          data-testid={`portfolio-row-${pos.symbol}`}
                          sx={{
                            '&:last-child td, &:last-child th': { border: 0 },
                            transition: 'background-color 0.15s',
                            cursor: 'pointer',
                          }}
                        >
                          <TableCell component="th" scope="row">
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 0.25 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                                <Tooltip title="Click to view agent orders (Drill-down)" arrow>
                                  <Chip
                                    size="small"
                                    label={pos.symbol}
                                    sx={{
                                      fontWeight: 700,
                                      fontFamily: 'monospace',
                                      fontSize: '0.72rem',
                                      height: 20,
                                      borderRadius: 1.5,
                                      backgroundColor: sneatTokens.secondary.soft,
                                      cursor: 'pointer',
                                    }}
                                  />
                                </Tooltip>
                                <Tooltip title="Drill-down agent orders">
                                  <OpenInNewIcon sx={{ fontSize: 13, color: 'text.secondary', opacity: 0.7 }} />
                                </Tooltip>
                              </Box>
                              <Typography variant="caption" title={pos.stock_name} sx={{ fontWeight: 500, color: 'text.secondary', lineHeight: 1.2, maxWidth: 105 }} noWrap>
                                {pos.stock_name}
                              </Typography>
                            </Box>
                          </TableCell>
                          <TableCell align="center">{renderAttributionChip(pos)}</TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.35 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.45 }}>
                                <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.74rem' }}>
                                  {absQty.toLocaleString('en-US')}
                                </Typography>
                                {isShort ? (
                                  <Tooltip
                                    title="Negative units indicate an active short position, not a closed sold trade."
                                    arrow
                                  >
                                    <Chip
                                      size="small"
                                      label="SHORT"
                                      sx={{
                                        fontWeight: 700,
                                        fontSize: '0.60rem',
                                        height: 17,
                                        '& .MuiChip-label': { px: 0.65 },
                                        backgroundColor: sneatTokens.warning.soft,
                                        color: sneatTokens.warning.main,
                                        cursor: 'help',
                                      }}
                                    />
                                  </Tooltip>
                                ) : (
                                  <Chip
                                    size="small"
                                    label="LONG"
                                    sx={{
                                      fontWeight: 700,
                                      fontSize: '0.60rem',
                                      height: 17,
                                      '& .MuiChip-label': { px: 0.65 },
                                      backgroundColor: sneatTokens.primary.soft,
                                      color: sneatTokens.primary.main,
                                    }}
                                  />
                                )}
                              </Box>
                              {isValidNumber(pos.can_sell_qty) && safeNumber(pos.can_sell_qty) !== safeNumber(pos.qty) && (
                                <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block' }}>
                                  Available: {Math.abs(safeNumber(pos.can_sell_qty, 0)).toLocaleString('en-US')}
                                </Typography>
                              )}
                            </Box>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                              {formatPortfolioPrice(pos.bought_price, 3)}
                            </Typography>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                              <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 700, fontSize: '0.76rem' }}>
                                {formatPortfolioPrice(pos.current_price, 3)}
                              </Typography>
                              {priceDelta !== null && priceDeltaPct !== null && (
                                <Typography
                                  variant="caption"
                                  sx={{
                                    fontFamily: 'monospace',
                                    fontSize: '0.64rem',
                                    lineHeight: 1.15,
                                    color: priceDelta >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                                  }}
                                >
                                  {priceDelta > 0 ? '+' : ''}{priceDelta.toFixed(3)} ({priceDeltaPct > 0 ? '+' : ''}{priceDeltaPct.toFixed(1)}%)
                                </Typography>
                              )}
                            </Box>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }} data-testid={`portfolio-tp1-${pos.symbol}`}>
                            <Tooltip title={tp1Tooltip} arrow>
                              <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.2 }}>
                                {hasTp1 ? (
                                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.45 }}>
                                    <Typography
                                      variant="body2"
                                      sx={{
                                        fontFamily: 'monospace',
                                        fontWeight: 600,
                                        fontSize: '0.74rem',
                                        color: sneatTokens.success.main,
                                      }}
                                    >
                                      {formatPortfolioPrice(tp1Val, 3)}
                                    </Typography>
                                    {tp1Hit ? (
                                      <Chip
                                        size="small"
                                        label="HIT"
                                        sx={{
                                          height: 16,
                                          fontSize: '0.58rem',
                                          fontWeight: 700,
                                          px: 0.25,
                                          bgcolor: sneatTokens.success.soft,
                                          color: sneatTokens.success.main,
                                        }}
                                      />
                                    ) : tp1DistPct !== null ? (
                                      <Typography
                                        variant="caption"
                                        sx={{ fontFamily: 'monospace', fontSize: '0.62rem', color: 'text.secondary' }}
                                      >
                                        {tp1DistPct > 0 ? `+${tp1DistPct.toFixed(1)}%` : `${tp1DistPct.toFixed(1)}%`}
                                      </Typography>
                                    ) : null}
                                  </Box>
                                ) : (
                                  <Typography variant="body2" sx={{ fontFamily: 'monospace', color: 'text.secondary' }}>
                                    —
                                  </Typography>
                                )}
                                {hasSl && (
                                  <Typography
                                    variant="caption"
                                    sx={{ fontFamily: 'monospace', fontSize: '0.62rem', color: sneatTokens.error.main, opacity: 0.85, lineHeight: 1.15 }}
                                  >
                                    SL {formatPortfolioPrice(slVal, 3)}
                                  </Typography>
                                )}
                              </Box>
                            </Tooltip>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Typography variant="body2" sx={{ fontFamily: 'monospace' }}>
                              {formatPortfolioCurrency(totalCost)}
                            </Typography>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Tooltip
                              title={isShort ? 'Short Position Liability (obligation to repurchase)' : 'Long Market Value & Portfolio Weight'}
                              arrow
                            >
                              <Box>
                                <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                                  {formatPortfolioCurrency(marketValue)}
                                </Typography>
                                <Typography variant="caption" sx={{ color: 'text.secondary', fontVariantNumeric: 'tabular-nums', fontSize: '0.64rem' }}>
                                  {allocPct.toFixed(1)}%
                                </Typography>
                              </Box>
                            </Tooltip>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Typography
                              variant="body2"
                              sx={{
                                fontFamily: 'monospace',
                                fontWeight: 600,
                                color: todayPl === 0 ? 'text.secondary' : isTodayPos ? sneatTokens.success.main : sneatTokens.error.main,
                              }}
                            >
                              {formatPortfolioCurrency(todayPl, true)}
                            </Typography>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
                              <Typography
                                variant="body2"
                                sx={{
                                  fontFamily: 'monospace',
                                  fontWeight: 600,
                                  color: isPos ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatPortfolioCurrency(grossPl, true)}
                              </Typography>
                              <Typography
                                variant="caption"
                                sx={{
                                  fontFamily: 'monospace',
                                  color: isPos ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatPortfolioPct(grossPlPct, true)}
                              </Typography>
                            </Box>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Tooltip
                              title={`Buy: ${formatPortfolioCurrency(pos.buy_fee)} | Est. Sell: ${formatPortfolioCurrency(pos.sell_fee)}`}
                              arrow
                            >
                              <Typography variant="body2" sx={{ fontFamily: 'monospace', color: 'text.secondary' }}>
                                {formatPortfolioCurrency(estFees)}
                              </Typography>
                            </Tooltip>
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.4 }}>
                              <Typography
                                variant="body2"
                                sx={{
                                  fontFamily: 'monospace',
                                  fontWeight: 700,
                                  color: isNetPos ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatPortfolioCurrency(netPl, true)}
                              </Typography>
                              <Chip
                                size="small"
                                label={formatPortfolioPct(netPlPct, true)}
                                sx={{
                                  fontWeight: 700,
                                  fontFamily: 'monospace',
                                  fontSize: '0.70rem',
                                  height: 20,
                                  backgroundColor: isNetPos ? sneatTokens.success.soft : sneatTokens.error.soft,
                                  color: isNetPos ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              />
                            </Box>
                          </TableCell>
                        </TableRow>
                      );
                    })
                  )}
                </TableBody>
                {filteredPositions.length > 0 && (
                  <TableFooter>
                    <TableRow
                      data-testid="portfolio-totals-row"
                      sx={{ backgroundColor: 'action.hover', '& td': { fontWeight: 700, borderTop: '2px solid', borderColor: 'divider' } }}
                    >
                      <TableCell colSpan={6}>
                        Filtered Totals ({filteredPositions.length} {filteredPositions.length === 1 ? 'position' : 'positions'})
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                        {formatPortfolioCurrency(filteredTotals.totalCost)}
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                        <Tooltip
                          title={
                            filteredTotals.totalShortLiability > 0
                              ? `Long: ${formatPortfolioCurrency(filteredTotals.totalLongMarketValue)} | Short: ${formatPortfolioCurrency(filteredTotals.totalShortLiability)} | NAV: ${formatPortfolioCurrency(filteredTotals.totalNetAssetValue)} | Gross: ${formatPortfolioCurrency(filteredTotals.totalGrossExposure)}`
                              : 'Long Market Value'
                          }
                          arrow
                        >
                          <Box>
                            <Typography variant="body2" sx={{ fontWeight: 700, fontFamily: 'monospace', fontSize: '0.78rem' }}>
                              {formatPortfolioCurrency(filteredTotals.totalMarketValue)}
                            </Typography>
                            {filteredTotals.totalShortLiability > 0 && (
                              <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.65rem', display: 'block' }}>
                                Gross: {formatPortfolioCurrency(filteredTotals.totalGrossExposure)}
                              </Typography>
                            )}
                          </Box>
                        </Tooltip>
                      </TableCell>
                      <TableCell
                        align="right"
                        sx={{
                          fontFamily: 'monospace',
                          whiteSpace: 'nowrap',
                          color: filteredTotals.totalTodayPl === 0
                            ? 'text.secondary'
                            : filteredTotals.totalTodayPl > 0
                            ? sneatTokens.success.main
                            : sneatTokens.error.main,
                        }}
                      >
                        {formatPortfolioCurrency(filteredTotals.totalTodayPl, true)}
                      </TableCell>
                      <TableCell
                        align="right"
                        sx={{
                          fontFamily: 'monospace',
                          whiteSpace: 'nowrap',
                          color: filteredTotals.totalGrossPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                        }}
                      >
                        {formatPortfolioCurrency(filteredTotals.totalGrossPl, true)}
                      </TableCell>
                      <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap', color: 'text.secondary' }}>
                        {formatPortfolioCurrency(filteredTotals.totalFees)}
                      </TableCell>
                      <TableCell
                        align="right"
                        sx={{
                          fontFamily: 'monospace',
                          whiteSpace: 'nowrap',
                          color: filteredTotals.totalNetPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                        }}
                      >
                        <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', lineHeight: 1.15 }}>
                          <Typography variant="body2" sx={{ fontWeight: 700, fontFamily: 'monospace', fontSize: '0.74rem', color: 'inherit' }}>
                            {formatPortfolioCurrency(filteredTotals.totalNetPl, true)}
                          </Typography>
                          <Typography variant="caption" sx={{ fontWeight: 700, fontFamily: 'monospace', fontSize: '0.65rem', color: 'inherit' }}>
                            ({formatPortfolioPct(filteredTotals.totalNetPlPct)})
                          </Typography>
                        </Box>
                      </TableCell>
                    </TableRow>
                  </TableFooter>
                )}
              </Table>
            </TableContainer>
          </Paper>

          {/* Mobile Responsive Cards (xs only) */}
          <Box sx={{ display: { xs: 'flex', sm: 'none' }, flexDirection: 'column', gap: 1.5 }}>
            {loading && !data ? (
              [1, 2, 3].map((idx) => (
                <Card key={`mobile-skel-${idx}`} sx={{ p: 2, borderRadius: 2.5 }}>
                  <Skeleton width="45%" height={24} />
                  <Skeleton width="80%" height={20} sx={{ mt: 1 }} />
                  <Skeleton width="60%" height={20} sx={{ mt: 0.5 }} />
                </Card>
              ))
            ) : filteredPositions.length === 0 ? (
              <Paper sx={{ p: 4, textAlign: 'center', border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  No active positions found
                </Typography>
              </Paper>
            ) : (
              filteredPositions.map((pos) => {
                const isShort = isShortPosition(pos);
                const absQty = isValidNumber(pos.abs_qty) ? safeNumber(pos.abs_qty) : Math.abs(safeNumber(pos.qty));
                const marketValue = Math.abs(safeNumber(pos.market_value, 0));
                const grossPl = safeNumber(pos.unrealized_pl, 0);
                const estFees = Math.max(0, safeNumber(pos.estimated_fees, 0));
                const netPl = isValidNumber(pos.net_unrealized_pl)
                  ? safeNumber(pos.net_unrealized_pl, 0)
                  : Number((grossPl - estFees).toFixed(2));
                const totalCost = Math.abs(safeNumber(pos.total_cost, 0));
                const netPlPct = isValidNumber(pos.net_pl_pct)
                  ? safeNumber(pos.net_pl_pct, 0)
                  : (totalCost > 0 ? Number(((netPl / totalCost) * 100).toFixed(2)) : 0);
                const todayPl = safeNumber(pos.today_pl_val, 0);
                const allocPct = computeAllocationPct(pos, grossExposure);
                const isNetPos = netPl >= 0;

                return (
                  <Card
                    key={`mobile-${pos.position_id || pos.symbol}`}
                    onClick={() => handleOpenDrillDown(pos)}
                    sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, cursor: 'pointer' }}
                  >
                    <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 1 }}>
                        <Box sx={{ minWidth: 0 }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                            <Typography variant="subtitle2" sx={{ fontWeight: 700, fontFamily: 'monospace' }}>
                              {pos.symbol}
                            </Typography>
                            <Chip
                              size="small"
                              label={isShort ? 'SHORT' : 'LONG'}
                              sx={{
                                height: 18,
                                fontSize: '0.65rem',
                                fontWeight: 700,
                                bgcolor: isShort ? sneatTokens.warning.soft : sneatTokens.primary.soft,
                                color: isShort ? sneatTokens.warning.main : sneatTokens.primary.main,
                              }}
                            />
                            {renderAttributionChip(pos)}
                          </Box>
                          <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mt: 0.25 }} noWrap>
                            {pos.stock_name}
                          </Typography>
                        </Box>
                        <Box sx={{ textAlign: 'right', flexShrink: 0 }}>
                          <Typography
                            variant="subtitle2"
                            sx={{ fontWeight: 700, fontFamily: 'monospace', color: isNetPos ? sneatTokens.success.main : sneatTokens.error.main }}
                          >
                            {formatPortfolioCurrency(netPl, true)}
                          </Typography>
                          <Typography
                            variant="caption"
                            sx={{ fontWeight: 700, fontFamily: 'monospace', color: isNetPos ? sneatTokens.success.main : sneatTokens.error.main }}
                          >
                            {formatPortfolioPct(netPlPct, true)}
                          </Typography>
                        </Box>
                      </Box>

                      <Divider sx={{ my: 1.25 }} />

                      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 1 }}>
                        <Box>
                          <Typography variant="caption" color="text.secondary" display="block">Qty</Typography>
                          <Typography variant="body2" sx={{ fontWeight: 600, fontFamily: 'monospace' }}>{absQty.toLocaleString('en-US')}</Typography>
                        </Box>
                        <Box>
                          <Typography variant="caption" color="text.secondary" display="block">Buy / Live</Typography>
                          <Typography variant="body2" sx={{ fontWeight: 600, fontFamily: 'monospace', fontSize: '0.78rem' }}>
                            {formatPortfolioPrice(pos.bought_price, 3)} / {formatPortfolioPrice(pos.current_price, 3)}
                          </Typography>
                        </Box>
                        <Box sx={{ textAlign: 'right' }}>
                          <Typography variant="caption" color="text.secondary" display="block">Mkt Val ({allocPct.toFixed(1)}%)</Typography>
                          <Typography variant="body2" sx={{ fontWeight: 600, fontFamily: 'monospace' }}>{formatPortfolioCurrency(marketValue)}</Typography>
                        </Box>
                      </Box>

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mt: 0.75 }}>
                        <Typography variant="caption" sx={{ fontFamily: 'monospace', color: isValidNumber(pos.take_profit_price) && Number(pos.take_profit_price) > 0 ? sneatTokens.success.main : 'text.secondary', fontWeight: 600 }}>
                          TP1: {isValidNumber(pos.take_profit_price) && Number(pos.take_profit_price) > 0 ? formatPortfolioPrice(pos.take_profit_price, 3) : '—'}
                          {(isValidNumber(pos.take_profit_price) && Number(pos.take_profit_price) > 0 && pos.tp1_hit === true) ? ' (HIT)' : ''}
                        </Typography>
                        <Typography variant="caption" sx={{ fontFamily: 'monospace', color: isValidNumber(pos.stop_loss_price) && Number(pos.stop_loss_price) > 0 ? sneatTokens.error.main : 'text.secondary' }}>
                          SL: {isValidNumber(pos.stop_loss_price) && Number(pos.stop_loss_price) > 0 ? formatPortfolioPrice(pos.stop_loss_price, 3) : '—'}
                        </Typography>
                      </Box>

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', mt: 1, fontSize: '0.75rem' }}>
                        <Typography variant="caption" sx={{ color: todayPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main, fontWeight: 600 }}>
                          Today: {formatPortfolioCurrency(todayPl, true)}
                        </Typography>
                        <Typography variant="caption" color="text.secondary">
                          Est. Fees: {formatPortfolioCurrency(estFees)}
                        </Typography>
                      </Box>
                    </CardContent>
                  </Card>
                );
              })
            )}
          </Box>
        </>
      )}

      {/* TAB 2: Closed Today (Broker Snapshot) */}
      {activeTab === 'closed_today' && (
        <Paper
          elevation={0}
          sx={{
            borderRadius: 2.5,
            border: '1px solid',
            borderColor: 'divider',
            overflow: 'hidden',
          }}
        >
          <Box sx={{ p: 2.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
              <TodayIcon sx={{ color: sneatTokens.info.main }} />
              <Box>
                <Typography variant="h6" sx={{ fontWeight: 700, fontSize: '1.02rem', lineHeight: 1.2 }}>
                  Closed Today (Broker Snapshot)
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                  Positions showing 0 active shares in OpenD today with intraday broker P&amp;L.
                </Typography>
              </Box>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Chip
                size="small"
                label={`Broker P&L Today: ${formatPortfolioCurrency(todayBrokerPl, true)}`}
                sx={{
                  fontWeight: 700,
                  bgcolor: todayBrokerPl >= 0 ? sneatTokens.success.soft : sneatTokens.error.soft,
                  color: todayBrokerPl >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                }}
              />
              <Button
                size="small"
                variant="outlined"
                startIcon={<DownloadIcon fontSize="small" />}
                onClick={handleExportClosedTodayCsv}
                disabled={closedTodayPositions.length === 0}
                data-testid="closed-today-export-csv-btn"
                sx={{ textTransform: 'none', borderRadius: 2 }}
              >
                Export CSV
              </Button>
            </Box>
          </Box>

          {closedTodayPositions.length === 0 ? (
            <Box sx={{ p: 5, textAlign: 'center', borderTop: '1px solid', borderColor: 'divider' }}>
              <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                No positions closed today
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mt: 0.5 }}>
                Broker closed-today rows appear here once a position reaches zero shares during the current session.
              </Typography>
            </Box>
          ) : (
            <TableContainer sx={{ maxHeight: 440 }}>
              <Table size="small" stickyHeader data-testid="closed-today-table">
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ fontWeight: 700 }}>Symbol</TableCell>
                    <TableCell sx={{ fontWeight: 700 }}>Company</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>Cost Price ($)</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>Last Price ($)</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>Realized P&amp;L ($)</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>Today P&amp;L ($)</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700 }}>Return (%)</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {closedTodayPositions.map((p, idx) => {
                    const plVal = safeNumber(p.pl_val, 0);
                    const todayVal = safeNumber(p.today_pl_val, 0);
                    const plRatio = safeNumber(p.pl_ratio, 0);
                    return (
                      <TableRow key={p.position_id || `${p.symbol}-${idx}`} hover>
                        <TableCell sx={{ fontFamily: 'monospace', fontWeight: 700 }}>{p.symbol}</TableCell>
                        <TableCell>{p.stock_name || p.symbol}</TableCell>
                        <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{formatPortfolioPrice(p.cost_price, 3)}</TableCell>
                        <TableCell align="right" sx={{ fontFamily: 'monospace' }}>{formatPortfolioPrice(p.nominal_price, 3)}</TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontFamily: 'monospace',
                            fontWeight: 700,
                            color: plVal >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                          }}
                        >
                          {formatPortfolioCurrency(plVal, true)}
                        </TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontFamily: 'monospace',
                            fontWeight: 600,
                            color: todayVal >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                          }}
                        >
                          {formatPortfolioCurrency(todayVal, true)}
                        </TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontFamily: 'monospace',
                            fontWeight: 600,
                            color: plRatio >= 0 ? sneatTokens.success.main : sneatTokens.error.main,
                          }}
                        >
                          {formatPortfolioPct(plRatio, true)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </Paper>
      )}

      {/* TAB 3: Closed Trades History Section (Option D) */}
      {activeTab === 'closed_trades' && (
        <>
          {/* Filter and Search Bar (matches Active Holdings layout) */}
          <Paper
            sx={{
              p: 2,
              mb: 2.5,
              border: '1px solid',
              borderColor: 'divider',
              borderRadius: 2.5,
              display: 'flex',
              flexDirection: { xs: 'column', md: 'row' },
              alignItems: { xs: 'stretch', md: 'center' },
              justifyContent: 'space-between',
              gap: 1.5,
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flex: 1 }}>
              <TextField
                size="small"
                placeholder="Search symbol..."
                value={closedTradesSearch}
                onChange={(e) => {
                  setClosedTradesSearch(e.target.value);
                  setClosedTradesPage(0);
                }}
                sx={{ width: { xs: '100%', md: 320 } }}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 20, color: 'text.secondary' }} />
                    </InputAdornment>
                  ),
                }}
              />
              {(closedTradesSearch.trim().length > 0 || closedTradesResult !== 'all') && (
                <Button
                  size="small"
                  color="inherit"
                  startIcon={<ClearIcon fontSize="small" />}
                  onClick={() => {
                    setClosedTradesSearch('');
                    setClosedTradesResult('all');
                    setClosedTradesPage(0);
                  }}
                  sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}
                >
                  Clear
                </Button>
              )}
            </Box>

            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <SegmentedTabs
                ariaLabel="Closed trades result filter"
                value={closedTradesResult}
                size="sm"
                onChange={(val) => {
                  setClosedTradesResult(val);
                  setClosedTradesPage(0);
                }}
                options={[
                  { value: 'all', label: 'All', color: 'primary' },
                  { value: 'win', label: 'Wins', color: 'success' },
                  { value: 'loss', label: 'Losses', color: 'error' },
                ]}
              />
              <Button
                size="small"
                variant="outlined"
                startIcon={<DownloadIcon fontSize="small" />}
                onClick={handleExportClosedTradesCsv}
                disabled={closedTrades.length === 0}
                data-testid="portfolio-export-csv-btn"
                sx={{ borderRadius: 2, textTransform: 'none' }}
              >
                Export CSV
              </Button>
              <Button
                size="small"
                variant="outlined"
                startIcon={<RefreshIcon fontSize="small" />}
                onClick={() => fetchClosedTrades(closedTradesPage, closedTradesRowsPerPage, closedTradesSearch, closedTradesResult)}
                sx={{ borderRadius: 2, textTransform: 'none' }}
              >
                Refresh
              </Button>
            </Box>
          </Paper>

          <Paper
            elevation={0}
            sx={{
              borderRadius: 2.5,
              border: '1px solid',
              borderColor: 'divider',
              overflow: 'hidden',
            }}
          >
            <Box sx={{ p: 2.5, pb: 1.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
                <Box
                  sx={{
                    width: 36,
                    height: 36,
                    borderRadius: 2,
                    bgcolor: sneatTokens.primary.soft,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: sneatTokens.primary.main,
                  }}
                >
                  <HistoryIcon />
                </Box>
                <Box>
                  <Typography variant="h6" sx={{ fontWeight: 700, fontSize: '1.05rem', lineHeight: 1.2 }}>
                    Closed Trades History (Round-Trip Completed)
                  </Typography>
                  <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                    Historical audit log of completed round-trip trades with FIFO realized P&amp;L (Gross &amp; Net)
                  </Typography>
                </Box>
                <Chip
                  label={`${closedTradesTotal} Trades`}
                  size="small"
                  sx={{ fontWeight: 700, bgcolor: sneatTokens.primary.soft, color: sneatTokens.primary.main }}
                />
              </Box>
            </Box>

          {/* Summary Strip */}
          <Box
            data-testid="closed-trades-summary-strip"
            sx={{
              px: 2.5,
              pb: 2,
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              flexWrap: 'wrap',
            }}
          >
            <Chip size="small" variant="outlined" label={`Gross: ${formatPortfolioCurrency(totalGrossRealizedPl, true)}`} sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }} />
            <Chip size="small" variant="outlined" label={`Fees: -${formatPortfolioCurrency(totalRealizedFees)}`} sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }} />
            <Chip
              size="small"
              label={`Net: ${formatPortfolioCurrency(totalNetRealizedPl, true)} (${formatPortfolioPct(totalNetRealizedPlPct, true)})`}
              sx={{
                fontWeight: 700,
                fontVariantNumeric: 'tabular-nums',
                bgcolor: isPositiveRealizedNet ? sneatTokens.success.soft : sneatTokens.error.soft,
                color: isPositiveRealizedNet ? sneatTokens.success.main : sneatTokens.error.main,
              }}
            />
            <Chip size="small" variant="outlined" label={`Fee Drag: ${realizedFeeDragPct.toFixed(2)}%`} sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }} />
          </Box>

          {closedTradesError && (
            <Alert severity="error" sx={{ mx: 2.5, mb: 2 }}>
              {closedTradesError}
            </Alert>
          )}

          {closedTradesLoading && closedTrades.length === 0 ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', py: 5 }}>
              <CircularProgress size={32} />
            </Box>
          ) : closedTrades.length > 0 ? (
            <>
              <TableContainer sx={{ maxHeight: 460 }}>
                <Table
                  size="small"
                  stickyHeader
                  sx={{
                    '& th, & td': { px: 0.65, py: 0.85, fontSize: '0.73rem' },
                    '& th': { fontSize: '0.64rem', lineHeight: 1.2, whiteSpace: 'normal' },
                    '& th:first-child, & td:first-child': { pl: 2 },
                    '& th:last-child, & td:last-child': { pr: 2 },
                  }}
                >
                  <TableHead>
                    <TableRow>
                      <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>SYMBOL</TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>QTY</TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>
                        <Box component="span" sx={{ display: 'block' }}>BUY PRICE</Box>
                        <Box component="span" sx={{ display: 'block', fontSize: '0.58rem', color: 'text.disabled', fontWeight: 600 }}>/ BUY MKT PRICE (SNAPSHOT)</Box>
                      </TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>
                        <Box component="span" sx={{ display: 'block' }}>SELL PRICE</Box>
                        <Box component="span" sx={{ display: 'block', fontSize: '0.58rem', color: 'text.disabled', fontWeight: 600 }}>/ SELL MKT PRICE (SNAPSHOT)</Box>
                      </TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>GROSS P&amp;L ($)</TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>FEES ($)</TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700 }}>NET P&amp;L ($ / %)</TableCell>
                      <TableCell sx={{ fontWeight: 700 }}>
                        <Box component="span" sx={{ display: 'block' }}>EXIT DATE</Box>
                        <Box component="span" sx={{ display: 'block', fontSize: '0.58rem', color: 'text.disabled', fontWeight: 600 }}>/ HOLD DURATION</Box>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700 }}>ACTION THESIS</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {closedTrades.map((trade, tIdx) => {
                      const grossPnl = safeNumber(trade.realized_pnl_usd, 0);
                      const feesUsd = safeNumber(trade.fees_usd, 0);
                      const netPnl = isValidNumber(trade.net_realized_pnl_usd)
                        ? safeNumber(trade.net_realized_pnl_usd, 0)
                        : Number((grossPnl - feesUsd).toFixed(2));
                      const netPct = isValidNumber(trade.net_realized_pnl_pct)
                        ? safeNumber(trade.net_realized_pnl_pct, 0)
                        : safeNumber(trade.realized_pnl_pct, 0);
                      const isGrossGain = grossPnl >= 0;
                      const isNetGain = netPnl >= 0;
                      return (
                        <TableRow key={trade.id || tIdx} hover>
                          <TableCell sx={{ fontWeight: 700, fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                            {trade.symbol}
                          </TableCell>
                          <TableCell align="right" sx={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
                            {safeNumber(trade.quantity, 0).toLocaleString('en-US')}
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                            <Tooltip title="Fill price / Market snapshot price at buy" arrow>
                              <Box component="span">
                                <Box component="span" sx={{ fontWeight: 600 }}>
                                  {isValidNumber(trade.buy_price) ? formatPortfolioCurrency(trade.buy_price) : '-'}
                                </Box>
                                <Box component="span" sx={{ color: 'text.disabled', mx: 0.4 }}>/</Box>
                                <Box component="span" sx={{ color: 'text.secondary', fontSize: '0.68rem' }}>
                                  {formatMarketPrice(trade.buy_market_price)}
                                </Box>
                              </Box>
                            </Tooltip>
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                            <Tooltip title="Fill price / Market snapshot price at sell" arrow>
                              <Box component="span">
                                <Box component="span" sx={{ fontWeight: 600 }}>
                                  {isValidNumber(trade.sell_price) ? formatPortfolioCurrency(trade.sell_price) : '-'}
                                </Box>
                                <Box component="span" sx={{ color: 'text.disabled', mx: 0.4 }}>/</Box>
                                <Box component="span" sx={{ color: 'text.secondary', fontSize: '0.68rem' }}>
                                  {formatMarketPrice(trade.sell_market_price)}
                                </Box>
                              </Box>
                            </Tooltip>
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap', color: isGrossGain ? sneatTokens.success.main : sneatTokens.error.main }}>
                            {formatPortfolioCurrency(grossPnl, true)}
                          </TableCell>
                          <TableCell align="right" sx={{ fontFamily: 'monospace', color: 'text.secondary', whiteSpace: 'nowrap' }}>
                            -{formatPortfolioCurrency(feesUsd)}
                          </TableCell>
                          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
                              <Chip
                                label={formatPortfolioCurrency(netPnl, true)}
                                size="small"
                                sx={{
                                  fontWeight: 700,
                                  fontSize: '0.72rem',
                                  height: 21,
                                  fontVariantNumeric: 'tabular-nums',
                                  bgcolor: isNetGain ? sneatTokens.success.soft : sneatTokens.error.soft,
                                  color: isNetGain ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              />
                              <Typography
                                variant="caption"
                                sx={{
                                  fontWeight: 700,
                                  fontSize: '0.72rem',
                                  fontVariantNumeric: 'tabular-nums',
                                  color: isNetGain ? sneatTokens.success.main : sneatTokens.error.main,
                                }}
                              >
                                {formatPortfolioPct(netPct, true)}
                              </Typography>
                            </Box>
                          </TableCell>
                          <TableCell sx={{ fontSize: '0.72rem', color: 'text.secondary', whiteSpace: 'nowrap' }}>
                            <Box component="span">{formatDateTime(trade.exit_date)}</Box>
                            <Box component="span" sx={{ color: 'text.disabled', mx: 0.5 }}>/</Box>
                            <Box component="span" sx={{ fontWeight: 600, color: 'text.primary' }}>{trade.hold_duration || '-'}</Box>
                          </TableCell>
                          <TableCell sx={{ maxWidth: 230 }}>
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                              <Tooltip title={trade.thesis || 'Closed Trade'}>
                                <Typography
                                  variant="body2"
                                  sx={{
                                    fontSize: '0.75rem',
                                    fontWeight: 500,
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                    whiteSpace: 'nowrap',
                                    maxWidth: 190,
                                    color: 'text.primary',
                                  }}
                                >
                                  {trade.thesis || 'Closed Trade'}
                                </Typography>
                              </Tooltip>
                              <Tooltip title="View full deliberation details">
                                <IconButton
                                  size="small"
                                  onClick={() => setThesisModalTrade(trade)}
                                  sx={{ p: 0.25, color: sneatTokens.primary.main }}
                                >
                                  <InfoOutlinedIcon sx={{ fontSize: 16 }} />
                                </IconButton>
                              </Tooltip>
                            </Box>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
              <TablePagination
                rowsPerPageOptions={[5, 10, 25, 50]}
                component="div"
                count={closedTradesTotal}
                rowsPerPage={closedTradesRowsPerPage}
                page={closedTradesPage}
                showFirstButton
                showLastButton
                onPageChange={(_, newPage) => {
                  setClosedTradesPage(newPage);
                }}
                onRowsPerPageChange={(event) => {
                  const newLimit = parseInt(event.target.value, 10);
                  setClosedTradesRowsPerPage(newLimit);
                  setClosedTradesPage(0);
                }}
                labelRowsPerPage="Rows per page:"
                labelDisplayedRows={({ from, to, count }) => `${from}–${to} of ${count !== -1 ? count : `more than ${to}`}`}
                sx={{
                  borderTop: '1px solid',
                  borderColor: 'divider',
                  '& .MuiTablePagination-toolbar': {
                    flexWrap: { xs: 'wrap', sm: 'nowrap' },
                    justifyContent: { xs: 'center', sm: 'flex-end' },
                    px: { xs: 1, sm: 2 },
                    py: { xs: 1, sm: 0 },
                    gap: { xs: 0.5, sm: 0 },
                  },
                  '& .MuiTablePagination-spacer': {
                    display: { xs: 'none', sm: 'block' },
                  },
                  '& .MuiTablePagination-actions': {
                    ml: { xs: 0, sm: 2 },
                  },
                }}
              />
            </>
          ) : (
            <Box sx={{ p: 4, textAlign: 'center', borderTop: '1px solid', borderColor: 'divider' }}>
              <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                No closed round-trip trades found matching current criteria.
              </Typography>
            </Box>
          )}
        </Paper>
        </>
      )}

      {/* Closed Trade Thesis Modal Dialog */}
      <Dialog
        open={Boolean(thesisModalTrade)}
        onClose={() => setThesisModalTrade(null)}
        maxWidth="sm"
        fullWidth
        PaperProps={{ sx: { borderRadius: 3, p: 1 } }}
      >
        <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pb: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <HistoryIcon sx={{ color: sneatTokens.primary.main }} />
            <Typography variant="h6" sx={{ fontWeight: 700, fontSize: '1.05rem' }}>
              Trade Audit &amp; Rationale: {thesisModalTrade?.symbol}
            </Typography>
            {thesisModalTrade && (
              <Chip
                label={(thesisModalTrade.side || 'LONG').toUpperCase()}
                size="small"
                color={(thesisModalTrade.side || 'LONG').toUpperCase() === 'SHORT' ? 'warning' : 'info'}
                sx={{ fontWeight: 700, fontSize: '0.72rem', height: 22 }}
              />
            )}
          </Box>
          <IconButton size="small" onClick={() => setThesisModalTrade(null)}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent dividers sx={{ py: 2 }}>
          {thesisModalTrade && (
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {/* Executive Summary & Trade Rationale */}
              <Box sx={{ p: 2, borderRadius: '0 8px 8px 0', bgcolor: 'action.hover', borderLeft: '4px solid', borderLeftColor: sneatTokens.primary.main }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.75, flexWrap: 'wrap', gap: 0.5 }}>
                  <Typography variant="caption" sx={{ color: sneatTokens.primary.main, fontWeight: 700, letterSpacing: 0.5 }}>
                    EXECUTIVE SUMMARY &amp; TRADE RATIONALE
                  </Typography>
                  <Chip
                    label={thesisModalTrade.thesis || 'Position Closed'}
                    size="small"
                    color="primary"
                    variant="outlined"
                    sx={{ fontWeight: 600, fontSize: '0.72rem' }}
                  />
                </Box>
                <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.primary', lineHeight: 1.6, fontSize: '0.92rem' }}>
                  {thesisModalTrade.trade_rationale || thesisModalTrade.thesis_detail?.trade_rationale || thesisModalTrade.thesis_detail?.haziq?.trade_rationale || thesisModalTrade.thesis || 'Position Closed'}
                </Typography>
              </Box>

              <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 1.5, bgcolor: 'background.paper', p: 1.5, borderRadius: 2, border: '1px solid', borderColor: 'divider' }}>
                {(() => {
                  const isShortTrade = (thesisModalTrade.side || 'LONG').toUpperCase() === 'SHORT';
                  const entryPrice = isShortTrade ? thesisModalTrade.sell_price : thesisModalTrade.buy_price;
                  const entryMarketPrice = isShortTrade ? thesisModalTrade.sell_market_price : thesisModalTrade.buy_market_price;
                  const exitPrice = isShortTrade ? thesisModalTrade.buy_price : thesisModalTrade.sell_price;
                  const exitMarketPrice = isShortTrade ? thesisModalTrade.buy_market_price : thesisModalTrade.sell_market_price;
                  return (
                    <>
                      <div>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>
                          {isShortTrade ? 'Entry Price (Short)' : 'Entry Price (Buy)'}
                        </Typography>
                        <Typography variant="body2" sx={{ fontWeight: 700 }}>
                          {isValidNumber(entryPrice) ? formatPortfolioCurrency(entryPrice) : 'N/A'}
                        </Typography>
                      </div>
                      <div>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Entry Market Price (Snapshot)</Typography>
                        <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.secondary' }}>
                          {formatMarketPrice(entryMarketPrice)}
                        </Typography>
                      </div>
                      <div>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>
                          {isShortTrade ? 'Exit Price (Cover)' : 'Exit Price (Sell)'}
                        </Typography>
                        <Typography variant="body2" sx={{ fontWeight: 700 }}>
                          {isValidNumber(exitPrice) ? formatPortfolioCurrency(exitPrice) : 'N/A'}
                        </Typography>
                      </div>
                      <div>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Exit Market Price (Snapshot)</Typography>
                        <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.secondary' }}>
                          {formatMarketPrice(exitMarketPrice)}
                        </Typography>
                      </div>
                    </>
                  );
                })()}
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Quantity</Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700 }}>
                    {safeNumber(thesisModalTrade.quantity, 0).toLocaleString('en-US')} shares
                  </Typography>
                </div>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Gross Realized P&amp;L</Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700, color: safeNumber(thesisModalTrade.realized_pnl_usd, 0) >= 0 ? sneatTokens.success.main : sneatTokens.error.main }}>
                    {formatPortfolioCurrency(thesisModalTrade.realized_pnl_usd, true)} ({formatPortfolioPct(thesisModalTrade.realized_pnl_pct, true)})
                  </Typography>
                </div>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Trading Fees</Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.secondary' }}>
                    -{formatPortfolioCurrency(thesisModalTrade.fees_usd)}
                  </Typography>
                </div>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block' }}>Net Realized P&amp;L</Typography>
                  {(() => {
                    const modalNet = isValidNumber(thesisModalTrade.net_realized_pnl_usd)
                      ? safeNumber(thesisModalTrade.net_realized_pnl_usd, 0)
                      : Number((safeNumber(thesisModalTrade.realized_pnl_usd, 0) - safeNumber(thesisModalTrade.fees_usd, 0)).toFixed(2));
                    const modalNetPct = isValidNumber(thesisModalTrade.net_realized_pnl_pct)
                      ? safeNumber(thesisModalTrade.net_realized_pnl_pct, 0)
                      : safeNumber(thesisModalTrade.realized_pnl_pct, 0);
                    return (
                      <Typography variant="body2" sx={{ fontWeight: 700, color: modalNet >= 0 ? sneatTokens.success.main : sneatTokens.error.main }}>
                        {formatPortfolioCurrency(modalNet, true)} ({formatPortfolioPct(modalNetPct, true)})
                      </Typography>
                    );
                  })()}
                </div>
              </Box>

              {/* Technical Diagnostics (Collapsible Accordion) */}
              <Accordion sx={{ bgcolor: 'transparent', boxShadow: 'none', border: '1px solid', borderColor: 'divider', borderRadius: '8px !important', '&:before': { display: 'none' } }}>
                <AccordionSummary expandIcon={<ExpandMoreIcon />}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <Typography variant="subtitle2" sx={{ fontWeight: 700, color: 'text.secondary' }}>
                      Technical Diagnostics (Multi-Agent Audit)
                    </Typography>
                    <Chip label="Audit Details" size="small" sx={{ fontSize: '0.68rem', height: 20 }} />
                  </Box>
                </AccordionSummary>
                <AccordionDetails sx={{ px: 1.5, pb: 1.5, pt: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
                  {thesisModalTrade.thesis_detail?.haziq && Object.keys(thesisModalTrade.thesis_detail.haziq).length > 0 && (
                    <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 2 }}>
                      <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.primary.main, mb: 0.5 }}>
                        L2 Haziq Strategy Synthesis
                      </Typography>
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', mb: 0.5 }}>
                        Composite Score: <strong>{(thesisModalTrade.thesis_detail.haziq.composite_score ?? thesisModalTrade.thesis_detail.haziq.s_total) != null ? safeNumber(thesisModalTrade.thesis_detail.haziq.composite_score ?? thesisModalTrade.thesis_detail.haziq.s_total, 0).toFixed(1) : 'N/A'}</strong> | Mode: <strong>{thesisModalTrade.thesis_detail.haziq.trading_mode || 'DAY'}</strong>
                      </Typography>
                      {(thesisModalTrade.thesis_detail.haziq.rationale || thesisModalTrade.thesis_detail.haziq.thesis) && (
                        <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', fontStyle: 'italic', mt: 0.5 }}>
                          &ldquo;{thesisModalTrade.thesis_detail.haziq.rationale || thesisModalTrade.thesis_detail.haziq.thesis}&rdquo;
                        </Typography>
                      )}
                    </Box>
                  )}

                  <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, fontSize: '0.75rem', color: 'text.secondary', p: 1.25, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                    <div>Entry Order: <code style={{ fontFamily: 'monospace' }}>{thesisModalTrade.entry_order_id}</code></div>
                    <div>Exit Order: <code style={{ fontFamily: 'monospace' }}>{thesisModalTrade.exit_order_id}</code></div>
                    <div>Holding Duration: <strong>{thesisModalTrade.hold_duration || '-'}</strong></div>
                    <div>Entry Date: {formatDateTime(thesisModalTrade.entry_date)}</div>
                    <div>Exit Date: {formatDateTime(thesisModalTrade.exit_date)}</div>
                  </Box>
                </AccordionDetails>
              </Accordion>
            </Box>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 2.5, py: 1.5 }}>
          <Button onClick={() => setThesisModalTrade(null)} variant="contained" size="small" sx={{ textTransform: 'none', fontWeight: 600 }}>
            Close
          </Button>
        </DialogActions>
      </Dialog>

      {/* Drill-down Dialog for Linked Agent Orders (HOM-396) */}
      <Dialog
        open={Boolean(selectedPosition)}
        onClose={handleCloseDrillDown}
        maxWidth="md"
        fullWidth
        data-testid="drilldown-dialog"
        PaperProps={{
          sx: {
            borderRadius: 3,
            p: 1,
          },
        }}
      >
        <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pb: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
            <Box
              sx={{
                width: 38,
                height: 38,
                borderRadius: '8px',
                backgroundColor: sneatTokens.primary.soft,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: sneatTokens.primary.main,
              }}
            >
              <ReceiptLongIcon sx={{ fontSize: 22 }} />
            </Box>
            <Box>
              <Typography variant="h6" sx={{ fontWeight: 700, lineHeight: 1.2 }}>
                Agent Orders Breakdown: {selectedPosition?.symbol}
              </Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                {selectedPosition?.stock_name} • Current Units: {safeNumber(selectedPosition?.qty, 0).toLocaleString('en-US')}
              </Typography>
            </Box>
          </Box>
          <IconButton onClick={handleCloseDrillDown} size="small" data-testid="drilldown-close-btn">
            <CloseIcon fontSize="small" />
          </IconButton>
        </DialogTitle>

        <DialogContent dividers sx={{ pt: 2 }}>
          {/* Summary KPIs */}
          <Box sx={{ display: 'flex', gap: 2, mb: 2.5, flexWrap: 'wrap' }}>
            <Paper variant="outlined" sx={{ p: 1.5, flex: 1, minWidth: 140, borderRadius: 2 }}>
              <Typography variant="caption" color="text.secondary">Total Linked Orders</Typography>
              <Typography variant="h6" sx={{ fontWeight: 700 }} data-testid="drilldown-order-count">
                {drillDownOrders ? drillDownOrders.length : 0}
              </Typography>
            </Paper>
            <Paper variant="outlined" sx={{ p: 1.5, flex: 1, minWidth: 140, borderRadius: 2 }}>
              <Typography variant="caption" color="text.secondary">Holding Units</Typography>
              <Typography variant="h6" sx={{ fontWeight: 700 }}>
                {safeNumber(selectedPosition?.qty, 0).toLocaleString('en-US')}
              </Typography>
            </Paper>
            <Paper variant="outlined" sx={{ p: 1.5, flex: 1, minWidth: 140, borderRadius: 2 }}>
              <Typography variant="caption" color="text.secondary">Avg Buy Price</Typography>
              <Typography variant="h6" sx={{ fontWeight: 700 }}>
                {formatPortfolioPrice(selectedPosition?.bought_price, 3)}
              </Typography>
            </Paper>
          </Box>

          {drillDownLoading ? (
            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', py: 6, gap: 1.5 }}>
              <CircularProgress size={36} />
              <Typography variant="body2" color="text.secondary">Loading linked agent orders...</Typography>
            </Box>
          ) : drillDownError ? (
            <Alert severity="error" sx={{ my: 2 }}>{drillDownError}</Alert>
          ) : drillDownOrders.length === 0 ? (
            <Box sx={{ textAlign: 'center', py: 5 }}>
              <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                No agent orders recorded for {selectedPosition?.symbol}
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>
                Position may have originated from direct broker imports or manual reconciliation.
              </Typography>
            </Box>
          ) : (
            <TableContainer component={Paper} variant="outlined" sx={{ borderRadius: 2, maxHeight: 380 }}>
              <Table size="small" stickyHeader data-testid="drilldown-orders-table">
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Timestamp</TableCell>
                    <TableCell sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Side</TableCell>
                    <TableCell sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Status</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Qty</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Exec / Order Price ($)</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Market Price (Snapshot) ($)</TableCell>
                    <TableCell sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Cycle ID</TableCell>
                    <TableCell sx={{ fontWeight: 700, fontSize: '0.78rem' }}>Client Order ID</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {drillDownOrders.map((ord) => {
                    const side = (ord.side || ord.order_side || '').toUpperCase();
                    const isBuy = side === 'BUY';
                    const statusStr = (ord.status || '').toUpperCase();
                    const isFilled = statusStr === 'FILLED';
                    return (
                      <TableRow key={ord.id || ord.client_order_id || ord.order_id} hover>
                        <TableCell sx={{ fontFamily: 'monospace', fontSize: '0.75rem', whiteSpace: 'nowrap' }}>
                          {ord.timestamp || ord.created_at || '-'}
                        </TableCell>
                        <TableCell>
                          <Chip
                            size="small"
                            label={side || 'N/A'}
                            color={isBuy ? 'success' : 'error'}
                            sx={{ fontWeight: 700, fontSize: '0.7rem', height: 20 }}
                          />
                        </TableCell>
                        <TableCell>
                          <Chip
                            size="small"
                            label={statusStr || 'UNKNOWN'}
                            variant={isFilled ? 'filled' : 'outlined'}
                            color={isFilled ? 'primary' : 'default'}
                            sx={{ fontWeight: 600, fontSize: '0.7rem', height: 20 }}
                          />
                        </TableCell>
                        <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                          {safeNumber(ord.quantity, 0).toLocaleString('en-US')}
                        </TableCell>
                        <TableCell align="right" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>
                          {formatPortfolioCurrency(ord.executed_price ?? ord.price ?? ord.entry_price ?? 0)}
                        </TableCell>
                        <TableCell align="right" sx={{ fontFamily: 'monospace', color: 'text.secondary' }}>
                          {formatMarketPrice(ord.market_price)}
                        </TableCell>
                        <TableCell sx={{ fontFamily: 'monospace', fontSize: '0.72rem', color: 'text.secondary' }}>
                          {ord.cycle_id || '-'}
                        </TableCell>
                        <TableCell sx={{ fontFamily: 'monospace', fontSize: '0.72rem', color: 'text.secondary' }}>
                          {ord.client_order_id || ord.order_id || '-'}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </DialogContent>

        <DialogActions sx={{ px: 3, py: 1.5 }}>
          <Button onClick={handleCloseDrillDown} variant="contained" size="small" sx={{ textTransform: 'none', fontWeight: 600 }}>
            Close
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
