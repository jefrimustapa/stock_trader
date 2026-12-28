/**
 * portfolioDisplay.js
 * Pure calculation, null-safe formatting, filter counts, totals aggregation,
 * and CSV export helpers for PortfolioPage (#/portfolio).
 * Kept separate from formatters.js (which formats screener configuration thresholds).
 */

export function safeNumber(val, fallback = 0) {
  if (val === null || val === undefined || typeof val === 'boolean') {
    return fallback;
  }
  if (typeof val === 'string' && val.trim() === '') {
    return fallback;
  }
  const num = Number(val);
  return Number.isFinite(num) ? num : fallback;
}

export function isValidNumber(val) {
  if (val === null || val === undefined || typeof val === 'boolean') return false;
  if (typeof val === 'string' && val.trim() === '') return false;
  return Number.isFinite(Number(val));
}

export function formatPortfolioPct(val, showSign = true) {
  const num = safeNumber(val, 0);
  const normalized = Math.abs(num) < 0.005 ? 0 : num;
  if (normalized > 0 && showSign) return `+${normalized.toFixed(2)}%`;
  return `${normalized.toFixed(2)}%`;
}

export function formatPortfolioCurrency(val, showSign = false) {
  const num = safeNumber(val, 0);
  // Avoid displaying "-$0.00" due to floating point rounding near zero
  const normalized = Math.abs(num) < 0.005 ? 0 : num;
  const absFormatted = Math.abs(normalized).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (normalized < 0) {
    return `-$${absFormatted}`;
  }
  if (showSign && normalized > 0) {
    return `+$${absFormatted}`;
  }
  return `$${absFormatted}`;
}

export function formatPortfolioPrice(val, decimals = 3) {
  const num = safeNumber(val, 0);
  const absFormatted = Math.abs(num).toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return num < 0 ? `-$${absFormatted}` : `$${absFormatted}`;
}

