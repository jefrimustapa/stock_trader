import React, { useState, useEffect, useLayoutEffect, useCallback, useRef, useMemo } from 'react';
import {
  Box,
  Typography,
  Card,
  CardContent,
  Grid,
  Button,
  TextField,
  Chip,
  IconButton,
  Tooltip,
  CircularProgress,
  Alert,
  Paper,
  FormControlLabel,
  Checkbox,
  InputAdornment,
  Divider,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import SearchIcon from '@mui/icons-material/Search';
import ClearIcon from '@mui/icons-material/Clear';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import TerminalIcon from '@mui/icons-material/Terminal';
import FiberManualRecordIcon from '@mui/icons-material/FiberManualRecord';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import AccessTimeIcon from '@mui/icons-material/AccessTime';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import {
  AGENT_FILTER_OPTIONS,
  toggleAgentSelection,
  hasActiveFilters,
} from '../utils/logAgentFilter';
import { calculateVisibleRange, DEFAULT_ROW_HEIGHT } from '../utils/virtualScroll';

const CONTAINERS = [
  { id: 'bridge', name: 'stock_mcp_bridge', label: 'Bridge (L1-L4)', desc: 'Agent Pipeline & Sentinel' },
  { id: 'daemon', name: 'stock_screener_daemon', label: 'Daemon (L0)', desc: 'Cloud Screener' },
  { id: 'dashboard', name: 'stock_trading_dashboard', label: 'Dashboard', desc: 'Web & API Proxy' },
  { id: 'opend', name: 'stock_moomoo_opend', label: 'OpenD', desc: 'Broker Gateway' },
];

const LOG_LEVELS = ['ALL', 'INFO', 'WARN', 'ERROR', 'DEBUG'];
const PAGE_LIMIT = 300;
const REFRESH_INTERVALS = [
  { label: 'Off', value: 0 },
  { label: '5s', value: 5000 },
  { label: '10s', value: 10000 },
];

export const TIME_RANGE_PRESETS = [
  { id: '1h', label: 'Last 1 Hour', shortLabel: '1h', ms: 60 * 60 * 1000 },
  { id: '24h', label: 'Last 24 Hours', shortLabel: '24h', ms: 24 * 60 * 60 * 1000 },
  { id: '7d', label: 'Last 7 Days', shortLabel: '7d', ms: 7 * 24 * 60 * 60 * 1000 },
  { id: '30d', label: 'Last 30 Days', shortLabel: '30d', ms: 30 * 24 * 60 * 60 * 1000 },
  { id: 'all', label: 'All Time', shortLabel: 'All Time', ms: null },
];

function toDatetimeLocalValue(isoOrDate) {
  if (!isoOrDate) return '';
  const d = isoOrDate instanceof Date ? isoOrDate : new Date(isoOrDate);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export const AGENT_COMPONENT_TIERS = {
  EXIT_SENTINEL: {
    id: 'exit_sentinel',
    tier: 'L4-Exit',
    label: 'Exit Sentinel',
    regex: /(?:\[EXIT SENTINEL\]|EXIT SENTINEL)/i,
    text: '#f0883e',
    bg: 'rgba(240, 136, 62, 0.15)',
    border: 'rgba(240, 136, 62, 0.35)',
  },
  L4: {
    id: 'l4',
    tier: 'L4',
    label: 'Bridge & Order Execution',
    regex: /(?:\[(?:BridgeL4|L4)\]|Order placed)/i,
    text: '#58a6ff',
    bg: 'rgba(88, 166, 255, 0.15)',
    border: 'rgba(88, 166, 255, 0.35)',
  },
  L3: {
    id: 'l3',
    tier: 'L3',
    label: 'Danial (Risk Auditor)',
    regex: /(?:\[(?:L3|Danial)\]|Audit Danial)/i,
    text: '#3fb950',
    bg: 'rgba(63, 185, 80, 0.15)',
    border: 'rgba(63, 185, 80, 0.35)',
  },
  L2: {
    id: 'l2',
    tier: 'L2',
    label: 'Haziq (Strategy Evaluator)',
    regex: /(?:\[(?:L2|Haziq)\])/i,
    text: '#d29922',
    bg: 'rgba(210, 153, 34, 0.15)',
    border: 'rgba(210, 153, 34, 0.35)',
  },
  L1: {
    id: 'l1',
    tier: 'L1',
    label: 'Dispatcher & Analysis (Tariq/Nawwar)',
    regex: /(?:\[(?:Dispatcher|L1|Tariq|Nawwar)\])/i,
    text: '#bc8cff',
    bg: 'rgba(188, 140, 255, 0.15)',
    border: 'rgba(188, 140, 255, 0.35)',
  },
  L0: {
    id: 'l0',
    tier: 'L0',
    label: 'Screener Daemon',
    regex: /(?:\[(?:ScreenerDaemon|L0)\])/i,
    text: '#39c5bb',
    bg: 'rgba(57, 197, 187, 0.15)',
    border: 'rgba(57, 197, 187, 0.35)',
  },
};

export function detectAgentTier(message) {
  if (!message) return null;
  const tiers = [
    AGENT_COMPONENT_TIERS.EXIT_SENTINEL,
    AGENT_COMPONENT_TIERS.L4,
    AGENT_COMPONENT_TIERS.L3,
    AGENT_COMPONENT_TIERS.L2,
    AGENT_COMPONENT_TIERS.L1,
    AGENT_COMPONENT_TIERS.L0,
  ];
  for (const t of tiers) {
    if (t.regex.test(message)) {
      return t;
    }
  }
  return null;
}

export function LogsPage() {
  const [selectedContainer, setSelectedContainer] = useState('bridge');
  const [selectedAgents, setSelectedAgents] = useState([]);
  const [logLevel, setLogLevel] = useState('ALL');
  const [searchTerm, setSearchTerm] = useState('');
  const [timePreset, setTimePreset] = useState('7d');
  const [customStartTime, setCustomStartTime] = useState('');
  const [customEndTime, setCustomEndTime] = useState('');
  const [autoRefreshInterval, setAutoRefreshInterval] = useState(5000);
  const [autoScroll, setAutoScroll] = useState(true);
  const [wrapLines, setWrapLines] = useState(true);

  const [logs, setLogs] = useState([]);
  const [totalMatching, setTotalMatching] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [nextCursor, setNextCursor] = useState(null);
  const [containerStatuses, setContainerStatuses] = useState({});
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);
  const [lastUpdated, setLastUpdated] = useState(null);
  const [copied, setCopied] = useState(false);

  // Virtualization state
  const consoleContainerRef = useRef(null);
  const rowHeightsRef = useRef({});
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(600);
  const [measureVersion, setMeasureVersion] = useState(0);

  // Scroll anchoring refs
  const pendingScrollActionRef = useRef(null); // 'bottom' | { type: 'prepend', prevScrollHeight: number }
  const loadingMoreRef = useRef(false);
  const autoScrollRef = useRef(autoScroll);

  useEffect(() => {
    autoScrollRef.current = autoScroll;
  }, [autoScroll]);

  // Reset cached row heights when wrap mode changes so virtual scroll re-measures accurately
  useEffect(() => {
    rowHeightsRef.current = {};
    setMeasureVersion((v) => v + 1);
  }, [wrapLines]);

  const activeRangeLabel = useMemo(() => {
    if (timePreset === 'custom') return 'Custom Range';
    const found = TIME_RANGE_PRESETS.find((p) => p.id === timePreset);
    return found ? found.label : 'Last 7 Days';
  }, [timePreset]);

  const buildQueryParams = useCallback(
    (beforeCursor = null) => {
      const params = new URLSearchParams({
        container: selectedContainer,
        limit: String(PAGE_LIMIT),
        level: logLevel,
        search: searchTerm,
      });

      if (selectedContainer === 'bridge' && selectedAgents.length > 0) {
        params.set('agent_tier', selectedAgents.join(','));
      }

      if (timePreset === 'all') {
        params.set('all_time', 'true');
      } else if (timePreset === 'custom') {
        if (customStartTime) {
          const startDate = new Date(customStartTime);
          if (!Number.isNaN(startDate.getTime())) {
            params.set('start_time', startDate.toISOString());
          }
        }
        if (customEndTime) {
          const endDate = new Date(customEndTime);
          if (!Number.isNaN(endDate.getTime())) {
            params.set('end_time', endDate.toISOString());
          }
        }
      } else {
        const presetObj = TIME_RANGE_PRESETS.find((p) => p.id === timePreset);
        if (presetObj && presetObj.ms) {
          const now = new Date();
          params.set('start_time', new Date(now.getTime() - presetObj.ms).toISOString());
          params.set('end_time', now.toISOString());
        }
      }

      if (beforeCursor) {
        params.set('before', beforeCursor);
      }

      return params;
    },
    [selectedContainer, selectedAgents, logLevel, searchTerm, timePreset, customStartTime, customEndTime]
  );

  // Fetch running containers status
  const fetchContainerStatuses = useCallback(async () => {
    try {
      const res = await apiFetch('/api/system/containers');
      if (res.ok) {
        const data = await res.json();
        const statusMap = {};
        (data.services || []).forEach((svc) => {
          statusMap[svc.id] = svc.status;
        });
        setContainerStatuses(statusMap);
      }
    } catch (e) {
      console.warn('[LogsPage] Container status fetch failed:', e);
    }
  }, []);

  // Fetch latest logs (initial load, filter change, or silent auto-refresh)
  const fetchLatestLogs = useCallback(
    async (isSilent = false) => {
      if (!isSilent) {
        setLoading(true);
        rowHeightsRef.current = {};
      }
      setError(null);

      try {
        const params = buildQueryParams(null);
        const res = await apiFetch(`/api/system/logs?${params.toString()}`);
        if (!res.ok) {
          const errJson = await res.json().catch(() => ({}));
          throw new Error(errJson.error || `HTTP ${res.status}: ${res.statusText}`);
        }

        const data = await res.json();
        const incoming = data.logs || [];

        if (isSilent) {
          // On silent refresh, preserve older loaded logs if user paginated up, and append/update tail
          setLogs((prev) => {
            if (prev.length === 0) return incoming;
            const lastExistingTs = prev[prev.length - 1]?.timestamp;
            if (!lastExistingTs) return incoming;
            const newerEntries = incoming.filter((item) => item.timestamp && item.timestamp > lastExistingTs);
            if (newerEntries.length === 0) return prev;
            return [...prev, ...newerEntries];
          });
          setTotalMatching(data.total_matching ?? data.total_lines ?? incoming.length);
          if (autoScrollRef.current) {
            pendingScrollActionRef.current = 'bottom';
          }
        } else {
          setLogs(incoming);
          setTotalMatching(data.total_matching ?? data.total_lines ?? incoming.length);
          setHasMore(Boolean(data.has_more));
          setNextCursor(data.next_cursor || null);
          pendingScrollActionRef.current = 'bottom';
        }
        setLastUpdated(new Date());
      } catch (err) {
        console.error('[LogsPage] Log fetch failed:', err);
        setError(err.message || 'Failed to fetch logs from system container.');
      } finally {
        if (!isSilent) setLoading(false);
      }
    },
    [buildQueryParams]
  );

  // Fetch older chunk upward using `before` cursor
  const fetchOlderLogs = useCallback(async () => {
    if (!hasMore || !nextCursor || loadingMoreRef.current || loading) return;
    loadingMoreRef.current = true;
    setLoadingMore(true);

    const containerEl = consoleContainerRef.current;
    const prevScrollHeight = containerEl ? containerEl.scrollHeight : 0;

    try {
      const params = buildQueryParams(nextCursor);
      const res = await apiFetch(`/api/system/logs?${params.toString()}`);
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.error || `HTTP ${res.status}: ${res.statusText}`);
      }

      const data = await res.json();
      const olderChunk = data.logs || [];

      if (olderChunk.length > 0) {
        // Shift cached row heights by prepended count
        const shiftedHeights = {};
        const offset = olderChunk.length;
        Object.entries(rowHeightsRef.current).forEach(([k, v]) => {
          shiftedHeights[Number(k) + offset] = v;
        });
        rowHeightsRef.current = shiftedHeights;

        pendingScrollActionRef.current = { type: 'prepend', prevScrollHeight };
        setLogs((prev) => [...olderChunk, ...prev]);
      }

      setHasMore(Boolean(data.has_more));
      setNextCursor(data.next_cursor || null);
      if (typeof data.total_matching === 'number') {
        setTotalMatching(data.total_matching);
      }
    } catch (err) {
      console.error('[LogsPage] Failed to load older logs:', err);
      setError(err.message || 'Failed to load older log entries.');
    } finally {
      loadingMoreRef.current = false;
      setLoadingMore(false);
    }
  }, [hasMore, nextCursor, loading, buildQueryParams]);

  // Initial load & container status
  useEffect(() => {
    fetchContainerStatuses();
    const statusInterval = setInterval(fetchContainerStatuses, 30000);
    return () => clearInterval(statusInterval);
  }, [fetchContainerStatuses]);

  // Fetch on parameter change
  useEffect(() => {
    fetchLatestLogs(false);
  }, [fetchLatestLogs]);

  // Auto-refresh interval
  useEffect(() => {
    if (autoRefreshInterval <= 0) return;
    const interval = setInterval(() => {
      fetchLatestLogs(true);
    }, autoRefreshInterval);
    return () => clearInterval(interval);
  }, [autoRefreshInterval, fetchLatestLogs]);

  // Track viewport height via ResizeObserver
  useEffect(() => {
    const el = consoleContainerRef.current;
    if (!el) return;
    setViewportHeight(el.clientHeight || 600);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setViewportHeight(entry.contentRect.height || 600);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Apply scroll anchoring after DOM commits
  useLayoutEffect(() => {
    const el = consoleContainerRef.current;
    const action = pendingScrollActionRef.current;
    if (!el || !action) return;

    if (action === 'bottom') {
      el.scrollTop = el.scrollHeight;
      setScrollTop(el.scrollTop);
    } else if (action.type === 'prepend') {
      const delta = el.scrollHeight - action.prevScrollHeight;
      el.scrollTop = el.scrollTop + delta;
      setScrollTop(el.scrollTop);
    }
    pendingScrollActionRef.current = null;
  }, [logs]);

  const handleConsoleScroll = (e) => {
    const el = e.currentTarget;
    const currentTop = el.scrollTop;
    setScrollTop(currentTop);

    const distanceFromBottom = el.scrollHeight - currentTop - el.clientHeight;
    if (distanceFromBottom > 80 && autoScroll) {
      setAutoScroll(false);
    } else if (distanceFromBottom <= 20 && !autoScroll) {
      setAutoScroll(true);
    }

    if (currentTop < 120 && hasMore && !loadingMoreRef.current && !loading) {
      fetchOlderLogs();
    }
  };

  const handleJumpToLatest = () => {
    const el = consoleContainerRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
      setScrollTop(el.scrollTop);
    }
    setAutoScroll(true);
  };

  // Virtualized window calculation
  const virtualRange = useMemo(
    () =>
      calculateVisibleRange({
        scrollTop,
        viewportHeight,
        itemCount: logs.length,
        getItemHeight: (idx) => rowHeightsRef.current[idx] || DEFAULT_ROW_HEIGHT,
        overscan: 10,
      }),
    [scrollTop, viewportHeight, logs.length, measureVersion]
  );

  const measureRowRef = useCallback(
    (index) => (el) => {
      if (!el) return;
      const measured = el.offsetHeight;
      if (measured > 0 && rowHeightsRef.current[index] !== measured) {
        rowHeightsRef.current[index] = measured;
        setMeasureVersion((v) => v + 1);
      }
    },
    []
  );

  const isBridgeContainer = selectedContainer === 'bridge';
  const filtersActive =
    hasActiveFilters({
      selectedAgents,
      logLevel,
      searchTerm,
      selectedContainer,
    }) || timePreset !== '7d';

  const handleToggleAgent = (agentId) => {
    if (!isBridgeContainer) return;
    setSelectedAgents((prev) => toggleAgentSelection(prev, agentId));
  };

  const handleSelectTimePreset = (presetId) => {
    setTimePreset(presetId);
    if (presetId !== 'custom') {
      setCustomStartTime('');
      setCustomEndTime('');
    }
  };

  const handleCustomStartChange = (val) => {
    setCustomStartTime(val);
    if (!customEndTime) {
      setCustomEndTime(toDatetimeLocalValue(new Date()));
    }
    setTimePreset('custom');
  };

  const handleCustomEndChange = (val) => {
    setCustomEndTime(val);
    if (!customStartTime) {
      const sevenDaysAgo = new Date(Date.now() - 7 * 24 * 60 * 60 * 1000);
      setCustomStartTime(toDatetimeLocalValue(sevenDaysAgo));
    }
    setTimePreset('custom');
  };

  const handleClearFilters = () => {
    setSelectedAgents([]);
    setLogLevel('ALL');
    setSearchTerm('');
    setTimePreset('7d');
    setCustomStartTime('');
    setCustomEndTime('');
  };

  const handleCopyLogs = () => {
    const text = logs
      .map((l) => `${l.timestamp || ''} [${l.level}] ${l.message}`)
      .join('\n');
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const getLevelColor = (level) => {
    switch (level) {
      case 'ERROR':
        return sneatTokens.error.main;
      case 'WARN':
      case 'WARNING':
        return sneatTokens.warning.main;
      case 'DEBUG':
        return sneatTokens.secondary.light;
      case 'INFO':
      default:
        return sneatTokens.info.main;
    }
  };

  const highlightMatch = (text, query) => {
    if (!query || !query.trim() || !text) return text;
    const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const parts = text.split(new RegExp(`(${escaped})`, 'gi'));
    return parts.map((part, i) =>
      part.toLowerCase() === query.toLowerCase() ? (
        <span
          key={i}
          className="search-highlight"
          style={{
            backgroundColor: '#FFAB00',
            color: '#000000',
            fontWeight: 700,
            padding: '1px 3px',
            borderRadius: '2px',
          }}
        >
          {part}
        </span>
      ) : (
        part
      )
    );
  };

  const renderMessageContent = (message, query) => {
    if (!message) return null;
    const parts = message.split(/(\[[^\]]+\]|\bAudit Danial\b|\bOrder placed\b|\bEXIT SENTINEL\b)/gi);
    return parts.map((chunk, idx) => {
      if (!chunk) return null;
      const isBracketTag = chunk.startsWith('[') && chunk.endsWith(']');
      const isSpecialPhrase = /^(Audit Danial|Order placed|EXIT SENTINEL)$/i.test(chunk);
      if (isBracketTag || isSpecialPhrase) {
        const tier = detectAgentTier(chunk);
        const tagColor = tier ? tier.text : '#79c0ff';
        const tagBg = tier ? tier.bg : 'rgba(56, 139, 253, 0.15)';
        const tagBorder = tier ? tier.border : 'rgba(56, 139, 253, 0.35)';

        return (
          <span
            key={idx}
            className={`log-bracket-tag${tier ? ` log-tag-${tier.id}` : ''}`}
            data-tier={tier ? tier.id : 'default'}
            style={{
              color: tagColor,
              fontWeight: 700,
              backgroundColor: tagBg,
              border: `1px solid ${tagBorder}`,
              borderRadius: '4px',
              padding: '0 5px',
              marginRight: '6px',
              display: 'inline-block',
              fontSize: '0.6875rem',
              lineHeight: 1.35,
              letterSpacing: '0.02em',
            }}
          >
            {highlightMatch(chunk, query)}
          </span>
        );
      }
      return (
        <span key={idx}>
          {highlightMatch(chunk, query)}
        </span>
      );
    });
  };

  const visibleSlice =
    virtualRange.endIndex >= virtualRange.startIndex
      ? logs.slice(virtualRange.startIndex, virtualRange.endIndex + 1)
      : [];

  const containerName = CONTAINERS.find((c) => c.id === selectedContainer)?.name || selectedContainer;

  const filterLabelSx = {
    fontSize: '0.6875rem',
    fontWeight: 600,
    textTransform: 'uppercase',
    letterSpacing: '0.06em',
    color: 'text.secondary',
    display: 'block',
    mb: 0.75,
    lineHeight: 1.2,
  };

  const segmentedBtnSx = {
    textTransform: 'none',
    fontWeight: 500,
    fontSize: '0.75rem',
    height: 28,
    minHeight: 28,
    minWidth: 0,
    px: 1.25,
    py: 0.25,
    lineHeight: 1.2,
    whiteSpace: 'nowrap',
  };

  const compactInputSx = {
    '& .MuiInputBase-root': {
      fontSize: '0.75rem',
      minHeight: 28,
      height: 28,
    },
    '& .MuiInputBase-input': {
      py: 0,
      fontSize: '0.75rem',
    },
  };

  return (
    <Box sx={{ p: { xs: 1.5, md: 2.5 }, maxWidth: '100%', width: '100%', minWidth: 0, overflowX: 'hidden', mx: 'auto' }}>
      {/* Header */}
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2.5, flexWrap: 'wrap', gap: 1.5, minWidth: 0 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
          <TerminalIcon sx={{ fontSize: 30, color: sneatTokens.primary.main, flexShrink: 0 }} />
          <Box sx={{ minWidth: 0 }}>
            <Typography variant="h5" sx={{ fontWeight: 700 }}>
              Container Logs Viewer
            </Typography>
            <Typography variant="body2" sx={{ color: 'text.secondary' }}>
              Time-range filtered multi-service runtime logs with virtualized infinite scroll
            </Typography>
          </Box>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
          {lastUpdated && (
            <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.75rem' }}>
              Updated {lastUpdated.toLocaleTimeString()}
            </Typography>
          )}
          <Button
            variant="contained"
            size="small"
            startIcon={loading ? <CircularProgress size={14} color="inherit" /> : <RefreshIcon sx={{ fontSize: 16 }} />}
            onClick={() => fetchLatestLogs(false)}
            disabled={loading}
            sx={{ ...segmentedBtnSx, fontWeight: 600 }}
          >
            Refresh
          </Button>
        </Box>
      </Box>

      {/* Control Card */}
      <Card sx={{ mb: 2.5, borderRadius: 2, minWidth: 0 }}>
        <CardContent sx={{ p: { xs: 1.5, sm: 2 } }}>
          {/* Container Selection Buttons */}
          <Box sx={{ mb: 2 }}>
            <Typography sx={filterLabelSx}>
              Target Service Container
            </Typography>
            <Grid container spacing={1.5}>
              {CONTAINERS.map((c) => {
                const isSelected = selectedContainer === c.id;
                const status = containerStatuses[c.id] || 'RUNNING';
                const isRunning = status.includes('RUNNING') || status.includes('UP');

                return (
                  <Grid item xs={12} sm={6} md={3} key={c.id}>
                    <Paper
                      elevation={isSelected ? 4 : 1}
                      onClick={() => setSelectedContainer(c.id)}
                      sx={{
                        p: 1.5,
                        cursor: 'pointer',
                        borderRadius: 2,
                        border: '2px solid',
                        borderColor: isSelected ? sneatTokens.primary.main : 'divider',
                        backgroundColor: isSelected ? sneatTokens.primary.soft : 'background.paper',
                        transition: 'all 0.2s ease',
                        '&:hover': {
                          borderColor: sneatTokens.primary.light,
                        },
                      }}
                    >
                      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.5 }}>
                        <Typography variant="subtitle2" sx={{ fontWeight: 700, color: isSelected ? sneatTokens.primary.main : 'text.primary' }}>
                          {c.label}
                        </Typography>
                        <Chip
                          size="small"
                          label={isRunning ? 'ACTIVE' : status}
                          sx={{
                            height: 20,
                            fontSize: '0.65rem',
                            fontWeight: 700,
                            backgroundColor: isRunning ? sneatTokens.success.soft : sneatTokens.secondary.soft,
                            color: isRunning ? sneatTokens.success.main : sneatTokens.secondary.main,
                          }}
                        />
                      </Box>
                      <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontFamily: 'monospace' }}>
                        {c.name}
                      </Typography>
                      <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                        {c.desc}
                      </Typography>
                    </Paper>
                  </Grid>
                );
              })}
            </Grid>
          </Box>

          <Divider sx={{ my: 2 }} />

          {/* Filtering Controls Row 1: Level, Search, Auto-Refresh */}
          <Grid container spacing={2} alignItems="flex-end">
            {/* Log Level Filter */}
            <Grid item xs={12} sm={6} md={4}>
              <Typography sx={filterLabelSx}>
                Log Level Filter
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }} data-testid="log-level-filter">
                {LOG_LEVELS.map((lvl) => (
                  <Button
                    key={lvl}
                    size="small"
                    onClick={() => setLogLevel(lvl)}
                    variant={logLevel === lvl ? 'contained' : 'outlined'}
                    sx={{ ...segmentedBtnSx, flex: { xs: '0 0 auto', sm: '1 1 auto' } }}
                  >
                    {lvl}
                  </Button>
                ))}
              </Box>
            </Grid>

            {/* Keyword Search Input */}
            <Grid item xs={12} sm={6} md={5}>
              <Typography sx={filterLabelSx}>
                Keyword Search
              </Typography>
              <TextField
                fullWidth
                size="small"
                placeholder="Filter by keyword (e.g. Tariq, error, quota, order)..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                sx={compactInputSx}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 16, color: 'text.secondary' }} />
                    </InputAdornment>
                  ),
                  endAdornment: searchTerm ? (
                    <InputAdornment position="end">
                      <IconButton size="small" onClick={() => setSearchTerm('')} sx={{ p: 0.25 }}>
                        <ClearIcon sx={{ fontSize: 14 }} />
                      </IconButton>
                    </InputAdornment>
                  ) : null,
                }}
              />
            </Grid>

            {/* Auto Refresh */}
            <Grid item xs={12} sm={12} md={3}>
              <Typography sx={filterLabelSx}>
                Auto-Refresh
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }} data-testid="auto-refresh-filter">
                {REFRESH_INTERVALS.map((intv) => (
                  <Button
                    key={intv.label}
                    size="small"
                    onClick={() => setAutoRefreshInterval(intv.value)}
                    variant={autoRefreshInterval === intv.value ? 'contained' : 'outlined'}
                    sx={{ ...segmentedBtnSx, flex: { xs: '0 0 auto', sm: '1 1 auto' } }}
                  >
                    {intv.label}
                  </Button>
                ))}
              </Box>
            </Grid>
          </Grid>

          {/* Filtering Controls Row 2: Time-Range Presets & Custom Start/End */}
          <Grid container spacing={2} alignItems="flex-end" sx={{ mt: 0.5 }}>
            <Grid item xs={12} md={6}>
              <Typography sx={{ ...filterLabelSx, display: 'flex', alignItems: 'center', gap: 0.5 }}>
                <AccessTimeIcon sx={{ fontSize: 13 }} />
                Time Range
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }} data-testid="time-range-presets">
                {TIME_RANGE_PRESETS.map((preset) => (
                  <Button
                    key={preset.id}
                    size="small"
                    data-testid={`time-preset-${preset.id}`}
                    onClick={() => handleSelectTimePreset(preset.id)}
                    variant={timePreset === preset.id ? 'contained' : 'outlined'}
                    sx={segmentedBtnSx}
                  >
                    {preset.label}
                  </Button>
                ))}
              </Box>
            </Grid>

            <Grid item xs={12} sm={6} md={3}>
              <Typography sx={filterLabelSx}>
                Start Time
              </Typography>
              <TextField
                fullWidth
                size="small"
                type="datetime-local"
                value={customStartTime}
                onChange={(e) => handleCustomStartChange(e.target.value)}
                inputProps={{ 'data-testid': 'custom-start-time' }}
                InputLabelProps={{ shrink: true }}
                sx={compactInputSx}
              />
            </Grid>

            <Grid item xs={12} sm={6} md={3}>
              <Typography sx={filterLabelSx}>
                End Time
              </Typography>
              <TextField
                fullWidth
                size="small"
                type="datetime-local"
                value={customEndTime}
                onChange={(e) => handleCustomEndChange(e.target.value)}
                inputProps={{ 'data-testid': 'custom-end-time' }}
                InputLabelProps={{ shrink: true }}
                sx={compactInputSx}
              />
            </Grid>
          </Grid>
        </CardContent>
      </Card>

      {/* Error Banner */}
      {error && (
        <Alert
          severity="error"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" onClick={() => fetchLatestLogs(false)}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}

      {/* Interactive Agent Tier Filter Bar */}
      <Box
        data-testid="agent-filter-bar"
        sx={{ mb: 2, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, minWidth: 0 }}
      >
        <Typography sx={{ ...filterLabelSx, mb: 0, mr: 0.5 }}>
          Agent Tiers
        </Typography>
        <Chip
          size="small"
          label="All"
          clickable={isBridgeContainer}
          disabled={!isBridgeContainer}
          data-testid="agent-filter-chip-all"
          aria-disabled={!isBridgeContainer ? 'true' : undefined}
          aria-pressed={isBridgeContainer && selectedAgents.length === 0}
          onClick={() => handleToggleAgent('all')}
          sx={{
            fontSize: '0.75rem',
            fontWeight: 500,
            height: 28,
            color: selectedAgents.length === 0 ? '#FFFFFF' : 'var(--mm-text-secondary)',
            backgroundColor: selectedAgents.length === 0 ? sneatTokens.primary.main : 'rgba(161, 172, 184, 0.1)',
            border: `1px solid ${selectedAgents.length === 0 ? sneatTokens.primary.main : 'rgba(161, 172, 184, 0.3)'}`,
            opacity: isBridgeContainer ? 1 : 0.45,
            transition: 'all 0.15s ease',
            '& .MuiChip-label': { px: 1.25 },
          }}
        />
        {AGENT_FILTER_OPTIONS.map((opt) => {
          const isSelected = selectedAgents.includes(opt.id);
          return (
            <Chip
              key={opt.id}
              size="small"
              label={opt.label}
              clickable={isBridgeContainer}
              disabled={!isBridgeContainer}
              data-testid={`agent-filter-chip-${opt.id}`}
              aria-disabled={!isBridgeContainer ? 'true' : undefined}
              aria-pressed={isBridgeContainer && isSelected}
              onClick={() => handleToggleAgent(opt.id)}
              sx={{
                fontSize: '0.75rem',
                fontWeight: 500,
                height: 28,
                color: isSelected ? '#0D0E11' : opt.text,
                backgroundColor: isSelected ? opt.text : opt.bg,
                border: `1px solid ${isSelected ? opt.text : opt.border}`,
                opacity: isBridgeContainer ? 1 : 0.45,
                boxShadow: isSelected && isBridgeContainer ? `0 0 0 1px ${opt.text}` : 'none',
                transition: 'all 0.15s ease',
                '& .MuiChip-label': { px: 1.25 },
              }}
            />
          );
        })}
        {filtersActive && (
          <Button
            size="small"
            variant="outlined"
            color="warning"
            startIcon={<ClearIcon sx={{ fontSize: 14 }} />}
            onClick={handleClearFilters}
            data-testid="clear-filters-btn"
            sx={{
              ...segmentedBtnSx,
              ml: { xs: 0, sm: 'auto' },
            }}
          >
            Clear Filters
          </Button>
        )}
      </Box>

      {/* Terminal Console View */}
      <Card sx={{ borderRadius: 2, overflow: 'hidden', border: '1px solid', borderColor: 'divider', minWidth: 0 }}>
        {/* Terminal Header Bar */}
        <Box
          data-testid="logs-toolbar"
          sx={{
            px: 1.5,
            py: 1,
            backgroundColor: 'var(--mm-bg-terminal-header)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 1,
            minWidth: 0,
            borderBottom: '1px solid rgba(255, 255, 255, 0.08)',
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, minWidth: 0, flex: '1 1 auto' }}>
            <Box sx={{ display: 'flex', gap: 0.75, flexShrink: 0 }}>
              <FiberManualRecordIcon sx={{ fontSize: 11, color: '#FF5F56' }} />
              <FiberManualRecordIcon sx={{ fontSize: 11, color: '#FFBD2E' }} />
              <FiberManualRecordIcon sx={{ fontSize: 11, color: '#27C93F' }} />
            </Box>
            <Typography
              variant="caption"
              data-testid="logs-counter-header"
              sx={{
                color: '#8E94A0',
                fontFamily: 'monospace',
                fontSize: '0.75rem',
                fontWeight: 500,
                minWidth: 0,
                overflowWrap: 'anywhere',
              }}
            >
              {containerName} &bull; Showing {logs.length.toLocaleString()} of {totalMatching.toLocaleString()} logs ({activeRangeLabel})
            </Typography>
          </Box>

          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1, flexShrink: 0 }}>
            {!autoScroll && logs.length > 0 && (
              <Button
                size="small"
                variant="outlined"
                data-testid="jump-to-latest-btn"
                startIcon={<ArrowDownwardIcon sx={{ fontSize: 14 }} />}
                onClick={handleJumpToLatest}
                sx={{
                  ...segmentedBtnSx,
                  color: '#79c0ff',
                  borderColor: 'rgba(121, 192, 255, 0.4)',
                }}
              >
                Latest
              </Button>
            )}
            <FormControlLabel
              control={
                <Checkbox
                  size="small"
                  checked={wrapLines}
                  onChange={(e) => setWrapLines(e.target.checked)}
                  inputProps={{ 'data-testid': 'wrap-lines-toggle' }}
                  sx={{ p: 0.5, color: '#8E94A0', '&.Mui-checked': { color: sneatTokens.primary.main } }}
                />
              }
              label={
                <Typography variant="caption" sx={{ color: '#8E94A0', fontSize: '0.75rem', fontWeight: 500 }}>
                  Wrap lines
                </Typography>
              }
              sx={{ m: 0, height: 28, gap: 0.25 }}
            />
            <FormControlLabel
              control={
                <Checkbox
                  size="small"
                  checked={autoScroll}
                  onChange={(e) => {
                    const next = e.target.checked;
                    setAutoScroll(next);
                    if (next && consoleContainerRef.current) {
                      consoleContainerRef.current.scrollTop = consoleContainerRef.current.scrollHeight;
                    }
                  }}
                  sx={{ p: 0.5, color: '#8E94A0', '&.Mui-checked': { color: sneatTokens.primary.main } }}
                />
              }
              label={
                <Typography variant="caption" sx={{ color: '#8E94A0', fontSize: '0.75rem', fontWeight: 500 }}>
                  Auto-scroll
                </Typography>
              }
              sx={{ m: 0, height: 28, gap: 0.25 }}
            />
            <Tooltip title={copied ? 'Copied to clipboard!' : 'Copy loaded logs'}>
              <IconButton
                size="small"
                onClick={handleCopyLogs}
                aria-label="Copy loaded logs"
                sx={{ color: '#8E94A0', height: 28, width: 28 }}
              >
                {copied ? <CheckCircleOutlineIcon sx={{ fontSize: 16, color: sneatTokens.success.main }} /> : <ContentCopyIcon sx={{ fontSize: 16 }} />}
              </IconButton>
            </Tooltip>
          </Box>
        </Box>

        {/* Terminal Content Body (Virtualized Single Continuous Scrollable Viewer) */}
        <Box
          ref={consoleContainerRef}
          onScroll={handleConsoleScroll}
          data-testid="terminal-console-body"
          className="terminal-console-body"
          sx={{
            p: { xs: 1, sm: 1.5 },
            backgroundColor: 'var(--mm-bg-terminal)',
            color: '#F3F4F6',
            fontFamily: '"Fira Code", "Roboto Mono", Consolas, monospace',
            fontSize: '0.75rem',
            lineHeight: 1.45,
            height: 620,
            overflowX: wrapLines ? 'hidden' : 'auto',
            overflowY: 'auto',
            whiteSpace: wrapLines ? 'pre-wrap' : 'pre',
            wordBreak: 'normal',
            overflowWrap: wrapLines ? 'anywhere' : 'normal',
          }}
        >
          {loading && logs.length === 0 ? (
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', gap: 1.5 }}>
              <CircularProgress size={24} sx={{ color: sneatTokens.primary.main }} />
              <Typography variant="body2" sx={{ color: '#8B949E' }}>
                Streaming logs from {selectedContainer}...
              </Typography>
            </Box>
          ) : logs.length === 0 ? (
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%' }}>
              <Typography variant="body2" sx={{ color: '#8B949E' }}>
                No log entries matched your filter criteria.
              </Typography>
            </Box>
          ) : (
            <>
              {/* Top Infinite Scroll Indicator */}
              {loadingMore && (
                <Box
                  data-testid="loading-older-indicator"
                  sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', py: 1, gap: 1 }}
                >
                  <CircularProgress size={14} sx={{ color: '#79c0ff' }} />
                  <Typography variant="caption" sx={{ color: '#79c0ff', fontFamily: 'monospace' }}>
                    Loading older logs...
                  </Typography>
                </Box>
              )}
              {!loadingMore && !hasMore && logs.length > 0 && (
                <Box sx={{ textAlign: 'center', py: 0.75, mb: 0.5, borderBottom: '1px dashed #21262d' }}>
                  <Typography variant="caption" sx={{ color: '#6E7681', fontFamily: 'monospace' }}>
                    — Start of matching logs ({activeRangeLabel}) —
                  </Typography>
                </Box>
              )}

              {/* Virtualized Spacer Container */}
              <Box
                data-testid="virtual-scroll-spacer"
                sx={{
                  paddingTop: `${virtualRange.offsetTop}px`,
                  paddingBottom: `${virtualRange.offsetBottom}px`,
                }}
              >
                {visibleSlice.map((item, relIdx) => {
                  const index = virtualRange.startIndex + relIdx;
                  const levelColor = getLevelColor(item.level);
                  const rowTier = detectAgentTier(item.message);
                  const borderLeftColor = rowTier ? rowTier.text : '#388bfd';
                  const rowBg = rowTier ? rowTier.bg : 'rgba(22, 27, 34, 0.6)';

                  return (
                    <Box
                      key={`${item.timestamp || 'no-ts'}-${index}`}
                      ref={measureRowRef(index)}
                      data-testid="log-row"
                      data-index={index}
                      className="log-row"
                      data-tier={rowTier ? rowTier.id : 'default'}
                      sx={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        flexWrap: wrapLines ? { xs: 'wrap', sm: 'nowrap' } : 'nowrap',
                        minWidth: wrapLines ? 0 : 'max-content',
                        width: wrapLines ? '100%' : 'auto',
                        boxSizing: 'border-box',
                        columnGap: 1,
                        rowGap: wrapLines ? { xs: 0.25, sm: 0 } : 0,
                        py: 0.5,
                        px: 1.25,
                        my: 0,
                        borderRadius: '2px',
                        borderBottom: '1px solid #21262d',
                        borderLeft: `3px solid ${borderLeftColor}`,
                        backgroundColor: rowBg,
                        transition: 'background-color 0.15s ease',
                        '&:hover': {
                          backgroundColor: rowTier ? rowTier.bg : 'rgba(56, 139, 253, 0.08)',
                          filter: 'brightness(1.15)',
                        },
                      }}
                    >
                      {/* Line Number */}
                      <Typography
                        component="span"
                        className="log-line-num"
                        sx={{
                          color: '#484F58',
                          fontSize: '0.6875rem',
                          lineHeight: 1.45,
                          width: 36,
                          minWidth: 36,
                          flexShrink: 0,
                          fontFamily: 'monospace',
                          textAlign: 'right',
                          userSelect: 'none',
                        }}
                      >
                        {index + 1}
                      </Typography>

                      {/* Timestamp */}
                      {item.timestamp && (
                        <Typography
                          component="span"
                          className="log-timestamp"
                          sx={{
                            color: '#79c0ff',
                            fontSize: '0.6875rem',
                            lineHeight: 1.45,
                            width: 140,
                            minWidth: 140,
                            flexShrink: 0,
                            fontFamily: 'monospace',
                            whiteSpace: 'nowrap',
                            userSelect: 'none',
                          }}
                        >
                          {item.timestamp.replace('T', ' ').substring(0, 19)}
                        </Typography>
                      )}

                      {/* Level Tag */}
                      <Typography
                        component="span"
                        className="log-level-tag"
                        sx={{
                          color: levelColor,
                          fontWeight: 700,
                          fontSize: '0.6875rem',
                          lineHeight: 1.45,
                          width: 52,
                          minWidth: 52,
                          flexShrink: 0,
                          fontFamily: 'monospace',
                          whiteSpace: 'nowrap',
                          userSelect: 'none',
                        }}
                      >
                        [{item.level}]
                      </Typography>

                      {/* Stream Indicator (if stderr) */}
                      {item.stream === 'stderr' && (
                        <Typography
                          component="span"
                          className="log-stream-indicator"
                          sx={{
                            color: sneatTokens.warning.main,
                            fontSize: '0.6875rem',
                            lineHeight: 1.45,
                            backgroundColor: 'rgba(255, 171, 0, 0.1)',
                            px: 0.5,
                            borderRadius: 0.5,
                            flexShrink: 0,
                            fontFamily: 'monospace',
                            whiteSpace: 'nowrap',
                            userSelect: 'none',
                          }}
                        >
                          stderr
                        </Typography>
                      )}

                      {/* Log Message with bracket color coding & search highlight */}
                      <Typography
                        component="span"
                        className="log-message-content"
                        sx={{
                          flex: wrapLines ? { xs: '1 0 100%', sm: 1 } : 1,
                          width: wrapLines ? { xs: '100%', sm: 'auto' } : 'auto',
                          minWidth: wrapLines ? 0 : 260,
                          fontFamily: 'inherit',
                          fontSize: '0.75rem',
                          lineHeight: 1.45,
                          color: item.level === 'ERROR' ? '#FFA198' : '#C9D1D9',
                          whiteSpace: wrapLines ? 'pre-wrap' : 'pre',
                          wordBreak: 'normal',
                          overflowWrap: wrapLines ? 'anywhere' : 'normal',
                        }}
                      >
                        {renderMessageContent(item.message, searchTerm)}
                      </Typography>
                    </Box>
                  );
                })}
              </Box>
            </>
          )}
        </Box>
      </Card>
    </Box>
  );
}
