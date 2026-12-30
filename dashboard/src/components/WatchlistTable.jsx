import React, { useState, useMemo } from 'react';
import {
  Card,
  CardContent,
  Typography,
  Box,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
  Chip,
  Paper,
  Tabs,
  Tab,
  Tooltip,
  TextField,
  InputAdornment,
  IconButton,
  Button,
  LinearProgress,
  useTheme,
} from '@mui/material';
import ViewListIcon from '@mui/icons-material/ViewList';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import SwapHorizIcon from '@mui/icons-material/SwapHoriz';
import TuneIcon from '@mui/icons-material/Tune';
import SearchIcon from '@mui/icons-material/Search';
import ClearIcon from '@mui/icons-material/Clear';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import BusinessIcon from '@mui/icons-material/Business';
import { getMoomooTokens } from '../theme';
import { KlineDrawer } from './KlineDrawer';
import { CompanyInfoDrawer } from './CompanyInfoDrawer';
import {
  formatAdv,
  formatExchangeLabel,
  filterWatchlistItems,
  sortWatchlistItems,
  toFiniteNumber,
  isNear52WeekHigh,
} from '../utils/l0Helpers';

const SORT_COLUMNS = [
  { key: 'symbol', label: 'Symbol', align: 'left', sticky: true },
  { key: null, label: 'Company Name', align: 'left' },
  { key: 'lane', label: 'Lane', align: 'center' },
  { key: 'lane_score', label: 'Score', align: 'right' },
  { key: 'price', label: 'Price', align: 'right' },
  { key: 'change_pct', label: 'Change %', align: 'right' },
  { key: 'adv_20', label: 'ADV 20', align: 'right', tooltip: '20-Day Average Daily Volume' },
  { key: 'rs_spy', label: 'RS/SPY', align: 'right', tooltip: 'Relative Strength vs SPY (change% − SPY change%; > 0.0 = Outperforming Market)' },
  { key: 'rvol_15m', label: 'RVOL', align: 'right', tooltip: '15-Minute Relative Volume (> 1.0x = Unusual Volume)' },
  { key: 'dist_52w_high', label: '52W Dist', align: 'right', tooltip: 'Percentage distance from 52-Week High' },
];

function renderSetupTooltipContent(setupMetrics) {
  if (!setupMetrics || typeof setupMetrics !== 'object') return null;
  const parts = [];
  const dist = toFiniteNumber(setupMetrics.dist_to_52w_high_pct);
  const bb = toFiniteNumber(setupMetrics.bb_width);
  const atr = toFiniteNumber(setupMetrics.atr_14_pct);
  const dryVol = toFiniteNumber(setupMetrics.dry_volume_ratio);
  if (dist !== null) {
    parts.push(`52W Dist: ${dist.toFixed(2)}%`);
  }
  if (bb !== null) {
    parts.push(`BB Width: ${bb.toFixed(3)}`);
  }
  if (atr !== null) {
    parts.push(`ATR14: ${(atr * 100).toFixed(2)}%`);
  }
  if (dryVol !== null) {
    parts.push(`Dry Vol Ratio: ${dryVol.toFixed(2)}x`);
  }
  if (parts.length === 0) return null;
  return parts.join(' • ');
}

