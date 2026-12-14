const assert = require('assert');
const fs = require('fs');
const path = require('path');

const funnelStepperPath = path.join(__dirname, '..', 'dashboard', 'src', 'components', 'FunnelStepper.jsx');
const src = fs.readFileSync(funnelStepperPath, 'utf8');

// 1. Old misleading hardcoded labels must be removed
assert.ok(
  !src.includes('All active US stocks on Moomoo'),
  'FunnelStepper must not display hardcoded "All active US stocks on Moomoo"'
);
assert.ok(
  !src.includes("ratio: '100% Market'"),
  'FunnelStepper must not display hardcoded "100% Market"'
);

// 2. New dynamic cap and accurate subtitle must be present
assert.ok(
  src.includes('funnel.cloud_max_results'),
  'FunnelStepper must read funnel.cloud_max_results'
);
assert.ok(
  src.includes('US stocks sorted by 20D avg vol'),
  'FunnelStepper must describe sorted 20D avg volume scan when cap is set'
);
assert.ok(
  src.includes('Cap: ${cloudMaxResults.toLocaleString()}'),
  'FunnelStepper must render formatted cap in Stage 1 footer'
);
assert.ok(
  src.includes('funnel-stage1-desc') && src.includes('funnel-stage1-ratio'),
  'FunnelStepper must expose deterministic selectors for Stage 1 desc and ratio'
);
assert.ok(
  src.includes('funnel-trading-mode-badge') && src.includes('funnel.trading_mode'),
  'FunnelStepper must render active trading_mode badge from funnel.trading_mode'
);

const funnelPagePath = path.join(__dirname, '..', 'dashboard', 'src', 'pages', 'FunnelPage.jsx');
const funnelPageSrc = fs.readFileSync(funnelPagePath, 'utf8');
assert.ok(
  !src.includes('Stage 0 Quality') && !funnelPageSrc.includes('Stage 0 Quality'),
  'Stage 2 card title must not say "Stage 0 Quality"'
);
assert.ok(
  src.includes("title: 'Quality Gate'") && funnelPageSrc.includes("title: 'Quality Gate'"),
  'Stage 2 card title must be "Quality Gate"'
);
assert.ok(
  src.includes('const descMode = scanTradingMode;') &&
  src.includes('getStage0Summary(scanConfig, status, descMode)') &&
  src.includes('getStage3Summary(scanConfig, status, descMode)') &&
  src.includes('funnel.max_candidates_per_lane') &&
  src.includes('label={`Last Scan: ${scanTradingMode}`}') &&
  !src.includes('/api/screener/config') &&
  !src.includes('activeConfig') &&
  !src.includes('configuredTradingMode') &&
  !src.includes('(Next:'),
  'FunnelStepper must read all stage descriptions, max_candidates_per_lane, and mode badge strictly from last-scan funnel snapshot'
);
assert.ok(
  funnelPageSrc.includes('getStage0Detail(scanConfig, status, descMode)') &&
  funnelPageSrc.includes('getStage3Detail(scanConfig, status, descMode)') &&
  funnelPageSrc.includes('funnel.max_candidates_per_lane') &&
  !funnelPageSrc.includes('/api/screener/config') &&
  !funnelPageSrc.includes('activeConfig') &&
  !funnelPageSrc.includes('configuredTradingMode'),
  'FunnelPage must read all stage criteria and max_candidates_per_lane strictly from last-scan funnel snapshot'
);

const formattersPath = path.join(__dirname, '..', 'dashboard', 'src', 'utils', 'formatters.js');
const formattersSrc = fs.readFileSync(formattersPath, 'utf8');
assert.ok(
  formattersSrc.includes('52W >= -0.65') &&
  formattersSrc.includes('52W >= -0.25') &&
  formattersSrc.includes('Momentum (RVOL >= 1.5x, Range >= 3%) & RS Setup') &&
  formattersSrc.includes('RS Setup & Momentum (RVOL >= 1.3x)'),
  'formatters.js must expose mode-specific DAY and SWING stage descriptions'
);

(async () => {
  const { pathToFileURL } = require('url');
  const formatters = await import(pathToFileURL(formattersPath).href);

  // BVA: DAY mode scanConfig
  const daySummary = formatters.getStage0Summary(
    { min_price: 10, min_market_cap: 1e9, min_volume: 1e6, trading_mode: 'DAY' },
    'ready',
    'DAY'
  );
  assert.strictEqual(daySummary, 'Price >= $10, Cap >= $1B, ADV >= 1M, 52W >= -0.65');

  // BVA: SWING mode scanConfig
  const swingSummary = formatters.getStage0Summary(
    { min_price: 5, min_market_cap: 5e8, min_volume: 5e5, trading_mode: 'SWING' },
    'ready',
    'SWING'
  );
  assert.strictEqual(swingSummary, 'Price >= $5, Cap >= $500M, ADV >= 500K, 52W >= -0.25');

  // BVA: Legacy/empty scanConfig fallback
  const emptySummary = formatters.getStage0Summary({}, 'ready', '');
  assert.strictEqual(emptySummary, 'Price >= -, Cap >= -, ADV >= -');
  const emptyStage3 = formatters.getStage3Summary({}, 'ready', '');
  assert.strictEqual(emptyStage3, 'Momentum & RS Setup vs SPY');

  console.log('PASS: FunnelStepper Stage 1 label, last-scan isolation, and formatters BVA verified.');
})();