export function formatMarketPrice(val, useCommas = true) {
  if (!isValidNumber(val)) {
    return '-';
  }
  const num = Number(val);
  if (num <= 0) return '-';
  if (useCommas) {
    return `$${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  return `$${num.toFixed(2)}`;
}

export function isActivePosition(position) {
  return Boolean(position) && safeNumber(position.qty, 0) !== 0;
}

export function isShortPosition(position) {
  if (!position) return false;
  return String(position.side || '').toUpperCase() === 'SHORT' || safeNumber(position.qty, 0) < 0;
}

export function computeTargetDistancePct(currentPrice, targetPrice, isShort = false) {
  if (!isValidNumber(currentPrice) || !isValidNumber(targetPrice)) {
    return null;
  }
  const current = Number(currentPrice);
  const target = Number(targetPrice);
  if (current <= 0 || target <= 0) {
    return null;
  }
  const pct = isShort
    ? ((current - target) / current) * 100
    : ((target - current) / current) * 100;
  const rounded = Number(pct.toFixed(1));
  return Math.abs(rounded) < 0.05 ? 0 : rounded;
}

export function computeGrossExposure(positions = []) {
  if (!Array.isArray(positions)) return 0;
  const total = positions.reduce((sum, pos) => {
    if (!isActivePosition(pos)) return sum;
    return sum + Math.abs(safeNumber(pos.market_value, 0));
  }, 0);
  return Number(total.toFixed(2));
}

export function computeAllocationPct(position, grossExposure = 0) {
  const exposure = safeNumber(grossExposure, 0);
  if (!position || exposure <= 0) return 0;
  const posValue = Math.abs(safeNumber(position.market_value, 0));
  return Number(((posValue / exposure) * 100).toFixed(1));
}

export function computeFilterCounts(positions = []) {
  const counts = { all: 0, long: 0, short: 0, gainers: 0, losers: 0 };
  if (!Array.isArray(positions)) return counts;

  for (const p of positions) {
    if (!isActivePosition(p)) continue;
    counts.all += 1;
    if (isShortPosition(p)) {
      counts.short += 1;
    } else {
      counts.long += 1;
    }
    const pl = safeNumber(p.unrealized_pl, 0);
    if (pl > 0) counts.gainers += 1;
    else if (pl < 0) counts.losers += 1;
  }
  return counts;
}

export function computePositionsTotals(positions = []) {
  if (!Array.isArray(positions) || positions.length === 0) {
    return {
      totalCost: 0,
      totalMarketValue: 0,
      totalLongMarketValue: 0,
      totalShortLiability: 0,
      totalNetAssetValue: 0,
      totalGrossExposure: 0,
      totalGrossPl: 0,
      totalFees: 0,
      totalNetPl: 0,
      totalTodayPl: 0,
      totalNetPlPct: 0,
    };
  }

  let totalCost = 0;
  let totalLongMarketValue = 0;
  let totalShortLiability = 0;
  let totalGrossPl = 0;
  let totalFees = 0;
  let totalNetPl = 0;
  let totalTodayPl = 0;

  for (const pos of positions) {
    if (!isActivePosition(pos)) continue;
    const cost = Math.abs(safeNumber(pos.total_cost, 0));
    const mktVal = Math.abs(safeNumber(pos.market_value, 0));
    const grossPl = safeNumber(pos.unrealized_pl, 0);
    const fees = Math.max(0, safeNumber(pos.estimated_fees, 0));
    const netPl = isValidNumber(pos.net_unrealized_pl)
      ? safeNumber(pos.net_unrealized_pl, 0)
      : grossPl - fees;
    const todayPl = safeNumber(pos.today_pl_val, 0);

    totalCost += cost;
    if (isShortPosition(pos)) {
      totalShortLiability += mktVal;
    } else {
      totalLongMarketValue += mktVal;
    }
    totalGrossPl += grossPl;
    totalFees += fees;
    totalNetPl += netPl;
    totalTodayPl += todayPl;
  }

  totalCost = Number(totalCost.toFixed(2));
  totalLongMarketValue = Number(totalLongMarketValue.toFixed(2));
  totalShortLiability = Number(totalShortLiability.toFixed(2));
  const totalNetAssetValue = Number((totalLongMarketValue - totalShortLiability).toFixed(2));
  const totalGrossExposure = Number((totalLongMarketValue + totalShortLiability).toFixed(2));
  totalGrossPl = Number(totalGrossPl.toFixed(2));
  totalFees = Number(totalFees.toFixed(2));
  totalNetPl = Number(totalNetPl.toFixed(2));
  totalTodayPl = Number(totalTodayPl.toFixed(2));
  const totalNetPlPct = totalCost > 0 ? Number(((totalNetPl / totalCost) * 100).toFixed(2)) : 0;

  return {
    totalCost,
    // Match server.js summary.total_market_value (long market value only)
    totalMarketValue: totalLongMarketValue,
    totalLongMarketValue,
    totalShortLiability,
    totalNetAssetValue,
    totalGrossExposure,
    totalGrossPl,
    totalFees,
    totalNetPl,
    totalTodayPl,
    totalNetPlPct,
  };
}

function escapeCsvCell(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : '';
  }
  let str = String(value);
  // Neutralize formula injection (CWE-1236) for spreadsheet software
  if (str !== '-' && /^[=+\-@\t\r]/.test(str) && !/^[-+]?\d+(\.\d+)?$/.test(str)) {
    str = `'${str}`;
  }
  if (str.includes('"') || str.includes(',') || str.includes('\n') || str.includes('\r')) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function closedTradesToCsv(trades = []) {
  const headers = [
    'Symbol',
    'Side',
    'Qty',
    'Buy Price',
    'Buy Mkt Price (Snapshot)',
    'Sell Price',
    'Sell Mkt Price (Snapshot)',
    'Gross P&L ($)',
    'Fees ($)',
    'Net P&L ($)',
    'Net Return (%)',
    'Hold Duration',
    'Exit Date',
    'Thesis',
  ];

  const list = Array.isArray(trades) ? trades : [];
  const rows = list.map((t) => {
    const grossPnl = safeNumber(t?.realized_pnl_usd, 0);
    const feesUsd = safeNumber(t?.fees_usd, 0);
    const netPnl = t?.net_realized_pnl_usd !== undefined && t?.net_realized_pnl_usd !== null
      ? safeNumber(t.net_realized_pnl_usd, 0)
      : Number((grossPnl - feesUsd).toFixed(2));
    const netPct = t?.net_realized_pnl_pct !== undefined && t?.net_realized_pnl_pct !== null
      ? safeNumber(t.net_realized_pnl_pct, 0)
      : safeNumber(t?.realized_pnl_pct, 0);

    return [
      t?.symbol || '',
      String(t?.side || 'LONG').toUpperCase(),
      safeNumber(t?.quantity, 0),
      isValidNumber(t?.buy_price) ? Number(t.buy_price).toFixed(2) : '-',
      formatMarketPrice(t?.buy_market_price, false),
      isValidNumber(t?.sell_price) ? Number(t.sell_price).toFixed(2) : '-',
      formatMarketPrice(t?.sell_market_price, false),
      grossPnl.toFixed(2),
      feesUsd.toFixed(2),
      netPnl.toFixed(2),
      netPct.toFixed(2),
      t?.hold_duration || '-',
      t?.exit_date || '',
      t?.thesis || 'Closed Trade',
    ];
  });

  return [headers, ...rows]
    .map((row) => row.map(escapeCsvCell).join(','))
    .join('\n');
}

export function activePositionsToCsv(positions = [], grossExposure = 0) {
  const headers = [
    'Symbol',
    'Company',
    'Side',
    'Attribution',
    'Qty',
    'Buy Price',
    'Current Market Price (Live)',
    'TP1 ($)',
    'SL ($)',
    'Total Cost ($)',
    'Market Value ($)',
    'Weight (%)',
    'Today P&L ($)',
    'Gross P&L ($)',
    'Gross P&L (%)',
    'Est. Fees ($)',
    'Net P&L ($)',
    'Net P&L (%)',
  ];

  const list = Array.isArray(positions) ? positions : [];
  const rows = list.filter(isActivePosition).map((pos) => {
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
    const attrLabel = pos.source === 'AGENT_PIPELINE'
      ? 'Agent'
      : pos.source === 'BROKER_IMPORT'
      ? 'Broker / Manual'
      : 'Reconciliation';

    const tp1Val = isValidNumber(pos.take_profit_price) && Number(pos.take_profit_price) > 0
      ? Number(pos.take_profit_price).toFixed(3)
      : '-';
    const slVal = isValidNumber(pos.stop_loss_price) && Number(pos.stop_loss_price) > 0
      ? Number(pos.stop_loss_price).toFixed(3)
      : '-';

    return [
      pos.symbol || '',
      pos.stock_name || '',
      isShortPosition(pos) ? 'SHORT' : 'LONG',
      attrLabel,
      absQty,
      safeNumber(pos.bought_price, 0).toFixed(3),
      safeNumber(pos.current_price, 0).toFixed(3),
      tp1Val,
      slVal,
      totalCost.toFixed(2),
      marketValue.toFixed(2),
      allocPct.toFixed(1),
      todayPl.toFixed(2),
      grossPl.toFixed(2),
      grossPlPct.toFixed(2),
      estFees.toFixed(2),
      netPl.toFixed(2),
      netPlPct.toFixed(2),
    ];
  });

  return [headers, ...rows]
    .map((row) => row.map(escapeCsvCell).join(','))
    .join('\n');
}

export function closedTodayToCsv(positions = []) {
  const headers = [
    'Symbol',
    'Company',
    'Cost Price ($)',
    'Last Price ($)',
    'Realized P&L ($)',
    'Today P&L ($)',
    'Return (%)',
  ];

  const list = Array.isArray(positions) ? positions : [];
  const rows = list.map((p) => [
    p?.symbol || '',
    p?.stock_name || p?.symbol || '',
    safeNumber(p?.cost_price, 0).toFixed(3),
    safeNumber(p?.nominal_price, 0).toFixed(3),
    safeNumber(p?.pl_val, 0).toFixed(2),
    safeNumber(p?.today_pl_val, 0).toFixed(2),
    safeNumber(p?.pl_ratio, 0).toFixed(2),
  ]);

  return [headers, ...rows]
    .map((row) => row.map(escapeCsvCell).join(','))
    .join('\n');
}
