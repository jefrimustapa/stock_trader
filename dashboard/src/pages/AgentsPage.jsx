import React, { useState, useEffect, useCallback, useRef } from 'react';
import { formatDurationMmSs } from '../utils/timeFormat';
import {
  Box,
  Typography,
  Grid,
  Card,
  CardContent,
  Button,
  Chip,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
  Divider,
  CircularProgress,
  Alert,
  LinearProgress,
  Tooltip,
  Paper,
  Tabs,
  Tab,
  TablePagination,
  FormControl,
  Select,
  MenuItem,
  InputLabel,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  IconButton,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  TextField,
  InputAdornment,
  Link,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import RefreshIcon from '@mui/icons-material/Refresh';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import CancelIcon from '@mui/icons-material/Cancel';
import PsychologyIcon from '@mui/icons-material/Psychology';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import NewspaperIcon from '@mui/icons-material/Newspaper';
import AccountBalanceIcon from '@mui/icons-material/AccountBalance';
import SecurityIcon from '@mui/icons-material/Security';
import ShoppingCartIcon from '@mui/icons-material/ShoppingCart';
import ArrowForwardIosIcon from '@mui/icons-material/ArrowForwardIos';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import PauseCircleOutlineIcon from '@mui/icons-material/PauseCircleOutline';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import CloseIcon from '@mui/icons-material/Close';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import SearchIcon from '@mui/icons-material/Search';
import ClearIcon from '@mui/icons-material/Clear';
import FilterListIcon from '@mui/icons-material/FilterList';
import DownloadIcon from '@mui/icons-material/Download';
import { KlineDrawer } from '../components/KlineDrawer';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';

export const getDanialDisplayState = (danial) => {
  if (!danial || (typeof danial === 'object' && Object.keys(danial).length === 0)) {
    return {
      chipLabel: 'NO AUDIT DATA',
      chipColor: 'default',
      modalStatus: 'NO AUDIT DATA',
      borderColor: 'divider',
      notes: 'No L3 Danial audit data recorded for this deliberation.',
      emptyRowText: 'No L3 compliance audit data available (monitoring-only or legacy cycle).',
    };
  }
  const isSkipped = Boolean(danial.skipped) || danial.status === 'MONITORING_ONLY';
  if (isSkipped) {
    return {
      chipLabel: 'MONITORING / SKIPPED',
      chipColor: 'info',
      modalStatus: 'MONITORING / SKIPPED',
      borderColor: 'info.main',
      notes: danial.notes || danial.rejection_reason || 'L3 Danial audit skipped for held position monitoring.',
      emptyRowText: 'L3 Danial Risk Audit skipped (held position monitoring only).',
    };
  }
  const checks = Array.isArray(danial.rule_checks) ? danial.rule_checks : [];
  const totalCount = checks.length;
  const passedCount = checks.filter((rc) => rc?.passed === true).length;
  if (danial.passed === true) {
    const hasMismatch = totalCount > 0 && passedCount < totalCount;
    const scoreBadge = totalCount > 0
      ? (hasMismatch ? `${passedCount}/${totalCount} PARTIAL` : `${passedCount}/${totalCount} PASSED`)
      : 'PASSED';
    return {
      chipLabel: scoreBadge,
      chipColor: hasMismatch ? 'warning' : 'success',
      modalStatus: totalCount > 0
        ? (hasMismatch ? `PARTIAL ${passedCount}/${totalCount} CHECKS` : `PASSED ${passedCount}/${totalCount} CHECKS`)
        : 'PASSED',
      borderColor: sneatTokens.warning.main,
      notes: danial.notes || (
        totalCount > 0
          ? (hasMismatch
              ? `Partial ${passedCount}/${totalCount} Danial Risk Audit checks passed.`
              : `Passed ${passedCount}/${totalCount} Danial Risk Audit checks.`)
          : 'Passed Danial Risk Audit.'
      ),
      emptyRowText: 'No individual rule check rows recorded.',
    };
  }
  return {
    chipLabel: 'REJECTED',
    chipColor: 'error',
    modalStatus: 'FAILED',
    borderColor: 'divider',
    notes: danial.notes || danial.rejection_reason || 'No additional compliance notes.',
    emptyRowText: danial.rejection_reason
      ? `Rejected without rule breakdown: ${danial.rejection_reason}`
      : 'No rule check details recorded.',
  };
};

const parseOrderDate = (rawTs) => {
  if (!rawTs) return null;
  const s = String(rawTs).trim();
  if (!s) return null;
  const naiveMatch = s.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2}(?:\.\d+)?)$/);
  if (naiveMatch) {
    const utcGuess = new Date(`${naiveMatch[1]}T${naiveMatch[2]}Z`);
    if (!Number.isNaN(utcGuess.getTime())) {
      const nyParts = new Intl.DateTimeFormat('en-US', {
        timeZone: 'America/New_York',
        timeZoneName: 'shortOffset',
      }).formatToParts(utcGuess);
      const tzPart = nyParts.find((p) => p.type === 'timeZoneName')?.value || 'GMT-5';
      const offMatch = tzPart.match(/GMT([+-]\d{1,2})(?::?(\d{2}))?/);
      const sign = offMatch ? offMatch[1].slice(0, 1) : '-';
      const hrs = offMatch ? offMatch[1].slice(1).padStart(2, '0') : '05';
      const mins = offMatch && offMatch[2] ? offMatch[2] : '00';
      const d = new Date(`${naiveMatch[1]}T${naiveMatch[2]}${sign}${hrs}:${mins}`);
      return Number.isNaN(d.getTime()) ? null : d;
    }
  }
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
};

const formatOrderTimestamp = (rawTs) => {
  if (!rawTs) return '-';
  const d = parseOrderDate(rawTs);
  return d ? d.toLocaleString() : String(rawTs).trim() || '-';
};