export function WatchlistTable({
  dataPayload,
  laneFilter: controlledLaneFilter,
  onLaneFilterChange,
  tradingMode = null,
}) {
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);
  const [internalLaneFilter, setInternalLaneFilter] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const [sortKey, setSortKey] = useState('lane_score');
  const [sortDir, setSortDir] = useState('desc');
  const [selectedStock, setSelectedStock] = useState(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [infoStock, setInfoStock] = useState(null);
  const [infoDrawerOpen, setInfoDrawerOpen] = useState(false);

  const handleOpenInfo = (e, stock) => {
    e.stopPropagation();
    setInfoStock(stock);
    setInfoDrawerOpen(true);
  };

  const laneFilter = controlledLaneFilter !== undefined ? controlledLaneFilter : internalLaneFilter;
  const setLaneFilter = (nextLane) => {
    if (typeof onLaneFilterChange === 'function') {
      onLaneFilterChange(nextLane);
    } else {
      setInternalLaneFilter(nextLane);
    }
  };

  const handleRowClick = (stock) => {
    setSelectedStock(stock);
    setDrawerOpen(true);
  };

  const handleSort = (colKey) => {
    if (!colKey) return;
    if (sortKey === colKey) {
      setSortDir((prev) => (prev === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortKey(colKey);
      setSortDir(colKey === 'symbol' || colKey === 'lane' ? 'asc' : 'desc');
    }
  };

  const handleClearFilters = () => {
    setSearchQuery('');
    setLaneFilter('ALL');
    setSortKey('lane_score');
    setSortDir('desc');
  };

  const watchlistData = dataPayload?.watchlist || {};
  const rawItems = Array.isArray(watchlistData)
    ? watchlistData
    : (Array.isArray(watchlistData.watchlist) ? watchlistData.watchlist : (watchlistData.items || []));

  const sortedItems = useMemo(() => {
    const filtered = filterWatchlistItems(rawItems, laneFilter, searchQuery);
    return sortWatchlistItems(filtered, sortKey, sortDir);
  }, [rawItems, laneFilter, searchQuery, sortKey, sortDir]);

  const momentumCount = rawItems.filter((i) => String(i?.lane || '').toUpperCase() === 'MOMENTUM').length;
  const setupCount = rawItems.filter((i) => String(i?.lane || '').toUpperCase() === 'SETUP').length;
  const hasActiveFilters = Boolean(searchQuery.trim()) || laneFilter !== 'ALL';

  return (
    <Box id="watchlist" sx={{ width: '100%', mb: 2 }}>
      <Card
        sx={{
          borderRadius: '10px',
          border: (t) => `1px solid ${t.palette.divider}`,
          overflow: 'hidden',
          backgroundColor: 'background.paper',
        }}
      >
        {/* Card Toolbar */}
        <Box
          sx={{
            px: { xs: 1.5, sm: 2.5 },
            py: { xs: 1, sm: 1.25 },
            borderBottom: 1,
            borderColor: 'divider',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 1.5,
            backgroundColor: theme.palette.background.elevated,
          }}
        >
          <Tabs
            value={laneFilter}
            onChange={(e, val) => setLaneFilter(val)}
            variant="scrollable"
            scrollButtons="auto"
            allowScrollButtonsMobile
            textColor="primary"
            indicatorColor="primary"
            sx={{
              minHeight: 40,
              '& .MuiTab-root': {
                minHeight: 40,
                fontWeight: 600,
                fontSize: { xs: '0.8rem', sm: '0.85rem' },
                textTransform: 'none',
                px: { xs: 1.25, sm: 2 },
                borderRadius: '8px',
              },
            }}
          >
            <Tab
              label={`All (${rawItems.length})`}
              value="ALL"
              icon={<ViewListIcon sx={{ fontSize: 17 }} />}
              iconPosition="start"
            />
            <Tab
              label={`Momentum (${momentumCount})`}
              value="MOMENTUM"
              icon={<TrendingUpIcon sx={{ fontSize: 17 }} />}
              iconPosition="start"
            />
            <Tab
              label={`Setup (${setupCount})`}
              value="SETUP"
              icon={<TuneIcon sx={{ fontSize: 17 }} />}
              iconPosition="start"
            />
          </Tabs>

          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexGrow: { xs: 1, md: 0 }, flexWrap: 'wrap' }}>
            <Chip
              size="small"
              icon={<ShowChartIcon sx={{ fontSize: '13px !important' }} />}
              label="Click row for K-line"
              sx={{
                fontWeight: 600,
                fontSize: '0.72rem',
                backgroundColor: tokens.primary.soft,
                color: tokens.primary.main,
                borderRadius: 1.5,
                height: 26,
                display: { xs: 'none', lg: 'inline-flex' },
              }}
            />

            <TextField
              id="input-search-watchlist"
              size="small"
              placeholder="Search symbol, name, exchange, zone..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              InputProps={{
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon sx={{ fontSize: 17, color: 'text.secondary' }} />
                  </InputAdornment>
                ),
                endAdornment: searchQuery ? (
                  <InputAdornment position="end">
                    <IconButton
                      size="small"
                      aria-label="Clear search"
                      onClick={() => setSearchQuery('')}
                      sx={{ p: 0.5 }}
                    >
                      <ClearIcon sx={{ fontSize: 15 }} />
                    </IconButton>
                  </InputAdornment>
                ) : null,
              }}
              sx={{
                width: { xs: '100%', sm: 250 },
                '& .MuiOutlinedInput-root': {
                  borderRadius: '8px',
                  fontSize: '0.82rem',
                  height: 34,
                  backgroundColor: 'background.paper',
                },
              }}
            />

            <Chip
              size="small"
              label={`${sortedItems.length} symbols`}
              sx={{
                fontWeight: 600,
                fontSize: '0.72rem',
                backgroundColor: tokens.primary.soft,
                color: tokens.primary.main,
                borderRadius: 1.5,
                height: 26,
                display: { xs: 'none', sm: 'inline-flex' },
              }}
            />
          </Box>
        </Box>

        {/* Mobile Horizontal Scroll Hint */}
        <Box
          sx={{
            display: { xs: 'flex', md: 'none' },
            alignItems: 'center',
            justifyContent: 'space-between',
            px: 2,
            py: 0.85,
            backgroundColor: tokens.primary.soft,
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
            <SwapHorizIcon sx={{ color: tokens.primary.main, fontSize: 17 }} />
            <Typography variant="caption" sx={{ color: tokens.primary.main, fontWeight: 700, fontSize: '0.72rem' }}>
              Swipe horizontally for full metrics (ADV 20, RS, RVOL, 52W)
            </Typography>
          </Box>
          <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem', fontWeight: 600 }}>
            {sortedItems.length}
          </Typography>
        </Box>

        <CardContent sx={{ p: 0, '&:last-child': { pb: 0 } }}>
          <TableContainer
            component={Paper}
            elevation={0}
            sx={{
              backgroundColor: 'transparent',
              width: '100%',
              maxWidth: '100%',
              overflowX: 'auto',
              WebkitOverflowScrolling: 'touch',
            }}
          >
            <Table size="small" sx={{ minWidth: 700 }}>
              <TableHead>
                <TableRow sx={{ backgroundColor: theme.palette.background.elevated }}>
                  {SORT_COLUMNS.map((col, idx) => {
                    const isActive = Boolean(col.key) && sortKey === col.key;
                    const isLast = idx === SORT_COLUMNS.length - 1;
                    const labelNode = col.tooltip ? (
                      <Tooltip title={col.tooltip} arrow placement="top">
                        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.35 }}>
                          {col.label}
                          <InfoOutlinedIcon sx={{ fontSize: 13, opacity: 0.65 }} />
                        </Box>
                      </Tooltip>
                    ) : col.label;

                    return (
                      <TableCell
                        key={col.label}
                        align={col.align}
                        sortDirection={isActive ? sortDir : false}
                        sx={{
                          whiteSpace: 'nowrap',
                          fontWeight: 700,
                          fontSize: '0.72rem',
                          letterSpacing: '0.04em',
                          textTransform: 'uppercase',
                          color: 'text.secondary',
                          py: 1.1,
                          px: 0.9,
                          ...(col.sticky ? {
                            position: 'sticky',
                            left: 0,
                            zIndex: 3,
                            backgroundColor: theme.palette.background.elevated,
                            boxShadow: theme.palette.mode === 'dark'
                              ? '2px 0 5px -2px rgba(0,0,0,0.5)'
                              : '2px 0 5px -2px rgba(17,24,39,0.12)',
                            pl: 1.75,
                          } : {}),
                          ...(isLast ? { pr: 1.75 } : {}),
                        }}
                      >
                        {col.key ? (
                          <TableSortLabel
                            active={isActive}
                            direction={isActive ? sortDir : 'asc'}
                            onClick={() => handleSort(col.key)}
                            data-testid={`sort-${col.key}`}
                          >
                            {labelNode}
                          </TableSortLabel>
                        ) : (
                          labelNode
                        )}
                      </TableCell>
                    );
                  })}
                </TableRow>
              </TableHead>
              <TableBody>
                {sortedItems.length > 0 ? (
                  sortedItems.map((row, idx) => {
                    const isMomentum = String(row.lane || '').toUpperCase() === 'MOMENTUM';
                    const priceVal = toFiniteNumber(row.price ?? row.last_price);
                    const changeVal = toFiniteNumber(row.change_pct ?? row.change);
                    const isPositive = changeVal !== null && changeVal > 0;
                    const isZero = changeVal === null || changeVal === 0;
                    const advVal = row.adv_20 ?? row.adv20 ?? row.adv;
                    const dist52w = toFiniteNumber(row.setup_metrics?.dist_to_52w_high_pct ?? row.dist_to_52w_high_pct ?? row.dist_52w_high);
                    const near52wHigh = isNear52WeekHigh(dist52w, 5.0);
                    const rsVal = toFiniteNumber(row.rs_spy ?? row.rs_vs_spy ?? row.rs);
                    const rvolVal = toFiniteNumber(row.rvol_15m ?? row.rvol15m ?? row.rvol);
                    const companyName = row.name || row.company || row.symbol;
                    const exchangeLabel = formatExchangeLabel(row.exchange);
                    const setupTooltip = renderSetupTooltipContent(row.setup_metrics);
                    const scoreNum = toFiniteNumber(row.lane_score);
                    const scoreBarPct = scoreNum !== null ? Math.min(100, Math.max(0, scoreNum)) : 0;

                    return (
                      <TableRow
                        key={row.symbol || idx}
                        hover
                        onClick={() => handleRowClick(row)}
                        sx={{
                          cursor: 'pointer',
                          transition: 'background-color 0.15s',
                          '&:hover': {
                            backgroundColor: tokens.primary.soft,
                          },
                          '&:last-child td, &:last-child th': { border: 0 },
                        }}
                      >
                        {/* Sticky Symbol Cell */}
                        <TableCell
                          component="th"
                          scope="row"
                          sx={{
                            position: 'sticky',
                            left: 0,
                            zIndex: 2,
                            backgroundColor: 'background.paper',
                            boxShadow: theme.palette.mode === 'dark'
                              ? '2px 0 5px -2px rgba(0,0,0,0.5)'
                              : '2px 0 5px -2px rgba(17,24,39,0.1)',
                            pl: 1.75,
                            pr: 0.9,
                            py: 1.05,
                          }}
                        >
                          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.35 }}>
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                              <Typography
                                variant="subtitle2"
                                sx={{
                                  fontWeight: 700,
                                  color: tokens.primary.main,
                                  letterSpacing: '0.02em',
                                  fontSize: '0.875rem',
                                }}
                              >
                                {row.symbol}
                              </Typography>
                              {exchangeLabel && (
                                <Chip
                                  size="small"
                                  label={exchangeLabel}
                                  sx={{
                                    height: 17,
                                    fontSize: '0.58rem',
                                    fontWeight: 700,
                                    backgroundColor: tokens.secondary.soft,
                                    color: 'text.secondary',
                                  }}
                                />
                              )}
                              {Boolean(row.symbol && row.symbol.replace(/^US\./, '').length === 5 && (row.symbol.endsWith('Y') || row.symbol.endsWith('F'))) && (
                                <Tooltip title="US Over-The-Counter (OTC) symbol (No Moomoo K-line feed)">
                                  <Chip
                                    size="small"
                                    label="OTC"
                                    sx={{
                                      height: 17,
                                      fontSize: '0.58rem',
                                      fontWeight: 700,
                                      backgroundColor: tokens.info.soft,
                                      color: tokens.info.main,
                                      cursor: 'help',
                                    }}
                                  />
                                </Tooltip>
                              )}
                            </Box>
                            {row.interest_zone && (
                              <Chip
                                size="small"
                                label={row.interest_zone}
                                sx={{
                                  height: 17,
                                  width: 'fit-content',
                                  fontSize: '0.6rem',
                                  fontWeight: 600,
                                  backgroundColor: tokens.info.soft,
                                  color: tokens.info.main,
                                }}
                              />
                            )}
                          </Box>
                        </TableCell>

                        {/* Company Name */}
                        <TableCell sx={{ py: 1.05, px: 0.9 }}>
                          <Tooltip title={companyName} arrow placement="top-start">
                            <Typography
                              variant="body2"
                              sx={{
                                fontWeight: 500,
                                maxWidth: { xs: 120, sm: 125, xl: 190 },
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                            >
                              {companyName}
                            </Typography>
                          </Tooltip>
                        </TableCell>

                        {/* Lane Chip */}
                        <TableCell align="center" sx={{ py: 1.05, px: 0.75 }}>
                          <Chip
                            size="small"
                            icon={isMomentum ? <TrendingUpIcon sx={{ fontSize: '12px !important' }} /> : <TuneIcon sx={{ fontSize: '12px !important' }} />}
                            label={isMomentum ? 'MOMENTUM' : 'SETUP'}
                            sx={{
                              fontWeight: 700,
                              fontSize: '0.64rem',
                              backgroundColor: isMomentum ? tokens.primary.soft : tokens.warning.soft,
                              color: isMomentum ? tokens.primary.main : tokens.warning.main,
                              borderRadius: 1.5,
                              px: 0.35,
                              height: 22,
                            }}
                          />
                        </TableCell>

                        {/* Lane Score + visual bar */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9, minWidth: 62 }}>
                          <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.35 }}>
                            <Typography variant="body2" sx={{ fontWeight: 700, lineHeight: 1.1 }}>
                              {scoreNum !== null ? scoreNum.toFixed(1) : '-'}
                            </Typography>
                            {scoreNum !== null && (
                              <LinearProgress
                                variant="determinate"
                                value={scoreBarPct}
                                sx={{
                                  width: 44,
                                  height: 4,
                                  borderRadius: 2,
                                  backgroundColor: isMomentum ? tokens.primary.soft : tokens.warning.soft,
                                  '& .MuiLinearProgress-bar': {
                                    borderRadius: 2,
                                    backgroundColor: isMomentum ? tokens.primary.main : tokens.warning.main,
                                  },
                                }}
                              />
                            )}
                          </Box>
                        </TableCell>

                        {/* Price */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9 }}>
                          <Typography variant="body2" sx={{ fontWeight: 700, fontFamily: 'monospace, sans-serif' }}>
                            {priceVal !== null ? `$${priceVal.toFixed(2)}` : '-'}
                          </Typography>
                        </TableCell>

                        {/* Change % */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9 }}>
                          {changeVal !== null ? (
                            <Box
                              sx={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: 0.35,
                                color: isZero
                                  ? 'text.secondary'
                                  : (isPositive ? tokens.success.main : tokens.error.main),
                                fontWeight: 700,
                                backgroundColor: isZero
                                  ? 'action.hover'
                                  : (isPositive ? tokens.success.soft : tokens.error.soft),
                                px: 0.7,
                                py: 0.25,
                                borderRadius: 1.25,
                                fontSize: '0.72rem',
                                lineHeight: 1,
                              }}
                            >
                              {!isZero && (
                                isPositive ? <TrendingUpIcon sx={{ fontSize: 12 }} /> : <TrendingDownIcon sx={{ fontSize: 12 }} />
                              )}
                              {`${isPositive ? '+' : ''}${changeVal.toFixed(2)}%`}
                            </Box>
                          ) : (
                            <Typography variant="body2" sx={{ color: 'text.secondary' }}>-</Typography>
                          )}
                        </TableCell>

                        {/* ADV 20 */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9 }}>
                          <Typography variant="body2" sx={{ fontWeight: 500, fontFamily: 'monospace, sans-serif' }}>
                            {formatAdv(advVal)}
                          </Typography>
                        </TableCell>

                        {/* RS vs SPY (> 0.0 matches cloud_screener.py change_pct - spy_change_pct) */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9 }}>
                          <Typography
                            data-testid={`rs-spy-${row.symbol || idx}`}
                            variant="body2"
                            sx={{
                              fontWeight: 600,
                              fontFamily: 'monospace, sans-serif',
                              color: (rsVal !== null && rsVal > 0.0)
                                ? tokens.success.main
                                : 'text.primary',
                            }}
                          >
                            {rsVal !== null ? rsVal.toFixed(2) : '-'}
                          </Typography>
                        </TableCell>

                        {/* RVOL 15m */}
                        <TableCell align="right" sx={{ py: 1.05, px: 0.9 }}>
                          <Typography variant="body2" sx={{ fontWeight: 500, fontFamily: 'monospace, sans-serif' }}>
                            {rvolVal !== null ? `${rvolVal.toFixed(2)}x` : '-'}
                          </Typography>
                        </TableCell>

                        {/* Dist 52W High + setup_metrics tooltip */}
                        <TableCell align="right" sx={{ pl: 0.9, pr: 1.75, py: 1.05 }}>
                          <Box sx={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'flex-end', gap: 0.5 }}>
                            <Typography
                              data-testid={`dist52w-${row.symbol || idx}`}
                              variant="body2"
                              sx={{
                                fontFamily: 'monospace, sans-serif',
                                color: near52wHigh
                                  ? tokens.success.main
                                  : 'text.secondary',
                                fontWeight: near52wHigh
                                  ? 600
                                  : 400,
                              }}
                            >
                              {dist52w !== null ? `${dist52w.toFixed(1)}%` : '-'}
                            </Typography>
                            {setupTooltip && (
                              <Tooltip title={setupTooltip} arrow placement="top-end">
                                <InfoOutlinedIcon
                                  sx={{ fontSize: 14, color: 'text.secondary', opacity: 0.8, cursor: 'help' }}
                                  onClick={(e) => e.stopPropagation()}
                                />
                              </Tooltip>
                            )}
                            <Tooltip title="Company & counter info" arrow placement="top-end">
                              <IconButton
                                size="small"
                                data-testid={`watchlist-info-${row.symbol || idx}`}
                                aria-label={`Company info for ${row.symbol}`}
                                onClick={(e) => handleOpenInfo(e, row)}
                                sx={{ p: 0.35, color: 'text.secondary', '&:hover': { color: tokens.primary.main } }}
                              >
                                <BusinessIcon sx={{ fontSize: 15 }} />
                              </IconButton>
                            </Tooltip>
                          </Box>
                        </TableCell>
                      </TableRow>
                    );
                  })
                ) : (
                  <TableRow>
                    <TableCell colSpan={10} align="center" sx={{ py: 5, color: 'text.secondary' }}>
                      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1.25 }}>
                        <Box
                          sx={{
                            width: 48,
                            height: 48,
                            borderRadius: '12px',
                            backgroundColor: tokens.secondary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                          }}
                        >
                          <TuneIcon sx={{ fontSize: 24, opacity: 0.6 }} />
                        </Box>
                        <Typography variant="subtitle2" sx={{ fontWeight: 600, color: 'text.primary' }}>
                          No Stocks Found
                        </Typography>
                        <Typography variant="body2" sx={{ fontSize: '0.8rem', maxWidth: 400 }}>
                          {searchQuery
                            ? `No symbols match "${searchQuery}". Try another symbol, company, exchange, or zone.`
                            : 'No symbols in the watchlist for this lane currently.'}
                        </Typography>
                        {hasActiveFilters && (
                          <Button
                            id="btn-clear-watchlist-filters"
                            size="small"
                            variant="outlined"
                            onClick={handleClearFilters}
                            sx={{ mt: 0.5 }}
                          >
                            Clear Filters
                          </Button>
                        )}
                      </Box>
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </TableContainer>

          <Box
            sx={{
              px: { xs: 2, sm: 2.5 },
              py: 1.25,
              borderTop: 1,
              borderColor: 'divider',
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 1,
              backgroundColor: theme.palette.background.elevated,
            }}
          >
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 500 }}>
              Showing {sortedItems.length} of {rawItems.length} active stocks
              {sortKey ? ` • Sorted by ${SORT_COLUMNS.find((c) => c.key === sortKey)?.label || sortKey} (${sortDir})` : ''}
            </Typography>
            <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.72rem' }}>
              Click any row for K-line chart &amp; technical breakdown
            </Typography>
          </Box>
        </CardContent>
      </Card>

      <KlineDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        stock={selectedStock}
        tradingMode={tradingMode}
      />

      <CompanyInfoDrawer
        open={infoDrawerOpen}
        onClose={() => setInfoDrawerOpen(false)}
        stock={infoStock}
        onOpenChart={(stk) => {
          setInfoDrawerOpen(false);
          setSelectedStock(stk);
          setDrawerOpen(true);
        }}
      />
    </Box>
  );
}

export default WatchlistTable;
