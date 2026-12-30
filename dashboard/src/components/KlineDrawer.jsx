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
  useTheme,
  useMediaQuery,
  Divider,
  Tooltip,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import RefreshIcon from '@mui/icons-material/Refresh';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import LaunchIcon from '@mui/icons-material/Launch';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import FullscreenIcon from '@mui/icons-material/Fullscreen';
import FullscreenExitIcon from '@mui/icons-material/FullscreenExit';
import BusinessIcon from '@mui/icons-material/Business';
import WbTwilightIcon from '@mui/icons-material/WbTwilight';
import WbSunnyIcon from '@mui/icons-material/WbSunny';
import DarkModeIcon from '@mui/icons-material/DarkMode';
import NightsStayIcon from '@mui/icons-material/NightsStay';
import axios from 'axios';
import { createChart, createSeriesMarkers, ColorType, CandlestickSeries, HistogramSeries, CrosshairMode, LineStyle } from 'lightweight-charts';
import { getMoomooTokens, sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import { buildTradeMarkers, parseNyTimestampToUnix } from '../utils/klineTradeMarkers';
import { computeDailyChangeFromCandles, computeKlineHeaderMetrics } from '../utils/klineHeaderMetrics';
import { getDefaultKlineInterval, getUsMarketSession, getSessionMeta, groupCandlesBySession, getNextKlineCandleLimit, formatNyCrosshairTime, formatNyTickMark } from '../utils/klineSessions';
import { KlineSessionPrimitive } from '../utils/klineSessionPrimitive';
import CompanyInfoDrawer from './CompanyInfoDrawer';
import SegmentedTabs from './SegmentedTabs';

function renderSessionIcon(sessionCode, fontSize = 13, color = 'inherit') {
  switch (sessionCode) {
    case 'PRE':
      return <WbTwilightIcon sx={{ fontSize, color }} />;
    case 'RTH':
      return <WbSunnyIcon sx={{ fontSize, color }} />;
    case 'POST':
      return <DarkModeIcon sx={{ fontSize, color }} />;
    case 'OVN':
      return <NightsStayIcon sx={{ fontSize, color }} />;
    default:
      return null;
  }
}

function formatCandlesForChart(rawCandles, interval) {
  const sortedCandles = [...rawCandles].sort((a, b) => {
    const ta = typeof a.time === 'number' ? a.time : (a.timestamp || new Date(a.time).getTime());
    const tb = typeof b.time === 'number' ? b.time : (b.timestamp || new Date(b.time).getTime());
    return ta - tb;
  });

  const seenTimes = new Set();
  const formattedCandles = [];
  const formattedVolumes = [];

  for (const c of sortedCandles) {
    let timeVal = c.time || c.timestamp;
    if (!timeVal) continue;
    if (typeof timeVal === 'string') {
      if (interval === 'day' && timeVal.includes(' ')) {
        timeVal = timeVal.split(' ')[0];
      } else if (interval !== 'day' && timeVal.includes(' ')) {
        const parsedUnix = parseNyTimestampToUnix(timeVal);
        if (parsedUnix === null) continue;
        timeVal = parsedUnix;
      }
    }
    const timeKey = String(timeVal);
    if (seenTimes.has(timeKey)) continue;
    seenTimes.add(timeKey);

    formattedCandles.push({
      time: timeVal,
      open: Number(c.open),
      high: Number(c.high),
      low: Number(c.low),
      close: Number(c.close),
    });

    const isUp = Number(c.close) >= Number(c.open);
    formattedVolumes.push({
      time: timeVal,
      value: Number(c.volume || 0),
      color: isUp ? 'rgba(40, 199, 111, 0.45)' : 'rgba(234, 84, 85, 0.45)',
    });
  }

  return { formattedCandles, formattedVolumes };
}

function formatVol(val) {
  const n = Number(val || 0);
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n > 0 ? n.toFixed(0) : '0';
}

const TIMEFRAMES = [
  { label: '1D', value: 'day' },
  { label: '15M', value: '15m' },
  { label: '5M', value: '5m' },
  { label: '1M', value: '1m' },
];

export function KlineDrawer({ open, onClose, stock, tradingMode = null }) {
  const theme = useTheme();
  const isSmallHeight = useMediaQuery('(max-height: 560px)');
  const isMobilePortrait = useMediaQuery(theme.breakpoints.down('sm')) && !isSmallHeight;
  const isMobileLandscape = isSmallHeight;
  const isMobile = isMobilePortrait || isMobileLandscape;
  const isDark = theme.palette.mode === 'dark';

  const defaultInterval = getDefaultKlineInterval(tradingMode);
  const [interval, setInterval] = useState(defaultInterval);
  const [companyInfoOpen, setCompanyInfoOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [klineData, setKlineData] = useState(null);
  const [errorMsg, setErrorMsg] = useState(null);
  const [hoverOhlc, setHoverOhlc] = useState(null);
  const [isMaximized, setIsMaximized] = useState(false);
  const [zoomMode, setZoomMode] = useState('40');
  const [visibleCandleCount, setVisibleCandleCount] = useState(40);
  const [filledOrders, setFilledOrders] = useState([]);
  const [showTrades, setShowTrades] = useState(true);
  const [tradeMarkerMeta, setTradeMarkerMeta] = useState({ matchedCount: 0, outOfRangeCount: 0 });
  const [dailyChangeCache, setDailyChangeCache] = useState({ symbol: null, changePct: null });
  const [hasOvnCandles, setHasOvnCandles] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);

  const chartContainerRef = useRef(null);
  const chartInstanceRef = useRef(null);
  const candleSeriesRef = useRef(null);
  const volumeSeriesRef = useRef(null);
  const seriesMarkersRef = useRef(null);
  const sessionPrimitiveRef = useRef(null);
  const formattedCandlesRef = useRef([]);
  const klineDataRef = useRef(null);
  const filledOrdersRef = useRef([]);
  const showTradesRef = useRef(true);
  const candleLimitRef = useRef(150);
  const lastRequestedLimitRef = useRef(150);
  const hasMoreCandlesRef = useRef(false);
  const loadingMoreRef = useRef(false);
  const shiftingRangeRef = useRef(false);
  const shiftTimerRef = useRef(null);
  const fetchMoreRef = useRef(null);
  const ordersReqIdRef = useRef(0);
  const klineReqIdRef = useRef(0);
  const markersDataRef = useRef({ markers: [], byCandleTime: new Map() });
  const activeSubRef = useRef({ symbol: null, interval: null });
  const programmaticModeRef = useRef('40');
  const wasOpenRef = useRef(false);
  const openingSyncPendingRef = useRef(false);

  // Keep interval synced to mode default while closed, and block stale fetch on initial open
  useEffect(() => {
    const nextDefault = getDefaultKlineInterval(tradingMode);
    if (!open) {
      openingSyncPendingRef.current = false;
      setInterval((prev) => (prev === nextDefault ? prev : nextDefault));
    } else if (!wasOpenRef.current) {
      if (interval !== nextDefault) {
        openingSyncPendingRef.current = true;
        setInterval(nextDefault);
      } else {
        openingSyncPendingRef.current = false;
      }
    } else if (openingSyncPendingRef.current && interval === nextDefault) {
      openingSyncPendingRef.current = false;
    }
    wasOpenRef.current = open;
  }, [open, tradingMode, interval]);

  const getCandleCountLabel = () => {
    const total = klineData?.candles?.length || 0;
    if (total === 0) return '0 candles';
    if (zoomMode === 'all') {
      return `${total} candles`;
    }
    if (zoomMode === '40') {
      if (total <= 40) return `${total} candles`;
      return `40 / ${total} candles`;
    }
    // zoomMode === 'custom'
    const count = Math.min(total, Math.max(0, visibleCandleCount));
    if (count >= total) return `${total} candles`;
    return `${count} / ${total} candles`;
  };

  const handleShowRecent = () => {
    if (!chartInstanceRef.current || !klineData?.candles?.length) return;
    programmaticModeRef.current = '40';
    setZoomMode('40');
    const total = klineData.candles.length;
    if (total < 10) {
      chartInstanceRef.current.timeScale().setVisibleLogicalRange({
        from: -15,
        to: 15,
      });
    } else {
      chartInstanceRef.current.timeScale().setVisibleLogicalRange({
        from: Math.max(0, total - (isMobile ? 25 : 42)),
        to: total + 2,
      });
    }
    setVisibleCandleCount(Math.min(total, 40));
  };

  const handleFitAll = () => {
    if (!chartInstanceRef.current) return;
    programmaticModeRef.current = 'all';
    setZoomMode('all');
    chartInstanceRef.current.timeScale().fitContent();
    if (klineData?.candles?.length) {
      setVisibleCandleCount(klineData.candles.length);
    }
  };

  const handleZoomIn = () => {
    if (!chartInstanceRef.current) return;
    programmaticModeRef.current = null;
    setZoomMode('custom');
    const ts = chartInstanceRef.current.timeScale();
    const current = ts.options().barSpacing || 14;
    ts.applyOptions({ barSpacing: Math.min(50, current * 1.35) });
  };

  const handleZoomOut = () => {
    if (!chartInstanceRef.current) return;
    programmaticModeRef.current = null;
    setZoomMode('custom');
    const ts = chartInstanceRef.current.timeScale();
    const current = ts.options().barSpacing || 14;
    ts.applyOptions({ barSpacing: Math.max(3, current * 0.72) });
  };

  const symbol = stock?.symbol || '';
  const companyName = stock?.name || stock?.company_name || 'US Equities';
  const headerMetrics = computeKlineHeaderMetrics({
    stock,
    klineData,
    interval,
    cachedDailyChangePct: dailyChangeCache.symbol === symbol ? dailyChangeCache.changePct : null,
  });
  const price = headerMetrics.price;
  const changePct = headerMetrics.changePct;
  const isPositive = headerMetrics.isPositive;

  // Release subscription when closing or changing stock/timeframe
  const releaseActiveSubscription = async (sym, intv) => {
    if (!sym) return;
    try {
      await axios.post('/api/kline/release', {
        symbol: sym,
        interval: intv || 'day',
      });
    } catch (err) {
      // Ignore background release error
    }
  };

  const resetPaginationState = () => {
    if (shiftTimerRef.current) {
      clearTimeout(shiftTimerRef.current);
      shiftTimerRef.current = null;
    }
    candleLimitRef.current = 150;
    lastRequestedLimitRef.current = 150;
    hasMoreCandlesRef.current = false;
    loadingMoreRef.current = false;
    shiftingRangeRef.current = false;
    setLoadingMore(false);
  };

  klineDataRef.current = klineData;
  filledOrdersRef.current = filledOrders;
  showTradesRef.current = showTrades;

  const fetchKline = async (sym, intv) => {
    const reqId = ++klineReqIdRef.current;
    if (!sym) return;
    resetPaginationState();
    setLoading(true);
    setErrorMsg(null);

    try {
      const res = await axios.get('/api/kline', {
        params: {
          symbol: sym,
          interval: intv,
          num: 150,
        },
      });
      if (klineReqIdRef.current !== reqId) return;
      const data = res.data;
      setKlineData(data);
      activeSubRef.current = { symbol: sym, interval: intv };
      hasMoreCandlesRef.current = (
        data?.status === 'HEALTHY' &&
        Array.isArray(data.candles) &&
        data.candles.length >= 150
      );
      if (intv === 'day' && data.status === 'HEALTHY' && Array.isArray(data.candles)) {
        const computedDailyPct = computeDailyChangeFromCandles(data.candles);
        setDailyChangeCache({ symbol: sym, changePct: computedDailyPct });
      }

      if (data.status !== 'HEALTHY') {
        setErrorMsg(data.error || 'Moomoo K-Line Chart Data Unavailable');
      }
    } catch (err) {
      if (klineReqIdRef.current !== reqId) return;
      const msg = err.response?.data?.error || err.message || 'Server connection error';
      setErrorMsg(msg);
      setKlineData({
        status: 'UNAVAILABLE',
        connected: false,
        opend_status: 'DISCONNECTED',
        candles: [],
        error: msg,
      });
    } finally {
      if (klineReqIdRef.current === reqId) {
        setLoading(false);
      }
    }
  };

  const fetchMoreKline = async (sym, intv) => {
    if (!sym || loadingMoreRef.current || !hasMoreCandlesRef.current) return;
    const prevCount = klineDataRef.current?.candles?.length || 0;
    const nextLimit = getNextKlineCandleLimit(candleLimitRef.current, prevCount);
    if (!nextLimit || nextLimit <= lastRequestedLimitRef.current) {
      hasMoreCandlesRef.current = false;
      return;
    }

    const reqId = klineReqIdRef.current;
    loadingMoreRef.current = true;
    lastRequestedLimitRef.current = nextLimit;
    setLoadingMore(true);

    try {
      const res = await axios.get('/api/kline', {
        params: {
          symbol: sym,
          interval: intv,
          num: nextLimit,
          acquire_sub: false,
        },
      });
      if (klineReqIdRef.current !== reqId) return;
      const data = res.data;
      if (data?.status !== 'HEALTHY' || !Array.isArray(data.candles) || data.candles.length === 0) {
        hasMoreCandlesRef.current = false;
        return;
      }

      candleLimitRef.current = nextLimit;
      hasMoreCandlesRef.current = nextLimit < 1000 && data.candles.length >= nextLimit;

      const chart = chartInstanceRef.current;
      const cSeries = candleSeriesRef.current;
      const vSeries = volumeSeriesRef.current;
      if (chart && cSeries && vSeries) {
        const prevRange = chart.timeScale().getVisibleLogicalRange();
        const prevFirstTime = formattedCandlesRef.current[0]?.time;
        const { formattedCandles, formattedVolumes } = formatCandlesForChart(data.candles, intv);

        let prependedCount = 0;
        if (prevFirstTime !== undefined) {
          prependedCount = formattedCandles.filter((c) => c.time < prevFirstTime).length;
        }

        shiftingRangeRef.current = true;
        cSeries.setData(formattedCandles);
        vSeries.setData(formattedVolumes);
        formattedCandlesRef.current = formattedCandles;

        if (intv !== 'day' && sessionPrimitiveRef.current) {
          const sessionSegments = groupCandlesBySession(formattedCandles);
          setHasOvnCandles(sessionSegments.some((s) => s.session === 'OVN'));
          sessionPrimitiveRef.current.update(sessionSegments, isDark);
        }

        if (seriesMarkersRef.current) {
          const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
          const markerResult = buildTradeMarkers(
            formattedCandles,
            filledOrdersRef.current,
            sym,
            intv,
            { buyColor: tokens.success.main, sellColor: tokens.error.main }
          );
          markersDataRef.current = markerResult;
          setTradeMarkerMeta({
            matchedCount: markerResult.matchedCount,
            outOfRangeCount: markerResult.outOfRangeCount,
          });
          seriesMarkersRef.current.setMarkers(
            showTradesRef.current ? markerResult.markers : []
          );
        }

        if (prevRange && prependedCount > 0) {
          chart.timeScale().setVisibleLogicalRange({
            from: prevRange.from + prependedCount,
            to: prevRange.to + prependedCount,
          });
        }
        if (shiftTimerRef.current) {
          clearTimeout(shiftTimerRef.current);
        }
        shiftTimerRef.current = setTimeout(() => {
          shiftingRangeRef.current = false;
          shiftTimerRef.current = null;
        }, 120);
      }

      setKlineData(data);
      if (intv === 'day') {
        const computedDailyPct = computeDailyChangeFromCandles(data.candles);
        setDailyChangeCache({ symbol: sym, changePct: computedDailyPct });
      }
    } catch (err) {
      if (klineReqIdRef.current !== reqId) return;
      console.warn(`[KlineDrawer] Failed to load older candles for ${sym} (${intv}):`, err.message);
      hasMoreCandlesRef.current = false;
    } finally {
      if (klineReqIdRef.current === reqId) {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      }
    }
  };
  fetchMoreRef.current = fetchMoreKline;

  const fetchFilledOrders = async (sym) => {
    const reqId = ++ordersReqIdRef.current;
    if (!sym) {
      setFilledOrders([]);
      return;
    }
    try {
      const params = new URLSearchParams({
        symbol: sym,
        status: 'FILLED',
        limit: '500',
      });
      const res = await apiFetch(`/api/agents/orders?${params.toString()}`);
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      if (ordersReqIdRef.current !== reqId) return;
      const list = Array.isArray(data?.orders) ? data.orders : [];
      setFilledOrders(list);
    } catch (err) {
      if (ordersReqIdRef.current !== reqId) return;
      console.warn(`[KlineDrawer] Failed to fetch filled orders for ${sym}:`, err.message);
      setFilledOrders([]);
    }
  };

  useEffect(() => {
    if (open && symbol) {
      setFilledOrders([]);
      setTradeMarkerMeta({ matchedCount: 0, outOfRangeCount: 0 });
      setDailyChangeCache((prev) => (prev.symbol === symbol ? prev : { symbol: null, changePct: null }));
      fetchFilledOrders(symbol);
    } else if (!open) {
      ordersReqIdRef.current += 1;
      setFilledOrders([]);
      setTradeMarkerMeta({ matchedCount: 0, outOfRangeCount: 0 });
      setDailyChangeCache({ symbol: null, changePct: null });
    }
  }, [open, symbol]);

  useEffect(() => {
    if (open && symbol) {
      // Wait one tick if opening transition is still syncing interval to mode default
      if (openingSyncPendingRef.current) {
        return;
      }
      // Release previous active subscription when switching timeframe or symbol
      if (
        activeSubRef.current.symbol &&
        (activeSubRef.current.symbol !== symbol || activeSubRef.current.interval !== interval)
      ) {
        if (activeSubRef.current.symbol !== symbol) {
          setKlineData(null);
        }
        releaseActiveSubscription(activeSubRef.current.symbol, activeSubRef.current.interval);
        activeSubRef.current = { symbol: null, interval: null };
      }
      fetchKline(symbol, interval);
    } else if (!open && activeSubRef.current.symbol) {
      // Invalidate any in-flight kline fetch and release subscription when drawer closes
      klineReqIdRef.current += 1;
      releaseActiveSubscription(activeSubRef.current.symbol, activeSubRef.current.interval);
      activeSubRef.current = { symbol: null, interval: null };
      setKlineData(null);
      setErrorMsg(null);
      setCompanyInfoOpen(false);
    } else if (!open) {
      klineReqIdRef.current += 1;
    }
  }, [open, symbol, interval]);

  // Cleanup subscription on unmount
  useEffect(() => {
    return () => {
      if (activeSubRef.current.symbol) {
        releaseActiveSubscription(activeSubRef.current.symbol, activeSubRef.current.interval);
        activeSubRef.current = { symbol: null, interval: null };
      }
    };
  }, []);

  // Handle tab close / reload / pagehide via sendBeacon / keepalive fetch
  useEffect(() => {
    const handleUnload = () => {
      const cur = activeSubRef.current;
      if (cur && cur.symbol) {
        const payload = JSON.stringify({
          symbol: cur.symbol,
          interval: cur.interval || 'day',
        });
        if (navigator.sendBeacon) {
          const blob = new Blob([payload], { type: 'application/json' });
          navigator.sendBeacon('/api/kline/release', blob);
        } else {
          apiFetch('/api/kline/release', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: payload,
            keepalive: true,
          }).catch(() => {});
        }
      }
    };

    window.addEventListener('pagehide', handleUnload);
    window.addEventListener('beforeunload', handleUnload);
    return () => {
      window.removeEventListener('pagehide', handleUnload);
      window.removeEventListener('beforeunload', handleUnload);
    };
  }, []);

  // Handle drawer close
  const handleClose = () => {
    klineReqIdRef.current += 1;
    ordersReqIdRef.current += 1;
    if (activeSubRef.current.symbol) {
      releaseActiveSubscription(activeSubRef.current.symbol, activeSubRef.current.interval);
      activeSubRef.current = { symbol: null, interval: null };
    }
    setKlineData(null);
    setDailyChangeCache({ symbol: null, changePct: null });
    setErrorMsg(null);
    setCompanyInfoOpen(false);
    resetPaginationState();
    setZoomMode('40');
    setVisibleCandleCount(40);
    programmaticModeRef.current = '40';
    onClose();
  };

  // Stable flag so loadingMore in-place updates never tear down and recreate the chart
  const hasHealthyChart = !loading && klineData?.status === 'HEALTHY' && Array.isArray(klineData.candles) && klineData.candles.length > 0;

  // Render TradingView Lightweight Chart
  useEffect(() => {
    const activeData = klineDataRef.current;
    if (!open || loading || !hasHealthyChart || !chartContainerRef.current) return;
    if (!activeData || activeData.status !== 'HEALTHY' || !Array.isArray(activeData.candles) || activeData.candles.length === 0) {
      return;
    }

    // Clean up existing chart
    if (chartInstanceRef.current) {
      chartInstanceRef.current.remove();
      chartInstanceRef.current = null;
    }

    const container = chartContainerRef.current;
    const initialHeight = container.clientHeight > 0
      ? container.clientHeight
      : (isSmallHeight ? 220 : isMobilePortrait ? 280 : 460);
    const chartHeight = Math.max(160, initialHeight);
    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const isIntraday = interval !== 'day';
    const candleScaleMargins = {
      top: isIntraday ? 0.13 : 0.08,
      bottom: 0.22,
    };
    const chart = createChart(container, {
      width: container.clientWidth || 590,
      height: chartHeight,
      layout: {
        background: {
          type: ColorType.Solid,
          color: isDark ? '#121316' : '#FFFFFF',
        },
        textColor: tokens.surface.textSecondary,
        fontSize: 12,
        fontFamily: "'Public Sans', -apple-system, BlinkMacSystemFont, sans-serif",
        attributionLogo: false,
      },
      grid: {
        vertLines: {
          color: isDark ? 'rgba(42, 45, 53, 0.7)' : 'rgba(229, 231, 235, 0.8)',
          style: LineStyle.Dotted,
        },
        horzLines: {
          color: isDark ? 'rgba(42, 45, 53, 0.7)' : 'rgba(229, 231, 235, 0.8)',
          style: LineStyle.Dotted,
        },
      },
      rightPriceScale: {
        borderColor: tokens.surface.border,
        scaleMargins: candleScaleMargins,
      },
      timeScale: {
        borderColor: tokens.surface.border,
        timeVisible: interval !== 'day',
        secondsVisible: false,
        barSpacing: 14,
        minBarSpacing: 4,
        rightOffset: 6,
        ...(interval !== 'day'
          ? {
              tickMarkFormatter: (time) => formatNyTickMark(time),
            }
          : {}),
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: 'rgba(255, 107, 0, 0.65)',
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor: '#FF6B00',
        },
        horzLine: {
          color: 'rgba(255, 107, 0, 0.65)',
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor: '#FF6B00',
        },
      },
    });

    chartInstanceRef.current = chart;

    // Candlestick Series - Moomoo high-contrast market colors
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: tokens.success.main,
      downColor: tokens.error.main,
      borderVisible: true,
      borderUpColor: tokens.success.main,
      borderDownColor: tokens.error.main,
      wickVisible: true,
      wickUpColor: tokens.success.main,
      wickDownColor: tokens.error.main,
      priceFormat: {
        type: 'price',
        precision: 2,
        minMove: 0.01,
      },
    });

    // Volume Series - dedicated volume scale without price axis ticks
    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'vol_scale',
    });

    chart.priceScale('vol_scale').applyOptions({
      scaleMargins: {
        top: 0.82,
        bottom: 0,
      },
      visible: false,
    });

    candleSeries.priceScale().applyOptions({
      scaleMargins: candleScaleMargins,
    });

    // Format candles for lightweight-charts (reusable helper shared with loadingMore)
    const { formattedCandles, formattedVolumes } = formatCandlesForChart(activeData.candles, interval);

    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;
    candleSeries.setData(formattedCandles);
    volumeSeries.setData(formattedVolumes);
    formattedCandlesRef.current = formattedCandles;

    // Attach Moomoo-style Sunrise / Sun / Moon intraday session primitive
    if (isIntraday) {
      const sessionSegments = groupCandlesBySession(formattedCandles);
      setHasOvnCandles(sessionSegments.some((s) => s.session === 'OVN'));
      const primitive = new KlineSessionPrimitive(sessionSegments, isDark);
      candleSeries.attachPrimitive(primitive);
      sessionPrimitiveRef.current = primitive;
    } else {
      setHasOvnCandles(false);
    }

    // Initialize series markers plugin; marker data syncs in dedicated effect
    // so async order fetches never tear down the chart or reset user zoom.
    const tokensBuy = tokens.success.main;
    const tokensSell = tokens.error.main;
    const initialMarkers = buildTradeMarkers(
      formattedCandles,
      filledOrders,
      symbol,
      interval,
      { buyColor: tokensBuy, sellColor: tokensSell }
    );
    markersDataRef.current = initialMarkers;
    setTradeMarkerMeta({
      matchedCount: initialMarkers.matchedCount,
      outOfRangeCount: initialMarkers.outOfRangeCount,
    });
    seriesMarkersRef.current = createSeriesMarkers(
      candleSeries,
      showTrades ? initialMarkers.markers : []
    );

    // Initial comfortable zoom showing the latest 40 candles (or natural spacing if < 10 candles)
    const totalBars = formattedCandles.length;
    programmaticModeRef.current = '40';
    setZoomMode('40');
    setVisibleCandleCount(Math.min(totalBars, 40));

    if (totalBars > 0) {
      if (totalBars < 10) {
        chart.timeScale().setVisibleLogicalRange({
          from: -15,
          to: 15,
        });
      } else {
        const visibleCount = Math.min(totalBars, isMobile ? 25 : 42);
        chart.timeScale().setVisibleLogicalRange({
          from: Math.max(0, totalBars - visibleCount),
          to: totalBars + 2,
        });
      }
    }

    // Subscribe to visible logical range changes to track visible candle count & scroll-load older candles
    const handleRangeChange = (newRange) => {
      if (!newRange) return;
      const curTotal = formattedCandlesRef.current.length;
      const from = Math.max(0, Math.ceil(newRange.from));
      const to = Math.min(curTotal - 1, Math.floor(newRange.to));
      const count = from <= to ? to - from + 1 : 0;
      setVisibleCandleCount(count);

      if (shiftingRangeRef.current) {
        return;
      }

      if (
        newRange.from <= 10 &&
        hasMoreCandlesRef.current &&
        !loadingMoreRef.current &&
        typeof fetchMoreRef.current === 'function'
      ) {
        fetchMoreRef.current(symbol, interval);
      }

      if (programmaticModeRef.current) {
        const activeProgMode = programmaticModeRef.current;
        setTimeout(() => {
          if (programmaticModeRef.current === activeProgMode) {
            programmaticModeRef.current = null;
          }
        }, 150);
      } else {
        setZoomMode('custom');
      }
    };

    chart.timeScale().subscribeVisibleLogicalRangeChange(handleRangeChange);

    // Subscribe to crosshair move for interactive OHLC HUD
    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.time || !param.seriesData) {
        setHoverOhlc(null);
        return;
      }
      const candle = param.seriesData.get(candleSeries);
      const vol = param.seriesData.get(volumeSeries);
      if (candle) {
        const isUp = Number(candle.close) >= Number(candle.open);
        const candleTrades = markersDataRef.current.byCandleTime.get(String(param.time)) || [];
        setHoverOhlc({
          open: Number(candle.open),
          high: Number(candle.high),
          low: Number(candle.low),
          close: Number(candle.close),
          volume: vol?.value || 0,
          color: isUp ? tokens.success.main : tokens.error.main,
          trades: candleTrades,
          session: isIntraday ? getUsMarketSession(param.time) : null,
          timeStr: formatNyCrosshairTime(param.time, interval),
        });
      } else {
        setHoverOhlc(null);
      }
    });

    // Resize observer
    const resizeObserver = new ResizeObserver((entries) => {
      if (!entries || entries.length === 0) return;
      const { width, height } = entries[0].contentRect;
      if (width > 0 && chartInstanceRef.current) {
        chartInstanceRef.current.applyOptions({
          width,
          height: height > 0 ? height : chartHeight,
        });
      }
    });

    resizeObserver.observe(container);

    return () => {
      resizeObserver.disconnect();
      formattedCandlesRef.current = [];
      if (seriesMarkersRef.current) {
        seriesMarkersRef.current.detach();
        seriesMarkersRef.current = null;
      }
      if (sessionPrimitiveRef.current) {
        try {
          candleSeries.detachPrimitive(sessionPrimitiveRef.current);
        } catch (err) {
          // Chart may already be disposing
        }
        sessionPrimitiveRef.current = null;
      }
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      if (chartInstanceRef.current) {
        chartInstanceRef.current.timeScale().unsubscribeVisibleLogicalRangeChange(handleRangeChange);
        chartInstanceRef.current.remove();
        chartInstanceRef.current = null;
      }
    };
  }, [open, loading, hasHealthyChart, isDark, interval, isSmallHeight, isMobileLandscape, isMobilePortrait, symbol]);

  // Sync BUY/SELL markers when orders load or toggle changes without recreating the chart
  useEffect(() => {
    if (!seriesMarkersRef.current || formattedCandlesRef.current.length === 0) return;
    const tokens = getMoomooTokens(isDark ? 'dark' : 'light');
    const markerResult = buildTradeMarkers(
      formattedCandlesRef.current,
      filledOrders,
      symbol,
      interval,
      {
        buyColor: tokens.success.main,
        sellColor: tokens.error.main,
      }
    );
    markersDataRef.current = markerResult;
    setTradeMarkerMeta({
      matchedCount: markerResult.matchedCount,
      outOfRangeCount: markerResult.outOfRangeCount,
    });
    seriesMarkersRef.current.setMarkers(
      showTrades ? markerResult.markers : []
    );
  }, [filledOrders, showTrades, symbol, interval, isDark]);

  const isHealthy = !loading && klineData?.status === 'HEALTHY' && Array.isArray(klineData.candles) && klineData.candles.length > 0;
  const isOtc = !loading && (
    klineData?.error_type === 'OTC_MARKET' ||
    (errorMsg && /OTC/i.test(errorMsg)) ||
    (symbol && symbol.replace(/^US\./, '').length === 5 && (symbol.endsWith('Y') || symbol.endsWith('F')))
  );
  const isOpenDDisconnected = !loading && !isOtc && (
    klineData?.connected === false ||
    klineData?.opend_status === 'DISCONNECTED' ||
    klineData?.opend_status === 'WAIT_LOGIN' ||
    (errorMsg && /OpenD|tidak dapat dihubungi|gateway belum/i.test(errorMsg))
  );
  const isQuotaFull = !loading && !isOtc && !isOpenDDisconnected && Boolean(errorMsg && /Had kuota langganan/i.test(errorMsg));
  const isUnavailable = !loading && (!isHealthy || !!errorMsg);

  const latestCandle = Array.isArray(klineData?.candles) && klineData.candles.length > 0
    ? klineData.candles[klineData.candles.length - 1]
    : null;

  const displayOhlc = hoverOhlc || (latestCandle ? {
    open: Number(latestCandle.open),
    high: Number(latestCandle.high),
    low: Number(latestCandle.low),
    close: Number(latestCandle.close),
    volume: Number(latestCandle.volume || 0),
    session: interval !== 'day' ? getUsMarketSession(latestCandle.time || latestCandle.timestamp || latestCandle.time_str) : null,
    timeStr: formatNyCrosshairTime(latestCandle.time || latestCandle.timestamp || latestCandle.time_str, interval),
    color: Number(latestCandle.close) >= Number(latestCandle.open)
      ? getMoomooTokens(isDark ? 'dark' : 'light').success.main
      : getMoomooTokens(isDark ? 'dark' : 'light').error.main,
  } : null);
  const displaySessionMeta = displayOhlc?.session ? getSessionMeta(displayOhlc.session, isDark) : null;

  return (
    <Drawer
      anchor={isMobilePortrait ? 'bottom' : 'right'}
      open={open}
      onClose={handleClose}
      slotProps={{
        backdrop: {
          sx: { backgroundColor: 'rgba(0, 0, 0, 0.45)' },
        },
      }}
      PaperProps={{
        sx: {
          width: isMobilePortrait ? '100%' : isMobileLandscape ? '100vw' : isMaximized ? '92vw' : 780,
          maxWidth: isMobilePortrait ? '100%' : isMobileLandscape ? '100vw' : isMaximized ? '96vw' : 840,
          height: isMobilePortrait ? 'calc(100dvh - 24px)' : isMobileLandscape ? '100vh' : '100%',
          maxHeight: isMobilePortrait ? 'calc(100dvh - 16px)' : '100%',
          transition: 'width 0.2s ease, max-width 0.2s ease, height 0.2s ease',
          borderTopLeftRadius: isMobilePortrait ? 16 : 0,
          borderTopRightRadius: isMobilePortrait ? 16 : 0,
          backgroundColor: (t) => t.palette.background.paper,
          boxShadow: (t) =>
            t.palette.mode === 'dark'
              ? '-4px 0 24px rgba(0,0,0,0.45)'
              : '-4px 0 24px rgba(67, 89, 113, 0.12)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        },
      }}
    >
      {/* Mobile Portrait Sheet Puller */}
      {isMobilePortrait && (
        <Box
          sx={{
            width: 36,
            height: 4,
            borderRadius: 2,
            backgroundColor: (t) => (t.palette.mode === 'dark' ? 'rgba(255,255,255,0.25)' : 'rgba(0,0,0,0.18)'),
            mx: 'auto',
            mt: 1,
            mb: 0.25,
            flexShrink: 0,
          }}
        />
      )}

      {/* Drawer Header */}
      <Box
        sx={{
          p: isSmallHeight ? 1 : isMobilePortrait ? 1.25 : 2.5,
          px: isSmallHeight ? 1.75 : isMobilePortrait ? 1.75 : 2.5,
          borderBottom: 1,
          borderColor: 'divider',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexShrink: 0,
          backgroundColor: (t) => (t.palette.mode === 'dark' ? 'rgba(255,255,255,0.02)' : '#FAFAFC'),
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
          <Box
            sx={{
              width: isSmallHeight ? 28 : isMobilePortrait ? 34 : 40,
              height: isSmallHeight ? 28 : isMobilePortrait ? 34 : 40,
              borderRadius: isSmallHeight ? 1.5 : 2,
              backgroundColor: sneatTokens.primary.soft,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: sneatTokens.primary.main,
              flexShrink: 0,
            }}
          >
            <ShowChartIcon fontSize={isSmallHeight ? "small" : "medium"} />
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography variant={isSmallHeight ? "subtitle1" : "h6"} sx={{ fontWeight: 800, lineHeight: 1.2 }}>
                {symbol}
              </Typography>
              {isOtc && (
                <Chip
                  size="small"
                  label="OTC"
                  sx={{
                    fontWeight: 700,
                    fontSize: '0.68rem',
                    height: 20,
                    backgroundColor: sneatTokens.info.soft,
                    color: sneatTokens.info.main,
                  }}
                />
              )}
              {stock?.lane && (
                <Chip
                  size="small"
                  label={stock.lane}
                  sx={{
                    fontWeight: 700,
                    fontSize: '0.68rem',
                    height: 20,
                    backgroundColor: String(stock.lane).toUpperCase() === 'MOMENTUM'
                      ? sneatTokens.primary.soft
                      : sneatTokens.warning.soft,
                    color: String(stock.lane).toUpperCase() === 'MOMENTUM'
                      ? sneatTokens.primary.main
                      : sneatTokens.warning.main,
                  }}
                />
              )}
            </Box>
            <Typography
              variant="caption"
              noWrap
              sx={{
                color: 'text.secondary',
                fontWeight: 500,
                display: isSmallHeight ? 'none' : 'block',
                maxWidth: isMobilePortrait ? 220 : 360,
              }}
            >
              {companyName}
            </Typography>
          </Box>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
          <Tooltip title="Company & counter info">
            <IconButton
              size="small"
              onClick={() => setCompanyInfoOpen(true)}
              title="Company info"
              aria-label="Company info"
              data-testid="kline-open-company-info"
            >
              <BusinessIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Reload chart">
            <IconButton
              size="small"
              onClick={() => {
              fetchKline(symbol, interval);
              fetchFilledOrders(symbol);
            }}
              disabled={loading}
              title="Reload chart"
              aria-label="Reload chart"
            >
              <RefreshIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          {!isMobile && (
            <Tooltip title={isMaximized ? "Collapse panel" : "Expand chart panel"}>
              <IconButton
                size="small"
                onClick={() => setIsMaximized(!isMaximized)}
                title={isMaximized ? "Collapse panel" : "Expand chart panel"}
                aria-label={isMaximized ? "Collapse panel" : "Expand chart panel"}
              >
                {isMaximized ? <FullscreenExitIcon fontSize="small" /> : <FullscreenIcon fontSize="small" />}
              </IconButton>
            </Tooltip>
          )}
          <Tooltip title="Close panel">
            <IconButton
              size="small"
              onClick={handleClose}
              title="Close panel"
              aria-label="Close panel"
            >
              <CloseIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      </Box>

      {/* Price Strip & Timeframe Selector Toolbar */}
      <Box
        sx={{
          px: isSmallHeight ? 1.75 : isMobilePortrait ? 2 : 2.5,
          py: isSmallHeight ? 0.6 : isMobilePortrait ? 0.9 : 1.5,
          borderBottom: 1,
          borderColor: 'divider',
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 1.5,
          flexShrink: 0,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
          <Typography
            data-testid="kline-header-price"
            variant={isSmallHeight ? "h6" : isMobilePortrait ? "h6" : "h5"}
            sx={{ fontWeight: 800 }}
          >
            ${Number(price).toFixed(2)}
          </Typography>
          {changePct !== null && (
            <Chip
              data-testid="kline-header-change"
              size="small"
              label={`${isPositive ? '+' : ''}${Number(changePct).toFixed(2)}%`}
              sx={{
                fontWeight: 700,
                fontSize: '0.72rem',
                backgroundColor: isPositive ? sneatTokens.success.soft : sneatTokens.error.soft,
                color: isPositive ? sneatTokens.success.main : sneatTokens.error.main,
                borderRadius: 1,
                height: isSmallHeight ? 20 : 24,
              }}
            />
          )}
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <SegmentedTabs
            ariaLabel="Chart timeframe"
            size="sm"
            height={isSmallHeight ? 26 : 28}
            value={interval}
            onChange={setInterval}
            options={TIMEFRAMES.map((tf) => ({
              value: tf.value,
              label: tf.label,
              color: 'neutral',
              minWidth: isSmallHeight ? 36 : 40,
              sx: {
                px: isSmallHeight ? 1 : isMobilePortrait ? 1.1 : 1.25,
                py: isSmallHeight ? 0.2 : 0.3,
              },
            }))}
          />

          {!isUnavailable && !errorMsg && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <SegmentedTabs
                ariaLabel="Chart zoom controls"
                size="sm"
                height={isSmallHeight ? 26 : 28}
                options={[
                  { value: '40', label: '40 Candles', onClick: handleShowRecent, active: zoomMode === '40', tooltip: 'Focus latest 40 candles', testId: 'kline-zoom-40', minWidth: 'auto', color: 'neutral', sx: { fontSize: '0.72rem', px: 1.25 } },
                  { value: 'all', label: 'All', onClick: handleFitAll, active: zoomMode === 'all', tooltip: 'View all candles (Fit All)', testId: 'kline-zoom-all', minWidth: 'auto', color: 'neutral', sx: { fontSize: '0.72rem', px: 1.25 } },
                  { value: 'in', label: '+', onClick: handleZoomIn, active: false, tooltip: 'Zoom in: fewer candles', testId: 'kline-zoom-in', minWidth: 32, color: 'neutral', sx: { fontSize: '0.82rem', px: 1.25 } },
                  { value: 'out', label: '-', onClick: handleZoomOut, active: false, tooltip: 'Zoom out: more candles', testId: 'kline-zoom-out', minWidth: 32, color: 'neutral', sx: { fontSize: '0.82rem', px: 1.25 } },
                ]}
              />
              {tradeMarkerMeta.matchedCount > 0 && (
                <Tooltip title={showTrades ? 'Hide BUY/SELL trade markers' : 'Show BUY/SELL trade markers'}>
                  <Chip
                    data-testid="kline-trades-toggle"
                    size="small"
                    clickable
                    label={`Trades (${tradeMarkerMeta.matchedCount})`}
                    onClick={() => setShowTrades((prev) => !prev)}
                    sx={{
                      height: isSmallHeight ? 22 : 24,
                      fontSize: '0.7rem',
                      fontWeight: 700,
                      backgroundColor: showTrades ? sneatTokens.success.soft : (isDark ? 'rgba(255,255,255,0.06)' : 'rgba(67, 89, 113, 0.08)'),
                      color: showTrades ? sneatTokens.success.main : 'text.secondary',
                      border: `1px solid ${showTrades ? sneatTokens.success.main : 'transparent'}`,
                    }}
                  />
                </Tooltip>
              )}
              {klineData?.cached && (
                <Chip
                  size="small"
                  label="Cache"
                  sx={{
                    height: 18,
                    fontSize: '0.62rem',
                    backgroundColor: sneatTokens.info.soft,
                    color: sneatTokens.info.main,
                    fontWeight: 600,
                  }}
                />
              )}
              {loadingMore && (
                <Chip
                  data-testid="kline-loading-more"
                  size="small"
                  label="Loading older..."
                  sx={{
                    height: 18,
                    fontSize: '0.62rem',
                    backgroundColor: sneatTokens.warning.soft,
                    color: sneatTokens.warning.main,
                    fontWeight: 600,
                  }}
                />
              )}
              <Typography
                data-testid="kline-candle-count-label"
                variant="caption"
                sx={{
                  color: 'text.secondary',
                  fontSize: '0.7rem',
                  fontWeight: 600,
                  whiteSpace: 'nowrap',
                }}
              >
                {getCandleCountLabel()}
              </Typography>
            </Box>
          )}
        </Box>
      </Box>

      {/* Drawer Body / Chart Area */}
      <Box
        sx={{
          flexGrow: 1,
          p: isSmallHeight ? 1 : isMobilePortrait ? 1.25 : 2,
          display: 'flex',
          flexDirection: 'column',
          position: 'relative',
          overflow: 'hidden',
          minHeight: 0,
        }}
      >
        {loading && (
          <Box
            sx={{
              position: 'absolute',
              top: 0,
              left: 0,
              right: 0,
              bottom: 0,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              backgroundColor: isDark ? 'rgba(43, 44, 64, 0.85)' : 'rgba(255, 255, 255, 0.85)',
              zIndex: 10,
              gap: 2,
            }}
          >
            <CircularProgress size={36} sx={{ color: sneatTokens.primary.main }} />
            <Typography variant="body2" sx={{ fontWeight: 600, color: 'text.secondary' }}>
              Loading K-line data {symbol} ({interval})...
            </Typography>
          </Box>
        )}

        {isUnavailable ? (
          <Box sx={{ p: 2, my: 'auto' }}>
            <Card
              sx={{
                borderRadius: 2,
                border: `1px solid ${
                  isOtc
                    ? sneatTokens.info.main
                    : isOpenDDisconnected
                    ? sneatTokens.warning.main
                    : sneatTokens.error.main
                }`,
                backgroundColor: isDark
                  ? isOtc
                    ? 'rgba(3, 195, 236, 0.08)'
                    : isOpenDDisconnected
                    ? 'rgba(255, 171, 0, 0.08)'
                    : 'rgba(255, 62, 29, 0.08)'
                  : isOtc
                  ? 'rgba(3, 195, 236, 0.06)'
                  : isOpenDDisconnected
                  ? 'rgba(255, 171, 0, 0.06)'
                  : 'rgba(255, 62, 29, 0.06)',
                boxShadow: 'none',
              }}
            >
              <CardContent sx={{ p: 2.5, textAlign: 'center' }}>
                {isOtc ? (
                  <>
                    <InfoOutlinedIcon sx={{ fontSize: 44, color: sneatTokens.info.main, mb: 1 }} />
                    <Typography variant="h6" sx={{ fontWeight: 700, mb: 1, color: sneatTokens.info.main }}>
                      OTC Market Not Supported by Moomoo OpenAPI
                    </Typography>
                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, maxWidth: 440, mx: 'auto', lineHeight: 1.6 }}>
                      Symbol <strong>{symbol}</strong> ({companyName}) trades on the US Over-The-Counter (OTC) market.
                      Moomoo OpenAPI does not provide real-time quote feeds or K-line charts for OTC symbols.
                    </Typography>
                    <Chip
                      size="small"
                      label="US OTC Market · No Moomoo Data Feed"
                      sx={{
                        mb: 2,
                        fontWeight: 700,
                        fontSize: '0.72rem',
                        backgroundColor: sneatTokens.info.soft,
                        color: sneatTokens.info.main,
                      }}
                    />
                    <Typography variant="caption" sx={{ display: 'block', color: 'text.secondary', mb: 2.5 }}>
                      Please select a primary market symbol (NYSE / NASDAQ / AMEX) in the Watchlist to view real-time candlestick charts.
                    </Typography>
                    <Box sx={{ display: 'flex', justifyContent: 'center', gap: 1.5, flexWrap: 'wrap' }}>
                      <Button
                        variant="contained"
                        size="small"
                        onClick={handleClose}
                        sx={{
                          backgroundColor: sneatTokens.primary.main,
                          color: '#fff',
                          fontWeight: 700,
                          textTransform: 'none',
                          '&:hover': { backgroundColor: sneatTokens.primary.dark },
                        }}
                      >
                        Close Panel
                      </Button>
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<LaunchIcon />}
                        href={`https://finance.yahoo.com/quote/${symbol.replace(/^US\./, '')}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        sx={{ textTransform: 'none', fontWeight: 600 }}
                      >
                        View on Yahoo Finance
                      </Button>
                    </Box>
                  </>
                ) : isOpenDDisconnected ? (
                  <>
                    <WarningAmberIcon sx={{ fontSize: 44, color: sneatTokens.warning.main, mb: 1 }} />
                    <Typography variant="h6" sx={{ fontWeight: 700, mb: 1, color: isDark ? '#FFD071' : '#B87A00' }}>
                      Moomoo OpenD Disconnected
                    </Typography>
                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, maxWidth: 420, mx: 'auto' }}>
                      The OpenD daemon connection was lost or the session is not authenticated. Real K-line charts cannot be loaded.
                      No mock candle data is generated under fail-closed principles.
                    </Typography>
                    {errorMsg && (
                      <Chip
                        size="small"
                        label={errorMsg}
                        sx={{
                          mb: 2.5,
                          fontWeight: 600,
                          fontSize: '0.72rem',
                          backgroundColor: 'rgba(255, 62, 29, 0.1)',
                          color: sneatTokens.error.main,
                          maxWidth: '100%',
                          height: 'auto',
                          py: 0.5,
                          '& .MuiChip-label': { whiteSpace: 'normal', textAlign: 'center' },
                        }}
                      />
                    )}
                    <Box sx={{ display: 'flex', justifyContent: 'center', gap: 1.5 }}>
                      <Button
                        variant="contained"
                        size="small"
                        startIcon={<LaunchIcon />}
                        href="/opend"
                        sx={{
                          backgroundColor: sneatTokens.warning.main,
                          color: '#000',
                          fontWeight: 700,
                          textTransform: 'none',
                          '&:hover': { backgroundColor: sneatTokens.warning.dark },
                        }}
                      >
                        Open OpenD Control Panel
                      </Button>
                      <Button
                        variant="outlined"
                        size="small"
                        onClick={() => {
              fetchKline(symbol, interval);
              fetchFilledOrders(symbol);
            }}
                        sx={{ textTransform: 'none', fontWeight: 600 }}
                      >
                        Retry
                      </Button>
                    </Box>
                  </>
                ) : isQuotaFull ? (
                  <>
                    <WarningAmberIcon sx={{ fontSize: 44, color: sneatTokens.warning.main, mb: 1 }} />
                    <Typography variant="h6" sx={{ fontWeight: 700, mb: 1, color: sneatTokens.warning.main }}>
                      OpenD Subscription Quota Full
                    </Typography>
                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, maxWidth: 420, mx: 'auto' }}>
                      Maximum concurrent Moomoo subscription slots reached. Unused slots release automatically after the 60-second hold period expires.
                    </Typography>
                    <Box sx={{ display: 'flex', justifyContent: 'center', gap: 1.5 }}>
                      <Button
                        variant="contained"
                        size="small"
                        onClick={() => {
              fetchKline(symbol, interval);
              fetchFilledOrders(symbol);
            }}
                        sx={{
                          backgroundColor: sneatTokens.primary.main,
                          color: '#fff',
                          fontWeight: 700,
                          textTransform: 'none',
                        }}
                      >
                        Retry
                      </Button>
                      <Button
                        variant="outlined"
                        size="small"
                        onClick={handleClose}
                        sx={{ textTransform: 'none', fontWeight: 600 }}
                      >
                        Close Panel
                      </Button>
                    </Box>
                  </>
                ) : (
                  <>
                    <ErrorOutlineIcon sx={{ fontSize: 44, color: sneatTokens.error.main, mb: 1 }} />
                    <Typography variant="h6" sx={{ fontWeight: 700, mb: 1, color: sneatTokens.error.main }}>
                      K-Line Chart Data Unavailable
                    </Typography>
                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 2, maxWidth: 420, mx: 'auto' }}>
                      Candlestick K-line data for this symbol cannot be loaded from Moomoo OpenAPI at this time.
                    </Typography>
                    {errorMsg && (
                      <Chip
                        size="small"
                        label={errorMsg}
                        sx={{
                          mb: 2.5,
                          fontWeight: 600,
                          fontSize: '0.72rem',
                          backgroundColor: 'rgba(255, 62, 29, 0.1)',
                          color: sneatTokens.error.main,
                          maxWidth: '100%',
                          height: 'auto',
                          py: 0.5,
                          '& .MuiChip-label': { whiteSpace: 'normal', textAlign: 'center' },
                        }}
                      />
                    )}
                    <Box sx={{ display: 'flex', justifyContent: 'center', gap: 1.5 }}>
                      <Button
                        variant="contained"
                        size="small"
                        onClick={() => {
              fetchKline(symbol, interval);
              fetchFilledOrders(symbol);
            }}
                        sx={{
                          backgroundColor: sneatTokens.primary.main,
                          color: '#fff',
                          fontWeight: 700,
                          textTransform: 'none',
                        }}
                      >
                        Retry
                      </Button>
                      <Button
                        variant="outlined"
                        size="small"
                        onClick={handleClose}
                        sx={{ textTransform: 'none', fontWeight: 600 }}
                      >
                        Close Panel
                      </Button>
                    </Box>
                  </>
                )}
              </CardContent>
            </Card>
          </Box>
        ) : (
          <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', flex: 1, minHeight: 0 }}>
            {/* Interactive OHLC HUD Bar */}
            <Box
              sx={{
                mb: isSmallHeight ? 0.75 : isMobilePortrait ? 1 : 1.5,
                px: isSmallHeight ? 1.25 : isMobilePortrait ? 1.25 : 2,
                py: isSmallHeight ? 0.4 : isMobilePortrait ? 0.6 : 1.2,
                borderRadius: 2,
                backgroundColor: isDark ? 'rgba(30, 30, 45, 0.95)' : '#FFFFFF',
                border: (t) => `1px solid ${t.palette.divider}`,
                boxShadow: isDark ? '0 2px 8px rgba(0,0,0,0.3)' : '0 2px 8px rgba(67, 89, 113, 0.05)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: isMobilePortrait ? 'wrap' : 'nowrap',
                gap: isSmallHeight || isMobilePortrait ? 0.75 : 1.5,
                flexShrink: 0,
              }}
            >
              {displayOhlc ? (
                <Box data-testid="kline-ohlcv-bar" sx={{ display: 'flex', alignItems: 'center', gap: isSmallHeight || isMobilePortrait ? 1 : 2, flexWrap: 'wrap', width: '100%' }}>
                  <Chip
                    size="small"
                    label={displayOhlc.timeStr || interval.toUpperCase()}
                    sx={{
                      fontWeight: 700,
                      fontFamily: 'monospace',
                      fontSize: isSmallHeight || isMobilePortrait ? '0.65rem' : '0.72rem',
                      height: isSmallHeight || isMobilePortrait ? 18 : 22,
                      backgroundColor: isDark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(67, 89, 113, 0.08)',
                      color: 'text.primary',
                    }}
                  />
                  {displaySessionMeta && (
                    <Chip
                      data-testid="kline-session-badge"
                      size="small"
                      icon={renderSessionIcon(displaySessionMeta.code, 13, displaySessionMeta.badgeColor)}
                      label={displaySessionMeta.shortLabel}
                      sx={{
                        fontWeight: 800,
                        fontSize: isSmallHeight || isMobilePortrait ? '0.6rem' : '0.66rem',
                        height: isSmallHeight || isMobilePortrait ? 18 : 20,
                        backgroundColor: displaySessionMeta.badgeBg,
                        color: displaySessionMeta.badgeColor,
                        '& .MuiChip-icon': {
                          color: displaySessionMeta.badgeColor,
                          ml: 0.6,
                          mr: -0.25,
                        },
                      }}
                    />
                  )}
                  <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: '0.7rem', fontWeight: 700 }}>O</Typography>
                    <Typography variant="body2" sx={{ fontFamily: 'monospace', fontSize: isMobilePortrait ? '0.75rem' : '0.85rem', fontWeight: 800, color: displayOhlc.color }}>
                      ${displayOhlc.open?.toFixed(2)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: '0.7rem', fontWeight: 700 }}>H</Typography>
                    <Typography variant="body2" sx={{ fontFamily: 'monospace', fontSize: isMobilePortrait ? '0.75rem' : '0.85rem', fontWeight: 800, color: displayOhlc.color }}>
                      ${displayOhlc.high?.toFixed(2)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: '0.7rem', fontWeight: 700 }}>L</Typography>
                    <Typography variant="body2" sx={{ fontFamily: 'monospace', fontSize: isMobilePortrait ? '0.75rem' : '0.85rem', fontWeight: 800, color: displayOhlc.color }}>
                      ${displayOhlc.low?.toFixed(2)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: '0.7rem', fontWeight: 700 }}>C</Typography>
                    <Typography variant="body2" sx={{ fontFamily: 'monospace', fontSize: isMobilePortrait ? '0.75rem' : '0.85rem', fontWeight: 800, color: displayOhlc.color }}>
                      ${displayOhlc.close?.toFixed(2)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: '0.7rem', fontWeight: 700 }}>Vol</Typography>
                    <Typography variant="body2" sx={{ fontFamily: 'monospace', fontSize: isMobilePortrait ? '0.75rem' : '0.85rem', fontWeight: 800, color: 'text.primary' }}>
                      {formatVol(displayOhlc.volume)}
                    </Typography>
                  </Box>
                  {Array.isArray(displayOhlc.trades) && displayOhlc.trades.length > 0 && (
                    <Box data-testid="kline-ohlcv-trades" sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexWrap: 'wrap' }}>
                      {displayOhlc.trades.map((tr) => {
                        const isBuy = tr.side === 'BUY';
                        const qtyLabel = Number.isInteger(tr.qty) ? String(tr.qty) : tr.qty.toFixed(2);
                        return (
                          <Chip
                            key={tr.id}
                            size="small"
                            label={`${tr.side} ${qtyLabel} @ $${tr.price.toFixed(2)}`}
                            sx={{
                              height: 20,
                              fontSize: '0.66rem',
                              fontWeight: 800,
                              fontFamily: 'monospace',
                              backgroundColor: isBuy ? sneatTokens.success.soft : sneatTokens.error.soft,
                              color: isBuy ? sneatTokens.success.main : sneatTokens.error.main,
                            }}
                          />
                        );
                      })}
                    </Box>
                  )}
                </Box>
              ) : (
                <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Hover over chart for candle metrics
                </Typography>
              )}
            </Box>

            {/* Contextual Notice for Filled Trades Outside Loaded Timeframe */}
            {tradeMarkerMeta.outOfRangeCount > 0 && interval !== 'day' && (
              <Box
                data-testid="kline-trades-out-of-range"
                sx={{
                  mb: isSmallHeight || isMobilePortrait ? 0.75 : 1,
                  px: isSmallHeight ? 1.25 : 1.75,
                  py: isSmallHeight || isMobilePortrait ? 0.4 : 0.65,
                  borderRadius: 1.5,
                  backgroundColor: isDark ? 'rgba(255, 255, 255, 0.04)' : 'rgba(67, 89, 113, 0.05)',
                  border: (t) => `1px solid ${t.palette.divider}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 1,
                  flexShrink: 0,
                }}
              >
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  {tradeMarkerMeta.outOfRangeCount} filled trade{tradeMarkerMeta.outOfRangeCount === 1 ? '' : 's'} outside this {interval.toUpperCase()} window.
                </Typography>
                <Button
                  size="small"
                  variant="text"
                  onClick={() => setInterval('day')}
                  sx={{ py: 0, px: 1, fontSize: '0.68rem', fontWeight: 700, textTransform: 'none' }}
                >
                  Switch to 1D
                </Button>
              </Box>
            )}

            {/* Contextual Notice for Newly Listed Stocks (<= 3 daily candles) */}
            {interval === 'day' && klineData?.candles?.length <= 3 && (
              <Box
                sx={{
                  mb: isSmallHeight || isMobilePortrait ? 0.75 : 1.5,
                  px: isSmallHeight ? 1.25 : 2,
                  py: isSmallHeight || isMobilePortrait ? 0.5 : 1,
                  borderRadius: 1.5,
                  backgroundColor: 'rgba(3, 195, 236, 0.08)',
                  border: `1px solid ${sneatTokens.info.main}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 1,
                  flexShrink: 0,
                }}
              >
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <InfoOutlinedIcon sx={{ fontSize: 18, color: sneatTokens.info.main }} />
                  <Typography variant="caption" sx={{ color: sneatTokens.info.main, fontWeight: 700 }}>
                    Recent IPO: Only {klineData.candles.length} trading days exist since exchange listing.
                  </Typography>
                </Box>
                <Button
                  size="small"
                  variant="contained"
                  onClick={() => setInterval('15m')}
                  sx={{
                    py: 0.25,
                    px: 1.25,
                    fontSize: '0.68rem',
                    fontWeight: 700,
                    textTransform: 'none',
                    backgroundColor: sneatTokens.info.main,
                    '&:hover': { backgroundColor: sneatTokens.info.dark },
                  }}
                >
                  Show 15M Candles (Intraday)
                </Button>
              </Box>
            )}

            {/* TradingView Canvas Container */}
            <Box
              ref={chartContainerRef}
              id="kline-chart-container"
              sx={{
                flex: 1,
                width: '100%',
                minHeight: isSmallHeight ? 140 : isMobilePortrait ? 200 : 420,
                borderRadius: 2,
                overflow: 'hidden',
                backgroundColor: isDark ? '#1E1E2D' : '#FAFAFC',
                border: (t) => `1px solid ${t.palette.divider}`,
                boxShadow: isDark ? 'inset 0 0 16px rgba(0,0,0,0.3)' : 'none',
              }}
            />

            {/* Bottom Status & Info Bar */}
            <Box sx={{ mt: isSmallHeight ? 0.5 : isMobilePortrait ? 0.75 : 1.5, display: isSmallHeight ? 'none' : 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, px: 0.5, flexShrink: 0 }}>
              {interval !== 'day' ? (
                <Box data-testid="kline-session-legend" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
                  {[
                    { code: 'PRE', label: 'Pre-Market (04:00–09:30)' },
                    { code: 'RTH', label: 'Regular (09:30–16:00)' },
                    { code: 'POST', label: 'After-Hours (16:00–20:00 NY)' },
                    ...(hasOvnCandles ? [{ code: 'OVN', label: 'Overnight (20:00–04:00)' }] : []),
                  ].map((s) => {
                    const meta = getSessionMeta(s.code, isDark);
                    return (
                      <Box key={s.code} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <Box
                          sx={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            width: 18,
                            height: 18,
                            borderRadius: '9px',
                            backgroundColor: meta.pillBg,
                            border: `1px solid ${meta.pillBorder}`,
                          }}
                        >
                          {renderSessionIcon(s.code, 11, meta.badgeColor)}
                        </Box>
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: isMobilePortrait ? '0.6rem' : '0.66rem', fontWeight: 600 }}>
                          {s.label}
                        </Typography>
                      </Box>
                    );
                  })}
                </Box>
              ) : (
                <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: isMobilePortrait ? '0.62rem' : '0.68rem' }}>
                  Source: Moomoo OpenAPI (Real-time K-line · Zero History Quota)
                </Typography>
              )}
              <Typography variant="caption" sx={{ color: 'text.disabled', fontSize: isMobilePortrait ? '0.62rem' : '0.68rem' }}>
                {tradingMode ? `Mode default: ${String(tradingMode).toUpperCase()} (${defaultInterval === 'day' ? '1D' : defaultInterval.toUpperCase()}) · ` : ''}Auto-releases after closing
              </Typography>
            </Box>
          </Box>
        )}
      </Box>

      <CompanyInfoDrawer
        open={companyInfoOpen}
        onClose={() => setCompanyInfoOpen(false)}
        stock={stock}
      />
    </Drawer>
  );
}

export default KlineDrawer;