export const formatRelativeOrderTime = (rawTs, nowMs = Date.now()) => {
  if (!rawTs) return { relative: '-', myt: '-', ny: '-', full: '-' };
  const d = parseOrderDate(rawTs);
  if (!d) {
    const fallback = String(rawTs).trim() || '-';
    return { relative: fallback, myt: fallback, ny: fallback, full: fallback };
  }
  const diffSec = Math.floor((nowMs - d.getTime()) / 1000);
  let relative;
  if (diffSec < 0) {
    relative = 'just now';
  } else if (diffSec < 60) {
    relative = `${diffSec}s ago`;
  } else if (diffSec < 3600) {
    relative = `${Math.floor(diffSec / 60)}m ago`;
  } else if (diffSec < 86400) {
    relative = `${Math.floor(diffSec / 3600)}h ago`;
  } else {
    relative = `${Math.floor(diffSec / 86400)}d ago`;
  }
  const fmt = (tz) =>
    new Intl.DateTimeFormat('en-GB', {
      timeZone: tz,
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(d);
  const myt = `${fmt('Asia/Kuala_Lumpur')} MYT`;
  const ny = `${fmt('America/New_York')} NY`;
  return { relative, myt, ny, full: `${myt} | ${ny}` };
};

export const splitOrderRefs = (rawRef) => {
  if (!rawRef) return [];
  const s = String(rawRef).trim();
  if (!s || s.toUpperCase().startsWith('N/A')) return [];
  return s
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part && !part.toUpperCase().startsWith('N/A'));
};

export const resolveRefTargetSide = (orderSide) => {
  const s = String(orderSide || '').trim().toUpperCase();
  if (s === 'SELL') return 'BUY';
  if (s === 'BUY') return 'SELL';
  return 'all';
};

export const getPnlTone = (val) => {
  if (val === null || val === undefined || val === '' || typeof val === 'boolean') return 'neutral';
  const n = Number(val);
  if (!Number.isFinite(n) || n === 0) return 'neutral';
  return n > 0 ? 'gain' : 'loss';
};

export const formatShortSource = (rawSource) => {
  const orderSource = String(rawSource || 'AGENT_PIPELINE').trim().toUpperCase() || 'AGENT_PIPELINE';
  const map = {
    AGENT_PIPELINE: 'Agent',
    BROKER_IMPORT: 'Broker',
    AGENT_EARLY_EXIT: 'Early Exit',
    STOP_LOSS: 'Stop Loss',
    TAKE_PROFIT: 'Take Profit',
    CHANDELIER_TRAILING: 'Trailing',
    MANUAL_EXIT: 'Manual',
    MANUAL_LIQUIDATION: 'Manual',
    EXIT_SENTINEL: 'Exit Sentinel',
    RECONCILED: 'Reconciled',
  };
  let shortLabel = map[orderSource];
  if (!shortLabel) {
    shortLabel = orderSource
      .replace(/^EXIT_/, '')
      .replace(/_/g, ' ')
      .toLowerCase()
      .replace(/\b\w/g, (c) => c.toUpperCase());
    if (shortLabel.length > 18) shortLabel = `${shortLabel.slice(0, 16)}…`;
  }
  const isBroker = orderSource === 'BROKER_IMPORT';
  const isAgent = orderSource === 'AGENT_PIPELINE';
  return { orderSource, shortLabel, isBroker, isAgent };
};

export const escapeCsvCell = (val) => {
  if (val === null || val === undefined) return '';
  if (typeof val === 'number' && Number.isFinite(val)) return String(val);
  let str = String(val);
  if (/^\s*[=+\-@\t\r]/.test(str)) {
    str = `'${str}`;
  }
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
};

export const resolveDelibMode = (delib) => {
  const raw =
    delib?.haziq?.trading_mode ??
    delib?.nawwar?.trading_mode ??
    delib?.tariq?.trading_mode ??
    delib?.trading_mode ??
    'SWING';
  return String(raw).toUpperCase() === 'DAY' ? 'DAY' : 'SWING';
};

export const getNawwarDisplayState = (nawwar, mode = 'SWING') => {
  const threshold = String(mode).toUpperCase() === 'DAY' ? 50 : 80;
  const rawScore = nawwar?.s_sent_norm;
  const hasNumericScore = rawScore !== null && rawScore !== undefined && rawScore !== '' && typeof rawScore !== 'boolean';
  const scoreVal = hasNumericScore ? Number(rawScore) : null;
  const meetsThreshold = scoreVal === null || !Number.isFinite(scoreVal) ? true : scoreVal >= threshold;
  const passed = Boolean(nawwar?.passed) && meetsThreshold;
  return {
    threshold,
    passed,
    chipLabel: passed ? `PASS (>=${threshold})` : 'REJECTED',
    chipColor: passed ? 'primary' : 'error',
  };
};

export const formatScoreMargin = (score, threshold) => {
  const num = toFiniteScore(score);
  const thr = toFiniteScore(threshold);
  if (num === null || thr === null) return '-';
  const diff = num - thr;
  const rounded = Math.abs(diff) < 0.05 ? 0 : diff;
  return rounded > 0 ? `+${rounded.toFixed(1)}` : rounded.toFixed(1);
};

export const formatDeliberationDecision = (finalDecision) => {
  if (finalDecision === null || finalDecision === undefined || typeof finalDecision === 'boolean') {
    return { label: 'Pending / Unknown', color: 'default', raw: '-', detail: null };
  }
  const raw = String(finalDecision).trim();
  if (!raw) {
    return { label: 'Pending / Unknown', color: 'default', raw: '-', detail: null };
  }
  const detailMatch = raw.match(/^([A-Z0-9_]+)\s*\((.*)\)\s*$/);
  const code = detailMatch ? detailMatch[1] : raw;
  const detail = detailMatch ? detailMatch[2].trim() || null : null;
  if (code === 'APPROVED' || code.startsWith('APPROVED_')) {
    return { label: 'Approved for Execution', color: 'success', raw, detail };
  }
  const labels = {
    REJECTED_HAZIQ_ZERO_SHARES: 'Rejected at L2 (Haziq — 0 Shares)',
    REJECTED_NAWWAR_SENTIMENT_GATE: 'Rejected at L1 (Nawwar — Sentiment)',
    REJECTED_TARIQ_TECHNICAL_SCORE: 'Rejected at L1 (Tariq — Technical)',
    REJECTED_DANIAL_HARD_RULES: 'Rejected at L3 (Danial — Hard Rules)',
    REJECTED_BACKEND_GUARDRAIL: 'Blocked by Backend Guardrail',
  };
  if (labels[code]) {
    return { label: labels[code], color: 'error', raw, detail };
  }
  const humanized = code
    .replace(/_/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
  return {
    label: humanized,
    color: code.startsWith('REJECTED') || code.startsWith('BLOCKED') || code.startsWith('NOT_APPROVED') ? 'error' : 'default',
    raw,
    detail,
  };
};

const toFiniteScore = (val) => {
  if (val === null || val === undefined || typeof val === 'boolean') return null;
  if (typeof val === 'string' && val.trim() === '') return null;
  const n = Number(val);
  return Number.isFinite(n) ? n : null;
};

export const detectScoreFormulaMismatch = (delib, mode = 'SWING') => {
  const modeNorm = String(mode || 'SWING').toUpperCase() === 'DAY' ? 'DAY' : 'SWING';
  const altMode = modeNorm === 'DAY' ? 'SWING' : 'DAY';
  const wTech = modeNorm === 'DAY' ? 0.8 : 0.65;
  const wSent = modeNorm === 'DAY' ? 0.2 : 0.35;
  const altWTech = altMode === 'DAY' ? 0.8 : 0.65;
  const altWSent = altMode === 'DAY' ? 0.2 : 0.35;
  const modeSentGate = modeNorm === 'DAY' ? 50.0 : 80.0;

  const techScore = toFiniteScore(delib?.tariq?.s_tech);
  const sentScore = toFiniteScore(delib?.nawwar?.s_sent_norm);
  const reportedTotal = toFiniteScore(delib?.haziq?.s_total);
  const expectedTotal =
    techScore !== null && sentScore !== null
      ? Number((wTech * techScore + wSent * sentScore).toFixed(1))
      : null;
  const altExpectedTotal =
    techScore !== null && sentScore !== null
      ? Number((altWTech * techScore + altWSent * sentScore).toFixed(1))
      : null;

  const formulaMismatch =
    expectedTotal !== null &&
    reportedTotal !== null &&
    Math.abs(reportedTotal - expectedTotal) > 0.5;
  const alternateModeMatch =
    formulaMismatch &&
    altExpectedTotal !== null &&
    Math.abs(reportedTotal - altExpectedTotal) <= 0.5;

  const displayedGatesPass =
    techScore !== null &&
    techScore >= 60.0 &&
    sentScore !== null &&
    sentScore >= modeSentGate &&
    reportedTotal !== null &&
    reportedTotal >= 65.0;
  const gateDecisionConflict = delib?.haziq?.passed === false && displayedGatesPass;

  const messages = [];
  if (formulaMismatch) {
    const formulaLabel = `${wTech.toFixed(2)}×${techScore} + ${wSent.toFixed(2)}×${sentScore} = ${expectedTotal.toFixed(1)}`;
    const altNote = alternateModeMatch ? ` (matches ${altMode} weighting)` : '';
    messages.push(
      `Formula mismatch: ${modeNorm} expects ${formulaLabel}, but agent reported S_total = ${reportedTotal.toFixed(1)}${altNote}.`
    );
  }
  if (gateDecisionConflict) {
    messages.push(
      `Gate conflict: all displayed ${modeNorm} sub-gates passed (S_tech ≥ 60, S_sent_norm ≥ ${modeSentGate}, S_total ≥ 65), yet Haziq rejected — check Haziq's thesis below for the stricter rule applied.`
    );
  }

  return {
    hasMismatch: formulaMismatch || gateDecisionConflict,
    formulaMismatch,
    gateDecisionConflict,
    expectedTotal,
    reportedTotal,
    expectedMode: modeNorm,
    alternateModeMatch,
    messages,
  };
};

export const buildDeliberationSummary = (delib, mode = 'SWING', nawwarThreshold = null) => {
  const modeNorm = String(mode || 'SWING').toUpperCase() === 'DAY' ? 'DAY' : 'SWING';
  const sentThreshold = toFiniteScore(nawwarThreshold) ?? (modeNorm === 'DAY' ? 50 : 80);

  const hasTariq = Boolean(delib?.tariq && typeof delib.tariq === 'object' && Object.keys(delib.tariq).length > 0);
  const hasNawwar = Boolean(delib?.nawwar && typeof delib.nawwar === 'object' && Object.keys(delib.nawwar).length > 0);
  const techScore = toFiniteScore(delib?.tariq?.s_tech);
  const sentScore = toFiniteScore(delib?.nawwar?.s_sent_norm);
  const totalScore = toFiniteScore(delib?.haziq?.s_total);
  const nawwarMeetsThr = sentScore === null ? true : sentScore >= sentThreshold;
  const nawwarPassed = Boolean(delib?.nawwar?.passed) && nawwarMeetsThr;
  const tariqPassed = Boolean(delib?.tariq?.passed);
  const haziqPassed = delib?.haziq?.passed === true;
  const hasHaziq = Boolean(delib?.haziq && typeof delib.haziq === 'object' && Object.keys(delib.haziq).length > 0);
  const danial = delib?.danial;
  const hasDanial = Boolean(danial && typeof danial === 'object' && Object.keys(danial).length > 0);
  const danialSkipped = hasDanial && (Boolean(danial.skipped) || danial.status === 'MONITORING_ONLY');

  const stagePills = [
    {
      key: 'l1_tech',
      label: 'L1 Tech',
      status: !hasTariq ? 'N/A' : tariqPassed ? 'PASS' : 'FAIL',
      color: !hasTariq ? 'default' : tariqPassed ? 'info' : 'error',
      scoreText: techScore !== null ? String(techScore) : '-',
    },
    {
      key: 'l1_sent',
      label: 'L1 Sent',
      status: !hasNawwar ? 'N/A' : nawwarPassed ? 'PASS' : 'FAIL',
      color: !hasNawwar ? 'default' : nawwarPassed ? 'primary' : 'error',
      scoreText: sentScore !== null ? String(sentScore) : '-',
    },
    {
      key: 'l2_haziq',
      label: 'L2 Haziq',
      status: !hasHaziq ? 'SKIP' : haziqPassed ? 'PASS' : 'REJECT',
      color: !hasHaziq ? 'default' : haziqPassed ? 'success' : 'error',
      scoreText: totalScore !== null ? String(totalScore) : '-',
    },
    (() => {
      const danialChecks = hasDanial && Array.isArray(danial.rule_checks) ? danial.rule_checks : [];
      const danialTotal = danialChecks.length;
      const danialPassedCount = danialChecks.filter((rc) => rc?.passed === true).length;
      const danialHasMismatch = hasDanial && !danialSkipped && danial.passed === true && danialTotal > 0 && danialPassedCount < danialTotal;
      return {
        key: 'l3_danial',
        label: 'L3 Danial',
        status: !hasDanial
          ? 'SKIP'
          : danialSkipped
          ? 'SKIP'
          : danialHasMismatch
          ? 'PARTIAL'
          : danial.passed === true
          ? 'PASS'
          : 'FAIL',
        color: !hasDanial
          ? 'default'
          : danialSkipped
          ? 'info'
          : danialHasMismatch
          ? 'warning'
          : danial.passed === true
          ? 'success'
          : 'error',
        scoreText: hasDanial && !danialSkipped && danial.passed === true && danialTotal > 0
          ? `${danialPassedCount}/${danialTotal}`
          : '-',
      };
    })(),
  ];

  const decision = formatDeliberationDecision(delib?.final_decision);
  const mismatch = detectScoreFormulaMismatch(delib, modeNorm);
  const isApproved = decision.color === 'success';

  let headlineReason = decision.detail || decision.label;
  if (isApproved) {
    headlineReason = `Passed all gates in ${modeNorm} mode (S_total ${totalScore ?? '-'}/100).`;
  } else if (hasTariq && !tariqPassed) {
    headlineReason =
      techScore !== null && techScore < 60.0
        ? `Stopped at L1 Tech: S_tech ${techScore} below required 60.0.`
        : 'Stopped at L1 Tech (rejected by agent — see notes below).';
  } else if (hasNawwar && !nawwarPassed) {
    headlineReason =
      sentScore !== null && sentScore < sentThreshold
        ? `Stopped at L1 Sent: S_sent_norm ${sentScore} below ${modeNorm} gate ${sentThreshold.toFixed(1)}.`
        : 'Stopped at L1 Sent (rejected by agent — see notes below).';
  } else if (hasHaziq && !haziqPassed) {
    if (mismatch.gateDecisionConflict) {
      headlineReason = `Rejected at L2 Haziq despite displayed ${modeNorm} gates passing — see thesis & mismatch warning below.`;
    } else if (totalScore !== null && totalScore < 65.0) {
      headlineReason = `Rejected at L2 Haziq: S_total ${totalScore} below 65.0.`;
    } else if (sentScore !== null && sentScore < sentThreshold) {
      headlineReason = `Rejected at L2 Haziq: S_sent_norm ${sentScore} below ${modeNorm} gate ${sentThreshold.toFixed(1)}.`;
    } else {
      headlineReason = 'Rejected at L2 Haziq (0 shares allocated). See thesis below.';
    }
  } else if (decision.detail) {
    headlineReason = decision.detail;
  }

  return { stagePills, headlineReason };
};

export const formatScoreOutOf100 = (score) => {
  if (score === null || score === undefined || score === '' || typeof score === 'boolean') return '-';
  const num = Number(score);
  if (!Number.isFinite(num)) return '-';
  return `${score}/100`;
};

export const formatOptionalCurrency = (value, decimals = 2) => {
  if (value === null || value === undefined || value === '' || value === '-' || typeof value === 'boolean') return '-';
  const num = Number(value);
  if (!Number.isFinite(num)) return '-';
  return `$${num.toFixed(decimals)}`;
};

export const formatPositiveEquity = (value, formatter) => {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') return '-';
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return '-';
  return formatter(num);
};

export const clampProgressScore = (score) => {
  if (score === null || score === undefined || score === '' || typeof score === 'boolean') return 0;
  const num = Number(score);
  if (!Number.isFinite(num)) return 0;
  return Math.min(100, Math.max(0, num));
};

export const computeRiskRewardRatio = (entry, stopLoss, takeProfit) => {
  if (entry == null || stopLoss == null || takeProfit == null) return '-';
  if (entry === '' || stopLoss === '' || takeProfit === '') return '-';
  if (typeof entry === 'boolean' || typeof stopLoss === 'boolean' || typeof takeProfit === 'boolean') return '-';
  const e = Number(entry);
  const sl = Number(stopLoss);
  const tp = Number(takeProfit);
  if (!Number.isFinite(e) || !Number.isFinite(sl) || !Number.isFinite(tp)) return '-';
  const risk = e - sl;
  if (risk <= 0) return '-';
  const reward = tp - e;
  if (reward <= 0) return '-';
  return `1:${(reward / risk).toFixed(2)}`;
};

export const formatPositionSize = (haziq) => {
  const sharesRaw = haziq?.allocated_shares;
  const hasShares = sharesRaw !== null && sharesRaw !== undefined && sharesRaw !== '' && typeof sharesRaw !== 'boolean';
  const sharesNum = hasShares ? Number(sharesRaw) : NaN;
  const valueStr = formatOptionalCurrency(haziq?.position_value, 2);
  if (!Number.isFinite(sharesNum)) {
    return valueStr === '-' ? '-' : `Value: ${valueStr}`;
  }
  return valueStr === '-' ? `${sharesNum} shares` : `${sharesNum} shares (${valueStr})`;
};

export function AgentsPage({ screenerConfig, onNavigate }) {
  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
      maximumFractionDigits: 0,
    }).format(Number(val) || 0);
  };

  const [loading, setLoading] = useState(true);
  const [activityData, setActivityData] = useState(null);
  const [selectedSymbolIndex, setSelectedSymbolIndex] = useState(0);
  const [errorMsg, setErrorMsg] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [cancellingOrder, setCancellingOrder] = useState(null);
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(() => Number(screenerConfig?.agent_orders_per_page || 10));
  const [pauseBuying, setPauseBuying] = useState(() => Boolean(screenerConfig?.pause_buying));
  const [tradingEnabled, setTradingEnabled] = useState(() =>
    screenerConfig?.trading_enabled !== undefined ? Boolean(screenerConfig.trading_enabled) : true
  );
  const [capitalCeiling, setCapitalCeiling] = useState(() => screenerConfig?.max_buying_power ?? null);
  const [dispatchCountdownSec, setDispatchCountdownSec] = useState(null);
  const [togglingPause, setTogglingPause] = useState(false);
  const [showLastActiveCycle, setShowLastActiveCycle] = useState(false);
  const [cachedLastActive, setCachedLastActive] = useState(() => {
    try {
      const raw = localStorage.getItem('stock_trader_last_active_deliberations');
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });

  // Server-side orders state (HOM-417/418 Option B & AC 7)
  const [ordersPage, setOrdersPage] = useState(0);
  const [ordersFilter, setOrdersFilter] = useState('all');
  const [ordersSearch, setOrdersSearch] = useState('');
  const [ordersSideFilter, setOrdersSideFilter] = useState('all');
  const [ordersQtyFilter, setOrdersQtyFilter] = useState('all');
  const [ordersPnlFilter, setOrdersPnlFilter] = useState('all');
  const [ordersStatusFilter, setOrdersStatusFilter] = useState('all');
  const [ordersSourceFilter, setOrdersSourceFilter] = useState('all');
  const [ordersModeFilter, setOrdersModeFilter] = useState('all');
  const [ordersDateFrom, setOrdersDateFrom] = useState('');
  const [ordersDateTo, setOrdersDateTo] = useState('');
  const [ordersSortBy, setOrdersSortBy] = useState('created_at');
  const [ordersSortDir, setOrdersSortDir] = useState('desc');
  const [ordersSummary, setOrdersSummary] = useState(null);
  const [paginatedOrders, setPaginatedOrders] = useState([]);
  const [ordersTotal, setOrdersTotal] = useState(0);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const ordersFetchSeqRef = useRef(0);
  const [thesisModalOrder, setThesisModalOrder] = useState(null);

  // K-Line Chart Drawer & Live Price state
  const [chartDrawerOpen, setChartDrawerOpen] = useState(false);
  const [selectedChartStock, setSelectedChartStock] = useState(null);
  const [modalCurrentPrice, setModalCurrentPrice] = useState(null);
  const [modalPriceLoading, setModalPriceLoading] = useState(false);

  const handleOpenChart = (symbol, price) => {
    setSelectedChartStock({
      symbol,
      name: symbol,
      price: price || 0,
    });
    setChartDrawerOpen(true);
  };

  useEffect(() => {
    if (!thesisModalOrder?.symbol) {
      setModalCurrentPrice(null);
      return;
    }
    let active = true;
    setModalPriceLoading(true);
    apiFetch(`/api/kline?symbol=${encodeURIComponent(thesisModalOrder.symbol)}&interval=day&num=10`)
      .then((res) => res.json())
      .then((data) => {
        if (active && data?.candles?.length > 0) {
          const latest = data.candles[data.candles.length - 1];
          if (latest && latest.close != null) {
            setModalCurrentPrice(latest.close);
          }
        }
      })
      .catch(() => {})
      .finally(() => {
        if (active) setModalPriceLoading(false);
      });
    return () => {
      active = false;
    };
  }, [thesisModalOrder]);

  useEffect(() => {
    if (screenerConfig?.agent_orders_per_page) {
      setRowsPerPage(Number(screenerConfig.agent_orders_per_page));
    }
    if (screenerConfig?.pause_buying !== undefined) {
      setPauseBuying(Boolean(screenerConfig.pause_buying));
    }
    if (screenerConfig?.trading_enabled !== undefined) {
      setTradingEnabled(Boolean(screenerConfig.trading_enabled));
    }
    if (screenerConfig?.max_buying_power !== undefined) {
      setCapitalCeiling(screenerConfig.max_buying_power);
    }
  }, [screenerConfig?.agent_orders_per_page, screenerConfig?.pause_buying, screenerConfig?.trading_enabled, screenerConfig?.max_buying_power]);

  const fetchOrders = useCallback(async (
    p = ordersPage,
    limit = rowsPerPage,
    filt = ordersFilter,
    srch = ordersSearch,
    sideFilt = ordersSideFilter,
    qtyFilt = ordersQtyFilter,
    pnlFilt = ordersPnlFilter,
    statusFilt = ordersStatusFilter,
    sourceFilt = ordersSourceFilter,
    modeFilt = ordersModeFilter,
    dateFrom = ordersDateFrom,
    dateTo = ordersDateTo,
    sortBy = ordersSortBy,
    sortDir = ordersSortDir
  ) => {
    const seq = ++ordersFetchSeqRef.current;
    try {
      setOrdersLoading(true);
      const params = new URLSearchParams({
        page: p + 1,
        limit,
        filter: filt,
      });
      if (srch && srch.trim()) params.append('search', srch.trim());
      if (sideFilt && sideFilt !== 'all') params.append('side', sideFilt);
      if (qtyFilt && qtyFilt !== 'all') params.append('qty_filter', qtyFilt);
      if (pnlFilt && pnlFilt !== 'all') params.append('pnl_filter', pnlFilt);
      if (statusFilt && statusFilt !== 'all') params.append('status', statusFilt);
      if (sourceFilt && sourceFilt !== 'all') params.append('source', sourceFilt);
      if (modeFilt && modeFilt !== 'all') params.append('trading_mode', modeFilt);
      if (dateFrom) params.append('date_from', dateFrom);
      if (dateTo) params.append('date_to', dateTo);
      if (sortBy) params.append('sort_by', sortBy);
      if (sortDir) params.append('sort_dir', sortDir);

      const res = await apiFetch(`/api/agents/orders?${params.toString()}`);
      if (seq !== ordersFetchSeqRef.current) return;
      if (res.ok) {
        const json = await res.json();
        if (seq !== ordersFetchSeqRef.current) return;
        setPaginatedOrders(json.orders || []);
        setOrdersTotal(json.total !== undefined ? json.total : (json.orders?.length || 0));
        setOrdersSummary(json.summary || null);
      }
    } catch (err) {
      if (seq === ordersFetchSeqRef.current) {
        console.warn('[AgentsPage] Fetch orders error:', err);
      }
    } finally {
      if (seq === ordersFetchSeqRef.current) {
        setOrdersLoading(false);
      }
    }
  }, [
    ordersPage,
    rowsPerPage,
    ordersFilter,
    ordersSearch,
    ordersSideFilter,
    ordersQtyFilter,
    ordersPnlFilter,
    ordersStatusFilter,
    ordersSourceFilter,
    ordersModeFilter,
    ordersDateFrom,
    ordersDateTo,
    ordersSortBy,
    ordersSortDir,
  ]);

  useEffect(() => {
    fetchOrders(
      ordersPage,
      rowsPerPage,
      ordersFilter,
      ordersSearch,
      ordersSideFilter,
      ordersQtyFilter,
      ordersPnlFilter,
      ordersStatusFilter,
      ordersSourceFilter,
      ordersModeFilter,
      ordersDateFrom,
      ordersDateTo,
      ordersSortBy,
      ordersSortDir
    );
  }, [
    fetchOrders,
    ordersPage,
    rowsPerPage,
    ordersFilter,
    ordersSearch,
    ordersSideFilter,
    ordersQtyFilter,
    ordersPnlFilter,
    ordersStatusFilter,
    ordersSourceFilter,
    ordersModeFilter,
    ordersDateFrom,
    ordersDateTo,
    ordersSortBy,
    ordersSortDir,
  ]);

  const handleSortOrders = useCallback((column) => {
    const defaultDir = (column === 'symbol' || column === 'status') ? 'asc' : 'desc';
    setOrdersSortDir((prevDir) => (ordersSortBy === column ? (prevDir === 'desc' ? 'asc' : 'desc') : defaultDir));
    setOrdersSortBy(column);
    setOrdersPage(0);
  }, [ordersSortBy]);

  const handleFilterByOrderRef = useCallback((refId, targetSide = null) => {
    if (!refId) return;
    if (thesisModalOrder) setThesisModalOrder(null);
    const cleanRef = String(refId).trim();
    const desiredSide = targetSide || 'all';
    setOrdersSearch(cleanRef);
    setOrdersFilter('all');
    setOrdersSideFilter(desiredSide);
    setOrdersQtyFilter('all');
    setOrdersPnlFilter('all');
    setOrdersStatusFilter('all');
    setOrdersSourceFilter('all');
    setOrdersModeFilter('all');
    setOrdersDateFrom('');
    setOrdersDateTo('');
    setOrdersPage(0);
  }, [thesisModalOrder]);

  const handleExportOrdersCsv = useCallback(() => {
    if (!paginatedOrders.length) return;
    const headers = [
      'Order ID',
      'Symbol',
      'Mode',
      'Side',
      'Qty',
      'Dealt Qty',
      'Order Price',
      'Exec Price',
      'Notional USD',
      'Gross P/L USD',
      'Fees USD',
      'Net P/L USD',
      'Hold Duration',
      'Stop Loss',
      'Take Profit',
      'Status',
      'Source',
      'Exit Trigger',
      'Buy/Sell Ref',
      'Thesis',
      'Created At',
    ];
    const rows = paginatedOrders.map((ord) => [
      ord.order_id || ord.client_order_id || '',
      ord.symbol || '',
      ord.trading_mode || 'DAY',
      ord.order_side || ord.side || '',
      ord.quantity ?? '',
      ord.dealt_qty ?? '',
      ord.entry_price ?? ord.price ?? '',
      ord.dealt_avg_price ?? '',
      ord.notional_usd ?? '',
      ord.realized_pnl_usd ?? '',
      ord.fees_usd ?? '',
      ord.net_realized_pnl_usd ?? '',
      ord.hold_duration || '',
      ord.stop_loss_price ?? '',
      ord.take_profit_price ?? '',
      ord.status || '',
      ord.source || 'AGENT_PIPELINE',
      ord.exit_trigger || '',
      ord.buy_order_ref || '',
      ord.thesis || ord.message || '',
      ord.created_at || '',
    ]);
    const csv = [headers, ...rows].map((r) => r.map(escapeCsvCell).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `paper-orders-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }, [paginatedOrders]);

  const fetchPauseBuying = useCallback(async () => {
    try {
      const [pauseRes, tradingRes, configRes] = await Promise.all([
        apiFetch('/api/agents/pause-buying'),
        apiFetch('/api/trading-enabled'),
        apiFetch('/api/screener/config'),
      ]);
      if (pauseRes.ok) {
        const data = await pauseRes.json();
        setPauseBuying(Boolean(data.pause_buying));
      }
      if (tradingRes.ok) {
        const tradingData = await tradingRes.json();
        if (tradingData.trading_enabled !== undefined) {
          setTradingEnabled(Boolean(tradingData.trading_enabled));
        }
      }
      if (configRes.ok) {
        const cfgData = await configRes.json();
        if (cfgData?.config && Object.prototype.hasOwnProperty.call(cfgData.config, 'max_buying_power')) {
          setCapitalCeiling(cfgData.config.max_buying_power);
        }
      }
    } catch (err) {
      console.warn('[AgentsPage] Fetch pause-buying/trading-enabled/config error:', err);
    }
  }, []);

  const handleTogglePauseBuying = async () => {
    try {
      setTogglingPause(true);
      setErrorMsg(null);
      setSuccessMsg(null);
      const targetState = !pauseBuying;
      const res = await apiFetch('/api/agents/pause-buying', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paused: targetState }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setPauseBuying(targetState);
      setSuccessMsg(data.message || (targetState ? 'New buying paused.' : 'Buying resumed.'));
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('screener-config-updated'));
      }
      await fetchActivity();
      await fetchOrders();
    } catch (err) {
      if (!err?.isAuthExpired && !err?.isAuthRedirecting) {
        setErrorMsg('Error updating pause-buying status: ' + err.message);
      }
    } finally {
      setTogglingPause(false);
    }
  };

  const fetchActivity = useCallback(async () => {
    try {
      setLoading(true);
      const res = await apiFetch('/api/agents/activity?limit=50');
      if (!res.ok) {
        throw new Error(`HTTP error ${res.status}`);
      }
      const data = await res.json();
      setActivityData(data);
      setErrorMsg(null);
    } catch (err) {
      if (err?.isAuthExpired || err?.isAuthRedirecting) {
        if (err?.isAuthExpired) setSessionExpired(true);
        setErrorMsg(null);
      } else {
        console.error('[AgentsPage] Fetch error:', err);
        setErrorMsg('Failed to load agent activity from Bridge: ' + err.message);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const handleSessionExpired = () => {
      setSessionExpired(true);
      setErrorMsg(null);
    };
    const handleSessionRecovered = () => setSessionExpired(false);
    if (typeof window !== 'undefined') {
      window.addEventListener('auth-session-expired', handleSessionExpired);
      window.addEventListener('auth-session-recovered', handleSessionRecovered);
      return () => {
        window.removeEventListener('auth-session-expired', handleSessionExpired);
        window.removeEventListener('auth-session-recovered', handleSessionRecovered);
      };
    }
  }, []);

  useEffect(() => {
    if (sessionExpired) return undefined;
    fetchActivity();
    fetchPauseBuying();
    const interval = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      fetchActivity();
      fetchPauseBuying();
    }, 10000);
    return () => clearInterval(interval);
  }, [fetchActivity, fetchPauseBuying, sessionExpired]);

  const handleCancelOrder = async (orderId) => {
    if (!orderId) return;
    try {
      setCancellingOrder(orderId);
      setErrorMsg(null);
      setSuccessMsg(null);
      const res = await apiFetch(`/api/agents/orders/${encodeURIComponent(orderId)}/cancel`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || data.detail || `HTTP ${res.status}`);
      }
      setSuccessMsg(data.message || `Order ${orderId} successfully cancelled.`);
      await fetchActivity();
      await fetchOrders();
    } catch (err) {
      if (!err?.isAuthExpired && !err?.isAuthRedirecting) {
        setErrorMsg('Error cancelling order: ' + err.message);
      }
    } finally {
      setCancellingOrder(null);
    }
  };

  const deliberations = activityData?.deliberations || [];
  const lastActiveSource = activityData?.last_active_deliberations?.length
    ? { cycle_id: activityData?.last_active_cycle_id || null, deliberations: activityData.last_active_deliberations }
    : cachedLastActive;
  const displayedDeliberations =
    deliberations.length > 0
      ? deliberations
      : showLastActiveCycle && lastActiveSource?.deliberations?.length
      ? lastActiveSource.deliberations
      : [];
  const selectedDelib = displayedDeliberations[selectedSymbolIndex] || displayedDeliberations[0] || null;
  const orders = activityData?.orders || [];
  const stats = activityData?.stats || {};
  const cycles = activityData?.cycles || [];
  const latestCycle = cycles[0] || null;
  const stageStatus = activityData?.stage_status || null;
  const dispatchTelemetry = activityData?.dispatch_telemetry || null;
  const agentStatuses = activityData?.agent_statuses || null;

  useEffect(() => {
    if (deliberations.length > 0) {
      const payload = {
        cycle_id: latestCycle?.cycle_id || null,
        deliberations,
      };
      setCachedLastActive(payload);
      setShowLastActiveCycle(false);
      try {
        localStorage.setItem('stock_trader_last_active_deliberations', JSON.stringify(payload));
      } catch {
        // Ignore storage quota errors
      }
    }
  }, [deliberations, latestCycle?.cycle_id]);

  useEffect(() => {
    const nextIso = dispatchTelemetry?.next_dispatch_at;
    const loopState = dispatchTelemetry?.loop_state;
    if (!nextIso || loopState !== 'sleeping' || !tradingEnabled) {
      setDispatchCountdownSec(null);
      return;
    }
    const updateCountdown = () => {
      const targetMs = Date.parse(nextIso);
      if (Number.isNaN(targetMs)) {
        setDispatchCountdownSec(null);
        return;
      }
      const diffSec = Math.max(0, Math.ceil((targetMs - Date.now()) / 1000));
      setDispatchCountdownSec(diffSec);
    };
    updateCountdown();
    const timer = setInterval(updateCountdown, 1000);
    return () => clearInterval(timer);
  }, [dispatchTelemetry?.next_dispatch_at, dispatchTelemetry?.loop_state, tradingEnabled]);

  useEffect(() => {
    if (sessionExpired) return undefined;
    const poll = setInterval(() => {
      fetchActivity();
    }, 10000);
    return () => clearInterval(poll);
  }, [sessionExpired, fetchActivity]);
  const approvedCount = deliberations.filter((d) => d.final_decision?.includes('APPROVED')).length;
  const totalCandidatesCount = deliberations.length || latestCycle?.total_candidates || 0;

  const getStageFlowBadgeProps = (status) => {
    switch (status) {
      case 'ACTIVE':
        return { bgcolor: sneatTokens.success.main, color: '#fff' };
      case 'PAUSED':
        return { bgcolor: sneatTokens.warning.main, color: '#fff' };
      case 'IDLE':
        return { bgcolor: sneatTokens.info.main, color: '#fff' };
      case 'SKIPPED':
        return { bgcolor: sneatTokens.secondary.light, color: '#fff' };
      case 'DISABLED':
      default:
        return { bgcolor: sneatTokens.secondary.main, color: '#fff' };
    }
  };

  const resolveStageFlow = (stageKey, flowKey) => {
    if (!tradingEnabled) {
      return { status: 'DISABLED', count: 0, last_activity: null, reason: 'Trading is disabled' };
    }
    const apiFlow = stageStatus?.[stageKey]?.[flowKey];
    if (apiFlow && apiFlow.status) {
      return apiFlow;
    }
    if (flowKey === 'buying') {
      return {
        status: pauseBuying ? 'PAUSED' : 'ACTIVE',
        count: 0,
        last_activity: null,
        reason: pauseBuying ? 'Buying paused' : 'Watchlist buying active',
      };
    }
    if (stageKey === 'l3') {
      return {
        status: 'SKIPPED',
        count: 0,
        last_activity: null,
        reason: 'L3 audit skipped for held position monitoring',
      };
    }
    const monitored = activityData?.monitored_positions_count ?? stats?.monitored_positions ?? 0;
    return {
      status: monitored > 0 ? 'ACTIVE' : 'IDLE',
      count: monitored,
      last_activity: null,
      reason: monitored > 0 ? `Monitoring ${monitored} held position(s)` : 'No held positions',
    };
  };

  const pipelinePillSx = {
    height: 22,
    width: '100%',
    fontSize: '0.65rem',
    fontWeight: 700,
    lineHeight: 1,
    '& .MuiChip-label': {
      px: 0.75,
      lineHeight: 1,
      paddingTop: '1px',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      width: '100%',
    },
  };

  const renderAgentStatusPill = (agentKey, shortName = null) => {
    const st = agentStatuses?.[agentKey] || {};
    const statusVal = String(st.status || 'idle').toLowerCase();
    const chipColor =
      statusVal === 'analyzing' || statusVal === 'triggered' || statusVal === 'running'
        ? 'info'
        : statusVal === 'skipped_running'
        ? 'warning'
        : statusVal === 'completed'
        ? 'success'
        : statusVal === 'error'
        ? 'error'
        : 'default';
    const reasonText =
      st.reason && st.reason.trim().toLowerCase() !== statusVal
        ? st.reason
        : st.last_updated_at
        ? `Updated ${new Date(st.last_updated_at).toLocaleTimeString()}`
        : 'Ready for next cycle';
    const labelText = shortName ? `${shortName}: ${statusVal.toUpperCase()}` : statusVal.toUpperCase();
    return (
      <Tooltip key={agentKey} title={`${agentKey.toUpperCase()}: ${reasonText}`} arrow>
        <Chip
          id={`agent-status-badge-${agentKey}`}
          size="small"
          color={chipColor}
          label={labelText}
          sx={{
            height: 18,
            fontWeight: 700,
            fontSize: '0.6rem',
            textTransform: 'uppercase',
            '& .MuiChip-label': { px: 0.75, lineHeight: 1 },
          }}
        />
      </Tooltip>
    );
  };

  const renderStageFlowPill = (stageKey, flowKey) => {
    const data = resolveStageFlow(stageKey, flowKey);
    const badgeStyle = getStageFlowBadgeProps(data.status);
    const isL3Skipped = stageKey === 'l3' && flowKey === 'selling' && data.status === 'SKIPPED';
    const chipLabel =
      data.status === 'ACTIVE' && data.count > 0 ? (
        `${data.status} (${data.count})`
      ) : isL3Skipped ? (
        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.35 }}>
          <span>{data.status}</span>
          <InfoOutlinedIcon sx={{ fontSize: 12 }} />
        </Box>
      ) : (
        data.status
      );
    const baseReason = isL3Skipped
      ? 'Exit Sentinel bypasses L3 entry risk rules when monitoring or selling held positions.'
      : data.reason;
    const tooltipText = [baseReason, data.last_activity ? `Last: ${data.last_activity}` : null]
      .filter(Boolean)
      .join(' • ');
    return (
      <Tooltip title={tooltipText || data.status} arrow>
        <Chip
          data-testid={`stage-${stageKey}-${flowKey}-chip`}
          label={chipLabel}
          size="small"
          sx={{
            ...pipelinePillSx,
            bgcolor: badgeStyle.bgcolor,
            color: badgeStyle.color,
          }}
        />
      </Tooltip>
    );
  };

  return (
    <Box sx={{ width: '100%', maxWidth: '100%', overflowX: 'hidden', py: 1 }}>
      {/* Top Header */}
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          justifyContent: 'space-between',
          alignItems: { xs: 'flex-start', md: 'center' },
          gap: 2,
          mb: 3,
        }}
      >
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <PsychologyIcon sx={{ color: sneatTokens.primary.main, fontSize: 32 }} />
            <Typography variant="h5" sx={{ fontWeight: 700 }}>
              L1–L4: Agent Team Activity
            </Typography>
            <Chip
              label="Moomoo OpenD Paper Trading (SIMULATE)"
              size="small"
              sx={{
                bgcolor: sneatTokens.info.soft,
                color: sneatTokens.info.main,
                fontWeight: 700,
                fontSize: '0.75rem',
              }}
            />
          </Box>
          <Typography variant="body2" sx={{ color: 'text.secondary', mt: 0.5, wordBreak: 'break-word' }}>
            Agent Decision Pipeline: L0 Screener → L1 Tariq &amp; Nawwar → L2 Haziq → L3 Danial → L4 Moomoo OpenD
          </Typography>
        </Box>

        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
          <Button
            id="btn-toggle-pause-buying"
            variant="contained"
            color={pauseBuying ? 'success' : 'warning'}
            size="medium"
            startIcon={pauseBuying ? <PlayArrowIcon /> : <PauseCircleOutlineIcon />}
            onClick={handleTogglePauseBuying}
            disabled={!tradingEnabled || togglingPause || loading}
            sx={{
              borderRadius: 2,
              fontWeight: 700,
              textTransform: 'none',
              boxShadow: pauseBuying ? '0 2px 8px rgba(46, 204, 113, 0.3)' : '0 2px 8px rgba(255, 171, 0, 0.3)',
            }}
          >
            {togglingPause ? (
              <CircularProgress size={18} color="inherit" />
            ) : pauseBuying ? (
              'Resume Buying'
            ) : (
              'Pause Buying'
            )}
          </Button>

          <Button
            id="btn-refresh-agents"
            variant="outlined"
            size="medium"
            startIcon={<RefreshIcon />}
            onClick={fetchActivity}
            disabled={loading}
            sx={{ borderRadius: 2, textTransform: 'none' }}
          >
            Refresh
          </Button>
        </Box>
      </Box>

      {/* Notifications */}
      {errorMsg && (
        <Alert severity="error" sx={{ mb: 2, borderRadius: 2 }} onClose={() => setErrorMsg(null)}>
          {errorMsg}
        </Alert>
      )}
      {successMsg && (
        <Alert severity="success" sx={{ mb: 2, borderRadius: 2 }} onClose={() => setSuccessMsg(null)}>
          {successMsg}
        </Alert>
      )}

      {/* Alert Trading Disabled (Master Switch OFF) */}
      {!tradingEnabled && (
        <Alert
          severity="warning"
          id="alert-agents-trading-disabled"
          sx={{
            mb: 3,
            borderRadius: 2.5,
            border: '1px solid var(--mm-border)',
            backgroundColor: 'rgba(133, 146, 163, 0.12)',
            color: 'text.primary',
            alignItems: 'center',
            '& .MuiAlert-icon': { color: sneatTokens.secondary.main },
          }}
          icon={<PowerSettingsNewIcon sx={{ fontSize: 28 }} />}
        >
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: 800 }}>
              TRADING: OFF (L0–L4 DISABLED)
            </Typography>
            <Typography variant="body2" sx={{ mt: 0.25 }}>
              Master Trading Switch is OFF in Settings. L0 screening, L1–L4 agent deliberations, buy orders, and sell/exit orders are all disabled.
            </Typography>
          </Box>
        </Alert>
      )}

      {/* Alert Monitor-Only Mode (Buying Paused) - Compact Single-Line Strip */}
      {tradingEnabled && pauseBuying && (
        <Alert
          severity="warning"
          id="alert-pause-buying-active"
          sx={{
            mb: 2,
            py: 0.5,
            px: 1.5,
            borderRadius: 2,
            border: '1px solid',
            borderColor: 'warning.main',
            alignItems: 'center',
            '& .MuiAlert-message': { py: 0.25, width: '100%' },
          }}
          icon={<PauseCircleOutlineIcon sx={{ fontSize: 20 }} />}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <Typography variant="caption" sx={{ fontWeight: 800, letterSpacing: 0.3 }}>
              MONITOR-ONLY MODE ACTIVE (BUYING PAUSED)
            </Typography>
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              — Buying paused; L0 Screener halted, L4 portfolio monitoring &amp; Exit Sentinel selling remain active.
            </Typography>
          </Box>
        </Alert>
      )}

      {/* Summary Header: Uniform 4-Column Cycle Metric Bar */}
      <Card sx={{ mb: 2.5, borderRadius: 2.5, border: '1px solid', borderColor: 'divider' }}>
        <CardContent sx={{ p: { xs: 2, sm: 2.25 }, '&:last-child': { pb: { xs: 2, sm: 2.25 } } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.75 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <PsychologyIcon sx={{ fontSize: 20, color: sneatTokens.info.main }} />
              <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 800, letterSpacing: 0.6 }}>
                LATEST CYCLE STATUS
              </Typography>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Chip
                id="chip-capital-ceiling"
                variant="outlined"
                label={`Capital Ceiling: ${formatPositiveEquity(capitalCeiling, formatCurrency)}`}
                size="small"
                sx={{
                  color: 'text.primary',
                  borderColor: 'divider',
                  fontSize: '0.72rem',
                  fontWeight: 600,
                }}
              />
              {latestCycle?.cycle_id && (
                <Tooltip title={`Full Cycle ID: ${latestCycle.cycle_id}`} arrow>
                  <Chip
                    id="chip-latest-cycle-id"
                    variant="outlined"
                    label={`Cycle: ${latestCycle.cycle_id}`}
                    size="small"
                    sx={{
                      color: 'text.secondary',
                      borderColor: 'divider',
                      fontSize: '0.72rem',
                      fontFamily: 'monospace',
                      maxWidth: { xs: '100%', sm: 280 },
                      '& .MuiChip-label': { overflow: 'hidden', textOverflow: 'ellipsis' },
                    }}
                  />
                </Tooltip>
              )}
            </Box>
          </Box>

          <Box
            id="latest-cycle-metrics-bar"
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: 'repeat(2, 1fr)', md: 'repeat(4, 1fr)' },
              gap: 1.5,
            }}
          >
            <Box sx={{ p: 1.5, borderRadius: 2, bgcolor: 'background.default', border: '1px solid', borderColor: 'divider' }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontSize: '0.72rem', fontWeight: 600 }}>
                L0 Screener Buy Candidates
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, mt: 0.5 }}>
                <Typography variant="h5" sx={{ fontWeight: 800, color: pauseBuying ? sneatTokens.warning.main : sneatTokens.info.main }}>
                  {latestCycle?.watchlist_candidates ?? activityData?.watchlist_candidates_count ?? 0}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  {pauseBuying ? '(Paused)' : 'vetted'}
                </Typography>
              </Box>
            </Box>

            <Box sx={{ p: 1.5, borderRadius: 2, bgcolor: 'background.default', border: '1px solid', borderColor: 'divider' }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontSize: '0.72rem', fontWeight: 600 }}>
                Passed Candidates
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, mt: 0.5 }}>
                <Typography
                  id="chip-actual-passed-count"
                  variant="h5"
                  sx={{ fontWeight: 800, color: approvedCount > 0 ? sneatTokens.success.main : 'text.primary' }}
                >
                  {approvedCount} / {totalCandidatesCount}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  approved
                </Typography>
              </Box>
            </Box>

            <Box sx={{ p: 1.5, borderRadius: 2, bgcolor: 'background.default', border: '1px solid', borderColor: 'divider' }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontSize: '0.72rem', fontWeight: 600 }}>
                Orders Placed
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, mt: 0.5 }}>
                <Typography variant="h5" sx={{ fontWeight: 800, color: sneatTokens.primary.main }}>
                  {latestCycle?.orders_placed ?? orders.length}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  in cycle
                </Typography>
              </Box>
            </Box>

            <Box sx={{ p: 1.5, borderRadius: 2, bgcolor: 'background.default', border: '1px solid', borderColor: 'divider' }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontSize: '0.72rem', fontWeight: 600 }}>
                Active Portfolio Monitoring
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 0.75, mt: 0.5 }}>
                <Typography variant="h5" sx={{ fontWeight: 800, color: sneatTokens.success.main }}>
                  {latestCycle?.monitored_positions ?? activityData?.monitored_positions_count ?? 0}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  held active
                </Typography>
              </Box>
            </Box>
          </Box>
        </CardContent>
      </Card>

      {/* Half-Width Single-Column Pipeline + Stock Candidate Selector (HOM-533) */}
      <Grid container spacing={2} sx={{ mb: 3 }} alignItems="stretch">
        <Grid item xs={12} md={6}>
          <Card sx={{ height: '100%', borderRadius: 2.5, border: '1px solid', borderColor: 'divider' }}>
            <CardContent sx={{ p: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25, flexWrap: 'wrap', gap: 1 }}>
                <Box>
                  <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                    Agent Team Decision Pipeline Flow
                  </Typography>
                  <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block' }}>
                    Last dispatch: {dispatchTelemetry?.last_dispatch_at ? new Date(dispatchTelemetry.last_dispatch_at).toLocaleTimeString() : 'Pending'}
                    {' • '}
                    Interval: <strong id="dispatch-interval-label">{formatDurationMmSs(dispatchTelemetry?.interval_seconds ?? screenerConfig?.scan_interval_seconds ?? 300)} ({dispatchTelemetry?.interval_seconds ?? screenerConfig?.scan_interval_seconds ?? 300}s)</strong>
                  </Typography>
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                  <Chip
                    id="dispatch-countdown-chip"
                    size="small"
                    color={
                      !tradingEnabled || dispatchTelemetry?.loop_state === 'disabled'
                        ? 'default'
                        : dispatchTelemetry?.loop_state === 'running'
                        ? 'info'
                        : 'primary'
                    }
                    label={
                      !tradingEnabled || dispatchTelemetry?.loop_state === 'disabled'
                        ? 'Loop Disabled (Trading OFF)'
                        : dispatchTelemetry?.loop_state === 'running'
                        ? 'Dispatching Cycle...'
                        : dispatchCountdownSec !== null
                        ? `Next dispatch in ${formatDurationMmSs(dispatchCountdownSec)} (${dispatchCountdownSec}s)`
                        : `Loop: ${dispatchTelemetry?.loop_state || 'starting'}`
                    }
                    sx={{ height: 22, fontSize: '0.7rem', fontWeight: 700 }}
                  />
                  <Chip
                    id="chip-active-portfolio-watch"
                    icon={tradingEnabled ? <SecurityIcon sx={{ fontSize: 14 }} /> : <PowerSettingsNewIcon sx={{ fontSize: 14 }} />}
                    label={
                      tradingEnabled
                        ? `${activityData?.monitored_positions_count ?? latestCycle?.monitored_positions ?? 0} Held (ACTIVE)`
                        : `${activityData?.monitored_positions_count ?? latestCycle?.monitored_positions ?? 0} Held (DISABLED)`
                    }
                    size="small"
                    sx={{
                      height: 22,
                      fontSize: '0.7rem',
                      fontWeight: 700,
                      bgcolor: tradingEnabled ? sneatTokens.success.soft : 'rgba(133, 146, 163, 0.16)',
                      color: tradingEnabled ? sneatTokens.success.main : sneatTokens.secondary.main,
                      border: '1px solid',
                      borderColor: tradingEnabled ? sneatTokens.success.main : sneatTokens.secondary.main,
                      '& .MuiChip-icon': { color: tradingEnabled ? sneatTokens.success.main : sneatTokens.secondary.main },
                    }}
                  />
                </Box>
              </Box>

              {/* Column Headers */}
              <Box
                sx={{
                  display: { xs: 'none', sm: 'grid' },
                  gridTemplateColumns: '1.35fr 84px 84px 84px',
                  gap: 0.75,
                  px: 1.25,
                  pb: 0.5,
                  fontSize: '0.62rem',
                  fontWeight: 700,
                  color: 'text.secondary',
                  letterSpacing: 0.4,
                  textTransform: 'uppercase',
                }}
              >
                <Box>Stage</Box>
                <Box sx={{ textAlign: 'center' }}>Output</Box>
                <Box sx={{ textAlign: 'center' }}>Buying</Box>
                <Box sx={{ textAlign: 'center' }}>Selling</Box>
              </Box>

              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
                {/* L0 Screener */}
                <Paper
                  elevation={0}
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', sm: '1.35fr 84px 174px' },
                    alignItems: 'center',
                    gap: 0.75,
                    px: 1.25,
                    py: 0.75,
                    borderRadius: 1.75,
                    bgcolor: 'action.hover',
                    border: '1px solid',
                    borderColor: !tradingEnabled ? sneatTokens.secondary.main : (pauseBuying ? sneatTokens.warning.main : 'divider'),
                    opacity: tradingEnabled ? 1 : 0.65,
                  }}
                >
                  <Box sx={{ minWidth: 0 }}>
                    <Typography variant="caption" sx={{ fontWeight: 700, fontSize: '0.62rem', color: !tradingEnabled ? sneatTokens.secondary.main : 'text.secondary', display: 'block', lineHeight: 1.2 }}>
                      L0 SCREENER
                    </Typography>
                    <Typography variant="body2" sx={{ fontWeight: 700, fontSize: '0.78rem', lineHeight: 1.25 }} noWrap>
                      Buy Candidates
                    </Typography>
                  </Box>
                  <Chip
                    label={`${activityData?.watchlist_candidates_count ?? latestCycle?.watchlist_candidates ?? 0} Found`}
                    size="small"
                    variant="outlined"
                    sx={{
                      ...pipelinePillSx,
                      borderColor: 'divider',
                      color: 'text.primary',
                    }}
                  />
                  <Chip
                    id="chip-l0-buy-candidates"
                    label={
                      !tradingEnabled
                        ? 'Buy: DISABLED (Screener)'
                        : (pauseBuying ? 'Buy: PAUSED (Screener)' : 'Buy: ACTIVE (Screener)')
                    }
                    size="small"
                    variant="outlined"
                    sx={{
                      ...pipelinePillSx,
                      borderColor: !tradingEnabled ? sneatTokens.secondary.main : (pauseBuying ? sneatTokens.warning.main : sneatTokens.success.main),
                      color: !tradingEnabled ? sneatTokens.secondary.main : (pauseBuying ? sneatTokens.warning.main : sneatTokens.success.main),
                    }}
                  />
                </Paper>

                {/* L1 - L4 Stages */}
                {[
                  {
                    key: 'l1',
                    title: 'L1 INTELLIGENCE',
                    agent: 'Tariq & Nawwar',
                    agentBadges: [
                      { key: 'tariq', label: 'Tariq' },
                      { key: 'nawwar', label: 'Nawwar' },
                    ],
                    token: sneatTokens.info,
                    outputCount: latestCycle?.passed_l1 ?? 0,
                    outputLabel: tradingEnabled ? `${latestCycle?.passed_l1 ?? 0} Passed` : 'DISABLED',
                  },
                  {
                    key: 'l2',
                    title: 'L2 STRATEGY & PORTFOLIO',
                    agent: 'Haziq (Lead)',
                    agentBadges: [{ key: 'haziq' }],
                    token: sneatTokens.primary,
                    outputCount: latestCycle?.passed_l2 ?? 0,
                    outputLabel: tradingEnabled ? `${latestCycle?.passed_l2 ?? 0} Passed` : 'DISABLED',
                  },
                  {
                    key: 'l3',
                    title: 'L3 RISK AUDIT',
                    agent: 'Danial Risk Audit',
                    agentBadges: [{ key: 'danial' }],
                    token: sneatTokens.warning,
                    outputCount: latestCycle?.passed_l3 ?? 0,
                    outputLabel: tradingEnabled ? `${latestCycle?.passed_l3 ?? 0} Passed` : 'DISABLED',
                  },
                  {
                    key: 'l4',
                    title: 'L4 EXECUTION',
                    agent: 'Moomoo OpenD Paper',
                    agentBadges: [],
                    token: sneatTokens.success,
                    chipId: 'chip-pipeline-l4-status',
                    outputCount: latestCycle?.orders_placed ?? orders.length,
                    isMonitorOnly: tradingEnabled && pauseBuying,
                    outputLabel: !tradingEnabled
                      ? 'DISABLED'
                      : (pauseBuying ? 'Monitor-Only' : `${latestCycle?.orders_placed ?? orders.length} Orders`),
                  },
                ].map((stage) => {
                  const outputChipSx = !tradingEnabled
                    ? { bgcolor: sneatTokens.secondary.main, color: '#fff' }
                    : stage.isMonitorOnly
                      ? { bgcolor: 'transparent', border: '1px solid', borderColor: sneatTokens.warning.main, color: sneatTokens.warning.main }
                      : stage.outputCount > 0
                        ? { bgcolor: sneatTokens.success.main, color: '#fff' }
                        : { bgcolor: 'transparent', border: '1px solid', borderColor: 'divider', color: 'text.primary' };
                  return (
                  <Paper
                    key={stage.key}
                    data-testid={`stage-${stage.key}-flows`}
                    elevation={0}
                    sx={{
                      display: 'grid',
                      gridTemplateColumns: { xs: '1fr', sm: '1.35fr 84px 84px 84px' },
                      alignItems: 'center',
                      gap: 0.75,
                      px: 1.25,
                      py: 0.75,
                      borderRadius: 1.75,
                      bgcolor: tradingEnabled ? stage.token.soft : 'action.hover',
                      border: '1px solid',
                      borderColor: tradingEnabled ? stage.token.main : sneatTokens.secondary.main,
                      opacity: tradingEnabled ? 1 : 0.65,
                    }}
                  >
                    <Box sx={{ minWidth: 0 }}>
                      <Typography
                        variant="caption"
                        sx={{
                          fontWeight: 700,
                          fontSize: '0.62rem',
                          color: tradingEnabled ? stage.token.main : sneatTokens.secondary.main,
                          display: 'block',
                          lineHeight: 1.2,
                        }}
                      >
                        {stage.title}
                      </Typography>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', mt: 0.15 }}>
                        <Tooltip title={stage.agent} arrow>
                          <Typography variant="body2" sx={{ fontWeight: 700, fontSize: '0.78rem', lineHeight: 1.25 }}>
                            {stage.agent}
                          </Typography>
                        </Tooltip>
                        {stage.agentBadges.length > 0 && (
                          <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4, flexWrap: 'wrap' }}>
                            {stage.agentBadges.map((b) => renderAgentStatusPill(b.key, b.label || null))}
                          </Box>
                        )}
                      </Box>
                    </Box>
                    <Chip
                      id={stage.chipId}
                      label={stage.outputLabel}
                      size="small"
                      sx={{
                        ...pipelinePillSx,
                        ...outputChipSx,
                      }}
                    />
                    {renderStageFlowPill(stage.key, 'buying')}
                    {renderStageFlowPill(stage.key, 'selling')}
                  </Paper>
                  );
                })}
              </Box>
            </CardContent>
          </Card>
        </Grid>

        {/* Right Half: Stock Candidate Deliberation Logs Selector */}
        <Grid item xs={12} md={6}>
          <Card sx={{ height: '100%', borderRadius: 2.5, border: '1px solid', borderColor: 'divider' }}>
            <CardContent sx={{ p: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.25, flexWrap: 'wrap', gap: 1 }}>
                <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                  Stock Candidate Deliberation Logs
                </Typography>
                <Chip
                  id="chip-actual-passed-summary"
                  label={`${approvedCount} Passed / ${totalCandidatesCount} Stocks`}
                  size="small"
                  color={approvedCount > 0 ? 'success' : 'default'}
                  variant="outlined"
                  sx={{ fontWeight: 700, height: 22, fontSize: '0.7rem' }}
                />
              </Box>
              {displayedDeliberations.length > 0 ? (
                <>
                  {deliberations.length === 0 && showLastActiveCycle && (
                    <Box
                      sx={{
                        mb: 1.25,
                        px: 1.25,
                        py: 0.75,
                        borderRadius: 1.5,
                        bgcolor: sneatTokens.info.soft,
                        border: '1px solid',
                        borderColor: sneatTokens.info.main,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 1,
                        flexWrap: 'wrap',
                      }}
                    >
                      <Typography variant="caption" sx={{ fontWeight: 700, color: sneatTokens.info.main }}>
                        Viewing last active cycle{lastActiveSource?.cycle_id ? ` (${lastActiveSource.cycle_id})` : ''}
                      </Typography>
                      <Button
                        id="btn-toggle-last-active-cycle"
                        size="small"
                        variant="text"
                        onClick={() => setShowLastActiveCycle(false)}
                        sx={{ textTransform: 'none', fontWeight: 700, fontSize: '0.72rem', py: 0, minHeight: 22 }}
                      >
                        Hide
                      </Button>
                    </Box>
                  )}
                  <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.secondary', display: 'block', mb: 1 }}>
                    SELECT STOCK CANDIDATE TO REVIEW AGENT DELIBERATION LOGS:
                  </Typography>
                  <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                    {displayedDeliberations.map((d, idx) => {
                      const isSelected = idx === selectedSymbolIndex;
                      const isApproved = d.final_decision?.includes('APPROVED');
                      const isHeld = Boolean(d.is_held || d.tariq?.is_held || d.haziq?.is_held || d.final_decision?.includes('HOLD_POSITION') || d.stage_reached === 'ACTIVE_WATCH');

                      let chipIcon = <CancelIcon sx={{ fontSize: 16 }} />;
                      let chipColor = 'text.secondary';
                      let chipBorder = 'divider';
                      let chipBg = isSelected ? 'action.selected' : 'action.hover';

                      if (isApproved) {
                        chipIcon = <CheckCircleIcon sx={{ fontSize: 16 }} />;
                        chipColor = isSelected ? '#ffffff' : sneatTokens.success.main;
                        chipBorder = sneatTokens.success.main;
                        chipBg = isSelected ? sneatTokens.success.main : sneatTokens.success.soft;
                      } else if (isHeld) {
                        chipIcon = <SecurityIcon sx={{ fontSize: 16 }} />;
                        chipColor = isSelected ? '#ffffff' : sneatTokens.info.main;
                        chipBorder = sneatTokens.info.main;
                        chipBg = isSelected ? sneatTokens.info.main : sneatTokens.info.soft;
                      }

                      return (
                        <Chip
                          key={d.symbol || idx}
                          id={`chip-deliberation-${d.symbol}`}
                          label={isHeld ? `${d.symbol} (HELD)` : d.symbol}
                          onClick={() => setSelectedSymbolIndex(idx)}
                          icon={chipIcon}
                          sx={{
                            fontWeight: 700,
                            cursor: 'pointer',
                            fontSize: '0.82rem',
                            py: 0.4,
                            px: 0.4,
                            borderRadius: 2,
                            bgcolor: chipBg,
                            color: chipColor,
                            borderColor: chipBorder,
                            border: '1px solid',
                            boxShadow: isSelected ? '0 2px 8px rgba(0, 0, 0, 0.15)' : 'none',
                            '& .MuiChip-icon': {
                              color: chipColor,
                            },
                          }}
                        />
                      );
                    })}
                  </Box>
                </>
              ) : (
                <Box sx={{ mt: 1 }}>
                  <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                    {showLastActiveCycle
                      ? 'No prior active cycle deliberation logs recorded yet.'
                      : 'No stock candidate deliberation logs in the current cycle.'}
                  </Typography>
                  <Button
                    id="btn-toggle-last-active-cycle"
                    size="small"
                    variant="outlined"
                    onClick={() => setShowLastActiveCycle((prev) => !prev)}
                    sx={{ mt: 1.5, borderRadius: 1.75, textTransform: 'none', fontWeight: 700, fontSize: '0.78rem' }}
                  >
                    {showLastActiveCycle ? 'Back to Current Cycle' : 'View Last Active Cycle'}
                  </Button>
                </Box>
              )}
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* 4 Agent Deliberation Cards */}
      {selectedDelib ? (() => {
        const delibMode = resolveDelibMode(selectedDelib);
        const nawwarState = getNawwarDisplayState(selectedDelib.nawwar, delibMode);
        const compositeFormula = delibMode === 'DAY'
          ? '0.80 × S_tech + 0.20 × S_sent_norm'
          : '0.65 × S_tech + 0.35 × S_sent_norm';
        const rrActual = computeRiskRewardRatio(
          selectedDelib.haziq?.entry_price,
          selectedDelib.haziq?.stop_loss_price,
          selectedDelib.haziq?.take_profit_price
        );
        const techNum = toFiniteScore(selectedDelib.tariq?.s_tech);
        const sentNormNum = toFiniteScore(selectedDelib.nawwar?.s_sent_norm);
        const totalNum = toFiniteScore(selectedDelib.haziq?.s_total);
        const techGatePassed = techNum !== null && techNum >= 60.0;
        const sentGatePassed = sentNormNum !== null && sentNormNum >= nawwarState.threshold;
        const totalGatePassed = totalNum !== null && totalNum >= 65.0;
        const sentGateFailed = sentNormNum !== null && !sentGatePassed;
        const decisionInfo = formatDeliberationDecision(selectedDelib.final_decision);
        const mismatchInfo = detectScoreFormulaMismatch(selectedDelib, delibMode);
        const summaryInfo = buildDeliberationSummary(selectedDelib, delibMode, nawwarState.threshold);
        const delibTime = formatRelativeOrderTime(selectedDelib.timestamp);

        const renderThresholdBar = (scoreVal, thresholdVal, barColor) => (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, my: 1 }}>
            <Box sx={{ position: 'relative', flexGrow: 1 }}>
              <LinearProgress
                variant="determinate"
                value={clampProgressScore(scoreVal)}
                sx={{ height: 10, borderRadius: 5 }}
                color={barColor}
              />
              <Tooltip title={`Threshold gate: ≥ ${thresholdVal}`}>
                <Box
                  sx={{
                    position: 'absolute',
                    left: `${clampProgressScore(thresholdVal)}%`,
                    top: -3,
                    bottom: -3,
                    width: 2.5,
                    bgcolor: 'text.primary',
                    borderRadius: 1,
                    transform: 'translateX(-50%)',
                    boxShadow: '0 0 0 1px rgba(0,0,0,0.45)',
                    zIndex: 1,
                  }}
                />
              </Tooltip>
            </Box>
            <Typography variant="h6" sx={{ fontWeight: 700, minWidth: 68, textAlign: 'right' }}>
              {formatScoreOutOf100(scoreVal)}
            </Typography>
          </Box>
        );

        return (
        <Box sx={{ mb: 4 }}>
          {/* Header Row */}
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
              <Typography variant="h6" sx={{ fontWeight: 700 }}>
                Agent Deliberation: {selectedDelib.symbol}
              </Typography>
              <Chip
                label={delibMode}
                size="small"
                color={delibMode === 'DAY' ? 'info' : 'secondary'}
                variant="outlined"
                sx={{ fontWeight: 700 }}
              />
              {selectedDelib.stage_reached && (
                <Chip
                  label={`Stage: ${selectedDelib.stage_reached}`}
                  size="small"
                  variant="outlined"
                  sx={{ fontWeight: 600 }}
                />
              )}
              {delibTime.relative !== '-' && (
                <Tooltip title={delibTime.full}>
                  <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                    {delibTime.relative} · {delibTime.myt}
                  </Typography>
                </Tooltip>
              )}
            </Box>
            <Tooltip title={`Raw code: ${decisionInfo.raw}`}>
              <Chip
                label={decisionInfo.label}
                color={decisionInfo.color}
                sx={{ fontWeight: 700 }}
              />
            </Tooltip>
          </Box>

          {/* Verdict & Stage Flow Banner */}
          <Paper
            variant="outlined"
            sx={{
              p: 1.5,
              pl: 2,
              mb: 1.5,
              position: 'relative',
              overflow: 'hidden',
              borderRadius: '0 8px 8px 0',
              borderLeft: 'none',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 1.5,
              '&::before': {
                content: '""',
                position: 'absolute',
                top: 0,
                bottom: 0,
                left: 0,
                width: 4,
                bgcolor:
                  decisionInfo.color === 'success'
                    ? 'success.main'
                    : decisionInfo.color === 'error'
                    ? 'error.main'
                    : 'divider',
              },
            }}
          >
            <Box sx={{ minWidth: 220, flex: 1 }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.4 }}>
                Verdict Summary
              </Typography>
              <Typography variant="body2" sx={{ fontWeight: 600, color: 'text.primary', mt: 0.25 }}>
                {summaryInfo.headlineReason}
              </Typography>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.75 }}>
              {summaryInfo.stagePills.map((pill) => (
                <Chip
                  key={pill.key}
                  size="small"
                  color={pill.color}
                  variant={pill.status === 'SKIP' || pill.status === 'N/A' ? 'outlined' : 'filled'}
                  label={`${pill.label}: ${pill.status}${pill.scoreText !== '-' ? ` (${pill.scoreText})` : ''}`}
                  sx={{ fontWeight: 700, fontSize: '0.7rem' }}
                />
              ))}
            </Box>
          </Paper>

          {/* Formula / Gate Mismatch Callout */}
          {mismatchInfo.hasMismatch && (
            <Alert severity="warning" variant="outlined" sx={{ mb: 2, borderRadius: 2 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 0.25 }}>
                Mode Rule vs. Agent Output Mismatch Detected
              </Typography>
              {mismatchInfo.messages.map((msg, idx) => (
                <Typography key={idx} variant="body2" sx={{ fontSize: '0.82rem' }}>
                  {msg}
                </Typography>
              ))}
            </Alert>
          )}

          <Grid container spacing={2.5}>
            {/* Card 1: Tariq (L1 Technical) */}
            <Grid item xs={12} md={6}>
              <Card
                sx={{
                  height: '100%',
                  borderRadius: 2,
                  border: '1px solid',
                  borderColor: selectedDelib.tariq?.passed ? sneatTokens.info.main : 'divider',
                }}
              >
                <CardContent sx={{ p: 2.5 }}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      <TrendingUpIcon sx={{ color: sneatTokens.info.main }} />
                      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                        Tariq (L1 Technical Analyst)
                      </Typography>
                    </Box>
                    <Chip
                      label={selectedDelib.tariq?.passed ? 'PASS (>=60)' : 'REJECTED'}
                      size="small"
                      color={selectedDelib.tariq?.passed ? 'info' : 'error'}
                      sx={{ fontWeight: 700 }}
                    />
                  </Box>

                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5, flexWrap: 'wrap', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                      TECHNICAL SCORE (S_tech)
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                      Target: ≥ 60.0 | Margin: {formatScoreMargin(selectedDelib.tariq?.s_tech, 60)}
                    </Typography>
                  </Box>
                  {renderThresholdBar(selectedDelib.tariq?.s_tech, 60, selectedDelib.tariq?.passed ? 'info' : 'error')}

                  <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1, my: 1.5 }}>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Wyckoff Phase</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>{selectedDelib.tariq?.wyckoff_phase || '-'}</Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Elliott / SMC FVG</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>{selectedDelib.tariq?.smc_fvg_confluence || '-'}</Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Support Zone</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>{formatOptionalCurrency(selectedDelib.tariq?.support_level)}</Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Resistance Zone</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>{formatOptionalCurrency(selectedDelib.tariq?.resistance_level)}</Typography>
                    </Box>
                  </Box>

                  {selectedDelib.tariq?.notes && (
                    <Box sx={{ mt: 1.5, p: 1.25, bgcolor: 'action.hover', borderRadius: '0 6px 6px 0', borderLeft: '3px solid', borderLeftColor: 'info.main' }}>
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', lineHeight: 1.55, color: 'text.primary' }}>
                        {selectedDelib.tariq.notes}
                      </Typography>
                    </Box>
                  )}
                </CardContent>
              </Card>
            </Grid>

            {/* Card 2: Nawwar (L1 Sentiment & Macro) */}
            <Grid item xs={12} md={6}>
              <Card
                sx={{
                  height: '100%',
                  borderRadius: 2,
                  border: '1px solid',
                  borderColor: nawwarState.passed ? sneatTokens.primary.main : 'divider',
                }}
              >
                <CardContent sx={{ p: 2.5 }}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      <NewspaperIcon sx={{ color: sneatTokens.primary.main }} />
                      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                        Nawwar (L1 Sentiment & News Scout)
                      </Typography>
                    </Box>
                    <Chip
                      label={nawwarState.chipLabel}
                      size="small"
                      color={nawwarState.chipColor}
                      sx={{ fontWeight: 700 }}
                    />
                  </Box>

                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5, flexWrap: 'wrap', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                      NORMALIZED SENTIMENT SCORE (S_sent_norm)
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                      Target: ≥ {nawwarState.threshold.toFixed(1)} | Margin: {formatScoreMargin(selectedDelib.nawwar?.s_sent_norm, nawwarState.threshold)}
                    </Typography>
                  </Box>
                  {renderThresholdBar(selectedDelib.nawwar?.s_sent_norm, nawwarState.threshold, nawwarState.passed ? 'primary' : 'error')}

                  <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1, my: 1.5 }}>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Raw Score</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>
                        {selectedDelib.nawwar?.s_sent_raw != null ? (selectedDelib.nawwar.s_sent_raw > 0 ? `+${selectedDelib.nawwar.s_sent_raw}` : selectedDelib.nawwar.s_sent_raw) : '-'} / ±100
                      </Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Sentiment Label</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word' }}>{selectedDelib.nawwar?.sentiment_label || '-'}</Typography>
                    </Box>
                    {(() => {
                      const isSwingMode = delibMode === 'SWING';
                      const earningsRisk = isSwingMode
                        ? Boolean(selectedDelib.nawwar?.earnings_within_14d || selectedDelib.nawwar?.earnings_within_5d)
                        : Boolean(selectedDelib.nawwar?.earnings_within_5d);
                      const earningsLabel = isSwingMode ? 'Earnings Risk (14 Days)' : 'Earnings Risk (5 Days)';
                      return (
                        <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                          <Typography variant="caption" sx={{ color: 'text.secondary' }}>{earningsLabel}</Typography>
                          <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word', color: earningsRisk ? 'error.main' : 'success.main' }}>
                            {earningsRisk ? 'RISK DETECTED' : 'CLEAN'}
                          </Typography>
                        </Box>
                      );
                    })()}
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>FOMC Macro Risk</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 600, wordBreak: 'break-word', color: selectedDelib.nawwar?.fomc_macro_risk ? 'error.main' : 'success.main' }}>
                        {selectedDelib.nawwar?.fomc_macro_risk ? 'RISK DETECTED' : 'CLEAN'}
                      </Typography>
                    </Box>
                  </Box>

                  {selectedDelib.nawwar?.notes && (
                    <Box sx={{ mt: 1.5, p: 1.25, bgcolor: 'action.hover', borderRadius: '0 6px 6px 0', borderLeft: '3px solid', borderLeftColor: 'primary.main' }}>
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', lineHeight: 1.55, color: 'text.primary' }}>
                        {selectedDelib.nawwar.notes}
                      </Typography>
                    </Box>
                  )}

                  <Box sx={{ mt: 2, pt: 1.5, borderTop: '1px dashed', borderColor: 'divider', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                      Latest News &amp; Sentiment Coverage:
                    </Typography>
                    <Button
                      component="a"
                      href={`#/news?symbol=${encodeURIComponent(selectedDelib.symbol || '')}`}
                      onClick={(e) => {
                        if (onNavigate) {
                          e.preventDefault();
                          onNavigate(`news?symbol=${encodeURIComponent(selectedDelib.symbol || '')}`);
                        }
                      }}
                      size="small"
                      variant="outlined"
                      color="primary"
                      endIcon={<OpenInNewIcon sx={{ fontSize: 16 }} />}
                      sx={{ borderRadius: 1.5, textTransform: 'none', fontWeight: 600, fontSize: '0.75rem', py: 0.5 }}
                    >
                      {selectedDelib.nawwar?.news_headline || `News Link for ${selectedDelib.symbol}`}
                    </Button>
                  </Box>
                </CardContent>
              </Card>
            </Grid>

            {/* Card 3: Haziq (L2 Portfolio & Strategy Lead) */}
            <Grid item xs={12} md={6}>
              <Card
                sx={{
                  height: '100%',
                  borderRadius: 2,
                  border: '1px solid',
                  borderColor: selectedDelib.haziq?.passed ? sneatTokens.success.main : 'divider',
                }}
              >
                <CardContent sx={{ p: 2.5 }}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      <AccountBalanceIcon sx={{ color: sneatTokens.success.main }} />
                      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                        Haziq (L2 Portfolio & Strategy Lead)
                      </Typography>
                    </Box>
                    <Chip
                      label={selectedDelib.haziq?.passed ? 'GATE OPEN (>=65)' : 'REJECTED'}
                      size="small"
                      color={selectedDelib.haziq?.passed ? 'success' : 'error'}
                      sx={{ fontWeight: 700 }}
                    />
                  </Box>

                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5, flexWrap: 'wrap', gap: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                      COMPOSITE SCORE (S_total = {compositeFormula})
                    </Typography>
                    <Typography variant="caption" sx={{ fontWeight: 600, color: 'text.secondary' }}>
                      Target: ≥ 65.0 | Margin: {formatScoreMargin(selectedDelib.haziq?.s_total, 65)}
                    </Typography>
                  </Box>
                  {renderThresholdBar(selectedDelib.haziq?.s_total, 65, selectedDelib.haziq?.passed ? 'success' : 'error')}

                  <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.75, mt: 1, mb: 1.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 700, mr: 0.25 }}>
                      Sub-gates ({delibMode}):
                    </Typography>
                    <Chip
                      size="small"
                      label={`S_tech ≥ 60: ${techNum === null ? 'N/A' : `${techNum} ${techGatePassed ? 'PASS' : 'FAIL'}`}`}
                      color={techNum === null ? 'default' : techGatePassed ? 'success' : 'error'}
                      variant="outlined"
                      sx={{ fontWeight: 700, fontSize: '0.68rem' }}
                    />
                    <Chip
                      size="small"
                      label={`S_sent_norm ≥ ${nawwarState.threshold}: ${sentNormNum === null ? 'N/A' : `${sentNormNum} ${sentGatePassed ? 'PASS' : 'FAIL'}`}`}
                      color={sentNormNum === null ? 'default' : sentGateFailed ? 'error' : mismatchInfo.gateDecisionConflict ? 'warning' : 'success'}
                      variant="outlined"
                      sx={{ fontWeight: 700, fontSize: '0.68rem' }}
                    />
                    <Chip
                      size="small"
                      label={`S_total ≥ 65: ${totalNum === null ? 'N/A' : `${totalNum} ${totalGatePassed ? 'PASS' : 'FAIL'}`}`}
                      color={totalNum === null ? 'default' : totalGatePassed ? 'success' : 'error'}
                      variant="outlined"
                      sx={{ fontWeight: 700, fontSize: '0.68rem' }}
                    />
                  </Box>

                  <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1, my: 1.5 }}>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Entry Price</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 700, wordBreak: 'break-word' }}>{formatOptionalCurrency(selectedDelib.haziq?.entry_price)}</Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Stop Loss (1.5x ATR)</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 700, wordBreak: 'break-word', color: 'error.main' }}>
                        {formatOptionalCurrency(selectedDelib.haziq?.stop_loss_price)}
                      </Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>TP1 Target ({delibMode === 'DAY' ? '1:2.0 DAY' : '1:3.0 SWING'} | Actual: {rrActual})</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 700, wordBreak: 'break-word', color: 'success.main' }}>
                        {formatOptionalCurrency(selectedDelib.haziq?.take_profit_price)}
                      </Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Position Size (1.0% Risk)</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 700, wordBreak: 'break-word' }}>
                        {formatPositionSize(selectedDelib.haziq)}
                      </Typography>
                    </Box>
                    <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1.5 }}>
                      <Typography variant="caption" sx={{ color: 'text.secondary' }}>Effective Capital Base</Typography>
                      <Typography variant="body2" sx={{ fontWeight: 700, wordBreak: 'break-word', color: 'success.main' }}>
                        {formatPositiveEquity(selectedDelib.haziq?.account_equity_used, formatCurrency)}
                      </Typography>
                    </Box>
                  </Box>

                  {selectedDelib.haziq?.thesis && (
                    <Box
                      sx={{
                        mt: 1.5,
                        p: 1.25,
                        bgcolor: 'action.hover',
                        borderRadius: '0 6px 6px 0',
                        borderLeft: '3px solid',
                        borderLeftColor: selectedDelib.haziq?.passed ? 'success.main' : 'error.main',
                      }}
                    >
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', lineHeight: 1.55, color: 'text.primary' }}>
                        {selectedDelib.haziq.thesis}
                      </Typography>
                    </Box>
                  )}
                </CardContent>
              </Card>
            </Grid>

            {/* Card 4: Danial (L3 Risk & Compliance) */}
            <Grid item xs={12} md={6}>
              {(() => {
                const danialState = getDanialDisplayState(selectedDelib.danial);
                const ruleChecks = selectedDelib.danial?.rule_checks || [];
                return (
                  <Card
                    sx={{
                      height: '100%',
                      borderRadius: 2,
                      border: '1px solid',
                      borderColor: danialState.borderColor,
                    }}
                  >
                    <CardContent sx={{ p: 2.5 }}>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                          <SecurityIcon sx={{ color: sneatTokens.warning.main }} />
                          <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                            Danial (L3 Risk & Compliance Officer)
                          </Typography>
                        </Box>
                        <Chip
                          label={danialState.chipLabel}
                          size="small"
                          color={danialState.chipColor}
                          sx={{ fontWeight: 700 }}
                        />
                      </Box>

                      <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, mb: 1, display: 'block' }}>
                        Danial Risk Audit Matrix:
                      </Typography>

                      <TableContainer component={Paper} elevation={0} sx={{ bgcolor: 'action.hover', borderRadius: 1.5 }}>
                        <Table size="small">
                          <TableBody>
                            {ruleChecks.length > 0 ? (
                              ruleChecks.map((rc, rIdx) => (
                                <TableRow key={rIdx}>
                                  <TableCell sx={{ py: 0.5, borderBottom: 'none', width: 24 }}>
                                    {rc.passed === true ? (
                                      <CheckCircleIcon sx={{ color: sneatTokens.success.main, fontSize: 16 }} />
                                    ) : (
                                      <CancelIcon sx={{ color: sneatTokens.error.main, fontSize: 16 }} />
                                    )}
                                  </TableCell>
                                  <TableCell sx={{ py: 0.5, borderBottom: 'none', fontWeight: 600, fontSize: '0.75rem' }}>
                                    {rc.rule}
                                  </TableCell>
                                  <TableCell sx={{ py: 0.5, borderBottom: 'none', fontSize: '0.72rem', color: 'text.secondary', textAlign: 'right' }}>
                                    {rc.detail}
                                  </TableCell>
                                </TableRow>
                              ))
                            ) : (
                              <TableRow>
                                <TableCell colSpan={3} sx={{ py: 1.5, borderBottom: 'none', fontSize: '0.75rem', color: 'text.secondary', textAlign: 'center' }}>
                                  {danialState.emptyRowText}
                                </TableCell>
                              </TableRow>
                            )}
                          </TableBody>
                        </Table>
                      </TableContainer>

                      {danialState.notes && (
                        <Box sx={{ mt: 1.5, p: 1.25, bgcolor: 'action.hover', borderRadius: '0 6px 6px 0', borderLeft: '3px solid', borderLeftColor: 'warning.main' }}>
                          <Typography variant="body2" sx={{ fontSize: '0.82rem', lineHeight: 1.55, color: 'text.primary' }}>
                            {danialState.notes}
                          </Typography>
                        </Box>
                      )}
                    </CardContent>
                  </Card>
                );
              })()}
            </Grid>
          </Grid>
        </Box>
        );
      })() : (
        <Card sx={{ p: 4, textAlign: 'center', mb: 3, borderRadius: 2 }}>
          <Typography variant="body1" sx={{ color: 'text.secondary' }}>
            No agent pipeline deliberation data. Real Paperclip agents run automatically during US market hours (DAY 09:45 – 14:45 NY; SWING/SELL 09:30 – 16:00 NY).
          </Typography>
        </Card>
      )}

      {/* Paper Trading Orders Table (Option B & AC 7) */}
      <Card sx={{ borderRadius: 2, border: '1px solid', borderColor: 'divider' }}>
        <CardContent sx={{ p: 2.5 }}>
          {/* Header Row */}
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 2, mb: 2 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <ShoppingCartIcon sx={{ color: sneatTokens.success.main }} />
              <Typography variant="h6" sx={{ fontWeight: 700 }}>
                Moomoo OpenD Paper Trading Orders Table
              </Typography>
              <Chip
                label={`${ordersTotal} Total`}
                size="small"
                sx={{ fontWeight: 700, bgcolor: sneatTokens.primary.soft, color: sneatTokens.primary.main }}
              />
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              {(ordersSearch || ordersFilter !== 'all' || ordersSideFilter !== 'all' || ordersQtyFilter !== 'all' || ordersPnlFilter !== 'all' || ordersStatusFilter !== 'all' || ordersSourceFilter !== 'all' || ordersModeFilter !== 'all' || ordersDateFrom || ordersDateTo) && (
                <Button
                  size="small"
                  variant="text"
                  onClick={() => {
                    setOrdersSearch('');
                    setOrdersFilter('all');
                    setOrdersSideFilter('all');
                    setOrdersQtyFilter('all');
                    setOrdersPnlFilter('all');
                    setOrdersStatusFilter('all');
                    setOrdersSourceFilter('all');
                    setOrdersModeFilter('all');
                    setOrdersDateFrom('');
                    setOrdersDateTo('');
                    setOrdersSortBy('created_at');
                    setOrdersSortDir('desc');
                    setOrdersPage(0);
                  }}
                  sx={{ textTransform: 'none', fontSize: '0.8rem', color: 'text.secondary' }}
                >
                  Reset Filters
                </Button>
              )}
              <Tooltip title="Export current page to CSV">
                <span>
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<DownloadIcon />}
                    disabled={paginatedOrders.length === 0}
                    onClick={handleExportOrdersCsv}
                    sx={{ borderRadius: 2, textTransform: 'none', height: 38 }}
                  >
                    Export CSV
                  </Button>
                </span>
              </Tooltip>
              <Button
                size="small"
                variant="outlined"
                startIcon={<RefreshIcon />}
                onClick={() => fetchOrders(ordersPage, rowsPerPage, ordersFilter, ordersSearch, ordersSideFilter, ordersQtyFilter, ordersPnlFilter, ordersStatusFilter, ordersSourceFilter, ordersModeFilter, ordersDateFrom, ordersDateTo, ordersSortBy, ordersSortDir)}
                sx={{ borderRadius: 2, textTransform: 'none', height: 38 }}
              >
                Refresh
              </Button>
            </Box>
          </Box>

          {/* Filtered Summary Strip */}
          {ordersSummary && (
            <Box
              data-testid="orders-summary-strip"
              sx={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: 1.5,
                p: 1.25,
                mb: 2,
                borderRadius: 2,
                bgcolor: 'action.hover',
                border: '1px solid',
                borderColor: 'divider',
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              <Chip label={`Active: ${ordersSummary.active_count ?? 0}`} size="small" color="warning" variant="outlined" sx={{ fontWeight: 700, fontSize: '0.72rem' }} />
              <Chip label={`Filled: ${ordersSummary.filled_count ?? 0}`} size="small" color="success" variant="outlined" sx={{ fontWeight: 700, fontSize: '0.72rem' }} />
              <Chip
                label={`W/L/E: ${ordersSummary.win_count ?? 0} / ${ordersSummary.loss_count ?? 0} / ${ordersSummary.even_count ?? 0}`}
                size="small"
                variant="outlined"
                sx={{ fontWeight: 700, fontSize: '0.72rem' }}
              />
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, ml: { sm: 'auto' }, flexWrap: 'wrap' }}>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Gross: {(() => { const g = Number(ordersSummary.gross_pnl_usd || 0); return `${g < 0 ? '-' : g > 0 ? '+' : ''}$${Math.abs(g).toFixed(2)}`; })()}
                </Typography>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  Fees: -${Math.abs(Number(ordersSummary.total_fees_usd || 0)).toFixed(2)}
                </Typography>
                {(() => {
                  const netSum = Number(ordersSummary.net_pnl_usd || 0);
                  const sumTone = getPnlTone(netSum);
                  return (
                    <Chip
                      label={`Net P/L: ${netSum < 0 ? '-' : netSum > 0 ? '+' : ''}$${Math.abs(netSum).toFixed(2)}`}
                      size="small"
                      sx={{
                        fontWeight: 700,
                        fontSize: '0.72rem',
                        bgcolor: sumTone === 'gain' ? sneatTokens.success.soft : sumTone === 'loss' ? sneatTokens.error.soft : 'action.selected',
                        color: sumTone === 'gain' ? sneatTokens.success.main : sumTone === 'loss' ? sneatTokens.error.main : 'text.secondary',
                      }}
                    />
                  );
                })()}
              </Box>
            </Box>
          )}

          {/* Search & Multi-Filter Controls Row */}
          {(() => {
            const getFilterControlSx = (minWidth, isActive) => ({
              minWidth,
              '& .MuiInputLabel-root': {
                fontSize: '0.82rem',
                ...(isActive && { color: sneatTokens.primary.main, fontWeight: 700 }),
              },
              '& .MuiOutlinedInput-root': {
                borderRadius: 2,
                height: 38,
                fontSize: '0.82rem',
                ...(isActive && {
                  bgcolor: sneatTokens.primary.soft,
                  fontWeight: 700,
                  '& .MuiOutlinedInput-notchedOutline': {
                    borderColor: sneatTokens.primary.main,
                    borderWidth: 2,
                  },
                }),
              },
            });

            return (
          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 2.5 }}>
            <TextField
              size="small"
              placeholder="Search symbol, order ID, thesis..."
              value={ordersSearch}
              onChange={(e) => {
                setOrdersSearch(e.target.value);
                setOrdersPage(0);
              }}
              InputProps={{
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon sx={{ fontSize: 18, color: ordersSearch.trim() ? sneatTokens.primary.main : 'text.secondary' }} />
                  </InputAdornment>
                ),
                endAdornment: ordersSearch ? (
                  <InputAdornment position="end">
                    <IconButton size="small" onClick={() => { setOrdersSearch(''); setOrdersPage(0); }}>
                      <ClearIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  </InputAdornment>
                ) : null,
              }}
              sx={{
                flex: '1 1 200px',
                minWidth: 200,
                maxWidth: 320,
                ...getFilterControlSx(200, Boolean(ordersSearch.trim())),
              }}
            />

            {/* Order Status / Type Filter */}
            <FormControl size="small" data-filter-active={ordersFilter !== 'all'} sx={getFilterControlSx(140, ordersFilter !== 'all')}>
              <InputLabel id="order-filter-label">Order Type</InputLabel>
              <Select
                labelId="order-filter-label"
                id="order-filter-select"
                value={ordersFilter}
                label="Order Type"
                onChange={(e) => {
                  setOrdersFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Orders</MenuItem>
                <MenuItem value="active">Active / Open</MenuItem>
                <MenuItem value="closed">Closed (Round-Trip)</MenuItem>
              </Select>
            </FormControl>

            {/* Side Filter */}
            <FormControl size="small" data-filter-active={ordersSideFilter !== 'all'} sx={getFilterControlSx(110, ordersSideFilter !== 'all')}>
              <InputLabel id="order-side-label">Side</InputLabel>
              <Select
                labelId="order-side-label"
                id="order-side-select"
                value={ordersSideFilter}
                label="Side"
                onChange={(e) => {
                  setOrdersSideFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Sides</MenuItem>
                <MenuItem value="BUY">BUY</MenuItem>
                <MenuItem value="SELL">SELL</MenuItem>
              </Select>
            </FormControl>

            {/* Quantity Filter */}
            <FormControl size="small" data-filter-active={ordersQtyFilter !== 'all'} sx={getFilterControlSx(130, ordersQtyFilter !== 'all')}>
              <InputLabel id="order-qty-label">Quantity</InputLabel>
              <Select
                labelId="order-qty-label"
                id="order-qty-select"
                value={ordersQtyFilter}
                label="Quantity"
                onChange={(e) => {
                  setOrdersQtyFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Quantities</MenuItem>
                <MenuItem value="1-10">1 – 10 shares</MenuItem>
                <MenuItem value="11-50">11 – 50 shares</MenuItem>
                <MenuItem value="51-200">51 – 200 shares</MenuItem>
                <MenuItem value="200+">200+ shares</MenuItem>
              </Select>
            </FormControl>

            {/* P/L Filter */}
            <FormControl size="small" data-filter-active={ordersPnlFilter !== 'all'} sx={getFilterControlSx(120, ordersPnlFilter !== 'all')}>
              <InputLabel id="order-pnl-label">P/L</InputLabel>
              <Select
                labelId="order-pnl-label"
                id="order-pnl-select"
                value={ordersPnlFilter}
                label="P/L"
                onChange={(e) => {
                  setOrdersPnlFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All P/L</MenuItem>
                <MenuItem value="profit">Profit (&gt; $0)</MenuItem>
                <MenuItem value="loss">Loss (&lt; $0)</MenuItem>
                <MenuItem value="breakeven">Breakeven ($0)</MenuItem>
              </Select>
            </FormControl>

            {/* OpenD Status Filter */}
            <FormControl size="small" data-filter-active={ordersStatusFilter !== 'all'} sx={getFilterControlSx(140, ordersStatusFilter !== 'all')}>
              <InputLabel id="order-status-label">OpenD Status</InputLabel>
              <Select
                labelId="order-status-label"
                id="order-status-select"
                value={ordersStatusFilter}
                label="OpenD Status"
                onChange={(e) => {
                  setOrdersStatusFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Statuses</MenuItem>
                <MenuItem value="FILLED">FILLED</MenuItem>
                <MenuItem value="CANCELLED">CANCELLED</MenuItem>
                <MenuItem value="SUBMITTED">SUBMITTED</MenuItem>
                <MenuItem value="PENDING">PENDING</MenuItem>
                <MenuItem value="REJECTED">REJECTED</MenuItem>
                <MenuItem value="FAILED">FAILED</MenuItem>
              </Select>
            </FormControl>

            {/* Source Filter */}
            <FormControl size="small" data-filter-active={ordersSourceFilter !== 'all'} sx={getFilterControlSx(135, ordersSourceFilter !== 'all')}>
              <InputLabel id="order-source-label">Source</InputLabel>
              <Select
                labelId="order-source-label"
                id="order-source-select"
                value={ordersSourceFilter}
                label="Source"
                onChange={(e) => {
                  setOrdersSourceFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Sources</MenuItem>
                <MenuItem value="AGENT_PIPELINE">Agent</MenuItem>
                <MenuItem value="BROKER_IMPORT">Broker</MenuItem>
                <MenuItem value="EXIT_SENTINEL">Exit Sentinel</MenuItem>
                <MenuItem value="AUTOMATED">Automated</MenuItem>
                <MenuItem value="MANUAL">Manual</MenuItem>
              </Select>
            </FormControl>

            {/* Trading Mode Filter */}
            <FormControl size="small" data-filter-active={ordersModeFilter !== 'all'} sx={getFilterControlSx(110, ordersModeFilter !== 'all')}>
              <InputLabel id="order-mode-label">Mode</InputLabel>
              <Select
                labelId="order-mode-label"
                id="order-mode-select"
                value={ordersModeFilter}
                label="Mode"
                onChange={(e) => {
                  setOrdersModeFilter(e.target.value);
                  setOrdersPage(0);
                }}
              >
                <MenuItem value="all">All Modes</MenuItem>
                <MenuItem value="DAY">DAY</MenuItem>
                <MenuItem value="SWING">SWING</MenuItem>
              </Select>
            </FormControl>

            {/* Date Range Filters */}
            <TextField
              size="small"
              type="date"
              label="From"
              value={ordersDateFrom}
              inputProps={{ 'data-testid': 'orders-date-from' }}
              InputLabelProps={{ shrink: true }}
              onChange={(e) => {
                setOrdersDateFrom(e.target.value);
                setOrdersPage(0);
              }}
              sx={getFilterControlSx(145, Boolean(ordersDateFrom))}
            />
            <TextField
              size="small"
              type="date"
              label="To"
              value={ordersDateTo}
              inputProps={{ 'data-testid': 'orders-date-to' }}
              InputLabelProps={{ shrink: true }}
              onChange={(e) => {
                setOrdersDateTo(e.target.value);
                setOrdersPage(0);
              }}
              sx={getFilterControlSx(145, Boolean(ordersDateTo))}
            />
          </Box>
            );
          })()}

          {ordersLoading && paginatedOrders.length === 0 ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
              <CircularProgress size={32} />
            </Box>
          ) : paginatedOrders.length > 0 ? (
            <>
              <TableContainer component={Paper} elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2, maxWidth: '100%', overflowX: 'auto' }}>
                <Table
                  size="small"
                  sx={{
                    fontVariantNumeric: 'tabular-nums',
                    '& th, & td': { px: 0.9 },
                    '& th:first-child, & td:first-child': { pl: 2 },
                    '& th:nth-child(2), & td:nth-child(2)': { pl: 2 },
                    '& th:last-child, & td:last-child': { pr: 2 },
                  }}
                >
                  <TableHead sx={{ bgcolor: 'action.hover' }}>
                    <TableRow>
                      <TableCell sx={{ fontWeight: 700, minWidth: 86, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={ordersSortBy === 'created_at'}
                          direction={ordersSortBy === 'created_at' ? ordersSortDir : 'desc'}
                          onClick={() => handleSortOrders('created_at')}
                        >
                          ORDER / TIME
                        </TableSortLabel>
                      </TableCell>
                      <TableCell
                        sx={{
                          fontWeight: 700,
                          minWidth: 92,
                          position: 'sticky',
                          left: 0,
                          zIndex: 2,
                          bgcolor: 'background.paper',
                          borderRight: '1px solid',
                          borderColor: 'divider',
                        }}
                      >
                        <TableSortLabel
                          active={ordersSortBy === 'symbol'}
                          direction={ordersSortBy === 'symbol' ? ordersSortDir : 'asc'}
                          onClick={() => handleSortOrders('symbol')}
                        >
                          SYMBOL
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, textAlign: 'right', minWidth: 88, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={ordersSortBy === 'quantity'}
                          direction={ordersSortBy === 'quantity' ? ordersSortDir : 'desc'}
                          onClick={() => handleSortOrders('quantity')}
                        >
                          SIDE / QTY
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, textAlign: 'right', minWidth: 124, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={ordersSortBy === 'price'}
                          direction={ordersSortBy === 'price' ? ordersSortDir : 'desc'}
                          onClick={() => handleSortOrders('price')}
                        >
                          ORDER / EXEC
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, textAlign: 'right', minWidth: 88, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={ordersSortBy === 'pnl'}
                          direction={ordersSortBy === 'pnl' ? ordersSortDir : 'desc'}
                          onClick={() => handleSortOrders('pnl')}
                        >
                          P/L &amp; HOLD
                        </TableSortLabel>
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, textAlign: 'right', minWidth: 82, whiteSpace: 'nowrap' }}>SL / TP</TableCell>
                      <TableCell sx={{ fontWeight: 700, minWidth: 118, maxWidth: 145 }}>REASON / THESIS</TableCell>
                      <TableCell sx={{ fontWeight: 700, minWidth: 118, maxWidth: 150, whiteSpace: 'nowrap' }}>
                        <TableSortLabel
                          active={ordersSortBy === 'status'}
                          direction={ordersSortBy === 'status' ? ordersSortDir : 'asc'}
                          onClick={() => handleSortOrders('status')}
                        >
                          STATUS / SOURCE
                        </TableSortLabel>
                      </TableCell>
                      <TableCell
                        sx={{
                          fontWeight: 700,
                          textAlign: 'center',
                          minWidth: 62,
                          whiteSpace: 'nowrap',
                          position: 'sticky',
                          right: 0,
                          zIndex: 2,
                          bgcolor: 'background.paper',
                          borderLeft: '1px solid',
                          borderColor: 'divider',
                        }}
                      >
                        ACTION
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {paginatedOrders.map((ord, oIdx) => {
                      const orderKey = ord.order_id || ord.client_order_id;
                      const isCancellable =
                        ord.status === 'SUBMITTED' ||
                        ord.status === 'PENDING' ||
                        ord.status === 'SUBMITTED_PAPER_SIM';
                      const sideUpper = String(ord.order_side || ord.side || 'BUY').toUpperCase();
                      const isSell = sideUpper === 'SELL';
                      const hasGrossPnl = ord.realized_pnl_usd !== null && ord.realized_pnl_usd !== undefined;
                      const hasNetPnl = ord.net_realized_pnl_usd !== null && ord.net_realized_pnl_usd !== undefined;
                      const hasPnl = Boolean(ord.is_closed_roundtrip) && ord.cost_price != null && hasGrossPnl;
                      const displayPnlVal = hasNetPnl ? Number(ord.net_realized_pnl_usd) : Number(ord.realized_pnl_usd || 0);
                      const displayPnlPct = hasNetPnl ? Number(ord.net_realized_pnl_pct || 0) : Number(ord.realized_pnl_pct || 0);
                      const pnlTone = getPnlTone(hasPnl ? displayPnlVal : null);
                      const relTime = formatRelativeOrderTime(ord.created_at);
                      const sourceMeta = formatShortSource(ord.source);
                      const refList = splitOrderRefs(ord.buy_order_ref);
                      const targetRefSide = resolveRefTargetSide(sideUpper);
                      const modeLabel = String(ord.trading_mode || 'DAY').toUpperCase();
                      const rawLimitPriceVal = Number(ord.entry_price || ord.price || 0);
                      const dealtAvgVal = Number(ord.dealt_avg_price || 0);
                      const orderPriceVal = rawLimitPriceVal > 0 ? rawLimitPriceVal : dealtAvgVal;
                      const notionalVal = ord.notional_usd != null
                        ? Number(ord.notional_usd)
                        : ((dealtAvgVal > 0 ? dealtAvgVal : orderPriceVal) * Number(ord.quantity || 0));
                      const tifLabel = String(ord.time_in_force || '').toUpperCase();
                      const orderKindLabel = dealtAvgVal > 0 && rawLimitPriceVal <= 0 ? 'MKT' : (tifLabel && tifLabel !== 'DAY' ? `LMT ${tifLabel}` : 'LMT');
                      const hideSlTp = isSell || String(ord.source || '').startsWith('EXIT_') || String(ord.client_order_id || '').startsWith('EXIT-');
                      const hasSl = !hideSlTp && Number(ord.stop_loss_price || 0) > 0;
                      const hasTp = !hideSlTp && Number(ord.take_profit_price || 0) > 0;

                      return (
                        <TableRow
                          key={ord.client_order_id || ord.id || oIdx}
                          hover
                          onClick={() => setThesisModalOrder(ord)}
                          sx={{ cursor: 'pointer' }}
                        >
                          {/* 1. ORDER / TIME */}
                          <TableCell sx={{ fontSize: '0.75rem', whiteSpace: 'nowrap' }}>
                            <Tooltip title={relTime.full} placement="top">
                              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.2 }}>
                                <Typography variant="caption" sx={{ fontWeight: 700, color: 'text.primary', fontSize: '0.74rem' }}>
                                  {relTime.relative}
                                </Typography>
                                <Typography variant="caption" sx={{ fontFamily: 'monospace', color: 'text.secondary', fontSize: '0.68rem' }}>
                                  {ord.order_id || ord.client_order_id?.substring(0, 8)}
                                </Typography>
                              </Box>
                            </Tooltip>
                          </TableCell>

                          {/* 2. SYMBOL (Sticky Left) */}
                          <TableCell
                            sx={{
                              fontWeight: 700,
                              position: 'sticky',
                              left: 0,
                              zIndex: 1,
                              bgcolor: 'background.paper',
                              borderRight: '1px solid',
                              borderColor: 'divider',
                            }}
                          >
                            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.35 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4 }}>
                                <span>{ord.symbol}</span>
                                <Tooltip title={`Open K-Line Chart for ${ord.symbol}`}>
                                  <IconButton
                                    size="small"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      handleOpenChart(ord.symbol, ord.entry_price || ord.price);
                                    }}
                                    sx={{ p: 0.2, color: 'primary.main', opacity: 0.75, '&:hover': { opacity: 1 } }}
                                  >
                                    <ShowChartIcon sx={{ fontSize: 15 }} />
                                  </IconButton>
                                </Tooltip>
                              </Box>
                              <Chip
                                label={modeLabel}
                                size="small"
                                variant="outlined"
                                sx={{
                                  height: 17,
                                  fontSize: '0.62rem',
                                  fontWeight: 700,
                                  alignSelf: 'flex-start',
                                  color: modeLabel === 'SWING' ? sneatTokens.info.main : sneatTokens.primary.main,
                                  borderColor: modeLabel === 'SWING' ? sneatTokens.info.main : sneatTokens.primary.main,
                                }}
                              />
                            </Box>
                          </TableCell>

                          {/* 3. SIDE / QTY */}
                          <TableCell sx={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.3 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                                <Chip
                                  label={sideUpper}
                                  size="small"
                                  sx={{
                                    height: 20,
                                    fontSize: '0.68rem',
                                    fontWeight: 700,
                                    bgcolor: isSell ? sneatTokens.error.soft : sneatTokens.success.soft,
                                    color: isSell ? sneatTokens.error.main : sneatTokens.success.main,
                                  }}
                                />
                                <Typography variant="body2" sx={{ fontWeight: 700, fontSize: '0.78rem' }}>
                                  {ord.quantity} sh
                                </Typography>
                              </Box>
                              <Typography variant="caption" sx={{ fontSize: '0.68rem', color: 'text.secondary' }}>
                                {notionalVal > 0 ? `$${notionalVal.toFixed(2)}` : '-'}
                                {Number(ord.dealt_qty || 0) > 0 && Number(ord.dealt_qty) < Number(ord.quantity || 0) && (
                                  <Box component="span" data-testid="order-dealt-qty" sx={{ ml: 0.5, color: 'warning.main', fontWeight: 600 }}>
                                    ({ord.dealt_qty}/{ord.quantity})
                                  </Box>
                                )}
                                {Number(ord.dealt_qty || 0) > 0 && Number(ord.dealt_qty) >= Number(ord.quantity || 0) && (
                                  <Box component="span" data-testid="order-dealt-qty" sx={{ ml: 0.5, color: 'success.main', fontWeight: 600 }}>
                                    (Filled)
                                  </Box>
                                )}
                              </Typography>
                            </Box>
                          </TableCell>

                          {/* 4. ORDER / EXEC PRICE (with Cost & split Ref for BOTH LONG sell and SHORT cover) */}
                          <TableCell sx={{ textAlign: 'right', minWidth: 124 }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.3 }}>
                              <Chip
                                label={`${orderKindLabel}: $${orderPriceVal.toFixed(2)}`}
                                size="small"
                                variant="outlined"
                                sx={{
                                  height: 21,
                                  fontWeight: 700,
                                  fontSize: '0.7rem',
                                  borderColor: isSell ? sneatTokens.error.main : sneatTokens.success.main,
                                  color: isSell ? sneatTokens.error.main : sneatTokens.success.main,
                                }}
                              />
                              {dealtAvgVal > 0 && (
                                <Typography
                                  variant="caption"
                                  data-testid="order-exec-price"
                                  sx={{ fontSize: '0.7rem', color: 'text.secondary', fontWeight: 600 }}
                                >
                                  Exec: ${dealtAvgVal.toFixed(2)}
                                  {ord.slippage_pct !== null && ord.slippage_pct !== undefined && Math.abs(Number(ord.slippage_pct)) > 0 && (
                                    <Box
                                      component="span"
                                      sx={{
                                        ml: 0.5,
                                        color: Math.abs(Number(ord.slippage_pct)) >= 0.5 ? 'warning.main' : 'text.secondary',
                                      }}
                                    >
                                      ({Number(ord.slippage_pct) > 0 ? '+' : ''}{Number(ord.slippage_pct).toFixed(2)}%)
                                    </Box>
                                  )}
                                </Typography>
                              )}
                              {(isSell || ord.cost_price || refList.length > 0) && (
                                <Box sx={{ fontSize: '0.68rem', color: 'text.secondary', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.2 }}>
                                  {(isSell || ord.cost_price != null) && (
                                    <span>Cost: {ord.cost_price != null ? `$${Number(ord.cost_price).toFixed(2)}` : 'N/A'}</span>
                                  )}
                                  {refList.length > 0 && (
                                    <Box sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 0.5 }}>
                                      <span>Ref:</span>
                                      {refList.map((refId) => (
                                        <Tooltip key={refId} title={`Filter ${targetRefSide} order #${refId}`}>
                                          <Box
                                            component="span"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              handleFilterByOrderRef(refId, targetRefSide);
                                            }}
                                            sx={{
                                              color: 'primary.main',
                                              cursor: 'pointer',
                                              textDecoration: 'underline',
                                              fontFamily: 'monospace',
                                              fontWeight: 600,
                                              '&:hover': { color: 'primary.dark' },
                                            }}
                                          >
                                            {refId}
                                          </Box>
                                        </Tooltip>
                                      ))}
                                    </Box>
                                  )}
                                </Box>
                              )}
                            </Box>
                          </TableCell>

                          {/* 5. P/L & HOLD (Net P/L + Gross/Fee Tooltip + neutral $0.00) */}
                          <TableCell sx={{ textAlign: 'right', minWidth: 88 }}>
                            {hasPnl ? (
                              <Tooltip
                                title={
                                  hasNetPnl
                                    ? `Gross: ${Number(ord.realized_pnl_usd) < 0 ? '-' : Number(ord.realized_pnl_usd) > 0 ? '+' : ''}$${Math.abs(Number(ord.realized_pnl_usd)).toFixed(2)} | Fee: -$${Math.abs(Number(ord.fees_usd || 0)).toFixed(2)} | Net: ${displayPnlVal < 0 ? '-' : displayPnlVal > 0 ? '+' : ''}$${Math.abs(displayPnlVal).toFixed(2)}`
                                    : `Gross P/L (unfilled / no fee applied)`
                                }
                              >
                                <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.2 }}>
                                  <Chip
                                    label={`${displayPnlVal < 0 ? '-' : displayPnlVal > 0 ? '+' : ''}$${Math.abs(displayPnlVal).toFixed(2)}`}
                                    size="small"
                                    sx={{
                                      height: 21,
                                      fontWeight: 700,
                                      fontSize: '0.72rem',
                                      bgcolor:
                                        pnlTone === 'gain'
                                          ? sneatTokens.success.soft
                                          : pnlTone === 'loss'
                                          ? sneatTokens.error.soft
                                          : 'action.selected',
                                      color:
                                        pnlTone === 'gain'
                                          ? sneatTokens.success.main
                                          : pnlTone === 'loss'
                                          ? sneatTokens.error.main
                                          : 'text.secondary',
                                    }}
                                  />
                                  <Typography
                                    variant="caption"
                                    sx={{
                                      fontSize: '0.68rem',
                                      fontWeight: 600,
                                      color:
                                        pnlTone === 'gain'
                                          ? 'success.main'
                                          : pnlTone === 'loss'
                                          ? 'error.main'
                                          : 'text.secondary',
                                    }}
                                  >
                                    {displayPnlPct > 0 ? '+' : ''}{displayPnlPct.toFixed(2)}%{hasNetPnl ? ' net' : ''}
                                  </Typography>
                                  {ord.hold_duration && ord.hold_duration !== 'N/A' && (
                                    <Typography variant="caption" sx={{ fontSize: '0.65rem', color: 'text.secondary' }}>
                                      Hold: {ord.hold_duration}
                                    </Typography>
                                  )}
                                </Box>
                              </Tooltip>
                            ) : (
                              <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                                {isSell ? '—' : '-'}
                              </Typography>
                            )}
                          </TableCell>

                          {/* 6. SL / TP (Combined) */}
                          <TableCell sx={{ textAlign: 'right', whiteSpace: 'nowrap', fontSize: '0.72rem' }}>
                            {hasSl || hasTp ? (
                              <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.15 }}>
                                <Typography variant="caption" sx={{ fontWeight: 600, color: hasSl ? 'error.main' : 'text.secondary', fontSize: '0.71rem' }}>
                                  SL: {hasSl ? `$${Number(ord.stop_loss_price).toFixed(2)}` : '—'}
                                </Typography>
                                <Typography variant="caption" sx={{ fontWeight: 600, color: hasTp ? 'success.main' : 'text.secondary', fontSize: '0.71rem' }}>
                                  TP: {hasTp ? `$${Number(ord.take_profit_price).toFixed(2)}` : '—'}
                                </Typography>
                              </Box>
                            ) : (
                              <Typography variant="caption" sx={{ color: 'text.secondary' }}>—</Typography>
                            )}
                          </TableCell>

                          {/* 7. REASON / THESIS */}
                          <TableCell sx={{ maxWidth: 145 }}>
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4 }}>
                              <Tooltip title={ord.thesis || ord.message || 'Audit record'}>
                                <Typography
                                  variant="body2"
                                  sx={{
                                    fontSize: '0.74rem',
                                    fontWeight: 500,
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                    whiteSpace: 'nowrap',
                                    maxWidth: 112,
                                    color: 'text.primary',
                                  }}
                                >
                                  {ord.thesis || ord.message || 'Paper Order'}
                                </Typography>
                              </Tooltip>
                              <Tooltip title="View full deliberation & thesis breakdown">
                                <IconButton
                                  size="small"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setThesisModalOrder(ord);
                                  }}
                                  sx={{ p: 0.25, color: sneatTokens.primary.main }}
                                >
                                  <InfoOutlinedIcon sx={{ fontSize: 15 }} />
                                </IconButton>
                              </Tooltip>
                            </Box>
                          </TableCell>

                          {/* 8. STATUS / SOURCE (Compact wrapping chip + tooltip) */}
                          <TableCell sx={{ minWidth: 120, maxWidth: 145, whiteSpace: 'normal', wordBreak: 'break-word' }}>
                            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 0.35 }}>
                              <Chip
                                label={ord.status || 'SUBMITTED'}
                                size="small"
                                color={
                                  ord.status?.includes('REJECT')
                                    ? 'error'
                                    : ord.status === 'CANCELLED'
                                    ? 'default'
                                    : ord.status === 'FILLED'
                                    ? 'success'
                                    : 'warning'
                                }
                                sx={{ height: 20, fontSize: '0.67rem', fontWeight: 700 }}
                              />
                              <Tooltip title={`Source: ${sourceMeta.orderSource}${ord.exit_trigger ? ` • Trigger: ${ord.exit_trigger}` : ''}`}>
                                <Chip
                                  label={sourceMeta.shortLabel}
                                  size="small"
                                  data-testid={`order-source-badge-${sourceMeta.orderSource}`}
                                  sx={{
                                    height: 'auto',
                                    maxWidth: 132,
                                    py: 0.2,
                                    fontWeight: 700,
                                    fontSize: '0.64rem',
                                    borderRadius: 1.5,
                                    '& .MuiChip-label': {
                                      display: 'block',
                                      whiteSpace: 'normal',
                                      overflowWrap: 'anywhere',
                                      wordBreak: 'break-word',
                                      lineHeight: 1.25,
                                      textAlign: 'left',
                                    },
                                    bgcolor: sourceMeta.isAgent
                                      ? sneatTokens.primary.soft
                                      : sourceMeta.isBroker
                                      ? sneatTokens.warning.soft
                                      : sneatTokens.secondary.soft,
                                    color: sourceMeta.isAgent
                                      ? sneatTokens.primary.main
                                      : sourceMeta.isBroker
                                      ? sneatTokens.warning.main
                                      : sneatTokens.secondary.main,
                                  }}
                                />
                              </Tooltip>
                              {ord.exit_trigger && (
                                <Typography variant="caption" sx={{ fontSize: '0.62rem', color: 'text.secondary', fontWeight: 600 }}>
                                  {ord.exit_trigger}
                                </Typography>
                              )}
                            </Box>
                          </TableCell>

                          {/* 9. ACTION (Sticky Right) */}
                          <TableCell
                            sx={{
                              textAlign: 'center',
                              position: 'sticky',
                              right: 0,
                              zIndex: 1,
                              bgcolor: 'background.paper',
                              borderLeft: '1px solid',
                              borderColor: 'divider',
                            }}
                          >
                            {isCancellable ? (
                              <Button
                                size="small"
                                variant="outlined"
                                color="error"
                                id={`btn-cancel-order-${orderKey}`}
                                disabled={cancellingOrder === orderKey}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleCancelOrder(orderKey);
                                }}
                                sx={{
                                  fontSize: '0.7rem',
                                  py: 0.2,
                                  px: 0.9,
                                  minWidth: 58,
                                  borderRadius: 1.5,
                                  textTransform: 'none',
                                  fontWeight: 600,
                                }}
                              >
                                {cancellingOrder === orderKey ? (
                                  <CircularProgress size={14} color="inherit" />
                                ) : (
                                  'Cancel'
                                )}
                              </Button>
                            ) : (
                              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                                -
                              </Typography>
                            )}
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
                count={ordersTotal}
                rowsPerPage={rowsPerPage}
                page={ordersPage}
                showFirstButton
                showLastButton
                onPageChange={(event, newPage) => {
                  setOrdersPage(newPage);
                }}
                onRowsPerPageChange={(event) => {
                  const newLimit = parseInt(event.target.value, 10);
                  setRowsPerPage(newLimit);
                  setOrdersPage(0);
                }}
                labelRowsPerPage="Rows per page:"
                labelDisplayedRows={({ from, to, count }) => `${from}–${to} of ${count !== -1 ? count : `more than ${to}`}`}
                sx={{ borderTop: '1px solid', borderColor: 'divider' }}
              />
            </>
          ) : (
            <Alert severity="info" sx={{ borderRadius: 2 }}>
              No orders found matching your search and filter criteria.
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* Thesis & Deliberation Modal Dialog */}
      <Dialog
        open={Boolean(thesisModalOrder)}
        onClose={() => setThesisModalOrder(null)}
        maxWidth="sm"
        fullWidth
        PaperProps={{ sx: { borderRadius: 3, p: 1 } }}
      >
        <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pb: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <PsychologyIcon sx={{ color: sneatTokens.primary.main }} />
            <Typography variant="h6" sx={{ fontWeight: 700, fontSize: '1.05rem' }}>
              Action Rationale & Thesis: {thesisModalOrder?.symbol}
            </Typography>
          </Box>
          <IconButton size="small" onClick={() => setThesisModalOrder(null)}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent dividers sx={{ py: 2 }}>
          {thesisModalOrder && (
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {/* Executive Summary & Trade Rationale */}
              <Box sx={{ p: 2, borderRadius: '0 8px 8px 0', bgcolor: 'action.hover', borderLeft: '4px solid', borderLeftColor: sneatTokens.primary.main }}>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.75, flexWrap: 'wrap', gap: 0.5 }}>
                  <Typography variant="caption" sx={{ color: sneatTokens.primary.main, fontWeight: 700, letterSpacing: 0.5 }}>
                    EXECUTIVE SUMMARY & TRADE RATIONALE
                  </Typography>
                  <Chip
                    label={thesisModalOrder.thesis || 'Order Action'}
                    size="small"
                    color="primary"
                    variant="outlined"
                    sx={{ fontWeight: 600, fontSize: '0.72rem' }}
                  />
                </Box>
                <Typography variant="body1" sx={{ fontWeight: 600, color: 'text.primary', lineHeight: 1.6, fontSize: '0.92rem' }}>
                  {thesisModalOrder.trade_rationale || thesisModalOrder.thesis_detail?.trade_rationale || thesisModalOrder.thesis_detail?.haziq?.trade_rationale || thesisModalOrder.thesis || thesisModalOrder.message || 'Paper Order Executed'}
                </Typography>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mt: 1.5, flexWrap: 'wrap', gap: 1 }}>
                  <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                    <Chip
                      label={`Side: ${thesisModalOrder.order_side || thesisModalOrder.side || 'BUY'}`}
                      size="small"
                      sx={{ fontWeight: 600 }}
                    />
                    <Chip
                      label={`Source: ${thesisModalOrder.source || 'AGENT_PIPELINE'}`}
                      size="small"
                      variant="outlined"
                      sx={{ fontWeight: 600 }}
                    />
                    {thesisModalOrder.cycle_id && (
                      <Chip
                        label={`Cycle: ${thesisModalOrder.cycle_id}`}
                        size="small"
                        variant="outlined"
                        sx={{ fontFamily: 'monospace', fontSize: '0.72rem' }}
                      />
                    )}
                  </Box>
                </Box>
              </Box>

              {/* Price & Execution Highlights */}
              <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, 1fr)', sm: 'repeat(3, 1fr)' }, gap: 1.5, p: 1.5, bgcolor: 'background.paper', borderRadius: 2, border: '1px solid', borderColor: 'divider' }}>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontWeight: 600 }}>
                    Order Price
                  </Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700 }}>
                    ${Number(thesisModalOrder.entry_price || thesisModalOrder.price || 0).toFixed(2)}
                  </Typography>
                </div>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontWeight: 600 }}>
                    Market Price (Snapshot)
                  </Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700, color: 'text.primary' }}>
                    {thesisModalOrder.market_price !== null && thesisModalOrder.market_price !== undefined && Number(thesisModalOrder.market_price) > 0
                      ? `$${Number(thesisModalOrder.market_price).toFixed(2)}`
                      : '-'}
                  </Typography>
                </div>
                <div>
                  <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontWeight: 600 }}>
                    Current Market Price (Live)
                  </Typography>
                  <Typography variant="body2" sx={{ fontWeight: 700, color: sneatTokens.primary.main }}>
                    {modalPriceLoading ? (
                      <CircularProgress size={12} sx={{ verticalAlign: 'middle' }} />
                    ) : modalCurrentPrice != null ? (
                      `$${Number(modalCurrentPrice).toFixed(2)}`
                    ) : (
                      '-'
                    )}
                  </Typography>
                </div>
                {thesisModalOrder.cost_price != null && (
                  <div>
                    <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontWeight: 600 }}>
                      {resolveRefTargetSide(thesisModalOrder.order_side || thesisModalOrder.side) === 'SELL'
                        ? 'Cost Basis (Short Entry Ref)'
                        : 'Cost Basis (Buy Ref)'}
                    </Typography>
                    <Typography variant="body2" sx={{ fontWeight: 700 }}>
                      ${Number(thesisModalOrder.cost_price).toFixed(2)}
                    </Typography>
                  </div>
                )}
                {thesisModalOrder.cost_price != null && (() => {
                  const hasModalNet = thesisModalOrder.net_realized_pnl_usd !== null && thesisModalOrder.net_realized_pnl_usd !== undefined;
                  const mVal = hasModalNet ? Number(thesisModalOrder.net_realized_pnl_usd) : Number(thesisModalOrder.realized_pnl_usd || 0);
                  const mPct = hasModalNet ? Number(thesisModalOrder.net_realized_pnl_pct || 0) : Number(thesisModalOrder.realized_pnl_pct || 0);
                  const mTone = getPnlTone(mVal);
                  return (
                    <div>
                      <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', fontWeight: 600 }}>
                        {hasModalNet ? 'Net P&L (After Fees)' : 'Realized P&L'}
                      </Typography>
                      <Typography
                        variant="body2"
                        sx={{
                          fontWeight: 700,
                          color: mTone === 'gain' ? sneatTokens.success.main : mTone === 'loss' ? sneatTokens.error.main : 'text.secondary',
                        }}
                      >
                        {mVal < 0 ? '-' : mVal > 0 ? '+' : ''}${Math.abs(mVal).toFixed(2)} ({mPct > 0 ? '+' : ''}{mPct.toFixed(2)}%)
                      </Typography>
                      {hasModalNet && (
                        <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.68rem' }}>
                          Gross {Number(thesisModalOrder.realized_pnl_usd || 0) < 0 ? '-' : Number(thesisModalOrder.realized_pnl_usd || 0) > 0 ? '+' : ''}${Math.abs(Number(thesisModalOrder.realized_pnl_usd || 0)).toFixed(2)} · Fee -${Math.abs(Number(thesisModalOrder.fees_usd || 0)).toFixed(2)}
                        </Typography>
                      )}
                    </div>
                  );
                })()}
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
                  {thesisModalOrder.thesis_detail?.haziq && Object.keys(thesisModalOrder.thesis_detail.haziq).length > 0 && (
                    <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 2 }}>
                      <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.primary.main, mb: 0.5 }}>
                        L2 Haziq Strategy Synthesis
                      </Typography>
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', mb: 0.5 }}>
                        Composite Score: <strong>{(thesisModalOrder.thesis_detail.haziq.composite_score ?? thesisModalOrder.thesis_detail.haziq.s_total) != null ? Number(thesisModalOrder.thesis_detail.haziq.composite_score ?? thesisModalOrder.thesis_detail.haziq.s_total).toFixed(1) : 'N/A'}</strong> | Mode: <strong>{thesisModalOrder.thesis_detail.haziq.trading_mode || 'DAY'}</strong>
                      </Typography>
                      {(thesisModalOrder.thesis_detail.haziq.rationale || thesisModalOrder.thesis_detail.haziq.thesis) && (
                        <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', fontStyle: 'italic', mt: 0.5 }}>
                          "{thesisModalOrder.thesis_detail.haziq.rationale || thesisModalOrder.thesis_detail.haziq.thesis}"
                        </Typography>
                      )}
                    </Box>
                  )}

                  {thesisModalOrder.thesis_detail?.tariq && Object.keys(thesisModalOrder.thesis_detail.tariq).length > 0 && (
                    <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 2 }}>
                      <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.info.main, mb: 0.5 }}>
                        L1 Tariq Technical Analysis
                      </Typography>
                      <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', mb: 0.75 }}>
                        <Chip label={`Score: ${thesisModalOrder.thesis_detail.tariq.s_tech || 'N/A'}/100`} size="small" sx={{ fontWeight: 600, fontSize: '0.72rem' }} />
                        {thesisModalOrder.thesis_detail.tariq.wyckoff_phase && (
                          <Chip label={`Wyckoff: ${thesisModalOrder.thesis_detail.tariq.wyckoff_phase}`} size="small" variant="outlined" sx={{ fontWeight: 600, fontSize: '0.72rem' }} />
                        )}
                        {thesisModalOrder.thesis_detail.tariq.structural_breakdown && (
                          <Chip label="Structural Breakdown" size="small" color="error" sx={{ fontWeight: 700, fontSize: '0.72rem' }} />
                        )}
                        {thesisModalOrder.thesis_detail.tariq.support_level && (
                          <Chip label={`Support: $${thesisModalOrder.thesis_detail.tariq.support_level}`} size="small" variant="outlined" sx={{ fontSize: '0.72rem' }} />
                        )}
                        {thesisModalOrder.thesis_detail.tariq.resistance_level && (
                          <Chip label={`Resistance: $${thesisModalOrder.thesis_detail.tariq.resistance_level}`} size="small" variant="outlined" sx={{ fontSize: '0.72rem' }} />
                        )}
                      </Box>
                      {thesisModalOrder.thesis_detail.tariq.notes && (
                        <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary' }}>
                          {thesisModalOrder.thesis_detail.tariq.notes}
                        </Typography>
                      )}
                    </Box>
                  )}

                  {thesisModalOrder.thesis_detail?.nawwar && Object.keys(thesisModalOrder.thesis_detail.nawwar).length > 0 && (
                    <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 2 }}>
                      <Typography variant="subtitle2" sx={{ fontWeight: 700, color: '#ffab00', mb: 0.5 }}>
                        L1 Nawwar Sentiment & Macro
                      </Typography>
                      <Typography variant="body2" sx={{ fontSize: '0.82rem', mb: 0.5 }}>
                        Sentiment: <strong>{thesisModalOrder.thesis_detail.nawwar.sentiment_label || 'NEUTRAL'}</strong> (Score: {thesisModalOrder.thesis_detail.nawwar.s_sent_norm || 'N/A'}/100)
                      </Typography>
                      {thesisModalOrder.thesis_detail.nawwar.notes && (
                        <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary' }}>
                          {thesisModalOrder.thesis_detail.nawwar.notes}
                        </Typography>
                      )}
                    </Box>
                  )}

                  {thesisModalOrder.thesis_detail?.danial && Object.keys(thesisModalOrder.thesis_detail.danial).length > 0 && (() => {
                    const modalDanialState = getDanialDisplayState(thesisModalOrder.thesis_detail.danial);
                    return (
                      <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 2 }}>
                        <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.success.main, mb: 0.5 }}>
                          L3 Danial Risk Audit
                        </Typography>
                        <Typography variant="body2" sx={{ fontSize: '0.82rem' }}>
                          Status: <strong>{modalDanialState.modalStatus}</strong>
                        </Typography>
                        {modalDanialState.notes && (
                          <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mt: 0.5 }}>
                            {modalDanialState.notes}
                          </Typography>
                        )}
                      </Box>
                    );
                  })()}

                  <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, fontSize: '0.75rem', color: 'text.secondary', p: 1.25, bgcolor: 'background.paper', borderRadius: 1.5 }}>
                    <div>
                      Order Ref:{' '}
                      <Tooltip title={`Click to filter table by order #${thesisModalOrder.order_id || thesisModalOrder.client_order_id}`}>
                        <Link
                          component="button"
                          variant="body2"
                          onClick={() => handleFilterByOrderRef(thesisModalOrder.order_id || thesisModalOrder.client_order_id, (thesisModalOrder.order_side || thesisModalOrder.side || '').toUpperCase() === 'BUY' ? 'BUY' : ((thesisModalOrder.order_side || thesisModalOrder.side || '').toUpperCase() === 'SELL' ? 'SELL' : 'all'))}
                          sx={{
                            fontFamily: 'monospace',
                            fontWeight: 700,
                            fontSize: '0.75rem',
                            color: 'primary.main',
                            textDecoration: 'underline',
                            cursor: 'pointer',
                            verticalAlign: 'baseline',
                            p: 0,
                          }}
                        >
                          {thesisModalOrder.order_id || thesisModalOrder.client_order_id}
                        </Link>
                      </Tooltip>
                    </div>
                    <div>Execution Status: <strong>{thesisModalOrder.status}</strong> @ <strong>${Number(thesisModalOrder.executed_price || thesisModalOrder.dealt_avg_price || thesisModalOrder.entry_price || thesisModalOrder.price || 0).toFixed(2)}</strong> ({thesisModalOrder.quantity} shares)</div>
                    {thesisModalOrder.cost_price != null && (() => {
                      const hasModalNet = thesisModalOrder.net_realized_pnl_usd !== null && thesisModalOrder.net_realized_pnl_usd !== undefined;
                      const mPnlVal = hasModalNet ? Number(thesisModalOrder.net_realized_pnl_usd) : Number(thesisModalOrder.realized_pnl_usd || 0);
                      const mPnlPct = hasModalNet ? Number(thesisModalOrder.net_realized_pnl_pct || 0) : Number(thesisModalOrder.realized_pnl_pct || 0);
                      const mTone = getPnlTone(mPnlVal);
                      const mColor = mTone === 'gain' ? 'var(--mm-gain)' : mTone === 'loss' ? 'var(--mm-loss)' : 'inherit';
                      return (
                        <div>
                          Cost Basis: <strong>${Number(thesisModalOrder.cost_price).toFixed(2)}</strong> | {hasModalNet ? 'Net P&L' : 'Realized P&L'}:{' '}
                          <strong style={{ color: mColor }}>
                            {mPnlVal < 0 ? '-' : mPnlVal > 0 ? '+' : ''}${Math.abs(mPnlVal).toFixed(2)} ({mPnlPct > 0 ? '+' : ''}{mPnlPct.toFixed(2)}%)
                          </strong>
                          {hasModalNet && (
                            <span> (Gross: {Number(thesisModalOrder.realized_pnl_usd || 0) < 0 ? '-' : Number(thesisModalOrder.realized_pnl_usd || 0) > 0 ? '+' : ''}${Math.abs(Number(thesisModalOrder.realized_pnl_usd || 0)).toFixed(2)}, Fees: -${Math.abs(Number(thesisModalOrder.fees_usd || 0)).toFixed(2)})</span>
                          )}
                        </div>
                      );
                    })()}
                    {splitOrderRefs(thesisModalOrder.buy_order_ref).length > 0 && (() => {
                      const modalTargetSide = resolveRefTargetSide(thesisModalOrder.order_side || thesisModalOrder.side);
                      return (
                        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, alignItems: 'center' }}>
                          <span>Linked {modalTargetSide === 'SELL' ? 'Short Entry' : 'Buy'} Reference:</span>
                          {splitOrderRefs(thesisModalOrder.buy_order_ref).map((refId) => (
                            <Tooltip key={refId} title={`Click to filter table and show linked ${modalTargetSide} order #${refId}`}>
                              <Link
                                component="button"
                                variant="body2"
                                onClick={() => handleFilterByOrderRef(refId, modalTargetSide)}
                                sx={{
                                  fontFamily: 'monospace',
                                  fontWeight: 700,
                                  fontSize: '0.75rem',
                                  color: 'primary.main',
                                  textDecoration: 'underline',
                                  cursor: 'pointer',
                                  verticalAlign: 'baseline',
                                  p: 0,
                                }}
                              >
                                {refId}
                              </Link>
                            </Tooltip>
                          ))}
                        </Box>
                      );
                    })()}
                    {thesisModalOrder.hold_duration && thesisModalOrder.hold_duration !== 'N/A' && (
                      <div>Holding Duration: <strong>{thesisModalOrder.hold_duration}</strong></div>
                    )}
                    <div>Executed At: {formatOrderTimestamp(thesisModalOrder.created_at)}</div>
                  </Box>
                </AccordionDetails>
              </Accordion>
            </Box>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 2.5, py: 1.5, justifyContent: 'space-between' }}>
          <Button
            startIcon={<ShowChartIcon />}
            onClick={() => handleOpenChart(thesisModalOrder?.symbol, modalCurrentPrice || thesisModalOrder?.entry_price || thesisModalOrder?.price)}
            variant="outlined"
            size="small"
            sx={{ textTransform: 'none', fontWeight: 600 }}
          >
            View K-Line Chart
          </Button>
          <Button onClick={() => setThesisModalOrder(null)} variant="contained" size="small" sx={{ textTransform: 'none', fontWeight: 600 }}>
            Close
          </Button>
        </DialogActions>
      </Dialog>

      <KlineDrawer
        open={chartDrawerOpen}
        onClose={() => setChartDrawerOpen(false)}
        stock={selectedChartStock}
        tradingMode={screenerConfig?.trading_mode || 'DAY'}
      />
    </Box>
  );
}
