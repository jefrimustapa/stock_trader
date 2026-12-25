import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import {
  Box,
  Grid,
  Card,
  CardContent,
  Typography,
  Button,
  Chip,
  Stack,
  TextField,
  Autocomplete,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
  TablePagination,
  CircularProgress,
  Alert,
  Tooltip,
  Divider,
  Drawer,
  IconButton,
  InputAdornment,
  useTheme,
} from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import RefreshIcon from '@mui/icons-material/Refresh';
import FilterAltOffIcon from '@mui/icons-material/FilterAltOff';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import CloseIcon from '@mui/icons-material/Close';
import SearchIcon from '@mui/icons-material/Search';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { createChart, AreaSeries, HistogramSeries, ColorType, CrosshairMode, LineStyle } from 'lightweight-charts';
import { apiFetch } from '../utils/apiFetch';
import { getMoomooTokens } from '../theme';
import SegmentedTabs from '../components/SegmentedTabs';
import {
  filterTrades,
  computeKpis,
  computeExtendedMetrics,
  buildEquityCurve,
  buildDrawdownCurve,
  buildPeriodPnlSeries,
  buildSymbolPnlRanking,
  splitTopWorstSymbols,
  buildExitTriggerBreakdown,
  buildDimensionBreakdown,
  searchTrades,
  formatDurationSeconds,
  sortTrades,
  tradesToCsv,
  getTradeNetPnl,
  getTradeNetPnlPct,
  getTradeEntryPrice,
  getTradeExitPrice,
  getTradeMode,
  getTradeSourceCategory,
  getTradeExitTrigger,
  parseAnalyticsHashParams,
  serializeAnalyticsHashParams,
  countActiveAnalyticsFilters,
  normalizeSymbol,
} from '../utils/pnlAnalytics';

const TABULAR_NUMS_SX = { fontVariantNumeric: 'tabular-nums' };

const DATE_PRESETS = [
  { id: 'TODAY', label: 'Today' },
  { id: '7D', label: '7D' },
  { id: '30D', label: '30D' },
  { id: 'MTD', label: 'MTD' },
  { id: 'YTD', label: 'YTD' },
  { id: 'ALL', label: 'All Time' },
  { id: 'CUSTOM', label: 'Custom' },
];

function formatUsd(val, showSign = false) {
  const num = Number(val || 0);
  if (!Number.isFinite(num)) return '$0.00';
  const sign = num < 0 ? '-' : showSign && num > 0 ? '+' : '';
  return `${sign}$${Math.abs(num).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatDateTime(iso) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const formatted = d.toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: '2-digit',
    year: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
  return `${formatted} ET`;
}

function formatShortDate(dateStr) {
  if (!dateStr) return '';
  const parts = String(dateStr).split('-');
  if (parts.length !== 3) return String(dateStr);
  const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  if (Number.isNaN(d.getTime())) return String(dateStr);
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

function EquityCurveChart({ data, isDark }) {
  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const [tooltip, setTooltip] = useState(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !data || data.length === 0) return undefined;

    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const pointByTime = new Map(data.map((d) => [d.time, d]));

    const chart = createChart(el, {
      width: el.clientWidth || 500,
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: tokens.surface.textSecondary,
        attributionLogo: false,
      },
      localization: {
        priceFormatter: (price) => formatUsd(price, false),
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
        horzLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
        horzLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.14, bottom: 0.14 },
        minimumWidth: 74,
      },
      timeScale: {
        borderVisible: false,
        timeVisible: false,
        rightOffset: 2,
        fixLeftEdge: true,
        tickMarkFormatter: (ts, tickMarkType) => {
          if (tickMarkType >= 4) return '';
          const d = new Date(Number(ts) * 1000);
          if (Number.isNaN(d.getTime())) return '';
          return d.toLocaleDateString('en-US', {
            timeZone: 'America/New_York',
            month: 'short',
            day: 'numeric',
          });
        },
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
    });
    chartRef.current = chart;

    const lastVal = data[data.length - 1]?.value ?? 0;
    const isPositive = lastVal >= 0;
    const lineColor = isPositive ? tokens.success.main : tokens.error.main;

    const series = chart.addSeries(AreaSeries, {
      lineColor,
      topColor: isPositive
        ? (isDark ? 'rgba(0, 192, 135, 0.32)' : 'rgba(0, 184, 124, 0.26)')
        : (isDark ? 'rgba(246, 70, 93, 0.32)' : 'rgba(230, 57, 80, 0.26)'),
      bottomColor: isPositive
        ? (isDark ? 'rgba(0, 192, 135, 0.02)' : 'rgba(0, 184, 124, 0.02)')
        : (isDark ? 'rgba(246, 70, 93, 0.02)' : 'rgba(230, 57, 80, 0.02)'),
      lineWidth: 2,
      priceLineColor: lineColor,
      lastValueVisible: true,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    series.createPriceLine({
      price: 0,
      color: isDark ? 'rgba(255, 255, 255, 0.28)' : 'rgba(17, 24, 39, 0.28)',
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: false,
      title: '',
    });

    series.setData(data.map((d) => ({ time: d.time, value: d.value })));
    chart.timeScale().fitContent();

    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.point || param.time === undefined || param.point.x < 0 || param.point.y < 0) {
        setTooltip(null);
        return;
      }
      const meta = pointByTime.get(param.time);
      if (!meta) {
        setTooltip(null);
        return;
      }
      setTooltip({
        x: param.point.x,
        y: param.point.y,
        width: el.clientWidth || 500,
        dateLabel: meta.dateLabel,
        symbol: meta.symbol,
        value: meta.value,
        tradePnl: meta.tradePnl,
      });
    });

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      setTooltip(null);
    };
  }, [data, isDark]);

  if (!data || data.length === 0) {
    return (
      <Box sx={{ height: 260, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No closed trades in selected range
        </Typography>
      </Box>
    );
  }

  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
  const tipLeft = tooltip ? Math.min(Math.max(8, tooltip.x + 14), Math.max(8, tooltip.width - 190)) : 0;
  const tipTop = tooltip ? Math.max(8, tooltip.y - 68) : 0;

  return (
    <Box sx={{ position: 'relative', width: '100%' }}>
      <Box ref={containerRef} sx={{ width: '100%', height: 260 }} />
      {tooltip && (
        <Box
          sx={{
            position: 'absolute',
            left: tipLeft,
            top: tipTop,
            pointerEvents: 'none',
            zIndex: 10,
            bgcolor: tokens.surface.elevated,
            border: `1px solid ${tokens.surface.border}`,
            borderRadius: 1.5,
            px: 1.25,
            py: 0.75,
            boxShadow: '0 8px 24px rgba(0, 0, 0, 0.28)',
          }}
        >
          <Typography variant="caption" color="text.secondary" display="block">
            {formatShortDate(tooltip.dateLabel) || tooltip.dateLabel || '-'}
            {tooltip.symbol ? ` • ${tooltip.symbol}` : ''}
          </Typography>
          <Typography
            variant="caption"
            display="block"
            sx={{
              ...TABULAR_NUMS_SX,
              fontWeight: 700,
              color: tooltip.value >= 0 ? tokens.success.main : tokens.error.main,
            }}
          >
            Cumulative: {formatUsd(tooltip.value, true)}
          </Typography>
          {tooltip.tradePnl !== undefined && (
            <Typography
              variant="caption"
              display="block"
              sx={{
                ...TABULAR_NUMS_SX,
                fontWeight: 600,
                color: tooltip.tradePnl >= 0 ? tokens.success.main : tokens.error.main,
              }}
            >
              Trade P/L: {formatUsd(tooltip.tradePnl, true)}
            </Typography>
          )}
        </Box>
      )}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mt: 0.5 }}>
        <Typography variant="caption" color="text.secondary">
          Drag X/Y axis to resize • Scroll to zoom • Double-click axis to reset
        </Typography>
        <Button
          size="small"
          variant="text"
          sx={{ py: 0, px: 0.75, minWidth: 'auto', fontSize: '0.7rem' }}
          onClick={() => {
            chartRef.current?.timeScale().fitContent();
            chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
          }}
        >
          Reset Zoom
        </Button>
      </Box>
    </Box>
  );
}

function PeriodPnlBarChart({ series, isDark, isMonthly = false, onSelectDate }) {
  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const [tooltip, setTooltip] = useState(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !series || series.length === 0) return undefined;

    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const derivedIsMonthly = isMonthly || series.some((s) => String(s.period).length === 7);

    const normalized = series
      .map((item) => {
        const raw = String(item.period || '').trim();
        const timeStr = raw.length === 7 ? `${raw}-01` : raw;
        const ms = Date.parse(`${timeStr}T00:00:00Z`);
        if (Number.isNaN(ms)) return null;
        return {
          ...item,
          timeStr,
          time: Math.floor(ms / 1000),
        };
      })
      .filter(Boolean)
      .sort((a, b) => a.time - b.time);

    if (normalized.length === 0) return undefined;
    const byTime = new Map(normalized.map((d) => [d.time, d]));

    const chart = createChart(el, {
      width: el.clientWidth || 500,
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: tokens.surface.textSecondary,
        attributionLogo: false,
      },
      localization: {
        priceFormatter: (price) => formatUsd(price, false),
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
        horzLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
        horzLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.14, bottom: 0.14 },
        minimumWidth: 74,
      },
      timeScale: {
        borderVisible: false,
        timeVisible: false,
        rightOffset: 1,
        fixLeftEdge: true,
        tickMarkFormatter: (ts) => {
          const d = new Date(Number(ts) * 1000);
          if (Number.isNaN(d.getTime())) return '';
          return d.toLocaleDateString('en-US', {
            timeZone: 'UTC',
            month: 'short',
            ...(derivedIsMonthly ? { year: 'numeric' } : { day: 'numeric' }),
          });
        },
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
    });
    chartRef.current = chart;

    const hist = chart.addSeries(HistogramSeries, {
      base: 0,
      lastValueVisible: false,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    hist.createPriceLine({
      price: 0,
      color: isDark ? 'rgba(255, 255, 255, 0.28)' : 'rgba(17, 24, 39, 0.28)',
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: false,
      title: '',
    });

    hist.setData(
      normalized.map((item) => ({
        time: item.time,
        value: item.pnl,
        color: item.pnl >= 0 ? tokens.success.main : tokens.error.main,
      }))
    );
    chart.timeScale().fitContent();

    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.point || param.time === undefined || param.point.x < 0 || param.point.y < 0) {
        setTooltip(null);
        return;
      }
      const meta = byTime.get(param.time);
      if (!meta) {
        setTooltip(null);
        return;
      }
      setTooltip({
        x: param.point.x,
        y: param.point.y,
        width: el.clientWidth || 500,
        period: meta.period,
        pnl: meta.pnl,
        tradesCount: meta.tradesCount,
        wins: meta.wins,
        losses: meta.losses,
      });
    });

    if (onSelectDate && !derivedIsMonthly) {
      chart.subscribeClick((param) => {
        if (!param || param.time === undefined) return;
        const meta = byTime.get(param.time);
        if (meta && /^\d{4}-\d{2}-\d{2}$/.test(String(meta.period || ''))) {
          onSelectDate(meta.period);
        }
      });
    }

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      setTooltip(null);
    };
  }, [series, isDark, isMonthly, onSelectDate]);

  if (!series || series.length === 0) {
    return (
      <Box sx={{ height: 260, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No period P/L data available
        </Typography>
      </Box>
    );
  }

  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
  const tipLeft = tooltip ? Math.min(Math.max(8, tooltip.x + 14), Math.max(8, tooltip.width - 190)) : 0;
  const tipTop = tooltip ? Math.max(8, tooltip.y - 68) : 0;

  return (
    <Box sx={{ position: 'relative', width: '100%' }}>
      <Box ref={containerRef} sx={{ width: '100%', height: 260 }} />
      {tooltip && (
        <Box
          sx={{
            position: 'absolute',
            left: tipLeft,
            top: tipTop,
            pointerEvents: 'none',
            zIndex: 10,
            bgcolor: tokens.surface.elevated,
            border: `1px solid ${tokens.surface.border}`,
            borderRadius: 1.5,
            px: 1.25,
            py: 0.75,
            boxShadow: '0 8px 24px rgba(0, 0, 0, 0.28)',
          }}
        >
          <Typography variant="caption" color="text.secondary" display="block">
            {tooltip.period}
          </Typography>
          <Typography
            variant="caption"
            display="block"
            sx={{
              ...TABULAR_NUMS_SX,
              fontWeight: 700,
              color: tooltip.pnl >= 0 ? tokens.success.main : tokens.error.main,
            }}
          >
            Net P/L: {formatUsd(tooltip.pnl, true)}
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
            {tooltip.tradesCount} {tooltip.tradesCount === 1 ? 'trade' : 'trades'} ({tooltip.wins}W / {tooltip.losses}L)
          </Typography>
        </Box>
      )}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mt: 0.5 }}>
        <Typography variant="caption" color="text.secondary">
          {series.length} {series.length === 1 ? 'period' : 'periods'} • Drag X/Y axis to resize
        </Typography>
        <Button
          size="small"
          variant="text"
          sx={{ py: 0, px: 0.75, minWidth: 'auto', fontSize: '0.7rem' }}
          onClick={() => {
            chartRef.current?.timeScale().fitContent();
            chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
          }}
        >
          Reset Zoom
        </Button>
      </Box>
    </Box>
  );
}

function DrawdownCurveChart({ data, isDark }) {
  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const [tooltip, setTooltip] = useState(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !data || data.length === 0) return undefined;

    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const byTime = new Map(data.map((d) => [d.time, d]));

    const chart = createChart(el, {
      width: el.clientWidth || 500,
      height: 200,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: tokens.surface.textSecondary,
        attributionLogo: false,
      },
      localization: {
        priceFormatter: (price) => formatUsd(price, false),
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
        horzLines: { color: isDark ? 'rgba(42, 45, 53, 0.55)' : 'rgba(229, 231, 235, 0.7)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
        horzLine: { color: 'rgba(255, 107, 0, 0.65)', labelBackgroundColor: tokens.primary.main },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.12, bottom: 0.12 },
        minimumWidth: 74,
      },
      timeScale: {
        borderVisible: false,
        timeVisible: false,
        rightOffset: 2,
        fixLeftEdge: true,
        tickMarkFormatter: (ts, tickMarkType) => {
          if (tickMarkType >= 4) return '';
          const d = new Date(Number(ts) * 1000);
          if (Number.isNaN(d.getTime())) return '';
          return d.toLocaleDateString('en-US', {
            timeZone: 'America/New_York',
            month: 'short',
            day: 'numeric',
          });
        },
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
    });
    chartRef.current = chart;

    const series = chart.addSeries(AreaSeries, {
      lineColor: tokens.error.main,
      topColor: isDark ? 'rgba(246, 70, 93, 0.04)' : 'rgba(230, 57, 80, 0.04)',
      bottomColor: isDark ? 'rgba(246, 70, 93, 0.32)' : 'rgba(230, 57, 80, 0.26)',
      baseValue: { type: 'price', price: 0 },
      lineWidth: 2,
      priceLineColor: tokens.error.main,
      lastValueVisible: true,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    series.createPriceLine({
      price: 0,
      color: isDark ? 'rgba(255, 255, 255, 0.28)' : 'rgba(17, 24, 39, 0.28)',
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: false,
      title: '',
    });

    series.setData(data.map((d) => ({ time: d.time, value: d.value })));
    chart.timeScale().fitContent();

    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.point || param.time === undefined || param.point.x < 0 || param.point.y < 0) {
        setTooltip(null);
        return;
      }
      const meta = byTime.get(param.time);
      if (!meta) {
        setTooltip(null);
        return;
      }
      setTooltip({
        x: param.point.x,
        y: param.point.y,
        width: el.clientWidth || 500,
        ...meta,
      });
    });

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) {
          chart.applyOptions({ width: entry.contentRect.width });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      setTooltip(null);
    };
  }, [data, isDark]);

  if (!data || data.length === 0) {
    return (
      <Box sx={{ height: 200, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Typography variant="body2" color="text.secondary">
          No drawdown data available
        </Typography>
      </Box>
    );
  }

  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
  const tipLeft = tooltip ? Math.min(Math.max(8, tooltip.x + 14), Math.max(8, tooltip.width - 190)) : 0;
  const tipTop = tooltip ? Math.max(8, tooltip.y - 68) : 0;

  return (
    <Box sx={{ position: 'relative', width: '100%' }}>
      <Box ref={containerRef} sx={{ width: '100%', height: 200 }} />
      {tooltip && (
        <Box
          sx={{
            position: 'absolute',
            left: tipLeft,
            top: tipTop,
            pointerEvents: 'none',
            zIndex: 10,
            bgcolor: tokens.surface.elevated,
            border: `1px solid ${tokens.surface.border}`,
            borderRadius: 1.5,
            px: 1.25,
            py: 0.75,
            boxShadow: '0 8px 24px rgba(0, 0, 0, 0.28)',
          }}
        >
          <Typography variant="caption" color="text.secondary" display="block">
            {formatShortDate(tooltip.dateLabel) || tooltip.dateLabel || '-'}
            {tooltip.symbol ? ` • ${tooltip.symbol}` : ''}
          </Typography>
          <Typography variant="caption" display="block" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: tokens.error.main }}>
            Drawdown: {formatUsd(tooltip.value, true)}
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
            Peak: {formatUsd(tooltip.peak, true)}
          </Typography>
        </Box>
      )}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mt: 0.5 }}>
        <Typography variant="caption" color="text.secondary">
          Underwater from running equity peak • Drag X/Y axis to resize
        </Typography>
        <Button
          size="small"
          variant="text"
          sx={{ py: 0, px: 0.75, minWidth: 'auto', fontSize: '0.7rem' }}
          onClick={() => {
            chartRef.current?.timeScale().fitContent();
            chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
          }}
        >
          Reset Zoom
        </Button>
      </Box>
    </Box>
  );
}

function DimensionBreakdownCard({ title, items, tokens, testId, onRowClick, activeValue }) {
  return (
    <Card data-testid={testId} sx={{ height: '100%' }}>
      <CardContent>
        <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1.5 }}>
          {title}
        </Typography>
        {items.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No data available
          </Typography>
        ) : (
          <TableContainer sx={{ overflowX: 'auto' }}>
            <Table
              size="small"
              sx={{
                '& .MuiTableCell-root': { px: 0.5, py: 0.75, fontSize: '0.74rem' },
                '& .MuiTableCell-root:first-child': { pl: 2 },
                '& .MuiTableCell-root:last-child': { pr: 2 },
              }}
            >
              <TableHead>
                <TableRow>
                  <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>Group</TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>Trades</TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>Win %</TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>Net P/L</TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>Fees</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {items.map((row) => {
                  const isActive = activeValue && activeValue === row.key;
                  const isPos = row.pnl >= 0;
                  return (
                    <TableRow
                      key={row.key}
                      hover
                      selected={Boolean(isActive)}
                      tabIndex={onRowClick ? 0 : undefined}
                      onClick={() => onRowClick && onRowClick(row.key)}
                      onKeyDown={(e) => {
                        if (onRowClick && (e.key === 'Enter' || e.key === ' ')) {
                          e.preventDefault();
                          onRowClick(row.key);
                        }
                      }}
                      sx={{
                        cursor: onRowClick ? 'pointer' : 'default',
                        '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                      }}
                    >
                      <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>{row.key}</TableCell>
                      <TableCell align="right" sx={TABULAR_NUMS_SX}>{row.tradesCount}</TableCell>
                      <TableCell align="right" sx={TABULAR_NUMS_SX}>{row.winRate.toFixed(1)}%</TableCell>
                      <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: isPos ? tokens.success.main : tokens.error.main, whiteSpace: 'nowrap' }}>
                        {formatUsd(row.pnl, true)}
                      </TableCell>
                      <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, color: row.feeDragPct > 2 ? tokens.error.main : 'text.secondary', whiteSpace: 'nowrap' }}>
                        {row.feeDragPct.toFixed(2)}%
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </CardContent>
    </Card>
  );
}

function TradeDetailDrawer({ trade, open, onClose, tokens }) {
  if (!trade) return null;
  const netUsd = getTradeNetPnl(trade);
  const netPct = getTradeNetPnlPct(trade);
  const isWin = netUsd > 0;
  const isLoss = netUsd < 0;
  const pnlColor = isWin ? tokens.success.main : isLoss ? tokens.error.main : tokens.surface.textPrimary;
  const side = String(trade.side || 'LONG').toUpperCase();
  const entryFill = getTradeEntryPrice(trade);
  const exitFill = getTradeExitPrice(trade);
  const entryMktRaw = side === 'SHORT' ? trade.sell_market_price : trade.buy_market_price;
  const exitMktRaw = side === 'SHORT' ? trade.buy_market_price : trade.sell_market_price;
  const entryMkt = Number(entryMktRaw);
  const exitMkt = Number(exitMktRaw);
  const hasEntryMkt = Number.isFinite(entryMkt) && entryMkt > 0;
  const hasExitMkt = Number.isFinite(exitMkt) && exitMkt > 0;
  const borrowed = Number(trade.borrowed_amount);
  const hasBorrowed = Number.isFinite(borrowed) && borrowed > 0;
  const fees = Number.isFinite(Number(trade.fees_usd)) ? Number(trade.fees_usd) : 0;
  const thesisObj =
    trade.thesis_detail && typeof trade.thesis_detail === 'object' && !Array.isArray(trade.thesis_detail)
      ? trade.thesis_detail
      : null;
  const rationaleText =
    trade.trade_rationale ||
    trade.executive_summary ||
    trade.thesis ||
    thesisObj?.trade_rationale ||
    thesisObj?.executive_summary ||
    thesisObj?.thesis ||
    '';

  return (
    <Drawer
      anchor="right"
      open={open}
      onClose={onClose}
      PaperProps={{
        'data-testid': 'trade-detail-drawer',
        sx: {
          width: { xs: '100%', sm: 440 },
          bgcolor: tokens.surface.card,
          borderLeft: `1px solid ${tokens.surface.border}`,
          p: 2.5,
        },
      }}
    >
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2 }}>
        <Box>
          <Stack direction="row" spacing={1} alignItems="center">
            <Typography variant="h6" sx={{ fontWeight: 700 }}>
              {trade.symbol}
            </Typography>
            <Chip label={side} size="small" variant="outlined" sx={{ height: 20, fontSize: '0.68rem' }} />
            <Chip label={getTradeMode(trade)} size="small" color={getTradeMode(trade) === 'SWING' ? 'info' : 'default'} sx={{ height: 20, fontSize: '0.68rem' }} />
          </Stack>
          <Typography variant="caption" color="text.secondary">
            {getTradeExitTrigger(trade)} • {getTradeSourceCategory(trade) === 'MANUAL' ? 'Manual Moomoo' : 'Automated'}
          </Typography>
        </Box>
        <IconButton size="small" onClick={onClose} aria-label="Close trade detail drawer" data-testid="close-trade-drawer-btn">
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>

      <Box
        sx={{
          p: 1.75,
          mb: 2,
          borderRadius: 1.5,
          bgcolor: tokens.surface.elevated,
          border: `1px solid ${tokens.surface.border}`,
        }}
      >
        <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
          NET REALIZED P/L
        </Typography>
        <Typography variant="h5" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: pnlColor }}>
          {formatUsd(netUsd, true)}{' '}
          <Typography component="span" variant="body2" sx={{ ...TABULAR_NUMS_SX, color: pnlColor, fontWeight: 600 }}>
            ({netPct >= 0 ? '+' : ''}{netPct.toFixed(2)}%)
          </Typography>
        </Typography>
        <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
          Fees: {formatUsd(fees)} • Qty: {trade.quantity ?? 0} • Hold: {trade.hold_duration || '—'}
        </Typography>
      </Box>

      <Stack spacing={1.25} sx={{ mb: 2 }}>
        <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }}>
          EXECUTION &amp; SLIPPAGE
        </Typography>
        <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1 }}>
          <Box sx={{ p: 1.25, borderRadius: 1, border: `1px solid ${tokens.surface.border}` }}>
            <Typography variant="caption" color="text.secondary">Entry Fill / Mkt</Typography>
            <Typography variant="body2" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700 }}>
              ${entryFill.toFixed(2)} / {hasEntryMkt ? `$${entryMkt.toFixed(2)}` : '—'}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {formatDateTime(trade.entry_date)}
            </Typography>
          </Box>
          <Box sx={{ p: 1.25, borderRadius: 1, border: `1px solid ${tokens.surface.border}` }}>
            <Typography variant="caption" color="text.secondary">Exit Fill / Mkt</Typography>
            <Typography variant="body2" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700 }}>
              ${exitFill.toFixed(2)} / {hasExitMkt ? `$${exitMkt.toFixed(2)}` : '—'}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {formatDateTime(trade.exit_date)}
            </Typography>
          </Box>
        </Box>
        <Box sx={{ p: 1.25, borderRadius: 1, border: `1px solid ${tokens.surface.border}` }}>
          <Typography variant="caption" color="text.secondary" display="block">
            Order IDs
          </Typography>
          <Typography variant="caption" display="block" sx={{ ...TABULAR_NUMS_SX, wordBreak: 'break-all' }}>
            Entry: {trade.entry_order_id || '—'}
          </Typography>
          <Typography variant="caption" display="block" sx={{ ...TABULAR_NUMS_SX, wordBreak: 'break-all' }}>
            Exit: {trade.exit_order_id || '—'}
          </Typography>
          {hasBorrowed && (
            <Typography variant="caption" display="block" sx={{ ...TABULAR_NUMS_SX, mt: 0.5, color: tokens.warning.main }}>
              Borrowed Amount: {formatUsd(borrowed)}
            </Typography>
          )}
        </Box>
      </Stack>

      <Divider sx={{ my: 1.5 }} />

      <Stack spacing={1}>
        <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }}>
          TRADE RATIONALE &amp; THESIS
        </Typography>
        <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, color: rationaleText ? 'text.primary' : 'text.secondary' }}>
          {rationaleText || 'No rationale recorded for this trade.'}
        </Typography>
        {thesisObj && (() => {
          const extraEntries = Object.entries(thesisObj)
            .filter(([k]) => !['trade_rationale', 'executive_summary', 'thesis'].includes(k))
            .slice(0, 8);
          if (extraEntries.length === 0) return null;
          return (
            <Box sx={{ mt: 1, p: 1.25, borderRadius: 1, bgcolor: tokens.surface.elevated, border: `1px solid ${tokens.surface.border}` }}>
              {extraEntries.map(([k, v]) => (
                <Typography key={k} variant="caption" display="block" sx={{ wordBreak: 'break-word' }}>
                  <strong>{k}:</strong> {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '—')}
                </Typography>
              ))}
            </Box>
          );
        })()}
      </Stack>
    </Drawer>
  );
}

export function AnalyticsPage() {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const tokens = getMoomooTokens(isDark ? 'dark' : 'light');

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [rawTrades, setRawTrades] = useState([]);
  const [unrealizedData, setUnrealizedData] = useState({});

  // Filters (initialized from URL hash query string for reload persistence)
  const initialFilters = useMemo(
    () => parseAnalyticsHashParams(typeof window !== 'undefined' ? window.location.hash : ''),
    []
  );
  const [datePreset, setDatePreset] = useState(initialFilters.datePreset);
  const [customStart, setCustomStart] = useState(initialFilters.customStart);
  const [customEnd, setCustomEnd] = useState(initialFilters.customEnd);
  const [selectedSymbols, setSelectedSymbols] = useState(initialFilters.symbols);
  const [modeFilter, setModeFilter] = useState(initialFilters.mode);
  const [sourceFilter, setSourceFilter] = useState(initialFilters.source);
  const [outcomeFilter, setOutcomeFilter] = useState(initialFilters.outcome);
  const [sideFilter, setSideFilter] = useState(initialFilters.side);
  const [exitTriggerFilter, setExitTriggerFilter] = useState(initialFilters.exitTrigger);
  const [periodGranularity, setPeriodGranularity] = useState(initialFilters.periodGranularity);
  const [activeTab, setActiveTab] = useState(initialFilters.tab);
  const [searchQuery, setSearchQuery] = useState(initialFilters.searchQuery);
  const [selectedTrade, setSelectedTrade] = useState(null);
  const [selectedRetroDate, setSelectedRetroDate] = useState(null);
  const [showAllSymbols, setShowAllSymbols] = useState(false);

  // Table sort & pagination
  const [sortBy, setSortBy] = useState('exit_date');
  const [sortDir, setSortDir] = useState('desc');
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(15);

  const fetchAnalytics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch('/api/analytics/pnl');
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.error || `HTTP ${res.status}`);
      }
      const json = await res.json();
      setRawTrades(Array.isArray(json.trades) ? json.trades : []);
      setUnrealizedData(json.unrealized_pnl || {});
    } catch (err) {
      setError(err.message || 'Failed to load P/L analytics');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAnalytics();
  }, [fetchAnalytics]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const nextHash = serializeAnalyticsHashParams(
      {
        datePreset,
        customStart,
        customEnd,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
        periodGranularity,
        tab: activeTab,
        searchQuery,
      },
      window.location.hash || '#/analytics'
    );
    if (nextHash !== window.location.hash) {
      window.history.replaceState(null, '', nextHash);
    }
  }, [
    datePreset,
    customStart,
    customEnd,
    selectedSymbols,
    modeFilter,
    sourceFilter,
    outcomeFilter,
    sideFilter,
    exitTriggerFilter,
    periodGranularity,
    activeTab,
    searchQuery,
  ]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const onHashChange = () => {
      const route = (window.location.hash || '').split('?')[0].replace(/^#\/?/, '').trim().toLowerCase();
      if (route !== 'analytics') return;
      const next = parseAnalyticsHashParams(window.location.hash);
      setDatePreset(next.datePreset);
      setCustomStart(next.customStart);
      setCustomEnd(next.customEnd);
      setSelectedSymbols(next.symbols);
      setModeFilter(next.mode);
      setSourceFilter(next.source);
      setOutcomeFilter(next.outcome);
      setSideFilter(next.side);
      setExitTriggerFilter(next.exitTrigger);
      setPeriodGranularity(next.periodGranularity);
      setActiveTab(next.tab);
      setSearchQuery(next.searchQuery);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const availableSymbols = useMemo(() => {
    const set = new Set();
    for (const t of rawTrades) {
      const sym = normalizeSymbol(t?.symbol);
      if (sym) set.add(sym);
    }
    for (const s of selectedSymbols) {
      const sym = normalizeSymbol(s);
      if (sym) set.add(sym);
    }
    return Array.from(set).sort();
  }, [rawTrades, selectedSymbols]);

  const availableExitTriggers = useMemo(() => {
    const set = new Set();
    for (const t of rawTrades) {
      const trig = getTradeExitTrigger(t);
      if (trig) set.add(trig);
    }
    if (exitTriggerFilter && exitTriggerFilter !== 'ALL') {
      set.add(exitTriggerFilter);
    }
    return Array.from(set).sort();
  }, [rawTrades, exitTriggerFilter]);

  const activeFilterCount = useMemo(
    () =>
      countActiveAnalyticsFilters({
        datePreset,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
      }),
    [datePreset, selectedSymbols, modeFilter, sourceFilter, outcomeFilter, sideFilter, exitTriggerFilter]
  );

  const filteredTrades = useMemo(
    () =>
      filterTrades(rawTrades, {
        datePreset,
        customStart,
        customEnd,
        symbols: selectedSymbols,
        mode: modeFilter,
        source: sourceFilter,
        outcome: outcomeFilter,
        side: sideFilter,
        exitTrigger: exitTriggerFilter,
      }),
    [
      rawTrades,
      datePreset,
      customStart,
      customEnd,
      selectedSymbols,
      modeFilter,
      sourceFilter,
      outcomeFilter,
      sideFilter,
      exitTriggerFilter,
    ]
  );

  const kpis = useMemo(() => computeKpis(filteredTrades, unrealizedData), [filteredTrades, unrealizedData]);
  const extMetrics = useMemo(() => computeExtendedMetrics(filteredTrades), [filteredTrades]);
  const equityCurve = useMemo(() => buildEquityCurve(filteredTrades), [filteredTrades]);
  const drawdownCurve = useMemo(() => buildDrawdownCurve(equityCurve), [equityCurve]);
  const periodSeries = useMemo(
    () => buildPeriodPnlSeries(filteredTrades, periodGranularity),
    [filteredTrades, periodGranularity]
  );
  const symbolRanking = useMemo(() => buildSymbolPnlRanking(filteredTrades), [filteredTrades]);
  const exitBreakdown = useMemo(() => buildExitTriggerBreakdown(filteredTrades), [filteredTrades]);
  const modeBreakdown = useMemo(() => buildDimensionBreakdown(filteredTrades, 'mode'), [filteredTrades]);
  const sideBreakdown = useMemo(() => buildDimensionBreakdown(filteredTrades, 'side'), [filteredTrades]);
  const sourceBreakdown = useMemo(() => buildDimensionBreakdown(filteredTrades, 'source'), [filteredTrades]);
  const ledgerTrades = useMemo(() => searchTrades(filteredTrades, searchQuery), [filteredTrades, searchQuery]);
  const sortedTrades = useMemo(
    () => sortTrades(ledgerTrades, sortBy, sortDir),
    [ledgerTrades, sortBy, sortDir]
  );

  const paginatedTrades = useMemo(
    () => sortedTrades.slice(page * rowsPerPage, page * rowsPerPage + rowsPerPage),
    [sortedTrades, page, rowsPerPage]
  );

  useEffect(() => {
    setPage(0);
  }, [datePreset, customStart, customEnd, selectedSymbols, modeFilter, sourceFilter, outcomeFilter, sideFilter, exitTriggerFilter, searchQuery]);

  const handleSort = (col) => {
    if (sortBy === col) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
  };

  const handleResetFilters = () => {
    setDatePreset('ALL');
    setCustomStart('');
    setCustomEnd('');
    setSelectedSymbols([]);
    setModeFilter('ALL');
    setSourceFilter('ALL');
    setOutcomeFilter('ALL');
    setSideFilter('ALL');
    setExitTriggerFilter('ALL');
    setSearchQuery('');
    setSelectedRetroDate(null);
  };

  const handleToggleSymbolFilter = (sym) => {
    const norm = normalizeSymbol(sym);
    if (!norm) return;
    setSelectedSymbols((prev) => (prev.includes(norm) ? prev.filter((s) => s !== norm) : [...prev, norm]));
  };

  const handleToggleExitTrigger = (trigger) => {
    setExitTriggerFilter((prev) => (prev === trigger ? 'ALL' : trigger));
  };

  const handleExportCsv = () => {
    const csv = tradesToCsv(activeTab === 'ledger' ? sortedTrades : sortTrades(filteredTrades, sortBy, sortDir));
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `stock_trader_pnl_ledger_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const maxSymbolAbs = useMemo(
    () => Math.max(1, ...symbolRanking.map((s) => Math.abs(s.pnl))),
    [symbolRanking]
  );
  const symbolSplit = useMemo(() => splitTopWorstSymbols(symbolRanking, 5), [symbolRanking]);

  return (
    <Box data-testid="analytics-page" sx={{ pb: 4 }}>
      {/* Header */}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2, mb: 3 }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 1 }}>
            <ShowChartIcon color="primary" />
            Profit &amp; Loss (P/L) Analytics
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Realized &amp; unrealized performance, strategy attribution, and trade ledger
          </Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          <Button
            variant="outlined"
            size="small"
            startIcon={<RefreshIcon />}
            onClick={fetchAnalytics}
            disabled={loading}
          >
            Refresh
          </Button>
          <Button
            data-testid="export-csv-btn"
            variant="contained"
            size="small"
            startIcon={<DownloadIcon />}
            onClick={handleExportCsv}
            disabled={(activeTab === 'ledger' ? sortedTrades.length : filteredTrades.length) === 0}
          >
            Export CSV
          </Button>
        </Stack>
      </Box>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {/* Filter Bar (placed above KPI cards it controls) */}
      <Card data-testid="analytics-filter-bar" sx={{ mb: 3 }}>
        <CardContent>
          <Stack spacing={2}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
                <SegmentedTabs
                  ariaLabel="Analytics date range presets"
                  dataTestId="filter-date-presets"
                  value={datePreset}
                  onChange={setDatePreset}
                  sx={{ flexWrap: { xs: 'wrap', sm: 'nowrap' } }}
                  options={DATE_PRESETS.map((p) => ({
                    value: p.id,
                    label: p.label,
                    color: 'neutral',
                    testId: `filter-date-${p.id.toLowerCase()}`,
                  }))}
                />

                {datePreset === 'CUSTOM' && (
                  <Stack direction="row" spacing={1} alignItems="center">
                    <TextField
                      size="small"
                      type="date"
                      label="Start"
                      InputLabelProps={{ shrink: true }}
                      value={customStart}
                      onChange={(e) => setCustomStart(e.target.value)}
                      inputProps={{ 'data-testid': 'filter-custom-start' }}
                    />
                    <TextField
                      size="small"
                      type="date"
                      label="End"
                      InputLabelProps={{ shrink: true }}
                      value={customEnd}
                      onChange={(e) => setCustomEnd(e.target.value)}
                      inputProps={{ 'data-testid': 'filter-custom-end' }}
                    />
                  </Stack>
                )}
              </Box>

              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                {activeFilterCount > 0 && (
                  <Chip
                    data-testid="active-filter-count-chip"
                    size="small"
                    color="primary"
                    variant="outlined"
                    label={`${activeFilterCount} active`}
                  />
                )}
                <Chip
                  data-testid="matching-trades-chip"
                  size="small"
                  variant="outlined"
                  label={`Showing ${filteredTrades.length} of ${rawTrades.length} trades`}
                  sx={TABULAR_NUMS_SX}
                />
                <Button
                  size="small"
                  color="inherit"
                  startIcon={<FilterAltOffIcon />}
                  onClick={handleResetFilters}
                  data-testid="filter-reset-btn"
                >
                  Reset Filters
                </Button>
              </Stack>
            </Box>

            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: {
                  xs: '1fr',
                  sm: 'repeat(2, minmax(0, 1fr))',
                  md: 'repeat(3, minmax(0, 1fr))',
                },
                gap: 2,
              }}
            >
              <Autocomplete
                multiple
                size="small"
                options={availableSymbols}
                value={selectedSymbols}
                onChange={(_, val) => setSelectedSymbols(val)}
                limitTags={2}
                renderInput={(params) => (
                  <TextField
                    {...params}
                    label="Symbols (e.g. US.JAN, US.SMA)"
                    placeholder="All symbols"
                  />
                )}
              />

              <FormControl fullWidth size="small">
                <InputLabel>Mode</InputLabel>
                <Select
                  value={modeFilter}
                  label="Mode"
                  onChange={(e) => setModeFilter(e.target.value)}
                  data-testid="filter-mode-select"
                >
                  <MenuItem value="ALL">All Modes</MenuItem>
                  <MenuItem value="DAY">DAY</MenuItem>
                  <MenuItem value="SWING">SWING</MenuItem>
                </Select>
              </FormControl>

              <FormControl fullWidth size="small">
                <InputLabel>Side</InputLabel>
                <Select
                  value={sideFilter}
                  label="Side"
                  onChange={(e) => setSideFilter(e.target.value)}
                  data-testid="filter-side-select"
                >
                  <MenuItem value="ALL">All Sides</MenuItem>
                  <MenuItem value="LONG">LONG</MenuItem>
                  <MenuItem value="SHORT">SHORT</MenuItem>
                </Select>
              </FormControl>

              <FormControl fullWidth size="small">
                <InputLabel>Order Source</InputLabel>
                <Select
                  value={sourceFilter}
                  label="Order Source"
                  onChange={(e) => setSourceFilter(e.target.value)}
                  data-testid="filter-source-select"
                >
                  <MenuItem value="ALL">All Sources</MenuItem>
                  <MenuItem value="AUTOMATED">Automated System</MenuItem>
                  <MenuItem value="MANUAL">Manual Moomoo</MenuItem>
                </Select>
              </FormControl>

              <FormControl fullWidth size="small">
                <InputLabel>Outcome</InputLabel>
                <Select
                  value={outcomeFilter}
                  label="Outcome"
                  onChange={(e) => setOutcomeFilter(e.target.value)}
                  data-testid="filter-outcome-select"
                >
                  <MenuItem value="ALL">All Trades</MenuItem>
                  <MenuItem value="WINNERS">Winners Only</MenuItem>
                  <MenuItem value="LOSERS">Losers Only</MenuItem>
                </Select>
              </FormControl>

              <FormControl fullWidth size="small">
                <InputLabel>Exit Trigger</InputLabel>
                <Select
                  value={exitTriggerFilter}
                  label="Exit Trigger"
                  onChange={(e) => setExitTriggerFilter(e.target.value)}
                  data-testid="filter-exit-trigger-select"
                >
                  <MenuItem value="ALL">All Exit Triggers</MenuItem>
                  {availableExitTriggers.map((trig) => (
                    <MenuItem key={trig} value={trig}>
                      {trig}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          </Stack>
        </CardContent>
      </Card>

      {/* Top KPI Grid: 3x2 on desktop for readable financial values */}
      <Grid container spacing={2} sx={{ mb: 3 }} data-testid="analytics-kpi-grid">
        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-net-realized" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                NET REALIZED P/L
              </Typography>
              <Typography
                variant="h6"
                sx={{
                  ...TABULAR_NUMS_SX,
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.netRealizedPnl >= 0 ? tokens.success.main : tokens.error.main,
                }}
              >
                {formatUsd(kpis.netRealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                {kpis.netRealizedPnlPct >= 0 ? '+' : ''}
                {kpis.netRealizedPnlPct.toFixed(2)}% net return
              </Typography>
              <Typography variant="caption" color="text.secondary" data-testid="kpi-gross-realized" display="block" sx={TABULAR_NUMS_SX}>
                Gross: {formatUsd(kpis.grossRealizedPnl, true)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-unrealized" sx={{ height: '100%' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                  UNREALIZED P/L
                </Typography>
                <Chip
                  data-testid="kpi-unrealized-scope"
                  size="small"
                  variant="outlined"
                  label="Live Snapshot"
                  sx={{ height: 18, fontSize: '0.62rem' }}
                />
              </Box>
              <Typography
                variant="h6"
                sx={{
                  ...TABULAR_NUMS_SX,
                  fontWeight: 700,
                  mt: 0.5,
                  color: kpis.unrealizedPnl >= 0 ? tokens.success.main : tokens.error.main,
                }}
              >
                {formatUsd(kpis.unrealizedPnl, true)}
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                {kpis.openPositionsCount} open ({kpis.unrealizedPnlPct >= 0 ? '+' : ''}
                {kpis.unrealizedPnlPct.toFixed(2)}%)
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block">
                Unfiltered • account-wide
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-win-rate" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                WIN RATE
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.winRate.toFixed(1)}%
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                {kpis.winnersCount}W / {kpis.losersCount}L ({kpis.evenCount}E)
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-profit-factor" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                PROFIT FACTOR
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.profitFactor === Infinity ? '∞' : Number(kpis.profitFactor).toFixed(2)}
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                +{formatUsd(kpis.grossProfit)} / -{formatUsd(kpis.grossLoss)}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-avg-win-loss" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                AVG WIN / AVG LOSS
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                <Box component="span" sx={{ color: tokens.success.main }}>
                  {formatUsd(kpis.avgWin)}
                </Box>
                {' / '}
                <Box component="span" sx={{ color: tokens.error.main }}>
                  {formatUsd(kpis.avgLoss)}
                </Box>
              </Typography>
              <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                R:R {kpis.riskRewardRatio === Infinity ? '∞' : `${Number(kpis.riskRewardRatio).toFixed(2)} : 1`}
              </Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={4} lg={4}>
          <Card data-testid="kpi-card-trades-fees" sx={{ height: '100%' }}>
            <CardContent>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                TRADES &amp; FEES
              </Typography>
              <Typography variant="h6" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, mt: 0.5 }}>
                {kpis.totalTrades} trades
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={TABULAR_NUMS_SX}>
                Total fees: {formatUsd(kpis.totalFees)}
              </Typography>
              <Typography
                variant="caption"
                data-testid="kpi-fee-drag-pct"
                display="block"
                sx={{
                  ...TABULAR_NUMS_SX,
                  color: kpis.feeDragPct > 2 ? tokens.error.main : 'text.secondary',
                  fontWeight: 600,
                }}
              >
                Fee Drag: {kpis.feeDragPct.toFixed(2)}%
              </Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
          <CircularProgress />
        </Box>
      ) : filteredTrades.length === 0 ? (
        <Card data-testid="analytics-empty-state" sx={{ py: 6, textAlign: 'center', mb: 3 }}>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              No Closed Trades Match Your Filters
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Try widening your date range, clearing symbol filters, or switching outcome criteria.
            </Typography>
            <Button variant="outlined" startIcon={<FilterAltOffIcon />} onClick={handleResetFilters}>
              Reset All Filters
            </Button>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* Internal Section Tabs */}
          <Box sx={{ mb: 2.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5 }}>
            <SegmentedTabs
              ariaLabel="Analytics section tabs"
              dataTestId="analytics-section-tabs"
              value={activeTab}
              onChange={setActiveTab}
              options={[
                { value: 'overview', label: 'Overview', color: 'primary', testId: 'analytics-tab-overview' },
                { value: 'attribution', label: 'Attribution', color: 'primary', testId: 'analytics-tab-attribution' },
                { value: 'ledger', label: `Trade Ledger (${sortedTrades.length})`, color: 'primary', testId: 'analytics-tab-ledger' },
              ]}
            />
          </Box>

          {/* TAB 1: OVERVIEW */}
          {activeTab === 'overview' && (
            <>
              {/* Secondary KPI Strip (Phase 2) */}
              <Box
                data-testid="analytics-extended-kpis"
                sx={{
                  display: 'grid',
                  gridTemplateColumns: {
                    xs: 'repeat(2, minmax(0, 1fr))',
                    sm: 'repeat(3, minmax(0, 1fr))',
                    lg: 'repeat(6, minmax(0, 1fr))',
                  },
                  gap: 1.5,
                  mb: 3,
                }}
              >
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>EXPECTANCY / TRADE</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: extMetrics.expectancy >= 0 ? tokens.success.main : tokens.error.main }}>
                      {formatUsd(extMetrics.expectancy, true)}
                    </Typography>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>MAX DRAWDOWN</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: tokens.error.main }}>
                      {formatUsd(extMetrics.maxDrawdownUsd, true)}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" sx={TABULAR_NUMS_SX}>
                      {extMetrics.maxDrawdownPct.toFixed(2)}% of cost
                    </Typography>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>BEST TRADE</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: tokens.success.main }}>
                      {extMetrics.bestTrade ? formatUsd(extMetrics.bestTrade.pnl, true) : '—'}
                    </Typography>
                    <Typography variant="caption" color="text.secondary">{extMetrics.bestTrade?.symbol || '—'}</Typography>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>WORST TRADE</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: tokens.error.main }}>
                      {extMetrics.worstTrade ? formatUsd(extMetrics.worstTrade.pnl, true) : '—'}
                    </Typography>
                    <Typography variant="caption" color="text.secondary">{extMetrics.worstTrade?.symbol || '—'}</Typography>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>AVG HOLD (W / L)</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, fontSize: '0.92rem' }}>
                      {formatDurationSeconds(extMetrics.avgHoldWinSec)} / {formatDurationSeconds(extMetrics.avgHoldLossSec)}
                    </Typography>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                    <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>MAX STREAK (W / L)</Typography>
                    <Typography variant="subtitle1" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700 }}>
                      <Box component="span" sx={{ color: tokens.success.main }}>{extMetrics.maxWinStreak}W</Box>
                      {' / '}
                      <Box component="span" sx={{ color: tokens.error.main }}>{extMetrics.maxLossStreak}L</Box>
                    </Typography>
                    <Typography variant="caption" color="text.secondary">
                      Now: {extMetrics.currentStreakCount}{extMetrics.currentStreakType === 'WIN' ? 'W' : extMetrics.currentStreakType === 'LOSS' ? 'L' : 'E'}
                    </Typography>
                  </CardContent>
                </Card>
              </Box>

              {/* Charts Grid */}
              <Grid container spacing={2.5} sx={{ mb: 3 }}>
                <Grid item xs={12} lg={6}>
                  <Card data-testid="chart-equity-curve" sx={{ height: '100%' }}>
                    <CardContent>
                      <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>
                        Cumulative P/L Equity Curve
                      </Typography>
                      <EquityCurveChart data={equityCurve} isDark={isDark} />
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12} lg={6}>
                  <Card data-testid="chart-period-pnl" sx={{ height: '100%' }}>
                    <CardContent>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
                        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                          {periodGranularity === 'monthly' ? 'Monthly' : 'Daily'} P/L Breakdown
                        </Typography>
                        <SegmentedTabs
                          ariaLabel="P/L breakdown granularity"
                          size="sm"
                          value={periodGranularity}
                          onChange={setPeriodGranularity}
                          options={[
                            { value: 'daily', label: 'Daily', color: 'neutral' },
                            { value: 'monthly', label: 'Monthly', color: 'neutral' },
                          ]}
                        />
                      </Box>
                      <PeriodPnlBarChart
                        series={periodSeries}
                        isDark={isDark}
                        isMonthly={periodGranularity === 'monthly'}
                        onSelectDate={setSelectedRetroDate}
                      />
                      {selectedRetroDate && periodGranularity === 'daily' && (
                        <Box sx={{ mt: 1, display: 'flex', alignItems: 'center', gap: 1 }}>
                          <Chip
                            data-testid="retro-deeplink-chip"
                            size="small"
                            color="primary"
                            variant="outlined"
                            clickable
                            icon={<OpenInNewIcon sx={{ fontSize: 14 }} />}
                            label={`View Retrospective (${selectedRetroDate})`}
                            onClick={() => {
                              window.location.hash = `#/retrospective?date=${encodeURIComponent(selectedRetroDate)}`;
                            }}
                          />
                        </Box>
                      )}
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12}>
                  <Card data-testid="chart-drawdown-curve">
                    <CardContent>
                      <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>
                        Drawdown Curve (Underwater $)
                      </Typography>
                      <DrawdownCurveChart data={drawdownCurve} isDark={isDark} />
                    </CardContent>
                  </Card>
                </Grid>
              </Grid>
            </>
          )}

          {/* TAB 2: ATTRIBUTION */}
          {activeTab === 'attribution' && (
            <Grid container spacing={2.5} sx={{ mb: 3 }}>
              <Grid item xs={12} md={4}>
                <DimensionBreakdownCard
                  title="Mode (DAY vs SWING)"
                  items={modeBreakdown}
                  tokens={tokens}
                  testId="attribution-mode-card"
                  activeValue={modeFilter !== 'ALL' ? modeFilter : null}
                  onRowClick={(val) => {
                    if (val === 'DAY' || val === 'SWING') {
                      setModeFilter((prev) => (prev === val ? 'ALL' : val));
                    }
                  }}
                />
              </Grid>
              <Grid item xs={12} md={4}>
                <DimensionBreakdownCard
                  title="Side (LONG vs SHORT)"
                  items={sideBreakdown}
                  tokens={tokens}
                  testId="attribution-side-card"
                  activeValue={sideFilter !== 'ALL' ? sideFilter : null}
                  onRowClick={(val) => {
                    if (val === 'LONG' || val === 'SHORT') {
                      setSideFilter((prev) => (prev === val ? 'ALL' : val));
                    }
                  }}
                />
              </Grid>
              <Grid item xs={12} md={4}>
                <DimensionBreakdownCard
                  title="Source (Auto vs Manual)"
                  items={sourceBreakdown}
                  tokens={tokens}
                  testId="attribution-source-card"
                  activeValue={sourceFilter === 'MANUAL' ? 'Manual' : sourceFilter === 'AUTOMATED' ? 'Auto' : null}
                  onRowClick={(val) => {
                    const mapped = val === 'Manual' ? 'MANUAL' : 'AUTOMATED';
                    setSourceFilter((prev) => (prev === mapped ? 'ALL' : mapped));
                  }}
                />
              </Grid>

              {/* P/L by Symbol (click to cross-filter) */}
              <Grid item xs={12} lg={6}>
                <Card data-testid="chart-symbol-pnl" sx={{ height: '100%' }}>
                  <CardContent>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2, gap: 1 }}>
                      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                        P/L by Symbol ({showAllSymbols ? `All ${symbolRanking.length}` : symbolSplit.hasSplit ? 'Top 5 & Worst 5' : symbolRanking.length})
                      </Typography>
                      {symbolSplit.hasSplit && (
                        <Button
                          size="small"
                          variant="text"
                          onClick={() => setShowAllSymbols((prev) => !prev)}
                          data-testid="toggle-all-symbols-btn"
                        >
                          {showAllSymbols ? 'Show Top & Worst' : `Show All (${symbolRanking.length})`}
                        </Button>
                      )}
                    </Box>
                    <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1.5 }}>
                      Click any symbol to filter
                    </Typography>
                    <Stack spacing={1.25}>
                      {(() => {
                        const renderSymbolRow = (item) => {
                          const pctWidth = Math.max(4, Math.round((Math.abs(item.pnl) / maxSymbolAbs) * 100));
                          const isPos = item.pnl >= 0;
                          const isSelected = selectedSymbols.includes(normalizeSymbol(item.symbol));
                          return (
                            <Box
                              key={item.symbol}
                              role="button"
                              tabIndex={0}
                              data-testid={`symbol-row-${item.symbol}`}
                              onClick={() => handleToggleSymbolFilter(item.symbol)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter' || e.key === ' ') {
                                  e.preventDefault();
                                  handleToggleSymbolFilter(item.symbol);
                                }
                              }}
                              sx={{
                                cursor: 'pointer',
                                px: 0.75,
                                py: 0.5,
                                borderRadius: 1,
                                bgcolor: isSelected ? tokens.primary.soft : 'transparent',
                                '&:hover': { bgcolor: tokens.surface.hover },
                                '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: 1 },
                              }}
                            >
                              <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.25 }}>
                                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                                  {item.symbol}{' '}
                                  <Typography component="span" variant="caption" color="text.secondary">
                                    ({item.tradesCount} {item.tradesCount === 1 ? 'trade' : 'trades'})
                                  </Typography>
                                </Typography>
                                <Typography
                                  variant="body2"
                                  sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: isPos ? tokens.success.main : tokens.error.main }}
                                >
                                  {formatUsd(item.pnl, true)}
                                </Typography>
                              </Box>
                              <Box sx={{ width: '100%', height: 8, bgcolor: isDark ? 'rgba(255,255,255,0.06)' : 'rgba(67,89,113,0.08)', borderRadius: 1 }}>
                                <Box
                                  sx={{
                                    width: `${pctWidth}%`,
                                    height: '100%',
                                    bgcolor: isPos ? tokens.success.main : tokens.error.main,
                                    borderRadius: 1,
                                  }}
                                />
                              </Box>
                            </Box>
                          );
                        };

                        if (showAllSymbols || !symbolSplit.hasSplit) {
                          return symbolRanking.map(renderSymbolRow);
                        }

                        return (
                          <>
                            <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }} data-testid="symbols-top-heading">
                              TOP 5 PERFORMERS
                            </Typography>
                            {symbolSplit.top.map(renderSymbolRow)}
                            <Divider data-testid="symbols-split-divider" sx={{ my: 0.5 }}>
                              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }}>
                                WORST 5 PERFORMERS
                              </Typography>
                            </Divider>
                            {symbolSplit.worst.map(renderSymbolRow)}
                          </>
                        );
                      })()}
                    </Stack>
                  </CardContent>
                </Card>
              </Grid>

              {/* Win/Loss & Exit Reason (click to cross-filter) */}
              <Grid item xs={12} lg={6}>
                <Card data-testid="chart-exit-distribution" sx={{ height: '100%' }}>
                  <CardContent>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 0.5 }}>
                      Win/Loss &amp; Exit Reason Distribution
                    </Typography>
                    <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1.5 }}>
                      Click any exit reason to filter
                    </Typography>

                    <Box sx={{ mb: 2.5 }}>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 0.5 }}>
                        <Typography variant="caption" sx={{ color: tokens.success.main, fontWeight: 700 }}>
                          Winners: {kpis.winnersCount} ({kpis.winRate.toFixed(1)}%)
                        </Typography>
                        <Typography variant="caption" sx={{ color: tokens.error.main, fontWeight: 700 }}>
                          Losers: {kpis.losersCount} (
                          {kpis.totalTrades > 0 ? ((kpis.losersCount / kpis.totalTrades) * 100).toFixed(1) : '0.0'}%)
                        </Typography>
                      </Box>
                      <Box sx={{ display: 'flex', height: 10, borderRadius: 1, overflow: 'hidden', bgcolor: 'action.hover' }}>
                        <Box sx={{ width: `${kpis.winRate}%`, bgcolor: tokens.success.main }} />
                        <Box
                          sx={{
                            width: `${kpis.totalTrades > 0 ? (kpis.losersCount / kpis.totalTrades) * 100 : 0}%`,
                            bgcolor: tokens.error.main,
                          }}
                        />
                      </Box>
                    </Box>

                    <Stack spacing={1.25}>
                      {exitBreakdown.map((item) => {
                        const sharePct = kpis.totalTrades > 0 ? (item.count / kpis.totalTrades) * 100 : 0;
                        const isPos = item.pnl >= 0;
                        const isSelected = exitTriggerFilter === item.trigger;
                        return (
                          <Box
                            key={item.trigger}
                            role="button"
                            tabIndex={0}
                            onClick={() => handleToggleExitTrigger(item.trigger)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                handleToggleExitTrigger(item.trigger);
                              }
                            }}
                            sx={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 2,
                              cursor: 'pointer',
                              px: 0.75,
                              py: 0.5,
                              borderRadius: 1,
                              bgcolor: isSelected ? tokens.primary.soft : 'transparent',
                              '&:hover': { bgcolor: tokens.surface.hover },
                              '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: 1 },
                            }}
                          >
                            <Box sx={{ flex: 1 }}>
                              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                                {item.trigger}
                              </Typography>
                              <Box sx={{ width: '100%', height: 6, mt: 0.5, bgcolor: isDark ? 'rgba(255,255,255,0.06)' : 'rgba(67,89,113,0.08)', borderRadius: 1 }}>
                                <Box sx={{ width: `${sharePct}%`, height: '100%', bgcolor: tokens.primary.main, borderRadius: 1 }} />
                              </Box>
                            </Box>
                            <Box sx={{ textAlign: 'right', minWidth: 110 }}>
                              <Typography variant="body2" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700 }}>
                                {item.count} ({sharePct.toFixed(0)}%)
                              </Typography>
                              <Typography variant="caption" sx={{ ...TABULAR_NUMS_SX, color: isPos ? tokens.success.main : tokens.error.main }}>
                                {formatUsd(item.pnl, true)}
                              </Typography>
                            </Box>
                          </Box>
                        );
                      })}
                    </Stack>
                  </CardContent>
                </Card>
              </Grid>
            </Grid>
          )}

          {/* TAB 3: TRADE LEDGER */}
          {activeTab === 'ledger' && (
            <Card data-testid="trade-ledger-table">
              <CardContent sx={{ pb: 1.5 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5 }}>
                  <Box>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                      Detailed Trade Ledger ({searchQuery.trim() ? `${sortedTrades.length} of ${filteredTrades.length}` : sortedTrades.length})
                    </Typography>
                    <Typography variant="caption" color="text.secondary">
                      Click any row to inspect execution details, slippage, order IDs, and rationale
                    </Typography>
                  </Box>
                  <TextField
                    size="small"
                    placeholder="Search symbol, order ID, rationale..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    inputProps={{ 'data-testid': 'ledger-search-input' }}
                    sx={{ minWidth: { xs: '100%', sm: 280 } }}
                    InputProps={{
                      startAdornment: (
                        <InputAdornment position="start">
                          <SearchIcon fontSize="small" color="action" />
                        </InputAdornment>
                      ),
                      endAdornment: searchQuery ? (
                        <InputAdornment position="end">
                          <IconButton size="small" onClick={() => setSearchQuery('')} aria-label="Clear search">
                            <CloseIcon fontSize="small" />
                          </IconButton>
                        </InputAdornment>
                      ) : null,
                    }}
                  />
                </Box>
              </CardContent>
              <TableContainer sx={{ overflowX: 'auto' }}>
                <Table
                  size="small"
                  sx={{
                    '& .MuiTableCell-root': { px: 1, py: 0.9, fontSize: '0.78rem' },
                    '& .MuiTableCell-root:first-child': { pl: 2 },
                    '& .MuiTableCell-root:last-child': { pr: 2 },
                  }}
                >
                  <TableHead>
                    <TableRow>
                      {[
                        { id: 'exit_date', label: 'Date/Time' },
                        { id: 'symbol', label: 'Symbol' },
                        { id: 'trading_mode', label: 'Mode' },
                        { id: 'source', label: 'Source' },
                        { id: 'entry_price', label: 'Entry / Exit', align: 'right' },
                        { id: 'quantity', label: 'Qty', align: 'right' },
                        { id: 'fees_usd', label: 'Fees ($)', align: 'right' },
                        { id: 'hold_duration', label: 'Hold' },
                        { id: 'net_realized_pnl_usd', label: 'Net P/L ($ / %)', align: 'right' },
                        { id: 'exit_trigger', label: 'Exit Trigger' },
                      ].map((col) => (
                        <TableCell
                          key={col.id}
                          align={col.align || 'left'}
                          sortDirection={sortBy === col.id ? sortDir : false}
                          sx={{ fontWeight: 700, whiteSpace: 'nowrap', fontSize: '0.72rem' }}
                        >
                          <TableSortLabel
                            active={sortBy === col.id}
                            direction={sortBy === col.id ? sortDir : 'asc'}
                            onClick={() => handleSort(col.id)}
                          >
                            {col.label}
                          </TableSortLabel>
                        </TableCell>
                      ))}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {paginatedTrades.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={10} align="center" sx={{ py: 4, color: 'text.secondary' }}>
                          No trades match "{searchQuery}"
                        </TableCell>
                      </TableRow>
                    ) : (
                      paginatedTrades.map((trade, idx) => {
                        const netUsd = getTradeNetPnl(trade);
                        const netPct = getTradeNetPnlPct(trade);
                        const isWin = netUsd > 0;
                        const isLoss = netUsd < 0;
                        const pnlColor = isWin ? tokens.success.main : isLoss ? tokens.error.main : 'text.primary';
                        const srcCat = getTradeSourceCategory(trade);

                        return (
                          <TableRow
                            key={trade.id || idx}
                            hover
                            tabIndex={0}
                            onClick={() => setSelectedTrade(trade)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                setSelectedTrade(trade);
                              }
                            }}
                            sx={{
                              cursor: 'pointer',
                              '&:focus-visible': { outline: `2px solid ${tokens.primary.main}`, outlineOffset: -2 },
                            }}
                            data-testid={`ledger-row-${trade.id || idx}`}
                          >
                            <TableCell sx={{ whiteSpace: 'nowrap' }}>{formatDateTime(trade.exit_date || trade.entry_date)}</TableCell>
                            <TableCell sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                              {trade.symbol}{' '}
                              <Chip label={trade.side || 'LONG'} size="small" variant="outlined" sx={{ ml: 0.25, height: 17, fontSize: '0.62rem' }} />
                            </TableCell>
                            <TableCell>
                              <Chip
                                label={getTradeMode(trade)}
                                size="small"
                                variant={getTradeMode(trade) === 'UNKNOWN' ? 'outlined' : 'filled'}
                                color={getTradeMode(trade) === 'SWING' ? 'info' : 'default'}
                                sx={{ height: 19, fontSize: '0.66rem' }}
                              />
                            </TableCell>
                            <TableCell>
                              <Chip
                                label={srcCat === 'MANUAL' ? 'Manual' : 'Auto'}
                                size="small"
                                variant="outlined"
                                color={srcCat === 'MANUAL' ? 'warning' : 'primary'}
                                sx={{ height: 19, fontSize: '0.66rem' }}
                              />
                            </TableCell>
                            <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, whiteSpace: 'nowrap' }}>
                              ${getTradeEntryPrice(trade).toFixed(2)}
                              <Typography component="span" variant="caption" color="text.secondary" sx={{ mx: 0.5 }}>/</Typography>
                              ${getTradeExitPrice(trade).toFixed(2)}
                            </TableCell>
                            <TableCell align="right" sx={TABULAR_NUMS_SX}>{trade.quantity ?? 0}</TableCell>
                            <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, whiteSpace: 'nowrap', color: 'text.secondary' }}>
                              {formatUsd(Number.isFinite(Number(trade.fees_usd)) ? Number(trade.fees_usd) : 0)}
                            </TableCell>
                            <TableCell sx={{ whiteSpace: 'nowrap' }}>{trade.hold_duration || '-'}</TableCell>
                            <TableCell align="right" sx={{ ...TABULAR_NUMS_SX, fontWeight: 700, color: pnlColor, whiteSpace: 'nowrap' }}>
                              <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4 }}>
                                {isWin && <TrendingUpIcon sx={{ fontSize: 14 }} />}
                                {isLoss && <TrendingDownIcon sx={{ fontSize: 14 }} />}
                                {formatUsd(netUsd, true)}
                              </Box>
                              <Typography component="span" variant="caption" sx={{ ...TABULAR_NUMS_SX, fontWeight: 600, color: pnlColor, ml: 0.5 }}>
                                ({netPct >= 0 ? '+' : ''}{netPct.toFixed(2)}%)
                              </Typography>
                            </TableCell>
                            <TableCell sx={{ whiteSpace: 'nowrap' }}>{getTradeExitTrigger(trade)}</TableCell>
                          </TableRow>
                        );
                      })
                    )}
                  </TableBody>
                </Table>
              </TableContainer>
              <TablePagination
                component="div"
                count={sortedTrades.length}
                page={page}
                onPageChange={(_, newPage) => setPage(newPage)}
                rowsPerPage={rowsPerPage}
                onRowsPerPageChange={(e) => {
                  setRowsPerPage(parseInt(e.target.value, 10));
                  setPage(0);
                }}
                rowsPerPageOptions={[10, 15, 25, 50]}
              />
            </Card>
          )}
        </>
      )}

      <TradeDetailDrawer
        trade={selectedTrade}
        open={Boolean(selectedTrade)}
        onClose={() => setSelectedTrade(null)}
        tokens={tokens}
      />
    </Box>
  );
}
